# Register FQT_Weekly_Check scheduled task (idempotent, ASCII-only comments for PS 5.1)
# Runs Monday 09:45 (15 minutes after FQT_Weekly_Refresh at 09:30).
# Never touches FQT_Web_Server.
$ErrorActionPreference = "Stop"
$repo = "D:\For_Coding\MyProjects\fund-quant-tool"
$py = "$repo\.venv\Scripts\python.exe"

$action = New-ScheduledTaskAction `
    -Execute $py -Argument "$repo\scripts\weekly_check.py" `
    -WorkingDirectory $repo

$trigger = New-ScheduledTaskTrigger -Weekly -At "09:45" -DaysOfWeek Monday
if (-not $trigger) { throw "weekly_check trigger is null" }

$settings = New-ScheduledTaskSettingsSet `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 15) `
    -StartWhenAvailable -WakeToRun `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName "FQT_Weekly_Check" -Action $action `
    -Trigger $trigger -Settings $settings -Force | Out-Null

if (-not (Get-ScheduledTask -TaskName "FQT_Weekly_Check" -ErrorAction SilentlyContinue)) {
    throw "post-check failed: FQT_Weekly_Check not registered"
}
Write-Host "done: FQT_Weekly_Check (Mon 09:45) registered and verified"
