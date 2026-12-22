from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from app.config import settings
from app.media import pipeline


class _FakeProc:
    def __init__(self, returncode: int = 0, stderr: str = "", stdout: str = "") -> None:
        self.returncode = returncode
        self.stderr = stderr
        self.stdout = stdout


def _fake_bins() -> dict[str, Any]:
    return {
        "ffmpeg": "ffmpeg.exe",
        "ffprobe": None,
        "ffsubsync": None,
        "yt_dlp": None,
        "bbdown": None,
        "agy": None,
        "codex": None,
        "claude": None,
        "opencode": None,
    }


def _setup_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    (tmp_path / "remux").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "binaries", _fake_bins)


def test_run_hidden_hides_console_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_run(cmd: list[str], **kwargs: Any) -> _FakeProc:
        captured["cmd"] = cmd
        captured.update(kwargs)
        return _FakeProc()

    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    pipeline._run_hidden(["ffmpeg", "-version"], text=True)

    assert captured["cmd"] == ["ffmpeg", "-version"]
    assert captured["stdin"] is pipeline.subprocess.DEVNULL
    assert captured["capture_output"] is True
    assert captured["text"] is True
    if os.name == "nt":
        assert captured["creationflags"] & getattr(
            pipeline.subprocess, "CREATE_NO_WINDOW", 0
        )


def test_prepare_playable_media_stream_copies_compatible_audio_and_caches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(pipeline, "_probe_first_audio_codec", lambda vp: "aac")

    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> _FakeProc:
        calls.append(list(cmd))
        Path(cmd[-1]).write_bytes(b"remuxed-mp4-data")
        return _FakeProc()

    monkeypatch.setattr(pipeline, "_run_hidden", fake_run)

    video = tmp_path / "Episode01.mkv"
    video.write_bytes(b"fake-mkv-source")

    path1, warnings1 = pipeline.prepare_playable_media(video)
    assert warnings1 == []
    assert path1.suffix == ".mp4"
    assert path1.read_bytes() == b"remuxed-mp4-data"
    assert len(calls) == 1
    cmd = calls[0]
    assert cmd[cmd.index("-c:v") + 1] == "copy"
    # AAC is browser-safe: copied instead of re-encoded
    assert cmd[cmd.index("-c:a") + 1] == "copy"
    assert cmd[cmd.index("-movflags") + 1] == "+faststart"

    # Second call hits the marked cache and does not spawn ffmpeg again
    path2, warnings2 = pipeline.prepare_playable_media(video)
    assert path2 == path1
    assert warnings2 == []
    assert len(calls) == 1


def test_prepare_playable_media_falls_back_to_aac_when_copy_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(pipeline, "_probe_first_audio_codec", lambda vp: "aac")

    modes: list[str] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> _FakeProc:
        mode = cmd[cmd.index("-c:a") + 1]
        modes.append(mode)
        out = Path(cmd[-1])
        if mode == "copy":
            Path(out).write_bytes(b"partial")
            return _FakeProc(returncode=1, stderr="Could not write header")
        out.write_bytes(b"aac-mp4")
        return _FakeProc()

    monkeypatch.setattr(pipeline, "_run_hidden", fake_run)

    video = tmp_path / "Episode02.mkv"
    video.write_bytes(b"fake-mkv-source")

    path, warnings = pipeline.prepare_playable_media(video)
    assert warnings == []
    assert modes == ["copy", "aac"]
    assert path.read_bytes() == b"aac-mp4"

    # No leftover temp files from the failed attempt
    leftovers = sorted(p.name for p in (tmp_path / "remux").iterdir())
    assert all(name.endswith(".mp4") or name.endswith(".mp4.ok") for name in leftovers)


def test_prepare_playable_media_skips_audio_copy_for_dts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(pipeline, "_probe_first_audio_codec", lambda vp: "dts")

    modes: list[str] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> _FakeProc:
        modes.append(cmd[cmd.index("-c:a") + 1])
        Path(cmd[-1]).write_bytes(b"aac-mp4")
        return _FakeProc()

    monkeypatch.setattr(pipeline, "_run_hidden", fake_run)

    video = tmp_path / "Episode03.mkv"
    video.write_bytes(b"fake-mkv-source")

    path, warnings = pipeline.prepare_playable_media(video)
    assert warnings == []
    assert modes == ["aac"]
    assert path.suffix == ".mp4"


def test_remux_single_flight_under_concurrency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(pipeline, "_probe_first_audio_codec", lambda vp: "aac")

    started = threading.Event()
    release = threading.Event()
    calls: list[list[str]] = []

    def slow_run(cmd: list[str], **kwargs: Any) -> _FakeProc:
        calls.append(list(cmd))
        started.set()
        release.wait(3)
        Path(cmd[-1]).write_bytes(b"concurrent-remux")
        return _FakeProc()

    monkeypatch.setattr(pipeline, "_run_hidden", slow_run)

    video = tmp_path / "Episode04.mkv"
    video.write_bytes(b"fake-mkv-source")

    results: list[tuple[Path, list[str]]] = []

    def worker() -> None:
        results.append(pipeline.prepare_playable_media(video))

    t1 = threading.Thread(target=worker)
    t1.start()
    assert started.wait(3)
    t2 = threading.Thread(target=worker)
    t2.start()
    time.sleep(0.2)
    release.set()
    t1.join(5)
    t2.join(5)

    assert len(calls) == 1
    assert len(results) == 2
    assert results[0][0] == results[1][0]
    assert results[0][0].read_bytes() == b"concurrent-remux"


def test_unmarked_legacy_remux_is_rebuilt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(pipeline, "_probe_first_audio_codec", lambda vp: "aac")

    video = tmp_path / "Episode05.mkv"
    video.write_bytes(b"fake-mkv-source")

    # Simulate a half-written cache file left behind by an older version (no .ok marker)
    remux_path = pipeline._remux_path_for(video)
    remux_path.write_bytes(b"truncated-legacy-output")

    def fake_run(cmd: list[str], **kwargs: Any) -> _FakeProc:
        Path(cmd[-1]).write_bytes(b"fresh-remux")
        return _FakeProc()

    monkeypatch.setattr(pipeline, "_run_hidden", fake_run)

    path, warnings = pipeline.prepare_playable_media(video)
    assert warnings == []
    assert path == remux_path
    assert path.read_bytes() == b"fresh-remux"
    assert pipeline._remux_ready(remux_path)


def test_remux_failure_falls_back_to_original_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(pipeline, "_probe_first_audio_codec", lambda vp: "aac")

    video = tmp_path / "Episode06.mkv"
    video.write_bytes(b"fake-mkv-source")

    monkeypatch.setattr(
        pipeline,
        "_run_hidden",
        lambda cmd, **kwargs: _FakeProc(returncode=1, stderr="No space left on device"),
    )

    path, warnings = pipeline.prepare_playable_media(video)
    assert path == video.resolve()
    assert warnings and "No space left on device" in warnings[0]
    assert not list((tmp_path / "remux").glob("*.tmp.mp4"))


def test_schedule_playable_media_returns_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(pipeline, "_probe_first_audio_codec", lambda vp: "aac")

    gate = threading.Event()

    def fake_run(cmd: list[str], **kwargs: Any) -> _FakeProc:
        gate.wait(3)
        Path(cmd[-1]).write_bytes(b"background-remux")
        return _FakeProc()

    monkeypatch.setattr(pipeline, "_run_hidden", fake_run)

    video = tmp_path / "Episode07.mkv"
    video.write_bytes(b"fake-mkv-source")

    t0 = time.monotonic()
    warnings = pipeline.schedule_playable_media(video)
    elapsed = time.monotonic() - t0
    assert warnings == []
    assert elapsed < 1.0

    gate.set()
    remux_path = pipeline._remux_path_for(video)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not pipeline._remux_ready(remux_path):
        time.sleep(0.05)
    assert pipeline._remux_ready(remux_path)
    assert remux_path.read_bytes() == b"background-remux"
