[CmdletBinding()]
param([Parameter(Mandatory)][string]$ReleaseDirectory)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Update-EviMarket.ps1')
$root = (Resolve-Path -LiteralPath $ReleaseDirectory).Path
$temp = Join-Path ([IO.Path]::GetTempPath()) ('shujin-update-test-' + [Guid]::NewGuid().ToString('N'))
$null = New-Item -Path $temp -ItemType Directory

function Assert-Rejected([scriptblock]$Operation) {
    try { $null = & $Operation } catch { return }
    throw 'An invalid update was accepted.'
}

function Test-UpdateWithGameOpen {
    $previousLocalAppData = $env:LOCALAPPDATA
    $fixture = Join-Path $temp 'GameOpenUpdate'
    $env:LOCALAPPDATA = $fixture
    try {
        $state = Join-Path $fixture 'EviMarketFilter'
        $app = (New-Item -ItemType Directory -Path (Join-Path $state 'App') -Force).FullName
        Copy-Item -LiteralPath (Join-Path $installer 'runtime') -Destination (Join-Path $state 'Runtime') -Recurse
        $old = @{version='v0.0.0';repository=$channel.repository;publicKey=$channel.publicKey}
        $old | ConvertTo-Json -Compress | Set-Content -LiteralPath (Join-Path $app 'release-channel.json') -Encoding Ascii
        [IO.File]::WriteAllText((Join-Path $state 'approved-release.txt'), $channel.version)
        $assetNames = @('shujin-update.json','shujin-update.sig','shujin-update.zip')
        $release = @{
            tag_name=$channel.version
            draft=$false
            prerelease=$false
            assets=@(foreach ($name in $assetNames) {
                @{name=$name;size=(Get-Item -LiteralPath (Join-Path $root $name)).Length}
            })
        }
        $release | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath (Join-Path $state 'fixture-release.json') -Encoding Ascii
        foreach ($name in $assetNames) { Copy-Item -LiteralPath (Join-Path $root $name) -Destination $state }
        # Double the Windows tasks, leaving production download validation, staging and
        # the packaged app's startup check intact.
        @'
function Get-Process([string]$Name) {
    if ($Name -like 'PathOfExile*') { return @{ProcessName='PathOfExileSteam';Id=19001} }
    throw "Unexpected process query in the update fixture: $Name"
}
function Get-ScheduledTask([string]$TaskName) { return @{State='Running'} }
function Stop-EviMarketTasks([string[]]$TaskNames) { $script:watchersStarted = $false }
function Start-ScheduledTask([string]$TaskName) {
    $script:watchersStarted = $true
    Add-Content -LiteralPath (Join-Path $state 'fixture-restarted.txt') -Value $TaskName
}
function Get-EviMarketProcess([string[]]$Entry, [string[]]$AppDirectories) {
    if ($script:watchersStarted -and $Entry.Count -eq 2) {
        foreach ($scriptName in $Entry) { [pscustomobject]@{CommandLine='"' + (Join-Path $AppDirectories[0] $scriptName) + '"'} }
    }
}
'@ | Set-Content -LiteralPath (Join-Path $app 'Restart-EviMarket.ps1') -Encoding Ascii
        $source = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'Update-EviMarket.ps1') -Raw
        $source = $source.Replace('Read-GitHubStableRelease $channel.repository',
            "(Get-Content -LiteralPath (Join-Path " + '$state' + " 'fixture-release.json') -Raw | ConvertFrom-Json)")
        $source = $source.Replace('Receive-GitHubReleaseFile $uri $stream $asset.size',
            '& { $bytes = [IO.File]::ReadAllBytes((Join-Path $state $name)); $stream.Write($bytes, 0, $bytes.Length); $bytes.Length }')
        $worker = Join-Path $state 'Update-EviMarket.ps1'
        [IO.File]::WriteAllText($worker, $source)
        & (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $worker
        if ($LASTEXITCODE) {
            $log = Get-Content -LiteralPath (Join-Path $state 'app-update.log') -ErrorAction SilentlyContinue
            throw "Update fixture failed. $log"
        }
        $status = Get-Content -LiteralPath (Join-Path $state 'software-update.json') -Raw | ConvertFrom-Json
        if ($status.mode -ne 'current' -or $status.version -ne $channel.version) {
            throw 'The approved update stalled when PoE was running.'
        }
        $restarted = Get-Content -LiteralPath (Join-Path $state 'fixture-restarted.txt')
        if ($restarted -notcontains 'Shujin Lootfilter - System Tray' -or
            $restarted -notcontains 'Evi Market Adaptive - Reload in Hideout') {
            throw 'The update did not restore the Shujin tray and reload watcher.'
        }
    } finally {
        $env:LOCALAPPDATA = $previousLocalAppData
    }
}

try {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = Join-Path $root 'shujin-update.zip'
    $archive = [IO.Compression.ZipFile]::OpenRead($zip)
    try {
        $reader = [IO.StreamReader]::new($archive.GetEntry('release-channel.json').Open())
        try { $channel = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
    } finally { $archive.Dispose() }
    $manifest = Join-Path $root 'shujin-update.json'
    $signature = Join-Path $root 'shujin-update.sig'
    Assert-EviSignature $manifest $signature $channel.publicKey
    $meta = Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json
    if ($meta.sha256 -ne (Get-FileHash -LiteralPath $zip).Hash -or $meta.repository -ne $channel.repository) { throw 'Archive mismatch.' }
    Expand-EviUpdate $zip $temp $channel.version $channel
    $invalid = Join-Path $temp 'bad.json'
    [IO.File]::WriteAllText($invalid, '{"version":"v1.0.1"}')
    Assert-Rejected { Assert-EviSignature $invalid $signature $channel.publicKey }
    if ((Release-Version v1.10.0) -le (Release-Version v1.9.0)) { throw 'Version ordering failed.' }
    Assert-Rejected { Release-Version v1.0.1-beta }
    $release = [pscustomobject]@{
        tag_name = $channel.version
        draft = $false
        prerelease = $false
        assets = @(
            foreach ($name in @('shujin-update.json', 'shujin-update.sig', 'shujin-update.zip')) {
                @{name=$name;size=(Get-Item -LiteralPath (Join-Path $root $name)).Length}
            }
        )
    }
    if (@(Get-StableUpdate $release ([version]'0.0.0')).Count -ne 3) { throw 'Stable update was not offered.' }
    if (@(Get-StableUpdate $release (Release-Version $channel.version)).Count) { throw 'Installed release was offered again.' }
    $release.prerelease = $true
    if (@(Get-StableUpdate $release ([version]'0.0.0')).Count) { throw 'A prerelease was offered.' }
    $release.prerelease = $false
    $release.assets[2].size = 5000001
    Assert-Rejected { Get-StableUpdate $release ([version]'0.0.0') }
    $buffer = [IO.MemoryStream]::new()
    try {
        Assert-Rejected { Receive-GitHubReleaseFile 'http://github.com/' $buffer 1000 }
        Assert-Rejected { Receive-GitHubReleaseFile 'https://example.com/' $buffer 1000 }
    } finally { $buffer.Dispose() }
    $traversal = Join-Path $temp 'traversal.zip'
    $archive = [IO.Compression.ZipFile]::Open($traversal, [IO.Compression.ZipArchiveMode]::Create)
    try { $null = $archive.CreateEntry('../escape.py') } finally { $archive.Dispose() }
    Assert-Rejected { Expand-EviUpdate $traversal $temp $channel.version $channel }
    $status = Join-Path $temp 'software-update.json'
    $choice = Join-Path $temp 'approved-release.txt'
    Write-UpdateStatus $status 'available' $channel.version
    if (Update-Approved $choice $channel.version) { throw 'A release was approved without a click.' }
    [IO.File]::WriteAllText($choice, 'v0.0.0')
    if (Update-Approved $choice $channel.version) { throw 'Approval leaked between versions.' }
    [IO.File]::WriteAllText($choice, $channel.version)
    if (-not (Update-Approved $choice $channel.version)) { throw 'Explicit approval was not recognized.' }
    Write-UpdateStatus $status 'queued' $channel.version
    if ((Get-Content -LiteralPath $status -Raw | ConvertFrom-Json).mode -ne 'queued') { throw 'Update state was not replaced.' }
    $installer = Join-Path $temp 'Installer'
    $setup = [Reflection.Assembly]::LoadFile((Join-Path $root 'Shujin-Lootfilter-Setup.exe'))
    if ($setup.GetName().Version.ToString(3) -ne $channel.version.Substring(1)) { throw 'Setup version mismatch.' }
    Add-Type -AssemblyName System.Windows.Forms
    $options = $setup.GetType('ShujinSetup', $true).GetMethod('CreateOptions', [Reflection.BindingFlags]'Static,NonPublic')
    $version = $setup.GetName().Version
    $clean = $options.Invoke($null, [object[]]@($false, $true, $version, $null))
    $existing = $options.Invoke($null, [object[]]@($true, $true, $version, $version))
    $newer = $options.Invoke($null, [object[]]@($true, $false, $version, [version]'99.0.0'))
    try {
        if ($clean.AcceptButton.Text -ne 'Install' -or $clean.Controls.Text -contains 'Remove') {
            throw 'Clean setup does not offer the correct action.'
        }
        if ($existing.AcceptButton.Text -ne 'Update' -or $existing.Controls.Text -notcontains 'Remove') {
            throw 'Existing setup does not offer Update and Remove.'
        }
        if ($null -ne $newer.AcceptButton -or $newer.Controls.Text -notcontains 'Remove') {
            throw 'An older setup allowed a downgrade.'
        }
    } finally {
        $clean.Dispose()
        $existing.Dispose()
        $newer.Dispose()
    }
    $payload = $setup.GetManifestResourceStream('ShujinInstaller.zip')
    $installerArchive = Join-Path $temp 'installer.zip'
    try {
        $destination = [IO.File]::Create($installerArchive)
        try { $payload.CopyTo($destination) } finally { $destination.Dispose() }
    } finally { $payload.Dispose() }
    [IO.Compression.ZipFile]::ExtractToDirectory($installerArchive, $installer)
    foreach ($script in @('Install-EviMarket.ps1', 'Uninstall-Shujin.ps1')) {
        $tokens = $null
        $errors = $null
        $null = [Management.Automation.Language.Parser]::ParseFile((Join-Path $installer "app/$script"), [ref]$tokens, [ref]$errors)
        if ($errors.Count) { throw "Setup script is invalid: $script" }
    }
    & (Join-Path $installer 'runtime\python.exe') (Join-Path $temp 'evi_market_helper.py') --smoke-test
    if ($LASTEXITCODE -ne 0) { throw 'Bundled runtime smoke test failed.' }
    if (Test-Path -LiteralPath (Join-Path $installer 'release-tools')) { throw 'Public installer still bundles private sign-in tools.' }
    $repair = Join-Path $temp 'Repair-ShujinUpdateTask.ps1'
    . $repair
    $oldLocalAppData = $env:LOCALAPPDATA
    try {
        $env:LOCALAPPDATA = Join-Path $temp 'UpdateFixture'
        $state = (New-Item -ItemType Directory -Path (Join-Path $env:LOCALAPPDATA 'EviMarketFilter') -Force).FullName
        $script = Join-Path $state 'Update-EviMarket.ps1'
        $oldAction = [pscustomobject]@{
            Execute = 'powershell.exe'
            Arguments = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $script + '"'
        }
        if (-not (Get-ShujinLegacyUpdateAction @{Actions=@($oldAction)} $script)) {
            throw 'The installed legacy task would not be migrated.'
        }
        if (Get-ShujinLegacyUpdateAction @{Actions=@($oldAction)} (Join-Path $state 'Other.ps1')) {
            throw 'The migration accepted an unrelated task action.'
        }
        @'
Add-Type 'using System; using System.Runtime.InteropServices; public static class Probe { [DllImport("kernel32.dll")] public static extern IntPtr GetConsoleWindow(); }'
if ([Probe]::GetConsoleWindow() -ne [IntPtr]::Zero) { exit 71 }
[IO.File]::WriteAllText((Join-Path $PSScriptRoot 'background-check.ok'), 'no console')
'@ | Set-Content -LiteralPath $script -Encoding Ascii
        $launcher = Join-Path $state 'ShujinUpdateLauncher.exe'
        Copy-Item -LiteralPath (Join-Path $temp 'shujin_lootfilter_tray.exe') -Destination $launcher
        $worker = Start-Process -FilePath $launcher -ArgumentList '--check-app-update' -PassThru -Wait
        if ($worker.ExitCode -ne 0 -or -not (Test-Path -LiteralPath (Join-Path $state 'background-check.ok'))) {
            throw 'The background updater did not run without a Windows console.'
        }
        $windowProbe = Join-Path $temp 'test-window-handoff.py'
        @'
import tkinter as tk
from evi_market_helper import MarketHelper

root = tk.Tk()
root.withdraw()
app = MarketHelper(root)
root.mainloop()
'@ | Set-Content -LiteralPath $windowProbe -Encoding Ascii
        Write-UpdateStatus (Join-Path $state 'software-update.json') 'downloading' 'v99.0.0'
        $report = Join-Path $state 'app-update-window.json'
        $request = Join-Path $state 'app-update-close.json'
        $window = Start-Process -FilePath (Join-Path $installer 'runtime\pythonw.exe') -ArgumentList ('"' + $windowProbe + '"') -PassThru
        try {
            $deadline = [DateTime]::UtcNow.AddSeconds(12)
            do {
                if (Test-UpdateWindowReady $report $window.Id 'v99.0.0') { break }
                Start-Sleep -Milliseconds 150
            } while ([DateTime]::UtcNow -lt $deadline -and -not $window.HasExited)
            if (-not (Test-UpdateWindowReady $report $window.Id 'v99.0.0')) {
                throw 'The idle settings window did not signal that it was ready for replacement.'
            }
            $target = Get-CimInstance Win32_Process -Filter "ProcessId = $($window.Id)"
            if (-not (Request-UpdateWindowClose $request $target 'v99.0.0') -or -not $window.WaitForExit(3000)) {
                throw 'The updater did not close its settings window cleanly.'
            }
            if (Test-Path -LiteralPath $request) { throw 'The close request was left behind.' }
        } finally {
            if (-not $window.HasExited) { $window.Kill() }
            $window.Dispose()
        }
    } finally {
        $env:LOCALAPPDATA = $oldLocalAppData
    }
    & (Join-Path $PSScriptRoot 'Test-ShujinTray.ps1') -App $temp -Python (Join-Path $installer 'runtime\pythonw.exe')
    Test-UpdateWithGameOpen
    Write-Host 'Verified installer options, signed assets, safe window handoff, and updating while PoE is open.'
} finally {
    if ([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($temp)).TrimEnd('\') -ieq [IO.Path]::GetTempPath().TrimEnd('\') -and
        [IO.Path]::GetFileName($temp) -match '^shujin-update-test-[a-f0-9]{32}$') {
        Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue
    }
}
