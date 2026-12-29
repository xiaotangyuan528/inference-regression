"""Resolve operator-visible timeouts once, before acquiring a Docker or card lock."""
import re

from scenarios import engine_logs

FIELDS = {"port", "ready_seconds", "step_seconds", "timeout_seconds", "cleanup_seconds"}


def resolve(row):
    values = {"step_seconds": 3600, "cleanup_seconds": 600}
    values.update({k: row[k] for k in FIELDS if k in row})
    for k in sorted(FIELDS):
        if type(values.get(k)) is not int or not 0 < values[k] <= 999999:
            raise ValueError(f"defaults.{k} 需为 1 至 999999 的整数")
    if values["port"] > 65535:
        raise ValueError("defaults.port 必须在 1 至 65535 之间")
    if not re.fullmatch("[1-9][0-9]*[gGmM]", row["shm_size"]):
        raise ValueError("请核对 resources.shm_size")
    if "min_shm_gib" in row:
        shm = row["shm_size"].lower()
        if int(shm[:-1]) * (1024 if shm.endswith("g") else 1) < row["min_shm_gib"] * 1024:
            raise ValueError(f"容器 shm_size 至少需要 {row['min_shm_gib']} GiB")
    if values["ready_seconds"] >= values["step_seconds"]:
        raise ValueError("defaults.ready_seconds 须小于 defaults.step_seconds，启动任务需要收尾时间")
    starts = len(engine_logs(row.get("profile", {})))
    if values["timeout_seconds"] <= starts * values["ready_seconds"]:
        raise ValueError(f"defaults.timeout_seconds 须超过 {starts} 次引擎的 ready_seconds 总和")
    return values


def describe(row):
    values = resolve(row)
    values["docker_seconds"] = values["timeout_seconds"] + values["cleanup_seconds"]
    return values


def batch(rows, wait_seconds, service):
    """Report the configured window, not a duration forecast or the site's actual systemd override."""
    by_case = {name: describe(row)["docker_seconds"] for name, row in rows.items()}
    total = sum(by_case.values())
    # Candidate builds share one wait window. Docker jobs run sequentially on the same devices.
    data = {"caseDockerSeconds": by_case, "sequentialDockerSeconds": total,
            "buildWaitSeconds": wait_seconds, "configuredSeconds": total + wait_seconds}
    try:
        text = service.read_text(encoding="utf8")
    except OSError:
        return data
    value = re.search(r"^TimeoutStartSec=([0-9]+)([smh]?)$", text, re.M)
    if value:
        limit = int(value[1]) * {"h": 3600, "m": 60, "s": 1, "": 1}[value[2]]
        data.update(serviceTemplateSeconds=limit, remainingSeconds=limit - data["configuredSeconds"])
    return data
