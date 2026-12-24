# install-all-checkin.ps1 - unified daily checkin task installer (Qoder + WorkBuddy + Trae CN)
#
# Replaces the six per-system scheduled tasks with ONE task "AllAutoCheckin"
# that runs run_all_checkin.py (pythonw, sequential, all three idempotent).
# The runner also refreshes the Trae CN login token first when it is about to
# expire (trae_keepalive.mjs), so a stale token no longer silently breaks checkin.
#
# Triggers: read from schedule.json (unified.windows.daily), currently 10:20 main
#           run after Qoder's 10:00 credit refresh, 12:20 / 14:20 for travel
#           rewards, 15:00 / 20:30 catch-up. Edit schedule.json to change them.
#
# Old tasks removed by default (re-installable anytime via the per-system
# install-*.ps1 / install-windows.ps1 scripts). Use -KeepExisting to skip removal.
#
# Streak warmup (WorkBuddyStreakWarmup) is NOT installed by default: the headless
# CLI session shares login state with the desktop client and can invalidate it.
# Use -WithStreak to register it (10:00, retry 18:00).
#
# Uninstall:
#   Unregister-ScheduledTask -TaskName "AllAutoCheckin" -Confirm:$false

param([switch]$KeepExisting, [switch]$WithStreak)

$ErrorActionPreference = "Stop"

$scheduleFile = Join-Path $PSScriptRoot "schedule.json"
if (-not (Test-Path $scheduleFile)) {
    Write-Host "schedule.json not found next to this script." -ForegroundColor Red
    exit 1
}
$schedule = Get-Content $scheduleFile -Raw -Encoding UTF8 | ConvertFrom-Json
$job = $schedule.unified.windows
$taskName = $job.task
$streakJob = $schedule.streak.windows
$streakTaskName = $streakJob.task

$ManualPythonw = ""   # e.g. C:\Python313\pythonw.exe

function Find-Pythonw {
    $c = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
    if ($c -and (Test-Path $c)) { return $c }
    $py = (Get-Command python -ErrorAction SilentlyContinue).Source
    if ($py) {
        $c = Join-Path (Split-Path $py) "pythonw.exe"
        if (Test-Path $c) { return $c }
    }
    foreach ($pat in @(
        "C:\Python3*\pythonw.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python3*\pythonw.exe",
        "C:\Program Files\Python3*\pythonw.exe"
    )) {
        $hit = Get-ChildItem $pat -ErrorAction SilentlyContinue |
               Sort-Object FullName -Descending | Select-Object -First 1
        if ($hit) { return $hit.FullName }
    }
    return $null
}

Write-Host ""
Write-Host "Unified daily checkin - one-shot installer" -ForegroundColor Cyan
Write-Host ("-" * 46) -ForegroundColor DarkGray

# --- 1. locate pythonw ---
Write-Host "[1/5] locate pythonw.exe ..." -NoNewline
$pythonw = $ManualPythonw
if (-not $pythonw -or -not (Test-Path $pythonw)) { $pythonw = Find-Pythonw }
if (-not $pythonw -or -not (Test-Path $pythonw)) {
    Write-Host " failed" -ForegroundColor Red
    Write-Host "pythonw.exe not found. Install Python 3 first, or set `$ManualPythonw." -ForegroundColor Yellow
    exit 1
}
Write-Host " $pythonw" -ForegroundColor Green

# --- 2. locate run_all_checkin.py ---
Write-Host "[2/5] locate run_all_checkin.py ..." -NoNewline
$runner = Join-Path $PSScriptRoot "run_all_checkin.py"
if (-not (Test-Path $runner)) {
    Write-Host " failed" -ForegroundColor Red
    Write-Host "run_all_checkin.py not found next to this script." -ForegroundColor Yellow
    exit 1
}
$runner = (Resolve-Path $runner).Path
Write-Host " $runner" -ForegroundColor Green

# --- 2.5 preflight checks (warnings only, never block install) ---
$nodeFound = (Get-Command node -ErrorAction SilentlyContinue).Source
if (-not $nodeFound) {
    foreach ($cand in @("C:\Program Files\nodejs\node.exe", (Join-Path $env:LOCALAPPDATA "Programs\nodejs\node.exe"))) {
        if (Test-Path $cand) { $nodeFound = $cand; break }
    }
}
if (-not $nodeFound) {
    Write-Host "WARNING: node.exe not found. Trae CN steps need Node.js >= 22; install it before the first run." -ForegroundColor Yellow
}
$qoderAccounts = Join-Path $PSScriptRoot "qoder_accounts.json"
if (-not (Test-Path $qoderAccounts)) {
    Write-Host "WARNING: qoder_accounts.json not found. Run 'python qoder_extract.py' once, or the Qoder step will report login_required." -ForegroundColor Yellow
}
$wbAuth = Join-Path $env:LOCALAPPDATA "CodeBuddyExtension\Data\Public\auth\workbuddy-desktop.info"
if (-not (Test-Path $wbAuth)) {
    Write-Host "WARNING: WorkBuddy credentials not found at $wbAuth. Log into WorkBuddy desktop first." -ForegroundColor Yellow
}
$traeStorage = Join-Path $env:APPDATA "Trae CN\User\globalStorage\storage.json"
if (-not (Test-Path $traeStorage)) {
    Write-Host "WARNING: Trae CN credentials not found at $traeStorage. Log into Trae CN desktop first." -ForegroundColor Yellow
}

# --- 3. remove old per-system tasks (optional) ---
$oldTasks = @("WorkBuddyAutoSignin", "WorkBuddyGrowthPoll", "QoderAutoSignin", "QoderSigninPoll", "TraeAutoSignin", "TraeSigninPoll")
if (-not $KeepExisting) {
    Write-Host "[3/5] remove old per-system tasks ..." -NoNewline
    foreach ($t in $oldTasks) {
        $existing = Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue
        if ($existing) {
            Unregister-ScheduledTask -TaskName $t -Confirm:$false
            Write-Host "" ; Write-Host "  removed $t" -ForegroundColor DarkGray
        }
    }
    Write-Host " done" -ForegroundColor Green
} else {
    Write-Host "[3/5] keep existing tasks (-KeepExisting)" -ForegroundColor Yellow
}

# --- 4. create unified task ---
Write-Host "[4/5] create $taskName ..." -NoNewline
try {
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive
    $act = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$runner`"" -WorkingDirectory $PSScriptRoot
    # Independent Daily triggers (missed repetitions are skipped forever;
    # missed independent triggers catch up on next boot via StartWhenAvailable)
    # 时点来自 schedule.json：12:20 / 14:20 专收旅行礼物（主跑派出后 Buddy 需
    # 1~4 小时到达），15:00 / 20:30 兜底。
    $tris = @()
    foreach ($hh in $job.daily) {
        $tris += New-ScheduledTaskTrigger -Daily -At $hh
    }
    $set = New-ScheduledTaskSettingsSet -StartWhenAvailable -Hidden `
            -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries `
            -ExecutionTimeLimit (New-TimeSpan -Minutes ([int]$job.limit_minutes))
    Register-ScheduledTask -TaskName $taskName `
        -Action $act -Trigger $tris -Settings $set -Principal $principal `
        -Description "Unified daily checkin: Trae token keepalive + WorkBuddy + Qoder + Trae CN (all idempotent)" -Force | Out-Null
} catch {
    Write-Host " failed" -ForegroundColor Red
    Write-Host "Error: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
Write-Host " done" -ForegroundColor Green

# --- 5. streak warmup task (default off) ---
if ($WithStreak) {
    Write-Host "[5/5] create $streakTaskName ..." -NoNewline
    $streak = Join-Path $PSScriptRoot "streak_warmup.py"
    if (-not (Test-Path $streak)) {
        Write-Host " failed" -ForegroundColor Red
        Write-Host "streak_warmup.py not found next to this script." -ForegroundColor Yellow
        exit 1
    }
    $streak = (Resolve-Path $streak).Path
    try {
        $sAct = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$streak`"" -WorkingDirectory $PSScriptRoot
        $sTris = @()
        foreach ($hh in $streakJob.daily) {
            $sTris += New-ScheduledTaskTrigger -Daily -At $hh
        }
        $sSet = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
                -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
                -ExecutionTimeLimit (New-TimeSpan -Minutes ([int]$streakJob.limit_minutes))
        Register-ScheduledTask -TaskName $streakTaskName `
            -Action $sAct -Trigger $sTris -Settings $sSet -Principal $principal `
            -Description "WorkBuddy growth-center streak: run one headless CLI session per day, verify streak days grow, retry at 18:00 if the 10:00 run failed" -Force | Out-Null
        Write-Host " done" -ForegroundColor Green
    } catch {
        Write-Host " failed" -ForegroundColor Red
        Write-Host "Error: $($_.Exception.Message)" -ForegroundColor Red
        exit 1
    }
} else {
    Write-Host "[5/5] remove $streakTaskName ..." -NoNewline
    $existing = Get-ScheduledTask -TaskName $streakTaskName -ErrorAction SilentlyContinue
    if ($existing) {
        Unregister-ScheduledTask -TaskName $streakTaskName -Confirm:$false
    }
    Write-Host " done" -ForegroundColor Green
}

# --- report ---
Write-Host ""
Write-Host "Unified task registered:" -ForegroundColor Green
$t = Get-ScheduledTask -TaskName $taskName
$i = Get-ScheduledTaskInfo -TaskName $taskName
Write-Host ("  {0}  {1}  daily {2}" -f $taskName, $t.State, ($job.daily -join " / "))
Write-Host ("  next run {0}" -f $i.NextRunTime) -ForegroundColor DarkGray
if ($WithStreak) {
    $st = Get-ScheduledTask -TaskName $streakTaskName
    Write-Host ("  {0}  {1}  daily {2}" -f $streakTaskName, $st.State, ($streakJob.daily -join " / "))
} else {
    Write-Host ("  {0}  not installed (-WithStreak to enable; headless CLI session may invalidate desktop login)" -f $streakTaskName) -ForegroundColor DarkGray
}
Write-Host ""

Write-Host ""
$logFile = Join-Path $PSScriptRoot "all_checkin.log"
Write-Host "Combined log: $logFile" -ForegroundColor Cyan
Write-Host "Per-system logs: signin.log / qoder_checkin.log / trae_checkin.log (same dir)" -ForegroundColor DarkGray
Write-Host ""
Write-Host "Manual run (foreground):" -ForegroundColor DarkGray
Write-Host "  python `"$runner`"" -ForegroundColor DarkGray
Write-Host "Uninstall:" -ForegroundColor DarkGray
Write-Host ('  Unregister-ScheduledTask -TaskName "' + $taskName + '" -Confirm:$false') -ForegroundColor DarkGray
Write-Host ""
