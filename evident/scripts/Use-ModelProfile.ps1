[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('longcat', 'novacode')]
    [string]$Profile,
    [switch]$Probe
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repoRoot '.venv/Scripts/python.exe'
$envFile = Join-Path $repoRoot '.env'
if (-not (Test-Path -LiteralPath $python)) { throw 'The repository Python environment is missing.' }
if (-not (Test-Path -LiteralPath $envFile)) { throw 'The existing development .env is missing.' }

# Capture dotenv values internally. Neither key values nor raw configuration are printed.
$readConfig = @'
import json, sys
from dotenv import dotenv_values
print(json.dumps(dict(dotenv_values(sys.argv[1]))))
'@
$settingsText = & $python -X utf8 -c $readConfig $envFile
if ($LASTEXITCODE -ne 0) { throw 'Cannot load the existing development configuration.' }
$settings = $settingsText | ConvertFrom-Json

$key = $null
$baseUrl = $null
$model = $null
$tokenField = $null
if ($Profile -eq 'longcat') {
    $secretFile = Join-Path (Split-Path -Parent $repoRoot) 'model-secrets/longcat.credential.xml'
    if (-not (Test-Path -LiteralPath $secretFile)) {
        throw 'LongCat key is not saved. Run scripts/Save-LongCatKey.ps1 first.'
    }
    $secret = Import-Clixml -LiteralPath $secretFile
    try {
        if ($secret -isnot [System.Security.SecureString]) { throw 'The saved credential format is invalid.' }
        $key = [System.Net.NetworkCredential]::new('', $secret).Password
    } finally {
        if ($secret -is [System.Security.SecureString]) { $secret.Dispose() }
    }
    $baseUrl = 'https://api.longcat.chat/openai/v1'
    $model = 'LongCat-2.0'
    $tokenField = 'max_tokens'
} else {
    $key = $settings.OPENAI_API_KEY
    if (-not $key) { $key = $settings.API_KEY }
    $baseUrl = $settings.OPENAI_API_BASE_URL
    if (-not $baseUrl) { $baseUrl = $settings.API_BASE }
    $model = $settings.LLM_MODEL
    $tokenField = 'max_completion_tokens'
    if ($settings.LLM_TOKEN_FIELD) { $tokenField = $settings.LLM_TOKEN_FIELD }
}
if ([string]::IsNullOrWhiteSpace($key) -or -not $baseUrl -or -not $model) {
    throw 'Selected model credentials, URL or model ID are missing.'
}
if ($tokenField -notin @('max_tokens', 'max_completion_tokens')) { throw 'Invalid LLM_TOKEN_FIELD.' }

# Reload common repair settings to compare both providers under the same configuration.
foreach ($entry in $settings.PSObject.Properties) {
    if ($entry.Name -match '^(EVIDENT_|LLM_)' -and $null -ne $entry.Value) {
        [Environment]::SetEnvironmentVariable($entry.Name, [string]$entry.Value, 'Process')
    }
}
# Both the repair client and optional anomaly detector must use the selected provider.
foreach ($name in @('OPENAI_API_KEY', 'API_KEY', 'DASHSCOPE_API_KEY')) {
    [Environment]::SetEnvironmentVariable($name, $key, 'Process')
}
foreach ($name in @('OPENAI_API_BASE_URL', 'API_BASE', 'DASHSCOPE_API_BASE_URL')) {
    [Environment]::SetEnvironmentVariable($name, $baseUrl, 'Process')
}
$env:LLM_MODEL = $model
$env:ANOMALY_LLM_MODEL = $model
$env:LLM_TOKEN_FIELD = $tokenField
$env:EVIDENT_MODEL_PROFILE = $Profile
$key = $null
$settingsText = $null
$settings = $null
Write-Host "Profile=$Profile Model=$model BaseURL=$baseUrl TokenField=$tokenField"
if ($Probe) {
    & $python -X utf8 -B (Join-Path $PSScriptRoot 'probe_model_api.py')
    if ($LASTEXITCODE -ne 0) { throw 'Model probe failed; inspect its sanitized result before RPM testing.' }
}
