[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'

function Get-ShujinLegacyUpdateAction($Task, [string]$Updater) {
    if (@($Task.Actions).Count -ne 1) { return }
    $action = $Task.Actions[0]
    if ([IO.Path]::GetFileName($action.Execute) -ine 'powershell.exe' -or
        $action.Arguments -inotmatch ('^-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' +
                                     [regex]::Escape($Updater) + '"$')) { return }
    return $action
}

if ($MyInvocation.InvocationName -eq '.') { return }

$state = Join-Path $env:LOCALAPPDATA 'EviMarketFilter'
$app = Join-Path $state 'App'
if ($PSScriptRoot -ine $app) { return }
$task = Get-ScheduledTask -TaskName 'Shujin Lootfilter - Stable Updates' -TaskPath '\' -ErrorAction SilentlyContinue
if (-not $task) { return }
$legacy = Get-ShujinLegacyUpdateAction $task (Join-Path $state 'Update-EviMarket.ps1')
if (-not $legacy) { return }
$launcher = Join-Path $state 'ShujinUpdateLauncher.exe'
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) { throw 'The background update launcher is missing.' }
$action = New-ScheduledTaskAction -Execute $launcher -Argument '--check-app-update' -WorkingDirectory $state
Set-ScheduledTask -InputObject $task -Action $action | Out-Null
