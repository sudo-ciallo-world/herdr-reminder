# 停止 HerdrReminder（幂等）。加 -Uninstall 同时删除计划任务。
param([switch]$Uninstall)
Stop-ScheduledTask -TaskName 'HerdrReminder' -ErrorAction SilentlyContinue
$pidFile = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) 'runtime\reminder.pid'
if (Test-Path $pidFile) {
    $p = Get-CimInstance Win32_Process -Filter "ProcessId=$([int](Get-Content $pidFile))" -ErrorAction SilentlyContinue
    if ($p -and $p.CommandLine -like '*reminder.pyw*') { Stop-Process -Id $p.ProcessId -Force }
}
if ($Uninstall) { Unregister-ScheduledTask -TaskName 'HerdrReminder' -Confirm:$false -ErrorAction SilentlyContinue }
Write-Output 'HerdrReminder stopped'
