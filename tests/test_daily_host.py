"""Exercise the real Linux host wrapper without allocating devices or sending messages."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform.startswith("linux"), "Docker host uses Linux locks and /proc")
class DockerHost(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = self.root / "archive"
        self.index = self.archive / "batch.fixture" / "TC-02"
        self.index.parent.mkdir(parents=True)
        (self.root / "config.json").write_text("{}")
        self.stub("docker", """
if [[ $1 == image ]]; then echo "$UCM_DAILY_IMAGE"; exit 0; fi
[[ $1 == run ]] || exit 90
printf '%s\\n' "$@" >"$UCM_DOCKER_WORK_ROOT/args"
exit 125
""")
        self.env = dict(PATH=str(self.root) + os.pathsep + os.environ["PATH"], HOME=str(self.root),
                        UCM_TEST_NPU="2,4", UCM_SESSION_INDEX=str(self.index), UCM_DAILY_CASE="TC-02",
                        UCM_DAILY_ARCHIVE=str(self.archive), UCM_DOCKER_WORK_ROOT=str(self.root),
                        UCM_DAILY_IMAGE="sha256:" + "a"*64, UCM_MODEL=str(self.root),
                        UCM_NOTIFY_WHEN="off", UCM_RELEASE_LOCK="1"*64,
                        UCM_DSH_API_KEY="fixture-key", UCM_XIAOLUBAN_TOKEN="fixture-token")

    def stub(self, name, body):
        exe = self.root / name
        exe.write_text("#!/bin/bash\nset -eu\n" + body)
        exe.chmod(0o700)

    def invoke(self, expected):
        job = subprocess.run(["bash", str(ROOT / "scripts/run-a2-docker-daily.sh"), "dsh"],
                             capture_output=True, text=True, env=self.env, timeout=15)
        self.assertEqual(job.returncode, expected, job.stdout + job.stderr)
        session = Path(self.index.read_text().strip())
        self.assertEqual(session.parent, self.archive)
        record = json.loads((session / "daily-result.json").read_text())
        self.assertEqual(record["status"], "incomplete")
        self.assertEqual(record["mode"], "dsh")
        self.assertEqual(record["exitCode"], expected)
        self.assertEqual(record["runId"], (session / "run-id").read_text().strip())
        self.assertFalse((session / "notification.json").exists())
        return record

    def test_build_context_is_limited_and_cli_test_is_offline(self):
        self.stub("docker", """
case "$1" in
  build) tar -tf - >"$HOME/context" ;;
  image) echo "$UCM_DAILY_IMAGE" ;;
  run) printf '%s\n' "$@" >"$HOME/loopback" ;;
  *) exit 78 ;;
esac
""")
        env = dict(self.env, ENGINE_IMAGE="example.org/engine@sha256:" + "b"*64, OUTPUT_IMAGE="test:daily")
        cmd = ["bash", str(ROOT / "scripts/build-daily-image.sh")]
        subprocess.run(cmd, env=env, check=True, capture_output=True, timeout=15)
        self.assertEqual(set((self.root / "context").read_text().splitlines()),
                         {"docker/daily/Dockerfile", "scripts/restore-daily-tools.sh"})
        args = (self.root / "loopback").read_text()
        self.assertIn("--network\nnone", args)
        self.assertIn("tests/dsh_loopback.py", args)
        self.assertNotIn("fixture-key", args)
        env["ENGINE_IMAGE"] = "example.org/engine:latest"
        self.assertEqual(subprocess.run(cmd, env=env, capture_output=True, timeout=15).returncode, 2)

    def test_docker_start_failure(self):
        self.assertEqual(self.invoke(125)["phase"], "docker-start")
        args = (self.root / "args").read_text().splitlines()
        self.assertEqual(args[-1], "dsh")
        for item in ("/dev/davinci2", "/dev/davinci4", "UCM_TEST_NPU=0,1", "UCM_RELEASE_LOCK",
                     "UCM_DSH_API_KEY", str(self.root) + ":/models/daily:ro"):
            self.assertIn(item, args)
        for item in ("fixture-key", "fixture-token", "UCM_XIAOLUBAN_TOKEN"):
            self.assertNotIn(item, " ".join(args))

    def test_overlap_index_and_recovery(self):
        import fcntl
        lock_folder = self.archive / "locks"
        lock_folder.mkdir()
        host = subprocess.check_output(["hostname"], text=True).strip()
        with (lock_folder / (host + "-npu-4.host.lock")).open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            first = self.invoke(2)
            self.assertEqual(first["phase"], "lock")
            self.assertFalse((self.root / "args").exists())
        self.index = self.archive / "batch.next" / "TC-02"
        self.index.parent.mkdir()
        self.env["UCM_SESSION_INDEX"] = str(self.index)
        second = self.invoke(125)
        self.assertEqual(second["phase"], "docker-start")
        self.assertNotEqual(first["runId"], second["runId"])

    def test_watchdog_only_stops_confirmed_session_container(self):
        self.stub("docker", """
case "$1" in
    image) echo "$UCM_DAILY_IMAGE" ;;
    run) exit 124 ;;
    container)
      id=${!#}
      owner=${id#ucm-daily-}
      if [[ $FIXTURE_MATCH != 1 ]]; then owner=other; fi
      printf '%s %064d\\n' "$owner" 1 ;;
    stop) printf '%s\\n' "$@" >"$HOME/stopped" ;;
    *) exit 99 ;;
esac
""")
        self.env.update(UCM_DAILY_TIMEOUT="9000", FIXTURE_MATCH="0")
        self.invoke(124)
        self.assertFalse((self.root / "stopped").exists())
        self.index = self.archive / "batch.retry" / "TC-02"
        self.index.parent.mkdir()
        self.env.update(UCM_SESSION_INDEX=str(self.index), FIXTURE_MATCH="1")
        self.invoke(124)
        self.assertEqual((self.root / "stopped").read_text().splitlines(), ["stop", "--time", "20", "1".zfill(64)])
