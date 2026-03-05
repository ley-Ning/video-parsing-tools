#!/usr/bin/env python3
from __future__ import annotations

import argparse
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENTRY_SCRIPT = PROJECT_ROOT / "src" / "video_nas_web.py"
WEB_DIR = PROJECT_ROOT / "web"
DEFAULT_FFMPEG_DIR = PROJECT_ROOT / "third_party" / "ffmpeg" / "windows"
DEFAULT_DIST_DIR = PROJECT_ROOT / "dist"
DEFAULT_WORK_DIR = PROJECT_ROOT / "build" / "pyinstaller"
DEFAULT_SPEC_DIR = PROJECT_ROOT / "build" / "spec"


def ensure_file(path: Path, label: str) -> None:
    if not path.exists():
        raise RuntimeError(f"{label} not found: {path}")
    if not path.is_file():
        raise RuntimeError(f"{label} is not a file: {path}")


def ensure_dir(path: Path, label: str) -> None:
    if not path.exists():
        raise RuntimeError(f"{label} not found: {path}")
    if not path.is_dir():
        raise RuntimeError(f"{label} is not a directory: {path}")


def check_pyinstaller() -> None:
    if importlib.util.find_spec("PyInstaller") is None:
        raise RuntimeError(
            "PyInstaller is required. Install with: python -m pip install pyinstaller"
        )


def data_separator() -> str:
    return ";" if sys.platform.startswith("win") else ":"


def build_command(args: argparse.Namespace) -> list[str]:
    ffmpeg_dir = Path(args.ffmpeg_dir).expanduser().resolve()
    dist_dir = Path(args.dist_dir).expanduser().resolve()
    work_dir = Path(args.work_dir).expanduser().resolve()
    spec_dir = Path(args.spec_dir).expanduser().resolve()

    sep = data_separator()

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--name",
        args.name,
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        "--specpath",
        str(spec_dir),
        "--paths",
        str(PROJECT_ROOT / "src"),
        "--add-data",
        f"{WEB_DIR}{sep}web",
        "--add-data",
        f"{ffmpeg_dir}{sep}ffmpeg-bin",
    ]

    if args.bundle_mode == "onefile":
        command.append("--onefile")
    else:
        command.append("--onedir")

    if args.windowed:
        command.append("--windowed")

    command.append(str(ENTRY_SCRIPT))
    return command


def expected_output(args: argparse.Namespace) -> Path:
    dist_dir = Path(args.dist_dir).expanduser().resolve()
    if args.bundle_mode == "onefile":
        return dist_dir / f"{args.name}.exe"
    return dist_dir / args.name


def remove_existing_output(args: argparse.Namespace) -> None:
    target = expected_output(args)
    if not target.exists():
        return
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="build_windows_exe",
        description="Build a Windows exe for video_nas_web and bundle ffmpeg/ffprobe.",
    )
    parser.add_argument("--name", default="video_nas_web", help="output program name")
    parser.add_argument(
        "--ffmpeg-dir",
        default=str(DEFAULT_FFMPEG_DIR),
        help="directory containing ffmpeg.exe and ffprobe.exe",
    )
    parser.add_argument(
        "--bundle-mode",
        choices=["onefile", "onedir"],
        default="onefile",
        help="PyInstaller bundle mode",
    )
    parser.add_argument("--windowed", action="store_true", help="hide console window")
    parser.add_argument("--dist-dir", default=str(DEFAULT_DIST_DIR), help="PyInstaller dist path")
    parser.add_argument("--work-dir", default=str(DEFAULT_WORK_DIR), help="PyInstaller work path")
    parser.add_argument("--spec-dir", default=str(DEFAULT_SPEC_DIR), help="PyInstaller spec path")
    parser.add_argument(
        "--skip-platform-check",
        action="store_true",
        help="allow generating command on non-Windows hosts",
    )
    parser.add_argument(
        "--clean-output",
        action="store_true",
        help="remove existing output before building",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print command only",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    if not args.skip_platform_check and not sys.platform.startswith("win"):
        raise RuntimeError("run this builder on Windows to produce a .exe")

    ensure_file(ENTRY_SCRIPT, "entry script")
    ensure_dir(WEB_DIR, "web directory")

    ffmpeg_dir = Path(args.ffmpeg_dir).expanduser().resolve()
    if not args.dry_run:
        ensure_dir(ffmpeg_dir, "ffmpeg directory")
        ensure_file(ffmpeg_dir / "ffmpeg.exe", "ffmpeg binary")
        ensure_file(ffmpeg_dir / "ffprobe.exe", "ffprobe binary")
        check_pyinstaller()
    elif not ffmpeg_dir.exists():
        print(f"[warn] ffmpeg dir does not exist yet: {ffmpeg_dir}")

    command = build_command(args)
    print("Build command:")
    print(subprocess.list2cmdline(command))

    if args.dry_run:
        print("Dry run done. No build executed.")
        return 0

    if args.clean_output:
        remove_existing_output(args)

    subprocess.run(command, check=True)

    output = expected_output(args)
    if not output.exists():
        raise RuntimeError(f"build finished but output not found: {output}")

    print(f"Build done: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
