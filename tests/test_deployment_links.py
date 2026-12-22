"""The deployable harness and its bootstrap links remain independent of Fork packaging."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import sync_deployment as deployment


class DeploymentLinks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.mapping = self.root / deployment.CONFIG
        self.config = json.loads((ROOT / deployment.CONFIG).read_text(encoding="utf-8"))
        self.entry = self.root / "deploy/daily/manual-tc02.sh"
        self.files = [*deployment.GUIDES, *deployment.bindings("a/b", "placeholder")]
        for path in [deployment.CONFIG, *self.files]:
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, self.root / path)

    def update(self, **data):
        self.mapping.write_text(json.dumps({**self.config, **data}), encoding="utf-8")

    def test_framework_links_do_not_require_or_modify_candidate_configuration(self):
        self.assertEqual(deployment.synchronize(), 0)
        self.assertEqual(deployment.synchronize(self.root), 0)
        candidate = self.root / "config/sources.json"
        workflow = self.root / ".github/workflows/kvclient-wheel-recovery.yml"
        workflow.parent.mkdir(parents=True)
        candidate.write_bytes(b"independent schema")
        workflow.write_bytes(b"independent producer")
        guide = self.root / "docs/tc02-download.md"
        wheel = next(line.split("[候选 Wheel 列表]")[1] for line in guide.read_text(
            encoding="utf-8").splitlines() if "[候选 Wheel 列表]" in line)
        self.update(repository="other-org/harness")
        self.assertEqual(deployment.synchronize(self.root, write=True), len(self.files))
        self.assertIn(wheel, guide.read_text(encoding="utf-8"))
        self.assertEqual(candidate.read_bytes(), b"independent schema")
        self.assertEqual(workflow.read_bytes(), b"independent producer")
        self.assertEqual(deployment.synchronize(self.root), 0)

    def test_deployment_version_touches_only_active_links(self):
        tag = "tc02-a2-20260101.8"
        self.update(deployment_tag=tag)
        with self.assertRaisesRegex(ValueError, "sync_deployment"):
            deployment.synchronize(self.root)
        self.assertEqual(deployment.synchronize(self.root, write=True), len(deployment.GUIDES) + 2)
        self.assertEqual(deployment.synchronize(self.root), 0)
        for file in self.files:
            if file != "install.py":
                text = (self.root / file).read_text(encoding="utf-8")
                self.assertEqual(set(deployment.RELEASE_TAG.findall(text)), {tag})

    def test_reject_unsafe_repository_and_unpinned_versions(self):
        for data in (dict(repository="../x"), dict(repository="a/repo\ncommand"),
                     dict(deployment_tag="latest"), dict(deployment_tag=None), dict(workflow="release")):
            self.update(**data)
            with self.assertRaises(ValueError):
                deployment.synchronize(self.root, write=True)

    def test_missing_or_duplicate_marker_does_not_update_other_files(self):
        self.update(repository="other-org/harness")
        installer = self.root / "install.py"
        original = installer.read_bytes()
        entry = self.entry.read_bytes()
        for content in (entry + entry, b"no markers"):
            self.entry.write_bytes(content)
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                deployment.synchronize(self.root, write=True)
            self.assertEqual(installer.read_bytes(), original)
