from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _load_desktop_module():
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("koma_desktop_app_under_test", root / "desktop_app.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_single_instance_mutex_blocks_second_launch(tmp_path: Path, monkeypatch) -> None:
    mod = _load_desktop_module()
    monkeypatch.setattr(mod, "ROOT_DIR", tmp_path)

    first_name = mod._single_instance_mutex_name()
    assert first_name.startswith("Local\\Koma.Desktop.")

    # First launch acquires the per-installation lock.
    assert mod._acquire_single_instance() is True
    # A second launch (same installation dir) must be told to stand down.
    assert mod._acquire_single_instance() is False

    # A different installation directory keeps its own lock.
    other_dir = tmp_path / "other-install"
    other_dir.mkdir()
    monkeypatch.setattr(mod, "ROOT_DIR", other_dir)
    assert mod._single_instance_mutex_name() != first_name
    assert mod._acquire_single_instance() is True


def test_find_koma_windows_is_safe(tmp_path: Path, monkeypatch) -> None:
    mod = _load_desktop_module()
    monkeypatch.setattr(mod, "ROOT_DIR", tmp_path)
    windows = mod._find_koma_windows()
    assert isinstance(windows, list)
    for hwnd, title in windows:
        assert isinstance(hwnd, int) and hwnd > 0
        assert "Koma" in title
