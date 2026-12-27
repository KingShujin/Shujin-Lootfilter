[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'

function Release-Version([string]$Tag) {
    if ($Tag -cnotmatch '^v(0|[1-9]\d{0,6})\.(0|[1-9]\d{0,6})\.(0|[1-9]\d{0,6})$') {
        throw 'Only stable vMAJOR.MINOR.PATCH releases are supported.'
    }
    return [version]$Tag.Substring(1)
}

function Test-EviGameOpen {
    return [bool](Get-Process -Name 'PathOfExile*' -ErrorAction SilentlyContinue)
}

function Expand-EviUpdate([string]$Zip, [string]$Target, [string]$Tag, $Channel) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($Zip)
    try {
        if ($archive.Entries.Count -gt 160) { throw 'Too many files in the app update.' }
        $names = @{}
        $size = 0L
        foreach ($entry in $archive.Entries) {
            $name = $entry.FullName
            $size += $entry.Length
            if ($name -cnotmatch '^[A-Za-z0-9][A-Za-z0-9_-]*\.(py|ps1|exe|json|ico)$' -or
                $names.ContainsKey($name) -or $size -gt 20000000) {
                throw 'Unexpected file in the app update.'
            }
            $names[$name] = $true
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $Target $name), $false)
        }
        foreach ($file in @('release-channel.json','Update-EviMarket.ps1','Restart-EviMarket.ps1',
            'refresh_market_filter.py','evi_filter_reload.py','evi_price_tooltip.py','evi_market_helper.py',
            'evi_market_hover.exe','shujin_lootfilter_tray.exe','shujin_lootfilter.ico')) {
            if (-not $names.ContainsKey($file)) { throw "The app update is missing $file." }
        }
        $incoming = Get-Content -LiteralPath (Join-Path $Target 'release-channel.json') -Raw | ConvertFrom-Json
        if ($incoming.version -cne $Tag -or $incoming.repository -cne $Channel.repository -or
            $incoming.publicKey -cne $Channel.publicKey) {
            throw 'The installed release channel does not match the app update.'
        }
    } finally {
        $archive.Dispose()
    }
}

function Assert-EviSignature([string]$Manifest, [string]$Signature, [string]$PublicKey) {
    $rsa = [Security.Cryptography.RSACryptoServiceProvider]::new()
    try {
        $rsa.PersistKeyInCsp = $false
        $rsa.FromXmlString($PublicKey)
        $oid = [Security.Cryptography.CryptoConfig]::MapNameToOID('SHA256')
        if (-not $rsa.VerifyData([IO.File]::ReadAllBytes($Manifest), $oid, [IO.File]::ReadAllBytes($Signature))) {
            throw 'The release manifest signature is invalid.'
        }
    } finally {
        $rsa.Dispose()
    }
}

function Start-EviWatchers([string]$App, [string[]]$Tasks) {
    foreach ($name in $Tasks) { Start-ScheduledTask -TaskName $name }
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        $running = @(Get-EviMarketProcess -Entry @('evi_price_tooltip.py','evi_filter_reload.py') -AppDirectories @($App))
        if ($running.Count -eq 2 -and
            @($running | Where-Object CommandLine -Match 'evi_price_tooltip\.py"?(?:\s|$)').Count -eq 1 -and
            @($running | Where-Object CommandLine -Match 'evi_filter_reload\.py"?(?:\s|$)').Count -eq 1) { return }
        Start-Sleep -Milliseconds 250
    }
    throw 'The installed watchers did not start.'
}

function Update-Approved([string]$ChoicePath, [string]$Tag) {
    if (-not (Test-Path -LiteralPath $ChoicePath -PathType Leaf)) { return $false }
    return (Get-Content -LiteralPath $ChoicePath -Raw).Trim() -ceq $Tag
}

function Write-UpdateStatus([string]$Path, [string]$Mode, [string]$Version = '') {
    $value = @{mode=$Mode;version=$Version} | ConvertTo-Json -Compress
    if ((Test-Path -LiteralPath $Path -PathType Leaf) -and (Get-Content -LiteralPath $Path -Raw) -ceq $value) { return }
    $temporary = "$Path.tmp"
    [IO.File]::WriteAllText($temporary, $value)
    if (Test-Path -LiteralPath $Path -PathType Leaf) {
        [IO.File]::Replace($temporary, $Path, [NullString]::Value)
    } else {
        [IO.File]::Move($temporary, $Path)
    }
}

if ($MyInvocation.InvocationName -eq '.') { return }

$state = Join-Path $env:LOCALAPPDATA 'EviMarketFilter'
$app = Join-Path $state 'App'
if ([IO.Path]::GetFullPath($PSScriptRoot) -ine [IO.Path]::GetFullPath($state)) { return }
$tasks = @('Evi Market Adaptive - Item Tooltip','Evi Market Adaptive - Reload in Hideout')
$refresh = 'Evi Market Adaptive - Refresh Prices'
$tray = 'Shujin Lootfilter - System Tray'
$entries = @('evi_market_helper.py','evi_price_tooltip.py','evi_filter_reload.py','refresh_market_filter.py')
$python = Join-Path $state 'Runtime\pythonw.exe'
$mutex = [Threading.Mutex]::new($false, 'Local\EviMarketAdaptiveUpdate')
$locked = $false
$stage = $null
$backup = Join-Path $state 'App.previous'
$log = Join-Path $state 'app-update.log'
$notification = Join-Path $state 'software-update.json'
$approval = Join-Path $state 'approved-release.txt'
$offer = ''
$installing = $false
try {
    try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { return }
    if (-not (Test-Path -LiteralPath $app) -and (Test-Path -LiteralPath $backup -PathType Container)) {
        [IO.Directory]::Move($backup, $app)
        . (Join-Path $app 'Restart-EviMarket.ps1')
        Start-EviWatchers $app $tasks
    }
    . (Join-Path $app 'Restart-EviMarket.ps1')
    $channel = Get-Content -LiteralPath (Join-Path $app 'release-channel.json') -Raw | ConvertFrom-Json
    if ($channel.repository -cnotmatch '^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+$') { throw 'Invalid release repository.' }
    $installed = Release-Version $channel.version
    $gh = Join-Path $state 'ReleaseTools\gh.exe'
    if (-not (Test-Path -LiteralPath $gh -PathType Leaf)) {
        $systemGh = Get-Command gh.exe -ErrorAction SilentlyContinue
        $gh = $systemGh.Source
    }
    if (-not $gh) {
        Write-UpdateStatus $notification 'client-needed'
        return
    }
    $env:GH_PROMPT_DISABLED = '1'
    Remove-Item Env:GH_TOKEN,Env:GITHUB_TOKEN -ErrorAction SilentlyContinue
    $authenticated = $false
    try {
        & $gh auth status --hostname github.com 2>$null | Out-Null
        $authenticated = $LASTEXITCODE -eq 0
    } catch { }
    if (-not $authenticated) {
        Write-UpdateStatus $notification 'sign-in'
        return
    }
    $metadata = & $gh api --hostname github.com "repos/$($channel.repository)/releases/latest"
    if ($LASTEXITCODE -ne 0) {
        Write-UpdateStatus $notification 'access-needed'
        throw 'Cannot read the private release. Check the signed-in GitHub account and repository access.'
    }
    $release = $metadata | ConvertFrom-Json
    if ($release.draft -or $release.prerelease -or (Release-Version $release.tag_name) -le $installed) {
        Write-UpdateStatus $notification 'current' $channel.version
        return
    }
    $tag = [string]$release.tag_name
    $assets = @('shujin-update.json','shujin-update.sig','shujin-update.zip')
    # Only the prompted channel uses these assets. Older bootstrap versions intentionally ignore them.
    if (-not @($release.assets | Where-Object name -CEQ 'shujin-update.json').Count) {
        Write-UpdateStatus $notification 'current' $channel.version
        return
    }
    foreach ($name in $assets) {
        $asset = @($release.assets | Where-Object name -CEQ $name)
        if ($asset.Count -ne 1 -or $asset[0].size -lt 1 -or $asset[0].size -gt 5000000) {
            throw "The stable release has an invalid or missing $name asset."
        }
    }
    $offer = $tag
    if (-not (Update-Approved $approval $tag)) {
        Write-UpdateStatus $notification 'available' $tag
        return
    }
    Write-UpdateStatus $notification 'queued' $tag
    if ((Test-EviGameOpen) -or
        @(Get-EviMarketProcess -Entry @('evi_market_helper.py') -AppDirectories @($app)).Count) { return }
    $installing = $true
    Write-UpdateStatus $notification 'downloading' $tag
    $stage = Join-Path $state ('Update-' + [guid]::NewGuid().ToString('N'))
    $null = New-Item -Path $stage -ItemType Directory
    $next = (New-Item -Path (Join-Path $stage 'App') -ItemType Directory).FullName
    foreach ($name in $assets) {
        & $gh release download $tag --repo $channel.repository --pattern $name --output (Join-Path $stage $name)
        if ($LASTEXITCODE -ne 0) { throw "Could not download $name." }
    }
    $manifestPath = Join-Path $stage 'shujin-update.json'
    Assert-EviSignature $manifestPath (Join-Path $stage 'shujin-update.sig') $channel.publicKey
    $manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
    $zip = Join-Path $stage 'shujin-update.zip'
    if ($manifest.version -cne $tag -or $manifest.repository -cne $channel.repository -or
        $manifest.size -ne (Get-Item -LiteralPath $zip).Length -or
        $manifest.sha256 -ine (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash) {
        throw 'The downloaded archive does not match the signed release manifest.'
    }
    Expand-EviUpdate $zip $next $tag $channel
    $probe = Start-Process -FilePath $python -ArgumentList ('"' + (Join-Path $next 'evi_market_helper.py') + '" --smoke-test') -WorkingDirectory $next -WindowStyle Hidden -PassThru
    if (-not $probe.WaitForExit(25000)) {
        $probe.Kill()
        throw 'The update did not pass its startup check before the deadline.'
    }
    if ($probe.ExitCode -ne 0) { throw 'The update failed its startup check.' }
    if ((Test-EviGameOpen) -or @(Get-EviMarketProcess -Entry @('evi_market_helper.py') -AppDirectories @($app)).Count) {
        Write-UpdateStatus $notification 'queued' $tag
        return
    }
    if (Test-Path -LiteralPath $backup) {
        [IO.Directory]::Move($backup, (Join-Path $stage 'Previous'))
    }
    $oldMoved = $false
    $trayRunning = (Get-ScheduledTask -TaskName $tray -ErrorAction SilentlyContinue).State -eq 'Running'
    try {
        Stop-EviMarketTasks (@($refresh, $tray) + $tasks)
        Get-EviMarketProcess -Entry $entries -AppDirectories @($app) | ForEach-Object { Stop-EviMarketProcess $_ }
        [IO.Directory]::Move($app, $backup)
        $oldMoved = $true
        [IO.Directory]::Move($next, $app)
        Start-EviWatchers $app $tasks
        if ($trayRunning) { Start-ScheduledTask -TaskName $tray }
    } catch {
        if ($oldMoved) {
            Stop-EviMarketTasks (@($refresh, $tray) + $tasks)
            Get-EviMarketProcess -Entry $entries -AppDirectories @($app) | ForEach-Object { Stop-EviMarketProcess $_ }
            if (Test-Path -LiteralPath $app) { [IO.Directory]::Move($app, (Join-Path $stage 'Failed')) }
            [IO.Directory]::Move($backup, $app)
        }
        Start-EviWatchers $app $tasks
        if ($trayRunning) { Start-ScheduledTask -TaskName $tray }
        throw
    }
    Write-UpdateStatus $notification 'current' $tag
    Add-Content -LiteralPath $log -Value "$(Get-Date -Format o) Installed $tag."
} catch {
    if ($installing) { Write-UpdateStatus $notification 'failed' $offer }
    Add-Content -LiteralPath $log -Value "$(Get-Date -Format o) $($_.Exception.Message)"
    exit 1
} finally {
    if ($stage -and [IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($stage)) -ieq [IO.Path]::GetFullPath($state) -and
        [IO.Path]::GetFileName($stage) -match '^Update-[a-f0-9]{32}$' -and (Test-Path -LiteralPath $stage)) {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    }
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
