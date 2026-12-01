#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."

tools=${HARNESS_TOOLS_ROOT:-/workspace/.dsh-tools}
source "$tools/env.sh"
export UCM_DSH_BIN="$(command -v dsh)"
export UCM_DSH_UPSTREAM="${UCM_DSH_UPSTREAM:-http://100.100.136.146:50424/v1/messages}"
export UCM_DSH_MODEL="${UCM_DSH_MODEL:-dsv4}"
if [[ -z ${UCM_DSH_API_KEY:-} && -r "$tools/model-key.env" ]]; then
  source "$tools/model-key.env"
fi
if [[ -z ${UCM_DSH_API_KEY:-} ]]; then
  read -rsp '绿区模型 API Key: ' UCM_DSH_API_KEY </dev/tty
  printf '\n'
fi
if [[ -z ${UCM_XIAOLUBAN_TOKEN:-} ]]; then
  read -rsp '小鲁班 Token: ' UCM_XIAOLUBAN_TOKEN </dev/tty
  printf '\n'
fi
if [[ -z ${UCM_TEST_NPU:-} ]]; then
  read -rp '本次分配的 NPU 编号: ' UCM_TEST_NPU </dev/tty
fi
: "${UCM_DSH_API_KEY:?需要模型 API Key}"
: "${UCM_XIAOLUBAN_TOKEN:?需要小鲁班 Token}"
[[ $UCM_TEST_NPU =~ ^[0-9]+$ ]]
export UCM_DSH_API_KEY UCM_XIAOLUBAN_TOKEN UCM_TEST_NPU
export UCM_XIAOLUBAN_RECEIVER="${UCM_XIAOLUBAN_RECEIVER:-z00997736}"

work=$(mktemp -d /tmp/ucm-dsh-notify-check.XXXXXXXX)
git init -q -b fixture "$work/source"
git -C "$work/source" -c user.name='UCM CI Test' -c user.email='ucm-ci@example.invalid' \
  -c commit.gpgsign=false commit -qm 'Initialize notification fixture' --allow-empty
export UCM_GIT_URL="file://$work/source"
export UCM_DAILY_SOURCE_REF=refs/heads/ucm-notify-test-missing
ref_rc=0
git ls-remote --exit-code "$UCM_GIT_URL" "$UCM_DAILY_SOURCE_REF" >/dev/null || ref_rc=$?
[[ $ref_rc -eq 2 ]] || { printf '分支缺失预检失败，Git 退出码 %s\n' "$ref_rc" >&2; exit 1; }

rc=0
bash scripts/run-daily-dsh.sh 2>&1 | tee "$work/launch.log" || rc=$?
printf '\nWORKFLOW_EXIT=%s\n检查日志：%s/launch.log\n' "$rc" "$work"
session=$(sed -n 's/^DAILY_DSH_RUN=//p' "$work/launch.log")
id=$(sed -n 's/^RUN_ID=//p' "$work/launch.log")
if [[ -z $session || -z $id ]]; then
  printf '未获得工作流运行记录。\n' >&2
  exit 1
fi
node --input-type=module - "$session" "$id" "$rc" <<'JS'
import fs from 'node:fs';
import path from 'node:path';

const [session, id, exitCode] = process.argv.slice(2);
const run = path.join(session, id);
const readJson = name => JSON.parse(fs.readFileSync(path.join(run, name), 'utf8'));
const result = readJson('result.json');
const decision = readJson('decision-0.json');
const archivedExit = fs.readFileSync(path.join(session, 'exit-code'), 'utf8').trim();
if (exitCode !== '2' || archivedExit !== exitCode || result.exitCode !== 2 ||
    result.status !== 'incomplete' || result.orchestratorError ||
    decision.action !== 'run' || decision.step !== 'source' ||
    result.steps.source?.state !== 'incomplete' || result.steps.source?.exitCode !== 2 ||
    result.steps.build?.state !== 'skipped' || result.steps.start?.state !== 'skipped') {
  throw new Error('本轮未命中预期的 DSH 缺失分支故障');
}
console.log('DSH_SOURCE_FAILURE_CHECK=passed');
const notice = fs.readFileSync(path.join(session, 'notification.log'), 'utf8');
console.log(notice.trim());
if (notice.includes('接口确认发送成功')) {
  console.log('NOTIFICATION_API_CHECK=passed');
} else {
  console.error('接口未确认发送成功。');
  process.exitCode = 1;
}
console.log('请在 WeLink 核对该运行 ID 实际送达 ' + id);
JS
