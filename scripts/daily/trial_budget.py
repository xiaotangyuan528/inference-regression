"""Calculate shared vLLM memory for one run without changing the site configuration."""
import json
import math
from pathlib import Path
import re
import subprocess
import sys

# This module is also a standalone manual launcher with no environment bootstrap.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
import ascend_devices


def choose(info, row, reserve_gib):
    """Use one coherent snapshot. Cap the group at the smallest free HBM minus headroom."""
    profile = row["profile"]
    policy = profile.get("npu_policy", {})
    if (row.get("exclusive") is not False or policy.get("exclusive") is not False
            or profile["engine"] != "vllm_ascend"):
        raise ValueError("自动显存预算仅用于共享 vLLM 试跑")
    if type(reserve_gib) is not int or reserve_gib < 1:
        raise ValueError("TC02_HBM_RESERVE_GIB 需为正整数")
    # The configured fraction is a ceiling for this observation, not an admission
    # threshold yet. Keep health, PID, site, model family and case floor checks.
    measure = dict(profile, npu_policy={"exclusive": False})
    observed = ascend_devices.device_snapshot(info, dict(row, profile=measure))
    totals = set(observed["totalHBMmb"].values())
    if len(totals) != 1:
        raise ValueError("同一 TP 组每卡 HBM 总量不同，无法使用统一预算")
    total = totals.pop()
    free = observed["freeHBMmb"]
    limiting = min(free, key=free.get)
    reserve = reserve_gib * 1024
    target = (free[limiting] - reserve) // 1024 * 1024
    cap = policy["gpu_memory_utilization"]
    # Round down before converting to the engine flag. Never round up into the reserve.
    fraction = min(cap, (target * 1_000_000 // total) / 1_000_000)
    budget = math.ceil(total * fraction)
    floor = row["min_free_hbm_mb"]
    if budget < floor or budget + reserve > free[limiting]:
        raise ValueError(f"NPU {limiting} 剩余 {free[limiting]} MiB，预留 {reserve} MiB 后"
                         f"可用预算低于用例下限 {floor} MiB。请等显存释放后重试")
    return dict(limitingDevice=limiting, totalMiB=total, freeMiB=free, reserveMiB=reserve,
                budgetMiB=budget, minFreeMiB=budget + reserve, utilization=fraction, cap=cap)


def reserve_gib(row, env):
    reserve = env.get("UCM_SHARED_HBM_RESERVE_GIB")
    if not reserve or row.get("exclusive", True) or row["profile"]["engine"] != "vllm_ascend":
        return None
    if not re.fullmatch(r"[1-9][0-9]{0,4}", reserve):
        raise ValueError("UCM_SHARED_HBM_RESERVE_GIB 需填写正整数")
    return int(reserve)


def apply(row, env):
    """Bind the measured budget before staging a plan, and retain the floor for the launch recheck."""
    reserve = reserve_gib(row, env)
    if reserve is None:
        return None
    try:
        info = subprocess.check_output(["npu-smi", "info"], text=True, timeout=30, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("共享预算无法读取 npu-smi info，请检查驱动") from exc
    result = choose(info, row, reserve)
    policy = dict(row["profile"]["npu_policy"], gpu_memory_utilization=result["utilization"])
    row.update(profile=dict(row["profile"], npu_policy=policy),
               min_free_hbm_mb=result["minFreeMiB"], gpu_memory_utilization=result["utilization"])
    print(f"共享预算依据 NPU {result['limitingDevice']}，每卡预算 {result['budgetMiB']} MiB，"
          f"预留 {result['reserveMiB']} MiB，启动前至少空闲 {result['minFreeMiB']} MiB",
          file=sys.stderr, flush=True)
    return result


def prepare(destination, reserve):
    import tc02_site
    if not re.fullmatch(r"[1-9][0-9]{0,4}", reserve):
        raise ValueError("TC02_HBM_RESERVE_GIB 需填写正整数，默认预留 8 GiB")
    _, cfg, case = tc02_site.bootstrap_case(tc02_site.site_template("--shared"))
    row = {**cfg["defaults"], **case}
    info = subprocess.check_output(["npu-smi", "info"], text=True, timeout=30)
    result = choose(info, row, int(reserve))
    with Path(destination).open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
    device = result["limitingDevice"]
    print(f"自动预算依据 NPU {device}，最低空闲 {result['freeMiB'][device]} MiB，"
          f"每卡预算 {result['budgetMiB']} MiB，预留至少 {result['reserveMiB']} MiB，"
          f"启动前每卡至少空闲 {result['minFreeMiB']} MiB，详情见 {destination}", file=sys.stderr)
    # Machine-readable inputs for both preflight and the temporary site.
    print(result["utilization"])
    print(result["minFreeMiB"])


if __name__ == "__main__":
    try:
        prepare(*sys.argv[1:])
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"自动显存预算计算失败，{exc}")
