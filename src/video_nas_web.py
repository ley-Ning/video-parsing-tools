#!/usr/bin/env python3
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from datetime import datetime
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys
from typing import Any, Callable
from urllib.parse import parse_qs
from urllib.parse import unquote
from urllib.parse import urlsplit
from uuid import uuid4

from video_nas_tool import X264_PRESETS
from video_nas_tool import analyze_compatibility
from video_nas_tool import batch_inspect
from video_nas_tool import batch_transcode
from video_nas_tool import ffprobe_data
from video_nas_tool import first_stream
from video_nas_tool import retry_failed_from_report
from video_nas_tool import valid_extensions

def source_root_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def runtime_root_dir() -> Path:
    # PyInstaller onefile extracts bundled data into _MEIPASS.
    if meipass := getattr(sys, "_MEIPASS", None):
        return Path(meipass).resolve()
    return source_root_dir()


def resolve_web_dir() -> Path:
    custom_web_dir = os.environ.get("VIDEO_NAS_WEB_DIR", "").strip()
    if custom_web_dir:
        custom_path = Path(custom_web_dir).expanduser().resolve()
        if (custom_path / "index.html").is_file():
            return custom_path
        raise RuntimeError(f"VIDEO_NAS_WEB_DIR missing index.html: {custom_path}")

    runtime_web_dir = runtime_root_dir() / "web"
    source_web_dir = source_root_dir() / "web"

    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "web")

        parent_dir = exe_dir
        for _ in range(4):
            parent_dir = parent_dir.parent
            candidates.append(parent_dir / "web")

    candidates.extend([source_web_dir, runtime_web_dir])

    seen: set[str] = set()
    for candidate in candidates:
        marker = str(candidate)
        if marker in seen:
            continue
        seen.add(marker)
        if (candidate / "index.html").is_file():
            return candidate.resolve()

    return runtime_web_dir


def app_home_dir() -> Path:
    if custom_upload_dir := os.environ.get("VIDEO_NAS_UPLOAD_DIR", "").strip():
        return Path(custom_upload_dir).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path.home().resolve() / "video-nas-uploads"
    return source_root_dir()


ROOT_DIR = runtime_root_dir()
APP_HOME_DIR = app_home_dir()
WEB_DIR = resolve_web_dir()
UPLOAD_DIR = APP_HOME_DIR / ".uploads"
DEFAULT_EXT_TEXT = "mp4,mov,m4v,mkv,avi"
UPLOAD_CHUNK_SIZE = 1024 * 1024
ALLOWED_UPLOAD_EXTENSIONS = valid_extensions(DEFAULT_EXT_TEXT)


def to_path(path_text: str) -> Path:
    return Path(path_text).expanduser().resolve()


def as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return default


def as_int(value: Any, default: int, name: str) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as error:
        raise RuntimeError(f"{name} should be an integer") from error


def parse_extensions(ext_text: Any) -> set[str]:
    if ext_text is None:
        return valid_extensions(DEFAULT_EXT_TEXT)
    if not isinstance(ext_text, str):
        raise RuntimeError("ext should be a comma-separated string")
    return valid_extensions(ext_text)


def ensure_file(path: Path, name: str) -> None:
    if not path.exists():
        raise RuntimeError(f"{name} not found: {path}")
    if not path.is_file():
        raise RuntimeError(f"{name} is not a file: {path}")


def ensure_dir(path: Path, name: str) -> None:
    if not path.exists():
        raise RuntimeError(f"{name} not found: {path}")
    if not path.is_dir():
        raise RuntimeError(f"{name} is not a directory: {path}")


def sanitize_upload_filename(filename_text: str) -> str:
    safe_name = Path(unquote(filename_text)).name.strip()
    if not safe_name or safe_name in {".", ".."}:
        raise RuntimeError("filename is required")
    return safe_name


def allocate_upload_path(filename_text: str) -> Path:
    safe_name = sanitize_upload_filename(filename_text)
    suffix = Path(safe_name).suffix.lower()
    ext = suffix.lstrip(".")
    if not ext or ext not in ALLOWED_UPLOAD_EXTENSIONS:
        allow = ", ".join(sorted(ALLOWED_UPLOAD_EXTENSIONS))
        raise RuntimeError(f"filename should end with one of: {allow}")

    stem = Path(safe_name).stem or "upload"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    token = uuid4().hex[:8]
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    return UPLOAD_DIR / f"{stem}_{stamp}_{token}{suffix}"


def capture_call(function: Callable[..., int], **kwargs: Any) -> tuple[int, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = function(**kwargs)

    out_text = stdout.getvalue()
    err_text = stderr.getvalue()
    if err_text:
        out_text = f"{out_text}\n[stderr]\n{err_text}".strip()
    return code, out_text.strip()


def inspect_payload(video_path: Path) -> dict[str, Any]:
    probe = ffprobe_data(video_path)
    report = analyze_compatibility(probe)
    format_info = probe.get("format", {})
    tags = format_info.get("tags", {})
    streams = probe.get("streams", [])
    video_stream = first_stream(streams, "video")
    audio_stream = first_stream(streams, "audio")

    return {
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


def api_inspect(payload: dict[str, Any]) -> dict[str, Any]:
    input_text = str(payload.get("input", "")).strip()
    if not input_text:
        raise RuntimeError("input is required")
    input_path = to_path(input_text)
    ensure_file(input_path, "input")
    return {"result": inspect_payload(input_path)}


def api_transcode(payload: dict[str, Any]) -> dict[str, Any]:
    input_text = str(payload.get("input", "")).strip()
    output_text = str(payload.get("output", "")).strip()
    if not input_text or not output_text:
        raise RuntimeError("input and output are required")

    input_path = to_path(input_text)
    output_path = to_path(output_text)
    ensure_file(input_path, "input")

    crf = as_int(payload.get("crf"), 22, "crf")
    preset = str(payload.get("preset", "medium")).strip() or "medium"
    if preset not in X264_PRESETS:
        raise RuntimeError(f"preset should be one of: {', '.join(X264_PRESETS)}")

    overwrite = as_bool(payload.get("overwrite"), False)
    dry_run = as_bool(payload.get("dry_run"), False)

    from video_nas_tool import transcode_video

    transcode_video(
        input_path=input_path,
        output_path=output_path,
        crf=crf,
        preset=preset,
        overwrite=overwrite,
        dry_run=dry_run,
    )
    return {
        "result": {
            "input": str(input_path),
            "output": str(output_path),
            "crf": crf,
            "preset": preset,
            "overwrite": overwrite,
            "dry_run": dry_run,
        }
    }


def api_batch_inspect(payload: dict[str, Any]) -> dict[str, Any]:
    input_dir_text = str(payload.get("input_dir", "")).strip()
    if not input_dir_text:
        raise RuntimeError("input_dir is required")

    input_dir = to_path(input_dir_text)
    ensure_dir(input_dir, "input_dir")

    report_json_text = str(payload.get("report_json", "")).strip()
    report_json = to_path(report_json_text) if report_json_text else None
    extensions = parse_extensions(payload.get("ext"))

    code, log = capture_call(
        batch_inspect,
        input_dir=input_dir,
        extensions=extensions,
        as_json=False,
        report_json=report_json,
    )
    return {
        "result": {
            "exit_code": code,
            "input_dir": str(input_dir),
            "extensions": sorted(extensions),
            "report_json": str(report_json) if report_json else None,
            "log": log,
        }
    }


def api_batch_transcode(payload: dict[str, Any]) -> dict[str, Any]:
    input_dir_text = str(payload.get("input_dir", "")).strip()
    output_dir_text = str(payload.get("output_dir", "")).strip()
    if not input_dir_text or not output_dir_text:
        raise RuntimeError("input_dir and output_dir are required")

    input_dir = to_path(input_dir_text)
    output_dir = to_path(output_dir_text)
    ensure_dir(input_dir, "input_dir")

    report_json_text = str(payload.get("report_json", "")).strip()
    report_json = to_path(report_json_text) if report_json_text else None

    state_file_text = str(payload.get("state_file", "")).strip()
    state_file = to_path(state_file_text) if state_file_text else None

    code, log = capture_call(
        batch_transcode,
        input_dir=input_dir,
        output_dir=output_dir,
        extensions=parse_extensions(payload.get("ext")),
        crf=as_int(payload.get("crf"), 22, "crf"),
        preset=str(payload.get("preset", "medium")).strip() or "medium",
        overwrite=as_bool(payload.get("overwrite"), False),
        only_incompatible=as_bool(payload.get("only_incompatible"), True),
        dry_run=as_bool(payload.get("dry_run"), False),
        retry=as_int(payload.get("retry"), 0, "retry"),
        workers=as_int(payload.get("workers"), 1, "workers"),
        resume=as_bool(payload.get("resume"), True),
        state_file=state_file,
        report_json=report_json,
    )
    return {
        "result": {
            "exit_code": code,
            "input_dir": str(input_dir),
            "output_dir": str(output_dir),
            "report_json": str(report_json) if report_json else None,
            "state_file": str(state_file) if state_file else None,
            "log": log,
        }
    }


def api_retry_failed(payload: dict[str, Any]) -> dict[str, Any]:
    report_file_text = str(payload.get("report_file", "")).strip()
    if not report_file_text:
        raise RuntimeError("report_file is required")

    report_file = to_path(report_file_text)
    ensure_file(report_file, "report_file")

    report_json_text = str(payload.get("report_json", "")).strip()
    report_json = to_path(report_json_text) if report_json_text else None

    code, log = capture_call(
        retry_failed_from_report,
        report_file=report_file,
        retry=as_int(payload.get("retry"), 0, "retry"),
        overwrite=as_bool(payload.get("overwrite"), False),
        dry_run=as_bool(payload.get("dry_run"), False),
        workers=as_int(payload.get("workers"), 1, "workers"),
        crf=payload.get("crf"),
        preset=payload.get("preset"),
        report_json=report_json,
    )
    return {
        "result": {
            "exit_code": code,
            "report_file": str(report_file),
            "report_json": str(report_json) if report_json else None,
            "log": log,
        }
    }


class NasWebHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        clean_path = self.path.split("?", 1)[0]
        if clean_path == "/api/health":
            self.send_json(HTTPStatus.OK, {"status": "ok"})
            return

        if clean_path == "/":
            self.path = "/index.html"
        return super().do_GET()

    def handle_upload(self) -> None:
        parsed = urlsplit(self.path)
        query = parse_qs(parsed.query)
        filename_text = query.get("filename", [""])[0].strip()
        if not filename_text:
            filename_text = self.headers.get("X-File-Name", "").strip()
        if not filename_text:
            raise RuntimeError("filename is required, use ?filename=video.mp4")

        length_text = self.headers.get("Content-Length", "0")
        try:
            total_size = int(length_text)
        except ValueError as error:
            raise RuntimeError("invalid Content-Length") from error
        if total_size <= 0:
            raise RuntimeError("request body is empty")

        target_path = allocate_upload_path(filename_text)
        remain = total_size
        try:
            with target_path.open("wb") as output:
                while remain > 0:
                    chunk = self.rfile.read(min(UPLOAD_CHUNK_SIZE, remain))
                    if not chunk:
                        raise RuntimeError("request body ended unexpectedly")
                    output.write(chunk)
                    remain -= len(chunk)
        except Exception:
            with contextlib.suppress(FileNotFoundError):
                target_path.unlink()
            raise

        self.send_json(
            HTTPStatus.OK,
            {
                "result": {
                    "file": str(target_path),
                    "filename": Path(target_path).name,
                    "size": total_size,
                }
            },
        )

    def do_POST(self) -> None:
        clean_path = self.path.split("?", 1)[0]
        if clean_path == "/api/upload":
            try:
                self.handle_upload()
            except RuntimeError as error:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            except Exception as error:  # noqa: BLE001
                self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(error)})
            return

        handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "/api/inspect": api_inspect,
            "/api/transcode": api_transcode,
            "/api/batch-inspect": api_batch_inspect,
            "/api/batch-transcode": api_batch_transcode,
            "/api/retry-failed": api_retry_failed,
        }
        handler = handlers.get(clean_path)
        if handler is None:
            self.send_json(HTTPStatus.NOT_FOUND, {"error": f"unknown api path: {clean_path}"})
            return

        length_text = self.headers.get("Content-Length", "0")
        try:
            length = int(length_text)
        except ValueError:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid Content-Length"})
            return

        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError as error:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": f"invalid json: {error}"})
            return

        if not isinstance(payload, dict):
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "payload should be JSON object"})
            return

        try:
            result = handler(payload)
            self.send_json(HTTPStatus.OK, result)
        except FileNotFoundError as error:
            self.send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"{error.filename or 'command'} not found. check PATH/dependencies."},
            )
        except RuntimeError as error:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        except Exception as error:  # noqa: BLE001
            self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(error)})


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="video_nas_web",
        description="Serve local web UI for video NAS inspect/transcode test.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="listen host")
    parser.add_argument("--port", type=int, default=8765, help="listen port")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.port <= 0:
        raise RuntimeError("--port should be > 0")
    if not WEB_DIR.exists():
        raise RuntimeError(f"web directory not found: {WEB_DIR}")

    index_file = WEB_DIR / "index.html"
    if not index_file.is_file():
        raise RuntimeError(f"web index not found: {index_file}")

    address = (args.host, args.port)
    server = ThreadingHTTPServer(address, NasWebHandler)
    print(f"Open: http://{args.host}:{args.port}")
    print(f"Web root: {WEB_DIR}")
    print(f"Runtime root: {ROOT_DIR}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
