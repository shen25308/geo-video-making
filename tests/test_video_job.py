"""Exercise disconnects and stale process state without loading video models."""
import importlib.util
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

SOURCE = Path(__file__).parents[1] / "scripts/video_job.py"
spec = importlib.util.spec_from_file_location("video_job", SOURCE)
video_job = importlib.util.module_from_spec(spec)
spec.loader.exec_module(video_job)

FAKE_RENDERER = '''\
import argparse
import json
import os
from pathlib import Path
import sys
import time

p = argparse.ArgumentParser()
p.add_argument("--output-dir", type=Path, required=True)
p.add_argument("--fail-early", action="store_true")
a, _ = p.parse_known_args()
if a.fail_early:
    print("deliberate startup failure", flush=True)
    raise SystemExit(7)
a.output_dir.mkdir()
(a.output_dir / "received.json").write_text(json.dumps(sys.argv[1:]))
report = {"status": "running", "stage": "render", "pid": os.getpid(), "sid": os.getsid(0)}
def save():
    tmp = a.output_dir / "report.tmp"
    tmp.write_text(json.dumps(report))
    tmp.replace(a.output_dir / "report.json")
save()
print("renderer running", flush=True)
while not (a.output_dir / "release").exists():
    time.sleep(0.02)
report["status"] = "completed"
save()
print("renderer finished", flush=True)
'''


@unittest.skipUnless(os.name == "posix", "detached sessions require POSIX")
class VideoJobBehavior(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "scripts").mkdir()
        shutil.copyfile(SOURCE, self.root / "scripts/video_job.py")
        (self.root / ".venv/bin").mkdir(parents=True)
        (self.root / ".venv/bin/python").symlink_to(sys.executable)
        (self.root / "make_video.py").write_text(FAKE_RENDERER)
        self.output = self.root / "outputs/clip"
        self.pids = []

    def tearDown(self):
        for pid in self.pids:
            if video_job._process_snapshot(pid)[0]:
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        self.temp.cleanup()

    def cli(self, *args):
        return subprocess.run([sys.executable, "-Wdefault", str(self.root / "scripts/video_job.py"), *args],
                              cwd=self.root, capture_output=True, text=True, timeout=3)

    def launch(self, *extra):
        result = self.cli("start", "source.mp4", "--output-dir", str(self.output), *extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        value = json.loads(result.stdout)
        self.pids.append(value["pid"])
        return value

    def await_status(self, expected):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = video_job.status(self.output)
            if result["status"] == expected:
                return result
            time.sleep(0.02)
        self.fail(f"expected {expected}, got {result}")

    def test_render_survives_launcher_exit_and_status_reconnects(self):
        launch = self.launch()
        running = self.await_status("running")
        self.assertEqual(running["report"]["sid"], launch["pid"])
        self.assertEqual(running["stage"], "render")
        # The renderer is still waiting after launcher stdout has closed.
        self.assertFalse((self.output / "release").exists())
        (self.output / "release").touch()
        self.await_status("completed")
        reconnected = self.cli("status", str(self.output))
        self.assertEqual(json.loads(reconnected.stdout)["status"], "completed")
        self.assertIn("renderer running", Path(launch["launch_log"]).read_text())

    def test_arguments_are_passed_literally_without_a_shell(self):
        marker = self.root / "must-not-exist"
        prompt = f"quotes ' \" 中文 $(touch {marker}); `touch {marker}`"
        self.launch("--prompt", prompt)
        self.await_status("running")
        args = json.loads((self.output / "received.json").read_text())
        self.assertEqual(args[-2:], ["--prompt", prompt])
        metadata = json.loads(self.output.with_name("clip.job.json").read_text())
        self.assertEqual(metadata["command"][-2:], ["--prompt", prompt])
        self.assertEqual(metadata["command"][0], str(self.root / ".venv/bin/python"))
        self.assertFalse(marker.exists())

    def test_exited_renderer_cannot_keep_showing_running(self):
        launch = self.launch()
        self.await_status("running")
        os.killpg(launch["pid"], signal.SIGKILL)
        result = self.await_status("interrupted")
        self.assertEqual(result["report"]["status"], "running")
        self.assertIn("without a terminal report", result["reason"])

    def test_failure_before_report_creation_has_persistent_log(self):
        launch = self.launch("--fail-early")
        self.await_status("launch_failed")
        self.assertFalse(self.output.exists())
        self.assertIn("deliberate startup failure", Path(launch["launch_log"]).read_text())

    def test_existing_reservation_never_launches_duplicate_work(self):
        self.launch()
        result = self.cli("start", "source.mp4", "--output-dir", str(self.output))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(list(self.output.parent.glob("*.job.json"))), 1)

    def test_reused_pid_is_not_the_running_job(self):
        self.launch()
        self.await_status("running")
        with mock.patch.object(video_job, "_process_snapshot", return_value=(True, {"start_time": "different"})):
            self.assertEqual(video_job.status(self.output)["status"], "interrupted")

    def test_unverifiable_identity_is_unknown(self):
        self.launch()
        self.await_status("running")
        with mock.patch.object(video_job, "_process_snapshot", return_value=(None, None)):
            self.assertEqual(video_job.status(self.output)["status"], "unknown")

    def test_old_heartbeat_is_stale_even_while_process_lives(self):
        self.launch()
        result = self.await_status("running")
        report = result["report"]
        report["updated_at"] = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
        (self.output / "report.json").write_text(json.dumps(report))
        result = video_job.status(self.output)
        self.assertEqual(result["status"], "stale")
        self.assertTrue(result["process_alive"])
        self.assertGreater(result["heartbeat_age_seconds"], 60)

    def test_terminal_report_from_another_pid_is_not_this_jobs_result(self):
        launch = self.launch()
        self.await_status("running")
        (self.output / "report.json").write_text(json.dumps({"status": "completed", "pid": launch["pid"] + 1}))
        result = video_job.status(self.output)
        self.assertEqual(result["status"], "running")
        self.assertIn("ignoring", result["reason"])

    def test_metadata_write_failure_cleans_up_spawned_process(self):
        children = []
        real_popen = subprocess.Popen

        def spawn(*args, **kwargs):
            child = real_popen(*args, **kwargs)
            children.append(child)
            self.pids.append(child.pid)
            return child

        with mock.patch.object(video_job, "ROOT", self.root), \
                mock.patch.object(video_job.subprocess, "Popen", side_effect=spawn), \
                mock.patch.object(video_job, "_write_json", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                video_job.start(["source.mp4", "--output-dir", str(self.output)])
        self.assertEqual(len(children), 1)
        self.assertIsNotNone(children[0].poll())


if __name__ == "__main__":
    unittest.main()
