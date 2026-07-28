# 注册量化日常 Windows 任务计划
# 用法（PowerShell 管理员或当前用户）:
#   Set-ExecutionPolicy -Scope Process Bypass
#   .\scripts\ops\register_windows_tasks.ps1

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path

$Python = $null
foreach ($VenvDir in @(".venv", ".venv1")) {
    $Candidate = Join-Path $RepoRoot "$VenvDir\Scripts\python.exe"
    if (Test-Path $Candidate) {
        $Python = $Candidate
        break
    }
}
if (-not $Python) {
    $Python = (Get-Command python -ErrorAction SilentlyContinue).Source
    if (-not $Python) {
        throw "未找到 Python。请先创建虚拟环境并安装依赖: python -m venv .venv; .\.venv\Scripts\pip install -r requirements.txt"
    }
}

function Register-QuantTask {
    param(
        [string]$Name,
        [string]$Time,      # HH:mm
        [string]$ScriptRel,
        [string]$Arguments = ""
    )
    $TaskName = "Quant$name"
    $ActionArguments = "`"$RepoRoot\$ScriptRel`""
    if ($Arguments) {
        $ActionArguments = "$ActionArguments $Arguments"
    }
    $Action = New-ScheduledTaskAction `
        -Execute $Python `
        -Argument $ActionArguments `
        -WorkingDirectory $RepoRoot
    $Trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At $Time
    $Settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Hours 8)
    Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Force | Out-Null
    $DisplayCommand = "$ScriptRel $Arguments".Trim()
    Write-Host "已注册: $TaskName @ 工作日 $Time -> $DisplayCommand"
}

Register-QuantTask -Name "Fetch"   -Time "07:30" -ScriptRel "scripts\fetch_market_data.py"
Register-QuantTask -Name "Morning" -Time "08:30" -ScriptRel "scripts\run_morning.py"
Register-QuantTask -Name "OpenExecute" -Time "09:31" -ScriptRel "scripts\run_open_execute.py"
Register-QuantTask -Name "Monitor" -Time "09:25" -ScriptRel "scripts\monitor.py" -Arguments "--loop"
Register-QuantTask -Name "Eod"     -Time "16:05" -ScriptRel "scripts\eod_review.py"

Write-Host ""
Write-Host "测试运行: schtasks /Run /TN QuantMorning"
Write-Host "查看任务: taskschd.msc"
