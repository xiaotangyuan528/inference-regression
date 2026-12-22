"""Model a repository migration in a disposable tree. No network or GitHub writes."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import sync_sources
import artifact_sources
import candidate_release
import wheel_recovery


class Sources(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.mapping = self.folder / "config/sources.json"
        self.config = artifact_sources.load()
        for path in ["config/sources.json", "docs/tc02-download.md", *sync_sources.bindings(self.config)]:
            (self.folder / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, self.folder / path)
        self.job = self.folder / wheel_recovery.WORKFLOW

    def test_code_and_guard_consume_the_same_sources(self):
        self.assertEqual(candidate_release.HARNESS, self.config["harness"]["repository"])
        self.assertEqual(wheel_recovery.BRANCH, self.config["harness"]["branch"])
        self.assertEqual(sync_sources.synchronize(), 0)
        self.config.update(owner="other-team", harness=dict(repository="new-team/regression", branch="release/prod"))
        self.config["wheel"].update(repository="sdk", tag_prefix="new-tag", workflow="build-sdk")
        self.config["upstream"]["repository"] = "community/sdk"
        self.config["store"]["repository"] = "test/store"
        self.mapping.write_text(json.dumps(self.config))
        with self.assertRaisesRegex(ValueError, "review changes"):
            sync_sources.synchronize(self.folder)
        self.assertEqual(sync_sources.synchronize(self.folder, write=True), 6)
        guide = (self.folder / "docs/tc02-download.md").read_text(encoding="utf-8")
        self.assertIn("other-team/sdk/releases", guide)
        self.assertIn("new-team/regression/releases/download", guide)
        self.assertEqual(sync_sources.synchronize(self.folder), 0)
        yaml = self.job.read_text()
        for value in ("refs/heads/release/prod", "new-team/regression", "other-team/sdk", "community/sdk",
                      "new-tag-", ".github/workflows/build-sdk.yml", "name: build-sdk", "contents: read"):
            self.assertIn(value, yaml)
        self.assertIn("new-team/regression", (self.folder / "install.py").read_text(encoding="utf-8"))

    def test_missing_mooncake_never_blocks_wheel_only_packaging(self):
        del self.config["mooncake"], self.config["store"]
        self.mapping.write_text(json.dumps(self.config))
        self.assertEqual(sync_sources.synchronize(self.folder, store=False), 0)
        with self.assertRaises(ValueError):
            sync_sources.synchronize(self.folder)

    def test_regenerator_rejects_ambiguous_guard_and_untrusted_text(self):
        self.config["harness"]["repository"] = "org/bad' || true"
        self.mapping.write_text(json.dumps(self.config))
        with self.assertRaises(ValueError):
            sync_sources.synchronize(self.folder, write=True)
        self.mapping.write_text(json.dumps(artifact_sources.load()))
        self.job.write_text(self.job.read_text().replace("github.repository ==", "github.repository !="))
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            sync_sources.synchronize(self.folder, write=True)
