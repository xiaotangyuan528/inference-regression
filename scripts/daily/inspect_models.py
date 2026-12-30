"""Read the suite's actual checkpoint requirements without running a service or allocating NPUs."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import manual_trial
import checkpoints
import plans
import preflight


def configuration(environment, site=None, model_root=None, *, enabled=False):
    # Only an explicit --enabled follows the station assignment. Never import its executables or credentials.
    spec = dict(version=2, mode="script", environment=environment)
    path = site or (preflight.SITE if model_root is None and preflight.SITE.exists() else None)
    if enabled and path is None:
        template = plans.station_template(environment)
        if template.is_file():
            path = template
    if path is not None:
        settings = plans.read(path)
        if settings.get("environment") != environment:
            raise ValueError(f"{path} 与 {environment} 不符，请核对站点或显式指定 --model-root")
        spec.update({k: settings[k] for k in ("model_root", "models", "checkpoints", "profile_set") if k in settings})
        if enabled:
            fields = ("enabled_cases", "assignments", "assignments_file", "station", "mode",
                      "execution_order", "resources", "defaults", "tests")
            spec.update({k: settings[k] for k in fields if k in settings})
    if model_root is not None:
        spec.pop("models", None)
        spec.pop("checkpoints", None)
        spec["model_root"] = str(model_root)
    return plans.site_config(spec)


def inspect_folder(folder):
    files = []
    size = preflight.check_weights(folder, check_headers=True, inventory=files)
    return len(files), size


def inspect(cfg, *, enabled=False):
    # The same DeepSeek directory serves two engines. Validate both profiles, scan headers only once.
    checked = {}
    ready = 0
    names = cfg["enabled_cases"] if enabled else sorted(cfg["catalog"])
    for name in names:
        try:
            if name in cfg["errors"]:
                raise ValueError(cfg["errors"][name])
            row = {**cfg["defaults"], **cfg["cases"][name]}
            profile = row["profile"]
            folder = Path(row["model"])
            # Discovery is useful for inventory. A batch mounts the exact resolved path.
            if not enabled and row["model_source"].startswith("model_root/"):
                folder = manual_trial.trial_checkpoint(row, None)
            else:
                preflight.check_model(row, name, f"请在 {checkpoints.hint(profile)} 指定完整模型目录")
            folder = folder.resolve()
            if folder not in checked:
                checked[folder] = inspect_folder(folder)
            count, size = checked[folder]
            fmt = profile.get("weight_format") or profile.get("quantization") or row["variant"]
            if row["variant"] != "default":
                fmt = row["variant"]
            print(f"{name} MODEL=ready 路径={folder} 格式={fmt} 文件={count} 权重={size / 2**30:.2f} GiB")
            ready += 1
        except (ValueError, OSError, KeyError, TypeError, RuntimeError) as exc:
            print(f"{name} MODEL=incomplete {exc}")
    total = len(names)
    ok = total > 0 and ready == total
    print(f"MODEL_CHECK={'ready' if ok else 'incomplete'} CASES={ready}/{total} MODELS={len(checked)}")
    print("已检查模型配置、分词器、分片及文件头。未校验全部权重数据，未试跑推理。")
    return 0 if ok else 2


def main(argv=None):
    parser = argparse.ArgumentParser(description="只读检查整个套件的权重，包括未启用的用例")
    parser.add_argument("environment")
    parser.add_argument("--enabled", action="store_true", help="仅检查清单中启用的用例，默认仍检查整个套件")
    paths = parser.add_mutually_exclusive_group()
    paths.add_argument("--site", type=Path, help="读取站点 JSON 的模型路径，默认使用已安装的站点")
    paths.add_argument("--model-root", type=Path, help="改用此根目录，忽略站点路径")
    args = parser.parse_args(argv)
    cfg = configuration(args.environment, args.site, args.model_root, enabled=args.enabled)
    return inspect(cfg, enabled=args.enabled)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, TypeError, KeyError) as error:
        print(f"MODEL_CHECK=incomplete {error}", file=sys.stderr)
        sys.exit(2)
