import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn

# Prevent uvicorn crash when running with PyInstaller --noconsole (stdout/stderr are None)
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _get_data_dir() -> Path:
    """Always use a writable per-user AppData folder when running as a frozen Windows EXE."""
    if getattr(sys, "frozen", False):
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "NexoraPOS"
        base.mkdir(parents=True, exist_ok=True)
        return base
    return Path(__file__).resolve().parent


DATA_DIR = _get_data_dir()

# Ensure bundled root is importable under PyInstaller (--onedir and --onefile)
if getattr(sys, "frozen", False):
    os.chdir(str(DATA_DIR))
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass and meipass not in sys.path:
        sys.path.insert(0, meipass)

# Configure lightweight file logging for troubleshooting silent --noconsole launches
LOG_FILE = DATA_DIR / "launcher.log"
logging.basicConfig(
    filename=str(LOG_FILE),
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)

from backend.database import engine  # noqa: E402
from backend.main import app  # noqa: E402

_SERVER_REF = None
_SHUTDOWN_LOCK = threading.Lock()
_SHUTDOWN_STARTED = False

# Desktop lifecycle tracking (heartbeat + unload beacon from frontend)
_CLIENT_CONNECTED = False
_LAST_HEARTBEAT = 0.0
_CLOSING_AT: float | None = None
_BROWSER_PROC: subprocess.Popen | None = None


@app.post("/api/desktop/ping", include_in_schema=False)
def _desktop_ping():
    global _CLIENT_CONNECTED, _LAST_HEARTBEAT, _CLOSING_AT
    _CLIENT_CONNECTED = True
    _LAST_HEARTBEAT = time.monotonic()
    _CLOSING_AT = None
    return {"ok": True}


@app.post("/api/desktop/closing", include_in_schema=False)
def _desktop_closing():
    global _CLOSING_AT
    _CLOSING_AT = time.monotonic()
    return {"ok": True}


def _show_error_box(title: str, message: str) -> None:
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, title, 0x10)
        except Exception:
            pass


def _set_windows_app_id() -> None:
    """Assign a dedicated AppUserModelID so Windows Taskbar shows Nexora's own icon."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Nexora.Homeopathic.POS.3.6")
    except Exception:
        pass


def _get_resource_path(*parts: str) -> Path:
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidate = Path(meipass).joinpath(*parts)
            if candidate.exists():
                return candidate
        exe_candidate = Path(sys.executable).resolve().parent.joinpath(*parts)
        if exe_candidate.exists():
            return exe_candidate
    return Path(__file__).resolve().parent.joinpath(*parts)


def _get_app_icon_path() -> str | None:
    candidates = [
        _get_resource_path("assets", "app-icon.ico"),
        _get_resource_path("frontend", "favicon.ico"),
        Path(sys.executable).resolve().parent / "app-icon.ico",
    ]
    for path in candidates:
        if path.exists():
            return str(path)
    return None


def _get_browser_profile_dir() -> str:
    base = DATA_DIR / "BrowserProfile"
    base.mkdir(parents=True, exist_ok=True)
    return str(base)


def _is_port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.35):
            return True
    except OSError:
        return False


def _is_nexora_running_on_port(port: int) -> bool:
    """Verify the service on `port` is actually Nexora POS and not an unrelated app."""
    if not _is_port_open(port):
        return False
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=0.8) as resp:
            if resp.status == 200:
                body = resp.read().decode("utf-8", errors="ignore")
                data = json.loads(body)
                return isinstance(data, dict) and (
                    data.get("status") == "ok" or "nexora" in body.lower()
                )
    except Exception:
        return False
    return False


def _pick_free_port(preferred: int = 8000) -> int:
    for candidate in range(preferred, preferred + 50):
        if not _is_port_open(candidate):
            return candidate
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_server(port: int, timeout: float = 20.0) -> bool:
    """Wait until FastAPI is ready so favicon.ico and index.html load cleanly on first request."""
    health_url = f"http://127.0.0.1:{port}/api/health"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=0.6) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


def _find_nexora_windows() -> list[int]:
    """Return visible top-level Win32 window handles whose title matches Nexora POS."""
    if sys.platform != "win32":
        return []
    handles: list[int] = []
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value
            if "Nexora" in title or "Homeopathic" in title:
                handles.append(int(hwnd))
            return True

        user32.EnumWindows(EnumWindowsProc(callback), 0)
    except Exception:
        pass
    return handles


def _focus_existing_window() -> bool:
    """Restore and bring an already-open Nexora window to the foreground."""
    if sys.platform != "win32":
        return False
    handles = _find_nexora_windows()
    if not handles:
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        SW_RESTORE = 9
        hwnd = handles[0]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def _apply_windows_app_icon() -> None:
    """Force app-icon.ico onto the launched Edge/Chrome --app window and bring it to front."""
    if sys.platform != "win32":
        return
    icon_path = _get_app_icon_path()

    try:
        import ctypes

        user32 = ctypes.windll.user32
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        LR_DEFAULTSIZE = 0x0040
        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1
        GCLP_HICON = -14
        GCLP_HICONSM = -34
        SW_SHOWMAXIMIZED = 3

        hicon_small = (
            user32.LoadImageW(None, icon_path, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
            if icon_path
            else None
        )
        hicon_big = (
            user32.LoadImageW(None, icon_path, IMAGE_ICON, 48, 48, LR_LOADFROMFILE | LR_DEFAULTSIZE)
            if icon_path
            else None
        )

        applied_count = 0
        focused_once = False
        for _ in range(35):
            handles = _find_nexora_windows()
            if handles:
                for hwnd in handles:
                    if not focused_once:
                        try:
                            user32.ShowWindow(hwnd, SW_SHOWMAXIMIZED)
                            user32.SetForegroundWindow(hwnd)
                            focused_once = True
                        except Exception:
                            pass
                    if hicon_small:
                        user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon_small)
                    if hicon_big:
                        user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon_big)
                    try:
                        if hasattr(user32, "SetClassLongPtrW"):
                            if hicon_big:
                                user32.SetClassLongPtrW(hwnd, GCLP_HICON, hicon_big)
                            if hicon_small:
                                user32.SetClassLongPtrW(hwnd, GCLP_HICONSM, hicon_small)
                    except Exception:
                        pass
                applied_count += 1
                if applied_count >= 5:
                    break
            time.sleep(0.35)
    except Exception:
        pass


def _find_app_browser() -> str | None:
    """Find Edge, Chrome, or Brave executable on Windows to open in standalone --app mode."""
    candidates = [
        shutil.which("msedge"),
        shutil.which("chrome"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return None


def _terminate_browser_tree(proc: subprocess.Popen | None) -> None:
    """Terminate any lingering background child processes spawned by our isolated browser profile."""
    if proc is None:
        return
    try:
        if proc.poll() is None:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=3,
                )
            else:
                proc.terminate()
    except Exception:
        pass


def _shutdown_app(reason: str = "window_closed") -> None:
    """Stop uvicorn cleanly, release SQLite handles, and exit with zero ghost process."""
    global _SHUTDOWN_STARTED
    with _SHUTDOWN_LOCK:
        if _SHUTDOWN_STARTED:
            return
        _SHUTDOWN_STARTED = True

    logging.info("Shutting down Nexora POS (%s)", reason)

    # Terminate any lingering background Edge/Chrome helper process from our isolated profile
    _terminate_browser_tree(_BROWSER_PROC)

    # Release SQLite WAL/SHM file handles cleanly
    try:
        engine.dispose()
    except Exception:
        pass

    # Ask uvicorn to exit gracefully so main() returns and PyInstaller cleans up temp handles
    try:
        if _SERVER_REF is not None:
            _SERVER_REF.should_exit = True
    except Exception:
        pass

    # Failsafe hard-exit if uvicorn has a stuck keep-alive socket after 2.5 seconds
    def _failsafe_exit():
        time.sleep(2.5)
        os._exit(0)

    threading.Thread(target=_failsafe_exit, daemon=True).start()


def _watch_app_lifecycle(proc: subprocess.Popen | None) -> None:
    """
    Triple-safety watcher so closing the app window ALWAYS exits the EXE cleanly:
      1. Frontend unload beacon (/api/desktop/closing) with 2.5s grace period (ignores F5 refresh).
      2. Frontend heartbeat timeout (7s after last ping).
      3. Win32 window-visibility watcher (window was visible, then closed for 1.5s) + proc.poll().
    """
    start_time = time.monotonic()
    window_seen = False
    window_missing_since: float | None = None

    while not _SHUTDOWN_STARTED:
        time.sleep(0.4)
        now = time.monotonic()

        # 1. Frontend explicitly reported page/window close (allow 2.5s for F5 reload)
        if _CLOSING_AT is not None and (now - _CLOSING_AT) >= 2.5:
            _shutdown_app("frontend_unload_beacon")
            return

        # 2. Frontend heartbeat stopped for > 7 seconds
        if _CLIENT_CONNECTED and (now - _LAST_HEARTBEAT) >= 7.0:
            _shutdown_app("frontend_heartbeat_timeout")
            return

        # 3. Win32 visible-window tracking (handles Edge Startup Boost / background processes)
        if sys.platform == "win32":
            has_win = bool(_find_nexora_windows())
            if has_win:
                window_seen = True
                window_missing_since = None
            elif window_seen:
                if window_missing_since is None:
                    window_missing_since = now
                elif (now - window_missing_since) >= 1.5:
                    # Double-check frontend isn't mid-refresh
                    if not _CLIENT_CONNECTED or (now - _LAST_HEARTBEAT) >= 1.8:
                        _shutdown_app("win32_window_closed")
                        return

        # 4. Browser process exited directly (and no active Nexora window/client remains)
        if proc is not None and proc.poll() is not None:
            # Give 3 seconds after launch in case Edge handed off to an existing profile process
            if (now - start_time) > 3.0:
                has_win = bool(_find_nexora_windows()) if sys.platform == "win32" else False
                recent_ping = _CLIENT_CONNECTED and (now - _LAST_HEARTBEAT) < 3.5
                if not has_win and not recent_ping:
                    _shutdown_app("browser_process_exited")
                    return


def _launch_browser_window(browser: str, url: str) -> subprocess.Popen:
    profile_dir = _get_browser_profile_dir()
    # IMPORTANT: Do NOT pass CREATE_NO_WINDOW to a GUI browser process!
    return subprocess.Popen(
        [
            browser,
            f"--app={url}",
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-mode",
            "--disable-background-networking",
            "--no-service-autorun",
            "--disable-features=msEdgeStartupBoost,BackgroundMode",
            "--start-maximized",
            "--window-size=1366,820",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _open_app_window(port: int, url: str) -> None:
    global _BROWSER_PROC
    if not _wait_for_server(port):
        logging.error("FastAPI server failed to respond on %s within timeout.", url)
        _show_error_box(
            "Nexora Homeopathic POS",
            "Server start hone mein masla aaya. Please app dobara open karein.\n"
            f"Log file: {LOG_FILE}",
        )
        _shutdown_app("server_startup_timeout")
        return

    browser = _find_app_browser()
    proc: subprocess.Popen | None = None
    if browser:
        try:
            logging.info("Launching standalone app window via %s -> %s", browser, url)
            proc = _launch_browser_window(browser, url)
            _BROWSER_PROC = proc
            threading.Thread(target=_apply_windows_app_icon, daemon=True).start()
        except Exception as exc:
            logging.exception("Failed to launch browser %s: %s", browser, exc)
            proc = None

    if proc is None:
        logging.info("Falling back to default system browser for %s", url)
        webbrowser.open(url)

    # Start triple-safety watcher so closing the window ALWAYS shuts down the EXE cleanly
    _watch_app_lifecycle(proc)


def main() -> None:
    global _SERVER_REF
    _set_windows_app_id()
    preferred_port = int(os.getenv("PORT", "8000"))

    # If Nexora is already running on the preferred port, focus its window (or open one) and exit
    if _is_nexora_running_on_port(preferred_port):
        logging.info("Nexora is already running on port %d; focusing existing window.", preferred_port)
        if not _focus_existing_window():
            url = f"http://127.0.0.1:{preferred_port}"
            browser = _find_app_browser()
            if browser:
                try:
                    _launch_browser_window(browser, url)
                except Exception:
                    webbrowser.open(url)
            else:
                webbrowser.open(url)
        return

    # If preferred port is occupied by another app, automatically pick a free port
    port = _pick_free_port(preferred_port)
    url = f"http://127.0.0.1:{port}"
    logging.info("Starting Nexora POS backend on %s (data dir: %s)", url, DATA_DIR)

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        use_colors=False,
    )
    server = uvicorn.Server(config)
    _SERVER_REF = server
    threading.Thread(target=_open_app_window, args=(port, url), daemon=True).start()
    try:
        server.run()
    finally:
        try:
            engine.dispose()
        except Exception:
            pass
        logging.info("Nexora POS exited cleanly.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        logging.exception("Fatal startup error: %s", exc)
        _show_error_box(
            "Nexora Homeopathic POS — Startup Error",
            f"Application start nahi ho saki:\n{exc}\n\nDetails saved in:\n{LOG_FILE}",
        )
        sys.exit(1)
