#!/bin/bash
# install-all-checkin-macos.sh - macOS 统一每日签到安装脚本（WorkBuddy + Trae CN）
#
# 默认只注册统一签到 LaunchAgent：
#   com.idecheckin.all           （时点来自 schedule.json 的 unified.macos.daily）
# 可选 --with-streak 额外注册连签保活：
#   com.idecheckin.streakwarmup  （时点来自 schedule.json 的 streak.macos.daily）
#   （macOS 上无头 CLI 会话可能触发客户端刷新登录态，导致桌面端被登出，默认不安装）
#
# 用法：
#   bash scripts/install-all-checkin-macos.sh              # 安装/重装（只装统一签到）
#   bash scripts/install-all-checkin-macos.sh --with-streak
#   bash scripts/install-all-checkin-macos.sh --uninstall  # 卸载
#
# 可用 PYTHON_BIN / NODE_BIN 覆盖自动探测的解释器路径。
set -euo pipefail

LABEL_ALL="com.idecheckin.all"
LABEL_STREAK="com.idecheckin.streakwarmup"
AGENTS_DIR="$HOME/Library/LaunchAgents"
UID_NUM="$(id -u)"
WITH_STREAK=0

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SCHEDULE_FILE="$SCRIPT_DIR/schedule.json"
RUNNER="$SCRIPT_DIR/run_all_checkin.py"
WARMUP="$SCRIPT_DIR/streak_warmup.py"

case "${1:-}" in
  --uninstall)
    for label in "$LABEL_ALL" "$LABEL_STREAK"; do
      launchctl bootout "gui/${UID_NUM}/${label}" >/dev/null 2>&1 || true
      rm -f "$AGENTS_DIR/${label}.plist"
    done
    echo "已卸载：$LABEL_ALL, $LABEL_STREAK"
    exit 0
    ;;
  --with-streak)
    WITH_STREAK=1
    ;;
  "")
    ;;
  *)
    echo "未知参数：$1" >&2
    exit 1
    ;;
esac

if [ "$(uname -s)" != "Darwin" ]; then
  echo "此脚本仅用于 macOS；Windows 请用 install-all-checkin.ps1" >&2
  exit 1
fi

PYTHON_BIN="${PYTHON_BIN:-$(command -v python3 || true)}"
if [ -z "$PYTHON_BIN" ] || [ ! -x "$PYTHON_BIN" ]; then
  echo "未找到 python3，请先安装 Python 3.9+，或用 PYTHON_BIN 指定路径" >&2
  exit 1
fi

NODE_BIN="${NODE_BIN:-$(command -v node || true)}"
if [ -z "$NODE_BIN" ]; then
  for cand in /opt/homebrew/bin/node /usr/local/bin/node; do
    if [ -x "$cand" ]; then NODE_BIN="$cand"; break; fi
  done
fi
if [ -z "$NODE_BIN" ]; then
  echo "WARNING: 未找到 node，Trae 签到需要 Node.js >= 22，安装后重跑本脚本" >&2
fi

for f in "$RUNNER" "$WARMUP" "$SCHEDULE_FILE"; do
  if [ ! -f "$f" ]; then
    echo "缺少 $f" >&2
    exit 1
  fi
done

# launchd 不继承终端的 PATH，把 python/node 所在目录和常用路径一并写进 plist
PATH_ENV="$PATH"
if [ -n "$NODE_BIN" ]; then
  PATH_ENV="$(dirname "$NODE_BIN"):$PATH_ENV"
fi
PATH_ENV="$(dirname "$PYTHON_BIN"):$PATH_ENV:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

generate_plist() {
  local label="$1" script="$2" plist_path="$3" log_prefix="$4" job_key="$5"
  LABEL="$label" SCRIPT="$script" PLIST="$plist_path" LOG_PREFIX="$log_prefix" \
  PY="$PYTHON_BIN" WORKDIR="$SCRIPT_DIR" PATH_ENV="$PATH_ENV" \
  SCHEDULE_FILE="$SCHEDULE_FILE" JOB="$job_key" \
  "$PYTHON_BIN" - <<'PY'
import json
import os
import plistlib

with open(os.environ["SCHEDULE_FILE"], encoding="utf-8") as fh:
    schedule = json.load(fh)
intervals = []
for item in schedule[os.environ["JOB"]]["macos"]["daily"]:
    hour, minute = item.split(":")
    intervals.append({"Hour": int(hour), "Minute": int(minute)})

workdir = os.environ["WORKDIR"]
data = {
    "Label": os.environ["LABEL"],
    "ProgramArguments": [os.environ["PY"], os.environ["SCRIPT"]],
    "WorkingDirectory": workdir,
    "EnvironmentVariables": {
        "PATH": os.environ["PATH_ENV"],
        "LANG": "zh_CN.UTF-8",
    },
    "StartCalendarInterval": intervals,
    "RunAtLoad": False,
    "ProcessType": "Background",
    # Trae 续期会拉起客户端并把子进程留活；不加这个，作业退出时 launchd 会把它们一起收掉
    "AbandonProcessGroup": True,
    "StandardOutPath": os.path.join(workdir, os.environ["LOG_PREFIX"] + ".out.log"),
    "StandardErrorPath": os.path.join(workdir, os.environ["LOG_PREFIX"] + ".err.log"),
}
os.makedirs(os.path.dirname(os.environ["PLIST"]), exist_ok=True)
with open(os.environ["PLIST"], "wb") as fh:
    plistlib.dump(data, fh)
PY
}

schedule_daily() {
  "$PYTHON_BIN" - "$SCHEDULE_FILE" "$1" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as fh:
    schedule = json.load(fh)
print(" / ".join(schedule[sys.argv[2]]["macos"]["daily"]))
PY
}

mkdir -p "$AGENTS_DIR"

generate_plist "$LABEL_ALL" "$RUNNER" "$AGENTS_DIR/$LABEL_ALL.plist" "launchd-all" \
  "unified"
launchctl bootout "gui/${UID_NUM}/${LABEL_ALL}" >/dev/null 2>&1 || true
launchctl bootstrap "gui/${UID_NUM}" "$AGENTS_DIR/$LABEL_ALL.plist"
launchctl enable "gui/${UID_NUM}/${LABEL_ALL}" >/dev/null 2>&1 || true

if [ "$WITH_STREAK" = "1" ]; then
  generate_plist "$LABEL_STREAK" "$WARMUP" "$AGENTS_DIR/$LABEL_STREAK.plist" "launchd-streak" \
    "streak"
  launchctl bootout "gui/${UID_NUM}/${LABEL_STREAK}" >/dev/null 2>&1 || true
  launchctl bootstrap "gui/${UID_NUM}" "$AGENTS_DIR/$LABEL_STREAK.plist"
  launchctl enable "gui/${UID_NUM}/${LABEL_STREAK}" >/dev/null 2>&1 || true
else
  # 默认不安装连签保活；若历史上装过则一并移除，避免无头会话影响桌面端登录态
  launchctl bootout "gui/${UID_NUM}/${LABEL_STREAK}" >/dev/null 2>&1 || true
  rm -f "$AGENTS_DIR/${LABEL_STREAK}.plist"
fi

TRAE_STORAGE="$HOME/Library/Application Support/Trae CN/User/globalStorage/storage.json"
WB_NEW="$HOME/.workbuddy/auth/workbuddy-desktop.info"
WB_OLD="$HOME/Library/Application Support/CodeBuddyExtension/Data/Public/auth/workbuddy-desktop.info"
if [ ! -f "$TRAE_STORAGE" ]; then
  echo "WARNING: 未找到 $TRAE_STORAGE，请先安装并登录 Trae CN" >&2
fi
if [ ! -f "$WB_NEW" ] && [ ! -f "$WB_OLD" ]; then
  echo "WARNING: 未找到 WorkBuddy 登录凭据，请先安装并登录 WorkBuddy" >&2
fi

echo ""
echo "已注册 launchd 任务："
echo "  $LABEL_ALL   每天 $(schedule_daily unified)"
if [ "$WITH_STREAK" = "1" ]; then
  echo "  $LABEL_STREAK  每天 $(schedule_daily streak)"
else
  echo "  （未安装 $LABEL_STREAK；需要时加 --with-streak，注意可能影响桌面端登录态）"
fi
echo ""
echo "python: $PYTHON_BIN"
echo "node:   ${NODE_BIN:-未找到}"
echo "日志:   $SCRIPT_DIR/all_checkin.log"
echo "launchd 包装日志: $SCRIPT_DIR/launchd-all.out.log / launchd-all.err.log"
echo ""
echo "立即跑一次: launchctl kickstart gui/${UID_NUM}/${LABEL_ALL}"
echo "查看状态:   launchctl list | grep idecheckin"
echo "卸载:       bash \"$0\" --uninstall"
