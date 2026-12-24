#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Qoder 凭据一键提取 · qoder_extract.py
════════════════════════════════════════════════════════════
改编自 wallechfox/qoder-checkin（MIT）的 01_extract.py，本机适配：

  · 安装位置按 QODER_INSTALL_DIR/QODER_HOME → 标准安装路径 → 注册表 → D:\\Qoder CN
    兜底的顺序探测，并自动展开 .qoder-versions\\<版本>\\ 目录
  · 提取的 expiresAt 统一转成 epoch 秒写入（上游直接写 ISO 字符串，
    会让 qoder_checkin.py 的过期比较 TypeError）
  · 写入本目录的 qoder_config.json / qoder_accounts.json（与 qoder_checkin.py 配套）

原理：DPAPI 解密 Local State 里的 AES 密钥 → AES-GCM 解密 auth.v1.dat 得
token/refreshToken（必须用「登录 Qoder 时的同一 Windows 用户」运行）；
设备标识用客户端自带 runtime-info.exe 生成。

用法：
    python qoder_extract.py             # 提取并写回（默认）
    python qoder_extract.py --no-write  # 只预览，不写文件
    python qoder_extract.py --json      # 输出完整 JSON（含明文 token，勿外传）

退出码：0=提取成功，3=未读到有效会话（需登录 Qoder 或改用同一 Windows 用户运行）。

什么时候需要重跑：qoder_checkin.log 出现 login_required
（token 与 refreshToken 均失效）时，回来跑一次即可。
"""
import base64
import ctypes
import ctypes.wintypes as wt
import glob
import json
import os
import platform
import socket
import subprocess
import sys
from datetime import datetime, timezone

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from common import EXIT_LOGIN_REQUIRED, EXIT_OK, atomic_write_json, coerce_exp, jwt_uid, read_json

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.getenv("QODER_CONFIG_FILE", "").strip() or os.path.join(HERE, "qoder_config.json")
ACCOUNTS_FILE = os.getenv("QODER_ACCOUNTS_FILE", "").strip() or os.path.join(HERE, "qoder_accounts.json")

LEGACY_INSTALL_DIR = r"D:\Qoder CN"  # 历史默认安装位置，仅作最后的兜底


# ── 解密原语（DPAPI + AES-GCM，纯标准库）──────────────────
class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


class _AeadInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.ULONG), ("dwInfoVersion", wt.ULONG),
        ("pbNonce", ctypes.POINTER(ctypes.c_ubyte)), ("cbNonce", wt.ULONG),
        ("pbAuthData", ctypes.POINTER(ctypes.c_ubyte)), ("cbAuthData", wt.ULONG),
        ("pbTag", ctypes.POINTER(ctypes.c_ubyte)), ("cbTag", wt.ULONG),
        ("pbMacContext", ctypes.POINTER(ctypes.c_ubyte)), ("cbMacContext", wt.ULONG),
        ("cbAAD", wt.ULONG), ("cbData", ctypes.c_ulonglong), ("dwFlags", wt.ULONG),
    ]


def _dpapi_unprotect(data):
    src = _DataBlob(len(data), ctypes.create_string_buffer(data, len(data)))
    dst = _DataBlob()
    if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(src), None, None, None, None, 0x01, ctypes.byref(dst)):
        raise OSError("DPAPI 解不开（%s）——需用登录 Qoder 的同一 Windows 用户运行" % ctypes.WinError())
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(dst.pbData)


def _decrypt_gcm_cng(key, nonce, blob):
    bcrypt = ctypes.WinDLL("bcrypt.dll")

    def chk(res, what):
        if res != 0:
            raise OSError("CNG %s 失败 NTSTATUS=0x%08x" % (what, res & 0xFFFFFFFF))

    ct, tag = blob[:-16], blob[-16:]
    h_alg = ctypes.c_void_p()
    chk(bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(h_alg), "AES", None, 0), "OpenAlg")
    mode = "ChainingModeGCM"
    chk(bcrypt.BCryptSetProperty(h_alg, "ChainingMode", mode, (len(mode) + 1) * 2, 0), "SetProperty")
    h_key = ctypes.c_void_p()
    kbuf = ctypes.create_string_buffer(key, len(key))
    chk(bcrypt.BCryptGenerateSymmetricKey(h_alg, ctypes.byref(h_key), None, 0, kbuf, len(key), 0), "GenKey")
    nbuf = (ctypes.c_ubyte * len(nonce)).from_buffer_copy(nonce)
    tbuf = (ctypes.c_ubyte * len(tag)).from_buffer_copy(tag)
    info = _AeadInfo()
    info.cbSize = ctypes.sizeof(_AeadInfo)
    info.dwInfoVersion = 1
    info.pbNonce = ctypes.cast(nbuf, ctypes.POINTER(ctypes.c_ubyte))
    info.cbNonce = len(nonce)
    info.pbTag = ctypes.cast(tbuf, ctypes.POINTER(ctypes.c_ubyte))
    info.cbTag = len(tag)
    ibuf = ctypes.create_string_buffer(ct, len(ct))
    obuf = ctypes.create_string_buffer(len(ct))
    done = ctypes.c_ulong()
    chk(bcrypt.BCryptDecrypt(h_key, ibuf, len(ct), ctypes.byref(info), None, 0,
                             obuf, len(ct), ctypes.byref(done), 0), "Decrypt")
    return obuf.raw[:done.value]


def _decrypt_gcm(key, nonce, blob):
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        return _decrypt_gcm_cng(key, nonce, blob)
    return AESGCM(key).decrypt(nonce, blob, None)


# ── 客户端数据目录 / 安装目录 ──────────────────────────────
def appdata_dirs():
    """客户端数据目录：国际版 com.qoder.app.* / 国内版 com.qodercn.app.* 都找。"""
    env = os.environ.get("QODER_AUTH_DIR", "").strip()
    if env:
        return [env]
    appdata = os.environ.get("APPDATA", os.path.join(os.path.expanduser("~"), "AppData", "Roaming"))
    out = []
    for pat in ("com.qoder.app.*", "com.qodercn.app.*"):
        out += sorted(glob.glob(os.path.join(appdata, pat)), key=os.path.getmtime, reverse=True)
    seen, res = set(), []
    for p in out:
        k = p.lower()
        if k not in seen:
            seen.add(k)
            res.append(p)
    return res


def reg_roots():
    import winreg
    roots = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            key = winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\Uninstall")
        except OSError:
            continue
        try:
            n = winreg.QueryInfoKey(key)[0]
        except OSError:
            winreg.CloseKey(key)
            continue
        for i in range(n):
            try:
                with winreg.OpenKey(key, winreg.EnumKey(key, i)) as sub:
                    name = str(winreg.QueryValueEx(sub, "DisplayName")[0]).lower()
                    if "qoder" in name:
                        loc = str(winreg.QueryValueEx(sub, "InstallLocation")[0]).strip()
                        if loc:
                            roots.append(os.path.abspath(loc))
            except OSError:
                continue
        winreg.CloseKey(key)
    return roots


def install_roots(include_registry=True):
    """Qoder 客户端安装根目录候选，按优先级：
    1) 环境变量 QODER_INSTALL_DIR / QODER_HOME
    2) 标准安装路径（LOCALAPPDATA / Program Files / Program Files (x86)）
    3) 注册表卸载项的 InstallLocation
    4) 历史默认路径 D:\\Qoder CN"""
    roots = []
    for env_name in ("QODER_INSTALL_DIR", "QODER_HOME"):
        value = os.environ.get(env_name, "").strip()
        if value:
            roots.append(os.path.abspath(value))
    local = os.environ.get("LOCALAPPDATA", os.path.join(os.path.expanduser("~"), "AppData", "Local"))
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    roots += [
        os.path.join(local, "Programs", "Qoder"),
        os.path.join(pf, "Qoder"),
        os.path.join(pf86, "Qoder"),
        os.path.join(local, "Programs", "Qoder CN"),
        os.path.join(pf, "Qoder CN"),
        os.path.join(pf86, "Qoder CN"),
    ]
    if include_registry:
        try:
            roots += reg_roots()
        except Exception:
            pass  # 非 Windows 或注册表不可读时忽略
    roots.append(LEGACY_INSTALL_DIR)
    out, seen = [], set()
    for root in roots:
        key = root.lower()
        if key not in seen:
            seen.add(key)
            out.append(root)
    return out


def candidate_umid_exes():
    """runtime-info.exe 候选，按优先级：
    1) 环境变量 QODER_UMID_EXE
    2) 安装根目录下的 .qoder-versions\\<版本>\\resources\\umid\\（版本目录，最新优先）
    3) 安装根目录下的 resources\\umid\\（根 resources，可能滞后一个版本但同样有效）
    安装根目录顺序由 install_roots() 决定。"""
    env = os.environ.get("QODER_UMID_EXE", "").strip()
    if env:
        return [env]
    roots = []
    for root in install_roots():
        vers = sorted(glob.glob(os.path.join(root, ".qoder-versions", "*", "resources",
                                             "umid", "runtime-info.exe")),
                      key=os.path.getmtime, reverse=True)
        roots += [os.path.dirname(os.path.dirname(os.path.dirname(v))) for v in vers]  # .../resources 上级
        roots.append(root)
    out, seen = [], set()
    for r in roots:
        p = os.path.join(r, "resources", "umid", "runtime-info.exe")
        k = p.lower()
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


def run_umid(exe):
    try:
        p = subprocess.run([exe, "--account-stdin"], input=b"", capture_output=True,
                           timeout=40, cwd=os.path.dirname(exe))
        out = p.stdout.decode("utf-8", "replace").strip()
        lines = [line for line in out.splitlines() if line.strip()]
        return json.loads(lines[-1]) if lines else {}
    except Exception:
        return {}


def arch():
    m = platform.machine().lower()
    return {"amd64": "x86_64", "x86_64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}.get(m, "x86_64")


# ── 取设备标识 ───────────────────────────────────────────
def get_device():
    exe = next((p for p in candidate_umid_exes() if os.path.isfile(p)), None)
    ri = run_umid(exe) if exe else {}
    dev = {
        "clientType": "10",
        "machineOS": arch() + "_windows",
        "machineHostname": socket.gethostname(),
        "machineId": "",
        "machineToken": ri.get("machineToken") or "",
        "machineCode": ri.get("machineCode") or "",
        "machineType": ri.get("machineType") or "",
        "version": "",
    }
    for root in appdata_dirs():
        p = os.path.join(root, "auth.machine-id")
        try:
            v = open(p, encoding="utf-8").read().strip()
            if v:
                dev["machineId"] = v
                break
        except OSError:
            continue
    if exe:
        mf = os.path.join(os.path.dirname(os.path.dirname(exe)), "build-manifest.json")
        try:
            with open(mf, encoding="utf-8") as fh:
                dev["version"] = str(json.load(fh).get("productVersion") or "")
        except Exception:
            pass
    return dev, exe


# ── 取 token ─────────────────────────────────────────────
def _read_store(root):
    raw_path = os.path.join(root, "auth.v1.dat")
    state_path = os.path.join(root, "Local State")
    if not (os.path.isfile(raw_path) and os.path.isfile(state_path)):
        return None
    with open(raw_path, "rb") as fh:
        raw = fh.read()
    if raw[:3] != b"v10":
        return None
    with open(state_path, "r", encoding="utf-8") as fh:
        state = json.load(fh)
    key_blob = base64.b64decode(state["os_crypt"]["encrypted_key"])
    sess = json.loads(_decrypt_gcm(_dpapi_unprotect(key_blob[5:]), raw[3:15], raw[15:]).decode("utf-8"))
    if not sess.get("token"):
        return None
    return sess


def get_token():
    for root in appdata_dirs():
        try:
            sess = _read_store(root)
            if sess:
                out = {"accessToken": sess.get("token") or "",
                       "refreshToken": sess.get("refreshToken") or ""}
                exp = coerce_exp(sess.get("expiresAt"))
                if exp:
                    out["expiresAt"] = exp  # epoch 秒，qoder_checkin.py 可直接比较
                return out
        except Exception:
            continue
    return None


# ── 写回 ─────────────────────────────────────────────────
def write_device(dev):
    doc = read_json(CONFIG_FILE, {})
    if not isinstance(doc, dict):
        doc = {}
    if not isinstance(doc.get("notify"), dict):
        doc["notify"] = {"qywxToken": "", "plusplusToken": "", "webhook": ""}
    if not isinstance(doc.get("baseUrls"), list) or not doc.get("baseUrls"):
        doc["baseUrls"] = ["https://openapi.qoder.com.cn"]
    if "refreshMarginH" not in doc:
        doc["refreshMarginH"] = 72
    doc["device"] = dev
    atomic_write_json(CONFIG_FILE, doc)


def write_token(tok):
    uid = jwt_uid(tok.get("accessToken") or "")
    doc = read_json(ACCOUNTS_FILE, None)
    accounts = doc.get("accounts") if isinstance(doc, dict) else (doc if isinstance(doc, list) else [])
    if not isinstance(accounts, list):
        accounts = []

    def fill(a):
        a["accessToken"] = tok["accessToken"]
        a["refreshToken"] = tok["refreshToken"]
        if tok.get("expiresAt"):
            a["expiresAt"] = tok["expiresAt"]
        if uid:
            a["uid"] = uid
        a.setdefault("name", "Qoder账号")

    hit = False
    for a in accounts:
        if not isinstance(a, dict):
            continue
        if (uid and str(a.get("uid")) == uid) or \
           (tok.get("refreshToken") and a.get("refreshToken") == tok["refreshToken"]):
            fill(a)
            hit = True
            break
    if not hit:
        for a in accounts:
            if isinstance(a, dict) and not a.get("accessToken") and not a.get("refreshToken") and not a.get("uid"):
                fill(a)
                hit = True
                break
    if not hit:
        new_account = {"name": "Qoder账号%d" % (len(accounts) + 1), "uid": uid,
                       "accessToken": tok["accessToken"], "refreshToken": tok["refreshToken"]}
        if tok.get("expiresAt"):
            new_account["expiresAt"] = tok["expiresAt"]
        accounts.append(new_account)
    atomic_write_json(ACCOUNTS_FILE, {"accounts": accounts})


def main(argv):
    args = [a.lower() for a in argv]
    if "--help" in args or "-h" in args:
        print(__doc__)
        return EXIT_OK
    as_json = "--json" in args
    no_write = "--no-write" in args or "--dry-run" in args

    dev, exe = get_device()
    tok = get_token()

    if as_json:
        print(json.dumps({"device": dev, "token": tok}, ensure_ascii=False, indent=2))
        return EXIT_OK if tok else EXIT_LOGIN_REQUIRED

    print("=" * 56)
    print("  ① Qoder 凭据提取（设备标识 + token，自动写回）")
    print("=" * 56)

    print("\n── 设备标识 ──")
    print("  runtime-info.exe:", exe or "未找到（签到请求会缺 Cosy-MachineToken，建议 QODER_UMID_EXE 指定）")
    mt = dev.get("machineToken") or ""
    print("  machineToken:", ("OK（长度 %d）" % len(mt)) if mt else "空")
    print("  machineId:", "OK（长度 %d）" % len(dev["machineId"]) if dev["machineId"] else "空")
    print("  version:", dev.get("version") or "空")
    if mt:
        if no_write:
            print("  ℹ️ 预览模式，未写回 %s" % os.path.basename(CONFIG_FILE))
        else:
            write_device(dev)
            print("  ✅ 已写入 %s" % os.path.basename(CONFIG_FILE))
    else:
        print("  ⚠️ machineToken 为空，跳过写回")

    print("\n── token ──")
    if tok:
        at = tok["accessToken"]
        exp = tok.get("expiresAt", 0)
        exp_s = (datetime.fromtimestamp(exp, tz=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")
                 if exp else "未知")
        print("  accessToken: %s...（长度 %d）" % (at[:6], len(at)))
        print("  refreshToken: %s...（长度 %d）" % (tok["refreshToken"][:6], len(tok["refreshToken"])))
        if exp:
            print("  过期时间: %s（epoch %d）" % (exp_s, exp))
        if no_write:
            print("  ℹ️ 预览模式，未写回 %s" % os.path.basename(ACCOUNTS_FILE))
        else:
            write_token(tok)
            print("  ✅ 已写入 %s（按 uid/refreshToken 去重）" % os.path.basename(ACCOUNTS_FILE))
    else:
        print("  ❌ 未读到有效会话。确认 Qoder 客户端已登录，且本脚本用「同一 Windows 用户」运行；")
        print("     或用环境变量 QODER_AUTH_DIR 指向含 auth.v1.dat 的目录。")
        return EXIT_LOGIN_REQUIRED
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
