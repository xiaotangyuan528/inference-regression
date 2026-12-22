"""Bind the installation's two non-secret paths once. No shell sourcing or unit interpolation."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

DEFAULT_ROOT = Path("/opt/inference-regression")
DEFAULT_SITE = Path("/etc/ucm-daily")
UNITS = ("kvclient-daily.service", "kvclient-daily.timer", "kvclient-master.service")
ROOT = Path(__file__).resolve().parents[2]


def check_path(path):
    path = Path(path)
    if (not re.fullmatch(r"/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+", str(path))
            or ".." in path.parts or path.resolve() != path
            or (path.exists() and not path.is_dir())):
        raise ValueError(f"部署目录必须为绝对路径，不含空格、符号链接或特殊字符。请核对 {path}")
    return path


def marker(root):
    return root / ".daily-deps" / "layout.json"


def saved(root):
    path = marker(root)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("请核对部署路径，.daily-deps 和 layout.json 不能使用符号链接")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > 4096:
        raise ValueError("部署路径信息无效")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("root") != str(root) or not isinstance(data.get("site"), str):
        raise ValueError("已固定的部署目录与当前目录不符")
    return check_path(data["site"])


def site_dir(root=ROOT):
    # The installed marker, not an inherited shell variable, governs subsequent runs.
    return saved(root) or DEFAULT_SITE


def layout(root, env):
    original = saved(root)
    requested = check_path(env.get("UCM_INSTALL_ROOT", root if original else DEFAULT_ROOT))
    site = check_path(env.get("UCM_SITE_DIR", original or DEFAULT_SITE))
    if (root != requested or site == root or root in site.parents or site in root.parents
            or original is not None and site != original):
        raise ValueError("框架目录与配置目录必须分开，且与首次安装设置一致")
    if original is None and (site != DEFAULT_SITE or requested != DEFAULT_ROOT):
        if (DEFAULT_SITE / "nightly.json").exists() or (site / "nightly.json").exists():
            raise ValueError("已存在部署配置，不自动迁移或覆盖，请使用原安装路径")
        if site.exists() and any(site.iterdir()):
            raise ValueError("首次部署需要专用的空配置目录")
    return site


def bind(root, site):
    nightly = os.getenv("UCM_INSTALL_NIGHTLY") == "1"
    if saved(root) == site or (not nightly and (root, site) == (DEFAULT_ROOT, DEFAULT_SITE)):
        return
    dest = marker(root)
    dest.parent.mkdir(mode=0o700, exist_ok=True)
    with dest.open("x", encoding="utf-8") as stream:
        data = dict(root=str(root), site=str(site))
        if nightly:
            data["schedule"] = "nightly"
        json.dump(data, stream)
        stream.write("\n")


def render(root, site, unit):
    if unit not in UNITS:
        raise ValueError("Unknown unit")
    if unit == "kvclient-daily.timer" and saved(root) == site:
        if json.loads(marker(root).read_bytes()).get("schedule") == "nightly":
            unit = "kvclient-nightly.timer"
    template = (root / "deploy" / "daily" / unit).read_text(encoding="utf-8")
    paths = {str(DEFAULT_ROOT): str(root), str(DEFAULT_SITE): str(site)}
    return re.sub("|".join(map(re.escape, paths)), lambda match: paths[match.group()], template)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("site", "bind", "render", "verify"))
    parser.add_argument("unit", nargs="?", choices=UNITS)
    args = parser.parse_args()
    site = layout(ROOT, os.environ)
    if args.action == "site":
        print(site)
    elif args.action == "bind":
        bind(ROOT, site)
    else:
        rendered = render(ROOT, site, args.unit)
        if args.action == "render":
            sys.stdout.write(rendered)
        else:
            installed = Path("/etc/systemd/system") / args.unit
            if installed.is_symlink() or installed.read_bytes() != rendered.encode("utf-8"):
                raise ValueError(f"{installed} 与当前站点路径或模板不一致")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
