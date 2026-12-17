"""One-time local setup. Keep personal credentials outside the repository and the Docker image."""
import getpass
import json
import subprocess
import os
import re
from pathlib import Path
import stat
import sys
import tempfile

from host_paths import ENV_FILE, Problems, check_outputs, output_paths
import nightly
import plans
import images
import preflight

TEMPLATE = Path(__file__).resolve().parents[2] / "deploy/daily/daily.env.example"


def validate_site(env):
    issues = nightly.environment_issues(env)
    if env.get("UCM_NOTIFY_WHEN") != "always":
        issues.append(f"A2 验收需要在 {ENV_FILE} 设置 UCM_NOTIFY_WHEN=always")
    if env.get("UCM_RC_PUBLISH", "0") != "0":
        issues.append(f"TC-02 单组验收需要在 {ENV_FILE} 设置 UCM_RC_PUBLISH=0")
    if issues:
        raise Problems(issues)


def default_model(path):
    """Only the first deployment may infer a flat directory instead of root/model."""
    if path.exists() or path.is_symlink() or not (path.parent / "config.json").is_file():
        return path
    return path.parent


class BaseImage:
    """A base engine is not expected to contain the final, pinned DSH tools yet."""

    def prepare(self, image, source, case, interface, *, local_only=False):
        if not image or image.startswith("-") or not image.isprintable():
            raise ValueError("尚未指定本机基础镜像")
        raw = subprocess.check_output(["docker", "image", "inspect", image,
                                       "--format", "{{.Id}} {{.Os}}/{{.Architecture}}"],
                                      stderr=subprocess.DEVNULL, timeout=30, text=True)
        if not re.fullmatch(r"sha256:[0-9a-f]{64} linux/arm64", raw.strip()):
            raise ValueError("需要本地 Linux ARM64 镜像")
        self.image_id = raw.split()[0]


def output_defaults():
    if os.environ.get("UCM_INSTALL_WORK_ROOT"):
        return output_paths({"UCM_DOCKER_WORK_ROOT": os.environ["UCM_INSTALL_WORK_ROOT"]})
    return dict(line.split("=", 1) for line in TEMPLATE.read_text().splitlines()
                if line.startswith(("UCM_DOCKER_WORK_ROOT=", "UCM_DAILY_ARCHIVE=")))


def inputs(path):
    """Check a fresh site's host inputs in a temporary checkout before installing any files."""
    cfg = plans.site_config({"version": 2, "environment": "a2"})
    case = cfg["cases"]["TC-02"]
    model = os.getenv("UCM_MODEL") or str(default_model(Path(case["model"])))
    alias = case["image"]
    prepared = os.getenv("UCM_DAILY_IMAGE")
    base = os.getenv("ENGINE_IMAGE", "")
    catalog = images.Catalog() if prepared else BaseImage()
    row = {**cfg["defaults"], **case, "model": model, "image": prepared or base, "image_alias": alias,
           "site": str(path), "model_hint": f"首次安装用 --model 指定完整目录，安装后修改 {path} "
                                          f'的 models["{case["profile"]["model"]}"]',
           "image_hint": ("请核对 UCM_DAILY_IMAGE 指定的固定成品镜像完整 ID" if prepared else
                          "请根据 docker image ls 的结果，用 --image 提供本机基础镜像名称或 ID")
                         + f"，安装后修改 {path} 的 images.{alias}"}
    issues = []
    defaults = output_defaults()
    try:
        check_outputs(defaults)
    except Problems as exc:
        issues.extend(exc.issues)
        issues.append("首次部署可用 --work-root 指定工作目录，报告将写入该目录下的 reports/ucm-daily")
    try:
        info = preflight.inspect(row, "TC-02", {}, Path(defaults["UCM_DAILY_ARCHIVE"]), catalog)
    except Problems as exc:
        issues.extend(exc.issues)
    if issues:
        raise Problems(issues)
    print(f"TC-02 主机输入检查通过，模型 {model}，权重 {info['weightBytes'] / 2**30:.2f} GiB，"
          f"物理卡 {row['devices']}，端口 {row['port']}，报告目录 {defaults['UCM_DAILY_ARCHIVE']}", file=sys.stderr)
    # The installer reads these two lines as data, never as a shell program.
    print(model)
    print(prepared or catalog.image_id)


def configure(target):
    if (target.is_symlink() or not target.is_file() or target.stat().st_uid != os.geteuid()
            or stat.S_IMODE(target.stat().st_mode) != 0o600):
        raise ValueError("请检查 daily.env 的文件类型、属主和权限")
    raw = TEMPLATE.read_bytes()
    if target.read_bytes() != raw:
        print("保留已有 daily.env。仅检查配置，不输出凭据。")
        return
    if not sys.stdin.isatty():
        raise ValueError("请在本机终端首次配置 daily.env")
    values = {
        "UCM_DSH_UPSTREAM": input("DSH 网关地址，含 /v1/messages  ").strip(),
        "UCM_DSH_MODEL": input("DSH 模型名  ").strip(),
        "UCM_DSH_API_KEY": getpass.getpass("DSH API Key  ").strip(),
        "UCM_XIAOLUBAN_RECEIVER": input("小鲁班接收人工号  ").strip(),
        "UCM_XIAOLUBAN_TOKEN": getpass.getpass("小鲁班发送 Token  ").strip(),
        "UCM_NOTIFY_WHEN": "always",
    }
    ca = input("可信 CA 文件绝对路径，使用系统证书直接回车  ").strip()
    if ca:
        values["UCM_CA_BUNDLE"] = ca
    if os.getenv("UCM_INSTALL_WORK_ROOT"):
        values.update(output_defaults())
    if any(not v.isprintable() or "'" in v for v in values.values()):
        raise ValueError("请在 daily.env 手动配置含特殊字符的值")
    validate_site(values)
    # systemd EnvironmentFile treats single-quoted values literally.
    lines = [line for line in raw.decode("utf-8").splitlines() if line.partition("=")[0] not in values]
    lines += [f"{k}='{v}'" for k, v in values.items()]
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(("\n".join(lines) + "\n").encode("utf-8"))
            out.flush()
            if target.is_symlink() or target.read_bytes() != raw:
                raise ValueError("daily.env 已变动，未覆盖")
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)


def init_tc02(target, image, model):
    """Bind the first deployment to a tested image and local FP8 weights, without changing an existing one."""
    if target.exists():
        raise ValueError(f"Existing {target} left untouched. Review enabled_cases and image pins.")
    if not Path(model).is_absolute():
        raise ValueError("Use an absolute host model path")
    case = plans.definition("TC-02")
    site = {"version": 2, "environment": "a2", "images": {case["image"]: image},
            "models": {case["model"]: model}}
    cfg = plans.site_config(site)
    row = cfg["cases"]["TC-02"]
    preflight.resolve("TC-02", model, cfg["defaults"]["devices"], variant=row["variant"], profile=row["profile"])
    preflight.check_weights(model)
    images.prepare_case(cfg, "TC-02", images.Catalog())
    with target.open("x", encoding="utf-8") as stream:
        json.dump(site, stream, indent=2)
        stream.write("\n")


def verify(path, action="manual"):
    try:
        cfg = plans.load(path)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"请检查 {path}，{exc}") from None
    if cfg.get("enabled_cases") != ["TC-02"]:
        raise ValueError(f"本次验收需仅启用 TC-02。请核对 {path} 的 suites、test_root 及套件 suite.yaml 的 enabled_cases")
    if "TC-02" in cfg.get("errors", {}):
        raise ValueError(f"请检查 {path}，{cfg['errors']['TC-02']}")
    if cfg["cases"].get("TC-02", {}).get("variant") != "fp8":
        raise ValueError(f"请核对 {path} 选中的 TC-02 及 case.yaml 的 variant，需要 fp8")
    if action == "check":
        # Let nightly --check collect ordinary environment and resource problems together.
        if os.getenv("UCM_NOTIFY_WHEN") != "always" or os.getenv("UCM_RC_PUBLISH", "0") != "0":
            validate_site(os.environ)
        return
    try:
        nightly.expand_case(cfg, "TC-02")
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"请检查 {path}，{exc}") from None
    validate_site(os.environ)
    print("TC-02 配置齐全。模型和通知服务的可用性以实际任务为准。")


if __name__ == "__main__":
    try:
        action, filename, *args = sys.argv[1:]
        {"verify": verify, "configure": configure, "init": init_tc02, "inputs": inputs}[action](Path(filename), *args)
    except Problems as exc:
        for issue in exc.issues:
            print("  - " + issue, file=sys.stderr)
        sys.exit(2)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc) if isinstance(exc, ValueError) else type(exc).__name__) from None
