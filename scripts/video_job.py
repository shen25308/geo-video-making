#!/usr/bin/env python3
"""Launch video work independently of a terminal; query it after reconnecting.

The render survives a closed terminal/connection, provided the cloud machine
keeps running. This is not a queue and cannot survive VM shutdown or eviction.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import warnings

ROOT = Path(__file__).resolve().parents[1]
TERMINAL = {"completed", "failed", "interrupted"}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _paths(output):
    output = Path(output).expanduser().resolve()
    return output, output.with_name(output.name + ".job.json"), output.with_name(output.name + ".launch.log")


def _write_json(path, value):
    """Readers see either the old or the complete new metadata."""
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=path.name + ".", delete=False) as stream:
            temp = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _read_json(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("expected a JSON object")
        return value, None
    except FileNotFoundError:
        return None, None
    except (OSError, ValueError) as exc:
        return None, str(exc)


def _process_snapshot(pid):
    """Return (alive, identity); alive=None means inspection is unavailable."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None, None
    if Path("/proc").is_dir():
        try:
            # A process name can itself contain spaces or ')' characters.
            stat = Path(f"/proc/{pid}/stat").read_text()
            fields = stat[stat.rfind(")") + 2:].split()
        except FileNotFoundError:
            return False, None
        except (OSError, IndexError):
            return None, None
        try:
            boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
            identity = {"kind": "proc", "start_time": fields[19], "boot_id": boot}
            return fields[0] not in {"Z", "X"}, identity
        except (OSError, IndexError):
            return None, None
    try:
        result = subprocess.run(["ps", "-p", str(pid), "-o", "stat=", "-o", "lstart="],
                                capture_output=True, text=True, timeout=3, check=False)
        if result.returncode == 1 and not result.stdout.strip():
            return False, None
        state, started = result.stdout.strip().split(maxsplit=1)
        if result.returncode or not started:
            return None, None
        return state[0] not in {"Z", "X"}, {"kind": "ps", "start_time": started}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None, None


def status(output):
    output, metadata_path, log_path = _paths(output)
    metadata, metadata_error = _read_json(metadata_path)
    report, report_error = _read_json(output / "report.json")
    result = {"status": "unknown", "output_dir": str(output),
              "job_file": str(metadata_path), "launch_log": str(log_path)}
    report_matches = bool(report and metadata and isinstance(metadata.get("pid"), int)
                          and report.get("pid") == metadata["pid"])
    if metadata:
        for key in ("pid", "started_at", "returncode", "error"):
            if key in metadata:
                result[key] = metadata[key]
    if report:
        result["report"] = report
        if report_matches or not metadata:
            for key in ("stage", "stage_label", "updated_at"):
                if key in report:
                    result[key] = report[key]
        if report.get("status") in TERMINAL and (report_matches or (not metadata and not metadata_error)):
            result["status"] = report["status"]
            return result
    if metadata_error or report_error:
        result["error"] = metadata_error or report_error
        return result
    if not metadata:
        result["reason"] = "no job metadata; process identity cannot be verified"
        return result
    if metadata.get("status") == "launch_failed":
        result["status"] = "launch_failed"
        return result
    pid = metadata.get("pid")
    alive, identity = _process_snapshot(pid)
    expected = metadata.get("process_identity")
    result["process_alive"] = alive
    if alive is False or (identity is not None and expected is not None and identity != expected):
        result["process_alive"] = False
        result["status"] = "interrupted" if report else "launch_failed"
        result["reason"] = "render process exited without a terminal report"
    elif alive and identity is not None and identity == expected:
        result["status"] = "running" if report else "starting"
        if report and not report_matches:
            result["reason"] = "report PID does not match; ignoring its reported state"
        if report_matches and report.get("updated_at"):
            try:
                updated = datetime.fromisoformat(report["updated_at"])
                age = max(0, (datetime.now(timezone.utc) - updated).total_seconds())
                result["heartbeat_age_seconds"] = round(age, 1)
                if age > 60:
                    result.update(status="stale", reason="process is alive but its report heartbeat is over 60 seconds old")
            except (TypeError, ValueError):
                result.update(status="unknown", reason="report heartbeat timestamp is invalid")
    else:
        result["reason"] = "process identity cannot be verified"
    return result


def _stop_failed_launch(process):
    """Do not orphan a renderer if persisting its metadata fails."""
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)


def start(arguments):
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--entry", choices=["single", "four"], default="single")
    parsed, _ = parser.parse_known_args(arguments)
    output, metadata_path, log_path = _paths(parsed.output_dir)
    if output.exists():
        raise FileExistsError(f"输出目录必须是新目录：{output}")
    python = ROOT / ".venv/bin/python"
    if not python.is_file():
        raise FileNotFoundError(f"找不到项目 Python，请先运行 scripts/setup_cloud.sh：{python}")
    renderer_arguments = list(arguments)
    for index, value in enumerate(renderer_arguments):
        if value == "--entry":
            del renderer_arguments[index:index + 2]
            break
        if value.startswith("--entry="):
            del renderer_arguments[index]
            break
    entry = "make_four.py" if parsed.entry == "four" else "make_video.py"
    command = [str(python), "-u", str(ROOT / entry), *renderer_arguments]
    metadata = {"status": "starting", "output_dir": str(output),
                "started_at": _now(), "command": command, "cwd": str(Path.cwd()),
                "launch_log": str(log_path)}
    output.parent.mkdir(parents=True, exist_ok=True)
    # Reserve the sibling file, never the output directory make_video must create.
    descriptor = os.open(metadata_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(metadata, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        metadata_path.unlink(missing_ok=True)
        raise
    process = None
    try:
        with log_path.open("x", encoding="utf-8") as log:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=subprocess.STDOUT,
                                       start_new_session=True, close_fds=True)
        _, identity = _process_snapshot(process.pid)
        metadata.update(pid=process.pid, process_identity=identity, status="started")
        returncode = process.poll()
        if returncode is not None:
            metadata.update(returncode=returncode)
        _write_json(metadata_path, metadata)
    except BaseException as exc:
        if process is not None:
            _stop_failed_launch(process)
        metadata.update(status="launch_failed", error=str(exc))
        try:
            _write_json(metadata_path, metadata)
        except OSError:
            pass
        raise
    # Intentionally do not wait: the child owns an independent session and files.
    # Popen normally warns about this deliberate hand-off when warnings are on.
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=ResourceWarning,
                                message=rf"subprocess {process.pid} is still running")
        del process
    return status(output)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__, usage="%(prog)s {start MAKE_VIDEO_ARGS... | status OUTPUT_DIR}")
    if not argv or argv[0] in {"-h", "--help"}:
        parser.print_help()
        return 0
    try:
        if argv[0] == "start":
            args = argv[1:]
            if args and args[0] == "--":
                args = args[1:]
            result = start(args)
        elif argv[0] == "status" and len(argv) == 2:
            result = status(argv[1])
        else:
            parser.error("使用 start 后跟制作参数，或 status 后跟输出目录")
        print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
