"""Read the suite's actual checkpoint requirements without running a service or allocating NPUs."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import manual_trial
import plans
import preflight


def configuration(environment, site=None, model_root=None):
    # Never take task selection, executable paths, credentials or a different suite from the station.
    spec = dict(version=2, mode="script", environment=environment)
    if model_root is not None:
        spec["model_root"] = str(model_root)
    elif site is not None or preflight.SITE.exists():
        path = site or preflight.SITE
        settings = plans.read(path)
        if settings.get("environment") != environment:
            raise ValueError(f"{path} 与 {environment} 不符，请核对站点或显式指定 --model-root")
        spec.update({k: settings[k] for k in ("model_root", "models", "checkpoints") if k in settings})
    return plans.site_config(spec)


def inspect_folder(folder):
    files = []
    size = preflight.check_weights(folder, check_headers=True, inventory=files)
    return len(files), size


def check_neighbor(row):
    """Explain an adjacent C8 export without ever selecting it for a W8A8 trial."""
    folder = Path(row["model"])
    if row["profile"].get("weight_format") != "modelslim" or not folder.name.lower().endswith("-w8a8"):
        return
    other = folder.with_name(folder.name + "c8")
    if other.is_symlink() or not other.is_dir():
        return
    try:
        preflight.check_model(dict(row, model=str(other)), row["profile"]["id"], "")
        reason = "基础规格相符，未选择该目录"
    except (ValueError, OSError, KeyError, TypeError, RuntimeError) as exc:
        reason = str(exc).splitlines()[0]
    print(f"候选目录 {other}，仅对照，不替换当前权重。{reason}")


def inspect(cfg):
    # The same DeepSeek directory serves two engines. Validate both profiles, scan headers only once.
    checked = {}
    ready = 0
    for name in sorted(cfg["catalog"]):
        try:
            if name in cfg["errors"]:
                raise ValueError(cfg["errors"][name])
            row = cfg["cases"][name]
            profile = row["profile"]
            check_neighbor(row)
            folder = Path(row["model"])
            if row["model_source"].startswith("model_root/"):
                folder = manual_trial.trial_checkpoint(row, None)
            else:
                preflight.check_model(row, name, "请核对站点的模型目录")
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
    total = len(cfg["catalog"])
    ok = total > 0 and ready == total
    print(f"MODEL_CHECK={'ready' if ok else 'incomplete'} CASES={ready}/{total} MODELS={len(checked)}")
    print("已检查模型配置、分词器、分片及文件头。未校验全部权重数据，未试跑推理。")
    return 0 if ok else 2


def main(argv=None):
    parser = argparse.ArgumentParser(description="只读检查整个套件的权重，包括未启用的用例")
    parser.add_argument("environment")
    paths = parser.add_mutually_exclusive_group()
    paths.add_argument("--site", type=Path, help="读取站点 JSON 的模型路径，默认使用已安装的站点")
    paths.add_argument("--model-root", type=Path, help="改用此根目录，忽略站点路径")
    args = parser.parse_args(argv)
    return inspect(configuration(args.environment, args.site, args.model_root))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, TypeError, KeyError) as error:
        print(f"MODEL_CHECK=incomplete {error}", file=sys.stderr)
        sys.exit(2)
