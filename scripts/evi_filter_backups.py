"""Save, restore, and transport loot filter settings without modifying the active profile."""

from dataclasses import dataclass
import json
from pathlib import Path
from uuid import uuid4

from evi_native_filter import LIBRARY_LIMIT
from market_currency_settings import STATE_DIR, atomic_write, revision, utc_now

FORMAT = "evi-market-rules-1"
MAX_BACKUP_SIZE = 2 * LIBRARY_LIMIT
BACKUP_DIR = STATE_DIR / "filter-backups"
GAME_DIRECTORIES = {"PoE 1": "poe1", "PoE 2": "poe2"}


def read_filter_backup(path, game):
    with Path(path).open("rb") as source:
        payload = source.read(MAX_BACKUP_SIZE + 1)
    if len(payload) > MAX_BACKUP_SIZE:
        raise ValueError("Filter backup exceeds 16 MB.")
    document = json.loads(payload)
    if (not isinstance(document, dict) or document.get("format") != FORMAT
            or not isinstance(document.get("rules"), dict)):
        raise ValueError("Choose a Shujin Lootfilter settings backup.")
    if document.get("game", "PoE 2") != game:
        raise ValueError("Switch to the game this filter backup was created for.")
    return document


def write_filter_backup(path, game, rules, *, name=""):
    document = {"format": FORMAT, "game": game, "rules": rules, "name": name, "saved_at": utc_now().isoformat()}
    payload = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    if len(payload.encode("utf-8")) > MAX_BACKUP_SIZE:
        raise ValueError("Filter backup exceeds 16 MB.")
    atomic_write(path, payload)


@dataclass(frozen=True)
class SavedSetup:
    path: Path
    name: str
    saved_at: str
    previous: bool = False


class FilterBackups:
    def __init__(self, game, profile, root=BACKUP_DIR):
        self.game = game
        self.directory = root / GAME_DIRECTORIES[game]
        self.previous = self.directory / f"previous-{revision({'profile': profile})}.json"

    def save(self, name, rules):
        name = name.strip()
        if not name or len(name) > 60 or not name.isprintable():
            raise ValueError("Enter a backup name from 1 to 60 characters.")
        path = self.directory / f"setup-{uuid4().hex}.json"
        write_filter_backup(path, self.game, rules, name=name)
        return path

    def save_previous(self, rules):
        write_filter_backup(self.previous, self.game, rules, name="Previous settings")

    def list(self):
        entries = []
        for path in (*self.directory.glob("setup-*.json"), self.previous):
            try:
                document = read_filter_backup(path, self.game)
                name, saved_at = document["name"], document["saved_at"]
                if not isinstance(name, str) or not isinstance(saved_at, str):
                    continue
            except (OSError, ValueError, KeyError):
                continue
            entries.append(SavedSetup(path, name, saved_at, path == self.previous))
        return sorted(entries, key=lambda entry: (entry.previous, entry.saved_at), reverse=True)

    def remove(self, setup):
        if (setup.previous or setup.path.parent != self.directory
                or not setup.path.name.startswith("setup-") or setup.path.suffix != ".json"):
            raise ValueError("Choose a saved setup to delete.")
        setup.path.unlink()
