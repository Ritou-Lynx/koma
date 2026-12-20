from __future__ import annotations

import ctypes
import hashlib
import os
import socket
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = ROOT_DIR / "backend"
DATA_DIR = BACKEND_DIR / ".data"
LOG_FILE = DATA_DIR / "desktop.log"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _ensure_stdio() -> None:
    """
    pythonw.exe sets sys.stdout and sys.stderr to None on Windows, which crashes
    uvicorn's logging formatter (stream.isatty()) before the window can open.
    Redirect None streams to backend/.data/desktop.log.
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        log_fp = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_fp
        if sys.stderr is None:
            sys.stderr = log_fp


def _is_port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
        return False


def _is_koma_server(port: int) -> bool:
    import json
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.0) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        return isinstance(payload, dict) and payload.get("status") == "ok" and "media_root" in payload
    except Exception:
        return False


def _pick_free_port(preferred: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _ensure_runtime_entrypoints() -> None:
    """Regenerate bundled runtime console-script launchers if the install path changed."""
    runtime_dir = ROOT_DIR / "runtime" / "python"
    fixer = ROOT_DIR / "packaging" / "fix_entrypoints.py"
    if not runtime_dir.is_dir() or not fixer.is_file():
        return
    marker = runtime_dir / ".entrypoints_python"
    current = str(Path(sys.executable).resolve())
    try:
        if marker.is_file() and marker.read_text(encoding="utf-8").strip() == current:
            return
        import subprocess

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = subprocess.run(
            [sys.executable, str(fixer), str(runtime_dir)],
            capture_output=True,
            text=True,
            timeout=180,
            creationflags=creationflags,
        )
        if proc.returncode != 0:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(f"[entrypoints] failed: {proc.stdout}\n{proc.stderr}\n")
    except Exception as exc:
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(f"[entrypoints] error: {exc}\n")
        except OSError:
            pass


def _set_windows_appid() -> None:
    """Set explicit AppUserModelID so Windows taskbar uses Koma's own icon instead of Python's."""
    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Koma.LanguageWorkbench.v1")
        except Exception:
            pass


_ERROR_ALREADY_EXISTS = 183
_single_instance_handle: Any = None


def _single_instance_mutex_name() -> str:
    """One named mutex per installation directory (allows dev + installed copy to coexist)."""
    ident = str(ROOT_DIR).rstrip("\\/").replace("/", "\\").lower()
    digest = hashlib.sha1(ident.encode("utf-8")).hexdigest()[:16]
    return f"Local\\Koma.Desktop.{digest}"


def _acquire_single_instance() -> bool:
    """
    Return True when this process is the first Koma desktop instance for this installation.
    A second launch (double-clicking the icon again) gets False and should just focus the
    existing window instead of opening another one.
    """
    global _single_instance_handle
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_bool

        handle = kernel32.CreateMutexW(None, False, _single_instance_mutex_name())
        if not handle:
            return True
        if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False
        # Keep the handle for the whole process lifetime so the mutex stays held.
        _single_instance_handle = handle
        return True
    except Exception:
        return True


def _find_koma_windows() -> list[tuple[int, str]]:
    """List visible top-level windows whose title mentions Koma (exact 'Koma' first)."""
    if os.name != "nt":
        return []
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    found: list[tuple[int, str]] = []
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    user32.EnumWindows.argtypes = [enum_proc, ctypes.c_void_p]
    user32.EnumWindows.restype = ctypes.c_bool
    user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.IsWindowVisible.restype = ctypes.c_bool

    def _callback(hwnd: Any, _lparam: Any) -> bool:
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if "Koma" in title:
                found.append((int(hwnd), title))
        except Exception:
            pass
        return True

    user32.EnumWindows(enum_proc(_callback), None)
    found.sort(key=lambda item: (0 if item[1] == "Koma" else 1, item[1]))
    return found


def _focus_existing_window(timeout: float = 12.0) -> bool:
    """
    Find the already-open Koma window, restore it if minimized and bring it to the front.
    Waits a few seconds because the first instance may still be booting its WebView.
    """
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.IsIconic.argtypes = [ctypes.c_void_p]
        user32.IsIconic.restype = ctypes.c_bool
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.ShowWindow.restype = ctypes.c_bool
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.SetForegroundWindow.restype = ctypes.c_bool
        user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
        user32.BringWindowToTop.restype = ctypes.c_bool
        user32.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_uint, ctypes.c_void_p]
        user32.keybd_event.restype = None

        deadline = time.monotonic() + timeout
        hwnd = 0
        while True:
            windows = _find_koma_windows()
            if windows:
                hwnd = windows[0][0]
                break
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.15)

        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
        # A quick Alt tap lifts Windows' foreground lock so SetForegroundWindow succeeds
        # even though this process was launched in the background.
        user32.keybd_event(0x12, 0, 0, None)  # VK_MENU down
        user32.keybd_event(0x12, 0, 2, None)  # VK_MENU up
        user32.SetForegroundWindow(hwnd)
        user32.BringWindowToTop(hwnd)
        return True
    except Exception:
        return False


def _rgb_to_colorref(r: int, g: int, b: int) -> int:
    return ((b & 0xFF) << 16) | ((g & 0xFF) << 8) | (r & 0xFF)


def _extract_hwnd(win: Any) -> int:
    if os.name != "nt":
        return 0
    try:
        native = getattr(win, "native", None)
        if native is not None and getattr(native, "Handle", None) is not None:
            handle_obj = native.Handle
            if hasattr(handle_obj, "ToInt64"):
                return int(handle_obj.ToInt64())
            return int(handle_obj)
    except Exception:
        pass
    try:
        return int(ctypes.windll.user32.FindWindowW(None, "Koma") or 0)
    except Exception:
        return 0


def _apply_win32_titlebar_theme(win: Any, mode: str) -> bool:
    """
    Sync Windows 10/11 native DWM title bar background, text, border, and caption buttons
    with Echo's exact dark ('暗房' #100E0B) and light ('白昼' #FAFAF9) CSS surfaces.
    """
    if os.name != "nt":
        return False
    hwnd = _extract_hwnd(win)
    if not hwnd:
        return False

    is_dark = str(mode).strip().lower() != "light"
    dwmapi = getattr(ctypes.windll, "dwmapi", None)
    if dwmapi is None:
        return False

    dark_flag = ctypes.c_int(1 if is_dark else 0)
    # DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (Win10 20H1+ / Win11), 19 (older Win10)
    dwmapi.DwmSetWindowAttribute(
        ctypes.c_void_p(hwnd), 20, ctypes.byref(dark_flag), ctypes.sizeof(dark_flag)
    )
    dwmapi.DwmSetWindowAttribute(
        ctypes.c_void_p(hwnd), 19, ctypes.byref(dark_flag), ctypes.sizeof(dark_flag)
    )

    if is_dark:
        caption_color = ctypes.c_uint32(_rgb_to_colorref(16, 14, 11))     # #100E0B (--background dark)
        text_color = ctypes.c_uint32(_rgb_to_colorref(235, 231, 223))    # #EBE7DF (--foreground dark)
        border_color = ctypes.c_uint32(_rgb_to_colorref(40, 37, 33))     # subtle dark frame border
    else:
        caption_color = ctypes.c_uint32(_rgb_to_colorref(250, 250, 249))  # #FAFAF9 (--background light)
        text_color = ctypes.c_uint32(_rgb_to_colorref(21, 23, 20))       # #151714 (--foreground light)
        border_color = ctypes.c_uint32(_rgb_to_colorref(232, 233, 230))  # subtle light frame border

    # Windows 11 DWM attributes: 34=BORDER_COLOR, 35=CAPTION_COLOR, 36=TEXT_COLOR
    dwmapi.DwmSetWindowAttribute(
        ctypes.c_void_p(hwnd), 34, ctypes.byref(border_color), ctypes.sizeof(border_color)
    )
    dwmapi.DwmSetWindowAttribute(
        ctypes.c_void_p(hwnd), 35, ctypes.byref(caption_color), ctypes.sizeof(caption_color)
    )
    dwmapi.DwmSetWindowAttribute(
        ctypes.c_void_p(hwnd), 36, ctypes.byref(text_color), ctypes.sizeof(text_color)
    )

    # Trigger immediate non-client frame repaint without moving or activating the window
    try:
        ctypes.windll.user32.SetWindowPos(
            ctypes.c_void_p(hwnd), 0, 0, 0, 0, 0, 0x0037
        )
    except Exception:
        pass
    return True


class DesktopBridge:
    """JS-callable bridge (`window.pywebview.api`) for native window integration."""

    def __init__(self) -> None:
        self._win: Any = None

    def bind(self, win: Any) -> None:
        self._win = win

    def set_theme(self, mode: str) -> bool:
        if self._win is None:
            return False
        return _apply_win32_titlebar_theme(self._win, mode)


def _show_error_dialog(msg: str) -> None:
    if os.name == "nt":
        try:
            ctypes.windll.user32.MessageBoxW(0, msg, "Koma 启动失败", 0x10)
        except Exception:
            pass


def main() -> None:
    _ensure_stdio()
    _set_windows_appid()
    if not _acquire_single_instance():
        # Already running: bring the existing window forward and exit quietly.
        _focus_existing_window()
        return
    _ensure_runtime_entrypoints()
    os.chdir(ROOT_DIR)

    port = int(os.getenv("ECHO_PORT", "8000"))
    server_holder = []

    if _is_port_open("127.0.0.1", port) and not _is_koma_server(port):
        # Another program is using the preferred port; pick an ephemeral one.
        port = _pick_free_port(port)
        os.environ["ECHO_PORT"] = str(port)

    if not _is_port_open("127.0.0.1", port):
        import uvicorn
        from app.main import app

        cfg = uvicorn.Config(
            app,
            host="0.0.0.0",
            port=port,
            log_level="warning",
            log_config=None,
        )
        server = uvicorn.Server(cfg)
        server_holder.append(server)
        t = threading.Thread(target=server.run, daemon=True)
        t.start()

        for _ in range(50):
            if _is_port_open("127.0.0.1", port):
                break
            time.sleep(0.15)

    import webview  # type: ignore[import-not-found]

    bridge = DesktopBridge()
    win = webview.create_window(
        title="Koma",
        url=f"http://127.0.0.1:{port}",
        js_api=bridge,
        width=1380,
        height=860,
        min_size=(1000, 660),
        background_color="#FAFAF9",
        text_select=True,
    )
    bridge.bind(win)

    def _on_shown() -> None:
        # Default startup is light mode ('白昼' #FAFAF9)
        _apply_win32_titlebar_theme(win, "light")

    def _on_loaded() -> None:
        try:
            detected = win.evaluate_js(
                "document.documentElement.classList.contains('dark') ? 'dark' : 'light'"
            )
            if detected in ("dark", "light"):
                _apply_win32_titlebar_theme(win, detected)
        except Exception:
            pass

    win.events.shown += _on_shown
    win.events.loaded += _on_loaded

    icon_fp = ROOT_DIR / "koma.ico"
    if not icon_fp.exists():
        icon_fp = ROOT_DIR / "echo.ico"
    webview.start(
        gui="edgechromium" if os.name == "nt" else None,
        icon=str(icon_fp) if icon_fp.exists() else None,
    )

    # Cleanly shut down in-process server when user closes the desktop app window
    for srv in server_holder:
        srv.should_exit = True


if __name__ == "__main__":
    try:
        main()
    except Exception:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tb = traceback.format_exc()
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(tb + "\n")
        _show_error_dialog(f"程序启动遇到异常，日志已写入:\n{LOG_FILE}\n\n{tb[-600:]}")
