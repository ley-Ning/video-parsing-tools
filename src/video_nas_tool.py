#!/usr/bin/env python3
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import as_completed
from functools import lru_cache
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import asdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

X264_PRESETS = ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow"]
PROJECT_DIR = Path(__file__).resolve().parent.parent


@dataclass
class CompatibilityReport:
    compatible: bool
    reasons: list[str]
    suggestions: list[str]


@dataclass
class BatchInspectItem:
    file: str
    nas_compatible: bool | None
    reasons: list[str]
    error: str | None


@dataclass
class BatchTranscodeItem:
    source: str
    target: str
    status: str
    attempts: int
    error: str | None
    reasons: list[str]


def run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as error:
        binary = command[0] if command else "command"
        raise RuntimeError(f"command not found: {binary}") from error


@lru_cache(maxsize=8)
def resolve_binary(binary: str) -> str:
    is_windows = sys.platform.startswith("win")
    binary_name = f"{binary}.exe" if is_windows else binary

    candidate_dirs: list[Path] = []
    env_text = os.environ.get("VIDEO_NAS_FFMPEG_DIR", "").strip()
    if env_text:
        candidate_dirs.append(Path(env_text).expanduser().resolve())

    if meipass := getattr(sys, "_MEIPASS", None):
        candidate_dirs.append(Path(meipass).resolve() / "ffmpeg-bin")

    if getattr(sys, "frozen", False):
        candidate_dirs.append(Path(sys.executable).resolve().parent / "ffmpeg-bin")

    candidate_dirs.append(PROJECT_DIR / "ffmpeg-bin")
    candidate_dirs.append(PROJECT_DIR / "third_party" / "ffmpeg" / "windows")
    candidate_dirs.append(PROJECT_DIR / "third_party" / "ffmpeg")

    for directory in candidate_dirs:
        candidate = directory / binary_name
        if candidate.exists() and candidate.is_file():
            return str(candidate)

    if path_hit := shutil.which(binary_name):
        return path_hit
    if binary_name != binary and (path_hit := shutil.which(binary)):
        return path_hit

    raise RuntimeError(
        f"{binary} not found. checked bundle ffmpeg-bin and PATH. "
        "you can set VIDEO_NAS_FFMPEG_DIR=/path/to/bin."
    )


def ffprobe_data(video_path: Path) -> dict[str, Any]:
    command = [
        resolve_binary("ffprobe"),
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(video_path),
    ]
    result = run_command(command)
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip() or "ffprobe failed"
        raise RuntimeError(message)
    return json.loads(result.stdout)


def first_stream(streams: list[dict[str, Any]], stream_type: str) -> dict[str, Any]:
    for stream in streams:
        if stream.get("codec_type") == stream_type:
            return stream
    return {}


def analyze_compatibility(probe: dict[str, Any]) -> CompatibilityReport:
    reasons: list[str] = []
    suggestions: list[str] = []

    format_info = probe.get("format", {})
    streams = probe.get("streams", [])
    tags = format_info.get("tags", {})

    format_name = str(format_info.get("format_name", ""))
    major_brand = str(tags.get("major_brand", "")).lower()
    compatible_brands = str(tags.get("compatible_brands", "")).lower()

    video_stream = first_stream(streams, "video")
    audio_stream = first_stream(streams, "audio")

    video_codec = str(video_stream.get("codec_name", "")).lower()
    pix_fmt = str(video_stream.get("pix_fmt", "")).lower()
    audio_codec = str(audio_stream.get("codec_name", "")).lower()

    if "mp4" not in format_name and "mov" not in format_name:
        reasons.append(f"container should be MP4/MOV, got: {format_name or 'unknown'}")

    if major_brand != "isom":
        reasons.append(f"major_brand should be isom, got: {major_brand or 'unknown'}")

    if "avc1" not in compatible_brands and "mp41" not in compatible_brands:
        reasons.append(
            "compatible_brands should include avc1 or mp41 "
            f"(got: {compatible_brands or 'unknown'})"
        )

    if video_codec != "h264":
        reasons.append(f"video codec should be h264, got: {video_codec or 'unknown'}")

    if pix_fmt and pix_fmt not in {"yuv420p", "nv12"}:
        reasons.append(f"pixel format should be yuv420p/nv12, got: {pix_fmt}")

    if audio_codec and audio_codec not in {"aac", "mp3"}:
        reasons.append(f"audio codec should be aac/mp3, got: {audio_codec}")

    if reasons:
        suggestions.append("transcode using H.264 + AAC + isom brand")

    return CompatibilityReport(
        compatible=not reasons,
        reasons=reasons,
        suggestions=suggestions,
    )


def print_inspect(video_path: Path, probe: dict[str, Any], as_json: bool) -> None:
    report = analyze_compatibility(probe)
    format_info = probe.get("format", {})
    streams = probe.get("streams", [])
    tags = format_info.get("tags", {})
    video_stream = first_stream(streams, "video")
    audio_stream = first_stream(streams, "audio")

    output = {
        "file": str(video_path),
        "container": {
            "format_name": format_info.get("format_name"),
            "major_brand": tags.get("major_brand"),
            "minor_version": tags.get("minor_version"),
            "compatible_brands": tags.get("compatible_brands"),
            "encoder": tags.get("encoder"),
        },
        "video": {
            "codec": video_stream.get("codec_name"),
            "profile": video_stream.get("profile"),
            "pix_fmt": video_stream.get("pix_fmt"),
            "width": video_stream.get("width"),
            "height": video_stream.get("height"),
            "fps": video_stream.get("avg_frame_rate"),
        },
        "audio": {
            "codec": audio_stream.get("codec_name"),
            "channels": audio_stream.get("channels"),
            "sample_rate": audio_stream.get("sample_rate"),
        },
        "nas_compatible": report.compatible,
        "reasons": report.reasons,
    }

    if as_json:
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return

    print(f"File: {output['file']}")
    print("Container:")
    for key, value in output["container"].items():
        print(f"  - {key}: {value}")
    print("Video:")
    for key, value in output["video"].items():
        print(f"  - {key}: {value}")
    print("Audio:")
    for key, value in output["audio"].items():
        print(f"  - {key}: {value}")
    print(f"NAS compatible: {'YES' if output['nas_compatible'] else 'NO'}")

    if report.reasons:
        print("Issues:")
        for issue in report.reasons:
            print(f"  - {issue}")

        print("Suggested ffmpeg command:")
        command = build_transcode_command(
            input_path=video_path,
            output_path=video_path.with_name(f"{video_path.stem}_nas.mp4"),
            crf=22,
            preset="medium",
            overwrite=False,
        )
        print(f"  {shlex.join(command)}")


def build_transcode_command(
    input_path: Path,
    output_path: Path,
    crf: int,
    preset: str,
    overwrite: bool,
) -> list[str]:
    command = [resolve_binary("ffmpeg")]
    if overwrite:
        command.append("-y")
    else:
        command.append("-n")

    command.extend(
        [
            "-i",
            str(input_path),
            "-map",
            "0:v:0",
            "-map",
            "0:a?",
            "-map",
            "0:s?",
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-crf",
            str(crf),
            "-profile:v",
            "high",
            "-level",
            "4.1",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ac",
            "2",
            "-ar",
            "48000",
            "-c:s",
            "copy",
            "-movflags",
            "+faststart",
            "-brand",
            "isom",
            str(output_path),
        ]
    )
    return command


def transcode_video(
    input_path: Path,
    output_path: Path,
    crf: int,
    preset: str,
    overwrite: bool,
    dry_run: bool = False,
) -> None:
    command = build_transcode_command(input_path, output_path, crf, preset, overwrite)
    print(f"Run: {shlex.join(command)}")
    if dry_run:
        return

    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        process = subprocess.Popen(command)
    except FileNotFoundError as error:
        raise RuntimeError("ffmpeg command not found at runtime") from error
    code = process.wait()
    if code != 0:
        raise RuntimeError(f"ffmpeg failed with code {code}")


def valid_input_file(path_text: str) -> Path:
    path = Path(path_text).expanduser().resolve()
    if not path.exists():
        raise argparse.ArgumentTypeError(f"file not found: {path}")
    if not path.is_file():
        raise argparse.ArgumentTypeError(f"not a file: {path}")
    return path


def output_file(path_text: str) -> Path:
    return Path(path_text).expanduser().resolve()


def valid_input_dir(path_text: str) -> Path:
    path = Path(path_text).expanduser().resolve()
    if not path.exists():
        raise argparse.ArgumentTypeError(f"directory not found: {path}")
    if not path.is_dir():
        raise argparse.ArgumentTypeError(f"not a directory: {path}")
    return path


def valid_extensions(ext_text: str) -> set[str]:
    raw_parts = [part.strip().lower() for part in ext_text.split(",")]
    cleaned = {part.lstrip(".") for part in raw_parts if part.strip()}
    if not cleaned:
        raise argparse.ArgumentTypeError("extensions can not be empty")
    return cleaned


def list_video_files(input_dir: Path, extensions: set[str]) -> list[Path]:
    files: list[Path] = []
    for path in input_dir.rglob("*"):
        if not path.is_file():
            continue
        suffix = path.suffix.lower().lstrip(".")
        if suffix in extensions:
            files.append(path)
    return sorted(files)


def write_json_file(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")


def load_state_file(state_file: Path) -> dict[str, Any]:
    if not state_file.exists():
        return {}

    try:
        return json.loads(state_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise RuntimeError(f"invalid state file json: {error}") from error


def empty_state(input_dir: Path, output_dir: Path) -> dict[str, Any]:
    return {
        "version": 1,
        "input_dir": str(input_dir),
        "output_dir": str(output_dir),
        "updated_at": int(time.time()),
        "files": {},
    }


def update_state(
    state: dict[str, Any],
    source: Path,
    target: Path,
    status: str,
    attempts: int,
    error: str | None,
) -> None:
    files = state.setdefault("files", {})
    files[str(source)] = {
        "target": str(target),
        "status": status,
        "attempts": attempts,
        "error": error,
        "updated_at": int(time.time()),
    }
    state["updated_at"] = int(time.time())


def read_json_file(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise RuntimeError(f"invalid json file: {path} ({error})") from error


def run_transcode_with_retry(
    source: Path,
    target: Path,
    reasons: list[str],
    crf: int,
    preset: str,
    overwrite: bool,
    dry_run: bool,
    retry: int,
) -> BatchTranscodeItem:
    success = False
    attempts = 0
    last_error: str | None = None
    max_attempts = retry + 1

    for attempt in range(1, max_attempts + 1):
        attempts = attempt
        try:
            transcode_video(
                input_path=source,
                output_path=target,
                crf=crf,
                preset=preset,
                overwrite=overwrite,
                dry_run=dry_run,
            )
            success = True
            break
        except RuntimeError as error:
            last_error = str(error)
            print(f"[FAILED] {source} (attempt {attempt}/{max_attempts})")
            print(f"  - {last_error}")
            if attempt < max_attempts:
                print("  - retrying...")

    if success:
        status = "plan" if dry_run else "done"
        state_label = "PLAN" if dry_run else "DONE"
        print(f"[{state_label}] {source} -> {target}")
        return BatchTranscodeItem(
            source=str(source),
            target=str(target),
            status=status,
            attempts=attempts,
            error=None,
            reasons=reasons,
        )

    print(f"[FAILED] {source}")
    if last_error:
        print(f"  - {last_error}")
    return BatchTranscodeItem(
        source=str(source),
        target=str(target),
        status="failed",
        attempts=attempts,
        error=last_error or "unknown error",
        reasons=reasons,
    )


def execute_transcode_jobs(
    jobs: list[tuple[Path, Path, list[str]]],
    crf: int,
    preset: str,
    overwrite: bool,
    dry_run: bool,
    retry: int,
    workers: int,
    state: dict[str, Any] | None = None,
    state_file: Path | None = None,
) -> tuple[int, int, list[BatchTranscodeItem]]:
    transcoded = 0
    failed = 0
    items: list[BatchTranscodeItem] = []

    def collect(item: BatchTranscodeItem) -> None:
        nonlocal transcoded, failed
        items.append(item)
        if item.status in {"done", "plan"}:
            transcoded += 1
        else:
            failed += 1

        if state is not None and state_file is not None and not dry_run:
            status = "done" if item.status == "done" else "failed"
            update_state(
                state=state,
                source=Path(item.source),
                target=Path(item.target),
                status=status,
                attempts=item.attempts,
                error=item.error,
            )
            write_json_file(state_file, state)

    if workers <= 1:
        for source, target, reasons in jobs:
            collect(
                run_transcode_with_retry(
                    source=source,
                    target=target,
                    reasons=reasons,
                    crf=crf,
                    preset=preset,
                    overwrite=overwrite,
                    dry_run=dry_run,
                    retry=retry,
                )
            )
        return transcoded, failed, items

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(
                run_transcode_with_retry,
                source,
                target,
                reasons,
                crf,
                preset,
                overwrite,
                dry_run,
                retry,
            ): (source, target)
            for source, target, reasons in jobs
        }
        for future in as_completed(futures):
            collect(future.result())

    return transcoded, failed, items


def inspect_file(video_path: Path) -> BatchInspectItem:
    try:
        probe = ffprobe_data(video_path)
        report = analyze_compatibility(probe)
        return BatchInspectItem(
            file=str(video_path),
            nas_compatible=report.compatible,
            reasons=report.reasons,
            error=None,
        )
    except RuntimeError as error:
        return BatchInspectItem(
            file=str(video_path),
            nas_compatible=None,
            reasons=[],
            error=str(error),
        )


def batch_inspect(
    input_dir: Path,
    extensions: set[str],
    as_json: bool,
    report_json: Path | None,
) -> int:
    files = list_video_files(input_dir, extensions)
    items = [inspect_file(path) for path in files]

    summary = {
        "total": len(items),
        "compatible": sum(1 for item in items if item.nas_compatible is True),
        "incompatible": sum(1 for item in items if item.nas_compatible is False),
        "errors": sum(1 for item in items if item.error),
    }

    payload = {
        "input_dir": str(input_dir),
        "extensions": sorted(extensions),
        "summary": summary,
        "items": [asdict(item) for item in items],
    }

    if report_json:
        write_json_file(report_json, payload)
        print(f"Report written: {report_json}")

    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"Scan dir: {input_dir}")
    print(f"Extensions: {', '.join(sorted(extensions))}")
    for item in items:
        if item.error:
            print(f"[ERROR] {item.file}")
            print(f"  - {item.error}")
            continue
        state = "YES" if item.nas_compatible else "NO"
        print(f"[{state}] {item.file}")
        if item.reasons:
            for reason in item.reasons:
                print(f"  - {reason}")

    print("Summary:")
    print(f"  - total: {summary['total']}")
    print(f"  - compatible: {summary['compatible']}")
    print(f"  - incompatible: {summary['incompatible']}")
    print(f"  - errors: {summary['errors']}")
    return 0


def target_output_file(input_file: Path, input_dir: Path, output_dir: Path) -> Path:
    relative = input_file.relative_to(input_dir)
    return (output_dir / relative).with_suffix(".mp4")


def batch_transcode(
    input_dir: Path,
    output_dir: Path,
    extensions: set[str],
    crf: int,
    preset: str,
    overwrite: bool,
    only_incompatible: bool,
    dry_run: bool,
    retry: int,
    workers: int,
    resume: bool,
    state_file: Path | None,
    report_json: Path | None,
) -> int:
    real_state_file = state_file or (output_dir / ".video_nas_state.json")
    files = list_video_files(input_dir, extensions)
    total = len(files)
    transcoded = 0
    skipped = 0
    failed = 0
    items: list[BatchTranscodeItem] = []
    jobs: list[tuple[Path, Path, list[str]]] = []

    print(f"Input dir: {input_dir}")
    print(f"Output dir: {output_dir}")
    print(f"State file: {real_state_file}")
    print(f"Workers: {workers}")
    print(f"Found files: {total}")

    if resume:
        loaded_state = load_state_file(real_state_file)
        state = loaded_state or empty_state(input_dir, output_dir)
    else:
        state = empty_state(input_dir, output_dir)

    for source in files:
        inspect_result = inspect_file(source)
        target = target_output_file(source, input_dir, output_dir)

        if resume:
            state_record = state.get("files", {}).get(str(source), {})
            if state_record.get("status") == "done" and target.exists():
                skipped += 1
                print(f"[SKIP] {source} (resume done)")
                items.append(
                    BatchTranscodeItem(
                        source=str(source),
                        target=str(target),
                        status="skipped_resume_done",
                        attempts=int(state_record.get("attempts", 0)),
                        error=None,
                        reasons=inspect_result.reasons,
                    )
                )
                continue

        if inspect_result.error:
            failed += 1
            print(f"[FAILED] {source}")
            print(f"  - inspect error: {inspect_result.error}")
            items.append(
                BatchTranscodeItem(
                    source=str(source),
                    target=str(target),
                    status="failed_inspect",
                    attempts=0,
                    error=inspect_result.error,
                    reasons=[],
                )
            )

            if not dry_run:
                update_state(
                    state=state,
                    source=source,
                    target=target,
                    status="failed",
                    attempts=0,
                    error=inspect_result.error,
                )
                write_json_file(real_state_file, state)
            continue

        if only_incompatible and inspect_result.nas_compatible:
            skipped += 1
            print(f"[SKIP] {source} (already compatible)")
            items.append(
                BatchTranscodeItem(
                    source=str(source),
                    target=str(target),
                    status="skipped_compatible",
                    attempts=0,
                    error=None,
                    reasons=inspect_result.reasons,
                )
            )

            if not dry_run:
                update_state(
                    state=state,
                    source=source,
                    target=target,
                    status="skipped",
                    attempts=0,
                    error=None,
                )
                write_json_file(real_state_file, state)
            continue

        if target.exists() and not overwrite and not dry_run:
            skipped += 1
            print(f"[SKIP] {target} (exists, use --overwrite)")
            items.append(
                BatchTranscodeItem(
                    source=str(source),
                    target=str(target),
                    status="skipped_exists",
                    attempts=0,
                    error=None,
                    reasons=inspect_result.reasons,
                )
            )

            if not dry_run:
                update_state(
                    state=state,
                    source=source,
                    target=target,
                    status="skipped",
                    attempts=0,
                    error=None,
                )
                write_json_file(real_state_file, state)
            continue

        jobs.append((source, target, inspect_result.reasons))

    batch_transcoded, batch_failed, batch_items = execute_transcode_jobs(
        jobs=jobs,
        crf=crf,
        preset=preset,
        overwrite=overwrite,
        dry_run=dry_run,
        retry=retry,
        workers=workers,
        state=state,
        state_file=real_state_file,
    )
    transcoded += batch_transcoded
    failed += batch_failed
    items.extend(batch_items)

    print("Summary:")
    print(f"  - total: {total}")
    print(f"  - transcoded: {transcoded}")
    print(f"  - skipped: {skipped}")
    print(f"  - failed: {failed}")

    report_payload = {
        "input_dir": str(input_dir),
        "output_dir": str(output_dir),
        "state_file": str(real_state_file),
        "options": {
            "extensions": sorted(extensions),
            "crf": crf,
            "preset": preset,
            "overwrite": overwrite,
            "only_incompatible": only_incompatible,
            "dry_run": dry_run,
            "retry": retry,
            "resume": resume,
        },
        "summary": {
            "total": total,
            "transcoded": transcoded,
            "skipped": skipped,
            "failed": failed,
        },
        "items": [asdict(item) for item in items],
    }

    if report_json:
        write_json_file(report_json, report_payload)
        print(f"Report written: {report_json}")

    return 0 if failed == 0 else 1


def failed_jobs_from_report(report: dict[str, Any]) -> list[tuple[Path, Path, list[str]]]:
    jobs: list[tuple[Path, Path, list[str]]] = []
    for item in report.get("items", []):
        status = str(item.get("status", ""))
        if not status.startswith("failed"):
            continue

        source_text = item.get("source")
        target_text = item.get("target")
        if not source_text or not target_text:
            continue

        reasons_raw = item.get("reasons")
        reasons = reasons_raw if isinstance(reasons_raw, list) else []
        jobs.append((Path(str(source_text)), Path(str(target_text)), [str(x) for x in reasons]))
    return jobs


def retry_failed_from_report(
    report_file: Path,
    retry: int,
    overwrite: bool,
    dry_run: bool,
    workers: int,
    crf: int | None,
    preset: str | None,
    report_json: Path | None,
) -> int:
    report = read_json_file(report_file)
    options = report.get("options", {})

    final_crf = crf if crf is not None else int(options.get("crf", 22))
    final_preset = str(preset if preset is not None else options.get("preset", "medium"))
    if final_preset not in X264_PRESETS:
        raise RuntimeError(f"invalid preset from report/args: {final_preset}")

    jobs = failed_jobs_from_report(report)
    if not jobs:
        print(f"No failed items in report: {report_file}")
        payload = {
            "report_file": str(report_file),
            "summary": {"total_failed_in_report": 0, "retried": 0, "failed": 0},
            "items": [],
        }
        if report_json:
            write_json_file(report_json, payload)
            print(f"Report written: {report_json}")
        return 0

    runnable_jobs: list[tuple[Path, Path, list[str]]] = []
    missing_items: list[BatchTranscodeItem] = []
    for source, target, reasons in jobs:
        if not source.exists():
            print(f"[FAILED] {source} (source missing)")
            missing_items.append(
                BatchTranscodeItem(
                    source=str(source),
                    target=str(target),
                    status="failed_source_missing",
                    attempts=0,
                    error="source file not found",
                    reasons=reasons,
                )
            )
            continue
        runnable_jobs.append((source, target, reasons))

    print(f"Retry from report: {report_file}")
    print(f"Workers: {workers}")
    print(f"Failed in report: {len(jobs)}")
    print(f"Runnable: {len(runnable_jobs)}")

    transcoded, failed, items = execute_transcode_jobs(
        jobs=runnable_jobs,
        crf=final_crf,
        preset=final_preset,
        overwrite=overwrite,
        dry_run=dry_run,
        retry=retry,
        workers=workers,
    )
    items.extend(missing_items)
    failed += len(missing_items)

    print("Retry Summary:")
    print(f"  - total_failed_in_report: {len(jobs)}")
    print(f"  - retried: {len(runnable_jobs)}")
    print(f"  - transcoded: {transcoded}")
    print(f"  - failed: {failed}")

    payload = {
        "report_file": str(report_file),
        "options": {
            "crf": final_crf,
            "preset": final_preset,
            "retry": retry,
            "overwrite": overwrite,
            "dry_run": dry_run,
            "workers": workers,
        },
        "summary": {
            "total_failed_in_report": len(jobs),
            "retried": len(runnable_jobs),
            "transcoded": transcoded,
            "failed": failed,
        },
        "items": [asdict(item) for item in items],
    }
    if report_json:
        write_json_file(report_json, payload)
        print(f"Report written: {report_json}")

    return 0 if failed == 0 else 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="video_nas_tool",
        description="Inspect video metadata and transcode to NAS-friendly MP4.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    inspect_parser = subparsers.add_parser("inspect", help="read and check metadata")
    inspect_parser.add_argument("input", type=valid_input_file, help="input video file")
    inspect_parser.add_argument("--json", action="store_true", help="print JSON output")

    transcode_parser = subparsers.add_parser("transcode", help="transcode with ffmpeg")
    transcode_parser.add_argument("input", type=valid_input_file, help="input video file")
    transcode_parser.add_argument("output", type=output_file, help="output video file")
    transcode_parser.add_argument("--crf", type=int, default=22, help="x264 quality (lower=better)")
    transcode_parser.add_argument(
        "--preset",
        default="medium",
        choices=X264_PRESETS,
        help="x264 encoding speed preset",
    )
    transcode_parser.add_argument(
        "--overwrite",
        action="store_true",
        help="overwrite output if file exists",
    )

    batch_inspect_parser = subparsers.add_parser(
        "batch-inspect",
        help="recursively inspect a directory",
    )
    batch_inspect_parser.add_argument(
        "input_dir",
        type=valid_input_dir,
        help="input directory",
    )
    batch_inspect_parser.add_argument(
        "--ext",
        type=valid_extensions,
        default={"mp4", "mov", "m4v", "mkv", "avi"},
        help="comma-separated extensions, default: mp4,mov,m4v,mkv,avi",
    )
    batch_inspect_parser.add_argument("--json", action="store_true", help="print JSON output")
    batch_inspect_parser.add_argument(
        "--report-json",
        type=output_file,
        help="write inspect result to JSON file",
    )

    batch_transcode_parser = subparsers.add_parser(
        "batch-transcode",
        help="recursively transcode a directory",
    )
    batch_transcode_parser.add_argument(
        "input_dir",
        type=valid_input_dir,
        help="input directory",
    )
    batch_transcode_parser.add_argument(
        "output_dir",
        type=output_file,
        help="output directory (keeps relative path)",
    )
    batch_transcode_parser.add_argument(
        "--ext",
        type=valid_extensions,
        default={"mp4", "mov", "m4v", "mkv", "avi"},
        help="comma-separated extensions, default: mp4,mov,m4v,mkv,avi",
    )
    batch_transcode_parser.add_argument(
        "--crf",
        type=int,
        default=22,
        help="x264 quality (lower=better)",
    )
    batch_transcode_parser.add_argument(
        "--preset",
        default="medium",
        choices=X264_PRESETS,
        help="x264 encoding speed preset",
    )
    batch_transcode_parser.add_argument(
        "--overwrite",
        action="store_true",
        help="overwrite output if file exists",
    )
    batch_transcode_parser.add_argument(
        "--only-incompatible",
        action="store_true",
        help="transcode only incompatible files",
    )
    batch_transcode_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print plan and ffmpeg commands without encoding",
    )
    batch_transcode_parser.add_argument(
        "--retry",
        type=int,
        default=0,
        help="retry count for failed transcode, default: 0",
    )
    batch_transcode_parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="parallel worker count for transcode, default: 1",
    )
    batch_transcode_parser.add_argument(
        "--resume",
        action="store_true",
        help="resume by state file and skip already done files",
    )
    batch_transcode_parser.add_argument(
        "--state-file",
        type=output_file,
        help="custom state file path, default: <output_dir>/.video_nas_state.json",
    )
    batch_transcode_parser.add_argument(
        "--report-json",
        type=output_file,
        help="write transcode result to JSON file",
    )

    retry_failed_parser = subparsers.add_parser(
        "retry-failed",
        help="retry failed items from a batch-transcode report",
    )
    retry_failed_parser.add_argument(
        "report_file",
        type=valid_input_file,
        help="batch-transcode report json path",
    )
    retry_failed_parser.add_argument(
        "--retry",
        type=int,
        default=0,
        help="retry count for each file, default: 0",
    )
    retry_failed_parser.add_argument(
        "--overwrite",
        action="store_true",
        help="overwrite output if file exists",
    )
    retry_failed_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print plan and ffmpeg commands without encoding",
    )
    retry_failed_parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="parallel worker count for retry, default: 1",
    )
    retry_failed_parser.add_argument(
        "--crf",
        type=int,
        help="override report crf",
    )
    retry_failed_parser.add_argument(
        "--preset",
        choices=X264_PRESETS,
        help="override report preset",
    )
    retry_failed_parser.add_argument(
        "--report-json",
        type=output_file,
        help="write retry result to JSON file",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        if args.command == "inspect":
            probe = ffprobe_data(args.input)
            print_inspect(args.input, probe, args.json)
            return 0

        if args.command == "transcode":
            transcode_video(
                input_path=args.input,
                output_path=args.output,
                crf=args.crf,
                preset=args.preset,
                overwrite=args.overwrite,
            )
            print(f"Done: {args.output}")
            return 0

        if args.command == "batch-inspect":
            return batch_inspect(args.input_dir, args.ext, args.json, args.report_json)

        if args.command == "batch-transcode":
            if args.retry < 0:
                raise RuntimeError("--retry must be >= 0")
            if args.workers <= 0:
                raise RuntimeError("--workers must be >= 1")
            return batch_transcode(
                input_dir=args.input_dir,
                output_dir=args.output_dir,
                extensions=args.ext,
                crf=args.crf,
                preset=args.preset,
                overwrite=args.overwrite,
                only_incompatible=args.only_incompatible,
                dry_run=args.dry_run,
                retry=args.retry,
                workers=args.workers,
                resume=args.resume,
                state_file=args.state_file,
                report_json=args.report_json,
            )

        if args.command == "retry-failed":
            if args.retry < 0:
                raise RuntimeError("--retry must be >= 0")
            if args.workers <= 0:
                raise RuntimeError("--workers must be >= 1")
            return retry_failed_from_report(
                report_file=args.report_file,
                retry=args.retry,
                overwrite=args.overwrite,
                dry_run=args.dry_run,
                workers=args.workers,
                crf=args.crf,
                preset=args.preset,
                report_json=args.report_json,
            )
    except RuntimeError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    print(f"Unknown command: {args.command}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
