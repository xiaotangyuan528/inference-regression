"""Two existing jobs on each card must survive the TC-02 functional trial."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import nightly
import preflight
from case_config import engine_args


class SharedTC02(unittest.TestCase):
    def setUp(self):
        self.cfg = nightly.plans.load(ROOT / "examples/nightly.json", shared=True)
        self.row = {**self.cfg["defaults"], **self.cfg["cases"]["TC-02"], "min_free_hbm_mb": 53000}
        self.info = "".join(
            f"| {i} 910B3 | OK | 92.0 36 0 / 0 |\n| 0 | 0000:C1:00.0 | 0 0 / 0 7480 / 65536 |\n"
            f"| {i} 0 | {101+i} | aiv_bench | 3518 | NA |\n| {i} 0 | {201+i} | aiv_bench | 626 | NA |\n"
            for i in range(8))

    def test_shared_only_when_explicit(self):
        self.assertEqual(self.cfg["enabled_cases"], ["TC-02"])
        with self.assertRaises(ValueError):
            preflight.cards(self.info, ["0"], 50000)
        data = preflight.device_snapshot(self.info, self.row)
        self.assertEqual(data["freeHBMmb"], dict.fromkeys(map(str, range(8)), 58056))
        self.assertEqual(data["devicePids"]["7"], [108, 208])
        self.assertEqual(engine_args(self.row["profile"])[-2:], ["--gpu-memory-utilization", "0.8"])
        default = nightly.plans.load(ROOT / "examples/nightly.json")
        self.assertNotIn("--gpu-memory-utilization", engine_args(default["cases"]["TC-02"]["profile"]))

    @unittest.skipUnless(sys.platform.startswith("linux"), "A2 Bash entry")
    def test_shell_isolates_tls_flags_without_changing_parent_or_proxy(self):
        script = ROOT / "testcases/kvclient/TC-02/run-shared.sh"
        with tempfile.TemporaryDirectory() as tmp:
            simulator = Path(tmp, "run.sh")
            # Stub the architecture and dispatch only. Do not read an actual site or start a service.
            setup = script.read_text().split("trial=$(mktemp")[0]
            body = setup[setup.index("export PYTHONPATH"):]
            simulator.write_text("set -eu\n" + body + """
test -z "${GIT_SSL_NO_VERIFY+x}"
test -z "${HARNESS_ALLOW_INSECURE_TLS+x}"
test "$UCM_DAILY_INSECURE_DOWNLOADS" = 1
test "$https_proxy" = http://proxy.invalid:1000
test "$UCM_NOTIFY_WHEN:$UCM_RC_PUBLISH:$UCM_AUTO_BUILD" = off:0:0
""")
            env = dict(os.environ, GIT_SSL_NO_VERIFY="true", HARNESS_ALLOW_INSECURE_TLS="1",
                       UCM_DAILY_INSECURE_DOWNLOADS="1", https_proxy="http://proxy.invalid:1000")
            subprocess.run(["bash", str(simulator)], env=env, check=True)
            self.assertEqual(env["GIT_SSL_NO_VERIFY"], "true")

    def test_block_unhealthy_insufficient_and_unknown(self):
        for info in [self.info.replace("OK", "Fault", 1), self.info.replace("7480", "20000", 1),
                     self.info.replace("aiv_bench |", "aiv_bench | NA |"), self.info.replace("910B3", "910A")]:
            with self.assertRaises(ValueError):
                preflight.device_snapshot(info, self.row)

    def test_shared_release_observes_without_stopping_other_jobs(self):
        baseline = preflight.device_snapshot(self.info, self.row)
        for after, status in [(self.info, "observed"), (self.info.replace("101", "999"), "unverified-new-processes")]:
            with patch.object(subprocess, "check_output", side_effect=["", after]*3) as calls, patch("time.sleep"):
                self.assertEqual(preflight.release_state("a"*36, self.row, baseline)["status"], status)
                for call in calls.call_args_list:
                    self.assertIn(call.args[0][:2], (["docker", "ps"], ["npu-smi", "info"]))
