#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨脚本共享基建 · common.py
════════════════════════════════════════════════════════
只依赖标准库，供 scripts/ 下的 Python 脚本复用：

  · 北京时间：全项目统一按 UTC+8 记录时间与判断“今天”
  · 结果协议：统一退出码常量 + JSONL 记录构造/追加
  · 单实例锁：POSIX flock / Windows msvcrt.locking，进程退出自动释放

trae_*.mjs 里的 bj() 与这里的 bj_now() 口径一致（UTC+8），不在此模块范围内。
"""
import base64
import json
import os
import socket
import tempfile
from datetime import datetime, timedelta, timezone

BEIJING_TZ = timezone(timedelta(hours=8))

# 统一退出码：0=成功/幂等已完成，1=失败，3=需要重新登录或重新提取凭据。
# 上游 signin.py 与 TraeCN 的历史退出码由 run_all_checkin.py 按步骤显式映射。
EXIT_OK = 0
EXIT_FAIL = 1
EXIT_LOGIN_REQUIRED = 3

# 日志里出现这些 result 说明需要人重新登录，而不是普通失败
AUTH_RESULTS = ("NO_AUTH", "NO_SESSION", "AUTH_ERROR", "AUTH_REJECTED", "LOGIN_REQUIRED")


def bj_now(fmt="%Y-%m-%d %H:%M:%S"):
    """当前北京时间，默认格式与日志里的 time 字段一致。"""
    return datetime.now(BEIJING_TZ).strftime(fmt)


def bj_today():
    """当前北京时间的日期字符串 YYYY-MM-DD。"""
    return datetime.now(BEIJING_TZ).strftime("%Y-%m-%d")


def bj_date():
    """当前北京时间的 date 对象，用于日期差计算。"""
    return datetime.now(BEIJING_TZ).date()


def result_record(script, result, **fields):
    """构造统一形状的日志记录：script + 北京时间 time + result，再加步骤自定义字段。"""
    record = {"script": script, "time": bj_now(), "result": result}
    record.update(fields)
    return record


def append_jsonl(path, record):
    """追加一行 JSONL；写失败只返回 False，绝不因为日志 IO 打断主流程。"""
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        return True
    except Exception:
        return False


def rotate_log(path, max_bytes=2 * 1024 * 1024, backups=3):
    """按大小轮转日志：path → path.1 → ... → path.<backups>，只保留最近 backups 份。

    未达到 max_bytes 时不动文件并返回 False；IO 异常吞掉返回 False，不影响主流程。
    """
    try:
        if os.path.getsize(path) < max_bytes:
            return False
    except OSError:
        return False
    try:
        for index in range(backups, 0, -1):
            dst = "%s.%d" % (path, index)
            src = path if index == 1 else "%s.%d" % (path, index - 1)
            if os.path.exists(dst):
                os.remove(dst)
            if os.path.exists(src):
                os.replace(src, dst)
        return True
    except OSError:
        return False


# ── JSON 读写 / 过期时间 / JWT（qoder_checkin.py 与 qoder_extract.py 共用）──
def read_json(path, default):
    """读取 JSON 文件（容忍 BOM、空文件与损坏内容），失败返回 default。"""
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            text = fh.read().lstrip("\ufeff").strip()
        return json.loads(text) if text else default
    except (FileNotFoundError, OSError, ValueError, TypeError):
        return default


def atomic_write_json(path, data, mode=0o600):
    """原子写 JSON：同目录唯一临时文件 → fsync → 收紧权限 → os.replace。

    临时文件名唯一，避免两个进程同时写同一个 ".tmp" 互相覆盖；POSIX 下默认
    0600，凭据文件只允许当前用户读取。
    """
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        if os.name != "nt":
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def coerce_exp(value):
    """把 expiresAt 统一成 epoch 秒。

    兼容 int/float、纯数字字符串（秒或毫秒）与 ISO 字符串；解析失败返回 0
    （视为未知，由调用方靠 401 兜底强刷）。
    """
    if value in (None, "", 0, "0") or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        number = float(value)
        return int(number / 1000) if number > 1e12 else int(number)
    text = str(value).strip()
    if text.isdigit():
        number = float(text)
        return int(number / 1000) if number > 1e12 else int(number)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())
    except (TypeError, ValueError):
        return 0


def jwt_payload(token):
    """解析 JWT 的 payload 段；非 JWT 或解析失败返回 {}。"""
    parts = str(token or "").split(".")
    if len(parts) != 3:
        return {}
    segment = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(segment))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def jwt_exp(token):
    """取 JWT 的 exp（epoch 秒）；没有则返回 0。"""
    try:
        return int(jwt_payload(token).get("exp") or 0)
    except (TypeError, ValueError):
        return 0


def jwt_uid(token):
    """取 JWT 里的用户标识（按常见声明名依次尝试）；没有则返回空串。"""
    data = jwt_payload(token)
    for key in ("sub", "uid", "user_id", "userId", "id"):
        if data.get(key):
            return str(data[key])
    return ""


class RunLock:
    """非阻塞的跨进程单实例锁。

    锁文件首字节是占位符，元信息从第 2 字节开始写（Windows 只锁 1 字节，
    重写元信息时不会碰到被锁区域）。持锁进程退出或崩溃后由操作系统释放，
    不会留下需要人工清理的僵尸锁。
    """

    def __init__(self, path):
        self.path = path
        self._fh = None

    def acquire(self):
        """尝试拿锁；已被其它实例占用时立即返回 False。"""
        if self._fh is not None:
            return True
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError:
            return False
        try:
            fh = os.fdopen(fd, "r+b")
        except OSError:
            os.close(fd)
            return False
        try:
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b"\x00")
                fh.flush()
            fh.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        try:
            fh.seek(1)
            fh.truncate()
            meta = "pid=%d since=%s host=%s" % (os.getpid(), bj_now(), socket.gethostname())
            fh.write(meta.encode("utf-8"))
            fh.flush()
        except OSError:
            pass
        self._fh = fh
        return True

    def release(self):
        """释放锁；重复调用无害。"""
        if self._fh is None:
            return
        fh, self._fh = self._fh, None
        try:
            fh.seek(0)
            if os.name == "nt":
                import msvcrt
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            try:
                fh.close()
            except OSError:
                pass

    def holder(self):
        """读取锁文件里记录的持有者信息（不尝试加锁）。"""
        try:
            with open(self.path, "rb") as fh:
                return fh.read().replace(b"\x00", b"").decode("utf-8", "replace").strip()
        except OSError:
            return ""

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.release()
        return False
