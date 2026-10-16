"""Persist rendering state and logs independently of the attached terminal."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import sys
import threading
import time
import traceback
import uuid


def save_json(path: Path, value: dict) -> None:
    """Readers see either the previous report or the complete new report."""
    pending = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        pending.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


class JobInterrupted(BaseException):
    def __init__(self, signum: int):
        self.signum = signum
        super().__init__(f"制作任务收到退出信号 {signum}")


class _LoggedStream:
    def __init__(self, console, log, lock):
        self.console, self.log, self.lock = console, log, lock

    @property
    def encoding(self):
        return "utf-8"

    def isatty(self):
        return False

    def _disconnect_console(self):
        console, self.console = self.console, None
        try:
            descriptor = console.fileno()
            sink = os.open(os.devnull, os.O_WRONLY)
        except (AttributeError, OSError, ValueError):
            # In-memory or already-closed streams have no usable descriptor.
            return
        try:
            # A failed TextIOWrapper.flush() can retain buffered output. Its
            # interpreter-shutdown flush must remain harmless after restoring
            # the original sys.stdout/sys.stderr on leaving this context.
            os.dup2(sink, descriptor)
        except OSError:
            pass
        finally:
            if sink != descriptor:
                os.close(sink)

    def write(self, text):
        with self.lock:
            self.log.write(text)
            self.log.flush()
            if self.console is not None:
                try:
                    self.console.write(text)
                    self.console.flush()
                except (BrokenPipeError, OSError, ValueError):
                    # A closed UI/terminal must not discard a finished video.
                    self._disconnect_console()
        return len(text)

    def flush(self):
        with self.lock:
            self.log.flush()
            if self.console is not None:
                try:
                    self.console.flush()
                except (BrokenPipeError, OSError, ValueError):
                    self._disconnect_console()


class JobState:
    """Checkpoint phases and elapsed time; a heartbeat is not frame progress."""
    def __init__(self, job: Path, report: dict, heartbeat_seconds: float = 15):
        self.job, self.report = job, report
        self.interval = heartbeat_seconds
        self.started = time.monotonic()
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.report.update(status="running", stage="prepare", stage_label="检查素材与运行环境",
                           pid=os.getpid(), started_at=self.now())

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def update(self, **fields):
        with self.lock:
            self.report.update(fields)
            self.report.update(updated_at=self.now(), wall_seconds=round(time.monotonic() - self.started, 3))
            save_json(self.job / "report.json", self.report)

    def stage(self, name, label, **fields):
        self.update(stage=name, stage_label=label, **fields)
        print(f"阶段：{label}", flush=True)

    def _heartbeat(self):
        while not self.stop.wait(self.interval):
            try:
                self.update()
                with self.lock:
                    label = self.report["stage_label"]
                    elapsed = self.report["wall_seconds"]
                print(f"运行中：{label}；累计 {elapsed:.0f} 秒（等待本阶段结果）", flush=True)
            except OSError:
                # The main thread will surface a write failure on its next
                # checkpoint; avoid an unhandled background-thread traceback.
                return

    def __enter__(self):
        self.log = (self.job / "run.log").open("x", encoding="utf-8", buffering=1)
        log_lock = threading.RLock()
        self.stdout = redirect_stdout(_LoggedStream(sys.stdout, self.log, log_lock))
        self.stderr = redirect_stderr(_LoggedStream(sys.stderr, self.log, log_lock))
        self.stdout.__enter__()
        self.stderr.__enter__()
        self.previous_term = None
        try:
            self.update()
            if threading.current_thread() is threading.main_thread():
                self.previous_term = signal.getsignal(signal.SIGTERM)
                signal.signal(signal.SIGTERM, self._terminated)
            self.thread = threading.Thread(target=self._heartbeat, daemon=True)
            self.thread.start()
        except BaseException:
            if self.previous_term is not None:
                signal.signal(signal.SIGTERM, self.previous_term)
            self.stderr.__exit__(None, None, None)
            self.stdout.__exit__(None, None, None)
            self.log.close()
            raise
        return self

    @staticmethod
    def _terminated(signum, frame):
        raise JobInterrupted(signum)

    def __exit__(self, exc_type, exc, tb):
        self.stop.set()
        self.thread.join(timeout=2)
        try:
            if exc is not None:
                interrupted = isinstance(exc, (KeyboardInterrupt, JobInterrupted))
                try:
                    traceback.print_exception(exc_type, exc, tb, file=self.log)
                    self.log.flush()
                    self.update(status="interrupted" if interrupted else "failed",
                                error=str(exc) or type(exc).__name__, error_type=type(exc).__name__)
                except OSError as reporting_error:
                    exc.add_note(f"保存诊断记录失败：{reporting_error}")
            else:
                self.update(status="completed", stage="completed", stage_label="制作完成")
        finally:
            if self.previous_term is not None:
                signal.signal(signal.SIGTERM, self.previous_term)
            self.stderr.__exit__(exc_type, exc, tb)
            self.stdout.__exit__(exc_type, exc, tb)
            self.log.close()
        return False
