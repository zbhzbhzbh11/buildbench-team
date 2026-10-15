[CmdletBinding()]
param([switch]$Replace)

$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') {
    throw 'This script uses Windows user-bound credential encryption.'
}
$repoRoot = Split-Path -Parent $PSScriptRoot
$secretDir = Join-Path (Split-Path -Parent $repoRoot) 'model-secrets'
$secretFile = Join-Path $secretDir 'longcat.credential.xml'
if ((Test-Path -LiteralPath $secretFile) -and -not $Replace) {
    throw 'A LongCat key is already saved. Use -Replace only to replace it.'
}
New-Item -ItemType Directory -Path $secretDir -Force | Out-Null
$secret = Read-Host 'LongCat API Key (hidden input)' -AsSecureString
try {
    if ($secret.Length -eq 0) { throw 'The key must not be empty.' }
    $secret | Export-Clixml -LiteralPath $secretFile
    Write-Host "LongCat key saved with Windows encryption: $secretFile"
} finally {
    if ($null -ne $secret) { $secret.Dispose() }
}
