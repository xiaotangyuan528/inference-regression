"""Manual and timed entry points share one resolver, while trial evidence stays isolated."""
from contextlib import redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import daily
import batch_view
import candidate_inputs
import nightly
import releases
from download import LIBRARIES
from run_options import Selection
import tc02_acceptance


class DailyEntry(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.site = ROOT / "examples/nightly.json"
        self.version = "0.1.0rc9"
        self.fixture = self.root / "test-inputs"
        self.fixture.mkdir()

    def test_preview_real_selector_and_exclusive_card_policy_are_independent(self):
        defaults = json.loads(self.site.read_bytes())
        self.assertIs(defaults["resources"]["exclusive"], False)
        explicit = self.root / "exclusive.json"
        explicit.write_text(json.dumps(dict(defaults, resources={"exclusive": True})))
        for source, shared, expected_exclusive in ((self.site, False, False), (self.site, True, False),
                                                   (explicit, False, True), (explicit, True, False)):
            options = Selection(("TC-02",), self.version, shared=shared)
            cfg = options.configure(source, source.read_bytes())
            view = StringIO()
            with redirect_stdout(view):
                self.assertEqual(daily.main(["plan", "--config", str(source), "--case", "TC-02", "--version",
                                             self.version] + (["--shared"] if shared else [])), 0)
            data = json.loads(view.getvalue())
            self.assertEqual(data["selection"], options.describe())
            self.assertTrue(data["trial"])
            self.assertEqual(data["mode"], "script")
            self.assertIs(data["cases"]["TC-02"]["exclusive"], expected_exclusive)
            self.assertIs(cfg["cases"]["TC-02"]["profile"]["npu_policy"]["exclusive"], expected_exclusive)
        with self.assertRaises(ValueError):
            Selection(("TC-01", "TC-04"), self.version).configure(self.site, self.site.read_bytes())
        with self.assertRaises(ValueError):
            Selection(("TC-99",)).configure(self.site, self.site.read_bytes())
        self.assertEqual(nightly.plans.load(self.site)["enabled_cases"], ["TC-02"])

    def test_default_run_uses_real_unit_overrides_use_read_only_service(self):
        with patch.object(daily.subprocess, "run") as launch:
            daily.main(["run"])
            self.assertEqual(launch.call_args[0][0][-1], "manual")
            daily.main(["run", "--case", "TC-02", "--version", self.version])
            args = launch.call_args[0][0]
            self.assertIn("UCM_RC_PUBLISH=0", args)
            self.assertIn("UCM_AUTO_BUILD=0", args)
            self.assertNotIn("--shared", args)
            self.assertEqual(args[-4:], ["--case", "TC-02", "--version", self.version])

    def test_local_candidate_checks_trusted_digest_bytes_and_handoff_without_network(self):
        filename = f"uc_manager_kvclient_fake-{self.version}-cp312-cp312-linux_aarch64.whl"
        wheel = self.root / filename
        with ZipFile(wheel, "w") as archive:
            for lib in LIBRARIES:
                archive.writestr(lib, lib)
        raw = json.dumps(dict(version=self.version, source_sha="a"*40, runtime="ascend", backend="FAKE",
                              sha256=releases.file_sha256(wheel), filename=filename)).encode()
        pin = hashlib.sha256(raw).hexdigest()
        (self.root / "wheel-result.json").write_bytes(raw)
        with patch("download.fetch", side_effect=AssertionError), patch("delivery.resolve", side_effect=AssertionError):
            options = Selection(local=str(self.root), manifest=pin)
            data = candidate_inputs.select(options, {"wheel"}, {}, self.fixture, {}, False, {})
            item = data["candidates"]["wheel"]
            releases.stage("wheel", item, self.fixture / "copy", "a"*40, None, staged=self.root)
            self.assertEqual(item["lock"], pin)
            with self.assertRaises(ValueError):
                candidate_inputs.local_item("wheel", self.root, "0"*64, "")
            wheel.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                candidate_inputs.local_item("wheel", self.root, pin, "")
            with self.assertRaises(ValueError):
                releases.stage("wheel", item, self.fixture / "changed", "a"*40, None, staged=self.root)

    def test_replay_uses_only_trusted_kit_digests_without_mutating_site(self):
        with patch.object(daily.subprocess, "run") as start:
            for version, digest in daily.wheel_catalog.catalog().items():
                daily.main(["replay", version, "--case", "TC-02", "--check"])
                args = start.call_args.args[0]
                self.assertIn("UCM_DAILY_WHEEL_MANIFEST_SHA256=" + digest, args)
                self.assertIn("UCM_RC_PUBLISH=0", args)
                self.assertIn("UCM_NOTIFY_WHEN=off", args)
                self.assertNotIn("UCM_DAILY_INSECURE_DOWNLOADS=1", args)
                self.assertEqual(args[-7:], ["--check", "--replay-wheel", version,
                                             "--manifest-sha256", digest, "--case", "TC-02"])
            start.reset_mock()
            with self.assertRaises(ValueError):
                daily.main(["replay", "0.1.0rc99999"])
            with self.assertRaises(ValueError):
                daily.main(["report", "--service", "--verify", "--archive", str(self.root)])
            start.assert_not_called()
            daily.main(["drill"])
            self.assertEqual(start.call_args.args[0][-1], "drill-local")

    def test_pinned_revision_no_api_no_release_and_dynamic_resource_recheck(self):
        config = self.root / "site.json"
        config.write_text(json.dumps(dict(version=2, mode="script", images={"minimax": "sha256:" + "a"*64})))
        trial = Selection(("TC-02",), self.version)
        item = dict(version=self.version, base=releases.release_base("wheel", self.version),
                    lock="c"*64, source_sha="b"*40)
        from contextlib import ExitStack
        with ExitStack() as stack:
            def fake(name, **kwargs):
                return stack.enter_context(patch(name, **kwargs))
            fake("delivery.resolve", side_effect=AssertionError("must not list GitHub refs"))
            lookup = fake("releases.read", return_value=item)
            inspect = fake("preflight.inspect", side_effect=[{}, ValueError("card in use")])
            stage = fake("releases.stage")
            fake("promotion.evaluate", side_effect=AssertionError("no trial promotion"))
            fake("nightly.track_selection", side_effect=AssertionError("must not replace last daily selection"))
            if sys.platform == "win32":
                from pathlib import PurePosixPath
                stack.enter_context(patch.object(nightly, "Path", PurePosixPath))
            self.assertEqual(nightly.batch(config, self.fixture, {"UCM_NOTIFY_WHEN": "off"}, options=trial), 2)
            report = batch_view.summary(self.fixture)
            self.assertEqual(report["cases"]["TC-02"]["error"], "card in use")
            self.assertTrue(report["exclusive"])
            self.assertEqual(report["rc"]["reason"], "trial")
            self.assertEqual(inspect.call_count, 2)
            lookup.assert_called_once()
            stage.assert_called_once()

    def test_real_batch_selection_skips_check_and_trial_for_acceptance(self):
        for i, mode in enumerate(("script", "script", "check")):
            folder = self.root / f"batch.{i}"
            folder.mkdir()
            nightly.save(folder / "summary.json", dict(batch=folder.name, started=i, mode=mode, trial=i == 1))
        self.assertEqual(batch_view.find(self.root)[0].name, "batch.0")
        self.assertEqual(batch_view.find(self.root, "batch.1")[0].name, "batch.1")
        self.assertEqual(batch_view.find(self.root, "batch.2")[0].name, "batch.2")
        self.assertEqual(tc02_acceptance.history(self.root)[0][1].name, "batch.0")
        with self.assertRaises(ValueError):
            batch_view.find(self.root, "../batch.0")
        path = self.fixture / "docker.log"
        pos = {}
        path.write_bytes(b"one\ntwo\n")
        self.assertEqual(batch_view.tail(path, pos, 1), "two\n")
        self.assertEqual(batch_view.tail(path, pos, 1), "")
        path.write_bytes(b"x\n")
        self.assertEqual(batch_view.tail(path, pos, 1), "x\n")
