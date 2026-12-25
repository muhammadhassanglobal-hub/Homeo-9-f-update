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

# Ensure bundled root is importable under PyInstaller --onefile
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    # Keep writable data directory in user's AppData when installed in Program Files
    exe_dir = Path(sys.executable).resolve().parent
    if "program files" in str(exe_dir).lower():
        data_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "NexoraPOS"
        data_dir.mkdir(parents=True, exist_ok=True)
        os.chdir(str(data_dir))
    else:
        os.chdir(str(exe_dir))
    if sys._MEIPASS not in sys.path:
        sys.path.insert(0, sys._MEIPASS)

from backend.main import app  # noqa: E402

_SERVER_REF = None


def _get_resource_path(*parts: str) -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS).joinpath(*parts)
    return Path(__file__).resolve().parent.joinpath(*parts)


def _get_app_icon_path() -> str | None:
    candidates = [
        _get_resource_path("assets", "app-icon.ico"),
        _get_resource_path("frontend", "favicon.ico"),
    ]
    for path in candidates:
        if path.exists():
            return str(path)
    return None


def _get_browser_profile_dir() -> str:
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "NexoraPOS" / "BrowserProfile"
    base.mkdir(parents=True, exist_ok=True)
    return str(base)


def _is_port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


def _wait_for_server(port: int, timeout: float = 15.0) -> bool:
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


def _apply_windows_app_icon() -> None:
    """Force the original app-icon.ico onto the launched Edge/Chrome --app window on Windows."""
    if sys.platform != "win32":
        return
    icon_path = _get_app_icon_path()
    if not icon_path:
        return

    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32

        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        LR_DEFAULTSIZE = 0x0040
        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1
        GCLP_HICON = -14
        GCLP_HICONSM = -34

        hicon_small = user32.LoadImageW(None, icon_path, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        hicon_big = user32.LoadImageW(None, icon_path, IMAGE_ICON, 48, 48, LR_LOADFROMFILE | LR_DEFAULTSIZE)
        if not hicon_small and not hicon_big:
            return

        EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _set_icons_once() -> bool:
            found = False

            def callback(hwnd, _lparam):
                nonlocal found
                if not user32.IsWindowVisible(hwnd):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value
                if "Nexora" in title or "Homeopathic" in title:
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
                    found = True
                return True

            user32.EnumWindows(EnumWindowsProc(callback), 0)
            return found

        applied_count = 0
        for _ in range(30):
            if _set_icons_once():
                applied_count += 1
                if applied_count >= 5:
                    break
            time.sleep(0.4)
    except Exception:
        pass


def _find_app_browser():
    """Find Edge or Chrome executable on Windows to open in standalone --app window mode."""
    candidates = [
        shutil.which("msedge"),
        shutil.which("chrome"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return None


def _shutdown_app() -> None:
    """Stop uvicorn cleanly and terminate the frozen EXE so no ghost process remains."""
    global _SERVER_REF
    try:
        if _SERVER_REF is not None:
            _SERVER_REF.should_exit = True
    except Exception:
        pass
    time.sleep(0.5)
    os._exit(0)


def _open_app_window(port: int, url: str):
    _wait_for_server(port)
    browser = _find_app_browser()
    if browser:
        try:
            profile_dir = _get_browser_profile_dir()
            proc = subprocess.Popen(
                [
                    browser,
                    f"--app={url}",
                    f"--user-data-dir={profile_dir}",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-background-mode",
                    "--start-maximized",
                    "--window-size=1366,820",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            # Apply custom taskbar/window icon in parallel so we don't delay watching the window
            threading.Thread(target=_apply_windows_app_icon, daemon=True).start()
            # Block until the user actually closes the Nexora POS window
            proc.wait()
            _shutdown_app()
            return
        except Exception:
            pass
    webbrowser.open(url)


def main():
    global _SERVER_REF
    port = int(os.getenv("PORT", "8000"))
    url = f"http://127.0.0.1:{port}"

    # If Nexora is already running, just open a window to the existing instance and exit cleanly
    if _is_port_open(port):
        browser = _find_app_browser()
        if browser:
            try:
                subprocess.Popen(
                    [
                        browser,
                        f"--app={url}",
                        f"--user-data-dir={_get_browser_profile_dir()}",
                        "--no-first-run",
                        "--no-default-browser-check",
                        "--start-maximized",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception:
                webbrowser.open(url)
        else:
            webbrowser.open(url)
        return

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", use_colors=False)
    server = uvicorn.Server(config)
    _SERVER_REF = server
    threading.Thread(target=_open_app_window, args=(port, url), daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
