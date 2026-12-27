"""Coordinate Evi Market window ownership and version handoff on Windows."""

from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes as wt
from hashlib import sha256
import json
import os
from pathlib import Path

from market_currency_settings import STATE_DIR, atomic_write


# Keep increasing this release number for packaged updates. The source stamp
# also distinguishes successive local edits within a release.
APP_BUILD = 2026122702
APP_MUTEX = r"Local\EviMarketAdaptiveSettings"
EXIT_WAIT_MS = 7000
WM_CLOSE = 0x0010


def build_identity(directory):
    files = sorted((*directory.glob("evi_*.py"), directory / "refresh_market_filter.py",
                    directory / "market_currency_settings.py"))
    digest = sha256()
    stamp = 0
    for file in files:
        if file.is_file():
            digest.update(file.name.encode("utf-8") + b"\0" + file.read_bytes())
            stamp = max(stamp, file.stat().st_mtime_ns)
    return APP_BUILD, stamp, digest.hexdigest()


def newer_than(candidate, current):
    build, stamp, digest = candidate
    old_build, old_stamp, old_digest = current
    return build > old_build or (build == old_build and digest != old_digest and stamp > old_stamp)


def winapi():
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    user = ct.WinDLL("user32", use_last_error=True)
    declarations = (
        (kernel, "CreateMutexW", wt.HANDLE, (ct.c_void_p, wt.BOOL, wt.LPCWSTR)),
        (kernel, "CreateEventW", wt.HANDLE, (ct.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR)),
        (kernel, "SetEvent", wt.BOOL, (wt.HANDLE,)),
        (kernel, "CloseHandle", wt.BOOL, (wt.HANDLE,)),
        (kernel, "WaitForSingleObject", wt.DWORD, (wt.HANDLE, wt.DWORD)),
        (kernel, "ReleaseMutex", wt.BOOL, (wt.HANDLE,)),
        (kernel, "OpenProcess", wt.HANDLE, (wt.DWORD, wt.BOOL, wt.DWORD)),
        (kernel, "QueryFullProcessImageNameW", wt.BOOL, (wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD))),
        (kernel, "GetProcessTimes", wt.BOOL, (wt.HANDLE, *[ct.POINTER(wt.FILETIME)] * 4)),
        (kernel, "ProcessIdToSessionId", wt.BOOL, (wt.DWORD, ct.POINTER(wt.DWORD))),
        (user, "FindWindowW", wt.HWND, (wt.LPCWSTR, wt.LPCWSTR)),
        (user, "GetAncestor", wt.HWND, (wt.HWND, wt.UINT)),
        (user, "GetWindowThreadProcessId", wt.DWORD, (wt.HWND, ct.POINTER(wt.DWORD))),
        (user, "PostMessageW", wt.BOOL, (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)),
        (user, "ShowWindowAsync", wt.BOOL, (wt.HWND, ct.c_int)),
        (user, "SetForegroundWindow", wt.BOOL, (wt.HWND,)),
    )
    for library, name, result, arguments in declarations:
        fn = getattr(library, name)
        fn.restype, fn.argtypes = result, arguments
    return kernel, user


def owner_created(kernel, handle):
    started, finished, system, user = (wt.FILETIME() for _ in range(4))
    if not kernel.GetProcessTimes(handle, ct.byref(started), ct.byref(finished), ct.byref(system), ct.byref(user)):
        raise ct.WinError(ct.get_last_error())
    return (started.dwHighDateTime << 32) | started.dwLowDateTime


def window_pid(user, window):
    pid = wt.DWORD()
    if window:
        user.GetWindowThreadProcessId(window, ct.byref(pid))
    return pid.value


def activate(user, main_title, settings_title):
    window = user.FindWindowW(None, settings_title) or user.FindWindowW(None, main_title)
    if window:
        user.ShowWindowAsync(window, 9)
        user.SetForegroundWindow(window)


def previous_state(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        build, stamp, digest = value["identity"]
        if (type(build) is int and type(stamp) is int and isinstance(digest, str) and
                type(value["window"]) is int and type(value["pid"]) is int and type(value["created"]) is int):
            return value
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def close_previous(kernel, user, window, pid, created=None):
    previous = kernel.OpenProcess(0x101000, False, pid)
    if not previous:
        return
    try:
        if kernel.WaitForSingleObject(previous, 0) != 0x102 or (
            created is not None and owner_created(kernel, previous) != created
        ):
            return
        if created is None:
            # Legacy builds do not publish a record. The legacy mutex plus an
            # exact Evi title and Python image identify a window to close gently.
            executable = ct.create_unicode_buffer(32768)
            size = wt.DWORD(len(executable))
            if (not kernel.QueryFullProcessImageNameW(previous, 0, executable, ct.byref(size)) or
                    Path(executable.value).name.lower() not in ("python.exe", "pythonw.exe")):
                return
        if window_pid(user, window) != pid or not user.PostMessageW(window, WM_CLOSE, 0, 0):
            raise OSError("Could not close the older Evi Market window.")
        if kernel.WaitForSingleObject(previous, EXIT_WAIT_MS) != 0:
            raise OSError("The older Evi Market is still closing. Retry when it has exited.")
    finally:
        kernel.CloseHandle(previous)


class WindowLease:
    def __init__(self, kernel, user, path, identity, release_startup, settings_event):
        self.kernel, self.user = kernel, user
        self.path, self.identity = path, identity
        self.release_startup = release_startup
        self.settings_event = settings_event

    def settings_requested(self):
        return self.kernel.WaitForSingleObject(self.settings_event, 0) == 0

    def register(self, window):
        handle = self.kernel.OpenProcess(0x1000, False, os.getpid())
        if not handle:
            raise ct.WinError(ct.get_last_error())
        try:
            native = self.user.GetAncestor(window, 2) or window
            if window_pid(self.user, native) != os.getpid():
                raise OSError("Could not register the Evi Market window.")
            data = {"identity": self.identity, "pid": os.getpid(), "window": native,
                    "created": owner_created(self.kernel, handle)}
            atomic_write(self.path, json.dumps(data))
            self.release_startup()
        finally:
            self.kernel.CloseHandle(handle)


@contextmanager
def window_lease(identity, *, mutex_name=APP_MUTEX, folder=STATE_DIR,
                 main_title="Shujin Lootfilter", settings_title="Shujin Lootfilter Settings",
                 open_settings=False):
    """Yield an exclusive window lease, or None when an equal/newer window owns it."""
    kernel, user = winapi()
    session = wt.DWORD()
    if not kernel.ProcessIdToSessionId(os.getpid(), ct.byref(session)):
        raise ct.WinError(ct.get_last_error())
    path = folder / f"settings-window-{session.value}.json"
    gate = kernel.CreateMutexW(None, False, mutex_name + "-Startup")
    if not gate:
        raise ct.WinError(ct.get_last_error())
    acquired = False
    presence = None
    settings_event = kernel.CreateEventW(None, False, False, mutex_name + "-OpenSettings")
    if not settings_event:
        kernel.CloseHandle(gate)
        raise ct.WinError(ct.get_last_error())
    try:
        acquired = kernel.WaitForSingleObject(gate, EXIT_WAIT_MS + 2000) in (0, 0x80)
        if not acquired:
            raise OSError("Another Evi Market version is still starting.")
        ct.set_last_error(0)
        presence = kernel.CreateMutexW(None, False, mutex_name)
        already_running = ct.get_last_error() == 183
        if not presence:
            raise ct.WinError(ct.get_last_error())
        if already_running:
            # Drop our reference or the old presence mutex would remain alive after exit.
            kernel.CloseHandle(presence)
            presence = None
            record = previous_state(path)
            if record and window_pid(user, record["window"]) != record["pid"]:
                record = None
            legacy_window = (user.FindWindowW(None, main_title) or user.FindWindowW(None, "Evi Market Adaptive")
                             if record is None else None)
            if legacy_window or record and newer_than(identity, record["identity"]):
                if record:
                    close_previous(kernel, user, record["window"], record["pid"], record["created"])
                elif pid := window_pid(user, legacy_window):
                    close_previous(kernel, user, legacy_window, pid)
                # Recheck ownership while the startup gate is still held.
                ct.set_last_error(0)
                presence = kernel.CreateMutexW(None, False, mutex_name)
                existing = ct.get_last_error() == 183
                if not presence:
                    raise ct.WinError(ct.get_last_error())
                if existing:
                    kernel.CloseHandle(presence)
                    presence = None
            if presence is None:
                if open_settings:
                    kernel.SetEvent(settings_event)
                activate(user, main_title, settings_title)

        def release_startup():
            nonlocal acquired
            if acquired:
                kernel.ReleaseMutex(gate)
                acquired = False

        lease = WindowLease(kernel, user, path, identity, release_startup, settings_event) if presence else None
        if lease is None:
            release_startup()
        yield lease
    finally:
        if acquired:
            kernel.ReleaseMutex(gate)
        kernel.CloseHandle(gate)
        kernel.CloseHandle(settings_event)
        if presence:
            kernel.CloseHandle(presence)
