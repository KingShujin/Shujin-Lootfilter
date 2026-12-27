[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^v(?:0|[1-9][0-9]{0,6})(?:\.(?:0|[1-9][0-9]{0,6})){2}$')][string]$Version,
    [Parameter(Mandatory)][string]$OutputDirectory,
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+$')][string]$Repository = 'KingShujin/Shujin-Lootfilter'
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Security
$build = (New-Item -ItemType Directory -Path $OutputDirectory -Force).FullName
$keyFolder = Join-Path $env:LOCALAPPDATA 'ShujinLootfilterSigning'
$null = New-Item -ItemType Directory -Path $keyFolder -Force
$keyPath = Join-Path $keyFolder (($Repository -replace '/', '--') + '.dpapi')
$rsa = [Security.Cryptography.RSACryptoServiceProvider]::new(3072)
$rsa.PersistKeyInCsp = $false
$scope = [Security.Cryptography.DataProtectionScope]::CurrentUser
$channelPath = Join-Path $build 'release-channel.json'
try {
    if (Test-Path -LiteralPath $keyPath) {
        $protected = [IO.File]::ReadAllBytes($keyPath)
        $private = [Security.Cryptography.ProtectedData]::Unprotect($protected, $null, $scope)
        try { $rsa.FromXmlString([Text.Encoding]::UTF8.GetString($private)) }
        finally { [Array]::Clear($private, 0, $private.Length) }
    } else {
        $private = [Text.Encoding]::UTF8.GetBytes($rsa.ToXmlString($true))
        try {
            $protected = [Security.Cryptography.ProtectedData]::Protect($private, $null, $scope)
            $output = [IO.File]::Open($keyPath, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
            try { $output.Write($protected, 0, $protected.Length) }
            finally { $output.Dispose() }
        } finally {
            [Array]::Clear($private, 0, $private.Length)
        }
    }
    $channel = @{version=$Version;repository=$Repository;publicKey=$rsa.ToXmlString($false)}
    [IO.File]::WriteAllText($channelPath, ($channel | ConvertTo-Json -Compress))
    $installer = Join-Path $build "Shujin-Lootfilter-$Version-win.zip"
    $gh = (Get-Command gh.exe -ErrorAction Stop).Source
    $signature = Get-AuthenticodeSignature -LiteralPath $gh
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'O="GitHub, Inc\."') {
        throw 'Install the signed GitHub CLI from GitHub before building the release.'
    }
    & python (Join-Path $PSScriptRoot 'build_evi_market_package.py') $installer --release-channel $channelPath --github-cli $gh
    if ($LASTEXITCODE -ne 0) { throw 'The release build failed.' }
    $archive = Get-Item -LiteralPath (Join-Path $build 'shujin-update.zip')
    $metadata = @{version=$Version;repository=$Repository;size=$archive.Length;
                  sha256=(Get-FileHash -LiteralPath $archive.FullName -Algorithm SHA256).Hash}
    $manifest = Join-Path $build 'shujin-update.json'
    [IO.File]::WriteAllText($manifest, ($metadata | ConvertTo-Json -Compress))
    $oid = [Security.Cryptography.CryptoConfig]::MapNameToOID('SHA256')
    [IO.File]::WriteAllBytes((Join-Path $build 'shujin-update.sig'), $rsa.SignData([IO.File]::ReadAllBytes($manifest), $oid))
    Write-Host "Prepared $Version in $build. No release was published."
} finally {
    if (Test-Path -LiteralPath $channelPath) { Remove-Item -LiteralPath $channelPath }
    $rsa.Dispose()
}
