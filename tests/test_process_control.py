"""Exercise real subprocess failures under an independent safety watchdog."""
import os
from pathlib import Path
import signal
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
HARNESS = r'''
import os, pathlib, signal, subprocess, sys, time
sys.path.insert(0, str(pathlib.Path.cwd() / "studio"))
from process_control import run_logged, stop_process, TAIL_CHARACTERS
REGISTER = "import os; open(os.environ['GEO_PROCESS_TEST_GROUPS'], 'a').write(str(os.getpgrp()) + '\\n'); "
def child(source):
    return [sys.executable, '-u', '-c', REGISTER + source]
def live(pid):
    try:
        return pathlib.Path(f'/proc/{pid}/stat').read_text().split()[2] != 'Z'
    except FileNotFoundError:
        return False
'''


@unittest.skipUnless(os.name == "posix", "Process group tests require POSIX")
class ProcessControlBehavior(unittest.TestCase):
    def run_case(self, source):
        with tempfile.TemporaryDirectory() as folder:
            env = dict(os.environ, GEO_PROCESS_TEST_GROUPS=str(Path(folder) / "groups"),
                       GEO_PROCESS_TEST_DIR=folder)
            runner = subprocess.Popen([sys.executable, "-c", HARNESS + textwrap.dedent(source)],
                                      cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True, start_new_session=True)
            try:
                stdout, stderr = runner.communicate(timeout=12)
                self.assertEqual(runner.returncode, 0, stdout + stderr)
            finally:
                # Keep a broken implementation from leaving test workers alive,
                # even when its session differs from the watchdog's session.
                groups = {runner.pid}
                registry = Path(env["GEO_PROCESS_TEST_GROUPS"])
                if registry.exists():
                    groups.update(int(value) for value in registry.read_text().splitlines())
                for group in groups:
                    try:
                        os.killpg(group, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                runner.communicate(timeout=2)

    def test_stop_unblocks_full_stdout_and_buffered_stdin(self):
        self.run_case('''
            p = subprocess.Popen(child("import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); print('x'*2000000,flush=True); time.sleep(60)"),
                                 stdout=subprocess.PIPE, start_new_session=True)
            time.sleep(.2)
            started = time.monotonic()
            stop_process(p, .1)
            assert p.poll() is not None and time.monotonic() - started < 2
            p = subprocess.Popen(child("import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(60)"),
                                 stdin=subprocess.PIPE, start_new_session=True)
            time.sleep(.2)
            fd = p.stdin.fileno()
            os.set_blocking(fd, False)
            try:
                while True:
                    os.write(fd, b'x' * 4096)
            except BlockingIOError:
                pass
            os.set_blocking(fd, True)
            p.stdin.write(b'buffered data waiting to flush')
            started = time.monotonic()
            stop_process(p, .1)
            assert p.poll() is not None and time.monotonic() - started < 2
        ''')

    def test_stop_group_cleans_child_after_leader_exits(self):
        self.run_case('''
            nested = [sys.executable, '-c', 'import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(60)']
            source = f"import subprocess,time; c=subprocess.Popen({nested!r}); print(c.pid,flush=True); time.sleep(.2)"
            p = subprocess.Popen(child(source), stdout=subprocess.PIPE, start_new_session=True)
            descendant = int(p.stdout.readline())
            p.wait(timeout=2)
            assert live(descendant)
            stop_process(p, .1, process_group=True)
            time.sleep(.1)
            assert not live(descendant), descendant
        ''')

    def test_logged_output_drains_both_streams_and_bounds_memory(self):
        self.run_case('''
            log = pathlib.Path(os.environ['GEO_PROCESS_TEST_DIR']) / 'output.log'
            lengths = []
            result = run_logged(child("import sys; sys.stdout.write('x'*2000000); sys.stdout.flush(); print('final diagnostic',file=sys.stderr)"),
                                'test', log, timeout=5, idle_timeout=2,
                                on_line=lambda line: lengths.append(len(line)))
            assert result.returncode == 0
            assert result.stdout.endswith('final diagnostic\\n')
            assert len(result.stdout) <= TAIL_CHARACTERS
            assert log.stat().st_size == 2000000 + len('final diagnostic\\n')
            assert max(lengths) < 80000
        ''')

    def test_idle_timeout_cleans_process_tree_and_keeps_diagnostics(self):
        self.run_case('''
            log = pathlib.Path(os.environ['GEO_PROCESS_TEST_DIR']) / 'timeout.log'
            nested = [sys.executable, '-c', 'import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(60)']
            source = f"import subprocess,signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); c=subprocess.Popen({nested!r}); print('child='+str(c.pid),flush=True); time.sleep(60)"
            try:
                run_logged(child(source), 'render', log, timeout=8, idle_timeout=.3)
                assert False, 'Expected a timeout'
            except RuntimeError as exc:
                assert '停滞' in str(exc) and str(log) in str(exc) and 'child=' in str(exc)
            descendant = int(log.read_text().split('child=')[1].splitlines()[0])
            time.sleep(.1)
            assert not live(descendant), descendant
        ''')

    def test_active_output_does_not_extend_total_deadline(self):
        self.run_case('''
            source = "import time\\nwhile True:\\n print('working',flush=True); time.sleep(.02)"
            started = time.monotonic()
            try:
                run_logged(child(source), 'render', None, timeout=.3, idle_timeout=2)
                assert False, 'Expected a timeout'
            except RuntimeError as exc:
                assert '超时' in str(exc) and 'working' in str(exc)
            assert time.monotonic() - started < 2
        ''')

    def test_callback_base_exception_is_preserved_and_child_stopped(self):
        self.run_case('''
            class Cancelled(BaseException):
                pass
            original = Cancelled('keep the original exception')
            def cancel(line):
                raise original
            try:
                run_logged(child("import time; print('ready',flush=True); time.sleep(60)"),
                           'render', None, timeout=5, idle_timeout=2, on_line=cancel)
                assert False, 'Expected cancellation'
            except Cancelled as exc:
                assert exc is original
            groups = pathlib.Path(os.environ['GEO_PROCESS_TEST_GROUPS']).read_text().splitlines()
            assert groups and all(not live(int(pid)) for pid in groups)
        ''')

    def test_nonzero_exit_contains_stderr_and_log_path(self):
        self.run_case('''
            log = pathlib.Path(os.environ['GEO_PROCESS_TEST_DIR']) / 'failure.log'
            try:
                run_logged(child("import sys; print('encoding failed',file=sys.stderr); sys.exit(7)"),
                           'render', log, timeout=5, idle_timeout=2)
                assert False, 'Expected failure'
            except RuntimeError as exc:
                assert '7' in str(exc) and 'encoding failed' in str(exc) and str(log) in str(exc)
        ''')

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'Requires FFmpeg')
    def test_rvm_inference_failure_keeps_error_and_stops_real_ffmpeg_pipes(self):
        self.run_case('''
            import importlib.util, types
            from unittest import mock
            folder = pathlib.Path(os.environ['GEO_PROCESS_TEST_DIR'])
            video = folder / 'source.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=s=64x64:r=30',
                            '-t', '2', '-c:v', 'libx264', '-threads', '1', str(video)],
                           check=True, timeout=5, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            script = pathlib.Path('studio/工具/rvm-background-replace/scripts/replace_background.py')
            spec = importlib.util.spec_from_file_location('rvm_worker_under_test', script)
            worker = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(worker)
            background, model = folder / 'background.png', folder / 'model.onnx'
            background.touch()
            model.touch()
            original = RuntimeError('injected inference failure')
            def fail_inference(*args, **kwargs):
                raise original
            fake_ort = types.SimpleNamespace(SessionOptions=types.SimpleNamespace,
                InferenceSession=lambda *args, **kwargs: types.SimpleNamespace(run=fail_inference))
            processes = []
            popen = subprocess.Popen
            def tracking_popen(*args, **kwargs):
                process = popen(*args, **kwargs)
                processes.append(process)
                return process
            argv = [str(script), str(video), '--background', str(background), '--model', str(model),
                    '--work-dir', str(folder / 'matte'), '--output', str(folder / 'output.mp4')]
            started = time.monotonic()
            with mock.patch.dict(sys.modules, {'onnxruntime': fake_ort}), \
                 mock.patch.object(sys, 'argv', argv), \
                 mock.patch.object(worker, 'digest', return_value=worker.MODEL_SHA), \
                 mock.patch.object(worker.sp, 'Popen', side_effect=tracking_popen):
                try:
                    worker.main()
                    assert False, 'Expected inference failure'
                except RuntimeError as exc:
                    assert exc is original
            assert time.monotonic() - started < 4
            assert len(processes) >= 3
            assert all(process.poll() is not None for process in processes)
        ''')


if __name__ == '__main__':
    unittest.main()
