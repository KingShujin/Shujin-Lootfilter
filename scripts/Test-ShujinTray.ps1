[CmdletBinding()]
param([string]$App, [string]$Python)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
$original = $env:LOCALAPPDATA
$fixture = Join-Path ([IO.Path]::GetTempPath()) ('shujin-tray-test-' + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $fixture
try {
    $env:LOCALAPPDATA = $fixture
    $state = (New-Item -ItemType Directory -Path (Join-Path $fixture 'EviMarketFilter')).FullName
    $game = (New-Item -ItemType Directory -Path (Join-Path $fixture 'Fake PoE')).FullName
    '{ "profiles": {} }' | Set-Content -LiteralPath (Join-Path $state 'currency-settings.json') -Encoding ascii
    $identity = [Reflection.Assembly]::LoadFile((Join-Path $App 'shujin_lootfilter_tray.exe'))
    $type = $identity.GetType('LootfilterTray', $true)
    $instance = [Activator]::CreateInstance($type, [Reflection.BindingFlags]'Instance,NonPublic', $null,
                                          [object[]]@($Python,$game,'Fixture League'), $null)
    try {
        $icon = $type.GetField('icon', [Reflection.BindingFlags]'Instance,NonPublic').GetValue($instance)
        if (-not $icon.Visible) { throw 'Tray icon not visible.' }
        $brand = $type.GetField('brandIcon', [Reflection.BindingFlags]'Instance,NonPublic').GetValue($instance)
        if ($null -eq $brand -or -not [object]::ReferenceEquals($brand, $icon.Icon)) {
            throw 'Tray is not using the packaged Shujin icon.'
        }
        $labels = @($icon.ContextMenuStrip.Items | Where-Object Text | ForEach-Object Text)
        if ($labels -notcontains 'Settings' -or $labels -notcontains 'Exit tray') { throw 'Tray actions missing.' }
        $releaseMenu = $type.GetField('releases', [Reflection.BindingFlags]'Instance,NonPublic').GetValue($instance)
        if ($releaseMenu) {
            if ($labels -notcontains 'Check for app updates' -or ($labels -match 'GitHub|Sign in')) {
                throw 'The public updater tray menu is incorrect.'
            }
            if ($icon.BalloonTipTitle) { throw 'Tray startup displayed a notification.' }
            ($icon.ContextMenuStrip.Items | Where-Object Text -EQ 'Check for app updates').PerformClick()
            if ($icon.BalloonTipTitle) { throw 'Checking for an update displayed a notification.' }
            '{"mode":"available","version":"v9.1.2"}' | Set-Content -LiteralPath (Join-Path $state 'software-update.json') -Encoding ascii
            $poll = $releaseMenu.GetType().GetMethod('Poll', [Reflection.BindingFlags]'Instance,NonPublic')
            $poll.Invoke($releaseMenu, @())
            if (-not ($icon.ContextMenuStrip.Items | Where-Object Text -EQ "Download app update v9.1.2$([char]0x2026)")) {
                throw 'The tray did not offer the stable version.'
            }
            if (Test-Path -LiteralPath (Join-Path $state 'approved-release.txt')) {
                throw 'The tray approved a download without the user choosing it.'
            }
            if ($icon.BalloonTipTitle -ne 'Shujin Lootfilter v9.1.2 is ready') {
                throw 'The new stable release did not display a notification.'
            }
        }
        $balloonTitle = $icon.BalloonTipTitle
        $balloonText = $icon.BalloonTipText
        $item = $icon.ContextMenuStrip.Items | Where-Object Text -EQ 'Update in-game loot filter'
        if (-not $item) { throw 'The separate in-game filter update action is missing.' }
        $item.PerformClick()
        if ($item.Enabled) { throw 'Update did not disable while running.' }
        for ($i = 0; $i -lt 100 -and -not $item.Enabled; $i++) {
            [System.Windows.Forms.Application]::DoEvents()
            Start-Sleep -Milliseconds 100
        }
        if (-not $item.Enabled) { throw 'The update menu item did not recover.' }
        if ($icon.BalloonTipTitle -ne $balloonTitle -or $icon.BalloonTipText -ne $balloonText) {
            throw 'A routine filter rebuild displayed a notification.'
        }
        $filter = Join-Path $game 'Evi Market Adaptive.filter'
        $request = Get-Content -LiteralPath (Join-Path $state 'reload-request.json') -Raw | ConvertFrom-Json
        if (-not (Test-Path -LiteralPath $filter) -or $request.filter -ne $filter -or -not $request.id) {
            throw 'The native tray action did not publish and queue the filter.'
        }
        if ($releaseMenu) {
            $script:reopenCount = 0
            $callback = [Action]{ $script:reopenCount++ }
            $releaseMenu.GetType().GetField('openApp', [Reflection.BindingFlags]'Instance,NonPublic').SetValue($releaseMenu, $callback)
            $previous = (New-Item -ItemType Directory -Path (Join-Path $state 'App.previous')).FullName
            '{"version":"v9.1.1"}' | Set-Content -LiteralPath (Join-Path $previous 'release-channel.json') -Encoding ascii
            'v9.1.2' | Set-Content -LiteralPath (Join-Path $state 'approved-release.txt') -Encoding ascii
            '{"mode":"current","version":"v9.1.2"}' | Set-Content -LiteralPath (Join-Path $state 'software-update.json') -Encoding ascii
            $poll.Invoke($releaseMenu, @())
            $poll.Invoke($releaseMenu, @())
            if ($script:reopenCount -ne 1) { throw 'The tray did not reopen the updated app exactly once.' }
            $installedApp = (New-Item -ItemType Directory -Path (Join-Path $state 'App')).FullName
            $activeUpdater = Join-Path $state 'Update-EviMarket.ps1'
            [IO.File]::WriteAllText($activeUpdater, '# previous updater')
            [IO.File]::WriteAllText((Join-Path $installedApp 'Update-EviMarket.ps1'), '# new updater')
            $background = $identity.GetType('ShujinBackgroundUpdate', $true)
            $promote = $background.GetMethod('RefreshUpdaterScript', [Reflection.BindingFlags]'Static,NonPublic')
            $promote.Invoke($null, @())
            if ([IO.File]::ReadAllText($activeUpdater) -ne '# new updater') {
                throw 'The tray left the prior updater in place after the app update.'
            }
        }
        $shujin = Join-Path $game 'Shujin.filter'
        if (Test-Path -LiteralPath $shujin) {
            throw 'The native tray action created an obsolete Shujin filter alias.'
        }
        "PASS native tray, menu click, backend publish, persisted safe reload request, and re-enabled action."
    } finally {
        $instance.Dispose()
    }
} finally {
    $env:LOCALAPPDATA = $original
    if ([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($fixture)).TrimEnd('\') -ieq [IO.Path]::GetTempPath().TrimEnd('\') -and
        [IO.Path]::GetFileName($fixture) -match '^shujin-tray-test-[a-f0-9]{32}$') {
        Remove-Item -LiteralPath $fixture -Recurse -Force -ErrorAction SilentlyContinue
    }
}
