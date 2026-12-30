"""Read-only Ascend admission and release observations. Ownership remains under the host flock."""
import math
import re
from pathlib import Path
import subprocess
import time

import npu_policy


# 910B: "0 910B3 | OK", 950: "0 | Ascend950PR | OK". A process has
# a numeric PID in the next column, with a chip number only on 910B.
_DEVICE = re.compile(r"^\|\s*(\d+)(?:\s*\|\s*|\s+)([A-Za-z0-9_.-]+)\s*\|\s*([^\s|]+)", re.M)
_PROCESS = re.compile(r"^\|\s*(\d+)(?:\s+\d+)?\s*\|\s*([1-9]\d*)\s*\|\s*[^|]+\|\s*\d+\s*\|")


def check_balance(free, policy):
    """SGLang checks min free across TP ranks against each local free value at startup."""
    if "mem_fraction_static" in policy and free and min(free.values()) * 10 < max(free.values()) * 9:
        raise ValueError("SGLang TP 组显存不均衡，最少可用显存不足最多的 90%"
                         f"（{min(free.values())} / {max(free.values())} MiB）。请等显存释放后重试")


def required_hbm(total, minimum, policy):
    # Only vLLM sizes its pool against total HBM. SGLang uses available HBM.
    return max(minimum, math.ceil(total * policy.get("gpu_memory_utilization", 0)))


def snapshot(info, ids, minimum, policy=None):
    """Read free HBM and host PIDs from the same npu-smi sample, including the 26.x PID column."""
    policy = policy or {}
    npu_policy.validate(policy)
    exclusive = policy.get("exclusive", True)
    idle = set(re.findall(r"No running processes found in NPU\s+(\d+)\b", info))
    pids = {device: set() for device in ids}
    stats = {}
    current = None
    for line in info.splitlines():
        proc = _PROCESS.match(line)
        if proc:
            if proc[1] in pids:
                pids[proc[1]].add(int(proc[2]))
            current = None
            continue
        head = _DEVICE.match(line)
        if head:
            current = head[1] if head[3] == "OK" else None
        elif current is not None:
            hbm = re.search(r"(\d+)\s*/\s*(\d+)\s*\|\s*$", line)
            if hbm:
                total, used = int(hbm[2]), int(hbm[1])
                if current in ids and (current in stats or not 0 <= used < total):
                    raise ValueError(f"NPU {current} HBM 数据无效或重复")
                stats[current] = (total - used, total)
                current = None
    free = {}
    problems = []
    for device in ids:
        if device not in stats:
            problems.append(f"NPU {device} 健康异常或 HBM 信息缺失")
            continue
        free[device], total = stats[device]
        # A conservative admission check. The engine measures its own usable memory at startup.
        required = required_hbm(total, minimum, policy)
        if free[device] < required:
            problems.append(f"NPU {device} 剩余 {free[device]} MB，需要 {required} MB")
        if (device in idle) == bool(pids[device]):
            problems.append(f"NPU {device} 进程表缺失或冲突")
        elif exclusive and pids[device]:
            problems.append(f"NPU {device} 有 {len(pids[device])} 个进程，独占模式要求空闲")
    if problems:
        raise ValueError("；".join(problems))
    check_balance(free, policy)
    return dict(freeHBMmb=free, totalHBMmb={i: stats[i][1] for i in ids},
                cardModels=card_models(info, ids), exclusive=exclusive,
                devicePids={device: sorted(values) for device, values in pids.items()})


def cards(info, ids, minimum):
    """Legacy model probes always require idle devices."""
    return snapshot(info, ids, minimum)["freeHBMmb"]


def card_models(info, ids):
    models = {k: name for k, name, health in _DEVICE.findall(info) if health == "OK"}
    return {i: models.get(i, "unknown") for i in ids}


def card_family_matches(models, row):
    family = row.get("card_family")
    if family is None:
        return True
    names = [models.get(i) for i in row["devices"].split(",")]
    # One homogeneous family per local TP group, with optional vendor prefix in npu-smi.
    return (all(isinstance(name, str) for name in names) and len(set(names)) == 1
            and re.fullmatch(r"(?:Ascend)?" + re.escape(family) + r"[A-Za-z0-9_.-]*", names[0], re.I) is not None)


def device_snapshot(info, row, *, releasing=False):
    policy = row.get("profile", {}).get("npu_policy", {})
    if row.get("exclusive", True) is not policy.get("exclusive", True):
        raise ValueError("站点与用例的 NPU 共享策略不一致")
    ids = row["devices"].split(",")
    if releasing and policy.get("exclusive") is False:
        data = snapshot(info, ids, 0, {"exclusive": False})
    else:
        data = snapshot(info, ids, row["min_free_hbm_mb"], policy)
    if not card_family_matches(data["cardModels"], row):
        raise ValueError(f'请核对设备与环境，要求同型号 {row["card_family"]} 系列，实际 {data["cardModels"]}')
    expected = row.get("card_model")
    if expected and any(model != expected for model in data["cardModels"].values()):
        raise ValueError(f"分配卡型号与 {expected} 不一致，请核对 resources.card_model")
    return data


def wait_for_hbm(row, released, *, timeout=60):
    """Allow idle cards from the previous container to reclaim HBM before the normal admission check."""
    if (row.get("exclusive", True) or released.get("status") != "observed"
            or released.get("containerRemoved") is not True or released.get("exclusive") is not False):
        return None
    # The previous case owns its release evidence. Never rewrite it or wait for a peer's PID.
    policy = row["profile"].get("npu_policy", {})
    targets = {}
    for device in row["devices"].split(","):
        if released.get("devicePids", {}).get(device) != []:
            continue
        target = required_hbm(released["totalHBMmb"][device], row["min_free_hbm_mb"], policy)
        if released["freeHBMmb"][device] < target:
            targets[device] = target
    if not targets:
        return None

    started = time.monotonic()
    deadline = started + timeout
    name = row["profile"]["id"]
    print(f"HBM_HANDOFF=waiting CASE={name} NPU={','.join(targets)} "
          f"MIN_FREE_MB={min(released['freeHBMmb'][d] for d in targets)} TIMEOUT={timeout}s", flush=True)
    polls = 0
    sample = released
    state = "timeout"
    while (remaining := deadline - time.monotonic()) > 0:
        info = subprocess.check_output(["npu-smi", "info"], text=True, timeout=min(30, remaining),
                                       stderr=subprocess.DEVNULL)
        sample = device_snapshot(info, row, releasing=True)
        polls += 1
        pending = [d for d in targets if sample["freeHBMmb"][d] < targets[d]]
        if not pending:
            state = "ready"
            break
        if any(sample["devicePids"][d] for d in pending):
            state = "busy"
            break
        time.sleep(max(0, min(2, deadline - time.monotonic())))
    # An initial dynamic target can become stale. The next case still remeasures its own
    # budget and must pass the unmodified health, process, reserve and admission checks.
    elapsed = round(time.monotonic() - started, 3)
    free = {d: sample["freeHBMmb"][d] for d in targets}
    print(f"HBM_HANDOFF={state} CASE={name} MIN_FREE_MB={min(free.values())} "
          f"POLLS={polls} ELAPSED={elapsed}s", flush=True)
    return dict(status=state, polls=polls, elapsedSeconds=elapsed, targetMB=targets, freeHBMmb=free)


def valid_observations(before, after, devices, policy, minimum=0):
    """Recheck saved device evidence without querying the live host or claiming other people's PIDs."""
    if not isinstance(before, dict) or not isinstance(after, dict) or not isinstance(policy, dict):
        return False
    exclusive = policy.get("exclusive", True)
    if (type(exclusive) is not bool or after.get("status") != "observed"
            or after.get("containerRemoved") is not True or not devices
            or len(set(devices)) != len(devices) or any(not re.fullmatch(r"0|[1-9]\d*", d) for d in devices)):
        return False
    try:
        npu_policy.validate(policy)
        for sample in (before, after):
            if sample["exclusive"] is not exclusive:
                return False
            for field in ("cardModels", "totalHBMmb", "freeHBMmb", "devicePids"):
                if not isinstance(sample[field], dict) or set(sample[field]) != set(devices):
                    return False
            for device in devices:
                model, total = sample["cardModels"][device], sample["totalHBMmb"][device]
                free, pids = sample["freeHBMmb"][device], sample["devicePids"][device]
                if (not isinstance(model, str) or not model or model == "unknown"
                        or model != before["cardModels"][device] or type(total) is not int or total <= 0
                        or total != before["totalHBMmb"][device] or type(free) is not int or not 0 <= free <= total
                        or not isinstance(pids, list) or any(type(pid) is not int or pid < 1 for pid in pids)
                        or len(set(pids)) != len(pids) or (exclusive and pids)
                        or not set(pids).issubset(before["devicePids"][device])):
                    return False
                # An existing shared process can allocate more memory while the trial is running.
                # A later case always receives a fresh admission check.
                if (exclusive or sample is before) and free < required_hbm(total, minimum, policy):
                    return False
        check_balance(before["freeHBMmb"], policy)
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    return True


def verified_session_resources(entry, profile, exclusive, budget=None):
    """Only inspect a session after verifying its index and real run identity with verify_case."""
    policy = profile.get("npu_policy", {})
    if policy.get("exclusive", True) is not exclusive:
        return False
    path = Path(entry["session"]) / "physical-npus.txt"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
        return False
    devices = path.read_text().strip().split(",")
    minimum = 0
    if budget is not None:
        import trial_budget
        if (exclusive is not False or not isinstance(budget, dict)
                or set(entry["resources"]["totalHBMmb"].values()) != {budget["totalMiB"]}):
            return False
        field, _ = npu_policy.BUDGETS[profile["engine"]]
        ceiling = {**policy, field: budget["cap"]}
        npu_policy.validate(ceiling)
        row = dict(devices=",".join(devices), exclusive=False, min_free_hbm_mb=1,
                   profile=dict(profile, npu_policy=ceiling))
        effective = trial_budget.replay(row, budget)
        if effective["profile"] != profile:
            return False
        minimum = effective["min_free_hbm_mb"]
    return (len(devices) == profile.get("npu_count", len(devices))
            and valid_observations(entry.get("resources"), entry.get("release"), devices, policy, minimum))


def container_present(run):
    containers = subprocess.check_output(
        ["docker", "ps", "-aq", "--filter", "label=kvclient.daily.run=" + run],
        text=True, timeout=15, stderr=subprocess.DEVNULL)
    return bool(containers.strip())


def release_state(run, row, before=None):
    """Observe the labelled --rm container and assigned cards after exit. Never stop another task."""
    if not re.fullmatch(r"[a-f0-9-]{36}", run):
        return {"status": "unverified"}
    ids = row["devices"].split(",")
    for delay in (0, 2, 3):
        if delay:
            time.sleep(delay)
        try:
            if container_present(run):
                state = "container-still-present"
                continue
            info = subprocess.check_output(["npu-smi", "info"], text=True, timeout=30,
                                           stderr=subprocess.DEVNULL)
            observed = device_snapshot(info, row, releasing=True)
            if not observed["exclusive"]:
                previous = (before or {}).get("devicePids", {})
                if not all(device in previous for device in ids):
                    return {"status": "missing-process-baseline"}
                # Existing processes may finish. Never kill or assume ownership of unfamiliar PIDs.
                if any(set(observed["devicePids"][i]) - set(previous[i]) for i in ids):
                    state = "unverified-new-processes"
                    continue
            result = dict(status="observed", containerRemoved=True, **observed)
            if before is not None and not valid_observations(
                    before, result, ids, row.get("profile", {}).get("npu_policy", {}), row["min_free_hbm_mb"]):
                state = "inconsistent-device-evidence"
                continue
            return result
        except (OSError, subprocess.SubprocessError):
            state = "unverified"
        except ValueError:
            state = "cards-not-confirmed-idle" if row.get("exclusive", True) else "shared-cards-unverified"
    return {"status": state}
