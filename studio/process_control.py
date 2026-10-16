"""Bounded subprocess execution and cleanup for the cloud video pipeline."""
from __future__ import annotations

import codecs
import math
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import time


TAIL_CHARACTERS = 12_000


def _close_pipe(pipe):
    if pipe is None:
        return
    # BufferedWriter.close() flushes first and can block forever on a full
    # child's stdin. Close its raw descriptor before closing the wrapper.
    raw = pipe
    while True:
        inner = getattr(raw, "buffer", None) or getattr(raw, "raw", None)
        if inner is None:
            break
        raw = inner
    for stream in (raw, pipe):
        try:
            stream.close()
        except (OSError, ValueError):
            pass


def _signal_process(process, sig, process_group):
    try:
        if process_group and os.name == "posix":
            # The leader may have exited while its descendants still own pipes.
            os.killpg(process.pid, sig)
        elif process.poll() is None:
            process.send_signal(sig)
    except ProcessLookupError:
        pass


def _group_exists(process):
    try:
        os.killpg(process.pid, 0)
        return True
    except ProcessLookupError:
        return False


def stop_process(process, grace_seconds=3.0, *, process_group=False):
    """Close pipes, then stop/reap a process with bounded TERM and KILL waits.

    ``process_group=True`` requires the caller to use ``start_new_session=True``.
    It also cleans descendants when the original process has already exited.
    """
    if process is None:
        return
    grace_seconds = float(grace_seconds)
    if not math.isfinite(grace_seconds) or grace_seconds < 0:
        raise ValueError("grace_seconds must be finite and nonnegative")
    for pipe in (process.stdin, process.stdout, process.stderr):
        _close_pipe(pipe)
    grouped = process_group and os.name == "posix"
    _signal_process(process, signal.SIGTERM, grouped)
    deadline = time.monotonic() + grace_seconds
    try:
        process.wait(timeout=grace_seconds)
    except subprocess.TimeoutExpired:
        pass
    if grouped:
        while _group_exists(process) and time.monotonic() < deadline:
            time.sleep(min(0.05, max(0, deadline - time.monotonic())))
        # Always address the group, including an exited leader's descendants.
        _signal_process(process, signal.SIGKILL, True)
    elif process.poll() is None:
        _signal_process(process, signal.SIGKILL, False)
    try:
        process.wait(timeout=max(1.0, min(grace_seconds, 3.0)))
    except subprocess.TimeoutExpired:
        # A process in an uninterruptible kernel wait cannot be reaped yet.
        # Cleanup must still return so that the original failure is reported.
        pass


def run_logged(command, label, log_path, *, timeout=3600, idle_timeout=300,
               on_line=None, start_new_session=True):
    """Run a command, streaming merged output to disk with bounded diagnostics.

    Deadlines measure elapsed time and actual subprocess output, respectively.
    The callback receives complete lines without their trailing newline. An
    exception raised by the caller's callback is preserved after cleanup.
    """
    for name, value in (("timeout", timeout), ("idle_timeout", idle_timeout)):
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive")
    process = None
    log = None
    tail = ""
    pending = ""
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    selector = selectors.DefaultSelector()
    location = f"\n记录：{log_path}" if log_path is not None else ""

    def accept(chunk):
        nonlocal tail, pending
        if not chunk:
            return
        tail = (tail + chunk)[-TAIL_CHARACTERS:]
        if log is not None:
            log.write(chunk)
            log.flush()
        if on_line is not None:
            pending += chunk
            lines = pending.split("\n")
            pending = lines.pop()
            for line in lines:
                on_line(line.rstrip("\r"))
            # A malformed tool emitting no newline must not grow memory forever.
            while len(pending) > TAIL_CHARACTERS:
                on_line(pending[:TAIL_CHARACTERS])
                pending = pending[TAIL_CHARACTERS:]

    try:
        if log_path is not None:
            path = Path(log_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            log = path.open("w", encoding="utf-8", buffering=1)
        try:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       start_new_session=start_new_session, bufsize=0)
        except FileNotFoundError as exc:
            raise RuntimeError(f"{label}失败：找不到程序 {command[0]}。{location}") from exc
        selector.register(process.stdout, selectors.EVENT_READ)
        started = last_output = time.monotonic()
        exited_at = None
        eof = False
        while True:
            now = time.monotonic()
            if now - started >= timeout:
                raise RuntimeError(f"{label}超时（总时限 {timeout:g} 秒）。\n{tail}{location}")
            if now - last_output >= idle_timeout:
                raise RuntimeError(f"{label}停滞（{idle_timeout:g} 秒没有进度输出）。\n{tail}{location}")
            returncode = process.poll()
            if returncode is not None:
                exited_at = exited_at or now
                if eof or now - exited_at >= 0.5:
                    break
            delay = min(0.2, timeout - (now - started), idle_timeout - (now - last_output))
            events = selector.select(max(0, delay)) if not eof else ()
            if not events:
                if returncode is not None:
                    break
                if eof:
                    time.sleep(min(0.05, max(0, delay)))
                continue
            chunk = os.read(process.stdout.fileno(), 65_536)
            if chunk:
                last_output = time.monotonic()
                accept(decoder.decode(chunk))
            else:
                eof = True
                selector.unregister(process.stdout)
                accept(decoder.decode(b"", final=True))
        if on_line is not None and pending:
            on_line(pending.rstrip("\r"))
        if returncode:
            raise RuntimeError(f"{label}失败（退出码 {returncode}）。\n{tail}{location}")
        return subprocess.CompletedProcess(command, returncode, stdout=tail, stderr=None)
    finally:
        failed = sys.exc_info()[0] is not None
        cleanup_error = None
        for clean in (selector.close,
                      lambda: stop_process(process, process_group=start_new_session),
                      lambda: log.close() if log is not None else None):
            try:
                clean()
            except BaseException as exc:
                cleanup_error = cleanup_error or exc
        if cleanup_error is not None and not failed:
            raise cleanup_error
