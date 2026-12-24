#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
统一每日签到主控 · run_all_checkin.py
════════════════════════════════════════════════════════════
一次运行顺序完成三套签到（均幂等，重复运行安全）：

  0. Trae 续期   node trae_keepalive.mjs        （token 临期才拉起客户端续期，否则秒过）
  1. WorkBuddy  pythonw signin.py silent-poll   （补签：未签才签 + 成长中心）
  2. Qoder      pythonw qoder_checkin.py silent （10:00 额度刷新后可领；查不到活动时本次运行内重查）
  3. Trae CN    node trae_checkin_api.mjs       （纯 API，本地当日去重）

Trae 续期排在签到之前：客户端只在 token 临期/过期时才续期，过期后再签只会反复
LOGIN_REQUIRED，所以先给一次续期机会，同一次运行里就能补上当天签到。

配套计划任务 AllAutoCheckin（时点集中定义在 scripts/schedule.json，默认每天 10:20 主跑
（Qoder 10:00 刷新后）+ 12:20 / 14:20 收旅行礼物 + 15:00 / 20:30 兜底）。各套自身的明细
日志写入各自文件（signin.log / qoder_checkin.log / trae_checkin.log / trae_keepalive.log），
本脚本额外把汇总结果写一行 JSON 到 all_checkin.log。

退出码：0=三套全部成功/已签，1=任一套失败或需要重新登录。

需要重新登录也算非零：凭据过期只在日志里留痕，任务计划程序仍显示"成功"，
断签就没人发现（2026-10-29 ~ 11-01 Trae token 过期连续四天）。
"""
import json
import os
import re
import subprocess
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from common import AUTH_RESULTS, EXIT_FAIL, EXIT_OK, RunLock, append_jsonl, bj_now, bj_today, result_record, rotate_log

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(HERE, "all_checkin.log")
LOG_MAX_BYTES = 2 * 1024 * 1024
LOCK_FILE = os.path.join(HERE, ".run_all.lock")
CREATE_NO_WINDOW = 0x08000000  # pythonw 无控制台，防止子进程弹新窗口

# node 子进程必须剔除 Electron 宿主注入的变量，否则 Trae 脚本链路受干扰
# （ELECTRON_RUN_AS_NODE 会让 Electron 应用以纯 Node 启动）
def clean_env():
    env = dict(os.environ)
    env.pop("ELECTRON_RUN_AS_NODE", None)
    env.pop("NODE_OPTIONS", None)
    return env


def find_node():
    if os.name != "nt":
        from shutil import which
        hit = which("node")
        if hit:
            return hit
        for c in ("/opt/homebrew/bin/node", "/usr/local/bin/node"):
            if os.path.isfile(c):
                return c
        return "node"
    cands = [
        r"C:\Program Files\nodejs\node.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "nodejs", "node.exe"),
        r"C:\Program Files (x86)\nodejs\node.exe",
    ]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return "node"


def run_step(cmd, timeout, env=None):
    """执行单个步骤，返回 (returncode, 耗时秒, stdout, error)。

    returncode 为 None 表示进程没能正常结束（超时或启动失败），error 给出原因。
    """
    t0 = time.time()
    extra = {"creationflags": CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           cwd=HERE, env=env or os.environ, **extra)
        return p.returncode, int(time.time() - t0), p.stdout or "", ""
    except subprocess.TimeoutExpired:
        return None, int(time.time() - t0), "", f"timeout>{timeout}s"
    except Exception as e:
        return None, int(time.time() - t0), "", f"{type(e).__name__}: {e}"


def classify_step(returncode, codes, record=None):
    """按步骤显式声明的退出码表归一化结果，必要时用结构化日志里的认证失败再细分。

    各脚本的退出码互不通用：TraeCN 的 2 是"今日已签"，而 WorkBuddy/Qoder 的
    2 是失败。用一份默认表去猜必然误判，因此 codes 由每一步显式给出，未列出的
    退出码一律记 fail；只有日志明确落在认证失败集合里才把 fail 升级为 login_required。
    """
    if returncode is None:
        return "fail"
    result = codes.get(returncode, "fail")
    if (result == "fail" and isinstance(record, dict)
            and record.get("result") in AUTH_RESULTS):
        return "login_required"
    return result


def summarize_record(record):
    """从一条结构化日志里提炼一行摘要，供汇总行 detail 使用。"""
    if not isinstance(record, dict):
        return ""
    text = record.get("report") or record.get("msg") or record.get("raw") or ""
    if not text:
        items = record.get("results")
        if isinstance(items, list):
            msgs = [str(item.get("msg") or item.get("report") or "")
                    for item in items if isinstance(item, dict)]
            text = "；".join(m for m in msgs if m)
    text = " ".join(str(text).split())
    result = str(record.get("result") or "")
    if result and text:
        return ("%s %s" % (result, text)).strip()
    return result or text


def format_step_detail(returncode, seconds, stdout="", error="", record=None):
    """拼出 results[].detail：优先用结构化结果，其次才是 stdout 尾巴。"""
    if returncode is None:
        return error or "exit=unknown"
    base = "exit=%d %ds" % (returncode, seconds)
    summary = summarize_record(record)[:180]
    if summary:
        return "%s %s" % (base, summary)
    lines = [line.strip() for line in (stdout or "").splitlines() if line.strip()]
    tail = " | ".join(lines[-2:])[:180]
    return "%s %s" % (base, tail) if tail else base


# ── 明细汇入：各系统日志本次运行新增的行解析后搬进 all_checkin.log ─────────
# 各系统脚本仍写各自原生日志（signin.py 是上游代码不动），主控负责搬运，
# all_checkin.log 由此成为"总览 + 三套明细"的唯一查看入口。
SYSTEM_LOGS = {
    "TraeToken": os.path.join(HERE, "trae_keepalive.log"),
    "WorkBuddy": os.path.join(HERE, "signin.log"),
    "Qoder": os.path.join(HERE, "qoder_checkin.log"),
    "TraeCN": os.path.join(HERE, "trae_checkin.log"),
}
SYSTEM_SCRIPTS = {
    "TraeToken": "trae_keepalive",
    "WorkBuddy": "signin",
    "Qoder": "qoder_checkin",
    "TraeCN": "trae_checkin_api",
}
LOG_PREFIX_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]\s*(.*)$")
# signin.py 每轮写的"待人工"快照（空也写，做完自然清空）
PENDING_FILE = os.path.join(HERE, ".pending_manual.json")


def _file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _new_text(path, offset):
    """读取 path 从 offset 字节起的新增内容（文件变小视为轮转，整读）。"""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            fh.seek(offset if offset <= size else 0)
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


def parse_log_line(line, default_script):
    """把一行原生日志解析成结构化记录，解析失败则保留 raw 摘要。

    WorkBuddy（上游 signin.py）写的是 "[时间] {json}" 文本行，其余脚本写纯 JSONL。
    两种格式最终都保证带 script；时间前缀转成 time 字段，不再退化成截断的 raw。
    """
    line = (line or "").strip()
    if not line:
        return None
    timestamp = None
    body = line
    obj = None
    try:
        obj = json.loads(body)
    except ValueError:
        match = LOG_PREFIX_RE.match(line)
        if match:
            timestamp, body = match.group(1), match.group(2).strip()
            try:
                obj = json.loads(body)
            except ValueError:
                obj = None
    if isinstance(obj, dict):
        rec = {"script": obj.get("script") or default_script}
        if timestamp:
            rec["time"] = obj.get("time") or timestamp
        for key, value in obj.items():
            if key == "script" or (key == "time" and "time" in rec):
                continue
            rec[key] = value
        return rec
    rec = {"script": default_script, "raw": (body if timestamp else line)[:200]}
    if timestamp:
        rec["time"] = timestamp
    return rec


def ship_detail(system, offset):
    """把 system 日志自 offset 起的新增行汇入 all_checkin.log，返回 (新 offset, 本次记录)。"""
    path = SYSTEM_LOGS[system]
    new_offset = _file_size(path)
    default_script = SYSTEM_SCRIPTS.get(system, system)
    records = []
    for line in _new_text(path, offset).splitlines():
        record = parse_log_line(line, default_script)
        if record is not None:
            records.append(record)
    if records:
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as fh:
                fh.write("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n")
        except Exception as e:
            print("⚠️ 明细汇入失败: %s" % e)
    return new_offset, records


def last_manual_pending():
    """读 signin.py 落下的待人工项（已接单但进度没满、需真人动手的任务）。

    不能从 signin.log 里捞：轮询空跑不写日志行，日志里只会是上一次真正落盘的内容。
    只认当天的快照，过期的一律忽略，避免拿几天前的清单说事。
    """
    try:
        with open(PENDING_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    if not str(data.get("savedAt") or "").startswith(bj_today()):
        return []
    items = data.get("items")
    return items if isinstance(items, list) else []


def build_steps(py, node, platform=None):
    """构造步骤清单。codes 必须逐步显式声明，不能共用一份默认映射。"""
    platform = sys.platform if platform is None else platform
    steps = [
        # Trae 续期：token 临期/过期时拉起客户端，等待复核最长 90s；充裕时秒过。
        # 退出码 2 在此脚本里是"读不到凭据"，等价于需要人工打开客户端。
        {"name": "TraeToken", "cmd": [node, os.path.join(HERE, "trae_keepalive.mjs"), "--timeout", "90"],
         "timeout": 150, "env": clean_env(), "codes": {0: "ok", 2: "login_required"}},
        # signin.py：0=成功/已签（含 ALREADY），1=失败，2=无凭据/异常。
        # 是否算 login_required 由落盘结果的 result 字段细分，不能把 2 直接当 ok。
        # 超时比脚本自身预算（420s）多 30s，保证它来得及写日志收尾。
        {"name": "WorkBuddy", "cmd": [py, os.path.join(HERE, "signin.py"), "silent-poll"],
         "timeout": 450, "env": None, "codes": {0: "ok"}},
    ]
    if platform != "darwin":
        # Qoder 凭据提取依赖 Windows DPAPI，macOS 不参与
        # qoder_checkin.py：0=成功/已领/待下发，1=失败，3=需重新提取凭据
        steps.append({"name": "Qoder", "cmd": [py, os.path.join(HERE, "qoder_checkin.py"), "silent"],
                      "timeout": 120, "env": None, "codes": {0: "ok", 3: "login_required"}})
    steps.append(
        # TraeCN 服务端繁忙时有退避重试（最长约 90s + 请求耗时），放宽超时
        {"name": "TraeCN", "cmd": [node, os.path.join(HERE, "trae_checkin_api.mjs"), "--trigger", "schedule"],
         "timeout": 300, "env": clean_env(),
         "codes": {0: "ok", 2: "ok", 3: "login_required"}})
    return steps


def main():
    """单实例入口：同一时间只允许一个统一签到流程在跑。"""
    lock = RunLock(LOCK_FILE)
    if not lock.acquire():
        holder = lock.holder() or "另一实例正在运行"
        print("⏳ 已有签到任务在运行（%s），本次跳过" % holder)
        record = result_record("run_all_checkin", "SKIPPED", trigger="schedule",
                               reason="already_running", holder=holder)
        if not append_jsonl(LOG_FILE, record):
            print("⚠️ 汇总日志写入失败")
        return EXIT_OK
    try:
        return _run_all()
    finally:
        lock.release()


def _run_all():
    rotate_log(LOG_FILE, max_bytes=LOG_MAX_BYTES)
    py = sys.executable  # pythonw 下即 pythonw.exe
    node = find_node()
    steps = build_steps(py, node)

    print("=" * 56)
    print("  🤖 统一每日签到  %s" % bj_now())
    print("=" * 56)

    results = []
    for step in steps:
        name = step["name"]
        offset = _file_size(SYSTEM_LOGS[name])  # 运行前记录各系统日志位置
        returncode, seconds, stdout, error = run_step(step["cmd"], step["timeout"], step["env"])
        _new_offset, records = ship_detail(name, offset)  # 运行后把新增明细搬进 all_checkin.log
        record = records[-1] if records else None
        result = classify_step(returncode, step["codes"], record)
        detail = format_step_detail(returncode, seconds, stdout, error, record)
        mark = "✅" if result == "ok" else ("🔑" if result == "login_required" else "❌")
        print("  %s %-10s %s" % (mark, name, detail))
        results.append({"name": name, "result": result, "detail": detail})

    ok = sum(1 for r in results if r["result"] == "ok")
    lr = sum(1 for r in results if r["result"] == "login_required")
    bad = sum(1 for r in results if r["result"] == "fail")
    print("-" * 56)
    print("  成功 %d · 需登录 %d · 失败 %d" % (ok, lr, bad))
    if lr:
        for r in results:
            if r["result"] == "login_required":
                print("  🔑 %s 需要重新登录：打开一次对应客户端即可恢复" % r["name"])

    pending = last_manual_pending()
    if pending:
        print("  📌 待人工：%s" % "、".join(
            "%s %s" % (p.get("title") or p.get("code"), p.get("progress")) for p in pending))

    overall = "OK" if (bad == 0 and lr == 0) else ("LOGIN_REQUIRED" if lr else "FAIL")
    record = result_record("run_all_checkin", overall, trigger="schedule",
                           summary={"ok": ok, "login_required": lr, "failed": bad},
                           results=results)
    if pending:
        record["pending_manual"] = pending
    if not append_jsonl(LOG_FILE, record):
        print("⚠️ 汇总日志写入失败")

    return EXIT_OK if (bad == 0 and lr == 0) else EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
