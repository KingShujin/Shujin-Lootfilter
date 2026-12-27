"""Apply updated Evi Market Adaptive rules after a completed PoE 2 hideout arrival."""

import argparse
import ctypes as ct
from ctypes import wintypes as wt
import csv
from dataclasses import dataclass
import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
import subprocess
import time
from uuid import uuid4

from market_currency_settings import FILTER_NAME, MANAGED_FILTER_NAMES, STATE_DIR, atomic_write

PREFERENCES = STATE_DIR / "reload-settings.json"
REQUEST = STATE_DIR / "reload-request.json"
STATUS = STATE_DIR / "reload-status.json"
SELECTION = STATE_DIR / "filter-selection.json"
TASK_NAME = "Evi Market Adaptive - Reload in Hideout"
CLIENT_LINE = re.compile(r"^\S+ \S+ (\d+) \S+ \[(?:DEBUG|INFO|WARN|ERROR) Client (\d+)\] (.*)$")
AREA = re.compile(r'^Generating level \d+ area "([^"]+)"')
LOGIN_OR_TRAVEL = ("Connecting to instance server", "Got Instance Details from login server",
                   "Abnormal disconnect", "Logout", "[LOGIN]", "Disconnected from")
MIN_ARRIVAL_AGE = 175
CHAT_KEYS = {0x0D, 0x6F, 0xBF}
ESCAPE = 0x1B
MAX_READ = 128 * 1024
CLIENTS = {"pathofexile.exe", "pathofexilesteam.exe", "pathofexile_x64.exe",
           "pathofexile_x64steam.exe", "pathofexileegs.exe", "pathofexile_x64egs.exe"}


@dataclass
class Arrival:
    pid: int = 0
    area: str = ""
    completed: int = 0
    started: int = 0

    def ingest(self, lines):
        for line in lines:
            match = CLIENT_LINE.match(line)
            if not match:
                continue
            tick, pid, text = match.groups()
            # Chat lines and notifications cannot masquerade as zone lifecycle messages.
            if text.startswith(LOGIN_OR_TRAVEL):
                if int(pid) == self.pid:
                    self.area, self.completed = "", 0
            elif area := AREA.match(text):
                self.pid, self.area, self.completed, self.started = int(pid), area[1], 0, int(tick)
            elif int(pid) == self.pid and text.startswith("[LOADING SCREEN] (") and "Duration =" in text:
                if self.area.startswith("Hideout"):
                    self.completed = int(tick)

    def safe(self, pid, now, watch_started, chat_tick):
        return (bool(self.completed) and self.pid == pid and self.area.startswith("Hideout")
                and MIN_ARRIVAL_AGE <= elapsed(now, self.completed) < 0x80000000
                and elapsed(now, watch_started) >= elapsed(now, self.completed)
                and (chat_tick is None or elapsed(now, chat_tick) > elapsed(now, self.started)))


def elapsed(now, before):
    return (now - before) & 0xffffffff


class LogTail:
    def __init__(self, path):
        self.path, self.offset, self.identity, self.pending = path, None, None, b""
        self.arrival = Arrival()

    def read(self):
        with self.path.open("rb") as stream:
            stat = self.path.stat()
            identity = (stat.st_ino, stat.st_ctime_ns)
            if (self.offset is None or stat.st_size < self.offset
                    or identity != self.identity or stat.st_size - self.offset > MAX_READ):
                self.arrival, self.pending = Arrival(), b""
                self.offset = max(0, stat.st_size - MAX_READ)
            self.identity = identity
            stream.seek(self.offset)
            chunk = stream.read(MAX_READ)
            self.offset = stream.tell()
        *lines, self.pending = (self.pending + chunk).split(b"\n")
        self.pending = self.pending[-8192:]
        self.arrival.ingest(line.decode("utf-8", "replace").rstrip("\r") for line in lines)
        return self.arrival


class KeyboardEvent(ct.Structure):
    _fields_ = [("vk", wt.DWORD), ("scan", wt.DWORD), ("flags", wt.DWORD),
                ("tick", wt.DWORD), ("extra", ct.c_size_t)]


HookCallback = ct.WINFUNCTYPE(ct.c_ssize_t, ct.c_int, wt.WPARAM, wt.LPARAM)
RELOAD_INPUT_TAG = 0x455649


class KeyboardInput(ct.Structure):
    _fields_ = [("vk", wt.WORD), ("scan", wt.WORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("extra", ct.c_size_t)]


class MouseInput(ct.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG), ("data", wt.DWORD),
                ("flags", wt.DWORD), ("time", wt.DWORD), ("extra", ct.c_size_t)]


class InputUnion(ct.Union):
    _fields_ = [("keyboard", KeyboardInput), ("mouse", MouseInput)]


class Input(ct.Structure):
    _fields_ = [("type", wt.DWORD), ("payload", InputUnion)]


def key(vk=0, char=0, up=False):
    flags = (4 if char else 0) | (2 if up else 0)
    return Input(1, InputUnion(keyboard=KeyboardInput(vk, char, flags, 0, RELOAD_INPUT_TAG)))


class Windows:
    def __init__(self):
        self.user = ct.WinDLL("user32", use_last_error=True)
        self.kernel = ct.WinDLL("kernel32", use_last_error=True)
        self.user.GetForegroundWindow.restype = wt.HWND
        self.user.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
        self.user.PeekMessageW.argtypes = [ct.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
        self.user.SetWindowsHookExW.argtypes = [ct.c_int, HookCallback, wt.HINSTANCE, wt.DWORD]
        self.user.SetWindowsHookExW.restype = wt.HHOOK
        self.user.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
        self.user.MsgWaitForMultipleObjectsEx.argtypes = [
            wt.DWORD, ct.c_void_p, wt.DWORD, wt.DWORD, wt.DWORD]
        self.user.CallNextHookEx.argtypes = [wt.HHOOK, ct.c_int, wt.WPARAM, wt.LPARAM]
        self.user.CallNextHookEx.restype = ct.c_ssize_t
        self.kernel.GetModuleHandleW.argtypes = [wt.LPCWSTR]
        self.kernel.GetModuleHandleW.restype = wt.HINSTANCE
        self.user.SendInput.argtypes = [wt.UINT, ct.POINTER(Input), ct.c_int]
        self.kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        self.kernel.OpenProcess.restype = wt.HANDLE
        self.kernel.QueryFullProcessImageNameW.argtypes = [
            wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD)]
        self.kernel.CloseHandle.argtypes = [wt.HANDLE]
        self.kernel.GetTickCount.restype = wt.DWORD
        self.game_pid = 0
        self.chat_tick = None
        self.callback = HookCallback(self.on_key)
        self.hook = None

    def configure_chat_guard(self, enabled):
        if enabled and not self.hook:
            self.hook = self.user.SetWindowsHookExW(
                13, self.callback, self.kernel.GetModuleHandleW(None), 0)
            if not self.hook:
                raise OSError(ct.get_last_error(), "Unable to monitor the game's chat-opening keys")
            return True
        if not enabled and self.hook:
            self.user.UnhookWindowsHookEx(self.hook)
            self.hook = None
            self.chat_tick = None
        return False

    def on_key(self, code, message, event):
        if code == 0 and message in (0x0100, 0x0104):
            key_event = ct.cast(event, ct.POINTER(KeyboardEvent)).contents
            # Track only the game's chat and cancel gestures. Never retain keystrokes or text.
            if ((key_event.vk in CHAT_KEYS or key_event.vk == ESCAPE)
                    and key_event.extra != RELOAD_INPUT_TAG and self.game_pid
                    and self.foreground()[1] == self.game_pid):
                self.chat_tick = None if key_event.vk == ESCAPE else key_event.tick
        return self.user.CallNextHookEx(None, code, message, event)

    def pump_messages(self):
        message = wt.MSG()
        while self.user.PeekMessageW(ct.byref(message), None, 0, 0, 1):
            self.user.TranslateMessage(ct.byref(message))
            self.user.DispatchMessageW(ct.byref(message))

    def wait(self, seconds):
        # A sleeping low-level hook thread delays normal keyboard events.
        deadline = time.monotonic() + seconds
        while (remaining := deadline - time.monotonic()) > 0:
            timeout = max(1, int(remaining * 1000))
            self.user.MsgWaitForMultipleObjectsEx(0, None, timeout, 0x04ff, 0x0004)
            self.pump_messages()

    def foreground(self):
        handle = self.user.GetForegroundWindow()
        pid = wt.DWORD()
        if handle:
            self.user.GetWindowThreadProcessId(handle, ct.byref(pid))
        return handle, pid.value

    def image(self, pid):
        handle = self.kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return None
        try:
            size = wt.DWORD(32768)
            buffer = ct.create_unicode_buffer(size.value)
            if self.kernel.QueryFullProcessImageNameW(handle, 0, buffer, ct.byref(size)):
                return Path(buffer.value)
        finally:
            self.kernel.CloseHandle(handle)
        return None

    def modifiers_down(self):
        return any(self.user.GetAsyncKeyState(k) & 0x8000 for k in (16, 17, 18, 91, 92))

    def reload(self, expected, safe_to_start):
        # Recheck the area, focus, and chat shortcut immediately before opening chat.
        if not safe_to_start():
            return False
        command = [key(13), key(13, up=True)]
        for char in "/reloaditemfilter":
            command.extend((key(char=ord(char)), key(char=ord(char), up=True)))
        command.extend((key(13), key(13, up=True)))
        batch = (Input * len(command))(*command)
        if self.foreground() != expected:
            return False
        return self.user.SendInput(len(batch), batch, ct.sizeof(Input)) == len(batch)


def filter_signature(path):
    rules = [line for line in path.read_bytes().splitlines()
             if line.strip() and not line.lstrip().startswith(b"#")]
    return hashlib.sha256(b"\n".join(rules)).hexdigest()


def request_filter_reload(path, *, force=False):
    """Request a guarded in-game reload for the specific filter just written."""
    atomic_write(REQUEST, json.dumps({
        "filter": str(path.resolve()), "signature": filter_signature(path), "id": uuid4().hex, "force": force,
    }))


def matching_reload_request(path, signature, last_request, request):
    request_id = request.get("id")
    target = request.get("filter")
    if not isinstance(target, str) or not isinstance(request_id, str) or request_id == last_request:
        return False
    published = Path(target)
    names = {name.casefold() for name in MANAGED_FILTER_NAMES}
    return (signature is not None and request.get("signature") == signature
            and published.parent == path.parent and published.name.casefold() in names
            and path.name.casefold() in names)


def selected_managed_filter(directory):
    value = selected_filter_value(directory)
    names = {name.casefold(): name for name in MANAGED_FILTER_NAMES}
    name = names.get(value.casefold())
    return directory / name if name else None


FILTER_SETTING = re.compile(r"(?im)^(item_filter[ \t]*=[ \t]*)([^\r\n]*)(?=\r?$)")
LOADED_FILTER_SETTING = re.compile(r"(?im)^item_filter_loaded_successfully[ \t]*=[ \t]*([^\r\n]*)")


def selected_filter_value(directory):
    config = (directory / "poe2_production_Config.ini").read_text(encoding="utf-8-sig", errors="replace")
    match = FILTER_SETTING.search(config)
    return match[2].strip() if match else ""


def filter_load_mismatch(directory):
    try:
        config = (directory / "poe2_production_Config.ini").read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return False
    selected, loaded = FILTER_SETTING.search(config), LOADED_FILTER_SETTING.search(config)
    return bool(selected and loaded and selected[2].strip().casefold() == FILTER_NAME.casefold()
                and loaded[1].strip().casefold() != FILTER_NAME.casefold())


def client_filter_status(directory):
    try:
        text = (directory / "poe2_production_Config.ini").read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return "Unavailable", "Unavailable", "Unknown"
    selected, loaded = FILTER_SETTING.search(text), LOADED_FILTER_SETTING.search(text)
    hidden = re.search(r"(?im)^hide_all_filtered_ground_items[ \t]*=[ \t]*(true|false)(?=[ \t]*\r?$)", text)
    return (selected[2].strip() if selected and selected[2].strip() else "None",
            loaded[1].strip() if loaded and loaded[1].strip() else "Unknown",
            ("On" if hidden[1].casefold() == "true" else "Off") if hidden else "Unknown")


def request_evi_selection(directory):
    current = selected_filter_value(directory)
    if current.casefold() == FILTER_NAME.casefold():
        SELECTION.unlink(missing_ok=True)
        return
    atomic_write(SELECTION, json.dumps({"directory": str(directory), "previous": current, "id": uuid4().hex}))


def client_running():
    try:
        result = subprocess.run(["tasklist.exe", "/FO", "CSV", "/NH"], capture_output=True,
                                encoding="oem", errors="replace", timeout=4, check=True,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        return any(row and row[0].casefold() in CLIENTS for row in csv.reader(result.stdout.splitlines()))
    except (OSError, subprocess.SubprocessError):
        return True


def apply_pending_selection(directory):
    request = read_json(SELECTION)
    if not isinstance(request, dict) or request.get("directory") != str(directory):
        return
    config_path = directory / "poe2_production_Config.ini"
    original = config_path.read_bytes()
    try:
        config = original.decode("utf-8")
    except UnicodeError:
        return
    match = FILTER_SETTING.search(config)
    current = match[2].strip() if match else ""
    if current.casefold() == FILTER_NAME.casefold() or current != request.get("previous"):
        if read_json(SELECTION) == request:
            SELECTION.unlink(missing_ok=True)
        return
    if not (directory / FILTER_NAME).is_file() or client_running():
        return
    if match:
        updated = FILTER_SETTING.sub(lambda entry: entry[1] + FILTER_NAME, config, count=1)
    else:
        section = re.search(r"(?im)^\[UI\]([^\S\r\n]*)(\r?\n)", config)
        if not section:
            return
        updated = config[:section.end()] + f"item_filter={FILTER_NAME}{section[2]}" + config[section.end():]
    if config_path.read_bytes() != original or read_json(SELECTION) != request:
        return
    atomic_write(config_path, updated)
    if read_json(SELECTION) == request:
        SELECTION.unlink(missing_ok=True)


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def watch(directory, client_log):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[RotatingFileHandler(STATE_DIR / "reload.log",
                                                      maxBytes=65536, backupCount=1)])
    system = Windows()
    watch_started = system.kernel.GetTickCount()
    tail = LogTail(client_log)
    signature, stat_key = None, None
    previous = read_json(STATUS)
    last_sent = previous.get("signature")
    last_request = previous.get("request_id")
    request_key, request = None, {}
    attempted = None
    last_status = None
    next_selection_check = 0

    def status(message):
        nonlocal last_status
        current = (message, last_sent, last_request)
        if current != last_status:
            atomic_write(STATUS, json.dumps({"message": message, "signature": last_sent, "request_id": last_request}))
            logging.info(message)
            last_status = current

    while True:
        try:
            system.pump_messages()
            if time.monotonic() >= next_selection_check:
                next_selection_check = time.monotonic() + 5
                apply_pending_selection(directory)
            arrival = tail.read()
            prefs = read_json(PREFERENCES)
            automatic = prefs.get("enabled") is True
            selected = selected_managed_filter(directory)
            filter_file = selected or directory / FILTER_NAME
            stamp = filter_file.stat()
            new_key = (filter_file, stamp.st_mtime_ns, stamp.st_size)
            if new_key != stat_key:
                signature, stat_key = filter_signature(filter_file), new_key
            try:
                request_stamp = REQUEST.stat()
                observed_request = (request_stamp.st_mtime_ns, request_stamp.st_size)
            except FileNotFoundError:
                observed_request = None
            if request_key != observed_request:
                request = read_json(REQUEST) if observed_request else {}
                request_key = observed_request
            manual = matching_reload_request(filter_file, signature, last_request, request)
            force = manual and request.get("force") is True
            if manual and signature == last_sent and not force:
                last_request = request["id"]
                manual = False
                status("A reload was already requested for this filter version.")
            enabled = automatic or manual
            if system.configure_chat_guard(enabled):
                watch_started = system.kernel.GetTickCount()
            system.game_pid = arrival.pid if enabled else 0
            if not enabled:
                status("Reload command sent. Automatic reload is off." if signature == last_sent and last_request
                       else "Automatic reload is off.")
            elif selected is None:
                status("Select Evi Market Adaptive in PoE 2 to enable automatic reload.")
            else:
                if signature == last_sent and not force:
                    status("Reload command sent. Waiting for the next filter change.")
                else:
                    foreground = system.foreground()
                    pid = foreground[1]
                    now = system.kernel.GetTickCount()
                    if not arrival.safe(pid, now, watch_started, system.chat_tick):
                        status("Filter ready. Waiting for a foreground hideout with chat clear.")
                    elif (pid, arrival.completed, signature, request.get("id") if force else None) != attempted:
                        exe = system.image(pid)
                        if exe and exe.name.casefold() in CLIENTS and exe.parent == client_log.parent.parent:
                            def still_safe():
                                system.pump_messages()
                                newest = tail.read()
                                now = system.kernel.GetTickCount()
                                return (newest.safe(pid, now, watch_started, system.chat_tick)
                                        and not system.modifiers_down()
                                        and system.foreground() == foreground
                                        and selected_managed_filter(directory) == filter_file)

                            if still_safe():
                                attempted = (pid, arrival.completed, signature, request.get("id") if force else None)
                                if system.reload(foreground, still_safe):
                                    last_sent = signature
                                    if manual:
                                        last_request = request["id"]
                                    status("Reload command sent. Waiting for the next filter change.")
                                else:
                                    status("Reload could not be sent. Waiting for another hideout arrival or filter update.")
        except OSError:
            status("Waiting for the PoE 2 client log, filter, and settings.")
        system.wait(0.12)


def apply_confirmed(directory, client_log):
    """Apply once in a hideout after the operator has confirmed chat is clear."""
    system = Windows()
    expected = system.foreground()
    _, pid = expected
    executable = system.image(pid) if pid else None
    selected = selected_managed_filter(directory)
    if (not executable or executable.name.casefold() not in CLIENTS
            or executable.parent != client_log.parent.parent or selected is None):
        return False
    tail = LogTail(client_log)
    system.configure_chat_guard(True)
    system.game_pid = pid
    try:
        def ready():
            system.pump_messages()
            area = tail.read()
            now = system.kernel.GetTickCount()
            return (area.safe(pid, now, area.completed, system.chat_tick)
                    and system.foreground() == expected and not system.modifiers_down()
                    and selected_managed_filter(directory) == selected)

        signature = filter_signature(selected)
        if not system.reload(expected, ready):
            return False
        atomic_write(STATUS, json.dumps({
            "message": "Reload command sent. Waiting for the next filter change.",
            "signature": signature,
            "request_id": read_json(STATUS).get("request_id"),
        }))
        return True
    finally:
        system.configure_chat_guard(False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--client-log", type=Path, required=True)
    parser.add_argument("--apply-confirmed", action="store_true",
                        help="Apply once in a hideout after confirming that the foreground game's chat is clear")
    args = parser.parse_args()
    paths = args.directory.resolve(), args.client_log.resolve()
    if args.apply_confirmed:
        return 0 if apply_confirmed(*paths) else 1
    watch(*paths)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
