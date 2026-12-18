mode=${1:-dsh}
case "$mode" in
  dsh) prefix=daily-dsh; label=DAILY_DSH_RUN ;;
  script) prefix=daily; label=DAILY_RUN ;;
  *) echo "Expected dsh or script" >&2; exit 64 ;;
esac
archive=${UCM_DAILY_ARCHIVE:-${UCM_DOCKER_WORK_ROOT:-/data/zsx}/reports/ucm-daily}
mkdir -p "$archive/locks"
archive=$(cd "$archive" && pwd)
if [[ -n ${UCM_PARENT_SESSION:-} ]]; then
  session=$(cd "$UCM_PARENT_SESSION" && pwd)
  [[ $(dirname "$session") == "$archive" && $(cat "$session/mode") == "$mode" ]]
  read -r id < "$session/run-id"
  [[ $id =~ ^[a-f0-9-]{36}$ ]]
else
  session=$(mktemp -d "$archive/$prefix.XXXXXXXX")
  read -r id < /proc/sys/kernel/random/uuid
  printf '%s\n' "$id" > "$session/run-id"
  printf '%s\n' "$mode" > "$session/mode"
fi
printf '%s=%s\n' "$label" "$session"
phase=preflight
notification_token=${UCM_XIAOLUBAN_TOKEN:-}
notification_receiver=${UCM_XIAOLUBAN_RECEIVER:-}
unset UCM_XIAOLUBAN_TOKEN UCM_XIAOLUBAN_RECEIVER
finish_daily() {
  local rc=$?
  trap - EXIT

  if [[ -n ${UCM_PARENT_SESSION:-} ]]; then
    printf '%s\n' "$phase" > "$session/worker-phase.txt"
    exit "$rc"
  fi
  exec 9>&-
  set +e
  if [[ $rc -ne 0 && -n ${docker_client:-} ]] && declare -F cleanup_host_container >/dev/null; then
    cleanup_host_container
  fi
  "${daily_python:-python}" "$repo/scripts/daily/finalize.py" "$session" "$rc" "$phase"
  if [[ $? -ne 0 && $rc -eq 0 ]]; then rc=2; fi
  printf '%s\n' "$rc" > "$session/exit-code"
  local notify=false
  case "${UCM_NOTIFY_WHEN:-failure}" in
    always) notify=true ;;
    failure) if [[ $rc -ne 0 ]]; then notify=true; fi ;;
    off) ;;
  esac
  if [[ $notify == true && ( -n $notification_receiver$notification_token || ${UCM_NOTIFY_CHANNEL:-} == outbox ) ]]; then
    UCM_XIAOLUBAN_TOKEN="$notification_token" UCM_XIAOLUBAN_RECEIVER="$notification_receiver" \
      "${daily_python:-python}" "$repo/scripts/daily/notify.py" "$session" "$rc" > "$session/notification.log" 2>&1 ||
      echo "通知未确认，见 $session/notification.log" >&2
  fi
  if [[ $rc -eq 0 ]]; then printf 'DAILY_PASSED=%s\n' "$session"; fi
  exit "$rc"
}
trap finish_daily EXIT
case "${UCM_NOTIFY_WHEN:-failure}" in failure|always|off) ;; *) echo "Invalid UCM_NOTIFY_WHEN" >&2; exit 2 ;; esac
trap 'exit 130' INT
trap 'exit 143' TERM
