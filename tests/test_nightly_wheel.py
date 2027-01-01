"""Offline producer/consumer boundary tests. No publish, Docker, token or device."""
import base64
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from importlib.metadata import Distribution
import hashlib
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import quote
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))

import nightly
import artifact_cache
import input_evidence
import nightly_github
import nightly_wheel as provider
import nightly_contract as contract
import download
import releases
from run_options import Selection

DAY = "20261222"
OWNER = "xiaotangyuan528/unified-cache-management"
API = "https://api.github.com/repos/" + OWNER
BUILD = "a" * 40
SOURCE = "b" * 40
IMAGE = "sha256:7f4a0c0454393a99b696b7b941ae855a97928a470a659b4c0159c25bc54aa00f"
ENV = {"UCM_DAILY_WHEEL_CHANNEL": "nightly", "UCM_NOTIFY_WHEN": "off"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pack(version, edit=None, *, distribution="uc-manager-kvclient-fake", platform="linux_aarch64"):
    # Only the container format is represented. Test data is never installed or imported.
    root = f"{distribution.replace('-', '_')}-{version}.dist-info/"
    elf = b"\x7fELF\x02\x01" + bytes(10) + b"\x03\x00\xb7\x00"
    files = {"ucm/store/asu/" + name: elf for name in contract.LIBRARIES}
    files.update({
        root + "METADATA": f"Name: {distribution}\nVersion: {version}\n\n".encode(),
        root + "WHEEL": f"Root-Is-Purelib: false\nTag: cp312-cp312-{platform}\n".encode(),
        "ucm/__init__.py": b"",
        "ucm/shared/trans/ucmtrans.cpython-312-aarch64-linux-gnu.so": elf,
        "ucm/shared/metrics/libmetrics.so": elf,
    })
    index = []
    for name, content in files.items():
        value = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).decode().rstrip("=")
        index.append(f"{name},sha256={value},{len(content)}\n")
    files[root + "RECORD"] = ("".join(index) + root + "RECORD,,\n").encode()
    if edit:
        edit(files, root)
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


class Feed:
    def __init__(self, test):
        self.rows, self.replies, self.calls = [], {}, []
        self.records = {}
        mock = patch.object(provider.nightly_dispatch, "inventory", side_effect=self.inventory)
        self.status = mock.start()
        test.addCleanup(mock.stop)

    def inventory(self, read, *, chip, day, directory=None):
        # Synthetic producer response, independent of edits to the consumer-facing attachments.
        records = [self.records[row["tag_name"], chip] for row in self.rows
                   if isinstance(row, dict) and not row.get("draft") and isinstance(row.get("tag_name"), str)
                   and (row["tag_name"], chip) in self.records]
        public = max((r for r in records if r["chip"] == chip and r["business_date"] == day),
                     key=lambda r: r["sequence"], default=None)
        if public:
            attempt = self.replies[API + "/actions/runs/" + str(public["run_id"])]["run_attempt"]
            public = dict(public, attempt=attempt, published_attempt=attempt)
        return dict(chip=chip, business_date=day, complete=True, reason=None,
                    status="already_published" if public else "ready",
                    latest_build=deepcopy(public), latest_published=public)

    def add(self, n=1, day=DAY, *, change=None, edit=None, bundle=None, a5=False):
        if bundle is None:
            tag = ("kvclient-nightly/a5-develop-" if a5 else "kvclient-nightly/develop-")
            tag += day + (f"-{n}" if n > 1 else "")
            version = f"0.1.0.dev{day}{n:03d}+develop" + (".a5" if a5 else "")
            filename = f"uc_manager_kvclient_fake-{version}-cp312-cp312-linux_aarch64.whl"
            raw = pack(version, edit)
            data = dict(schema_version=2, distribution="uc-manager-kvclient-fake", version=version,
                        filename=filename, sha256=digest(raw), build_type="nightly", tag=tag,
                        business_date=day, sequence=n, runtime="ascend", backend="FAKE",
                        platform="linux_aarch64", python_abi="cp312", chip="A2", cann="9.1.0",
                        ucm_version="0.11.0", providers=dict(compiled=["FAKE"], validated=[]),
                        source_repository="ModelEngine-Group/unified-cache-management", source_branch="develop",
                        source_sha=SOURCE, workflow_sha=BUILD, workflow_repository=OWNER,
                        workflow_file=".github/workflows/kvclient-wheel.yml", run_id=3100+n, run_attempt=1,
                        builder_digest=IMAGE, runtime_digest=IMAGE)
            if a5:
                data.update(chip="A5", ucm_register_pin=True, kv_client_register_pin=False)
            if change:
                change(data)
            blobs = {"wheel-result.json": json.dumps(data).encode(), filename: raw,
                     "SHA256SUMS": f"{digest(raw)}  {filename}\n".encode()}
        else:
            blobs = {f.name: f.read_bytes() for f in bundle.iterdir() if f.is_file()}
            data = json.loads(blobs["wheel-result.json"])
            day, tag = data["business_date"], data["tag"]
        row = dict(id=33+n, draft=False, prerelease=True, tag_name=tag, assets=[],
                   target_commitish=data["workflow_sha"])
        for i, (name, content) in enumerate(blobs.items()):
            url = f"https://github.com/{OWNER}/releases/download/{quote(tag, safe='')}/{quote(name)}"
            row["assets"].append(dict(browser_download_url=url, state="uploaded", name=name, id=5*n+i,
                                      size=len(content), digest="sha256:" + digest(content)))
            self.replies[url] = content
        self.records[tag, data["chip"]] = dict(
            chip=data["chip"], business_date=day, version=data["version"], tag=tag,
            sequence=data["sequence"], status="success", phase="published",
            workflow_sha=data["workflow_sha"], source_sha=data["source_sha"],
            run_id=data["run_id"], run_attempt=data["run_attempt"], release_id=row["id"],
            url=f"https://github.com/{OWNER}/actions/runs/{data['run_id']}", artifact_id=900+n,
            manifest_sha256=digest(blobs["wheel-result.json"]), wheel_sha256=data["sha256"],
            evidence_level="legacy")
        self.rows.append(row)
        self.ref = dict(ref="refs/tags/" + tag, object=dict(sha=data["workflow_sha"], type="commit"))
        self.run = dict(id=data["run_id"], head_sha=data["workflow_sha"], head_branch="develop",
                        path=".github/workflows/kvclient-wheel.yml", event="schedule", status="completed",
                        run_attempt=data["run_attempt"], conclusion="success", repository=dict(full_name=OWNER),
                        head_repository=dict(full_name=OWNER), created_at=f"{day[:4]}-{day[4:6]}-{day[6:]}T01:00:00Z")
        self.replies[API + "/git/ref/tags/" + tag] = self.ref
        self.replies[API + "/actions/runs/" + str(data["run_id"])] = self.run
        return row

    def joint(self, n=1, edit=None, *, workflow_sha=BUILD, a2_pin=False):
        # A2 built on attempt 1, A5 rebuilt on 2, publish retried on 3. Both consume one index.
        old = self.add(n, change=lambda data: data.update(workflow_sha=workflow_sha))
        self.rows.pop()
        self.run["run_attempt"] = 3
        template = contract.decode(self.replies[old["assets"][0]["browser_download_url"]])
        receipt = self.records.pop((old["tag_name"], "A2"))
        version = f"0.1.0.dev{DAY}{n:03d}+develop"
        tag = "kvclient-nightly/daily-develop-" + DAY + (f"-{n}" if n > 1 else "")
        rows, products, blobs = [], {}, {}
        for chip in ("a2", "a3", "a5", "cu130", "cu132"):
            for arch, machine in (("arm64", "aarch64"), ("amd64", "x86_64")):
                abi = "cp314" if chip == "cu132" else "cp312"
                backend = ("cuda-" if chip.startswith("cu") else "cann-") + chip
                dist = "uc-manager-kvclient-fake-" + backend
                platform = ("manylinux_2_28_" if chip.startswith("cu") else "manylinux_2_34_") + machine
                key = f"{chip}-{arch}-{abi}"
                name = f"{dist.replace('-', '_')}-{version}-{abi}-{abi}-{platform}.whl"
                row = dict(template, schema_version=3, target=key, architecture=arch, distribution=dist,
                           chip=chip.upper(), platform=platform, python_abi=abi, version=version,
                           filename=name, tag=tag, selector=dict(file="kv_semantics/src/common/runtime/CMakeLists.txt",
                                                               original_sha256="4" * 64, patched_sha256="3" * 64, patch_sha256="1" * 64))
                raw = key.encode()
                if chip in ("a2", "a5") and arch == "arm64":
                    def dirs(files, root):
                        files.update({"ucm/": b"", root: b""})
                        if edit:
                            edit(files, root)
                    raw = pack(version, dirs, distribution=dist, platform=platform)
                    img = IMAGE if chip == "a2" else "sha256:e4029506e186514386ee7adaf712375f5e50aea5118e2ef069fb7c6df86ba939"
                    row.update(ucm_register_pin=True, kv_client_register_pin=a2_pin if chip == "a2" else False,
                               builder_digest=img, runtime_digest=img, runtime="ascend" if chip == "a2" else "ascend-a5",
                               run_attempt=1 if chip == "a2" else 2)
                blobs[name] = raw
                row.update(size=len(raw), sha256=digest(raw))
                products[key] = dict(artifact_id=8090 + len(rows), run_attempt=row["run_attempt"],
                                     manifest_sha256=digest(provider.encoded(row)))
                rows.append(row)
        release = dict(tag=tag, version=version, type="nightly", actions_run_id=template["run_id"])
        blobs[provider.INDEX] = provider.encoded(dict(schema_version=3, release=release, wheels=rows))
        receipt.update(version=version, tag=tag, products=products, release_sha256=digest(blobs[provider.INDEX]),
                       evidence_level="manifest")
        for selected in rows:
            if selected["target"] in ("a2-arm64-cp312", "a5-arm64-cp312"):
                self.records[tag, selected["chip"]] = dict(
                    receipt, chip=selected["chip"], wheel_sha256=selected["sha256"], **products[selected["target"]])
        row = dict(old, tag_name=tag, assets=[])
        self.rows.append(row)
        self.replies[API + "/git/ref/tags/" + tag] = dict(self.ref, ref="refs/tags/" + tag)
        for i, (name, blob) in enumerate(blobs.items()):
            url = f"https://github.com/{OWNER}/releases/download/{quote(tag, safe='')}/{quote(name)}"
            row["assets"].append(dict(name=name, id=i + 1, state="uploaded", size=len(blob),
                                      browser_download_url=url, digest="sha256:" + digest(blob)))
            self.replies[url] = blob
        return row

    def get(self, url, *, target=None, max_bytes=None, limit=65536):
        self.calls.append(url)
        if url.startswith(API + "/releases?per_page=100&page="):
            offset = 100 * (int(url.rsplit("=", 1)[-1])-1)
            return json.dumps(self.rows[offset:offset+100]).encode()
        value = self.replies[url]
        if not isinstance(value, bytes):
            value = json.dumps(value).encode()
        if target is None:
            if len(value) > limit:
                raise ValueError("size")
            return value
        if len(value) > max_bytes:
            raise ValueError("size")
        target.write_bytes(value)
        return digest(value)


class NightlyTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.feed = Feed(self)
        for manager in (redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()),
                        patch.object(download, "fetch", side_effect=self.feed.get)):
            manager.__enter__()
            self.addCleanup(manager.__exit__, None, None, None)

    def choose(self):
        return provider.resolve(DAY, "a2")["candidates"]["wheel"]

    def check_joint(self, site):
        self.feed.calls.clear()
        item = provider.resolve(DAY, site)["candidates"]["wheel"]
        self.assertEqual(item["nightly"]["tag"], "kvclient-nightly/daily-develop-" + DAY + "-10")
        self.assertEqual(item["version"], "0.1.0.dev20261222010+develop")
        self.assertIn("_cann_" + site + "-", item["filename"])
        out = self.root / site
        releases.stage("wheel", item, out, SOURCE, "")
        self.assertEqual([p.name for p in (out / "dist").iterdir()], [item["filename"]])
        self.assertEqual(len([url for url in self.feed.calls if url.endswith(".whl")]), 1)
        self.assertEqual(digest((out / "wheel-result.json").read_bytes()), item["lock"])
        releases.verify_local("wheel", item, out)
        for change in (lambda p: p.pop("publication"), lambda p: p["assets"].pop(provider.INDEX),
                       lambda p: p["assets"][provider.INDEX].update(size=p["assets"][provider.INDEX]["size"] + 1),
                       lambda p: p["release_manifest"]["wheels"][1].update(sha256="0" * 64),
                       lambda p: p["publication"]["products"].pop("cu132-amd64-cp314")):
            broken = deepcopy(item)
            change(broken["nightly"])
            with self.assertRaises(ValueError):
                releases.verify_local("wheel", broken, out)
        manifest = contract.decode((out / "wheel-result.json").read_bytes())
        for field, wrong in (("architecture", "amd64"), ("runtime", "cuda"), ("chip", "A3"), ("platform", "linux_aarch64"),
                             ("kv_client_register_pin", not manifest["kv_client_register_pin"]),
                             ("builder_digest", "sha256:" + "1" * 64)):
            with self.assertRaisesRegex(ValueError, field):
                contract.validate(dict(manifest, **{field: wrong}), item["base"], site)

        return item

    def test_joint_historical_pin_is_bound_to_workflow_and_chip(self):
        legacy = "40d4b5fa313de21527106e57445c4b66a4ee0421"
        self.feed.joint(10, workflow_sha=legacy, a2_pin=True)
        for site in ("a2", "a5"):
            item = self.check_joint(site)
            data = contract.decode((self.root / site / "wheel-result.json").read_bytes())
            self.assertIs(data["kv_client_register_pin"], site == "a2")
            for field, invalid in (("kv_client_register_pin", int(site == "a2")), ("ucm_register_pin", False),
                                   ("workflow_sha", [])):
                with self.subTest(site=site, field=field), self.assertRaisesRegex(ValueError, field):
                    contract.validate(dict(data, **{field: invalid}), item["base"])

    def test_joint_pin_cutover_rejects_wrong_latest_without_fallback(self):
        old = "40d4b5fa313de21527106e57445c4b66a4ee0421"
        new = "a1679398bc06d5cffb4c43f30c0dcbe6bab81313"
        self.feed.joint(1, workflow_sha=old, a2_pin=True)
        self.feed.joint(2, workflow_sha=new)
        item = self.choose()
        self.assertEqual(item["nightly"]["workflow_sha"], new)
        self.assertTrue(item["version"].endswith("002+develop"))
        for n, (sha, pin) in enumerate(((old, False), (new, True), (BUILD, True), (new, 0)), 3):
            self.feed.joint(n, workflow_sha=sha, a2_pin=pin)
            with self.subTest(sha=sha, pin=pin), self.assertRaisesRegex(ValueError, "kv_client_register_pin"):
                self.choose()

    def test_joint_pin_policy_requires_full_revision_and_strict_bool(self):
        site = contract.policy()["joint"]["a2"]
        for invalid in (None, [], {"40d4b5fa": True}, {BUILD: 1}, {BUILD: "false"}):
            with patch.dict(site, kv_client_register_pin_by_workflow=invalid), self.assertRaises(ValueError):
                contract.joint_target("a2", "test")

    def test_joint_cache_identity_is_platform_specific(self):
        keys = set()
        self.feed.joint()
        for site in ("a2", "a5"):
            item = provider.resolve(DAY, site)["candidates"]["wheel"]
            keys.add(artifact_cache.identity("wheel", "nightly", item, SOURCE, ""))
            for filename in (contract.WHEEL.filename.format(version=item["version"]),
                             item["filename"].replace("_" + site + "-", "_a3-")):
                with self.assertRaises(ValueError):
                    artifact_cache.identity("wheel", "nightly", dict(item, filename=filename), SOURCE, "")
        self.assertEqual(len(keys), 2)

    @unittest.skipUnless(sys.platform == "linux", "host cache requires flock")
    def test_joint_daily_cache_cold_and_warm(self):
        root = self.root / "cache"
        root.mkdir(mode=0o700)
        self.feed.joint()
        for site in ("a2", "a5"):
            self.feed.calls.clear()
            item = provider.resolve(DAY, site)["candidates"]["wheel"]
            for phase in ("miss", "hit", "replaced"):
                repo = {}
                out = self.root / (site + "-" + phase)
                if phase == "replaced":
                    (local / "dist" / item["filename"]).write_bytes(b"wrong bytes")
                artifact_cache.materialize("wheel", item, out, SOURCE, "", "nightly", root, repo)
                self.assertEqual(repo["cache"], phase)
                local = root / "wheels" / repo["cacheKey"]
                releases.verify_local("wheel", item, out)
                self.assertEqual(sum(url.endswith(".whl") for url in self.feed.calls),
                                 2 if phase == "replaced" else 1)

    @unittest.skipUnless(sys.platform == "linux", "archive symlinks")
    def test_joint_derived_files_must_not_be_symlinks(self):
        self.feed.joint()
        item = self.choose()
        out = self.root / "staged"
        releases.stage("wheel", item, out, SOURCE, "")
        for name in ("wheel-result.json", "SHA256SUMS"):
            with self.subTest(name=name):
                saved = self.root / name
                path = out / name
                path.rename(saved)
                path.symlink_to(saved)
                with self.assertRaisesRegex(ValueError, "asset"):
                    releases.verify_local("wheel", item, out)
                path.unlink()
                saved.rename(path)

    def test_joint_both_sites_select_from_one_index_after_publish_retry(self):
        self.feed.joint(10)
        self.feed.joint(2)
        a2, a5 = (self.check_joint(site) for site in ("a2", "a5"))
        for field in ("release_id", "run_id", "release_manifest", "assets"):
            self.assertEqual(a2["nightly"][field], a5["nightly"][field])
        self.assertNotEqual(a2["lock"], a5["lock"])
        for item, attempt in ((a2, 1), (a5, 2)):
            proof = item["nightly"]
            self.assertEqual((proof["run_attempt"], proof["published_attempt"]), (attempt, 3))

    def test_joint_all_targets_require_valid_build_attempts(self):
        self.feed.joint()
        item = self.choose()
        for bad in (None, True, 1.0, 0, -1, 4):
            with self.subTest(attempt=bad):
                proof = deepcopy(item["nightly"])
                index, record = proof["release_manifest"], proof["publication"]
                peer = index["wheels"][-1]
                product = record["products"][peer["target"]]
                if bad is None:
                    del peer["run_attempt"], product["run_attempt"]
                else:
                    peer["run_attempt"] = product["run_attempt"] = bad
                # Keep both digests in sync, so only semantic validation can reject this.
                product["manifest_sha256"] = digest(provider.encoded(peer))
                raw = provider.encoded(index)
                proof["assets"][provider.INDEX].update(size=len(raw), sha256=digest(raw))
                record["release_sha256"] = digest(raw)
                with self.assertRaises(ValueError):
                    provider.joint_row(index, record, proof["assets"], "a2")

    def test_joint_missing_peer_and_legacy_cutover(self):
        self.feed.joint()
        row = self.feed.joint(2)
        peers = row["assets"]
        with patch.dict(row, assets=peers[:-2] + peers[-1:]), self.assertRaises(ValueError):
            self.choose()
        with patch.dict(peers[9], digest="sha256:" + "b" * 64), self.assertRaises(ValueError):
            self.choose()
        self.feed.add(3)
        with self.assertRaises(ValueError):
            self.choose()

    def test_joint_rejects_legacy_for_the_other_site_on_another_page(self):
        self.feed.joint()
        self.feed.rows.extend([dict(draft=True)] * 99)
        old = self.feed.add(3, a5=True)
        with self.assertRaisesRegex(ValueError, "混用"):
            provider.latest(DAY, self.feed.get, "a2")
        with patch.dict(old, draft=True):
            self.assertEqual(provider.latest(DAY, self.feed.get, "a2")[0], 1)
        old["tag_name"] = contract.prefix(DAY, "a2")
        with self.assertRaisesRegex(ValueError, "混用"):
            provider.latest(DAY, self.feed.get, "a5")

    def test_joint_rejects_directory_payload_and_recheck_after_selection(self):
        row = self.feed.joint(edit=lambda files, root: files.update({"ucm/": b"hidden"}))
        item = self.choose()
        with self.assertRaises(ValueError):
            releases.stage("wheel", item, self.root / "bad-dir", SOURCE, "")
        self.feed.replies[row["assets"][-1]["browser_download_url"]] = b"{}"
        with self.assertRaisesRegex(ValueError, "变化"):
            releases.stage("wheel", item, self.root / "bad-index", SOURCE, "")

    def test_a5_uses_its_own_stream_and_requires_separate_pin_flags(self):
        self.feed.add(9)
        with self.assertRaises(provider.NotReady):
            provider.resolve(DAY, "a5")
        self.feed.add(2, a5=True)
        item = provider.resolve(DAY, "a5")["candidates"]["wheel"]
        self.assertEqual(item["nightly"]["tag"], "kvclient-nightly/a5-develop-20261222-2")
        self.assertEqual(item["version"], "0.1.0.dev20261222002+develop.a5")
        self.assertEqual(self.choose()["nightly"]["sequence"], 9)
        releases.stage("wheel", item, self.root / "out", SOURCE, "")
        for n, key, flag in [(3, "kv_client_register_pin", True), (4, "ucm_register_pin", False)]:
            self.feed.add(n, a5=True, change=lambda data: data.update({key: flag}))
            with self.assertRaisesRegex(ValueError, key):
                provider.resolve(DAY, "a5")

    def test_untrusted_ca_can_only_select_the_independently_verified_current_manifest(self):
        self.feed.add(a5=True)
        self.check_manifest_pin("a5", joint=False)
        self.feed.add(2, a5=True)
        self.check_no_fallback()

    def test_joint_pin_covers_both_sites_through_archive_review(self):
        self.feed.joint()
        for site in ("a2", "a5"):
            with self.subTest(site=site):
                self.check_manifest_pin(site, joint=True)
        self.feed.joint(2)
        self.check_no_fallback()

    def untrusted_fetch(self, url, *, options=None, **kwargs):
        import ssl
        from urllib.error import URLError

        if not options:
            error = ssl.SSLCertVerificationError()
            error.verify_code = 19
            raise URLError(error)
        self.assertEqual(options["context"].verify_mode, ssl.CERT_NONE)
        return self.feed.get(url, **kwargs)

    def check_manifest_pin(self, site, *, joint):
        original = provider.resolve(DAY, site)["candidates"]["wheel"]
        proof = original["nightly"]
        expected = proof["assets"][provider.INDEX]["sha256"] if joint else original["lock"]
        wrong = original["lock"] if joint else "0" * 64
        pins = self.root / "nightly-pins.json"
        with patch.object(download, "fetch", side_effect=self.untrusted_fetch), \
                patch.object(contract, "CONFIG", self.root / "nightly-wheel.json"), \
                patch.dict(os.environ, UCM_CA_BUNDLE=""):
            pins.write_text(json.dumps({proof["tag"]: wrong}))
            with self.assertRaisesRegex(ValueError, "独立摘要"):
                provider.resolve(DAY, site)
            pins.write_text(json.dumps({proof["tag"]: expected}))
            report = provider.resolve(DAY, site)
            self.assertIs(report["downloadTlsVerified"], False)
            item = report["candidates"]["wheel"]
            out = self.root / site
            self.assertIs(releases.stage("wheel", item, out, SOURCE, ""), False)
            releases.verify_local("wheel", item, out)
            report["repositories"]["wheel"]["download"] = "verified"
            report.update(archiveVersion=3, artifactProvider="nightly", sources={"wheel": SOURCE},
                          artifactPolicies={"wheel": dict(source="nightly", version="latest")},
                          businessDate=DAY, started=1797868800, environment=site,
                          selection=dict(source="nightly", businessDate=DAY),
                          artifacts={"TC-02": "wheel"}, instances={"TC-02": {"artifact": "wheel"}},
                          cases={"TC-02": {}})
            self.assertIs(input_evidence.verify(report, "TC-02", "wheel"), item)
            with patch.object(contract, "CONFIG", self.root / "other" / "nightly-wheel.json"), \
                    self.assertRaisesRegex(ValueError, "信任记录"):
                input_evidence.verify(report, "TC-02", "wheel")

    def check_no_fallback(self):
        from urllib.error import URLError

        with patch.object(download, "fetch", side_effect=self.untrusted_fetch), \
                patch.object(contract, "CONFIG", self.root / "nightly-wheel.json"), \
                patch.dict(os.environ, UCM_CA_BUNDLE=""):
            with self.assertRaisesRegex(ValueError, "不会退回"):
                provider.resolve(DAY, "a5")
            with patch.dict(os.environ, UCM_CA_BUNDLE="explicit.pem"), self.assertRaises(URLError):
                provider.resolve(DAY, "a5")

    @unittest.skipUnless(sys.platform == "linux", "host cache requires flock")
    def test_joint_stage_certificate_exception_bypasses_shared_cache(self):
        self.feed.joint()
        item = self.choose()
        proof = item["nightly"]
        (self.root / "nightly-pins.json").write_text(json.dumps({proof["tag"]: proof["assets"][provider.INDEX]["sha256"]}))
        root, repo, out = self.root / "cache", {}, self.root / "result"
        root.mkdir(mode=0o700)
        with patch.object(download, "fetch", side_effect=self.untrusted_fetch), \
                patch.object(contract, "CONFIG", self.root / "nightly-wheel.json"), \
                patch.dict(os.environ, UCM_CA_BUNDLE=""):
            self.assertIs(artifact_cache.materialize("wheel", item, out, SOURCE, "", "nightly", root, repo), False)
        releases.verify_local("wheel", item, out)
        self.assertEqual(repo["cache"], "bypass")
        self.assertFalse((root / "wheels" / repo["cacheKey"]).exists())

    def test_local_midnight_and_version_boundaries(self):
        self.assertEqual(contract.business_date(1797868799), "20261221")
        self.assertEqual(contract.business_date(1797868800), DAY)
        for n in [1, 2, 10, 999]:
            tag, version = contract.identity(DAY, n)
            self.assertEqual(version, f"0.1.0.dev20261222{n:03d}+develop")
            self.assertEqual(tag, "kvclient-nightly/develop-20261222" + ("" if n == 1 else f"-{n}"))
        for n in [0, True, -1, "1", 1000]:
            with self.assertRaises(ValueError):
                contract.identity(DAY, n)

    def test_selects_latest_by_number_not_order_and_rechecks_staged_bytes(self):
        self.feed.add(10)
        self.feed.rows[:0] = [dict(tag_name=f"other-{n}") for n in range(110)]
        self.feed.add(2)
        self.feed.add(11)["draft"] = True
        self.feed.add(1)
        item = self.choose()
        self.assertEqual(item["nightly"]["sequence"], 10)
        self.assertFalse(any(url.endswith(".whl") for url in self.feed.calls))
        self.feed.add(15)
        host, docker = self.root / "host", self.root / "container"
        docker.mkdir()
        releases.stage("wheel", item, host, SOURCE, "")
        self.assertEqual(len([u for u in self.feed.calls if u.endswith(".whl")]), 1)
        download.download(item["base"], docker, staged=host, lock=item["lock"], expected_source=SOURCE)
        releases.verify_local("wheel", item, docker)
        self.assertEqual((docker / "dist" / item["filename"]).read_bytes(),
                         (host / "dist" / item["filename"]).read_bytes())
        self.assertEqual(len([u for u in self.feed.calls if u.endswith(".whl")]), 1)
        (docker / "SHA256SUMS").write_bytes(b"invalid")
        with self.assertRaises(ValueError):
            releases.verify_local("wheel", item, docker)
        (host / "dist" / item["filename"]).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            download.download(item["base"], docker, staged=host, lock=item["lock"], expected_source=SOURCE)

    def test_drafts_can_lack_tags_but_invalid_public_data_stops_selection(self):
        self.feed.add()
        self.feed.rows.append(dict(draft=True, tag_name=None))
        self.assertEqual(self.choose()["nightly"]["sequence"], 1)
        for bad in (None, ["tag"], {}, dict(draft=False, tag_name=None), self.feed.rows[0]):
            self.feed.rows.append(bad)
            with self.subTest(bad=type(bad)), self.assertRaises(ValueError):
                self.choose()
            self.feed.rows.pop()

    def test_reject_modified_asset_and_publication_evidence(self):
        self.feed.add()
        item = self.choose()
        host = self.root / "host"
        releases.stage("wheel", item, host, SOURCE, "")
        for key in ("release_id", "sequence", "run_id", "run_attempt", "published_attempt"):
            changed = deepcopy(item)
            changed["nightly"][key] = True
            with self.subTest(key=key), self.assertRaises(ValueError):
                releases.verify_local("wheel", changed, host)
        for name in item["nightly"]["assets"]:
            for key, value in (("id", 0), ("size", 1), ("sha256", "f" * 64), ("url", None)):
                changed = deepcopy(item)
                changed["nightly"]["assets"][name][key] = value
                with self.subTest(name=name, key=key), self.assertRaises(ValueError):
                    releases.verify_local("wheel", changed, host)
        changed = deepcopy(item)
        changed["nightly"]["assets"]["SHA256SUMS"]["id"] = item["nightly"]["assets"][item["filename"]]["id"]
        with self.assertRaises(ValueError):
            releases.verify_local("wheel", changed, host)

    def test_last_published_cannot_hide_a_newer_failed_cancelled_or_unknown_run(self):
        self.feed.add()
        original = self.feed.inventory(None, chip="A2", day=DAY)
        failed = dict(chip="A2", business_date=DAY, run_id=3102, phase="build",
                      url=f"https://github.com/{OWNER}/actions/runs/3102", sequence=2)
        for status in ("failed", "cancelled", "unknown"):
            self.feed.status.side_effect = None
            state = dict(original, status=status, latest_build=dict(failed, status=status),
                         complete=status != "unknown", reason="test")
            self.feed.status.return_value = state
            with self.subTest(status=status), patch.object(provider.time, "sleep") as sleep, \
                    patch.object(provider.nightly_dispatch, "request") as request, \
                    self.assertRaises(provider.InventoryError) as fault:
                provider.select(1797868800, "a2", env=ENV, wait=300)
            self.assertNotIsInstance(fault.exception, provider.NotReady)
            self.assertEqual(fault.exception.snapshot["latest_build"]["run_id"], 3102)
            self.assertEqual(fault.exception.snapshot["latest_published"]["sequence"], 1)
            sleep.assert_not_called()
            request.assert_not_called()
        self.assertEqual(self.feed.calls, [])

    def test_dispatch_requires_positive_empty_inventory_even_with_credentials(self):
        auth = {**ENV, nightly_github.DISPATCH: "1", nightly_github.USER: "operator",
                nightly_github.TOKEN_FILE: str(self.root / "secret")}
        empty = self.feed.inventory(None, chip="A2", day=DAY)
        self.feed.add()
        published = self.feed.inventory(None, chip="A2", day=DAY)
        self.feed.status.side_effect = None
        for state in (empty, dict(empty, complete=False), dict(empty, status="unknown"),
                      dict(empty, chip="A5"), dict(empty, business_date="20261221"),
                      dict(empty, latest_build=published["latest_build"]),
                      dict(published, latest_build=None), dict(published, latest_published=None),
                      dict(published, status="failed"), dict(published, status="cancelled")):
            self.feed.status.return_value = state
            with self.subTest(state=state), patch.object(nightly_github, "service_token", return_value="test"), \
                    patch.object(nightly_github, "metadata_reader", return_value=self.feed.get), \
                    patch.object(provider.nightly_dispatch, "request") as request, \
                    patch.object(provider.time, "sleep") as sleep, self.assertRaises(ValueError):
                provider.select(1797868800, "a2", wait=600, env=auth, dispatch_receipt=self.root / "receipt")
            request.assert_not_called()
            sleep.assert_not_called()

    def test_authenticated_timer_submits_only_from_ready_then_waits_for_matching_publication(self):
        auth = {**ENV, nightly_github.DISPATCH: "1", nightly_github.USER: "operator",
                nightly_github.TOKEN_FILE: str(self.root / "secret")}
        for environment in ("a2", "a5"):
            chip = environment.upper()
            other = environment == "a2"
            self.feed.rows.clear()
            self.feed.add(9, a5=other)
            self.feed.add(3, day="20261221", a5=not other)
            polls = []

            def lookup(*args, **kwargs):
                polls.append((kwargs["chip"], kwargs["day"]))
                if len(polls) == 3:
                    self.feed.add(a5=not other)
                snap = self.feed.inventory(*args, **kwargs)
                if len(polls) == 2:
                    snap.update(status="in_progress", latest_build=dict(chip=chip, business_date=DAY,
                                phase="build", status="in_progress", run_id=3101))
                return snap

            self.feed.status.side_effect = lookup
            with self.subTest(chip=chip), patch.object(nightly_github, "service_token", return_value="test"), \
                    patch.object(nightly_github, "metadata_reader", return_value=self.feed.get), \
                    patch.object(provider.nightly_dispatch, "request", return_value="unconfirmed") as request, \
                    patch.object(provider.time, "sleep") as sleep:
                selection = provider.select(1797868800, environment, wait=900, env=auth,
                                            dispatch_receipt=self.root / "receipt")
            self.assertEqual(polls, [(chip, DAY)]*3)
            request.assert_called_once()
            self.assertEqual(request.call_args.kwargs["chip"], chip)
            self.assertEqual(request.call_args.args[2], DAY)
            self.assertEqual(sleep.call_count, 2)
            self.assertEqual(selection["candidates"]["wheel"]["nightly"]["publication"]["chip"], chip)

    def test_manifest_binding_and_legacy_archive_survive_publish_retry(self):
        self.feed.add()
        self.feed.run["run_attempt"] = 2
        state = self.feed.inventory(None, chip="A2", day=DAY)
        record = dict(state["latest_published"], evidence_level="manifest")
        self.feed.status.side_effect = None
        self.feed.status.return_value = dict(state, latest_build=record, latest_published=record)
        item = self.choose()
        proof = item["nightly"]
        self.assertEqual((proof["run_attempt"], proof["published_attempt"]), (1, 2))
        output = self.root / "staged"
        releases.stage("wheel", item, output, SOURCE, "")
        old = deepcopy(item)
        del old["nightly"]["publication"]
        releases.verify_local("wheel", old, output)
        for k, v in [("run_id", 3105), ("manifest_sha256", "1"*64), ("wheel_sha256", "2"*64),
                     ("chip", "A5"), ("business_date", "20261221"), ("source_sha", BUILD),
                     ("workflow_sha", SOURCE), ("release_id", 999), ("artifact_id", True),
                     ("attempt", 1), ("run_attempt", 2), ("published_attempt", 1),
                     ("sequence", True), ("evidence_level", "invalid")]:
            changed = dict(record, **{k: v})
            self.feed.status.return_value = dict(state, latest_build=changed, latest_published=changed)
            with self.subTest(field=k), self.assertRaises(ValueError):
                self.choose()
            tampered = deepcopy(item)
            tampered["nightly"]["publication"] = changed
            with self.assertRaises(ValueError):
                releases.verify_local("wheel", tampered, output)

    def test_absence_never_falls_back_to_yesterday_or_rc(self):
        self.feed.add(day="20261221")
        self.feed.rows.append(dict(tag_name="kvclient-ascend-0.1.0rc16"))
        with self.assertRaises(provider.NotReady):
            self.choose()

    def test_post_installation_requires_matching_module_libraries_and_archived_evidence(self):
        self.feed.add()
        item = self.choose()
        output = self.root / "out"
        releases.stage("wheel", item, output, SOURCE, "")
        target = output / "runtime"
        target.mkdir()
        data = json.loads((output / "wheel-result.json").read_bytes())
        with ZipFile(output / "dist" / item["filename"]) as package:
            package.extractall(target)
        dist = Distribution.at(next(target.glob("*.dist-info")))
        module = target / "ucm/__init__.py"
        other = self.root / "other.py"
        other.write_bytes(b"")
        lib = target / "ucm/store/asu/libasustore.so"
        original = lib.read_bytes()
        with patch("importlib.metadata.distribution", return_value=dist):
            with self.assertRaises(ValueError):
                contract.install_evidence(output, data, other)
            lib.write_bytes(b"old")
            with self.assertRaises(ValueError):
                contract.install_evidence(output, data, module)
            lib.write_bytes(original)
            with self.assertRaises(ValueError):
                releases.verify_local("wheel", item, output, installed=True)
            contract.install_evidence(output, data, module)
        releases.verify_local("wheel", item, output, installed=True)
        (target / "nightly-install.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            releases.verify_local("wheel", item, output, installed=True)

    def test_unfinished_publication_is_only_retryable_state(self):
        self.feed.add()
        self.feed.run.update(status="in_progress", conclusion=None)
        with self.assertRaises(provider.NotReady):
            self.choose()
        self.feed.run.update(run_attempt=2, status="completed", conclusion="success", event="workflow_dispatch",
                             created_at="2026-12-21T18:00:00Z")
        self.assertEqual(self.choose()["nightly"]["published_attempt"], 2)
        self.feed.run.update(conclusion="failure")
        with self.assertRaisesRegex(ValueError, "未通过"):
            self.choose()

    def test_retry_is_bounded_and_pins_the_original_business_date(self):
        with patch.object(provider, "resolve", side_effect=[provider.NotReady(), {"ready": 1}]) as lookup, \
             patch.object(provider.time, "sleep") as sleep:
            self.assertEqual(provider.select(1797868800, "a2", wait=520), {"ready": 1})
            sleep.assert_called_once_with(300)
            self.assertEqual([call.args for call in lookup.call_args_list], [(DAY, "a2")]*2)
        with patch.object(provider.time, "monotonic", side_effect=[0, 0, 20]), \
                patch.object(provider.time, "sleep") as sleep, self.assertRaises(provider.NotReady):
            provider.select(1797868800, "a2", wait=20)
        sleep.assert_called_once_with(20)

    def test_a5_timer_waits_through_0622_build_and_late_publish(self):
        site = nightly.plans.load(ROOT / "config/a5-ucm-site.json")
        start = 1798138800  # 2026-12-25 03:00 Asia/Shanghai
        self.assertEqual(contract.business_date(start), "20261225")
        elapsed = 0
        attempts = []

        def tick(seconds):
            nonlocal elapsed
            elapsed += seconds

        def lookup(day, environment):
            attempts.append((day, environment))
            if elapsed < 3 * 3600 + 31 * 60 + 59:
                raise provider.NotReady("尚未发布")
            return {"repositories": {"wheel": {"status": "ready"}}}

        with patch.object(provider, "resolve", side_effect=lookup), patch.object(provider.time, "sleep", tick), \
                patch.object(provider.time, "monotonic", lambda: elapsed), redirect_stdout(io.StringIO()):
            data = nightly.candidate_inputs.select(Selection(), {"wheel"}, ENV, self.root,
                                                    site, False, {}, started=start, timed=True)
        self.assertEqual(data["repositories"]["wheel"]["status"], "ready")
        self.assertEqual(elapsed, 3 * 3600 + 40 * 60)
        self.assertEqual(attempts, [("20261225", "a5")] * 23)

    def test_only_timer_recovers_temporary_query_failures_and_stops_on_integrity_error(self):
        with patch.object(provider, "resolve", side_effect=[
                HTTPError(API, 502, "gateway", {}, None), TimeoutError(), ValueError("摘要不符")]), \
                patch.object(provider.time, "sleep") as sleep, self.assertRaisesRegex(ValueError, "摘要"):
            provider.select(1798138800, "a5", wait=18000, interval=600, env=ENV)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [600, 600])
        for error, wait in ((HTTPError(API, 503, "unavailable", {}, None), 0),
                            (HTTPError(API, 401, "denied", {}, None), 18000),
                            (HTTPError(API, 404, "missing", {}, None), 18000),
                            (HTTPError(API, 503, "later", {"Retry-After": "900"}, None), 600),
                            (OSError("local error"), 18000)):
            with patch.object(provider, "resolve", side_effect=error), \
                    patch.object(provider.time, "sleep") as sleep, self.assertRaises(type(error)):
                provider.select(1798138800, "a5", wait=wait, env=ENV)
            sleep.assert_not_called()

    def test_timer_uses_server_clock_for_quota_and_keeps_a_single_business_date(self):
        headers = {"Date": "Fri, 25 Dec 2026 02:00:00 GMT", "X-RateLimit-Remaining": "0",
                   "X-RateLimit-Reset": "1798164600"}
        limited = HTTPError(API, 403, "quota", headers, None)
        env = dict(ENV, UCM_DAILY_GITHUB_USER="operator", UCM_DAILY_GITHUB_TOKEN_FILE="/unused")
        with patch.object(provider.time, "sleep") as sleep, \
                patch.object(provider.time, "time", return_value=1798164000 + 28800), \
                patch.object(nightly_github, "service_reader", side_effect=[limited, self.feed.get]) as read, \
                patch.object(provider, "resolve", side_effect=[provider.NotReady(), {"ready": True}]) as lookup:
            result = provider.select(1798164000, "a5", env=env, wait=18000, interval=600)
            self.assertTrue(result["ready"])
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [601, 600])
            self.assertEqual(read.call_count, 2)
            self.assertEqual(lookup.call_count, 2)
            for call in lookup.call_args_list:
                self.assertEqual(call.args, ("20261225", "a5"))
                self.assertEqual(call.kwargs["metadata"], self.feed.get)

    def test_permission_denials_and_untrusted_responses_do_not_cause_long_waits(self):
        for url, code, headers, wait, error in [
                (API, 403, {}, 3000, HTTPError),
                (API, 403, {"X-RateLimit-Remaining": "0"}, 3000, ValueError),
                (API, 403, {"Retry-After": "600"}, 500, ValueError),
                (API, 429, {"Retry-After": "12"}, 0, ValueError),
                ("https://other.example/", 403, {"Retry-After": "600"}, 3000, HTTPError)]:
            with self.subTest(url=url, code=code, wait=wait), patch.object(provider.time, "sleep") as sleep, \
                    patch.object(provider, "resolve", side_effect=HTTPError(url, code, "failure", headers, None)):
                with self.assertRaises(error):
                    provider.select(1797868800, "a2", env=ENV, wait=wait)
                sleep.assert_not_called()

    def test_host_login_only_for_metadata_and_never_in_job_or_report(self):
        self.feed.add(a5=True)
        env = dict(ENV, UCM_DAILY_GITHUB_USER="operator", UCM_DAILY_GITHUB_TOKEN_FILE="/host-only")
        with patch.object(nightly_github, "service_reader", return_value=self.feed.get) as reader:
            selected = nightly.candidate_inputs.select(Selection(), {"wheel"}, env, self.root,
                                                        dict(environment="a5"), False, {},
                                                        started=1797868800, timed=True)
            reader.assert_called_once_with(env, OWNER)
        self.assertEqual(selected["candidates"]["wheel"]["nightly"]["environment"], "a5")
        for key in (nightly_github.USER, nightly_github.TOKEN_FILE):
            self.assertNotIn(env[key], json.dumps(selected))
            self.assertNotIn(key, nightly.batch_cases.child_environment(env))

    def test_site_download_check_routes_only_metadata_to_the_site_reader(self):
        self.feed.add(a5=True, day=contract.business_date(time.time()))
        env = dict(ENV, UCM_DAILY_GITHUB_USER="operator", UCM_DAILY_GITHUB_TOKEN_FILE="/host-only")
        with patch.dict(os.environ, env, clear=True), patch.object(nightly_github, "service_reader") as reader:
            calls = []

            def metadata(url, *, limit):
                calls.append(url)
                return self.feed.get(url, limit=limit)

            reader.return_value = metadata
            provider.verify_public("a5")
            self.assertEqual(len(calls), 3)
            self.assertTrue(all(url.startswith(API + "/") for url in calls))
            self.assertEqual(sum(url.endswith(".whl") for url in self.feed.calls), 1)
            os.environ["UCM_DAILY_INSECURE_DOWNLOADS"] = "1"
            with self.assertRaisesRegex(ValueError, "可信 HTTPS"):
                provider.verify_public("a5")
            reader.assert_called_once()

    def test_invalid_newest_never_selects_earlier_package(self):
        self.feed.add()
        for edit in [lambda r: r["assets"].pop(),
                     lambda r: r.update(prerelease=False),
                     lambda r: r.update(target_commitish="develop"),
                     lambda r: r["assets"][0].update(browser_download_url="https://example.org/other"),
                     lambda r: r["assets"][1].update(digest="sha256:" + "0"*64),
                     lambda r: r["assets"][2].update(state="new"),
                     lambda r: r["assets"][0].update(id=r["assets"][1]["id"]),
                     lambda r: r["assets"][1].update(size=2**32),
                     lambda r: r["assets"][0].update(browser_download_url=None),
                     lambda r: r["assets"][0].update(digest=12),
                     lambda r: r.update(assets=[None]),
                     lambda r: r.update(assets=None),
                     lambda r: r.update(tag_name=r["tag_name"] + "-0"),
                     lambda r: self.feed.ref["object"].update(sha=SOURCE),
                     lambda r: self.feed.run.update(path=".github/workflows/release-nightly.yml"),
                     lambda r: self.feed.run.update(head_branch="feature"),
                     lambda r: self.feed.run.update(created_at="2026-12-21T12:00:00Z"),
                     lambda r: self.feed.run.update(created_at=None),
                     lambda r: self.feed.run.update(event="pull_request"),
                     lambda r: self.feed.run["head_repository"].update(full_name="other/repo")]:
            with self.subTest(edit=edit):
                edit(self.feed.add(2))
                with self.assertRaises(ValueError):
                    self.choose()
                self.feed.rows.pop()

    def test_manifest_rejects_wrong_source_target_and_unvalidated_claims(self):
        for k, v in dict(run_attempt=True, schema_version=2.0, distribution="uc-manager", build_type="pr",
                         source_branch="feature", source_repository=OWNER, python_abi="cp311", chip="A5",
                         backend="ASU", providers=dict(compiled=["FAKE"], validated=["FAKE"]),
                         version="0.1.0rc13", source_sha="abcd", workflow_repository="other/repo",
                         builder_digest="sha256:" + "a"*64, runtime_digest="", cann="9.0.0").items():
            with self.subTest(field=k):
                self.feed.add(change=lambda d: d.update({k: v}))
                with self.assertRaises(ValueError):
                    self.choose()
                self.feed.rows.clear()
        with self.assertRaises(ValueError):
            contract.decode(b'{"a": 1, "a": 2}')

    def test_rejects_malformed_wheel_before_installation(self):
        for edit in [lambda files, root: files.pop("ucm/store/asu/libkv_client.so"),
                     lambda files, root: files.update({"ucm/store/asu/libasustore.so": b"x"}),
                     lambda files, root: files.update({"ucm/../other": b""}),
                     lambda files, root: files.update({"ucm/libhccp_kv_over_roce.so": b""}),
                     lambda files, root: files.update({root + "METADATA": b"Name: uc-manager\n"}),
                     lambda files, root: files.update({root + "WHEEL": b"Tag: cp311\n"}),
                     lambda files, root: files.update({root + "RECORD": b"bad"}),
                     lambda files, root: files.update({"ucm/__init__.py": b"changed"})]:
            with self.subTest(edit=edit), TemporaryDirectory() as temp:
                self.feed.add(edit=edit)
                item = self.choose()
                with self.assertRaises(ValueError):
                    releases.stage("wheel", item, Path(temp) / "out", SOURCE, "")
                self.feed.rows.clear()

    def test_staged_candidate_fails_on_manifest_drift_or_wrong_source(self):
        row = self.feed.add()
        item = self.choose()
        for changed in (dict(workflow_sha=SOURCE), dict(run_attempt=2), dict(environment="a5")):
            wrong = deepcopy(item)
            wrong["nightly"].update(changed)
            with TemporaryDirectory() as temp, self.assertRaises(ValueError):
                releases.stage("wheel", wrong, Path(temp) / "out", SOURCE, "")
        self.feed.replies[row["assets"][0]["browser_download_url"]] += b" "
        with self.assertRaises(ValueError):
            releases.stage("wheel", item, self.root / "out", SOURCE, "")
        with self.assertRaises(ValueError):
            releases.stage("wheel", item, self.root / "moved", BUILD, "")

    def test_no_credentials_build_publish_or_unsafe_tls(self):
        provider.check_policy(ENV, "a2")
        for key in ["UCM_DAILY_REPLAY_WHEEL", "UCM_CANDIDATE_MIRROR", "UCM_DAILY_WHEEL_MANIFEST_SHA256",
                    "UCM_RC_PUBLISH", "UCM_AUTO_BUILD", "UCM_DAILY_INSECURE_DOWNLOADS", "GIT_SSL_NO_VERIFY",
                    "HARNESS_ALLOW_INSECURE_TLS"]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                provider.check_policy(dict(ENV, **{key: "1"}), "a2")
        with self.assertRaises(ValueError):
            provider.check_policy(ENV, "a3")
        with self.assertRaises(ValueError):
            Selection().site_selection(dict(ENV, UCM_DAILY_REPLAY_WHEEL="0.1.0rc13"))
        self.assertEqual(self.feed.calls, [])

    def site(self, mode="script", environment="a2"):
        path = self.root / "nightly.json"
        cfg = json.loads((ROOT / "config/single-image-site.json").read_bytes())
        cfg.update(images={"minimax": "sha256:" + "1"*64}, mode=mode, environment=environment,
                   resources={"exclusive": True})
        path.write_text(json.dumps(cfg))
        return path

    def test_plan_does_not_contact_github(self):
        for mode, environment in (("script", "a2"), ("dsh", "a2"), ("script", "a5"), ("dsh", "a5")):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(nightly.preview(self.site(mode, environment), env=ENV), 0)
            report = json.loads(out.getvalue())
            self.assertEqual(report["environment"], environment)
            self.assertEqual(report["selection"]["source"], "nightly")
            self.assertEqual(report["enabledCases"], ["TC-02"])
            self.assertEqual(report["mode"], mode)
        self.assertEqual(self.feed.calls, [])

    def test_isolated_wheel_trial_uses_fresh_https_date(self):
        def request(req, **kwargs):
            self.assertEqual(req.get_header("Cache-control"), "no-cache")
            self.assertTrue(req.full_url.startswith("https://api.github.com/rate_limit?trial="))
            reply = io.BytesIO()
            reply.url = req.full_url
            reply.status = 200
            reply.headers = headers
            return reply

        headers = {"Date": "Thu, 24 Dec 2026 09:00:00 GMT"}
        with patch.object(provider, "urlopen", side_effect=request), \
                patch.object(provider.ssl, "create_default_context") as tls:
            epoch = provider.trial_timestamp({"UCM_CA_BUNDLE": "/site.pem"})
            tls.assert_called_once_with(cafile="/site.pem")
            self.assertEqual(contract.business_date(epoch), "20261224")
            self.assertEqual(contract.business_date(epoch + 28800), "20261225")
            for headers in ({"Date": "stale"}, {"Date": "Thu, 24 Dec 2026 09:00:00 GMT", "Age": "300"}, {}):
                with self.assertRaisesRegex(ValueError, "取包日期"):
                    provider.trial_timestamp({})

    def test_trial_clock_does_not_change_host_or_scheduled_selection(self):
        epoch = 1798102800
        host_time = epoch + 28800
        self.assertNotEqual(contract.business_date(host_time), contract.business_date(epoch))
        trial = Selection(cases=("TC-02",), shared=True)
        with patch.object(nightly.time, "time", return_value=host_time), \
                patch.object(nightly.preflight, "inspect", return_value={}), \
                patch.object(nightly.trial_budget, "allocate", side_effect=lambda row, env: row), \
                patch.object(provider, "trial_timestamp", return_value=epoch) as sample, \
                patch.object(provider, "select", side_effect=ValueError("stop before download")) as select:
            config = self.site(environment="a5")
            self.assertEqual(nightly.batch(config, self.root, ENV, options=trial, trial_github_clock=True), 2)
            report = json.loads((self.root / "summary.json").read_bytes())
            self.assertEqual(report["started"], host_time)
            self.assertEqual(report["selectionClock"], {"source": "github", "epoch": epoch})
            self.assertEqual(report["selection"]["businessDate"], contract.business_date(epoch))
            self.assertEqual(select.call_args.args, (epoch, "a5"))
            invalid, scheduled = self.root / "invalid", self.root / "scheduled"
            invalid.mkdir()
            scheduled.mkdir()
            self.assertEqual(nightly.batch(config, invalid, ENV, trial_github_clock=True), 2)
            self.assertIn("共享单用例", json.loads((invalid / "summary.json").read_bytes())["error"])
            select.reset_mock()
            self.assertEqual(nightly.batch(config, scheduled, ENV), 2)
            sample.assert_called_once()
            select.assert_called_once()
            self.assertEqual(select.call_args.args, (host_time, "a5"))
            self.assertNotIn("selectionClock", json.loads((scheduled / "summary.json").read_bytes()))

    def test_batch_passes_frozen_input_to_tc02_without_dispatch_or_promotion(self):
        self.check_frozen_input("a2")

    def test_minimax_a5_consumes_only_a5_even_with_higher_a2_sequence(self):
        self.feed.add(7, day=contract.business_date(time.time()))
        self.check_frozen_input("a5")

    def check_frozen_input(self, environment):
        self.feed.add(day=contract.business_date(time.time()), a5=environment == "a5")
        observed = []

        def execute(name, row, cmd, env, folder, entry, check, catalog):
            output = folder / "case-files"
            output.mkdir()
            item = row["candidate"]
            download.download(env[contract.WHEEL.base], output, lock=row["manifest_lock"],
                              expected_source=env["UCM_DAILY_SDK_SHA"], staged=env["UCM_STAGED_CANDIDATE"])
            releases.verify_local("wheel", item, output)
            observed.append((name, check, provider.CHANNEL in env))
            entry["status"] = "passed"
            return 0

        with patch.object(nightly.preflight, "inspect", return_value={"model": "MiniMax-M2.7"}), \
                patch.object(nightly.delivery, "resolve") as legacy, \
                patch.object(nightly, "execute", side_effect=execute), \
                patch.object(nightly.batch_cases, "complete", return_value=0):
            code = nightly.batch(self.site(environment=environment), self.root, dict(ENV))
        report = json.loads((self.root / "summary.json").read_bytes())
        self.assertEqual(code, 0, (report.get("error"), report.get("cases"), report.get("repositories")))
        self.assertEqual(observed, [("TC-02", False, False)])
        legacy.assert_not_called()
        self.assertEqual(report["artifactProvider"], "nightly")
        self.assertEqual(report["rc"]["status"], "not-applicable")
        self.assertTrue(report["downloadTlsVerified"])
        self.assertEqual(report["candidates"]["wheel"]["nightly"]["run_id"], 3101)
        self.assertEqual(report["candidates"]["wheel"]["nightly"]["environment"], environment)
        self.assertEqual(nightly.execution_archive.verify(self.root, report), "verified")
        self.assertFalse(list(self.root.glob("inputs.*")))

    def test_missing_release_stops_before_docker_and_build(self):
        with patch.object(nightly.preflight, "inspect", return_value={}), \
                patch.object(nightly.delivery, "resolve") as legacy, patch.object(nightly, "execute") as execute:
            rc = nightly.batch(self.site(), self.root, dict(ENV))
        data = json.loads((self.root / "summary.json").read_bytes())
        self.assertEqual(rc, 2)
        self.assertEqual(data["status"], "incomplete")
        self.assertEqual(data["phase"], "release-selection")
        self.assertEqual(data["caseStatus"], "incomplete")
        self.assertEqual(data["repositories"]["wheel"]["nightly"]["status"], "ready")
        self.assertIn("暂无公开", data["error"])
        legacy.assert_not_called()
        execute.assert_not_called()

    def test_verify_only_executes_real_staging_but_never_starts_docker(self):
        self.feed.add(day=contract.business_date(time.time()))
        with patch.object(nightly.subprocess, "run") as subprocess:
            provider.verify_public()
        subprocess.assert_not_called()
        self.assertEqual(len([u for u in self.feed.calls if u.endswith(".whl")]), 1)

    def test_local_login_only_reads_metadata_and_keeps_all_asset_downloads_anonymous(self):
        self.feed.add(2, day=contract.business_date(time.time()))
        metadata = []

        def get(url, *, limit):
            metadata.append(url)
            return self.feed.get(url, limit=limit)

        with patch("nightly_github.metadata_reader", return_value=get) as reader:
            provider.verify_public(github_user="operator")
        reader.assert_called_once_with("operator", OWNER)
        self.assertEqual(len(metadata), 3)
        self.assertTrue(all(url.startswith(API + "/") for url in metadata))
        self.assertEqual([url for url in self.feed.calls if url.startswith(API)], metadata)
        self.assertEqual(len([url for url in self.feed.calls if url.endswith(".whl")]), 1)
        with patch("nightly_github.metadata_reader", side_effect=ValueError("wrong login")):
            self.feed.calls.clear()
            with self.assertRaisesRegex(ValueError, "wrong login"):
                provider.verify_public(github_user="other")
            self.assertEqual(self.feed.calls, [])

    def test_only_timer_waits_for_publication(self):
        for timed, check, wait in ((True, False, 700), (False, False, 0), (True, True, 0)):
            with patch.object(provider, "select", return_value={"repositories": {}}) as query:
                nightly.candidate_inputs.select(Selection(), {"wheel"}, ENV, self.root,
                                                dict(environment="a2", build_wait_seconds=700), check, {},
                                                started=1797868800, timed=timed)
            query.assert_called_once_with(1797868800, "a2", wait=wait, interval=300, env=ENV)
        with patch.object(provider, "select", return_value={"repositories": {}}) as query:
            nightly.candidate_inputs.select(Selection(), {"wheel"}, ENV, self.root,
                                            dict(environment="a2", build_poll_seconds=600), False, {},
                                            started=1797868800, timed=True)
            query.assert_called_once_with(1797868800, "a2", wait=3000, interval=600, env=ENV)
