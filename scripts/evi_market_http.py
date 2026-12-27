"""Shared, cache-first market transport for the scheduled jobs and desktop app."""

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
import math
from pathlib import Path
import subprocess
import time
from urllib.parse import urlparse

from market_currency_settings import STATE_DIR, atomic_write, filter_publish_lock


STATE = STATE_DIR / "market-http"
BULK_TTL = 600
TRADE_TTL = 45
RESPONSE_BOUNDARY = b"\n--EVI-MARKET-RESPONSE--\n"
HOSTS = {"poe.ninja": "exchange", "www.pathofexile.com": "trade"}
_samples = ContextVar("market_samples", default=None)


class MarketRateLimited(ValueError):
    def __init__(self, source, seconds):
        self.source = source
        self.seconds = max(1, math.ceil(seconds))
        label = "PoE Trade" if source == "trade" else "poe.ninja"
        super().__init__(f"{label} is paused for {self.seconds}s. Saved prices remain available.")


@contextmanager
def bulk_samples():
    dates = []
    token = _samples.set(dates)
    try:
        yield dates
    finally:
        _samples.reset(token)


def received_at(samples, fallback):
    """Keep the price timestamp honest when an overview came from disk."""
    return min((datetime.fromtimestamp(date, timezone.utc) for date in samples), default=fallback)


def read_record(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def observed_wait(headers, now):
    value = headers.get("retry-after", "").strip()
    wait = 0
    if value.isascii() and value.isdecimal() and len(value) < 12:
        wait = int(value)
    elif value:
        try:
            wait = max(0, parsedate_to_datetime(value).timestamp() - now)
        except (ValueError, TypeError, OverflowError, OSError):
            pass
    for key in headers.get("x-rate-limit-rules", "").lower().split(","):
        key = key.strip()
        if not key or not key.isalpha():
            continue
        prefix = "x-rate-limit-" + key
        limits = {}
        for word in headers.get(prefix, "").split(","):
            try:
                ceiling, seconds, _ = map(int, word.split(":"))
                if ceiling > 0 and seconds > 0:
                    limits[seconds] = ceiling
            except ValueError:
                continue
        for word in headers.get(prefix + "-state", "").split(","):
            try:
                count, seconds, restricted = map(int, word.split(":"))
            except ValueError:
                continue
            wait = max(wait, restricted)
            if seconds in limits and count >= limits[seconds]:
                # The response does not expose when the server window resets.
                wait = max(wait, seconds)
    return wait


def paused_until(source, folder=None):
    root = STATE if folder is None else folder
    try:
        value = float(read_record(root / source / "budget.json").get("retry_at", 0))
        return value if math.isfinite(value) else 0
    except (ValueError, TypeError):
        return 0


def prune_cache(folder):
    try:
        files = sorted(folder.glob("*.json"), key=lambda file: file.stat().st_mtime, reverse=True)
        total = 0
        for index, file in enumerate(files):
            total += file.stat().st_size
            if index >= 95 or total > 64_000_000:
                file.unlink(missing_ok=True)
    except OSError:
        pass


def request_json(url, query=None, *, limit=2_097_152, ttl=None, folder=None):
    parsed = urlparse(url)
    source = HOSTS.get(parsed.netloc)
    if not source or parsed.scheme != "https" or parsed.fragment:
        raise ValueError("Unrecognized market data endpoint.")
    if source == "exchange" and not parsed.path.startswith(("/poe1/api/economy/", "/poe2/api/economy/")):
        raise ValueError("Only documented economy endpoints are supported.")
    data = json.dumps(query, sort_keys=True, separators=(",", ":")).encode() if query is not None else None
    key = sha256(url.encode() + b"\0" + (data or b"")).hexdigest()
    ttl = (BULK_TTL if source == "exchange" else TRADE_TTL) if ttl is None else ttl
    root = (STATE if folder is None else folder) / source
    cache = root / "responses" / f"{key}.json"
    budget = root / "budget.json"

    def cached():
        record = read_record(cache)
        stamp = record.get("fetched")
        payload = record.get("body")
        if type(stamp) in (int, float) and isinstance(payload, str) and 0 <= time.time() - stamp < ttl:
            try:
                return decode(payload, stamp)
            except ValueError:
                pass
        return missing

    def decode(payload, stamp):
        result = json.loads(payload, parse_float=Decimal if source == "exchange" else None)
        dates = _samples.get()
        if source == "exchange" and dates is not None and not parsed.path.endswith("/leagues"):
            dates.append(stamp)
        return result

    missing = object()
    result = cached()
    if result is not missing:
        return result
    with filter_publish_lock(root / "requests.lock", timeout=19):
        result = cached()
        if result is not missing:
            return result
        now = time.time()
        retry_at = paused_until(source, root.parent)
        if retry_at > now:
            raise MarketRateLimited(source, retry_at - now)
        state = read_record(budget)
        gap = 0.5 if source == "trade" else 0.18
        try:
            delay = float(state.get("last_response", 0)) + gap - now
        except (ValueError, TypeError):
            delay = 0
        if 0 < delay <= gap:
            time.sleep(delay)

        args = ["curl.exe", "--silent", "--show-error", "--max-time", "15", "--limit-rate", "384k",
                "--max-filesize", str(limit), "--write-out", RESPONSE_BOUNDARY.decode() + "%{http_code}\n%{header_json}",
                "--user-agent", "EviMarketAdaptive/1.1", url]
        if data is not None:
            args[1:1] = ["--header", "Content-Type: application/json", "--data-binary", "@-"]
        reply = subprocess.run(args, input=data, capture_output=True,
                               timeout=17, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            payload, marker, metadata = reply.stdout.rpartition(RESPONSE_BOUNDARY)
            if not marker:
                raise ValueError("Missing HTTP metadata boundary")
            status, raw_headers = metadata.split(b"\n", 1)
            fields = json.loads(raw_headers)
        except (ValueError, UnicodeError):
            reply.check_returncode()
            raise ValueError("The market response did not include HTTP metadata.") from None
        headers = {key.lower(): ", ".join(values) for key, values in fields.items()}
        stamp = time.time()
        wait = observed_wait(headers, stamp)
        if status == b"429":
            wait = max(wait, 1) if wait else 60
        atomic_write(budget, json.dumps({"retry_at": stamp + wait, "last_response": stamp}))
        if status == b"429" or status == b"503" and wait:
            raise MarketRateLimited(source, wait)
        reply.check_returncode()
        if status != b"200":
            raise ValueError(f"{source.title()} returned HTTP {status.decode('ascii', 'replace')}.")
        payload = payload.decode("utf-8")
        result = decode(payload, stamp)
        if ttl > 0:
            atomic_write(cache, json.dumps({"fetched": stamp, "body": payload}, ensure_ascii=False))
            prune_cache(cache.parent)
        return result
