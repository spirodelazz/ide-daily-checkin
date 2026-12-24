<div align="center">

# ide-daily-checkin

**Windows / macOS 上 WorkBuddy / Qoder / Trae CN 每日自动签到**

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011%20%7C%20macOS-0078D4.svg)](#环境要求)
[![Python](https://img.shields.io/badge/python-3.9%2B-3776AB.svg)](#环境要求)
[![CI](https://github.com/spirodelazz/ide-daily-checkin/actions/workflows/ci.yml/badge.svg)](https://github.com/spirodelazz/ide-daily-checkin/actions/workflows/ci.yml)

</div>

在每天固定时点静默完成 WorkBuddy（腾讯）、Qoder（阿里）、Trae CN（字节）三个 AI IDE 的每日签到与积分领取。Windows 用一个计划任务跑三套；macOS 用 launchd LaunchAgent 跑 WorkBuddy 与 Trae CN（Qoder 仅 Windows）。全程无窗口，重复运行不会多领，错过的时点开机后自动补跑。

> **非官方工具**：与腾讯、阿里、字节均无隶属关系。签到接口由客户端本地凭据与网络请求逆向得到，可能随时变更且不另行通知。请仅用于自己的账号，风险自负。

## 支持情况

| 客户端 | 每日收益 | 凭据来源 | 平台 |
|---|---|---|---|
| WorkBuddy | 每日积分 + 成长中心全套 | 桌面端登录写入的加密凭据，运行时经客户端原生接口解密 | Windows / macOS |
| Qoder | 100 Credits | `qoder_extract.py` 一次性解密提取（DPAPI + AES-GCM） | 仅 Windows |
| Trae CN | 200 积分 | 每次运行实时解密 `storage.json`，自包含信封无需客户端参与；token 不足 3 天时借客户端续期 | Windows / macOS |

> WorkBuddy 5.13.1 起桌面端把凭据迁到 `~/.workbuddy/auth/workbuddy-desktop.info`（Windows / macOS 相同），旧位置 `%LOCALAPPDATA%\CodeBuddyExtension\...`、`~/Library/Application Support/CodeBuddyExtension/...` 仅作兜底；Trae 凭据在 `~/Library/Application Support/Trae CN/User/globalStorage/storage.json`。

三套的接口契约与踩坑记录见[文档](#文档)。

## 环境要求

- Windows 10 / 11 或 macOS 12+
- Python 3.9+，无第三方依赖（Windows 计划任务用 `pythonw.exe` 静默运行，macOS 用 `python3`）
- Node.js ≥ 22，可选，仅 Trae 签到需要（macOS 可用 `brew install node` 安装）
- 各客户端登录一次；macOS 仅需 WorkBuddy 与 Trae CN（Qoder 不参与）

## 快速开始

无需管理员权限。

```powershell
git clone https://github.com/spirodelazz/ide-daily-checkin.git
cd ide-daily-checkin

# ① 提取 Qoder 凭据（只需一次；须用登录 Qoder 的同一 Windows 用户运行）
python scripts\qoder_extract.py

# ② 注册统一计划任务（10:20 主跑，12:20 / 14:20 收旅行礼物，15:00 / 20:30 兜底）
powershell -ExecutionPolicy Bypass -File scripts\install-all-checkin.ps1

# 可选：同时启用连签保活（10:00 / 18:00；启用前请阅读 docs/workbuddy.md 的连签保活注意事项）
# powershell -ExecutionPolicy Bypass -File scripts\install-all-checkin.ps1 -WithStreak

# ③ 查看结果
Get-Content scripts\all_checkin.log -Tail 5
```

macOS（WorkBuddy + Trae CN，Qoder 不参与）：

```bash
git clone https://github.com/spirodelazz/ide-daily-checkin.git
cd ide-daily-checkin

# ① 注册 launchd 任务（统一签到：WorkBuddy + Trae CN，可重复运行）
bash scripts/install-all-checkin-macos.sh

# 可选：同时启用连签保活（10:00 / 18:00；启用前请阅读 docs/workbuddy.md 的 macOS 注意事项）
# bash scripts/install-all-checkin-macos.sh --with-streak

# ② 查看结果（需要立即跑一次时：launchctl kickstart gui/$(id -u)/com.idecheckin.all）
tail -n 5 scripts/all_checkin.log
```

macOS 卸载：`bash scripts/install-all-checkin-macos.sh --uninstall`。连签保活默认不安装：无头 CLI 会话与桌面端共用登录态，5.13.2 上触发过桌面端刷新登录态失败被登出（Windows 与 macOS 均复现）；确认无影响后可用 `--with-streak` 启用。完整步骤与排障见 [macOS 安装与使用](#macos-安装与使用)。

WorkBuddy 与 Trae 没有提取步骤，脚本每次运行自动读取客户端凭据。

安装脚本默认先注销六个单系统任务，`-KeepExisting` 可保留已有任务。连签保活（`WorkBuddyStreakWarmup`）默认不安装：无头 CLI 会话与桌面端共用登录态，5.13.2 上曾触发桌面端 `login-expired` 被登出（macOS 与 Windows 均复现过）；不带 `-WithStreak` 重装会移除已有的 `WorkBuddyStreakWarmup`，需要时加 `-WithStreak` 启用（Windows 10:00 + 18:00，macOS 加 `--with-streak`）。卸载：

```powershell
Unregister-ScheduledTask -TaskName "AllAutoCheckin" -Confirm:$false
```

单系统独立部署与统一任务二选一：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install-qoder-windows.ps1
powershell -ExecutionPolicy Bypass -File scripts\install-trae-windows.ps1
```

WorkBuddy 的单系统任务（`WorkBuddyAutoSignin`、`WorkBuddyGrowthPoll`）由上游仓库的 `install-windows.ps1` 注册，本仓库不收录该脚本，默认部署也不注册它们。要单独开启整点高频轮询，见 [docs/workbuddy.md](docs/workbuddy.md)。

## macOS 安装与使用

macOS 通过 launchd LaunchAgent 定时运行，不需要管理员权限，也不依赖终端保持打开。仅支持 WorkBuddy 与 Trae CN（Qoder 仅 Windows）。

### 1. 准备

1. 安装并登录 WorkBuddy 与 Trae CN 桌面端（至少打开登录一次）。
2. 确认依赖可用：

   ```bash
   python3 -V    # 需 3.9+
   node -v       # 需 22+，仅 Trae 签到需要
   ```

   没有 Node.js 时可用 Homebrew 安装：`brew install node`。
3. 确认客户端已生成凭据（路径随客户端版本可能变化）：

   ```bash
   ls -l "$HOME/.workbuddy/auth/workbuddy-desktop.info" \
         "$HOME/Library/Application Support/Trae CN/User/globalStorage/storage.json"
   ```

   WorkBuddy 5.13.1 之前的旧位置 `~/Library/Application Support/CodeBuddyExtension/Data/Public/auth/workbuddy-desktop.info` 仍兼容。

### 2. 安装任务

在仓库根目录执行：

```bash
# 统一签到（WorkBuddy + Trae CN）
bash scripts/install-all-checkin-macos.sh

# 可选：同时启用连签保活（10:00 / 18:00）
bash scripts/install-all-checkin-macos.sh --with-streak
```

脚本会：

- 在 `~/Library/LaunchAgents/` 生成 `com.idecheckin.all.plist`（启用连签保活时同时生成 `com.idecheckin.streakwarmup.plist`）
- 通过 `launchctl bootstrap` 加载并启用任务
- 可重复运行；不带 `--with-streak` 重装时会移除已有的连签保活任务

固定时点（本地时间）：

| 任务（Label） | 时点 | 内容 |
|---|---|---|
| `com.idecheckin.all` | 10:20 主跑，12:20 / 14:20 / 15:00 / 20:30 兜底 | Trae token 续期 → WorkBuddy 签到与成长中心 → Trae 签到 |
| `com.idecheckin.streakwarmup`（可选） | 10:00、18:00 | WorkBuddy 成长中心连签保活（无头 CLI 会话 + 复核） |

如果 `python3` / `node` 不在 PATH，或想固定版本，可在安装时显式指定：

```bash
PYTHON_BIN=/opt/homebrew/bin/python3 NODE_BIN=/opt/homebrew/bin/node \
  bash scripts/install-all-checkin-macos.sh --with-streak
```

### 3. 验证安装

```bash
# 任务是否已加载
launchctl list | grep idecheckin

# 离线体检与 Trae 凭据剩余天数
python3 scripts/signin.py doctor
node scripts/trae_keepalive.mjs --status

# 立即跑一次统一签到并查看汇总
launchctl kickstart gui/$(id -u)/com.idecheckin.all
sleep 15
tail -n 5 scripts/all_checkin.log
```

`all_checkin.log` 最后一行 `summary` 应为 `{"ok": 3, "login_required": 0, "failed": 0}`（macOS 没有 Qoder 步骤，共 3 步：Trae 续期、WorkBuddy、Trae 签到）。

### 4. 常用命令

| 操作 | 命令 |
|---|---|
| 立即跑统一签到 | `launchctl kickstart gui/$(id -u)/com.idecheckin.all` |
| 立即跑连签保活（需已启用） | `launchctl kickstart gui/$(id -u)/com.idecheckin.streakwarmup` |
| 查看任务状态 | `launchctl list \| grep idecheckin` |
| 看汇总日志 | `tail -n 5 scripts/all_checkin.log` |
| 看 WorkBuddy 明细 | `tail -n 5 scripts/signin.log` |
| 看 Trae 明细 / 续期 | `tail -n 5 scripts/trae_checkin.log scripts/trae_keepalive.log` |
| 看 launchd 包装日志 | `tail -n 20 scripts/launchd-all.out.log scripts/launchd-all.err.log` |
| 临时停用统一签到 | `launchctl bootout gui/$(id -u)/com.idecheckin.all` |
| 重新启用 | `bash scripts/install-all-checkin-macos.sh` |
| 卸载全部任务 | `bash scripts/install-all-checkin-macos.sh --uninstall` |

### 5. macOS 注意事项

- 无需保持终端打开；合盖睡眠期间不会运行，唤醒后 launchd 会补触错过的时点一次。
- Trae token 剩余不足 3 天时，续期步骤会拉起 `/Applications/Trae CN.app`，续期完成后可关闭窗口；客户端已在运行时会直接跳过。
- 连签保活默认不安装：无头 CLI 会话与桌面端共用登录态，5.13.2 上触发过桌面端刷新登录态失败被登出（Windows 与 macOS 均复现）。启用后若桌面端提示登录失效，重新登录即可，必要时重装（不带 `--with-streak`）或 `--uninstall` 停用。
- 同一天连签只计 1 次；若当天桌面端已经产生过会话，保活脚本复探不会增长并返回退出码 3（`no-growth`），属于正常现象，次日首次运行才能验证 +1。
- WorkBuddy 需要保持客户端已安装（GUI 不必常驻）；凭据由客户端运行时解密，不落盘明文。
- 凭据路径与客户端升级相关：macOS 下 WorkBuddy 优先读 `~/.workbuddy/auth/workbuddy-desktop.info`，Trae 读 `~/Library/Application Support/Trae CN/User/globalStorage/storage.json`。

## 使用

| 操作 | Windows | macOS |
|---|---|---|
| 立即跑一次 | `Start-ScheduledTask -TaskName 'AllAutoCheckin'` | `launchctl kickstart gui/$(id -u)/com.idecheckin.all` |
| 前台看输出 | `python scripts\run_all_checkin.py` | `python3 scripts/run_all_checkin.py` |
| WorkBuddy 凭据体检 | `python scripts\signin.py doctor` | `python3 scripts/signin.py doctor` |
| 查 WorkBuddy 状态 | `python scripts\signin.py status` | `python3 scripts/signin.py status` |
| 查连签天数 | `python scripts\probe_streak.py`（加 `--days` 只输出天数） | `python3 scripts/probe_streak.py --days` |
| 看待人工任务 | `Get-Content scripts\all_checkin.log -Tail 1 \| ConvertFrom-Json \| Select-Object -ExpandProperty pending_manual` | `tail -n 1 scripts/all_checkin.log` |
| 单跑 Trae | `node scripts\trae_checkin_api.mjs --trigger manual` | `node scripts/trae_checkin_api.mjs --trigger manual` |
| 查 Trae 凭据剩余天数 | `node scripts\trae_keepalive.mjs --status` | `node scripts/trae_keepalive.mjs --status` |
| 手动续期 Trae | `node scripts\trae_keepalive.mjs`（加 `--dry-run` 只看会不会动手） | `node scripts/trae_keepalive.mjs` |
| 连签保活试跑 | `python scripts\streak_warmup.py --dry-run` | `python3 scripts/streak_warmup.py --dry-run` |
| 立即跑连签保活 | `Start-ScheduledTask -TaskName 'WorkBuddyStreakWarmup'`（需先 `-WithStreak`） | `launchctl kickstart gui/$(id -u)/com.idecheckin.streakwarmup`（需先 `--with-streak`） |
| 查任务状态 | `Get-ScheduledTask -TaskName 'AllAutoCheckin'` | `launchctl list \| grep idecheckin` |

## 计划任务

所有时点集中定义在 `scripts/schedule.json`（任务名 / label / 每日时点 / 超时分钟数）：Windows 与 macOS 安装脚本直接读取它，修改时点只需改这一处并同步下方表格（`tests/test_schedule.py` 会校验 README 表格与配置一致）。

### Windows

| 任务名 | 触发（北京时间） | 内容 |
|---|---|---|
| `AllAutoCheckin` | 10:20 主跑，12:20 / 14:20 收旅行礼物，15:00 / 20:30 兜底 | 先做 Trae 凭据续期（临期才动手），再顺序跑三套签到，时限 20 分钟 |
| `WorkBuddyStreakWarmup`（可选，`-WithStreak`） | 10:00，失败当日 18:00 重试 | 连签保活：用无头 CLI 跑一次极简会话，再用探针复核天数是否增长，时限 10 分钟；默认不装，无头 CLI 会话可能影响桌面端登录态 |

两个任务都用 `pythonw.exe` 启动，不弹控制台；`WorkBuddyStreakWarmup` 默认不注册，`-WithStreak` 才创建。主跑时间定在 10:20，是因为 Qoder 额度在 10:00（UTC+8）刷新；12:20 与 14:20 两轮专收旅行礼物，Buddy 在主跑时派出后要 2~4 小时才到达。轮询用多个独立 Daily 触发器而非重复间隔，后者错过会永久跳过。任务在任务计划程序中默认隐藏，需要「查看 → 显示隐藏的任务」；任务 XML 里存的是 UTC 时间。

### macOS

由 `install-all-checkin-macos.sh` 在 `~/Library/LaunchAgents/` 注册 LaunchAgent（默认只装统一签到）：

| 任务名（Label） | 触发（本地时间） | 内容 |
|---|---|---|
| `com.idecheckin.all` | 10:20、12:20、14:20、15:00、20:30 | `run_all_checkin.py`：Trae 续期 + WorkBuddy 签到/成长中心 + Trae 签到 |
| `com.idecheckin.streakwarmup`（可选，`--with-streak`） | 10:00、18:00 | `streak_warmup.py`：连签保活；默认不装，无头 CLI 会话可能影响桌面端登录态 |

launchd 的 `StartCalendarInterval` 在睡眠唤醒后会补触一次；plist 里设置了 `AbandonProcessGroup`，避免作业退出时收掉 Trae 续期拉起的客户端。launchd 的 stdout/stderr 在 `scripts/launchd-all.out.log` / `launchd-all.err.log`（连签保活为 `launchd-streak.out.log` / `launchd-streak.err.log`），业务日志仍只看 `scripts/all_checkin.log`。

时点选择、触发器语义与单系统任务的关系见 [docs/workbuddy.md](docs/workbuddy.md)。

## 目录结构

```
ide-daily-checkin/
├── scripts/
│   ├── common.py                    共享基建（北京时间、结果协议、JSON/JWT、单实例锁）
│   ├── schedule.json                计划任务时点唯一来源（Windows / macOS 安装脚本读取）
│   ├── workbuddy_auth_helper.cjs    WorkBuddy 凭据助手（由 signin.py 经客户端运行时执行）
│   ├── run_all_checkin.py           统一主控（续期 + 三套签到，汇总 all_checkin.log）
│   ├── install-all-checkin.ps1      注册统一任务（Windows）
│   ├── install-all-checkin-macos.sh 注册 launchd 任务（macOS）
│   ├── signin.py                    WorkBuddy 签到
│   ├── streak_warmup.py             连签保活（无头 CLI 会话 + 复核）
│   ├── probe_streak.py              连签状态探针（只读）
│   ├── qoder_checkin.py             Qoder 签到
│   ├── qoder_extract.py             Qoder 凭据提取
│   ├── trae_auth.mjs                Trae 凭据读取（解密 + 设备号），被下面两个脚本共用
│   ├── trae_keepalive.mjs           Trae 登录态续期（临期拉起客户端并复核）
│   └── trae_checkin_api.mjs         Trae 签到（纯 API）
├── tests/                           离线契约与单元测试（Python unittest + Node node:test）
├── ruff.toml                        Python lint 配置（ruff）
├── package.json / package-lock.json / eslint.config.mjs
│                                    JS 开发/CI 工具链（仅 lint 与测试，运行时零 npm 依赖）
├── docs/
│   ├── workbuddy.md                 WorkBuddy 原理与任务配置
│   ├── qoder.md                     Qoder 部署与排障
│   ├── qoder-internals.md           Qoder 接口契约与解密链路
│   └── trae.md                      Trae 纯 API 方案与字段坑
└── CHANGELOG.md
```

`qoder_config.json`、`qoder_accounts.json`、`.qoder_token_cache.json`、全部 `*.log`、运行状态（`.streak_state.json`、`.pending_manual.json`）与单实例锁（`.run_all.lock`、`.streak_warmup.lock`）已在 `.gitignore` 中排除。

## 日志

日常只需要看 `scripts/all_checkin.log`：每次运行先汇入各步的新增明细行（`script` 字段区分归属），最后一行是汇总。`all_checkin.log` 超过 2MB 会在下次统一签到开始时自动轮转为 `.log.1`~`.log.3`（保留 3 份）。各脚本另有自己的原生日志，`trae_keepalive.log` 记凭据剩余天数与续期结果，`streak_warmup.log` 是连签保活的会话与复核过程。同一时间只允许一个统一签到或连签保活实例运行，重复触发会记一条 `SKIPPED` 后跳过。

## 常见问题

| 现象 | 处理 |
|---|---|
| Qoder `LOGIN_REQUIRED` | 同一 Windows 用户重跑 `python scripts\qoder_extract.py` |
| Qoder `PENDING` | 每日活动未下发，等后续轮询兜底 |
| Qoder 连续 `ERROR` | 清空 `HTTP(S)_PROXY` 后重试 |
| WorkBuddy `AUTH_*` 或断签 | 桌面端重新登录，再跑 `python scripts\signin.py doctor`（macOS 用 `python3`） |
| WorkBuddy 凌晨显示「今日未签到」 | 正常，签到在主跑 10:20，零点不跑 |
| WorkBuddy 成长中心报 403 `no active buddy` | 账号尚未在客户端创建 Buddy，属业务状态，签到与任务领奖不受影响；在客户端成长中心创建 Buddy 后恢复 |
| 连签保活后桌面端提示登录失效 | 无头 CLI 会话与桌面端共用登录态，5.13.2 上会触发客户端刷新登录态失败并被登出；在桌面端重新登录即可。连签保活默认不安装，需要时用 `-WithStreak`（Windows）或 `--with-streak`（macOS）启用，停用重装不带开关即可 |
| macOS `launchctl list \| grep idecheckin` 无输出 | 重新执行 `bash scripts/install-all-checkin-macos.sh`；检查 `~/Library/LaunchAgents/com.idecheckin.*.plist` 是否存在 |
| macOS 任务执行时报找不到 python3/node | 用 `PYTHON_BIN=... NODE_BIN=... bash scripts/install-all-checkin-macos.sh` 重新安装，把绝对路径写入 plist |
| macOS 找不到 WorkBuddy / Trae 凭据 | 确认对应客户端已登录；WorkBuddy 检查 `~/.workbuddy/auth/workbuddy-desktop.info`，Trae 检查 `~/Library/Application Support/Trae CN/User/globalStorage/storage.json` |
| WorkBuddy 成长中心仍有未领取项 | 真人任务、能量不足、档位未解锁、抽奖次数为 0、旅行在途，都属预期。详见 [docs/workbuddy.md](docs/workbuddy.md#成长中心自动领哪些哪些领不到) |
| 成长中心连签与签到连签对不上 | 两个独立计数，见 [docs/workbuddy.md](docs/workbuddy.md#两个连签不是同一个数) |
| Trae `LOGIN_REQUIRED` | token 已过期，`node scripts\trae_keepalive.mjs` 可自动续期；仍失败则手动打开一次 Trae 确认登录态 |
| Trae `tokenDaysLeft` 持续下降 | 正常，有效期 14 天。低于 3 天时续期步骤会自动接管 |

客户端不运行时，Qoder 与 Trae 可以签到（纯 HTTP 调用）。WorkBuddy 需要客户端已安装，因为要拉起内部辅助进程解密凭据，但 GUI 不必在运行。

## 安全

- 凭据文件与日志仅存在本地，已在 `.gitignore`。修改忽略规则前确认这几条还在。
- WorkBuddy 5.13.1 起凭据位于 `~/.workbuddy/auth/workbuddy-desktop.info`（Windows / macOS 相同），Trae 凭据在 macOS 位于 `~/Library/Application Support/Trae CN/User/globalStorage/storage.json`，均只在运行时读取解密，不落盘副本。
- 脚本默认不打印令牌。`qoder_extract.py --json` 会输出明文 token，仅排错时使用。
- Qoder 凭据解密依赖 DPAPI，必须在登录 Qoder 的同一 Windows 用户下提取。

## 文档

- [docs/workbuddy.md](docs/workbuddy.md)：原理、任务配置与连签保活
- [docs/qoder.md](docs/qoder.md)：原理、部署与已知问题
- [docs/qoder-internals.md](docs/qoder-internals.md)：接口契约、状态机与解密链路
- [docs/trae.md](docs/trae.md)：纯 API 方案与字段坑
- [CHANGELOG.md](CHANGELOG.md)：版本变更

## 贡献

欢迎 Issue 与 PR。改动后至少跑一次与 CI 一致的检查：

```bash
python -m unittest discover -s tests -v
ruff check scripts tests

npm ci
npm run lint
npm test

bash -n scripts/install-all-checkin-macos.sh
shellcheck scripts/install-all-checkin-macos.sh

# Python 语法编译（Windows 命令分隔符为 \）
python -m py_compile scripts/common.py scripts/run_all_checkin.py scripts/qoder_checkin.py scripts/qoder_extract.py scripts/signin.py scripts/streak_warmup.py scripts/probe_streak.py
```

## 许可证

[MIT](LICENSE) © 2026 spirodelazz。`signin.py` 来自 [88lin/workbuddy-auto-signin](https://github.com/88lin/workbuddy-auto-signin)，Qoder 脚本改编自 [wallechfox/qoder-checkin](https://github.com/wallechfox/qoder-checkin)，Trae 方案参考 [BlueChonk/trae-daily-checkin](https://github.com/BlueChonk/trae-daily-checkin)。
