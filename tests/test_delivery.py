"""No NPU or GitHub write access is used by these build and release tests."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/daily"))
import candidates
import delivery
import images
import releases

SOURCE = "a"*40
MC = "b"*40


class ReadOnlyReferences(unittest.TestCase):
    def test_anonymous_selection_uses_public_https_only(self):
        refs = [{"ref": "refs/tags/kvclient-ascend-0.1.0rc" + i} for i in ("2", "11")]
        head = {"ref": "refs/heads/develop", "object": {"type": "commit", "sha": SOURCE}}
        with (patch.object(candidates, "git", side_effect=AssertionError("No Git transport")),
              patch.object(candidates, "fetch", side_effect=[json.dumps(head), json.dumps(refs)]) as get):
            self.assertEqual(candidates.develop(), SOURCE)
            self.assertEqual(releases.versions("wheel"), ["0.1.0rc11", "0.1.0rc2"])
        self.assertEqual([call.args[0] for call in get.call_args_list], [
            "https://api.github.com/repos/ModelEngine-Group/unified-cache-management/git/ref/heads/develop",
            "https://api.github.com/repos/xiaotangyuan528/unified-cache-management/git/matching-refs/tags/kvclient-ascend-",
        ])

    def test_unexpected_branch_or_bad_object_is_rejected(self):
        for branch, kind, sha in [("main", "commit", SOURCE), ("develop", "tag", SOURCE),
                                  ("develop", "commit", "abc"), ("develop", "commit", 123)]:
            data = {"ref": "refs/heads/" + branch, "object": {"type": kind, "sha": sha}}
            with self.subTest(data=data), patch.object(candidates, "public_refs", return_value=data):
                with self.assertRaises(ValueError):
                    candidates.develop()

    def test_bad_tag_response_is_not_a_missing_release(self):
        for data in ({"message": "Forbidden"}, [None], [{"ref": "refs/tags/other-0.1.0rc7"}]):
            with self.subTest(data=data), patch.object(candidates, "public_refs", return_value=data):
                with self.assertRaises(ValueError):
                    releases.versions("wheel")

    def test_api_failure_never_retries_using_git_credentials(self):
        with (patch.object(candidates, "git", side_effect=AssertionError("No Git transport")),
              patch.object(candidates, "fetch", side_effect=TimeoutError()),
              patch.object(candidates, "trigger") as trigger):
            with self.assertRaises(TimeoutError):
                delivery.resolve(["wheel"], "", auto=False)
            trigger.assert_not_called()


class Delivery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.archive = Path(temp.name).resolve()
        self.tags = {"wheel": ["0.1.0rc5"], "mooncake": ["0.1.0rc1"]}
        self.items = {}
        self.pushes = []
        for kind, tags in self.tags.items():
            self.put(kind, tags[0], "c"*40, MC)

    def put(self, kind, version, source, interface):
        value = dict(source_sha=source, version=version)
        if kind == "mooncake":
            value["mooncake_sha"] = interface
        self.items[kind, version] = value

    def push(self, kind, version, source, interface, credential):
        self.pushes.append((kind, version, source))
        self.tags[kind].insert(0, version)
        self.put(kind, version, source, interface)

    def read(self, kind, version, source=None, interface=None):
        item = self.items.get((kind, version))
        if not item:
            raise HTTPError("https://example.invalid", 404, "absent", {}, None)
        if source and source != item["source_sha"]:
            raise ValueError("Unexpected KV Client source commit")
        if interface and interface != item["mooncake_sha"]:
            raise ValueError("Unexpected Mooncake commit")
        return item

    def run_plan(self, auto=True, push=None, read=None, interface=MC):
        with (patch.object(candidates, "develop", return_value=SOURCE) as upstream,
              patch.object(releases, "versions", side_effect=lambda kind, **kwargs: self.tags[kind]),
              patch.object(releases, "read", side_effect=read or self.read),
              patch.object(candidates, "trigger", side_effect=push or self.push) as submit):
            result = delivery.resolve(self.tags, interface, auto=auto, archive=self.archive, seconds=2, interval=.01)
            upstream.assert_called_once_with()
            if not auto:
                submit.assert_not_called()
            return result

    def test_readonly_preview_and_next_version(self):
        result = self.run_plan(False)
        self.assertFalse(result["candidates"])
        self.assertEqual(result["repositories"]["wheel"]["version"], "0.1.0rc6")
        self.assertEqual(result["repositories"]["mooncake"]["version"], "0.1.0rc2")
        self.assertEqual(delivery.bump(None), "0.1.0rc1")
        self.assertEqual(delivery.bump("2.10.3rc9"), "2.10.3rc10")
        self.assertEqual(list(self.archive.iterdir()), [])

    def test_blue_preparation_is_preview_only_until_build_is_requested(self):
        cfg = delivery.matrix.plans.load()
        with (patch.object(candidates, "develop", return_value=SOURCE),
              patch.object(releases, "versions", side_effect=lambda kind, **kwargs: self.tags[kind]),
              patch.object(releases, "read", side_effect=self.read),
              patch.object(candidates, "trigger", side_effect=self.push) as trigger,
              patch.object(releases, "verify_packages") as verify):
            preview = delivery.prepare(cfg)
            self.assertEqual(set(preview["repositories"]), {"wheel"})
            trigger.assert_not_called()
            verify.assert_not_called()
            plan = delivery.prepare(cfg, both=True, build=True, state_dir=self.archive)
            self.assertEqual(set(plan["candidates"]), {"wheel", "mooncake"})
            self.assertTrue(all(c.args[-1] is candidates.LOCAL_GIT for c in trigger.call_args_list))
            self.assertEqual(verify.call_count, 2)
            for row in plan["repositories"].values():
                self.assertEqual(row["download"], "verified")
            trigger.reset_mock()
            def check_package(items):
                if "mooncake" in items:
                    raise ValueError("broken")
            verify.side_effect = check_package
            checked = delivery.prepare(cfg, both=True, verify=True)
            self.assertEqual(set(checked["candidates"]), {"wheel"})
            self.assertEqual(checked["repositories"]["mooncake"]["phase"], "verify")
            trigger.assert_not_called()
        self.assertEqual(delivery.matrix.enabled_cases(cfg), ("TC-02",))

    def test_service_without_token_does_not_fall_back_to_git_helper(self):
        with patch.object(candidates, "prepare", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "credential"):
                candidates.trigger("wheel", "0.1.0rc9", SOURCE, MC, None)
            with patch.dict(os.environ, UCM_DAILY_INSECURE_DOWNLOADS="1"), self.assertRaisesRegex(ValueError, "HTTPS"):
                delivery.prepare(delivery.matrix.plans.load(), build=True, state_dir=self.archive)

    def test_blue_native_git_is_scoped_and_rejects_ambiguous_refs(self):
        tip = SOURCE + "\trefs/heads/develop"
        tag = SOURCE + "\trefs/tags/kvclient-ascend-0.1.0rc7"
        with (patch.object(candidates, "fetch", side_effect=AssertionError),
              patch.object(candidates, "git", side_effect=[tip, tag, tip + "\n" + tip, tag, "bad"])):
            self.assertEqual(candidates.develop(from_git=True), SOURCE)
            self.assertEqual(releases.versions("wheel", from_git=True), ["0.1.0rc7"])
            for _ in range(3):
                with self.assertRaises(ValueError):
                    candidates.develop(from_git=True)

    def test_two_simultaneous_pushes_and_repeat_without_duplicate(self):
        both = threading.Barrier(2)
        def trigger(*args):
            both.wait(timeout=5)
            self.push(*args)
        first = self.run_plan(push=trigger)
        self.assertEqual(first["source"], SOURCE)
        self.assertEqual(set(self.pushes), {("wheel", "0.1.0rc6", SOURCE), ("mooncake", "0.1.0rc2", SOURCE)})
        self.assertEqual(len(first["candidates"]), 2)
        second = self.run_plan()
        self.assertEqual(first["candidates"], second["candidates"])
        self.assertEqual(len(self.pushes), 2)
        self.assertTrue(all(r["phase"] == "reuse" for r in second["repositories"].values()))

    def test_only_plugin_needs_rebuild_on_interface_change(self):
        self.run_plan()
        self.pushes.clear()
        result = self.run_plan(interface="e"*40)
        self.assertEqual(self.pushes, [("mooncake", "0.1.0rc3", SOURCE)])
        self.assertEqual(result["repositories"]["wheel"]["phase"], "reuse")
        self.assertEqual(result["candidates"]["mooncake"]["mooncake_sha"], "e"*40)

    def test_one_push_fails_does_not_mask_other_or_reuse_old_package(self):
        def trigger(*args):
            if args[0] == "wheel":
                raise subprocess.CalledProcessError(1, ["git", "private"], stderr=b"private")
            self.push(*args)
        result = self.run_plan(push=trigger)
        self.assertEqual(set(result["candidates"]), {"mooncake"})
        self.assertEqual(result["repositories"]["wheel"]["phase"], "trigger")
        self.assertNotIn("private", json.dumps(result))

    def test_wait_timeout_and_resumption_never_take_old_package(self):
        def missing(*args):
            self.push(*args)
            if args[0] == "mooncake":
                self.items.pop((args[0], args[1]))
        with patch.object(delivery.time, "monotonic", side_effect=lambda: self.clock()):
            self.tick = 0
            result = self.run_plan(push=missing)
        self.assertEqual(set(result["candidates"]), {"wheel"})
        self.assertEqual(result["repositories"]["mooncake"]["phase"], "waiting")
        self.assertEqual(result["repositories"]["mooncake"]["error"], "Operation timed out")
        n = 0
        def appears(*args):
            nonlocal n
            if args[0] == "mooncake":
                n += 1
                if n == 2:
                    self.put("mooncake", "0.1.0rc2", SOURCE, MC)
            return self.read(*args)
        self.assertEqual(len(self.run_plan(read=appears)["candidates"]), 2)
        self.assertEqual(len(self.pushes), 2)

    def clock(self):
        self.tick += 4
        return self.tick

    def test_corrupt_response_or_wrong_revision_cannot_pass(self):
        def trigger(*args):
            self.push(*args)
            if args[0] == "wheel":
                self.put(args[0], args[1], "f"*40, MC)
        self.assertEqual(set(self.run_plan(push=trigger)["candidates"]), {"mooncake"})
        def bad(kind, *args):
            if kind == "mooncake":
                raise HTTPError("https://test.invalid/secret", 403, "secret", {}, None)
            return self.read(kind, *args)
        result = self.run_plan(read=bad)
        self.assertEqual(set(result["candidates"]), {"wheel"})
        self.assertNotIn("secret", json.dumps(result))
        self.assertEqual(result["repositories"]["mooncake"]["error"], "GitHub HTTP 403")

    def test_git_credentials_are_private(self):
        key = self.archive / "github"
        key.write_text("testing-only\n")
        key.chmod(0o600)
        with patch.object(candidates.subprocess, "check_output", return_value="") as git:
            with patch.dict(os.environ, {"UCM_DSH_API_KEY": "dsh-private", "UCM_XIAOLUBAN_TOKEN": "private"}):
                candidates.push(self.archive, "codex/branch", "tag", candidates.read_token(str(key)))
        args = git.call_args.args[0]
        env = git.call_args.kwargs["env"]
        self.assertNotIn("testing-only", repr(args))
        self.assertIn("--atomic", args)
        self.assertNotIn("--force", args)
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertNotIn("UCM_DSH_API_KEY", env)
        self.assertNotIn("UCM_XIAOLUBAN_TOKEN", env)
        if os.name == "posix":
            key.chmod(0o644)
            with self.assertRaises(ValueError):
                candidates.read_token(str(key))

    @unittest.skipUnless(shutil.which("git"), "Requires the host Git executable")
    def test_atomic_branch_and_tag_on_local_git_remotes(self):
        """Only file:// URLs, with a real checkout, commit, atomic push and rejected duplicate."""
        credential = self.archive / "token"
        credential.write_text("fixture-token")
        credential.chmod(0o600)
        with (patch.object(candidates, "OWNER", self.archive.as_uri() + "/"),
              patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})):
            for kind in ("wheel", "plugin"):
                repo, branch, workflow, prefix = candidates.target(kind)
                folder = self.archive / ("seed-" + kind)
                remote = self.archive / repo
                candidates.git("init", "--bare", str(remote))
                candidates.git("init", "-b", branch, str(folder))
                spec = ".github/workflows/" + workflow + ".yml"
                path = folder / spec
                path.parent.mkdir(parents=True)
                env = "env:\n  SDK_SHA: '" + "0"*40 + "'\n"
                if kind == "plugin":
                    env += "  MC_SHA: '" + "1"*40 + "'\n"
                path.write_text(env)
                candidates.git("add", spec, cwd=folder)
                candidates.git("-c", "user.name=Fixture", "-c", "user.email=test@localhost",
                               "commit", "-m", "Seed", cwd=folder)
                candidates.git("push", remote.as_uri(), branch, cwd=folder)
                role = "mooncake" if kind == "plugin" else "wheel"
                candidates.trigger(role, "0.1.0rc1", SOURCE, MC, str(credential))
                tag = prefix + "-0.1.0rc1"
                self.assertEqual(candidates.git("rev-parse", branch, cwd=remote),
                                 candidates.git("rev-parse", tag, cwd=remote))
                config = candidates.git("show", tag + ":" + spec, cwd=remote)
                self.assertIn(SOURCE, config)
                self.assertNotIn("fixture-token", config)
                if role == "mooncake":
                    self.assertIn(MC, config)
                with self.assertRaisesRegex(ValueError, "Tag already exists"):
                    candidates.trigger(role, "0.1.0rc1", "f"*40, MC, str(credential))


class ImageHandling(unittest.TestCase):
    @staticmethod
    def fixed():
        return {"Config": {"Labels": {"kvclient.daily.node": "v24.22.3", "kvclient.daily.dsh": "0.2.2-rc.1",
                                      "kvclient.mooncake.commit": MC}}}

    def test_environment_recipe_cannot_leak_to_other_cards_or_engines(self):
        profiles = {key: images.matrix.plans.site_config(dict(version=2, environment=key))
                    for key in ("a2", "a3", "a5")}
        a5 = profiles["a5"]["cases"]["TC-02"]["profile"]
        regular = [profiles[name]["cases"]["TC-02"]["profile"] for name in ("a2", "a3")]
        regular += [profiles["a5"]["cases"][name]["profile"] for name in ("TC-01", "TC-05")]
        tagged = self.fixed()
        tagged["Config"]["Labels"]["kvclient.daily.swiglu_recipe"] = a5["image_recipe"]
        with patch.object(images, "image_metadata", side_effect=[tagged, self.fixed()]), \
                patch.object(images, "dependencies") as deps:
            cache = images.Catalog()
            cache.prepare("patched", None, a5, None)
            for other in regular:
                with self.assertRaisesRegex(ValueError, "镜像兼容层"):
                    cache.prepare("patched", None, other, None)
            with self.assertRaisesRegex(ValueError, "镜像兼容层"):
                cache.prepare("plain", None, a5, None)
            deps.assert_called_once()

    def test_missing_shared_image_fails_only_once(self):
        cache = images.Catalog()
        case = {"engine":"sglang", "connector":"ucm"}
        with (patch.object(images, "image_metadata", side_effect=[ValueError("bad image"), self.fixed()]) as get,
              patch.object(images, "dependencies") as probe):
            for _ in range(2):
                with self.assertRaisesRegex(ValueError, "bad image"):
                    cache.prepare("bad", None, case, MC)
            for _ in range(2):
                self.assertEqual(cache.prepare("good", None, case, MC), "good")
            self.assertEqual(get.call_count, 2)
            probe.assert_called_once()

    def test_raw_engine_or_mismatched_dsh_rejected_before_the_probe(self):
        for key in ("kvclient.daily.node", "kvclient.daily.dsh"):
            info = self.fixed()
            info["Config"]["Labels"][key] = "wrong"
            with (patch.object(images, "image_metadata", return_value=info),
                  patch.object(images, "dependencies") as probe, self.assertRaisesRegex(ValueError, "prepared")):
                images.Catalog().prepare("id", None, {"engine": "vllm_ascend", "connector": "ucm"}, None)
            probe.assert_not_called()

    def test_inactive_mooncake_does_not_start_master(self):
        with (patch.object(images, "prepare_case") as prepare, self.assertRaises(ValueError)):
            images.master_image({"enabled_cases": ["TC-02"]}, images.Catalog())
        prepare.assert_not_called()

    def test_mooncake_mismatch_does_not_poison_ucm(self):
        cache = images.Catalog()
        case = {"engine":"sglang", "connector":"mooncake"}
        info = self.fixed()
        with (patch.object(images, "image_metadata", return_value=info) as get,
              patch.object(images, "dependencies", side_effect=[ValueError("missing store"), None]) as probe):
            with self.assertRaisesRegex(ValueError, "revision"):
                cache.prepare("id", None, case, "x"*40)
            with self.assertRaisesRegex(ValueError, "missing store"):
                cache.prepare("id", None, case, MC)
            cache.prepare("id", None, dict(case, connector="ucm"), MC)
            self.assertEqual(probe.call_count, 2)
            get.assert_called_once()

    def test_master_and_worker_share_digest_pinned_mapping(self):
        identity = "sha256:"+"a"*64
        source = "registry.example.org/team/image@sha256:"+"b"*64
        cfg = dict(images={"common":dict(id=identity,source=source)},mooncake_sha=MC,
                   cases={"TC-03":dict(image="common")})
        with (patch.object(images, "image_metadata", return_value=self.fixed()) as get,
              patch.object(images, "dependencies")):
            self.assertEqual(images.prepare_case(cfg, "TC-03", images.Catalog()), identity)
            get.assert_called_once_with(identity, source)

    def test_master_can_use_the_other_verified_store_image(self):
        with (patch.object(images, "prepare_case", side_effect=[ValueError("unavailable"), "image-04"]) as prepare,
              patch.object(images.subprocess, "run") as probe):
            self.assertEqual(images.master_image({}, images.Catalog()), "image-04")
            self.assertEqual(prepare.call_args.args[1], "TC-04")
            self.assertIn("image-04", probe.call_args.args[0])
