[CmdletBinding()]
param([switch]$ConfirmRemoval)

$ErrorActionPreference = 'Stop'
$state = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'EviMarketFilter'
$app = Join-Path $state 'App'
$runtime = Join-Path $state 'Runtime'
$directories = @($app, $runtime, (Join-Path $state 'App.previous'), (Join-Path $state 'ReleaseTools'))
$tasks = @('Evi Market Adaptive - Refresh Prices', 'Evi Market Adaptive - Reload in Hideout',
           'Evi Market Adaptive - Item Tooltip', 'Shujin Lootfilter - Stable Updates', 'Shujin Lootfilter - System Tray')
$restart = Join-Path $PSScriptRoot 'Restart-EviMarket.ps1'
if (-not (Test-Path -LiteralPath $restart -PathType Leaf)) { $restart = Join-Path $app 'Restart-EviMarket.ps1' }
. $restart

if ($ConfirmRemoval) {
    Add-Type -AssemblyName System.Windows.Forms
    $choice = [Windows.Forms.MessageBox]::Show('Remove Shujin Lootfilter? Filter settings and backups will be kept.',
        'Shujin Lootfilter', 'YesNo', 'Question')
    if ($choice -ne [Windows.Forms.DialogResult]::Yes) { return }
}

foreach ($path in @($state) + $directories) {
    $entry = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
    if ($entry -and ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Setup will not remove a redirected installation directory: $path"
    }
}

$mutex = [Threading.Mutex]::new($false, 'Local\EviMarketAdaptiveUpdate')
$locked = $false
try {
    try { $locked = $mutex.WaitOne(0) }
    catch [Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { throw 'Wait for the current app update to finish before removing Shujin Lootfilter.' }

    Get-EviMarketProcess -Entry @('evi_market_helper.py') -AppDirectories @($app) |
        ForEach-Object { Stop-EviMarketProcess $_ }
    Stop-EviMarketTasks $tasks
    Get-EviMarketProcess -Entry @('evi_price_tooltip.py','evi_filter_reload.py','refresh_market_filter.py') -AppDirectories @($app) |
        ForEach-Object { Stop-EviMarketProcess $_ }
    foreach ($name in $tasks) {
        if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
            Unregister-ScheduledTask -TaskName $name -Confirm:$false
        }
    }
    foreach ($path in $directories) {
        if (Test-Path -LiteralPath $path -PathType Container) { Remove-Item -LiteralPath $path -Recurse -Force }
    }
    $programs = [Environment]::GetFolderPath('Programs')
    foreach ($path in @((Join-Path $programs 'Shujin Lootfilter.lnk'), (Join-Path $state 'Update-EviMarket.ps1'),
                       (Join-Path $state 'ShujinUpdateLauncher.exe'),
                       (Join-Path $state 'app-update-window.json'), (Join-Path $state 'app-update-close.json'),
                       (Join-Path $state 'opened-release.txt'),
                       (Join-Path $state 'software-update.json'), (Join-Path $state 'approved-release.txt'),
                       (Join-Path $state 'offered-release.txt'), (Join-Path $state 'Uninstall-Shujin.ps1'))) {
        if (Test-Path -LiteralPath $path -PathType Leaf) { Remove-Item -LiteralPath $path -Force }
    }
    $registry = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\ShujinLootfilter'
    if (Test-Path -LiteralPath $registry) { Remove-Item -LiteralPath $registry -Force }
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
