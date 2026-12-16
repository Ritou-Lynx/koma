from __future__ import annotations

import ctypes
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
