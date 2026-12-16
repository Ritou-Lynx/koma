"""Regenerate pip console-script launchers for a relocated portable Python runtime.

pip's Windows ``*.exe`` launchers embed the absolute path of the interpreter that
created them. A runtime assembled on a build machine and installed elsewhere
therefore fails when the app runs tools such as ``ffsubsync.exe`` or
``yt-dlp.exe``. Running this script with the target interpreter rewrites those
launchers so they point at the installed runtime.
"""
from __future__ import annotations

import sys
from importlib.metadata import distributions
from pathlib import Path

MARKER_NAME = ".entrypoints_python"


def _load_script_maker():
    try:
        from pip._vendor.distlib.scripts import ScriptMaker  # type: ignore[import-not-found]

        return ScriptMaker
    except Exception:
        pass
    # Some pip builds vendor distlib under its own top-level package.
    try:
        from distlib.scripts import ScriptMaker  # type: ignore[import-not-found]

        return ScriptMaker
    except Exception:
        return None


def regenerate_entrypoints(runtime_dir: Path) -> int:
    ScriptMaker = _load_script_maker()
    if ScriptMaker is None:
        print("fix_entrypoints: distlib not available; skipping launcher regeneration", file=sys.stderr)
        return 0

    python_exe = (runtime_dir / "python.exe").resolve()
    if not python_exe.is_file():
        print(f"fix_entrypoints: interpreter not found: {python_exe}", file=sys.stderr)
        return 1

    scripts_dir = runtime_dir / "Scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)

    specs: dict[str, str] = {}
    for dist in distributions():
        try:
            entry_points = dist.entry_points
        except Exception:
            continue
        for ep in entry_points:
            if getattr(ep, "group", "") != "console_scripts":
                continue
            name = (ep.name or "").strip()
            value = (ep.value or "").strip()
            if name and value:
                specs[name] = value

    maker = ScriptMaker(None, str(scripts_dir))
    maker.executable = str(python_exe)
    maker.clobber = True
    maker.variants = {""}

    written = 0
    failed: list[str] = []
    for name, value in sorted(specs.items()):
        try:
            maker.make(f"{name} = {value}")
            written += 1
        except Exception as exc:  # keep going; individual optional tools may fail
            failed.append(f"{name}: {exc}")

    (runtime_dir / MARKER_NAME).write_text(str(python_exe), encoding="utf-8")
    print(f"fix_entrypoints: regenerated {written} console script(s) for {python_exe}")
    if failed:
        print("fix_entrypoints: skipped " + "; ".join(failed[:5]), file=sys.stderr)
    return 0


def main() -> int:
    if len(sys.argv) > 1:
        runtime_dir = Path(sys.argv[1]).resolve()
    else:
        runtime_dir = Path(sys.executable).resolve().parent
    return regenerate_entrypoints(runtime_dir)


if __name__ == "__main__":
    raise SystemExit(main())
