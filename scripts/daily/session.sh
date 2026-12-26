mode=${1:-dsh}
case "$mode" in
  dsh) prefix=daily-dsh; label=DAILY_DSH_RUN ;;
  script) prefix=daily; label=DAILY_RUN ;;
  *) echo "Expected dsh or script" >&2; exit 64 ;;
esac
archive=${UCM_DAILY_ARCHIVE:-${UCM_DOCKER_WORK_ROOT:-/home/kvclient-daily}/reports/ucm-daily}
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
# Keep notification credentials in the host shell until final delivery.
if [[ -z ${UCM_PARENT_SESSION:-} ]]; then
  notification_policy=$("${daily_python:-python3}" "$repo/scripts/daily/notification_channels.py")
  read -r -a notification_keys <<< "$notification_policy"
  notification_enabled=${notification_keys[0]}
  unset 'notification_keys[0]'
  for key in "${notification_keys[@]}"; do
    [[ $key =~ ^UCM_[A-Z0-9_]+$ ]] || exit 2
    export -n "$key"
  done
fi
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
  if [[ $notify == true && $notification_enabled == enabled ]]; then
    (
      export "${notification_keys[@]}"
      "${daily_python:-python}" "$repo/scripts/daily/notify.py" "$session" "$rc"
    ) > "$session/notification.log" 2>&1 || echo "通知未确认，见 $session/notification.log" >&2
  fi
  if [[ $rc -eq 0 ]]; then printf 'DAILY_PASSED=%s\n' "$session"; fi
  exit "$rc"
}
trap finish_daily EXIT
case "${UCM_NOTIFY_WHEN:-failure}" in failure|always|off) ;; *) echo "Invalid UCM_NOTIFY_WHEN" >&2; exit 2 ;; esac
trap 'exit 130' INT
trap 'exit 143' TERM
