"""Publish the owner's public PoE 2 preset and retain a validated copy for followers."""

import base64
import json
import shutil
import subprocess
import time
from urllib.request import Request, urlopen

from evi_native_filter import check_game
from market_currency_settings import STATE_DIR, atomic_write, normalize_filter_rules, revision


REPOSITORY = "KingShujin/Shujin-Lootfilter"
BRANCH = "shujin-filter"
FILE = "poe2.json"
URL = f"https://raw.githubusercontent.com/{REPOSITORY}/{BRANCH}/{FILE}"
PUBLISH = STATE_DIR / "publish-shujin-preset"
CACHE = STATE_DIR / "shared-shujin-poe2.json"
PUBLISHED = STATE_DIR / "published-shujin-revision"
STATUS = STATE_DIR / "shared-shujin-status.json"
MAX_BYTES = 512 * 1024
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


def parse_preset(payload):
    if len(payload) > MAX_BYTES:
        raise ValueError("Shujin preset is too large.")
    data = json.loads(payload)
    if not isinstance(data, dict) or data.get("schema") != 1 or data.get("game") != "PoE 2":
        raise ValueError("Unrecognized Shujin preset.")
    preset = make_preset(data.get("rules"))
    if preset["revision"] != data.get("revision"):
        raise ValueError("Shujin preset revision does not match its rules.")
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


def cached_preset():
    try:
        with CACHE.open("rb") as source:
            return parse_preset(source.read(MAX_BYTES + 1))
    except (OSError, ValueError, ArithmeticError):
        return None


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
    identifier = preset["revision"]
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


def current_preset(rules, *, force_check=False):
    # Owner mode is local to the publishing PC and never travels in a preset.
    if PUBLISH.is_file():
        preset = make_preset(rules)
        try:
            publish_preset(preset)
            _status("Your Evi Market Adaptive rules are shared.")
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            _status("Could not publish Evi Market Adaptive. The app will retry on the next rebuild.")
        return preset

    if not (STATE_DIR / "App" / "release-channel.json").is_file():
        return None
    cached = cached_preset()
    checked = _read_status().get("checked", 0)
    if not force_check and isinstance(checked, (float, int)) and 0 <= time.time() - checked < CHECK_INTERVAL:
        return cached
    try:
        request = Request(URL, headers={"User-Agent": "Shujin-Lootfilter",
                                        "Cache-Control": "no-cache"})
        with urlopen(request, timeout=6) as response:
            preset = parse_preset(response.read(MAX_BYTES + 1))
        if preset != cached:
            atomic_write(CACHE, json.dumps(preset, ensure_ascii=False) + "\n")
        _status("Published rules are up to date.")
        return preset
    except (OSError, ValueError, ArithmeticError):
        _status("Using the last downloaded rules." if cached else "Published rules are temporarily unavailable.")
        return cached
