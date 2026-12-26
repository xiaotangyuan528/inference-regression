"""Launch a packaged assignment through the regular controller in read-only shared trial mode."""
import argparse
import os
from pathlib import Path

import nightly
import batch_view
import workspace


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    for command in ("plan", "check", "run"):
        action.add_argument("--" + command, action="store_true")
    action.add_argument("--report")
    args = parser.parse_args(argv)
    config = args.site.resolve(strict=True)
    if config.parent != nightly.plans.ROOT / "config/trials":
        raise ValueError("试跑仅使用部署包内的独立配置")
    site = nightly.plans.read(config)
    if args.report:
        spec = nightly.plans.merged_setting(site, "workspace")
        return batch_view.show(argparse.Namespace(action="report", batch=args.report, verify=True,
                                                  service=False), workspace.resolved(os.environ, spec).archive)
    if (site.get("version") != 2 or site.get("mode") != "script" or site.get("resources", {}).get("exclusive") is not False
            or not site.get("enabled_cases") or {"assignments", "assignments_file"} & set(site)):
        raise ValueError("需明确的 Script 共享用例清单")
    names = nightly.plans.names(site["enabled_cases"], nightly.plans.CASE_ID, "enabled_cases")
    for item in ("UCM_DAILY_REPLAY_WHEEL", "UCM_BUILD_TOKEN_FILE", "UCM_RC_TOKEN_FILE",
                 "UCM_DAILY_WHEEL_MANIFEST_SHA256", "UCM_DAILY_MOONCAKE_MANIFEST_SHA256", "UCM_CANDIDATE_MIRROR"):
        os.environ.pop(item, None)
    os.environ.update(UCM_NOTIFY_WHEN="off", UCM_AUTO_BUILD="0", UCM_RC_PUBLISH="0",
                      UCM_DAILY_INSECURE_DOWNLOADS="0", UCM_DAILY_NIGHTLY_DISPATCH="0",
                      UCM_DAILY_WHEEL_CHANNEL="nightly")
    reserve = nightly.plans.read(nightly.plans.ROOT / "config/install-defaults.json")[site["environment"]]
    if "shared_hbm_reserve_gib" in reserve:
        os.environ["UCM_SHARED_HBM_RESERVE_GIB"] = str(reserve["shared_hbm_reserve_gib"])
    params = [str(config), "--shared"]
    for name in names:
        params.extend(["--case", name])
    if args.plan:
        params.append("--plan")
    else:
        if args.check:
            params.append("--check")
        params.append("--trial-github-clock")
    print("TRIAL_CASES=" + ",".join(names) + " Script 共享联调，不通知、不补包、不发布。", flush=True)
    return nightly.main(params, verify_completed=args.run)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except nightly.ERRORS as exc:
        raise SystemExit(nightly.describe(exc)) from None
