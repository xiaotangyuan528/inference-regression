"""Rules shared by the trusted host selection and the staged Docker download."""
from datetime import datetime, timezone, timedelta
from email.parser import BytesParser
from functools import lru_cache
from pathlib import Path, PurePosixPath
import base64
import csv
import hashlib
import io
import json
import re
import stat
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile

import artifact_sources
import artifact_specs
import plans

CHINA = timezone(timedelta(hours=8))
CONFIG = plans.ROOT / "config/nightly-wheel.json"
WHEEL = artifact_specs.WHEEL
LIBRARIES = ("libkv_client.so", "libkv_transport.so", "libkv_metrics.so",
             "libasustore.so", "libkv_metrics_ucm_adapter.so")
SUMS = "SHA256SUMS"
HEX = r"[a-f0-9]{64}"


def require(ok, reason):
    if not ok:
        raise ValueError("KV Client Nightly · " + reason)


def unique(entries):
    obj = {}
    for key, value in entries:
        require(key not in obj, "JSON 重复字段")
        obj[key] = value
    return obj


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique)


@lru_cache(maxsize=1)
def policy():
    cfg = plans.read(CONFIG)
    plans.keys(cfg, {"tag_prefix", "workflow_file", "workflow_branch", "base_version",
                     "distribution", "targets", "joint"}, CONFIG)
    require(re.fullmatch(r"[a-zA-Z0-9_-]+", cfg["tag_prefix"]) and
            re.fullmatch(r"\.github/workflows/[a-zA-Z0-9_-]+\.ya?ml", cfg["workflow_file"]) and
            re.fullmatch(r"[a-zA-Z0-9_-]+", cfg["workflow_branch"]) and
            re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", cfg["base_version"]) and
            cfg["distribution"].replace("-", "_") == WHEEL.filename.split("-")[0] and
            isinstance(cfg["targets"], dict) and cfg["targets"], str(CONFIG))
    return cfg


def target(environment):
    profile = policy()["targets"].get(environment)
    require(isinstance(profile, dict), f"未配置 {environment} 目标，检查 {CONFIG}")
    fields = {"chip", "cann", "builder_digest", "runtime_digest"}
    if "variant" in profile:
        fields.update(("variant", "ucm_register_pin", "kv_client_register_pin"))
        require(re.fullmatch(r"[a-z][a-z0-9]*", profile["variant"])
                and all(type(profile.get(field)) is bool for field in ("ucm_register_pin", "kv_client_register_pin")),
                f"检查 {CONFIG} 中的构建变体和注册开关")
    require(set(profile) == fields and
            all(re.fullmatch("sha256:" + HEX, profile[k]) for k in ("builder_digest", "runtime_digest"))
            and re.fullmatch(r"[A-Z][0-9]+", profile["chip"])
            and re.fullmatch(r"\d+\.\d+\.\d+", profile["cann"]), str(CONFIG))
    return profile


def repository():
    return artifact_sources.SOURCES["owner"] + "/" + artifact_sources.spec("wheel")["repository"]


def business_date(timestamp):
    return datetime.fromtimestamp(timestamp, CHINA).strftime("%Y%m%d")


def prefix(day, environment="a2", *, joint=False):
    if joint:
        return f"{policy()['tag_prefix']}/daily-{artifact_sources.BRANCH}-{day}"
    variant = target(environment).get("variant")
    label = variant + "-" if variant else ""
    return f"{policy()['tag_prefix']}/{label}{artifact_sources.BRANCH}-{day}"


def identity(day, sequence, environment="a2", *, joint=False):
    require(isinstance(day, str) and re.fullmatch("[0-9]{8}", day), "业务日期格式不符")
    datetime.strptime(day, "%Y%m%d")
    require(type(sequence) is int and 1 <= sequence <= 999, "当日序号必须在 1 到 999 之间")
    tag = prefix(day, environment, joint=joint) + (f"-{sequence}" if sequence != 1 else "")
    version = f"{policy()['base_version']}.dev{day}{sequence:03d}+{artifact_sources.BRANCH}"
    if not joint and (variant := target(environment).get("variant")):
        version += "." + variant
    return tag, version


def is_joint(tag):
    return isinstance(tag, str) and tag.startswith(prefix("", joint=True))


def joint_target(environment, version, *, workflow_sha=None):
    site = policy()["joint"].get(environment)
    fields = {"image", "runtime", "kv_client_register_pin"}
    require(isinstance(site, dict) and set(site) in (fields, fields | {"kv_client_register_pin_by_workflow"})
            and re.fullmatch("sha256:" + HEX, site["image"])
            and type(site["kv_client_register_pin"]) is bool, "未配置联合包目标或镜像")
    # Historical releases retain their build policy even when reviewed after a cutover.
    overrides = site.get("kv_client_register_pin_by_workflow", {})
    require(isinstance(overrides, dict) and all(isinstance(sha, str) and re.fullmatch("[0-9a-f]{40}", sha)
                                               and type(flag) is bool for sha, flag in overrides.items()),
            "联合包 PIN 策略需要完整工作流提交号和布尔值")
    chip = target(environment)["chip"].lower()
    distribution = policy()["distribution"] + "-cann-" + chip
    platform = "manylinux_2_34_aarch64"
    return dict(target=chip + "-arm64-cp312", architecture="arm64", distribution=distribution,
                runtime=site["runtime"], platform=platform, ucm_register_pin=True,
                kv_client_register_pin=overrides.get(workflow_sha, site["kv_client_register_pin"]),
                builder_digest=site["image"], runtime_digest=site["image"],
                filename=f"{distribution.replace('-', '_')}-{version}-cp312-cp312-{platform}.whl")


def base(tag):
    return f"https://github.com/{repository()}/releases/download/{tag}"


def asset_url(url, tag, name):
    require(isinstance(url, str), "附件下载链接无效")
    parts = urlsplit(url)
    expected = urlsplit(base(tag)).path + "/" + name
    require(parts.scheme == "https" and parts.netloc == "github.com"
            and not parts.query and not parts.fragment and unquote(parts.path) == expected
            and not any(c.isspace() for c in url), "下载链接与仓库、标签或文件名不一致")


def validate(data, directory, environment=None):
    require(isinstance(data, dict), "清单需要 JSON 对象")
    cfg = policy()
    # Docker receives only the files frozen by the host. Check the target again by chip.
    profiles = [env for env, value in cfg["targets"].items() if value["chip"] == data.get("chip")]
    require(environment is not None or len(profiles) == 1, "芯片型号未获准")
    selected = environment if environment is not None else profiles[0]
    joint = is_joint(data.get("tag"))
    tag, version = identity(data.get("business_date"), data.get("sequence"), selected, joint=joint)
    for key in ("source_sha", "workflow_sha", "sha256"):
        require(isinstance(data.get(key), str) and re.fullmatch(
            HEX if key == "sha256" else "[0-9a-f]{40}", data[key]), "无效 " + key)
    profile = {k: v for k, v in target(selected).items() if k != "variant"}
    expected = dict(schema_version=2, distribution=cfg["distribution"], version=version,
                    build_type="nightly", tag=tag, platform="linux_aarch64", python_abi="cp312",
                    source_repository=artifact_sources.SOURCES["upstream"]["repository"],
                    source_branch=artifact_sources.BRANCH, workflow_repository=repository(),
                    workflow_file=cfg["workflow_file"], runtime="ascend", backend="FAKE",
                    providers={"compiled": ["FAKE"], "validated": []},
                    filename=WHEEL.filename.format(version=version), **profile)
    if joint:
        expected.update(schema_version=3, **joint_target(selected, version, workflow_sha=data["workflow_sha"]))
        require(type(data.get("size")) is int and 0 < data["size"] <= 128 * 1024**2, "Wheel 大小异常")
        patch = data.get("selector")
        require(isinstance(patch, dict) and patch.get("file") == "kv_semantics/src/common/runtime/CMakeLists.txt"
                and all(isinstance(patch.get(k), str) and re.fullmatch(HEX, patch[k])
                        for k in ("original_sha256", "patched_sha256"))
                and ((patch["original_sha256"] == patch["patched_sha256"] and patch.get("patch_sha256") is None)
                     or (patch["original_sha256"] != patch["patched_sha256"] and
                         isinstance(patch.get("patch_sha256"), str) and re.fullmatch(HEX, patch["patch_sha256"]))),
                "KV Client 运行时选择记录不符")
    for key, value in expected.items():
        require(type(data.get(key)) is type(value) and data[key] == value, f"清单 {key} 不匹配")
    for key in ("run_id", "run_attempt"):
        require(type(data.get(key)) is int and data[key] > 0, "无效 " + key)
    require(isinstance(data.get("ucm_version"), str) and
            re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+[a-zA-Z0-9.+_-]*", data["ucm_version"]), "UCM 版本不符")
    require(directory == base(tag), "制品目录与标签不符")
    return data


def sums(data):
    return (data["sha256"] + "  " + data["filename"] + "\n").encode("ascii")


def validate_archive(wheel, data):
    """Return the verified file hashes needed to check the installed module and native libraries."""
    names = wheel.namelist()
    require(len(names) == len(set(names)), "Wheel 路径重复")
    if data.get("schema_version") == 3:
        # auditwheel emits ZIP directory entries. RECORD enumerates files only.
        names = [info.filename for info in wheel.infolist() if not info.is_dir()]
        parents = {str(p) + "/" for f in names for p in PurePosixPath(f).parents if p.parts}
        require(all(info.filename in parents and not info.file_size and not info.CRC
                    and stat.S_IFMT(info.external_attr >> 16) in (0, stat.S_IFDIR)
                    for info in wheel.infolist() if info.is_dir())
                and not {d[:-1] for d in parents}.intersection(names), "Wheel 目录项无效")
    require(all(
        not name.startswith("/") and "\\" not in name and not {"", "..", "."}.intersection(name.split("/"))
        and ":" not in name and "libhccp_kv_over_roce" not in name and "libumc." not in name
        and not name.endswith((".a", ".o", ".p12", ".key")) for name in names), "Wheel 路径不合法")
    require(sum(i.file_size for i in wheel.infolist()) <= 512 * 1024**2, "Wheel 解压大小超限")
    require(not any(stat.S_ISLNK(i.external_attr >> 16) for i in wheel.infolist()), "Wheel 包含符号链接")
    root = data["distribution"].replace("-", "_") + "-" + data["version"] + ".dist-info/"
    require({n.split("/")[0] + "/" for n in names if ".dist-info/" in n} == {root},
            "Wheel 发行目录不匹配")
    for lib in LIBRARIES:
        matches = [n for n in names if PurePosixPath(n).name == lib]
        require(matches == ["ucm/store/asu/" + lib], "缺少或重复运行库 " + lib)
    require("ucm/__init__.py" in names and "ucm/shared/metrics/libmetrics.so" in names
            and any(p.startswith("ucm/shared/trans/ucmtrans.") and p.endswith(".so") for p in names),
            "缺少 UCM、指标库或传输扩展")

    def metadata(name):
        require(root + name in names, "缺少 Wheel 元数据 " + name)
        info = wheel.getinfo(root + name)
        require(info.file_size <= 4 * 1024**2, "Wheel 元数据过大")
        return BytesParser().parsebytes(wheel.read(info), headersonly=True)
    meta, abi = metadata("METADATA"), metadata("WHEEL")
    require(meta.get_all("Name") == [data["distribution"]] and meta.get_all("Version") == [data["version"]]
            and abi.get_all("Tag") == [f"cp312-cp312-{data['platform']}"]
            and abi.get_all("Root-Is-Purelib") == ["false"] and root + "RECORD" in names,
            "Wheel 内部名称、版本或 ABI 不匹配")
    record = root + "RECORD"
    require(wheel.getinfo(record).file_size <= 4 * 1024**2, "RECORD 过大")
    try:
        rows = list(csv.reader(io.StringIO(wheel.read(record).decode("utf-8")), strict=True))
    except csv.Error as exc:
        raise ValueError("Wheel RECORD 格式不符") from exc
    require(len(rows) == len(names) and all(len(r) == 3 for r in rows)
            and {r[0] for r in rows} == set(names), "RECORD 文件清单不一致")
    installed = {}
    for name, digest, size in rows:
        if name == record:
            require(not digest and not size, "RECORD 自身不应带摘要")
            continue
        sha = hashlib.sha256()
        with wheel.open(name) as stream:
            head = stream.read(20)
            sha.update(head)
            native = head.startswith(b"\x7fELF") or name.endswith(".so")
            if native:
                require(head[:6] == b"\x7fELF\x02\x01" and head[16:20] == b"\x03\x00\xb7\x00",
                        "运行库不是 AArch64 ELF " + name)
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                sha.update(block)
        want = base64.urlsafe_b64encode(sha.digest()).rstrip(b"=").decode("ascii")
        require(digest == "sha256=" + want and size == str(wheel.getinfo(name).file_size),
                "RECORD 内容校验失败")
        if native or name == "ucm/__init__.py":
            installed[name] = sha.hexdigest()
    return installed


def install_evidence(output, data, module=None):
    """Compare the post-pip bytes during installation, or reconstruct the expected proof on the host."""
    try:
        with ZipFile(output / "dist" / data["filename"]) as wheel:
            files = validate_archive(wheel, data)
    except BadZipFile as exc:
        raise ValueError("Nightly Wheel 已损坏") from exc
    evidence = dict(version=data["version"], sha256=data["sha256"], source_sha=data["source_sha"], files=files)
    target = output / "runtime/nightly-install.json"
    if module is None:
        require(not target.is_symlink() and target.is_file() and target.stat().st_size <= 1024**2
                and decode(target.read_bytes()) == evidence, "Nightly 安装证据缺失或不匹配")
        return
    from importlib.metadata import distribution
    dist = distribution(data["distribution"])
    root = Path(dist.locate_file("ucm")).resolve(strict=True)
    require(dist.version == data["version"] and dist.metadata["Name"] == data["distribution"]
            and root / "__init__.py" == module.resolve(strict=True), "实际导入的 UCM 与本批 Wheel 不符")
    for name, expected in files.items():
        path = Path(dist.locate_file(name))
        require(not path.is_symlink() and root in path.resolve(strict=True).parents
                and hashlib.sha256(path.read_bytes()).hexdigest() == expected, "已安装文件不符 " + name)
    with target.open("x", encoding="utf-8") as fp:
        json.dump(evidence, fp, sort_keys=True, indent=2)
    print("NIGHTLY_INSTALLED=" + data["version"] + " SHA256=" + data["sha256"])
