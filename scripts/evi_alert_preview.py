"""Short, read-only previews of local and built-in filter alerts on Windows."""

import ctypes as ct
from hashlib import sha256
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile

from evi_native_filter import AUDIO_TYPES, local_reference
from market_currency_settings import STATE_DIR


SAMPLE_DIR = STATE_DIR / "alert-previews"
SAMPLE_URL = "https://www.filterblade.xyz/assets/sounds/AlertSound{}.mp3"


def built_in_sample(number, folder=None):
    if type(number) is not int or not 1 <= number <= 16:
        raise ValueError("Choose an alert from 1 to 16.")
    folder = SAMPLE_DIR if folder is None else folder
    path = folder / f"alert-{number}.mp3"
    if path.is_file():
        return path
    result = subprocess.run(
        ["curl.exe", "--fail", "--silent", "--show-error", "--max-time", "8", "--limit-rate", "128k",
         "--max-filesize", "200000", SAMPLE_URL.format(number)],
        capture_output=True, timeout=10, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    data = result.stdout
    if len(data) < 32 or not (data.startswith(b"ID3") or data[0] == 0xff and data[1] & 0xe0 == 0xe0):
        raise ValueError("The built-in alert sample is unavailable.")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as output:
        temp = Path(output.name)
        output.write(data)
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def local_sample(directory, name):
    if not local_reference(name, AUDIO_TYPES):
        raise ValueError("Choose a WAV, MP3, or OGG inside this game's filter folder.")
    root = directory.resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"Audio file not found in this game's filter folder: {name}")
    return path


def import_clip(source, directory):
    """Install one selected clip without replacing a file or modifying its source."""
    suffix = source.suffix.lower()
    if suffix not in AUDIO_TYPES:
        raise ValueError("Choose a WAV, MP3, or OGG clip.")
    with source.open("rb") as file:
        data = file.read(16 * 1024 * 1024 + 1)
    if not data or len(data) > 16 * 1024 * 1024:
        raise ValueError("Choose a non-empty audio clip smaller than 16 MB.")
    name = re.sub(r"[^a-zA-Z0-9 _-]+", "_", source.stem).strip()[:48] or "Alert"
    relative = Path("Evi Alerts") / f"{name}-{sha256(data).hexdigest()[:16]}{suffix}"
    root = directory.resolve()
    destination = (root / relative).resolve()
    if not destination.is_relative_to(root):
        raise ValueError("The Evi Alerts folder must stay inside this game's filter folder.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as output:
        temp = Path(output.name)
        output.write(data)
    try:
        # On Windows, rename keeps any existing destination intact.
        temp.rename(destination)
    except FileExistsError:
        with destination.open("rb") as existing:
            same = existing.read(len(data) + 1) == data
        if not same:
            raise ValueError("A clip already exists at that destination.") from None
    finally:
        temp.unlink(missing_ok=True)
    return relative.as_posix()


class AlertPlayer:
    def __init__(self):
        self.mci = ct.windll.winmm
        self.process = None
        self.open = False
        self.alias = f"eviAlert{id(self):x}"

    def command(self, command, buffer_size=0):
        response = ct.create_unicode_buffer(buffer_size) if buffer_size else None
        error = self.mci.mciSendStringW(command, response, buffer_size, None)
        if error:
            message = ct.create_unicode_buffer(180)
            self.mci.mciGetErrorStringW(error, message, len(message))
            raise OSError(message.value or f"Windows audio error {error}.")
        return response.value.strip() if response is not None else None

    def play(self, file, volume):
        self.stop()
        loudness = max(0, min(100, round(volume / 3)))
        try:
            self.command(f'open "{file}" type mpegvideo alias {self.alias}')
            self.open = True
            self.command(f"setaudio {self.alias} volume to {loudness * 10}")
            self.command(f"play {self.alias}")
        except OSError as error:
            self.stop()
            if player := shutil.which("ffplay"):
                self.process = subprocess.Popen(
                    [player, "-v", "error", "-nodisp", "-autoexit", "-volume", str(loudness), "-i", str(file)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            else:
                detail = ("Try a WAV or MP3 clip, or enable an OGG decoder on this PC."
                          if file.suffix.lower() == ".ogg" else str(error))
                raise OSError(f"Windows could not preview this clip. {detail}") from error

    def playing(self):
        if self.process is not None:
            return self.process.poll() is None
        return self.open and self.command(f"status {self.alias} mode", 64) in ("playing", "seeking")

    def stop(self):
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
            self.process = None
        if self.open:
            self.open = False
            try:
                self.command(f"close {self.alias}")
            except OSError:
                pass
