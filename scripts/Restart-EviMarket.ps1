[CmdletBinding()]
param(
    [switch]$OpenSettings,
    [string]$HoverWorker
)

function Get-EviMarketProcess {
    param([string[]]$Entry, [string[]]$AppDirectories)
    $paths = foreach ($directory in $AppDirectories) {
        foreach ($name in $Entry) {
            [IO.Path]::GetFullPath((Join-Path $directory $name))
        }
    }
    $session = [Diagnostics.Process]::GetCurrentProcess().SessionId
    Get-CimInstance Win32_Process -Filter "SessionId = $session AND (Name = 'python.exe' OR Name = 'pythonw.exe')" |
        Where-Object {
            $_.CommandLine -and $_.CommandLine -match '^\s*(?:"[^"]+"|\S+)\s+(?:"(?<script>[^"]+)"|(?<script>\S+))' -and
                [IO.Path]::IsPathRooted($Matches.script) -and
                $paths -contains [IO.Path]::GetFullPath($Matches.script)
        }
}

function Stop-EviMarketProcess {
    param($Item)
    $process = Get-Process -Id $Item.ProcessId -ErrorAction SilentlyContinue
    if (-not $process) { return }
    # A launcher can exit between the CIM query and acquiring the process handle.
    if ([Math]::Abs(($process.StartTime - $Item.CreationDate).TotalSeconds) -gt 2) { return }
    if ($process.CloseMainWindow() -and $process.WaitForExit(1600)) { return }
    if (-not $process.HasExited -and $Item.CommandLine -match 'evi_market_helper\.py"?(?:\s|$)') {
        throw 'Shujin Lootfilter is still open. Save or discard unfinished changes, then retry.'
    }
    if (-not $process.HasExited) {
        $process.Kill()
        if (-not $process.WaitForExit(4000)) { throw "Old Evi Market process $($process.Id) did not exit." }
    }
}

function Stop-EviMarketTasks {
    param([string[]]$TaskNames)
    foreach ($name in $TaskNames) {
        $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        if (-not $task -or $task.State -ne 'Running') { continue }
        Stop-ScheduledTask -TaskName $name
        $deadline = [DateTime]::UtcNow.AddSeconds(8)
        do {
            if ((Get-ScheduledTask -TaskName $name).State -ne 'Running') { break }
            Start-Sleep -Milliseconds 120
        } while ([DateTime]::UtcNow -lt $deadline)
        if ((Get-ScheduledTask -TaskName $name).State -eq 'Running') {
            throw "Old scheduled task '$name' did not stop."
        }
    }
}

function Start-EviMarketSettings {
    param([string]$Python, [string]$App, [string]$Mode)
    $arguments = '"' + (Join-Path $App 'evi_market_helper.py') + '"'
    if ($Mode) { $arguments += ' ' + $Mode }
    Start-Process -FilePath $Python -WorkingDirectory $App -ArgumentList $arguments -WindowStyle Hidden
}

if ($MyInvocation.InvocationName -eq '.') { return }

$ErrorActionPreference = 'Stop'
$tooltip = 'Evi Market Adaptive - Item Tooltip'
$reload = 'Evi Market Adaptive - Reload in Hideout'
$task = Get-ScheduledTask -TaskName $tooltip
$action = $task.Actions[0]
if ($action.Arguments -notmatch '^"(?<script>[^"]+evi_price_tooltip\.py)"') {
    throw 'The tooltip task does not point to an Evi Market installation.'
}
$app = Split-Path -Parent $Matches.script
$python = $action.Execute
$appDirectories = @($PSScriptRoot, $app, (Join-Path $env:LOCALAPPDATA 'EviMarketFilter\App'))
$entries = @('evi_market_helper.py', 'evi_price_tooltip.py', 'evi_filter_reload.py')
$mutex = [Threading.Mutex]::new($false, 'Local\EviMarketAdaptiveUpdate')
$locked = $false
try {
    try { $locked = $mutex.WaitOne(0) }
    catch [Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { throw 'An Evi Market restart is already in progress.' }

    if ($HoverWorker) { $HoverWorker = (Resolve-Path -LiteralPath $HoverWorker).Path }
    $previous = @(Get-EviMarketProcess -Entry $entries -AppDirectories $appDirectories)
    $settings = @($previous | Where-Object { $_.CommandLine -match 'evi_market_helper\.py"?(?:\s|$)' })
    $mode = if ($OpenSettings) { '--settings' }
    $settings | ForEach-Object { Stop-EviMarketProcess $_ }
    Stop-EviMarketTasks @($tooltip, $reload)
    try {
        Get-EviMarketProcess -Entry $entries -AppDirectories $appDirectories | ForEach-Object { Stop-EviMarketProcess $_ }
        if ($HoverWorker) {
            Copy-Item -LiteralPath $HoverWorker -Destination (Join-Path $app 'evi_market_hover.exe') -Force
        }
    } finally {
        foreach ($name in @($reload, $tooltip)) { Start-ScheduledTask -TaskName $name }
    }
    if ($OpenSettings -or $settings.Count) { Start-EviMarketSettings -Python $python -App $app -Mode $mode }

    $expected = if ($OpenSettings -or $settings.Count) { 3 } else { 2 }
    $deadline = [DateTime]::UtcNow.AddSeconds(12)
    do {
        $current = @(Get-EviMarketProcess -Entry $entries -AppDirectories $appDirectories)
        if ($current.Count -eq $expected -and
            -not ($current.ProcessId | Where-Object { $_ -in $previous.ProcessId })) { break }
        Start-Sleep -Milliseconds 200
    } while ([DateTime]::UtcNow -lt $deadline)
    if ($current.Count -ne $expected -or ($current.ProcessId | Where-Object { $_ -in $previous.ProcessId })) {
        throw 'Evi Market restarted, but the old and new instances could not be verified.'
    }
    foreach ($name in $entries) {
        $count = @($current | Where-Object { $_.CommandLine -match ([regex]::Escape($name) + '"?(?:\s|$)') }).Count
        $wanted = if ($name -eq 'evi_market_helper.py' -and $expected -eq 2) { 0 } else { 1 }
        if ($count -ne $wanted) { throw "Expected $wanted instance(s) of $name, found $count." }
    }
    Write-Output "Old PIDs: $($previous.ProcessId -join ', '). New PIDs: $($current.ProcessId -join ', ')."
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
