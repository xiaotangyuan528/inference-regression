"""One-time local setup. Keep personal credentials outside the repository and the Docker image."""
import getpass
import json
import subprocess
import os
from pathlib import Path
import stat
import sys
import tempfile

from candidates import read_token
import nightly
import plans
import images
import preflight

TEMPLATE = Path(__file__).resolve().parents[2] / "deploy/daily/daily.env.example"


def validate_site(env):
    nightly.validate_dsh(env)
    if env.get("UCM_NOTIFY_WHEN") != "always":
        raise ValueError("A2 验收需要 UCM_NOTIFY_WHEN=always")
    for name in ("UCM_XIAOLUBAN_RECEIVER", "UCM_XIAOLUBAN_TOKEN"):
        if not env.get(name, "").strip():
            raise ValueError("Missing " + name)
    ca = env.get("UCM_CA_BUNDLE")
    if ca and not (Path(ca).is_absolute() and Path(ca).is_file() and Path(ca).stat().st_size):
        raise ValueError("UCM_CA_BUNDLE 需指向可读的 CA 文件")
    if env.get("UCM_AUTO_BUILD") == "1":
        read_token(env.get("UCM_BUILD_TOKEN_FILE"))
    if env.get("UCM_RC_PUBLISH", "0") != "0":
        raise ValueError("TC-02 单组验收应关闭周级 RC 发布")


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


def verify(path):
    cfg = plans.load(path)
    if cfg.get("enabled_cases") != ["TC-02"]:
        raise ValueError("本次验收需仅启用 TC-02")
    row = nightly.expand_case(cfg, "TC-02")
    if row.get("variant") != "fp8":
        raise ValueError("请核对 MiniMax-M2.7 FP8 权重配置")
    validate_site(os.environ)
    print("TC-02 配置齐全。模型和通知服务的可用性以实际任务为准。")


if __name__ == "__main__":
    try:
        action, filename, *args = sys.argv[1:]
        {"verify": verify, "configure": configure, "init": init_tc02}[action](Path(filename), *args)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc) if isinstance(exc, ValueError) else type(exc).__name__) from None
