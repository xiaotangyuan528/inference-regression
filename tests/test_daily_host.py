"""Exercise the real Linux host wrapper without allocating devices or sending messages."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tasks/daily"))
import npu_policy


@unittest.skipUnless(sys.platform.startswith("linux"), "Docker host uses Linux locks and /proc")
class DockerHost(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = self.root / "archive"
        self.index = self.archive / "batch.fixture" / "TC-02"
        self.index.parent.mkdir(parents=True)
        self.staged = self.index.parent / "inputs.host" / "wheel"
        (self.staged / "dist").mkdir(parents=True)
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
                        UCM_STAGED_CANDIDATE=str(self.staged),
                        UCM_NOTIFY_WHEN="off", UCM_RELEASE_LOCK="1"*64,
                        UCM_DSH_API_KEY="fixture-key", UCM_XIAOLUBAN_TOKEN="fixture-token")

    def stub(self, name, body):
        exe = self.root / name
        exe.write_text("#!/bin/bash\nset -eu\n" + body)
        exe.chmod(0o700)

    def invoke(self, expected, mode="dsh"):
        batch = self.index.parent.parent if self.index.parent.name == "indices" else self.index.parent
        self.env["UCM_STAGED_CANDIDATE"] = str(batch / "inputs.host" / "wheel")
        (Path(self.env["UCM_STAGED_CANDIDATE"]) / "dist").mkdir(parents=True, exist_ok=True)
        job = subprocess.run(["bash", str(ROOT / "scripts/run-a2-docker-daily.sh"), mode],
                             capture_output=True, text=True, env=self.env, timeout=15)
        self.assertEqual(job.returncode, expected, job.stdout + job.stderr)
        session = Path(self.index.read_text().strip())
        self.assertEqual(session.parent, self.archive)
        record = json.loads((session / "daily-result.json").read_text())
        self.assertEqual(record["status"], "incomplete")
        self.assertEqual(record["mode"], mode)
        self.assertEqual(record["exitCode"], expected)
        self.assertEqual(record["runId"], (session / "run-id").read_text().strip())
        self.assertFalse((session / "notification.json").exists())
        return record

    def test_image_entrypoint_preserves_command_order_and_selected_strategy(self):
        self.env.update(HCCL_BUFFSIZE="1597", UCM_UNLISTED_TUNING="unlisted-value")
        for mode in ("script", "dsh"):
            for init in ("image", "0", "1"):
                with self.subTest(mode=mode, init=init):
                    self.env.update(UCM_BATCH_MODE=mode, UCM_ASCEND_INIT=init)
                    self.invoke(125, mode)
                    self.index.unlink()
                    args = (self.root / "args").read_text()
                    tokens = args.splitlines()
                    forwarded = [tokens[i+1] for i, token in enumerate(tokens) if token == "-e"]
                    for key in npu_policy.LAUNCH_ENV:
                        self.assertEqual(forwarded.count(key), 1, key)
                    self.assertEqual("UCM_DSH_API_KEY" in forwarded, mode == "dsh")
                    self.assertNotIn("UCM_UNLISTED_TUNING", args)
                    self.assertNotIn("HCCL_BUFFSIZE=1597", forwarded)
                    image = self.env["UCM_DAILY_IMAGE"]
                    if init == "image":
                        self.assertNotIn("--entrypoint", args)
                        self.assertIn(f"\n{image}\n/bin/bash\n-c\n", args)
                    else:
                        self.assertIn(f"\n--entrypoint\n/bin/bash\n{image}\n-c\n", args)
                    self.assertTrue(args.endswith(f"\ndaily\n{mode}\n"))
                    self.assertEqual("\nUCM_DSH_API_KEY\n" in args, mode == "dsh")

    def test_unknown_init_does_not_run_a_container(self):
        self.env["UCM_ASCEND_INIT"] = "bad"
        self.invoke(2)
        self.assertFalse((self.root / "args").exists())

    def test_launch_policy_error_or_invalid_name_never_starts_docker(self):
        for reply in ("echo HCCL_BUFFSIZE; exit 1", "exit 0", "echo HCCL_BUFFSIZE=bad; exit 0"):
            with self.subTest(reply=reply):
                self.stub("python3", f"""
if [[ "$*" == *"/npu_policy.py"* ]]; then {reply}; fi
exec "{sys.executable}" "$@"
""")
                self.invoke(2)
                self.index.unlink()
                self.assertFalse((self.root / "args").exists())

    def test_build_context_is_limited_and_cli_test_is_offline(self):
        self.stub("docker", """
case "$1" in
  build) tar -tf - >"$HOME/context" ;;
  image) [[ $# == 3 ]] && exit 1; echo "$UCM_DAILY_IMAGE" ;;
  run) printf '%s\n' "$@" >"$HOME/loopback" ;;
  *) exit 78 ;;
esac
""")
        env = dict(self.env, ENGINE_IMAGE="example.org/engine@sha256:" + "b"*64, OUTPUT_IMAGE="test:daily")
        cmd = ["bash", str(ROOT / "scripts/build-daily-image.sh")]
        subprocess.run(cmd, env=env, check=True, capture_output=True, timeout=15)
        self.assertEqual(set((self.root / "context").read_text().splitlines()),
                         {"docker/daily/Dockerfile", "scripts/restore-daily-tools.sh", "docker/daily/ascend_swiglu.py",
                          "scripts/daily/toolchain.json", "scripts/daily/toolchain.py"})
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
        self.assertIn(str(self.staged) + ":/opt/ucm-daily-input:ro", args)
        self.assertIn("UCM_DAILY_FIXED_IMAGE=1", args)
        self.assertIn("UCM_STAGED_CANDIDATE=/opt/ucm-daily-input", args)
        self.assertIn("source scripts/daily/fixed-tools.sh", "\n".join(args))
        for item in ("fixture-key", "fixture-token", "UCM_XIAOLUBAN_TOKEN", ".dsh-tools",
                     str(self.archive) + ":" + str(self.archive)):
            self.assertNotIn(item, " ".join(args))
        self.assertFalse((self.root / ".dsh-tools").exists())

    def test_dated_batch_does_not_mount_siblings_or_physical_locks(self):
        base = self.root / "2026-12-26" / "trial-030000-abc123_4"
        self.index = base / "indices" / "TC-02"
        self.index.parent.mkdir(parents=True)
        self.archive = base / "TC-02/work"
        plan = base / "plans/TC-02/case.json"
        plan.parent.mkdir(parents=True)
        plan.write_text("{}")
        locks = self.root / "locks"
        locks.mkdir()
        self.env.update(UCM_SESSION_INDEX=str(self.index), UCM_DAILY_ARCHIVE=str(self.archive),
                        UCM_DAILY_LOCK_DIR=str(locks), UCM_CASE_PLAN=str(plan), UCM_BATCH_MODE="script")
        self.assertEqual(self.invoke(125, "script")["phase"], "docker-start")
        args = (self.root / "args").read_text().splitlines()
        mounts = [args[i + 1] for i, item in enumerate(args) if item == "-v"]
        session = self.index.read_text().strip()
        self.assertIn(session + ":" + session, mounts)
        self.assertIn(str(locks / "containers") + ":" + str(self.archive / "locks"), mounts)
        self.assertIn(str(plan.parent) + ":/opt/daily-case:ro", mounts)
        self.assertIn(str(base / "inputs.host/wheel") + ":/opt/ucm-daily-input:ro", mounts)
        for path in (base, self.archive, locks, base / "TC-01", base / "indices", self.root / "cache"):
            self.assertFalse(any(mount.startswith(str(path) + ":") for mount in mounts))

    def test_fixed_tool_probe_fails_without_baked_runtime(self):
        # A host PATH containing Node/DSH is not a replacement for the image tools.
        command = ["bash", "-euc", 'source "$1"; echo probe-ok', "bash",
                   str(ROOT / "scripts/daily/fixed-tools.sh")]
        run = subprocess.run(command, env=dict(self.env, UCM_PREPARED_TOOLS=str(self.root)),
                             capture_output=True, timeout=5)
        self.assertEqual(run.returncode, 2)
        self.assertNotIn(b"probe-ok", run.stdout)

    def test_build_from_local_arm64_only_accepts_matching_layers(self):
        self.stub("docker", """
case "$1 $2" in
  "image tag") touch "$HOME/tagged" ;;
  "image inspect")
    if [[ $3 == "$ENGINE_IMAGE" && $4 == --format ]]; then
      echo "$ENGINE_IMAGE linux/arm64"
    elif [[ $3 == "$ENGINE_IMAGE" ]]; then
      printf '[{"RootFS":{"Layers":["base"]}},{"RootFS":{"Layers":["%s","daily"]}}]' "$FIRST_LAYER"
    elif [[ $3 == "$OUTPUT_IMAGE" ]]; then
      [[ $# == 3 ]] && exit 1
      echo "$UCM_DAILY_IMAGE"
    else
      test -e "$HOME/tagged" || exit 1
      echo "$ENGINE_IMAGE"
    fi ;;
  "build -f") cat >/dev/null; printf '%s\\n' "$@" > "$HOME/build" ;;
  "run --rm") exit 0 ;;
  *) exit 78 ;;
esac
""")
        cmd = ["bash", str(ROOT / "scripts/build-daily-image.sh")]
        base = "sha256:" + "b"*64
        env = dict(self.env, ENGINE_IMAGE=base, OUTPUT_IMAGE="fixture:daily", FIRST_LAYER="base")
        result = subprocess.run(cmd, env=env, check=True, capture_output=True, text=True, timeout=10)
        self.assertIn("DAILY_IMAGE=" + self.env["UCM_DAILY_IMAGE"], result.stdout)
        self.assertIn("kvclient.daily.base=" + base, (self.root / "build").read_text())
        self.assertNotIn("ASCEND_SWIGLU_FIX", (self.root / "build").read_text())
        for family in ("a2", "a3", "a5"):
            subprocess.run(cmd, env=dict(env, UCM_INSTALL_ENVIRONMENT=family),
                           check=True, capture_output=True, timeout=10)
            self.assertEqual("ASCEND_SWIGLU_FIX=1" in (self.root / "build").read_text(), family == "a5")
        subprocess.run([*cmd, "plain"], env=dict(env, UCM_INSTALL_ENVIRONMENT="a5"),
                       check=True, capture_output=True, timeout=10)
        self.assertNotIn("ASCEND_SWIGLU_FIX", (self.root / "build").read_text())
        env["FIRST_LAYER"] = "other"
        bad = subprocess.run(cmd, env=env, capture_output=True, timeout=10)
        self.assertNotEqual(bad.returncode, 0)
        self.assertNotIn(b"DAILY_IMAGE=", bad.stdout)

    def test_tag_cannot_replace_a_pinned_daily_image(self):
        self.env["UCM_DAILY_IMAGE"] = "example/engine:latest"
        self.invoke(2)
        self.assertFalse((self.root / "args").exists())

    def test_host_refuses_changed_docker_id(self):
        self.stub("docker", 'if [[ $1 == image ]]; then echo "sha256:' + "b"*64 + '"; else exit 72; fi')
        self.invoke(2)

    def test_script_batch_uses_pinned_image_without_agent_or_host_bootstrap(self):
        self.env["UCM_BATCH_MODE"] = "script"
        self.assertEqual(self.invoke(125, "script")["phase"], "docker-start")
        args = (self.root / "args").read_text().splitlines()
        self.assertEqual(args[-1], "script")
        self.assertIn("UCM_DAILY_FIXED_IMAGE=1", args)
        self.assertIn(str(self.staged) + ":/opt/ucm-daily-input:ro", args)
        self.assertFalse(any(arg.startswith(("UCM_DSH_", "HARNESS_TOOLS_ROOT=")) for arg in args))
        self.assertFalse((self.root / ".dsh-tools").exists())

    def test_script_batch_refuses_floating_image(self):
        self.env.update(UCM_BATCH_MODE="script", UCM_DAILY_IMAGE="engine:latest")
        self.invoke(2, "script")
        self.assertFalse((self.root / "args").exists())

    def test_no_script_fallback_in_batch(self):
        run = subprocess.run(["bash", str(ROOT / "scripts/run-a2-docker-daily.sh"), "script"],
                             env=self.env, capture_output=True, timeout=15)
        self.assertEqual(run.returncode, 2)
        self.assertIn(b"batch mode mismatch", run.stderr)
        self.assertFalse((self.root / "args").exists())

    def test_cache_allocation_error_ends_wait_even_if_http_parent_lives(self):
        self.stub("python", "echo '{}'")
        self.stub("git", "echo fixture")
        self.stub("curl", "exit 7")
        self.stub("vllm", """
echo 'ValueError: No available memory for the cache blocks. Try increasing gpu_memory_utilization'
for i in {1..50}; do
    [[ -d $HOME && ! -e $HOME/test-finished ]] || exit 0
    sleep 0.2
done
""")
        env = dict(self.env, RUN_OUTPUT=str(self.root), RUN_ID="test-start", UCM_SOURCE_DIR=str(self.root),
                   UCM_ENGINE_READY_SECONDS="30")
        try:
            result = subprocess.run(["bash", str(ROOT / "examples/existing-vllm/managed-task.sh"), "start"],
                                    env=env, capture_output=True, text=True, timeout=8)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn("KV cache memory exhausted", result.stderr)
        finally:
            (self.root / "test-finished").touch()

    def test_engine_cleanup_checks_exact_run_id_even_without_gnu_grep(self):
        # The real entry must reject a matching substring elsewhere in /proc and never log it.
        self.stub("grep", "exit 2\n")
        cleanup = ["bash", str(ROOT / "examples/existing-vllm/managed-task.sh"), "cleanup"]
        pidfile = self.root / "engine.pid"
        env = dict(self.env, RUN_OUTPUT=str(self.root), RUN_ID="test-run", NOTE="RUN_ID=other")
        with subprocess.Popen(["sleep", "60"], env=env, start_new_session=True) as owned:
            try:
                pidfile.write_text(str(owned.pid) + "\n")
                wrong = subprocess.run(cleanup, env=dict(env, RUN_ID="other"), capture_output=True, timeout=10)
                self.assertEqual(wrong.returncode, 2)
                self.assertIsNone(owned.poll())
                self.assertTrue(pidfile.is_file())
                self.assertNotIn(b"fixture-key", wrong.stdout + wrong.stderr)
                with subprocess.Popen(cleanup, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as task:
                    try:
                        self.assertEqual(owned.wait(timeout=8), -15)
                        out, error = task.communicate(timeout=8)
                        self.assertEqual(task.returncode, 0, out + error)
                    finally:
                        if task.poll() is None:
                            task.terminate()
                self.assertFalse(pidfile.exists())
            finally:
                if owned.poll() is None:
                    owned.terminate()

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

    @unittest.skipUnless(shutil.which("node"), "requires the daily Node runtime")
    def test_worker_ignores_old_controller_marker_but_respects_live_flock(self):
        import fcntl
        repo = self.root / "repo"
        for path in ("scripts/daily/session.sh", "scripts/run-daily.sh"):
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, repo / path)
        (repo / "cli.mjs").symlink_to(ROOT / "cli.mjs")
        (repo / "workflows").mkdir()
        (repo / "workflows/daily.json").write_text('[{"id":"probe"}]')
        (repo / "tasks/daily").mkdir(parents=True)
        (repo / "tasks/daily/dispatch.sh").write_text("exit 0\n")
        self.stub("git", "echo fixture")
        self.stub("uname", "echo aarch64")
        for tool in ("python", "curl"):  # Required on PATH, never used by the fixture.
            self.stub(tool, "exit 99")
        key = "fixture-npu-2-4"
        locks = self.archive / "locks"
        (locks / "controller").mkdir(parents=True)
        name = hashlib.sha256(key.encode()).hexdigest() + ".lock"
        old = locks / "controller" / name
        owner = json.dumps({"runId": str(uuid.uuid4()), "pid": 44})
        old.write_text(owner)
        session = self.archive / "daily.new"
        session.mkdir()
        run = str(uuid.uuid4())
        (session / "run-id").write_text(run + "\n")
        (session / "mode").write_text("script\n")
        env = dict(self.env, UCM_PARENT_SESSION=str(session), UCM_RESOURCE_KEY=key, UCM_DAILY_CASE="")

        def launch():
            return subprocess.run(["bash", str(repo / "scripts/run-daily.sh"), "script"],
                                  capture_output=True, text=True, env=env, timeout=15)

        with (locks / (key + ".lock")).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(launch().returncode, 2)
            self.assertEqual((session / "worker-phase.txt").read_text().strip(), "lock")
            self.assertFalse((session / run).exists())
        result = launch()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        manifest = json.loads((session / run / "manifest.json").read_text())
        self.assertEqual(Path(manifest["resourceLock"]), session / name)
        self.assertEqual(old.read_text(), owner)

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
