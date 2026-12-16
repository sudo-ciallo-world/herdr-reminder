# 安装/更新并启动 HerdrReminder 计划任务（幂等，需管理员）。
# 登录时以最高权限运行（herdr 是管理员进程，普通权限连不上它的管道）；失败后每分钟重启。
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = 'C:\Users\user\AppData\Local\Programs\Python\Python312\pythonw.exe'
$action = New-ScheduledTaskAction -Execute $python -Argument "`"$here\reminder.pyw`"" -WorkingDirectory $here
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName 'HerdrReminder' -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Description 'herdr 批量完成提醒（独立于 Port Dashboard）' -Force | Out-Null
Stop-ScheduledTask -TaskName 'HerdrReminder' -ErrorAction SilentlyContinue
Start-ScheduledTask -TaskName 'HerdrReminder'
Write-Output 'HerdrReminder installed and started'
