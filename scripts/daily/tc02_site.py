"""One-time local setup. Keep personal credentials outside the repository and the Docker image."""
import argparse
import getpass
import json
import subprocess
import os
import re
from pathlib import Path
import stat
import sys
import tempfile
import warnings
from urllib.parse import urlsplit

import public_downloads
import notification_channels as channels
import wheel_catalog

from host_paths import ENV_FILE, Problems, check_ca, check_outputs, output_paths
import nightly
import nightly_dispatch
import nightly_github
import nightly_wheel
import input_policy
import workspace
import plans
import images
import preflight
import trial_budget
import checkpoints

TEMPLATE = Path(__file__).resolve().parents[2] / "deploy/daily/daily.env.example"


def site_template(trial=None, fraction=None, minimum=None):
    if trial not in (None, "--shared", "--exclusive"):
        raise ValueError("临时资源策略须为 --shared 或 --exclusive")
    site = plans.read(plans.ROOT / "config/single-image-site.json")
    if "UCM_INSTALL_ENVIRONMENT" in os.environ:
        site["environment"] = os.environ["UCM_INSTALL_ENVIRONMENT"]
    if "UCM_INSTALL_MODE" in os.environ:
        site["mode"] = os.environ["UCM_INSTALL_MODE"]
    if "UCM_INSTALL_CASE" in os.environ:
        # Apply before resolving any image, model or resource. Dedicated launchers pass it explicitly.
        site["enabled_cases"] = [os.environ["UCM_INSTALL_CASE"]]
    if ENV_FILE.parent != Path("/etc/ucm-daily"):
        site["mooncake"] = str(ENV_FILE.parent / "mooncake.json")
    if trial is not None:
        site["resources"]["exclusive"] = trial == "--exclusive"
    if fraction is not None:
        if trial != "--shared" or not re.fullmatch(r"0\.[0-9]{1,6}", fraction) or float(fraction) <= 0:
            raise ValueError("共享联调显存比例需为大于 0、小于 1 的小数，如 0.50")
        site["resources"]["gpu_memory_utilization"] = float(fraction)
    if minimum is not None:
        if fraction is None or not re.fullmatch(r"[1-9][0-9]{0,7}", minimum):
            raise ValueError("共享试跑的显存下限须和预算一起指定，单位为 MiB")
        _, cfg, case = bootstrap_case(site)
        floor = case.get("min_free_hbm_mb", cfg["defaults"]["min_free_hbm_mb"])
        if int(minimum) < floor:
            raise ValueError(f"自动预算不得降低用例显存下限 {floor} MiB")
        site["resources"]["min_free_hbm_mb"] = int(minimum)
    return site


def install_defaults(_target):
    """Print three data lines for install-tc02.sh. Never evaluate user input as shell."""
    path = os.getenv("UCM_INSTALL_SITE")
    cfg = plans.site_config(new_site(Path(path)) if path else site_template())
    values = plans.read(plans.ROOT / "config/install-defaults.json").get(cfg["environment"], {})
    if "workspace" in cfg:
        values["work_root"] = workspace.configured(cfg["workspace"])
    for key in ("base_image", "work_root", "shared_hbm_reserve_gib"):
        value = str(values.get(key, ""))
        if not value.isprintable():
            raise ValueError(f"Invalid install default: {key}")
        print(value)


def bootstrap_case(site):
    """The interactive first install receives one model path and one local image."""
    cfg = plans.site_config(site)
    selected = nightly.matrix.enabled_cases(cfg)
    if len(selected) != 1:
        raise ValueError("单镜像参数仅适用一组。多组首次部署请用 --site nightly.json，按别名配置 images 和 models")
    name, = selected
    if name in cfg["errors"]:
        raise ValueError(f"{name} 用例配置无效，{cfg['errors'][name]}")
    return name, cfg, cfg["cases"][name]


def validate_site(env, mode="dsh", *, check_notification=True):
    issues = nightly.environment_issues(env, mode=mode, check_notification=check_notification)
    if env.get("UCM_AUTO_BUILD", "0") != "0":
        issues.append(f"A2 只读取候选包，请在 {ENV_FILE} 设置 UCM_AUTO_BUILD=0")
    if env.get("UCM_RC_PUBLISH", "0") != "0":
        issues.append(f"部署验收需要在 {ENV_FILE} 设置 UCM_RC_PUBLISH=0")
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
        if "base_image" in case and self.image_id != images.pinned_spec(case["base_image"])[0]:
            raise ValueError("本机基础镜像 ID 与本次引擎配置不符")
        if not local_only:
            try:
                images.dependencies(self.image_id, case, None, prepared=False)
            except subprocess.SubprocessError as exc:
                raise ValueError("基础镜像需提供 Linux ARM64、Python 3.12 和对应引擎依赖，详见探测日志") from exc


def output_defaults(cfg=None):
    if cfg and "workspace" in cfg:
        root = str(workspace.configured(cfg["workspace"]))
        chosen = os.getenv("UCM_INSTALL_WORK_ROOT")
        if chosen and workspace.absolute(chosen) != root:
            raise ValueError("站点 workspace 与 --work-root 不一致")
        return dict(UCM_DOCKER_WORK_ROOT=root, UCM_DAILY_ARCHIVE=root)
    if os.environ.get("UCM_INSTALL_WORK_ROOT"):
        return output_paths({"UCM_DOCKER_WORK_ROOT": os.environ["UCM_INSTALL_WORK_ROOT"]})
    return dict(line.split("=", 1) for line in TEMPLATE.read_text().splitlines()
                if line.startswith(("UCM_DOCKER_WORK_ROOT=", "UCM_DAILY_ARCHIVE=")))


def require_production_site(cfg):
    if (plans.profile_set(cfg) or {}).get("trial_only"):
        raise ValueError("试跑配置不能安装为正式站点或启用正式定时任务")


def new_site(path):
    """Apply installation defaults only to a new site. Never rewrite an existing deployment."""
    site = plans.read(path)
    require_production_site(site)
    if site.get("version") != 2 or not ({"mode", "assignments", "assignments_file"} & set(site)):
        raise ValueError("--site 需提供 version=2 及 mode 或任务指派，参考 config/a2-site.json")
    resources = site.setdefault("resources", {})
    if not isinstance(resources, dict):
        raise ValueError("--site 的 resources 需为对象")
    default = plans.read(plans.ROOT / "config/single-image-site.json")["resources"]["exclusive"]
    resources.setdefault("exclusive", default)
    return site


def seed_site(source, target):
    site = new_site(source)
    plans.site_config(site)
    with Path(target).open("x", encoding="utf-8") as stream:
        json.dump(site, stream, indent=2, ensure_ascii=False)
        stream.write("\n")


def site_inputs(path):
    """Validate all enabled rows with the same defaults that will be installed."""
    settings = first_network_settings()
    site = new_site(path)
    cfg = plans.site_config(site)
    verify_install_pins(settings, cfg, validate_cases=False)
    if os.getenv("UCM_INSTALL_PIN_WHEEL"):
        validate_pinned_scope(cfg)
    check_site_inputs(path, cfg, {**os.environ, **settings}, output_defaults(cfg))


def check_site_inputs(path, cfg, environment, defaults):
    """Check every binding at enrollment. Runtime failures stay local to their consumer."""
    selected = nightly.matrix.enabled_cases(cfg)
    catalog = images.Catalog()
    issues = []
    try:
        check_outputs(defaults)
    except Problems as exc:
        issues.extend(exc.issues)
    for name in selected:
        try:
            if name in cfg["errors"]:
                raise ValueError(cfg["errors"][name])
            row = nightly.ExecutionInstance.assemble(cfg, name, path, environment, diagnose=True).row
            preflight.inspect(row, name, {"UCM_DAILY_MC_SHA": cfg["mooncake_sha"]},
                              Path(defaults["UCM_DAILY_ARCHIVE"]), catalog)
            print(f"{name} 模型 {row['model']}，镜像 {row['image']}，设备 {row['devices']}", file=sys.stderr)
        except Problems as exc:
            issues.extend(f"{name} {item}" for item in exc.issues)
        except nightly.ERRORS as exc:
            issues.append(f"{name} {nightly.describe(exc)}")
    if issues:
        raise Problems(issues)
    print(f"已核对 {len(selected)} 组用例，编排模式 {cfg['mode']}。", file=sys.stderr)


def inputs(path, trial=None, fraction=None, minimum=None):
    """Check a fresh site's host inputs in a temporary checkout before installing any files."""
    settings = first_network_settings()
    site = site_template(trial, fraction, minimum)
    name, cfg, case = bootstrap_case(site)
    verify_install_pins(settings, cfg)
    model = os.getenv("UCM_MODEL") or str(default_model(Path(case["model"])))
    alias = case["image"]
    prepared = os.getenv("UCM_DAILY_IMAGE")
    base = os.getenv("ENGINE_IMAGE", "")
    catalog = images.Catalog() if prepared else BaseImage()
    row = {**cfg["defaults"], **case, "model": model, "image": prepared or base, "image_alias": alias,
           "site": str(path), "model_hint": f"首次安装用 --model 指定完整目录，安装后修改 {path} "
                                          f'的 {checkpoints.hint(case["profile"])}',
           "image_hint": ("请核对 UCM_DAILY_IMAGE 指定的固定成品镜像完整 ID" if prepared else
                          "请根据 docker image ls 的结果，用 --image 提供本机基础镜像名称或 ID")
                         + f"，安装后修改 {path} 的 images.{alias}"}
    issues = []
    defaults = output_defaults(cfg)
    try:
        check_outputs(defaults)
    except Problems as exc:
        issues.extend(exc.issues)
        issues.append("首次部署可用 --work-root 指定工作目录，报告按北京时间分日存放")
    try:
        row = trial_budget.allocate(row, os.environ)
        info = preflight.inspect(row, name, {"UCM_DAILY_MC_SHA": cfg["mooncake_sha"]},
                                 Path(defaults["UCM_DAILY_ARCHIVE"]), catalog)
    except Problems as exc:
        issues.extend(exc.issues)
    if issues:
        raise Problems(issues)
    print(f"{name} 主机输入检查通过，环境 {cfg['environment']}，编排 {cfg['mode']}，模型 {model}，权重 {info['weightBytes'] / 2**30:.2f} GiB，"
          f"物理卡 {row['devices']}，端口 {row['port']}，报告目录 {defaults['UCM_DAILY_ARCHIVE']}", file=sys.stderr)
    # The installer reads these two lines as data, never as a shell program.
    print(model)
    print(prepared or catalog.image_id)


def private_settings(target):
    if (target.is_symlink() or not target.is_file() or target.stat().st_uid != os.geteuid()
            or stat.S_IMODE(target.stat().st_mode) != 0o600):
        raise ValueError("请检查 daily.env 的文件类型、属主和权限")
    return target.read_bytes()


def imported_proxy():
    proxy = os.getenv("https_proxy") or os.getenv("HTTPS_PROXY", "")
    try:
        parsed = urlsplit(proxy)
        valid = (parsed.scheme in {"http", "https"} and parsed.hostname and parsed.port != 0
                 and parsed.path in ("", "/") and not parsed.query and not parsed.fragment
                 and proxy.isascii() and proxy.isprintable() and "'" not in proxy
                 and not any(c.isspace() for c in proxy))
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("当前终端无可用的 https_proxy 或 HTTPS_PROXY。请在能访问 GitHub 的终端重试")
    return proxy


def notification_settings():
    defaults = dict(line.split("=", 1) for line in TEMPLATE.read_text(encoding="utf-8").splitlines()
                    if line.startswith((channels.POLICY + "=", channels.SWITCH + "=")))
    config = {channels.POLICY: os.getenv("UCM_INSTALL_NOTIFY", defaults[channels.POLICY]),
              channels.SWITCH: os.getenv("UCM_INSTALL_NOTIFY_CHANNEL", defaults[channels.SWITCH])}
    if config[channels.SWITCH] not in channels.CHANNELS or channels.issues(config, ENV_FILE, credentials=False):
        raise ValueError("请核对 --notify 和 --notify-channel，支持渠道 " + "、".join(channels.CHANNELS))
    return config


def first_network_settings():
    """Only the installer's explicit site flags persist host settings."""
    notification_settings()
    values = {}
    if os.getenv("UCM_INSTALL_NIGHTLY") == "1":
        if os.getenv("UCM_INSTALL_PIN_WHEEL") or os.getenv("UCM_INSTALL_PUBLIC_PINS"):
            raise ValueError("Nightly 不可复用固定候选版本或旧摘要")
        values[nightly_wheel.CHANNEL] = "nightly"
    if os.getenv("UCM_INSTALL_IMPORT_PROXY") == "1":
        values["https_proxy"] = imported_proxy()
    version = os.getenv("UCM_INSTALL_PIN_WHEEL", "1")
    selected = None if version == "1" else wheel_catalog.pin(version)
    raw = os.getenv("UCM_INSTALL_PUBLIC_PINS")
    if raw is not None:
        pins = json.loads(raw)
        if (not isinstance(pins, dict) or not pins or not set(pins) <= set(public_downloads.PINS)
                or any(not isinstance(v, str) or not re.fullmatch("[a-f0-9]{64}", v) for v in pins.values())):
            raise ValueError("首次部署需有效的候选清单摘要")
        if selected:
            pins["wheel"] = selected
        values[public_downloads.SWITCH] = "1"
        values.update({public_downloads.PINS[k]: v for k, v in pins.items()})
    return values


def verify_install_pins(settings, cfg, *, validate_cases=True):
    require_production_site(cfg)
    if "profile_set" in cfg and input_policy.nightly(cfg, settings) and not nightly_wheel.enabled(settings):
        raise ValueError("站点指定 Nightly，首次安装请同时设置 --nightly")
    if validate_cases:
        input_policy.validate(cfg, settings)
    if settings.get(public_downloads.SWITCH) == "1":
        kinds = {nightly.matrix.artifact(name, cfg["cases"][name])
                 for name in nightly.matrix.enabled_cases(cfg) if name in cfg["cases"]}
        public_downloads.settings(settings, kinds)


def validate_wheel_scope(cfg):
    """Older installed compensation helpers call this entry with the site's environment."""
    if nightly_wheel.enabled(os.environ):
        return validate_nightly_scope(cfg, os.environ)
    return validate_pinned_scope(cfg)


def validate_nightly_scope(cfg, env):
    """Both timer installers use this entry, including the deployed Beijing clock helper."""
    policies = nightly_policies(cfg, env)
    if "profile_set" in cfg:
        layout = workspace.resolved(env, cfg.get("workspace"))
        check_site_inputs(preflight.SITE, cfg, env, layout.environment())
    return policies


def nightly_policies(cfg, env):
    require_production_site(cfg)
    if not nightly_wheel.enabled(env):
        raise ValueError("请先选择 Nightly 渠道")
    policies = input_policy.validate(cfg, env)
    if any(p["source"] not in ("nightly", "release") for p in policies.values()):
        raise ValueError("定时入口只允许 Nightly 和固定插件")
    return policies


def validate_pinned_scope(cfg):
    enabled = nightly.matrix.enabled_cases(cfg)
    if not enabled or any(n not in cfg["cases"] or nightly.matrix.artifact(n, cfg["cases"][n]) != "wheel"
                          for n in enabled):
        raise ValueError("固定 Wheel 仅支持全部启用用例都使用 Wheel 的站点")


def configure(target):
    current = private_settings(target)
    cfg = plans.load(target.with_name("nightly.json"))
    mode = plans.execution_mode(cfg)
    print(f"本站编排模式 {mode}。切换请修改站点 mode 或指派的 strategy。")
    raw = TEMPLATE.read_bytes()
    if current != raw:
        if os.getenv("UCM_INSTALL_NIGHTLY") == "1":
            raise ValueError("保留已有 daily.env。请核对站点后用 tc02.sh settings --nightly 切换")
        print("保留已有 daily.env。仅检查配置，不输出凭据。")
        return
    notifications = notification_settings()
    credentials = channels.name(notifications) != "disabled" and channels.channel(notifications).required
    unattended = os.getenv("UCM_INSTALL_UNATTENDED") == "1" and mode == "script" and not credentials
    if not unattended and not sys.stdin.isatty():
        raise ValueError("请在本机终端首次配置 daily.env")
    values = first_network_settings()
    verify_install_pins(values, cfg)
    if mode == "dsh":
        values["UCM_DSH_UPSTREAM"] = input("DSH 网关地址，含 /v1/messages  ").strip()
        values["UCM_DSH_MODEL"] = input("DSH 模型名  ").strip()
        values["UCM_DSH_API_KEY"] = getpass.getpass("DSH API Key  ").strip()
    values.update(notifications)
    if channels.name(values) == "disabled":
        print("通知已关闭。可在 daily.env 设置通知策略和渠道。")
    else:
        values.update(channels.channel(values).collect(input, getpass.getpass))
    if os.getenv("UCM_INSTALL_PIN_WHEEL"):
        validate_pinned_scope(cfg)
        candidate = plans.read(plans.ROOT / "config/trial-candidates.json")["wheel"]
        version = os.environ["UCM_INSTALL_PIN_WHEEL"]
        if version != "1":
            candidate = dict(version=version, manifest_sha256=wheel_catalog.pin(version))
        key = public_downloads.PINS["wheel"]
        if values.get(key, candidate["manifest_sha256"]) != candidate["manifest_sha256"]:
            raise ValueError("站点摘要与部署包的固定候选不一致")
        values["UCM_DAILY_REPLAY_WHEEL"] = candidate["version"]
        values[key] = candidate["manifest_sha256"]
        print("已固定 Wheel " + candidate["version"] + "。此站点按固定版本复验，禁止 RC 放行。")
    if os.getenv("UCM_SHARED_HBM_RESERVE_GIB"):
        values["UCM_SHARED_HBM_RESERVE_GIB"] = os.environ["UCM_SHARED_HBM_RESERVE_GIB"]
    ca = os.getenv("UCM_INSTALL_CA", "") if unattended else input("可信 CA 文件绝对路径，使用系统证书直接回车  ").strip()
    if ca:
        values["UCM_CA_BUNDLE"] = ca
    if os.getenv("UCM_INSTALL_WORK_ROOT") or "workspace" in cfg:
        values.update(output_defaults(cfg))
    validate_site(values, mode)
    save_settings(target, raw, values)


def save_settings(target, raw, values, *, remove=()):
    # Only write simple, single-line values. Never source the site's secrets.
    if any(not v.isprintable() or "'" in v for v in values.values()):
        raise ValueError("请在 daily.env 手动配置含特殊字符的值")
    replaced = set(values).union(remove)
    lines = [line for line in raw.decode("utf-8").splitlines() if line.partition("=")[0].strip() not in replaced]
    lines += [f"{k}='{v}'" for k, v in values.items()]
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(("\n".join(lines) + "\n").encode("utf-8"))
            out.flush()
            if private_settings(target) != raw:
                raise ValueError("daily.env 已变动，未覆盖")
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)


def nightly_window(path, wait, poll):
    """Edit only the installed site's existing scheduling knobs. Never re-arm a timer."""
    if not nightly_wheel.enabled(os.environ):
        raise ValueError("仅适用于 Nightly 站点")
    wait, poll = int(wait), int(poll)
    if not 300 <= poll <= 600 or wait < poll:
        raise ValueError("轮询需为 300 至 600 秒，等包时间至少覆盖一次轮询")
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o022 or info.st_nlink != 1):
        raise ValueError("请检查 nightly.json 的文件类型、属主和权限")
    original = path.read_bytes()
    site = plans.read(path, original)
    if site.get("version") != 2:
        raise ValueError("仅支持版本 2 的 nightly.json")
    changed = dict(site, build_wait_seconds=wait, build_poll_seconds=poll)
    cfg = plans.site_config(changed)
    nightly_policies(cfg, os.environ)
    rows = {k: {**cfg["defaults"], **cfg["cases"][k]} for k in nightly.matrix.enabled_cases(cfg)}
    budget = nightly.batch_limits(rows, cfg)
    if budget.get("remainingSeconds", 0) <= 0:
        raise ValueError("等包和串行用例的总预算超出服务时限，请缩短等包时间")
    if changed != site:
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            proposed = Path(tmp) / path.name
            proposed.write_text(json.dumps(changed, indent=2, ensure_ascii=False) + "\n", encoding="utf8")
            if info.st_gid != os.getegid():
                os.chown(proposed, info.st_uid, info.st_gid)
            proposed.chmod(stat.S_IMODE(info.st_mode))
            if not os.path.samestat(info, path.lstat()) or path.read_bytes() != original:
                raise ValueError("nightly.json 已变动，未覆盖")
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".nightly-before-window-", delete=False) as saved:
                saved.write(original)
            print(f"WINDOW_BACKUP={saved.name}")
            proposed.replace(path)
    print(f"NIGHTLY_WINDOW=ready WAIT_SECONDS={wait} POLL_SECONDS={poll} 下次定时看护生效")


def github_dispatch(target, login):
    github_read(target, login, dispatch=True)


def github_read(target, login, *, dispatch=False):
    """Verify before replacing a site credential. Never take the token in argv or the environment."""
    raw = private_settings(target)
    user, key = nightly_github.USER, nightly_github.TOKEN_FILE
    switch = nightly_github.DISPATCH
    if login == "--disable":
        if dispatch:
            save_settings(target, raw, {}, remove=(switch,))
            print("已关闭补包，保留账号取包。可用 github-read 换成只读令牌。")
            return
        save_settings(target, raw, {}, remove=(user, key, switch))
        print("已关闭 Nightly 账号读取。后续使用匿名额度，令牌文件保留。")
        return
    if not nightly_wheel.enabled(os.environ):
        raise ValueError("请先在本站启用 Nightly 只读取包")
    cfg = plans.load(target.with_name("nightly.json"))
    nightly_wheel.check_policy(os.environ, cfg.get("environment"))
    chip = nightly_wheel.contract.target(cfg["environment"])["chip"]
    if dispatch and cfg.get("build_wait_seconds", 3000) <= 0:
        raise ValueError("补包需要开启 Nightly 等包窗口")
    check_ca(os.environ)
    if os.getenv("UCM_CA_BUNDLE"):
        os.environ["SSL_CERT_FILE"] = os.environ["UCM_CA_BUNDLE"]
    if not sys.stdin.isatty():
        raise ValueError("需要交互终端以隐藏输入，请直接在宿主机运行 tc02.sh 的账号配置命令")
    role = "dispatch" if dispatch else "read"
    path = target.with_name(f"github-nightly-{role}.token")
    previous = private_settings(path) if path.exists() or path.is_symlink() else None
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            scope = f"{chip} 补包" if dispatch else "只读"
            token = getpass.getpass(f"GitHub {scope} Token（隐藏输入） ").strip()
        except (getpass.GetPassWarning, EOFError, KeyboardInterrupt):
            raise ValueError("没有安全取得令牌，保留原配置") from None
    repository = nightly_wheel.contract.repository()
    reader = nightly_github.metadata_reader(login, repository, token=token)
    if not isinstance(nightly_wheel.api("/releases?per_page=100&page=1", reader), list):
        raise ValueError("GitHub Release 列表无效，保留原配置")
    values = {user: login, key: str(path)}
    if dispatch:
        nightly_dispatch.configure(target.parent, token, chip=chip)
        values[switch] = "1"
    # Secret bytes only ever live in a private file in the site's own directory.
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as output:
        pending = Path(output.name)
        try:
            output.write(token.encode("ascii") + b"\n")
            output.flush()
            if private_settings(target) != raw:
                raise ValueError("daily.env 已变动，未覆盖")
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)
    try:
        save_settings(target, raw, values, remove=(switch,))
    except Exception:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(previous)
        raise
    if dispatch:
        print(f"GITHUB_DISPATCH=ready 下次 {chip} 定时任务缺包时生效。未测试写权限，未修改定时器。")
    else:
        print("GITHUB_READ=ready 已验证账号和出包仓 Release 列表。下次取包生效，未启动推理或修改定时器。")


def setting_changes(raw, args, load_config):
    """Compute the exact update for a prospective or already installed site without writing it."""
    parser = argparse.ArgumentParser(prog="tc02.sh settings", allow_abbrev=False)
    parser.add_argument("--notify", choices=("off", "failure", "always"))
    parser.add_argument("--notify-channel", choices=sorted(channels.CHANNELS))
    parser.add_argument("--import-https-proxy", action="store_true", help="从当前终端导入 HTTPS 代理，不显示代理内容")
    tls = parser.add_mutually_exclusive_group()
    tls.add_argument("--insecure-downloads", action="store_true", help="公开取包跳过证书检查，仍需可信清单摘要")
    tls.add_argument("--verify-downloads", action="store_true", help="恢复取包证书校验")
    tls.add_argument("--follow-latest", action="store_true", help="解除固定 Wheel，恢复证书校验并按上游提交选包")
    tls.add_argument("--nightly", action="store_true", help="改用当日公开 Nightly，关闭固定 RC 和证书例外")
    parser.add_argument("--ca-bundle", help="可信 PEM 证书文件绝对路径")
    parser.add_argument("--pin-wheel", metavar="VERSION", help="固定到随包清单中的候选版本，仅用于联调")
    for kind in public_downloads.PINS:
        parser.add_argument(f"--{kind}-manifest-sha256", dest=kind)
    options = parser.parse_args(args)
    values = {}
    if options.notify:
        values[channels.POLICY] = options.notify
    if options.notify_channel:
        values[channels.SWITCH] = options.notify_channel
    if options.import_https_proxy:
        values["https_proxy"] = imported_proxy()
    if options.ca_bundle is not None:
        if not options.ca_bundle or options.insecure_downloads:
            parser.error("--ca-bundle 需要有效路径，不能与 --insecure-downloads 同用")
        check_ca({"UCM_CA_BUNDLE": options.ca_bundle})
        values["UCM_CA_BUNDLE"] = options.ca_bundle
    if options.pin_wheel is not None:
        if options.follow_latest or options.nightly or options.wheel is not None:
            parser.error("--pin-wheel 不能与 --nightly、--follow-latest 或 --wheel-manifest-sha256 同用")
        validate_pinned_scope(load_config())
        values[nightly_wheel.CHANNEL] = "candidate"
        values["UCM_DAILY_REPLAY_WHEEL"] = options.pin_wheel
        values[public_downloads.PINS["wheel"]] = wheel_catalog.pin(options.pin_wheel)
    if options.nightly:
        values[nightly_wheel.CHANNEL] = "nightly"
        nightly_policies(load_config(), values)
    if options.follow_latest:
        if input_policy.nightly(load_config(), {}):
            raise ValueError("站点清单已指定 Nightly，不能用 --follow-latest 覆盖")
        values[nightly_wheel.CHANNEL] = "candidate"
    if (options.follow_latest or options.nightly) and any(getattr(options, kind) is not None for kind in public_downloads.PINS):
        parser.error("--nightly 和 --follow-latest 不接受固定清单摘要")
    if options.insecure_downloads or options.verify_downloads or options.follow_latest or options.nightly:
        values[public_downloads.SWITCH] = "1" if options.insecure_downloads else "0"
    for kind, key in public_downloads.PINS.items():
        value = getattr(options, kind)
        if value is not None:
            if not re.fullmatch("[a-f0-9]{64}", value):
                raise ValueError(f"{key} 需要 64 位小写 SHA-256")
            if kind == "wheel":
                # A raw digest must never silently retarget an installed replay.
                versions = re.findall(rb"(?m)^[ \t]*UCM_DAILY_REPLAY_WHEEL[ \t]*=(.*)$", raw)
                if versions:
                    version = versions[0].strip().strip(b"\"'").decode("utf-8")
                    if len(versions) != 1 or wheel_catalog.pin(version) != value:
                        raise ValueError("已有固定 Wheel。请用 --pin-wheel VERSION 同时切换版本和清单，或 --follow-latest")
            values[key] = value
    if not values:
        parser.error("请指定要更新的配置项")
    # Explicit download settings supersede the old site-wide TLS exceptions. Remove
    # the assignments completely, since even an empty Git environment flag may apply.
    legacy = ("GIT_SSL_NO_VERIFY", "HARNESS_ALLOW_INSECURE_TLS") if public_downloads.SWITCH in values else ()
    if options.follow_latest or options.nightly:
        legacy += ("UCM_DAILY_REPLAY_WHEEL", public_downloads.PINS["wheel"])
    if options.nightly:
        legacy += ("UCM_CANDIDATE_MIRROR",)
        values.update(UCM_AUTO_BUILD="0", UCM_RC_PUBLISH="0")
    return values, legacy


def settings(target, *args):
    """Update selected host settings without putting proxy credentials in command arguments."""
    raw = private_settings(target)
    values, legacy = setting_changes(raw, args, lambda: plans.load(target.with_name("nightly.json")))
    save_settings(target, raw, values, remove=legacy)
    if "--nightly" in args:
        print("已切换到 Nightly。原定时器未变更，执行 tc02.sh check-nightly 可核对主机时间和定时配置。")
    if "--follow-latest" in args:
        print("已解除站点固定 Wheel，下一轮按上游提交选包。请先运行 python3 daily.py check。")
    print(f"已更新 {target} 的 " + "、".join(values) + "。下一次预检和服务启动时生效。")


def requested_models(active, args):
    """Keep --model for a single group. Explicit names cannot select a disabled case."""
    if not args:
        return {}
    if len(args) == 1 and Path(args[0]).is_absolute():
        if len(active) != 1:
            raise ValueError("--model 仅适用于当前启用一组的站点，多组请用 --case-model 编号=/绝对路径")
        return {active[0]: args[0]}
    selected = {}
    for item in args:
        name, _, directory = item.partition("=")
        if name not in active or name in selected or not Path(directory).is_absolute():
            raise ValueError("--case-model 需要唯一、已启用的用例编号和绝对目录")
        selected[name] = directory
    return selected


def check_bound_image(catalog, cfg, case, policies):
    current = cfg["cases"][case]
    slot = current["image"]
    try:
        pin, _ = images.pinned_spec(cfg["images"].get(slot))
        # No pull, device access, or network in the dependency probe.
        catalog.prepare(pin, None, current["profile"], cfg.get("mooncake_sha"))
        if policies[nightly.matrix.artifact(case, current)].get("master") == "managed":
            catalog.once(("master", pin), images.probe_master, pin)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f'{case} 请核对本机成品镜像 images["{slot}"]，{exc}') from exc
    return pin


def enrollment_policies(path, cfg, changes):
    """Use the service's input settings even if the upgrader was launched from a plain shell."""
    target = path.with_name("daily.env")
    keys = {nightly_wheel.CHANNEL, "UCM_DAILY_REPLAY_WHEEL", "UCM_CANDIDATE_MIRROR",
            "GIT_SSL_NO_VERIFY", "HARNESS_ALLOW_INSECURE_TLS", "UCM_AUTO_BUILD", "UCM_RC_PUBLISH",
            public_downloads.SWITCH, *public_downloads.PINS.values()}
    if target.exists() or target.is_symlink():
        raw = private_settings(target)
        env = {}
        for line in raw.decode("utf-8").splitlines():
            key, equal, value = line.partition("=")
            key = key.strip()
            if key in keys and equal:
                value = value.strip()
                if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
                    value = value[1:-1]
                env[key] = value
    else:
        raw = b""
        env = {key: os.environ[key] for key in keys if key in os.environ}
    if changes:
        values, removed = setting_changes(raw, changes, lambda: cfg)
        for key in removed:
            env.pop(key, None)
        env.update({key: values[key] for key in keys & values.keys()})
    if env.get("UCM_DAILY_REPLAY_WHEEL"):
        validate_pinned_scope(cfg)
    if "profile_set" in cfg and input_policy.nightly(cfg, env):
        return nightly_policies(cfg, env)
    return input_policy.validate(cfg, env)


def add_case(path, proposed, name, image, model, *changes):
    """Append a locally provisioned case without changing existing assignments or bindings."""
    site = plans.read(path)
    if site.get("version") != 2 or {"assignments", "assignments_file"} & site.keys():
        raise ValueError("--add-case 仅适用于未使用指派表的 v2 站点。已有指派表请在原表中维护用例")
    before = plans.site_config(site)
    active = nightly.matrix.enabled_cases(before)
    if name not in before["catalog"]:
        raise ValueError(f"{name} 不在当前测试套件中")
    if name in before["errors"]:
        raise ValueError(f"{name} 配置异常，{before['errors'][name]}")
    images.pinned_spec(image)
    row = before["cases"][name]
    alias, profile = row["image"], row["profile"]
    table, key = checkpoints.binding(profile)
    if alias in site.get("images", {}) and images.pinned_spec(site["images"][alias])[0] != image:
        raise ValueError(f'请核对 {path} 的 images["{alias}"]，不覆盖已有镜像')
    if key in site.get(table, {}) and site[table][key] != model:
        raise ValueError(f"请核对 {path} 的 {checkpoints.hint(profile)}，不覆盖已有模型")
    if name not in active:
        site["enabled_cases"] = [*active, name]
        site.setdefault("images", {}).setdefault(alias, image)
        checkpoints.bind(site, profile, model)
    elif row["model"] != model or images.pinned_spec(before["images"].get(alias))[0] != image:
        raise ValueError(f"{name} 已启用，不替换其模型或镜像")
    validate_enrollment(path, proposed, before, site, changes)


def unused_master_template(path, site, before):
    """Recognize only the unchanged placeholder seeded by the custom-directory installer."""
    local = path.with_name("mooncake.json")
    if path.parent == Path("/etc/ucm-daily") or site["mooncake"] != str(local):
        return False
    try:
        info = local.lstat()
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        return False
    plugin = before.get("artifacts", {}).get("mooncake", {})
    if not isinstance(plugin, dict) or plugin.get("master") not in (None, "managed"):
        return False
    if plugin.get("master") != "managed":
        for name in before["enabled_cases"]:
            row = before["cases"].get(name)
            if not row or nightly.matrix.artifact(name, row) == "mooncake":
                return False
    sample = (plans.ROOT / "deploy/daily/mooncake.example.json").read_bytes()
    return info.st_size == len(sample) and local.read_bytes() == sample


def site_plan(path, proposed, key, *changes):
    """Apply the ordered scope from a bundled site plan, never from an untrusted path."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", key):
        raise ValueError("无效站点清单名")
    site = plans.read(path)
    source = plans.ROOT / "config/sites" / (key + ".json")
    if not source.exists() and not source.is_symlink() and key == f"{site.get('environment')}-daily":
        source = plans.station_template(site["environment"])
    if not source.is_file() or source.is_symlink():
        raise ValueError("部署包没有该站点清单")
    plan = plans.read(source)
    require_production_site(plan)
    require_production_site(site)
    if "profile_set" in site and site["profile_set"] != plan.get("profile_set"):
        raise ValueError("站点清单不能切换运行配置集")
    if (site.get("version") != 2 or plan.get("version") != 2
            or {"assignments", "assignments_file"} & site.keys()):
        raise ValueError("站点清单只适用于没有指派表的 v2 站点")
    before = plans.site_config(site)
    target = plans.site_config(plan)
    if any(before[field] != target[field] for field in ("environment", "mode")):
        raise ValueError("站点环境或编排模式与清单不一致")
    if any(site.get("resources", {}).get(k) != v for k, v in plan.get("resources", {}).items()):
        raise ValueError("资源策略与清单不一致，不改变已部署策略")
    if not set(before["enabled_cases"]) <= set(target["enabled_cases"]):
        raise ValueError("站点清单不能停用已启用的用例")
    if ("mooncake" in site and plan.get("artifacts", {}).get("mooncake", {}).get("master") == "managed"
            and not unused_master_template(path, site, before)):
        raise ValueError("已有站点 Mooncake Master 配置，请先核对托管方式")
    # Existing models, images, source choices, mount points and wait windows are not replaced.
    for table in ("images", "models", "checkpoints", "artifacts"):
        for name, value in plan.get(table, {}).items():
            if site.setdefault(table, {}).setdefault(name, value) != value:
                raise ValueError(f"站点 {table}.{name} 与清单冲突，未覆盖")
    # Only explicit --site-plan can enroll a previously unbound station. validate_enrollment
    # rejects any change to an active case and probes every new binding before replacement.
    for field in ("execution_order", "profile_set"):
        if field in plan:
            site[field] = plan[field]
    site["enabled_cases"] = plan["enabled_cases"]
    validate_enrollment(path, proposed, before, site, changes, target=target)


def validate_enrollment(path, proposed, before, site, changes, *, target=None):
    """Check every consumer in scheduling order before the atomic site replacement."""
    active = nightly.matrix.enabled_cases(before)
    cfg = plans.site_config(site)
    selected = nightly.matrix.enabled_cases(cfg)
    if target is not None and selected != nightly.matrix.enabled_cases(target):
        missing = [name for name in target["enabled_cases"] if name not in selected]
        raise ValueError(f"测试开关与站点清单冲突，请核对 {', '.join(missing)} 的 tests 设置")
    for case in selected:
        if case in cfg["errors"]:
            raise ValueError(f"{case} 配置异常，{cfg['errors'][case]}")
        current = cfg["cases"][case]
        if target is not None and not current["profile"].get("performance", {}).get("functional", True):
            if target["cases"][case]["profile"].get("performance", {}).get("functional", True):
                raise ValueError(f"{case} 仅启用性能测试，站点清单要求功能测试，未覆盖 tests 设置")
        slot = current["image"]
        if case in active and (current != before["cases"][case]
                               or cfg["images"].get(slot) != before["images"].get(slot)):
            raise ValueError(f"新绑定还会影响 {case}，请为其配置独立的镜像或权重")
        added = nightly.matrix.artifact(case, current)
        policy = cfg.get("artifacts", {}).get(added, {})
        if added != "wheel" and case not in active and (not isinstance(policy, dict) or policy.get("source") != "release"):
            raise ValueError("站点需要显式指定插件的固定 Release 后才能追加用例")
    policies = enrollment_policies(path, cfg, changes)
    catalog = images.Catalog()
    for case in selected:
        current = cfg["cases"][case]
        pin = check_bound_image(catalog, cfg, case, policies)
        hint = f"请核对 {path} 的 {checkpoints.hint(current['profile'])} 或 --add-case 的模型目录"
        resolved, size = preflight.check_model(current, case, hint)
        print(f"{case} 模型和镜像核对通过，TP={resolved['tensor_parallel_size']} "
              f"DP={resolved.get('data_parallel_size', 1)}，权重 {size / 2**30:.2f} GiB，{pin}")
    if site == plans.read(path):
        Path(proposed).write_bytes(path.read_bytes())
    else:
        with Path(proposed).open("x", encoding="utf-8") as stream:
            json.dump(site, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    print(f"站点计划 {cfg['environment']} {cfg['mode']}，执行顺序 {' → '.join(selected)}")


def check_upgrade(path, proposed, *args):
    """Validate every changed binding against the incoming plan before writing anything."""
    site = plans.read(path)
    if args[:1] == ("--follow-latest",):
        setting_changes(b"", args[:1], lambda: site)
        args = args[1:]
    if site.get("version") != 2:
        if args:
            raise ValueError("--model 适用于版本 2 的站点，旧版 cases 请按原清单维护")
        return
    cfg = plans.site_config(site)
    active = nightly.matrix.enabled_cases(cfg)
    updates = requested_models(active, args)
    policies = input_policy.validate(cfg, os.environ)
    for name in active:
        if name in cfg["errors"]:
            raise ValueError(f"{name} 配置异常，{cfg['errors'][name]}")
    if updates:
        for name, target in updates.items():
            checkpoints.bind(site, cfg["cases"][name]["profile"], target)
        resolved = plans.site_config(site)
        # One API model may be shared. Never rebind another group by accident.
        for name, orig in cfg["cases"].items():
            now = resolved["cases"].get(name)
            if now is None:
                raise ValueError(f"{name} 配置异常，{resolved['errors'].get(name)}")
            if now["model"] != updates.get(name, orig["model"]):
                raise ValueError(f"该更新还会影响 {name}。共享同一模型时请分别声明 checkpoint.id 或同时指定相同路径")
        cfg = resolved
    catalog = images.Catalog()
    for name in active:
        row = cfg["cases"][name]
        if policies[nightly.matrix.artifact(name, row)]["source"] == "release":
            check_bound_image(catalog, cfg, name, policies)
        elif not checkpoints.inspect_headers(row) and name not in updates:
            continue
        flag = "--model " if len(active) == 1 else f"--case-model {name}="
        hint = f'请给升级命令加 {flag}权重绝对目录，或修改 {path} 的 {checkpoints.hint(row["profile"])}'
        case, size = preflight.check_model(row, name, hint)
        print(f"{name} 核对通过，{row['model']}，{case['model_variant']}，"
              f"TP={case['tensor_parallel_size']}，权重 {size / 2**30:.2f} GiB")
    if updates:
        with Path(proposed).open("x", encoding="utf-8") as stream:
            json.dump(site, stream, ensure_ascii=False, indent=2)
            stream.write("\n")


def init_tc02(target, image, model, trial=None, fraction=None, minimum=None):
    """Bind the first deployment to the enabled case without changing an existing site."""
    if target.exists():
        raise ValueError(f"Existing {target} left untouched. Review enabled_cases and image pins.")
    if not Path(model).is_absolute():
        raise ValueError("Use an absolute host model path")
    site = site_template(trial, fraction, minimum)
    name, _, original = bootstrap_case(site)
    site["images"][original["image"]] = image
    checkpoints.bind(site, original["profile"], model)
    cfg = plans.site_config(site)
    row = cfg["cases"][name]
    preflight.resolve(name, model, row.get("devices", cfg["defaults"]["devices"]),
                      variant=row["variant"], profile=row["profile"])
    if not checkpoints.indexed(row["profile"]):
        preflight.check_weights(model, check_headers=checkpoints.inspect_headers(row))
    images.prepare_case(cfg, name, images.Catalog())
    with target.open("x", encoding="utf-8") as stream:
        json.dump(site, stream, indent=2)
        stream.write("\n")


def verify(path, action="manual"):
    try:
        cfg = plans.load(path, tolerant=True)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"请检查 {path}，{exc}") from None
    selected = nightly.matrix.enabled_cases(cfg)
    mode = plans.execution_mode(cfg)
    source = "指派 strategy" if cfg.get("assignment", {}).get("source") == "assignments" else "mode"
    print(f"已启用 {', '.join(selected)}，编排模式 {mode}，配置来自 {path} 的 {source}。")
    policy = os.getenv("UCM_NOTIFY_WHEN", "failure")
    if action == "drill" and policy != "always":
        raise ValueError(f"收件演练需要在 {ENV_FILE} 设置 UCM_NOTIFY_WHEN=always 并配置通知凭据")
    if action == "drill" and channels.channel(os.environ).delivered != "confirmed":
        raise ValueError("收件演练需要可确认送达的通知渠道")
    if action == "check":
        # Let nightly --check collect ordinary environment and resource problems together.
        if os.getenv("UCM_RC_PUBLISH", "0") != "0" or os.getenv("UCM_AUTO_BUILD", "0") != "0":
            validate_site(os.environ, mode)
        return
    # Case errors belong to the batch. A broken case must never suppress ready peers.
    validate_site(os.environ, mode, check_notification=action == "drill")
    print(f"站点执行配置已核对。通知策略 {policy}。")


if __name__ == "__main__":
    try:
        action, filename, *args = sys.argv[1:]
        {"defaults": install_defaults, "site-inputs": site_inputs, "seed-site": seed_site, "verify": verify, "configure": configure, "settings": settings,
         "check-upgrade": check_upgrade, "add-case": add_case, "site-plan": site_plan, "github-read": github_read,
         "github-dispatch": github_dispatch, "nightly-window": nightly_window,
         "init": init_tc02, "inputs": inputs}[action](Path(filename), *args)
    except Problems as exc:
        for issue in exc.issues:
            print("  - " + issue, file=sys.stderr)
        sys.exit(2)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc) if isinstance(exc, ValueError) else type(exc).__name__) from None
