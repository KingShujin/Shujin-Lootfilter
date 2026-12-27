[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$GameDirectory,
    [Parameter(Mandatory)][string]$League
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Restart-EviMarket.ps1')
$taskName = 'Shujin Lootfilter - System Tray'
$tray = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot 'shujin_lootfilter_tray.exe')).Path
$Python = (Resolve-Path -LiteralPath $Python).Path
$GameDirectory = (Resolve-Path -LiteralPath $GameDirectory).Path.TrimEnd('\')
if ($League -match '["\x00-\x1f]') { throw 'The trade league name is invalid.' }
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
Stop-EviMarketTasks @($taskName)
$arguments = '"' + $Python + '" "' + $GameDirectory + '" "' + $League + '"'
$action = New-ScheduledTaskAction -Execute $tray -Argument $arguments -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $sid
$principal = New-ScheduledTaskPrincipal -UserId $sid -LogonType Interactive -RunLevel Limited
$options = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $options -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
