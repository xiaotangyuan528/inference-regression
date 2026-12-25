#!/usr/bin/env bash
# Host-side rollout and read-only acceptance. All inference stays in the production daily unit.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
action=${1:-check}
if (( $# )); then shift; fi
python=/usr/bin/python3
root=$(pwd -P)
site=$("$python" scripts/daily/site_layout.py site)
config=$site/nightly.json
envfile=$site/daily.env
[[ $(uname -s) == Linux && $(uname -m) == aarch64 && $EUID == 0 ]] ||
  { echo "需要在昇腾宿主机以 root 从 $root 运行" >&2; exit 2; }
"$python" -c 'import sys; sys.exit(0 if sys.version_info >= (3,9) else "需要 /usr/bin/python3 3.9 或更新版本")'
if [[ $action == prepare ]]; then
  if [[ ! -e $config && ! -L $config ]]; then
    if [[ -z ${UCM_INSTALL_SITE:-} ]]; then
      : "${UCM_MODEL:?Set UCM_MODEL to the enabled model directory}"
      if [[ -z ${UCM_DAILY_IMAGE:-} ]]; then
        : "${ENGINE_IMAGE:?Supply a verified base image ID or a prepared UCM_DAILY_IMAGE}"
        export OUTPUT_IMAGE=${OUTPUT_IMAGE:-"kvclient-daily:prepared-$(date +%Y%m%d%H%M%S)"}
        bash scripts/build-daily-image.sh
        UCM_DAILY_IMAGE=$(docker image inspect "$OUTPUT_IMAGE" --format '{{.Id}}')
      fi
      export UCM_DAILY_IMAGE UCM_MODEL
    fi
    bash deploy/daily/setup.sh
  else
    echo "保留已有部署配置 $config"
  fi
  "$python" scripts/daily/tc02_site.py configure "$envfile"
  action=check
fi
for file in "$config" "$envfile"; do
  [[ -s $file && -f $file && ! -L $file ]] || { echo "缺少可读的普通文件 $file。首次部署请执行 python3 install.py，已有部署请恢复本站配置" >&2; exit 2; }
done
[[ $(stat -c '%u:%a' "$envfile") == 0:600 ]] || { echo 'daily.env 必须归 root 所有且权限为 600' >&2; exit 2; }
# Only systemd parses the site's EnvironmentFile. Never source credentials as shell code.
unit=(systemd-run --wait --quiet --property="EnvironmentFile=$envfile" --property="WorkingDirectory=$root"
      --property=UMask=0077)
case "$action" in
  nightly-window)
    [[ $# == 2 && $1 =~ ^[1-9][0-9]{0,5}$ && $2 =~ ^[1-9][0-9]{0,2}$ ]] ||
      { echo '用法 tc02.sh nightly-window 等包秒数 轮询秒数' >&2; exit 2; }
    exec "${unit[@]}" --pipe "$python" scripts/daily/tc02_site.py nightly-window "$config" "$@" ;;
  github-read|github-dispatch)
    [[ $# == 1 && ( $1 == --disable || $1 =~ ^[A-Za-z0-9][A-Za-z0-9-]{0,38}$ ) ]] ||
      { echo "用法 tc02.sh $action GitHub登录名 或 tc02.sh $action --disable。不要将令牌写进命令。" >&2; exit 2; }
    exec "${unit[@]}" --pty "$python" scripts/daily/tc02_site.py "$action" "$envfile" "$1" ;;
  settings)
    exec "$python" scripts/daily/tc02_site.py settings "$envfile" "$@" ;;
  check-nightly|enable-nightly)
    exec "${unit[@]}" --pipe "$python" scripts/daily/nightly_timer.py "$action" ;;
  check|manual|drill|drill-local)
    for name in kvclient-daily.service kvclient-daily.timer; do
      "$python" scripts/daily/site_layout.py verify "$name"
    done
    "${unit[@]}" --pipe "$python" scripts/daily/tc02_site.py verify "$config" "$action"
    case "$action" in
      check)
        exec "${unit[@]}" --pipe "$python" scripts/daily/nightly.py "$config" --check ;;
      manual)
        # A manual invocation checks the normal service but cannot prove scheduled activation.
        service=kvclient-daily.service
        case $(systemctl show -p ActiveState --value "$service") in
          inactive|failed) ;;
          *) echo '已有任务运行或服务状态不明，本次未重复启动。' >&2; exit 2 ;;
        esac
        # Follow only the service journal. Interrupting the viewer must never kill a model or a peer job.
        journalctl --quiet --no-pager --output=cat --unit="$service" --since="@$(date +%s)" --follow &
        viewer=$!
        stop_viewer() {
          kill "$viewer" 2>/dev/null || true
          wait "$viewer" 2>/dev/null || true
        }
        trap stop_viewer EXIT
        rc=0
        systemctl start "$service" || rc=$?
        sleep 1
        exit "$rc" ;;
      drill|drill-local)
        if systemctl is-active --quiet kvclient-daily.service; then echo '正式任务正在运行' >&2; exit 2; fi
        drill_env=()
        verify=--check-drill
        if [[ $action == drill-local ]]; then
          drill_env=(UCM_NOTIFY_WHEN=off)
          verify=--check-local-drill
          echo '本机演练会产生一次预期的配置失败，不取包、不占卡、不通知。'
        else
          echo '本次异常演练会发送一条配置异常通知。不会修改正式凭据、制作候选包或启动推理。'
        fi
        # Stop this invocation before any downloads, container launches or resource cleanup in either mode.
        started=$("$python" -c 'import time; print(time.time())')
        rc=0
        "${unit[@]}" --unit=kvclient-daily-drill.service --collect /usr/bin/env \
          "${drill_env[@]}" UCM_DAILY_DRILL=1 UCM_AUTO_BUILD=0 UCM_RC_PUBLISH=0 UCM_KEEP_DAYS= "$python" scripts/daily/nightly.py "$config" || rc=$?
        [[ $rc == 2 ]] || { echo "演练进程退出码异常 $rc" >&2; exit 2; }
        exec "${unit[@]}" --pipe "$python" scripts/daily/tc02_acceptance.py "$verify" "$started" ;;
    esac ;;
  report)
    exec "${unit[@]}" --pipe "$python" scripts/daily/tc02_acceptance.py --record "$@" ;;
  *) echo "Usage: bash deploy/daily/tc02.sh prepare|settings|github-read|github-dispatch|nightly-window|check|check-nightly|enable-nightly|manual|drill|drill-local|report" >&2; exit 64 ;;
esac
