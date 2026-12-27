"""Publish the owner's public PoE 2 preset and retain a validated copy for followers."""

import base64
from datetime import datetime
import gzip
import hashlib
import io
import json
import re
import shutil
import subprocess
import time
from urllib.request import Request, urlopen
import zlib

from evi_native_filter import check_game, filter_blocks, validate_native
from market_currency_settings import STATE_DIR, atomic_write, normalize_filter_rules, revision


REPOSITORY = "KingShujin/Shujin-Lootfilter"
BRANCH = "shujin-filter"
FILE = "poe2.json"
URL = f"https://api.github.com/repos/{REPOSITORY}/contents/{FILE}?ref={BRANCH}"
PUBLISH = STATE_DIR / "publish-shujin-preset"
CACHE = STATE_DIR / "shared-shujin-poe2.json"
APPLIED = STATE_DIR / "applied-shujin-poe2.json"
PUBLISHED = STATE_DIR / "published-shujin-revision"
STATUS = STATE_DIR / "shared-shujin-status.json"
MAX_BYTES = 512 * 1024
MAX_FILTER_BYTES = 2 * 1024 * 1024
MARKET_FIELDS = frozenset({
    "league", "updated", "prices", "raw_prices", "changes", "item_prices", "volumes",
    "gem_volumes", "item_catalog", "catalog_loot_quotes", "unique_bases", "unique_details",
    "currencies", "loot_names", "base_opportunities", "craft_targets", "waystone_quote",
    "exchange_categories", "exchange_ids",
})
CHECK_INTERVAL = 60
SHARED_HEADER = "# Evi Market Adaptive shared preset | "


def portable_rules(rules):
    result = normalize_filter_rules(rules)
    # Share the active source only. Local alert files stay on the owner's PC.
    active = result.get("native_active")
    source = result.get("native_filters", {}).get(active)
    mode = result.get("native_mode")
    for key in ("native_filters", "native_active", "native_mode", "poe1_league"):
        result.pop(key, None)
    if source:
        lines = source.splitlines()
        body = "\n".join(line for line in lines if not line.lstrip().startswith(
            ("#", "CustomAlertSound ", "CustomAlertSoundOptional "))) + "\n"
        name = "Published source.filter"
        result.update(native_active=name, native_mode=mode, native_filters={name: check_game(body, "PoE 2")})
    for entry in result.get("item_visibility", {}).values():
        style = entry.get("style", {})
        if style.pop("sound_file", None):
            style.setdefault("sound", 1)
    return normalize_filter_rules(result)


def make_preset(rules):
    rules = portable_rules(rules)
    return {"schema": 1, "game": "PoE 2", "revision": revision(rules), "rules": rules}


def payload_hash(payload):
    return hashlib.sha256(payload).hexdigest()


def _pack(payload):
    return base64.b64encode(gzip.compress(payload, mtime=0)).decode("ascii")


def _unpack(value):
    if not isinstance(value, str) or len(value) > MAX_BYTES:
        raise ValueError("Invalid shared filter attachment.")
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(base64.b64decode(value, validate=True))) as stream:
            payload = stream.read(MAX_FILTER_BYTES + 1)
    except (EOFError, OSError, zlib.error) as error:
        raise ValueError("Unreadable shared filter attachment.") from error
    if len(payload) > MAX_FILTER_BYTES:
        raise ValueError("Shared filter attachment exceeds its size limit.")
    return payload


def portable_filter(body):
    # Custom sound files belong to the owner's PC and may not be installed elsewhere.
    return re.sub(r'(?im)^([ \t]*)CustomAlertSound(?:Optional)?[ \t]+[^\r\n]+', r'\1CustomAlertSoundOptional None', body)


def compiled_preset(rules, body, snapshot):
    preset = make_preset(rules)
    payload = portable_filter(body).encode("utf-8")
    _check_filter(payload)
    sample = {key: value for key, value in snapshot.items() if key in MARKET_FIELDS}
    preset["compiled"] = {
        "league": snapshot["league"], "sha256": payload_hash(payload), "filter": _pack(payload),
        "market": _pack(json.dumps(sample, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
    }
    return preset


def _check_filter(payload):
    body = payload.decode("utf-8")
    if not body.startswith("# Evi Market Adaptive |"):
        raise ValueError("The published file is not an Evi Market Adaptive filter.")
    check_game(validate_native(body), "PoE 2")
    blocks = list(filter_blocks(body))
    last_action, last_rules = blocks[-1]
    if last_action != "Hide" or any(line.strip() and not line.lstrip().startswith("#")
                                    for line in last_rules.splitlines()[1:]):
        raise ValueError("The published filter is missing its final hide rule.")
    return body


def compiled_filter(preset, league):
    artifact = preset.get("compiled")
    if not isinstance(artifact, dict) or artifact.get("league") != league:
        return None
    payload = _unpack(artifact.get("filter"))
    if payload_hash(payload) != artifact.get("sha256"):
        raise ValueError("Published filter content does not match its checksum.")
    return _check_filter(payload)


def compiled_market(preset):
    artifact = preset.get("compiled")
    if not artifact:
        return None
    market = json.loads(_unpack(artifact.get("market")))
    if (not isinstance(market, dict) or market.get("league") != artifact.get("league")
            or not isinstance(market.get("prices", {}), dict) or not isinstance(market.get("updated", ""), str)):
        raise ValueError("Published price sample does not match the filter's league.")
    if market.get("updated"):
        datetime.fromisoformat(market["updated"])
    market.setdefault("updated", "")
    market.setdefault("prices", {})
    return market


def parse_preset(payload):
    if len(payload) > MAX_BYTES:
        raise ValueError("Shujin preset is too large.")
    data = json.loads(payload)
    if not isinstance(data, dict) or data.get("schema") != 1 or data.get("game") != "PoE 2":
        raise ValueError("Unrecognized Shujin preset.")
    preset = make_preset(data.get("rules"))
    if preset["revision"] != data.get("revision"):
        raise ValueError("Shujin preset revision does not match its rules.")
    if "compiled" in data:
        artifact = data["compiled"]
        if not isinstance(artifact, dict) or not isinstance(artifact.get("league"), str):
            raise ValueError("Invalid compiled filter attachment.")
        preset["compiled"] = artifact
        compiled_filter(preset, artifact["league"])
        compiled_market(preset)
    return preset


def _read_status():
    try:
        document = json.loads(STATUS.read_text(encoding="utf-8"))
        return document if isinstance(document, dict) else {}
    except (OSError, ValueError):
        return {}


def _status(message):
    atomic_write(STATUS, json.dumps({"checked": time.time(), "message": message}))


def status_message():
    return _read_status().get("message", "")


def publisher_for(directory, league):
    try:
        registration = json.loads(PUBLISH.read_text(encoding="utf-8"))
        return (isinstance(registration, dict) and registration.get("league") == league
                and str(directory.resolve()).casefold() == str(registration.get("directory", "")).casefold())
    except (OSError, ValueError):
        return False


def cached_preset(path=None):
    try:
        with (path or CACHE).open("rb") as source:
            return parse_preset(source.read(MAX_BYTES + 1))
    except (OSError, ValueError, ArithmeticError):
        return None


def applied_preset(filter_path):
    """Return the rules matching the installed filter rather than a newer pending download."""
    try:
        with filter_path.open(encoding="utf-8-sig") as source:
            marker = source.readline(256).strip()
    except (OSError, UnicodeError):
        return None
    expected = marker.removeprefix(SHARED_HEADER) if marker.startswith(SHARED_HEADER) else None
    for path in (APPLIED, CACHE):
        preset = cached_preset(path)
        if preset:
            artifact = preset.get("compiled")
            if artifact and marker.startswith("# Evi Market Adaptive |"):
                try:
                    with filter_path.open("rb") as stream:
                        if payload_hash(stream.read(MAX_FILTER_BYTES + 1)) == artifact["sha256"]:
                            return preset
                except OSError:
                    return None
            elif preset["revision"] == expected:
                return preset
    return None


def record_applied(preset):
    if cached_preset(APPLIED) != preset:
        atomic_write(APPLIED, json.dumps(preset, ensure_ascii=False) + "\n")


def _github(cli, method, endpoint, payload=None):
    arguments = [cli, "api", "--method", method, endpoint]
    if payload is not None:
        arguments.extend(("--input", "-"))
    process = subprocess.run(
        arguments, input=json.dumps(payload) if payload is not None else None,
        capture_output=True, text=True, encoding="utf-8", timeout=12, check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return json.loads(process.stdout)


def publish_preset(preset):
    identifier = revision(preset) if preset.get("compiled") else preset["revision"]
    if PUBLISHED.exists() and PUBLISHED.read_text(encoding="utf-8").strip() == identifier:
        return
    cli = shutil.which("gh.exe")
    if not cli:
        raise OSError("GitHub CLI is unavailable on the preset owner's PC.")
    payload = (json.dumps(preset, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    if len(payload) > MAX_BYTES:
        raise ValueError("Shujin preset is too large.")
    endpoint = f"repos/{REPOSITORY}/contents/{FILE}"
    existing = _github(cli, "GET", f"{endpoint}?ref={BRANCH}")
    if base64.b64decode(existing["content"]) != payload:
        _github(cli, "PUT", endpoint, {
            "message": "Update the Shujin loot filter preset", "branch": BRANCH,
            "sha": existing["sha"], "content": base64.b64encode(payload).decode("ascii"),
        })
    atomic_write(PUBLISHED, identifier + "\n")


def download_preset():
    request = Request(URL, headers={"User-Agent": "Shujin-Lootfilter",
                                    "Accept": "application/vnd.github+json", "Cache-Control": "no-cache"})
    with urlopen(request, timeout=6) as response:
        envelope = response.read(MAX_BYTES * 2 + 1)
    if len(envelope) > MAX_BYTES * 2:
        raise ValueError("Published preset response is too large.")
    file = json.loads(envelope)
    if not isinstance(file, dict) or file.get("encoding") != "base64" or not isinstance(file.get("content"), str):
        raise ValueError("Invalid published preset response.")
    return parse_preset(base64.b64decode("".join(file["content"].split()), validate=True))


def follower_install():
    return (STATE_DIR / "App" / "release-channel.json").is_file()


def current_preset(rules, *, directory, league, force_check=False):
    # Only the registered filter directory and league can publish.
    if publisher_for(directory, league):
        return None

    if not follower_install():
        return None
    cached = cached_preset()
    checked = _read_status().get("checked", 0)
    if (cached and cached.get("compiled") and not force_check and isinstance(checked, (float, int))
            and 0 <= time.time() - checked < CHECK_INTERVAL):
        return cached
    try:
        preset = download_preset()
        if preset != cached:
            atomic_write(CACHE, json.dumps(preset, ensure_ascii=False) + "\n")
        _status("Published rules are up to date.")
        return preset
    except (OSError, ValueError, ArithmeticError):
        _status("Using the last downloaded rules." if cached else "Published rules are temporarily unavailable.")
        return cached


def publish_compiled_filter(rules, body, snapshot):
    try:
        publish_preset(compiled_preset(rules, body, snapshot))
        _status("Your exact Evi Market Adaptive filter is shared.")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        _status("Could not publish Evi Market Adaptive. The app will retry on the next rebuild.")
