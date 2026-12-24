"""Calculate the shared engine memory ceiling for one run without changing the site configuration."""
import json
import math
from pathlib import Path
import re
import subprocess
import sys

# This module is also a standalone manual launcher with no environment bootstrap.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tasks/daily"))
import ascend_devices
import npu_policy


def choose(info, row, reserve_gib):
    """Use one coherent snapshot. Cap the group at the smallest free HBM minus headroom."""
    profile = row["profile"]
    policy = profile.get("npu_policy", {})
    if (row.get("exclusive") is not False or policy.get("exclusive") is not False
            or profile["engine"] not in npu_policy.BUDGETS):
        raise ValueError("自动显存预算仅用于已配置引擎的共享试跑")
    if type(reserve_gib) is not int or reserve_gib < 1:
        raise ValueError("TC02_HBM_RESERVE_GIB 需为正整数")
    # The configured fraction is a ceiling for this observation, not an admission
    # threshold yet. Keep health, PID, site, model family and case floor checks.
    measure = dict(profile, npu_policy={"exclusive": False})
    observed = ascend_devices.device_snapshot(info, dict(row, profile=measure))
    totals = set(observed["totalHBMmb"].values())
    if len(totals) != 1:
        raise ValueError("同一 TP 组每卡 HBM 总量不同，无法使用统一预算")
    return calculate(row, totals.pop(), observed["freeHBMmb"], reserve_gib * 1024)


def calculate(row, total, free, reserve):
    """Use assigned device order to break ties, including after JSON key sorting."""
    policy = row["profile"]["npu_policy"]
    ids = row["devices"].split(",")
    if (row.get("exclusive") is not False or policy.get("exclusive") is not False
            or row["profile"]["engine"] not in npu_policy.BUDGETS
            or type(total) is not int or total <= 0 or type(reserve) is not int
            or reserve <= 0 or reserve % 1024 or not isinstance(free, dict)
            or set(ids) != set(free) or len(ids) != len(free)
            or any(type(m) is not int or not 0 < m <= total for m in free.values())):
        raise ValueError("Invalid shared HBM allocation inputs")
    limiting = min(ids, key=free.get)
    target = (free[limiting] - reserve) // 1024 * 1024
    field, _ = npu_policy.BUDGETS[row["profile"]["engine"]]
    cap = policy[field]
    # SGLang samples free memory after communication initializes. Use the least free
    # device as the host estimate. vLLM instead sizes its budget against total HBM.
    ascend_devices.check_balance(free, policy)
    available = field == "mem_fraction_static"
    basis = free[limiting] if available else total
    fraction = min(cap, (target * 1_000_000 // basis) / 1_000_000)
    budget = math.floor(basis * fraction / 1024) * 1024 if available else math.ceil(total * fraction)
    floor = row["min_free_hbm_mb"]
    if budget < floor or budget + reserve > free[limiting]:
        raise ValueError(f"NPU {limiting} 剩余 {free[limiting]} MiB，预留 {reserve} MiB 后"
                         f"可用预算低于用例下限 {floor} MiB。请等显存释放后重试")
    minimum = budget + reserve
    if available:
        # Require enough free HBM for both the estimated static pool and its headroom
        # even if the free-memory check is repeated after a long image build.
        minimum = max(minimum, math.ceil(round(budget / fraction, 7)),
                      math.ceil(round(reserve / (1 - fraction), 7)))
    return dict(limitingDevice=limiting, totalMiB=total, freeMiB=free, reserveMiB=reserve,
                budgetMiB=budget, minFreeMiB=minimum, utilization=fraction, cap=cap)


def reserve_gib(row, env):
    reserve = env.get("UCM_SHARED_HBM_RESERVE_GIB")
    profile = row["profile"]
    if not reserve or row.get("exclusive", True) or "npu_policy" not in profile:
        return None
    if not re.fullmatch(r"[1-9][0-9]{0,4}", reserve):
        raise ValueError("UCM_SHARED_HBM_RESERVE_GIB 需填写正整数")
    return int(reserve)


def bind(row, result):
    field, _ = npu_policy.BUDGETS[row["profile"]["engine"]]
    policy = {**row["profile"]["npu_policy"], field: result["utilization"]}
    return {**row, "profile": dict(row["profile"], npu_policy=policy), "shared_hbm": result,
            "min_free_hbm_mb": result["minFreeMiB"], field: result["utilization"]}


def replay(row, observed):
    """Rebuild the effective plan from the original site ceiling and archived sample only."""
    if not isinstance(observed, dict):
        raise ValueError("Missing shared HBM observation")
    expected = calculate(row, observed.get("totalMiB"), observed.get("freeMiB"), observed.get("reserveMiB"))
    if json.dumps(observed, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError("Shared HBM observation conflicts with the resource policy")
    return bind(row, expected)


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
    row.update(bind(row, result))
    print(f"共享预算依据 NPU {result['limitingDevice']}，每卡预算 {result['budgetMiB']} MiB，"
          f"预留 {result['reserveMiB']} MiB，启动前至少空闲 {result['minFreeMiB']} MiB",
          file=sys.stderr, flush=True)
    return result


def allocate(row, env, *, observations=None):
    """Freeze one case's runtime limits. Physical ownership stays with the Docker host lock."""
    selected = dict(row)
    budget = apply(selected, env)
    if budget and observations is not None:
        observations.setdefault("sharedHbm", {})[row["profile"]["id"]] = budget
    return selected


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
