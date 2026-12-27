"""Native PoE 2 filter imports and per-item display rules."""

from pathlib import Path
import re
import operator


IMPORT_LIMIT = 2_000_000
LIBRARY_LIMIT = 8_000_000
IMPORT_MODES = ("Imported rules", "Market + imported rules")
OPERATORS = {"=": operator.eq, "==": operator.eq, "!": operator.ne, "!=": operator.ne,
             ">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}
ACTIONS = ("Show", "Hide", "Minimal")
COLOR_ACTIONS = {"text": "SetTextColor", "border": "SetBorderColor", "background": "SetBackgroundColor"}
ICON_COLORS = ("Red", "Green", "Blue", "Brown", "White", "Yellow", "Cyan", "Grey", "Orange", "Pink", "Purple")
ICON_SHAPES = ("Circle", "Diamond", "Hexagon", "Square", "Star", "Triangle", "Cross", "Moon", "Raindrop",
               "Kite", "Pentagon", "UpsideDownHouse")
SOUND_ACTIONS = ("PlayAlertSound", "PlayAlertSoundPositional", "CustomAlertSound", "CustomAlertSoundOptional")
DISPLAY_ACTIONS = {*COLOR_ACTIONS.values(), *SOUND_ACTIONS, "SetFontSize", "PlayEffect", "MinimapIcon",
                   "EnableDropSound", "DisableDropSound", "EnableDropSoundIfAlertSound",
                   "DisableDropSoundIfAlertSound"}
AUDIO_TYPES = {".mp3", ".ogg", ".wav"}
AUDIO_RE = re.compile(r'(CustomAlertSound(?:Optional)?) (?:"([^"]+)"|(\S+))(?: (\d+))?\Z')
IMPORT_RE = re.compile(r'Import\s+"([^"]+)"(?:\s+(Optional))?\Z')
BOUNDARY = re.compile(r"^[ \t]*(Show|Hide|Minimal)(?=\s|$)", re.MULTILINE)
TOKEN = re.compile(r'"[^"\r\n]*"|#[^\r\n]*|[^"\s#]+')


def uncomment(line):
    return " ".join(token for token in TOKEN.findall(line) if not token.startswith("#"))


def filter_blocks(body):
    """Yield the preamble or each native block with comments and whitespace preserved."""
    start = 0
    action = None
    for match in BOUNDARY.finditer(body):
        if match.start() > start:
            yield action, body[start:match.start()]
        start, action = match.start(), match[1]
    if start < len(body):
        yield action, body[start:]


def local_reference(text, suffixes):
    if (not isinstance(text, str) or not text or len(text) > 240 or
            any(ord(char) < 32 or char in '";:*?<>|' for char in text)):
        return False
    path = Path(text)
    return not path.anchor and ".." not in path.parts and path.suffix.lower() in suffixes


def validate_native(body):
    if not isinstance(body, str) or len(body.encode("utf-8")) > IMPORT_LIMIT:
        raise ValueError("A filter must be text and no larger than 2 MB.")
    if any(ord(char) < 32 and char not in "\t\n\r" for char in body):
        raise ValueError("The filter contains invalid control characters.")
    if not any(action for action, _ in filter_blocks(body)):
        raise ValueError("This file has no Show or Hide rules. Export a PoE 2 .filter file from its editor.")
    in_block = False
    for number, raw in enumerate(body.splitlines(), 1):
        line = uncomment(raw.strip())
        if line in ACTIONS:
            in_block = True
        elif line and (not in_block or line.split()[0] in (*ACTIONS, "Import")):
            raise ValueError(f"Invalid or unresolved filter block at line {number}.")
        elif raw.count('"') % 2 and line:
            # An odd quote in a comment is harmless. Count only the command.
            if raw.split("#", 1)[0].count('"') % 2:
                raise ValueError(f"Unclosed quote at line {number}.")
        if line.startswith(("CustomAlertSound ", "CustomAlertSoundOptional ")):
            sound = AUDIO_RE.fullmatch(line)
            if sound is None:
                raise ValueError(f"Invalid custom alert at line {number}.")
            names = sound[2] or sound[3]
            if names != "None" and not all(local_reference(name, AUDIO_TYPES) for name in names.split(";")):
                raise ValueError(f"Custom alert paths must be local to the PoE 2 filter folder. Line {number}.")
            if sound[4] and not 0 <= int(sound[4]) <= 300:
                raise ValueError(f"Custom alert volume must be 0 to 300. Line {number}.")
    return body


def check_game(body, game):
    """Catch known game-specific conditions before a file can be staged."""
    exclusive = (
        {"WaystoneTier", "HasVaalUniqueMod", "IsVaalUnique", "AlwaysShow"}
        if game == "PoE 1" else
        {"ShaperItem", "ElderItem", "LinkedSockets", "HasSearingExarchImplicit", "HasEaterOfWorldsImplicit"}
    )
    other = "PoE 2" if game == "PoE 1" else "PoE 1"
    for number, raw in enumerate(body.splitlines(), 1):
        marker = raw.lstrip().casefold()
        if marker.startswith((f"# customize the {other.casefold()} filter", f"# league: {other.casefold()} ")):
            raise ValueError(f"This filter identifies itself as {other}. Switch games before importing.")
        key = raw.lstrip().split(None, 1)
        if key and key[0] in exclusive:
            raise ValueError(f"Line {number} uses {key[0]}, a {other} condition. Switch games before importing.")
    return body


def check_required_sounds(body, directory):
    if "CustomAlertSound " not in body:
        return
    missing = set()
    for raw in body.splitlines():
        if not raw.lstrip().startswith("CustomAlertSound "):
            continue
        if match := AUDIO_RE.fullmatch(uncomment(raw)):
            names = match[2] or match[3]
            if names != "None":
                missing.update(name for name in names.split(";") if not (directory / name).is_file())
    if missing:
        examples = ", ".join(sorted(missing)[:4])
        raise ValueError(f"Required custom alert files are missing from the selected game’s filter folder. {examples}")


def installed_filter_sources(directories, game, reserved=()):
    """List loose filters and the game's downloaded online filter cache."""
    reserved = {name.casefold() for name in reserved}
    realms = {"poe2"} if game == "PoE 2" else {"pc", "poe1"}
    results = {}
    paths = set()
    names = set()

    def add(label, path):
        if path in paths or label.casefold() in reserved:
            return
        base = label[:140]
        label = base
        number = 2
        while label.casefold() in names:
            label = f"{base} ({number})"
            number += 1
        paths.add(path)
        names.add(label.casefold())
        results[label] = path

    for directory in dict.fromkeys(directories):
        try:
            files = sorted(directory.iterdir(), key=lambda path: path.name.casefold())
        except OSError:
            continue
        for file in files:
            if file.suffix.casefold() == ".filter" and file.is_file():
                add(file.name, file)
        try:
            online = sorted((directory / "OnlineFilters").iterdir(), key=lambda path: path.name.casefold())
        except OSError:
            continue
        for file in online:
            if not file.is_file():
                continue
            try:
                with file.open("rb") as stream:
                    header = stream.read(4096).decode("utf-8-sig", errors="replace").splitlines()[:8]
            except OSError:
                continue
            if not header or header[0].strip().casefold() != "#online item filter":
                continue
            metadata = dict(line[1:].split(":", 1) for line in header[1:] if line.startswith("#") and ":" in line)
            label = metadata.get("name", "").strip()
            if metadata.get("realm", "").strip().casefold() in realms and label and label.isprintable():
                add(f"{label} · Online", file)
    return results


def import_native(path):
    """Snapshot a local .filter and flatten relative includes in their original order."""
    path = path.resolve(strict=True)
    origin = path.parent
    remaining = IMPORT_LIMIT
    read_count = 0

    def read(file, ancestors):
        nonlocal remaining, read_count
        if file in ancestors or len(ancestors) >= 12 or read_count >= 200:
            raise ValueError("Filter includes form a cycle or exceed the nesting limit.")
        read_count += 1
        with file.open("rb") as source:
            payload = source.read(remaining + 1)
        remaining -= len(payload)
        if remaining < 0:
            raise ValueError("The filter and its included files exceed 2 MB.")
        encoding = "utf-16" if payload.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        for raw in payload.decode(encoding).splitlines():
            line = uncomment(raw.strip())
            if line.split()[:1] != ["Import"]:
                yield raw.lstrip() if line in ACTIONS else raw
                continue
            match = IMPORT_RE.fullmatch(line)
            if not match or not local_reference(match[1], {".filter"}):
                raise ValueError(f"Invalid local include in {file.name}.")
            target = (file.parent / match[1]).resolve()
            if not target.is_relative_to(origin):
                raise ValueError(f"Filter includes must stay in the imported filter's folder. {match[1]}")
            if match[2] and not target.exists():
                continue
            yield from read(target, (*ancestors, file))

    return validate_native("\n".join(read(path, ())) + "\n")


def native_library(rules):
    raw = rules.get("native_filters", {})
    if not isinstance(raw, dict) or len(raw) > 24:
        raise ValueError("Keep up to 24 filters in the local library.")
    library = {}
    total = 0
    for name, body in raw.items():
        if not isinstance(name, str) or not name.strip() or len(name) > 150 or not name.isprintable():
            raise ValueError("Invalid filter library name.")
        library[name] = validate_native(body)
        total += len(body.encode("utf-8"))
    if total > LIBRARY_LIMIT:
        raise ValueError("The filter library exceeds 8 MB.")
    selected = rules.get("native_active", "")
    mode = rules.get("native_mode", IMPORT_MODES[0])
    if not isinstance(selected, str) or selected and selected not in library or mode not in IMPORT_MODES:
        raise ValueError("Invalid active filter or import mode.")
    return library, selected, mode


def item_style(raw):
    if not isinstance(raw, dict):
        raise ValueError("Item appearance must be an object.")
    result = {}
    for key, value in raw.items():
        if key in COLOR_ACTIONS and isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            result[key] = value.lower()
        elif key == "font" and type(value) is int and 18 <= value <= 45:
            result[key] = value
        elif key == "volume" and type(value) is int and 1 <= value <= 300:
            result[key] = value
        elif key == "sound" and (value == "None" or type(value) is int and 1 <= value <= 16):
            result[key] = value
        elif key == "sound_file" and local_reference(value, AUDIO_TYPES):
            result[key] = value
        elif key == "beam" and value in ("None", *ICON_COLORS):
            result[key] = value
        elif key == "icon" and (value == "None" or isinstance(value, str) and value in (
                f"{size} {color} {shape}" for size in range(3) for color in ICON_COLORS for shape in ICON_SHAPES)):
            result[key] = value
        else:
            raise ValueError(f"Invalid item {key.replace('_', ' ')}.")
    if "sound_file" in result and result.get("sound") == "None":
        raise ValueError("Choose a custom sound with a built-in fallback or with the default alert.")
    if "volume" in result and not (result.get("sound") or result.get("sound_file")):
        raise ValueError("Choose an alert before setting its volume.")
    return result


def style_commands(style, existing):
    commands = {}
    for key, command in COLOR_ACTIONS.items():
        if key in style:
            hex_color = style[key]
            rgb = " ".join(str(int(hex_color[start:start + 2], 16)) for start in (1, 3, 5))
            commands[command] = f"{command} {rgb} 255"
    if "font" in style:
        commands["SetFontSize"] = f"SetFontSize {style['font']}"
    if "beam" in style:
        beam = style["beam"]
        commands["PlayEffect"] = f"PlayEffect {beam}" + (" Temp" if beam != "None" else "")
    if "icon" in style:
        icon = "-1" if style["icon"] == "None" else style["icon"]
        commands["MinimapIcon"] = f"MinimapIcon {icon}"
    if "sound" in style or "sound_file" in style:
        commands.update(dict.fromkeys(SOUND_ACTIONS))
        volume = style.get("volume", 100)
        if isinstance(style.get("sound"), int):
            commands["PlayAlertSound"] = f"PlayAlertSound {style['sound']} {volume}"
        elif style.get("sound") == "None":
            commands["PlayAlertSound"] = "PlayAlertSound None"
        else:
            for key in ("PlayAlertSound", "PlayAlertSoundPositional"):
                if key in existing:
                    commands[key] = existing[key]
        # Clear a custom sound inherited through Continue before applying the replacement.
        commands["CustomAlertSound"] = 'CustomAlertSound "None"'
        if "sound_file" in style:
            commands["CustomAlertSoundOptional"] = f'CustomAlertSoundOptional "{style["sound_file"]}" {volume}'
    return commands


def intersect_identity(conditions, lines):
    """Merge exact item selectors without duplicating native BaseType or rarity clauses."""
    fields = {}
    for condition in conditions:
        name, value = condition.split(" ", 1)
        if name in ("BaseType", "Class"):
            fields[name] = value[3:].strip('"').casefold()
        elif name == "Rarity":
            fields[name] = ("Normal", "Magic", "Rare", "Unique").index(value)
        else:
            fields[name] = int(value)
    combined = list(conditions)
    for line in lines:
        name, _, value = line.partition(" ")
        if name not in fields:
            combined.append(line)
            continue
        match = re.fullmatch(r"(?:(==|<=|>=|!=|[=<>!]) )?(.+)", value)
        if match is None:
            return None
        op, expected = match.groups()
        actual = fields[name]
        if isinstance(actual, str):
            options = [token.strip('"').casefold() for token in TOKEN.findall(expected)]
            matches = (actual in options if op == "==" else any(option in actual for option in options))
            if op in ("!", "!="):
                matches = not matches
        else:
            try:
                expected = (("Normal", "Magic", "Rare", "Unique").index(expected) if name == "Rarity"
                            else int(expected))
            except ValueError:
                return None
            matches = OPERATORS[op or "="](actual, expected)
        if not matches:
            return None
    return combined


def decorate_shows(body, overrides):
    """Clone matching Show rules with different display directives and the same eligibility."""
    if not overrides:
        return body
    result = []
    generated_size = 0
    for action, raw in filter_blocks(body):
        if action != "Show":
            result.append(raw)
            continue
        lines = [uncomment(line) for line in raw.splitlines()[1:]]
        lines = [line for line in lines if line]
        commands = {line.split()[0]: line for line in lines if line.split()[0] in DISPLAY_ACTIONS}
        for conditions, style in overrides:
            if (merged := intersect_identity(conditions, lines)) is None:
                continue
            changed = style_commands(style, commands)
            kept = [line for line in merged if line.split()[0] not in changed]
            merged = [*kept, *(line for line in changed.values() if line)]
            clone = "Show\n" + "\n".join(f"    {line}" for line in merged) + "\n\n"
            generated_size += len(clone)
            if generated_size > LIBRARY_LIMIT:
                raise ValueError("Item styles expand this filter too far. Remove unused style overrides.")
            result.append(clone)
        result.append(raw)
    return "".join(result)
