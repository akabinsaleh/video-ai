"""Desktop window for Local Video Intelligence AI.

Runs the FastAPI server inside this process and shows the dashboard in its own native window (Edge
WebView2 through pywebview). No browser tab, no address to type. Nothing is reachable from other
devices: the server still listens on 127.0.0.1 only.

Start without a console:   pythonw -m app.desktop      (from the backend folder)
"""
from __future__ import annotations

import ctypes
import logging
import logging.handlers
import socket
import sys
import threading
import time
from pathlib import Path

from .core import config

PREFERRED_PORT = 8870
ICON = Path(__file__).parent / "assets" / "app.ico"
log = logging.getLogger("lvi.desktop")


def _setup_logging() -> Path:
    """Log to a file. Under pythonw there is no console, and stdout/stderr are None."""
    config.ensure_dirs()
    path = config.DATA_DIR / "app.log"
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=2_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if sys.stdout is None or sys.stderr is None:
        stream = open(path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115 - lives as long as the process
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream
    return path


def _is_ours(port: int) -> bool:
    """True when this app's server is already answering on `port`."""
    import httpx

    try:
        r = httpx.get(f"http://127.0.0.1:{port}/api/system", timeout=3.0)
        return r.status_code == 200 and r.json().get("app") == config.APP_NAME
    except (httpx.HTTPError, ValueError):
        return False


def _free_port(preferred: int) -> int:
    for candidate in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", candidate))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("No free port for the local server")


def _decorate_window() -> None:
    """Set the window icon and make sure the window is not minimized, using Win32 only."""
    try:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.restype = wintypes.HWND
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                                      wintypes.UINT]
        user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                               wintypes.UINT, wintypes.UINT, ctypes.c_void_p]
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
        hwnd = None
        for _ in range(50):
            hwnd = user32.FindWindowW(None, config.APP_NAME)
            if hwnd:
                break
            time.sleep(0.1)
        if not hwnd:
            return
        if user32.IsIconic(hwnd):
            user32.ShowWindowAsync(hwnd, 9)                      # SW_RESTORE, without waiting on the GUI thread
        for which, size in ((1, 32), (0, 16)):                   # ICON_BIG, ICON_SMALL
            icon = user32.LoadImageW(None, str(ICON), 1, size, size, 0x10)   # IMAGE_ICON, LR_LOADFROMFILE
            if icon:
                user32.SendMessageTimeoutW(hwnd, 0x0080, which, icon, 0x0002, 2000, None)   # WM_SETICON, abort if hung
    except Exception:  # noqa: BLE001 - cosmetic only
        log.info("window icon not applied", exc_info=True)


def main() -> None:
    log_path = _setup_logging()
    try:
        _run()
    except Exception:  # noqa: BLE001 - there is no console to show a traceback in
        log.exception("desktop app crashed")
        ctypes.windll.user32.MessageBoxW(
            0, f"Local Video Intelligence AI could not start.\n\nDetails are in:\n{log_path}", config.APP_NAME, 0x10)
        raise


def _run() -> None:
    import uvicorn
    import webview

    # Give the window its own taskbar identity instead of grouping under Python.
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LocalVideoIntelligence.Desktop")
    except (AttributeError, OSError):
        pass

    server = None
    server_thread = None
    port = PREFERRED_PORT
    if _is_ours(port):
        # Already running. If its window exists, bring that to the front instead of opening a second one
        # (a second window would die when the first, which owns the server, is closed).
        user32 = ctypes.windll.user32
        existing = user32.FindWindowW(None, config.APP_NAME)
        if existing:
            user32.ShowWindow(existing, 9)          # SW_RESTORE
            user32.SetForegroundWindow(existing)
            log.info("already running; focused the existing window")
            return
        log.info("server already running on %d without a window; opening a window on it", port)
    else:
        port = _free_port(PREFERRED_PORT)
        from .main import app  # imported late so logging is configured first

        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, access_log=False))
        server_thread = threading.Thread(target=server.run, name="lvi-server", daemon=True)
        server_thread.start()
        deadline = time.time() + 40
        while not _is_ours(port):
            if time.time() > deadline:
                raise RuntimeError("The local server did not start within 40 seconds")
            time.sleep(0.25)
        log.info("server started on %d", port)

    webview.settings["ALLOW_DOWNLOADS"] = True
    window = webview.create_window(config.APP_NAME, f"http://127.0.0.1:{port}/", width=1500, height=950,
                                   min_size=(980, 640), background_color="#0d0e10")

    def on_shown() -> None:
        # Never touch the .NET window object from here. This handler runs off the GUI thread, and a
        # cross-thread call into the form while holding Python's lock deadlocks the whole app at
        # startup (window stays grey, "Not Responding"). Plain Win32 calls through ctypes are safe:
        # ctypes releases the lock while it waits.
        threading.Thread(target=_decorate_window, name="lvi-window", daemon=True).start()

    def on_closing() -> bool:
        if server is None:
            return True
        from .core import jobs

        if jobs.queue_depth() == 0:
            return True
        return bool(window.create_confirmation_dialog(
            "Work in progress",
            "A video is still being analysed or rendered.\n\n"
            "Close and stop it? Analysis continues from its last finished stage the next time you press Retry."))

    window.events.shown += on_shown
    window.events.closing += on_closing
    webview.start()

    if server is not None and server_thread is not None:
        server.should_exit = True
        server_thread.join(timeout=10)   # lets the shutdown hook run (unloads the model from VRAM)
    log.info("window closed")


if __name__ == "__main__":
    main()
