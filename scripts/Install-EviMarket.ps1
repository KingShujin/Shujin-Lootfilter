[CmdletBinding()]
param(
    [string]$GameDirectory,
    [string]$ClientLog,
    [string]$League,
    [switch]$WatcherOnly,
    [switch]$NoLaunch
)

$ErrorActionPreference = 'Stop'
$state = Join-Path $env:LOCALAPPDATA 'EviMarketFilter'
$refreshName = 'Evi Market Adaptive - Refresh Prices'
$reloadName = 'Evi Market Adaptive - Reload in Hideout'
$tooltipName = 'Evi Market Adaptive - Item Tooltip'
$updateName = 'Shujin Lootfilter - Stable Updates'
$trayName = 'Shujin Lootfilter - System Tray'
. (Join-Path $PSScriptRoot 'Restart-EviMarket.ps1')

if (-not $GameDirectory) {
    $GameDirectory = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'My Games\Path of Exile 2'
}
$GameDirectory = [IO.Path]::GetFullPath($GameDirectory)
$config = Join-Path $GameDirectory 'poe2_production_Config.ini'
if (-not (Test-Path -LiteralPath $config -PathType Leaf)) {
    throw "PoE 2 settings were not found in $GameDirectory. Run PoE 2 once, or pass -GameDirectory."
}
if (-not $League) {
    $match = Select-String -LiteralPath $config -Pattern '^league_selected=(.+)$' | Select-Object -First 1
    if ($match) { $League = $match.Matches[0].Groups[1].Value.Trim() }
    if (-not $League) { throw 'Choose a trade league in PoE 2 or pass -League when installing.' }
}

if (-not $ClientLog) {
    $game = Get-Process -Name 'PathOfExileSteam','PathOfExile','PathOfExile_x64','PathOfExile_x64Steam','PathOfExileEGS' -ErrorAction SilentlyContinue |
        Where-Object { $_.MainWindowTitle -eq 'Path of Exile 2' -and $_.Path } | Select-Object -First 1
    if ($game) { $ClientLog = Join-Path (Split-Path -Parent $game.Path) 'logs\Client.txt' }
    if (-not $ClientLog) {
        $previous = Get-ScheduledTask -TaskName $reloadName -ErrorAction SilentlyContinue
        if ($previous.Actions.Arguments -match '--client-log "(?<log>[^"]+)"') { $ClientLog = $Matches.log }
    }
}
if (-not $ClientLog -or -not (Test-Path -LiteralPath $ClientLog -PathType Leaf)) {
    Add-Type -AssemblyName System.Windows.Forms
    $dialog = New-Object System.Windows.Forms.OpenFileDialog
    $dialog.Title = 'Select Path of Exile 2 logs\Client.txt'
    $dialog.Filter = 'Path of Exile 2 client log (Client.txt)|Client.txt'
    if ($dialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) {
        throw 'Installation stopped because no PoE 2 client log was selected.'
    }
    $ClientLog = $dialog.FileName
}
$ClientLog = (Resolve-Path -LiteralPath $ClientLog).ProviderPath

$installedApp = Join-Path $state 'App'
$appDirectories = @($PSScriptRoot, $installedApp)
$entries = @('evi_market_helper.py', 'evi_price_tooltip.py', 'evi_filter_reload.py')
$sourceChannel = Join-Path $PSScriptRoot 'release-channel.json'
$requiredApp = @('evi_market_helper.py','evi_filter_reload.py','evi_market_hover.exe',
                 'shujin_lootfilter_tray.exe','shujin_lootfilter.ico','Register-ShujinTray.ps1')
if (-not $WatcherOnly) {
    foreach ($file in $requiredApp) {
        if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot $file) -PathType Leaf)) {
            throw "The installer is missing $file. Extract the entire Windows installer ZIP."
        }
    }
    if ((Test-Path -LiteralPath $sourceChannel -PathType Leaf) -and
        (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'Update-EviMarket.ps1') -PathType Leaf) -or
         -not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'Repair-ShujinUpdateTask.ps1') -PathType Leaf))) {
        throw 'The updater is missing. Extract the entire Windows installer ZIP.'
    }
}
$oldSettings = @(Get-EviMarketProcess -Entry @('evi_market_helper.py') -AppDirectories $appDirectories)

if ($WatcherOnly) {
    $app = $PSScriptRoot
    $python = (Get-Command pythonw.exe).Source
    $oldSettings | ForEach-Object { Stop-EviMarketProcess $_ }
    Stop-EviMarketTasks @($reloadName, $tooltipName)
    Get-EviMarketProcess -Entry $entries -AppDirectories $appDirectories | ForEach-Object { Stop-EviMarketProcess $_ }
} else {
    $app = $installedApp
    $runtime = Join-Path $state 'Runtime'
    $packageRuntime = Join-Path (Split-Path -Parent $PSScriptRoot) 'runtime'
    if (-not (Test-Path -LiteralPath (Join-Path $packageRuntime 'pythonw.exe') -PathType Leaf)) {
        throw 'The bundled Windows runtime is missing. Extract the entire ZIP before installing.'
    }
    $oldSettings | ForEach-Object { Stop-EviMarketProcess $_ }
    Stop-EviMarketTasks @($refreshName, $reloadName, $tooltipName, $updateName, $trayName)
    Get-EviMarketProcess -Entry $entries -AppDirectories $appDirectories | ForEach-Object { Stop-EviMarketProcess $_ }
    New-Item -ItemType Directory -Path $app,$runtime -Force | Out-Null
    Get-ChildItem -LiteralPath $PSScriptRoot -Filter '*.py' -File | Copy-Item -Destination $app -Force
    foreach ($file in @('evi_market_hover.exe','shujin_lootfilter_tray.exe','shujin_lootfilter.ico','Restart-EviMarket.ps1','Register-ShujinTray.ps1','Repair-ShujinUpdateTask.ps1')) {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $app -Force
    }
    Get-ChildItem -LiteralPath $packageRuntime | Copy-Item -Destination $runtime -Recurse -Force
    $python = Join-Path $runtime 'pythonw.exe'

}

$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
function Register-LocalTask($Name, $Entry, $Arguments, $Repeat, $Executable = $python) {
    $program = [Security.SecurityElement]::Escape($Executable)
    $commandArgs = if ($Entry) { '"' + (Join-Path $app $Entry) + '" ' + $Arguments } else { $Arguments }
    $taskArgs = [Security.SecurityElement]::Escape($commandArgs)
    $triggers = "<LogonTrigger><Enabled>true</Enabled><UserId>$sid</UserId></LogonTrigger>"
    if ($Repeat) {
        $start = (Get-Date).AddMinutes(30).ToString('yyyy-MM-ddTHH:mm:ss')
        $interval = 'PT30M'
        $triggers += "<TimeTrigger><Repetition><Interval>$interval</Interval></Repetition><StartBoundary>$start</StartBoundary><Enabled>true</Enabled></TimeTrigger>"
    }
    $limit = if ($Repeat) { 'PT5M' } else { 'PT0S' }
    $xml = @"
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>$triggers</Triggers>
  <Principals><Principal id="Author"><UserId>$sid</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>$limit</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author"><Exec><Command>$program</Command><Arguments>$taskArgs</Arguments></Exec></Actions>
</Task>
"@
    Register-ScheduledTask -TaskName $Name -Xml $xml -Force | Out-Null
}

if (-not $WatcherOnly) {
    if (Test-Path -LiteralPath $sourceChannel -PathType Leaf) {
        Copy-Item -LiteralPath $sourceChannel -Destination $app -Force
        $updater = Join-Path $state 'Update-EviMarket.ps1'
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'Update-EviMarket.ps1') -Destination $updater -Force
        Copy-Item -LiteralPath $updater -Destination $app -Force
        $launcher = Join-Path $state 'ShujinUpdateLauncher.exe'
        if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
            Copy-Item -LiteralPath (Join-Path $app 'shujin_lootfilter_tray.exe') -Destination $launcher
        }
        Register-LocalTask $updateName '' '--check-app-update' $true $launcher
    }
    $argsRefresh = '--directory "' + $GameDirectory + '" --league "' + $League.Replace('"', '') + '"'
    Register-LocalTask $refreshName 'refresh_market_filter.py' $argsRefresh $true
    $menu = [Environment]::GetFolderPath('Programs')
    $shell = New-Object -ComObject WScript.Shell
    $legacy = Join-Path $menu 'Evi Market Adaptive.lnk'
    $shortcutPath = Join-Path $menu 'Shujin Lootfilter.lnk'
    if ((Test-Path -LiteralPath $legacy) -and -not (Test-Path -LiteralPath $shortcutPath)) {
        $oldShortcut = $shell.CreateShortcut($legacy)
        if ($oldShortcut.TargetPath -ieq $python -and $oldShortcut.Arguments -eq ('"' + (Join-Path $app 'evi_market_helper.py') + '"')) {
            Move-Item -LiteralPath $legacy -Destination $shortcutPath
        }
    }
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $python
    $shortcut.Arguments = '"' + (Join-Path $app 'evi_market_helper.py') + '"'
    $shortcut.WorkingDirectory = $app
    $shortcut.IconLocation = (Join-Path $app 'shujin_lootfilter.ico') + ",0"
    $shortcut.Description = 'Path of Exile 2 strict resale filter and price checks'
    $shortcut.Save()
    $initial = Start-Process -FilePath $python -ArgumentList ('"' + (Join-Path $app 'refresh_market_filter.py') + '" ' + $argsRefresh) -WindowStyle Hidden -Wait -PassThru
    if ($initial.ExitCode -ne 0) { Write-Warning "Market prices unavailable for $League. See $state\refresh.log." }
}
$prefs = Join-Path $state 'reload-settings.json'
if (-not (Test-Path -LiteralPath $prefs)) {
    New-Item -ItemType Directory -Path $state -Force | Out-Null
    '{"enabled":true}' | Set-Content -LiteralPath $prefs -Encoding utf8
}
$argsReload = '--directory "' + $GameDirectory + '" --client-log "' + $ClientLog + '"'
Register-LocalTask $reloadName 'evi_filter_reload.py' $argsReload $false
Start-ScheduledTask -TaskName $reloadName
Register-LocalTask $tooltipName 'evi_price_tooltip.py' ('--client-log "' + $ClientLog + '"') $false
Start-ScheduledTask -TaskName $tooltipName
if (-not $WatcherOnly) {
    & (Join-Path $app 'Register-ShujinTray.ps1') -Python $python -GameDirectory $GameDirectory -League $League
    $removal = Join-Path $PSScriptRoot 'Uninstall-Shujin.ps1'
    if (Test-Path -LiteralPath $removal -PathType Leaf) {
        $installedRemoval = Join-Path $state 'Uninstall-Shujin.ps1'
        Copy-Item -LiteralPath $removal -Destination $installedRemoval -Force
        $registry = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\ShujinLootfilter'
        $null = New-Item -Path $registry -Force
        $powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $values = @{
            DisplayName='Shujin Lootfilter'
            Publisher='KingShujin'
            DisplayIcon=(Join-Path $app 'shujin_lootfilter.ico')
            UninstallString='"' + $powershell + '" -NoProfile -STA -ExecutionPolicy Bypass -File "' + $installedRemoval + '" -ConfirmRemoval'
            NoModify=1
            NoRepair=1
        }
        if (Test-Path -LiteralPath $sourceChannel -PathType Leaf) {
            $values.DisplayVersion = (Get-Content -LiteralPath $sourceChannel -Raw | ConvertFrom-Json).version.TrimStart('v')
        }
        foreach ($name in $values.Keys) { Set-ItemProperty -LiteralPath $registry -Name $name -Value $values[$name] }
    }
}
Write-Host 'Shujin Lootfilter is ready. Select Evi Market Adaptive under Options > Game in Path of Exile 2.'
if (-not $NoLaunch -and (-not $WatcherOnly -or $oldSettings.Count)) {
    Start-EviMarketSettings -Python $python -App $app
}
