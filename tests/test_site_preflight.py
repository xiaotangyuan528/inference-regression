"""Exercise the host checks with local files only, without an A2 or access to a model endpoint."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import host_paths
import nightly
import preflight
import tc02_site


class SiteChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.model = self.root / "MiniMax-M2.7"
        self.model.mkdir()
        self.config = self.root / "nightly.json"
        self.folder = self.root / "batch.local"
        self.folder.mkdir()
        self.env = dict(UCM_DSH_API_KEY="never-print-key", UCM_DSH_MODEL="fixture",
                        UCM_DSH_UPSTREAM="https://example.invalid/v1/messages", UCM_NOTIFY_WHEN="off")
        self.site = {"version": 2, "images": {"minimax": "sha256:" + "1" * 64},
                     "models": {"MiniMax-M2.7": str(self.model)}}
        nightly.save(self.config, self.site)
        self.row = nightly.expand_case(nightly.plans.load(self.config), "TC-02")
        self.row["site"] = str(self.config)
        self.write_model(self.model)
        self.cards = dict(freeHBMmb={"0": 60000}, cardModels={"0": "910B3"})

    def write_model(self, root):
        nightly.save(root / "config.json", {"model_type": "minimax_m2",
                     "quantization_config": {"quant_method": "fp8"}})
        nightly.save(root / "tokenizer.json", {})
        nightly.save(root / "model.safetensors.index.json", {"weight_map": {"a": "1.safetensors",
                     "b": "2.safetensors", "c": "1.safetensors"}})
        for name in ("1.safetensors", "2.safetensors"):
            (root / name).write_bytes(b"fixture")

    def test_default_and_flat_layout_do_not_replace_an_existing_subdirectory(self):
        self.assertEqual(tc02_site.default_model(self.model), self.model)
        self.write_model(self.root)
        self.assertEqual(tc02_site.default_model(self.model), self.model)
        (self.model / "config.json").unlink()
        self.assertEqual(tc02_site.default_model(self.model), self.model)
        self.model.rename(self.root / "old")
        self.assertEqual(tc02_site.default_model(self.model), self.root)

    def test_fresh_inputs_check_model_and_pin_local_base_image(self):
        env = {"UCM_MODEL": str(self.model), "ENGINE_IMAGE": "local-engine"}
        out = io.StringIO()
        with (patch.dict(os.environ, env, clear=True), redirect_stdout(out),
              patch.object(tc02_site, "check_outputs"),
              patch.object(preflight, "hardware", return_value=self.cards),
              patch.object(subprocess, "check_output", return_value="sha256:" + "a"*64 + " linux/arm64\n") as docker):
            tc02_site.inputs(self.config)
        self.assertEqual(out.getvalue().splitlines(), [str(self.model), "sha256:" + "a"*64])
        self.assertEqual(docker.call_args.args[0][:4], ["docker", "image", "inspect", "local-engine"])
        self.assertEqual(json.loads(self.config.read_bytes()), self.site)

    def test_fresh_missing_model_and_image_explain_both_arguments(self):
        with (patch.dict(os.environ, {"UCM_MODEL": str(self.root / "gone")}, clear=True),
              patch.object(tc02_site, "check_outputs"),
              patch.object(preflight, "hardware", return_value=self.cards),
              self.assertRaises(host_paths.Problems) as failure):
            tc02_site.inputs(self.config)
        for key in ("--model", "--image", "gone", "images.minimax", 'models["MiniMax-M2.7"]'):
            self.assertIn(key, str(failure.exception))

    def test_missing_shards_and_tokenizer_are_reported_together(self):
        (self.model / "1.safetensors").unlink()
        (self.model / "2.safetensors").write_bytes(b"")
        (self.model / "tokenizer.json").unlink()
        nightly.save(self.model / "config.json", {"model_type": "minimax_m2"})
        with self.assertRaises(host_paths.Problems) as failure:
            preflight.check_model(self.row, "TC-02", "model-key")
        for item in ("1.safetensors", "2.safetensors", "tokenizer.json", "FP8", "model-key"):
            self.assertIn(item, str(failure.exception))

    def test_invalid_index_cannot_be_masked_by_a_residual_shard(self):
        index = self.model / "model.safetensors.index.json"
        for bad in (None, [], {}, {"weight_map": {"x": 1}},
                    {"weight_map": {"a": "../other"}}, {"weight_map": {"a": "/outside"}}):
            nightly.save(index, bad)
            with self.assertRaisesRegex(ValueError, "index.json"):
                preflight.check_weights(self.model)
        index.unlink()
        (self.model / "model-00001-of-00100.safetensors").write_bytes(b"1")
        with self.assertRaisesRegex(ValueError, "index.json"):
            preflight.check_weights(self.model)

    @unittest.skipUnless(os.name == "posix", "symlinks on the Linux host")
    def test_external_shard_cannot_be_read_through_the_docker_mount(self):
        shard = self.model / "1.safetensors"
        shard.unlink()
        shard.symlink_to(self.config)
        with self.assertRaisesRegex(ValueError, "1.safetensors"):
            preflight.check_weights(self.model)

    def test_complete_host_inputs_record_effective_path_and_weight_size(self):
        catalog = Mock()
        with (patch.object(preflight, "hardware", return_value=self.cards),
              patch.object(preflight, "master") as mooncake):
            info = preflight.inspect(self.row, "TC-02", self.env, self.root, catalog)
        self.assertEqual(info["modelPath"], str(self.model))
        self.assertEqual(info["weightBytes"], 14)
        self.assertEqual(info["modelVariant"], "fp8")
        self.assertEqual(info["tpSize"], 8)
        catalog.prepare.assert_called_once()
        mooncake.assert_not_called()

    def test_incomplete_inputs_do_not_pull_an_image_or_start_a_probe(self):
        self.row.update(model=str(self.root / "absent"), image_source="registry/image@sha256:" + "9" * 64)
        metadata = {"Config": {"Labels": {"kvclient.daily.node": "v24.22.3", "kvclient.daily.dsh": "0.2.2-rc.1"}}}
        with (patch.object(preflight, "hardware", return_value=self.cards),
              patch.object(nightly.images, "image_metadata", return_value=metadata) as lookup,
              patch.object(nightly.images, "dependencies") as probe,
              self.assertRaises(host_paths.Problems)):
            preflight.inspect(self.row, "TC-02", self.env, self.root)
        lookup.assert_called_once_with(self.row["image"], None)
        probe.assert_not_called()

    def test_legacy_model_hint_names_the_legacy_field(self):
        self.row.update(legacy=True, model=str(self.root / "absent"))
        with (patch.object(preflight, "hardware", return_value=self.cards),
              self.assertRaises(host_paths.Problems) as failure):
            preflight.inspect(self.row, "TC-02", self.env, self.root, Mock())
        self.assertIn("cases.TC-02.model", str(failure.exception))

    def test_no_selection_or_docker_job_if_site_is_unusable(self):
        for checking in (True, False):
            with self.subTest(checking=checking):
                folder = self.root / f"batch.check-{checking}"
                folder.mkdir()
                old = str(self.root / "old" / "MiniMax-M2.7")
                self.site["models"]["MiniMax-M2.7"] = old
                nightly.save(self.config, self.site)
                before = self.config.read_bytes()
                err = io.StringIO()
                with (patch.object(preflight, "hardware", side_effect=host_paths.Problems(["resources.devices"])),
                      patch.object(nightly.images.Catalog, "prepare", side_effect=ValueError("test failure")),
                      patch.object(nightly.delivery, "resolve") as remote,
                      patch.object(nightly.releases, "stage") as stage,
                      patch.object(nightly.matrix, "submit") as submit, redirect_stderr(err)):
                    rc = nightly.batch(self.config, folder, self.env, checking)
                self.assertEqual(rc, 2)
                remote.assert_not_called()
                stage.assert_not_called()
                submit.assert_not_called()
                self.assertEqual(before, self.config.read_bytes())
                report = nightly.document(folder / "summary.json")
                self.assertEqual(list(report["cases"]), ["TC-02"])
                self.assertEqual(report["cases"]["TC-02"]["phase"], "preflight")
                for key in (old, 'models["MiniMax-M2.7"]', "resources.devices", "images.minimax", str(self.config)):
                    self.assertIn(key, err.getvalue())
                    self.assertIn(key, "\n".join(report["cases"]["TC-02"]["issues"]))

    def test_diagnostics_show_missing_credentials_and_model_without_exposing_values(self):
        env = dict(self.env, UCM_DSH_UPSTREAM="https://never-print-key@example.invalid/v1/messages",
                   UCM_NOTIFY_WHEN="always", UCM_XIAOLUBAN_TOKEN="never-print-token",
                   UCM_CA_BUNDLE=str(self.config), UCM_AUTO_BUILD="1")
        (self.model / "config.json").unlink()
        nightly.save(self.config, dict(self.site, images={}))
        err = io.StringIO()
        with (patch.object(preflight, "hardware", return_value=self.cards),
              patch.object(nightly.delivery, "resolve") as remote, redirect_stderr(err)):
            self.assertEqual(nightly.batch(self.config, self.folder, env, check=True), 2)
        remote.assert_not_called()
        for field in ("daily.env", "UCM_DSH_UPSTREAM", "UCM_CA_BUNDLE", "UCM_XIAOLUBAN_RECEIVER",
                      "UCM_BUILD_TOKEN_FILE", "config.json", "images.minimax"):
            self.assertIn(field, err.getvalue())
        for output in (err.getvalue(), (self.folder / "summary.json").read_text()):
            self.assertNotIn("never-print", output)

    def test_output_dirs_can_be_created_only_under_a_writable_existing_mount(self):
        work = self.root / "job"
        target = work / "reports/ucm-daily"
        self.assertEqual(host_paths.check_outputs({"UCM_DOCKER_WORK_ROOT": str(work)}), target)
        self.assertFalse(work.exists())
        with self.assertRaises(host_paths.Problems) as failure:
            host_paths.check_outputs({"UCM_DOCKER_WORK_ROOT": "relative",
                                      "UCM_DAILY_ARCHIVE": str(self.config / "not-a-dir")})
        for field in ("daily.env", "UCM_DOCKER_WORK_ROOT", "UCM_DAILY_ARCHIVE"):
            self.assertIn(field, str(failure.exception))

    def test_custom_initial_outputs_match_future_daily_settings(self):
        work = str(self.root / "my outputs")
        with patch.dict(os.environ, {"UCM_INSTALL_WORK_ROOT": work}):
            self.assertEqual(tc02_site.output_defaults(),
                             {"UCM_DOCKER_WORK_ROOT": work,
                              "UCM_DAILY_ARCHIVE": str(Path(work) / "reports/ucm-daily")})

    def test_output_at_an_unmounted_root_is_not_created(self):
        with self.assertRaises(host_paths.Problems):
            host_paths.check_outputs({"UCM_DOCKER_WORK_ROOT": "/nonexistent-a2-preflight-data/job"})

    def test_service_connection_checks_send_no_http_or_credential(self):
        env = dict(self.env, UCM_NOTIFY_WHEN="always", UCM_XIAOLUBAN_TOKEN="never-print-token")
        with (patch.object(host_paths, "connect", side_effect=OSError("never-print-key")) as connect,
              patch.object(host_paths, "getproxies", return_value={}),
              self.assertRaises(host_paths.Problems) as failure):
            host_paths.check_connections(env)
        self.assertEqual(connect.call_count, 2)
        self.assertNotIn("never-print", str(connect.call_args_list))
        self.assertNotIn("never-print", str(failure.exception))
        self.assertIn("UCM_DSH_UPSTREAM", str(failure.exception))
        self.assertIn("小鲁班", str(failure.exception))
        with patch.object(host_paths, "connect") as connect:
            host_paths.check_connections(self.env)
            connect.assert_called_once_with(self.env["UCM_DSH_UPSTREAM"], None)

    def test_connection_failure_prevents_remote_release_lookup(self):
        with (patch.object(preflight, "inspect", return_value={}),
              patch.object(host_paths, "check_connections", side_effect=host_paths.Problems(["UCM_DSH_UPSTREAM"])),
              patch.object(nightly.delivery, "resolve") as remote, redirect_stderr(io.StringIO())):
            self.assertEqual(nightly.batch(self.config, self.folder, self.env, True, probe_connections=True), 2)
        remote.assert_not_called()
        self.assertIn("UCM_DSH_UPSTREAM", nightly.document(self.folder / "summary.json")["issues"])

    def test_plain_endpoint_opens_a_socket_without_sending_business_data(self):
        with patch.object(host_paths.socket, "create_connection") as connect:
            host_paths.connect("http://example.invalid:8081/v1/messages")
        connect.assert_called_once_with(("example.invalid", 8081), timeout=5)
        connect.return_value.__enter__.return_value.sendall.assert_not_called()

    def test_hardware_problems_name_the_exact_site_fields(self):
        with (patch.object(preflight, "check_space", side_effect=ValueError("low")),
              patch.object(Path, "is_char_device", return_value=False),
              patch.object(subprocess, "check_output", side_effect=OSError("offline")),
              patch.object(preflight.socket, "socket", side_effect=OSError("in use")),
              self.assertRaises(host_paths.Problems) as failure):
            preflight.hardware(self.row, self.root)
        for key in ("/dev/davinci7", "resources.devices", "resources.min_disk_gib", "UCM_DAILY_ARCHIVE",
                    "resources.min_free_hbm_mb", "defaults.port", str(self.config)):
            self.assertIn(key, str(failure.exception))
