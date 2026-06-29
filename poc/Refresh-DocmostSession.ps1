param(
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$Reason = 'unauthorized',
    [switch]$Json
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)

. (Join-Path $PSScriptRoot 'Docmost-CredentialCache.ps1')

if (Test-DocmostCredentialCacheDisabled) {
    throw 'Docmost credential cache is disabled by DOCMOST_DISABLE_CREDENTIAL_CACHE=1.'
}

$configHome = Join-Path $RepoRoot '.poc\config'
$cacheHome = Join-Path $RepoRoot '.poc\cache'
$sessionFile = Join-Path $cacheHome 'docmost-cli\session.json'
$configFile = Join-Path $configHome 'docmost-cli\config.toml'

function Get-JsonField {
    param($Object, [string]$Name)
    if ($null -eq $Object) { return $null }
    if ($Object.PSObject.Properties.Name -contains $Name) {
        return $Object.$Name
    }
    return $null
}

function Invoke-DocmostCliQuiet {
    param(
        [Parameter(Mandatory = $true)][string]$Label,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [string[]]$Secrets = @()
    )

    if (-not (Get-Command uvx -ErrorAction SilentlyContinue)) {
        throw 'uvx executable was not found; cannot refresh Docmost session.'
    }

    $output = & uvx --from docmost-cli docmost-cli @Arguments 2>&1
    if ($LASTEXITCODE -ne 0) {
        $message = ($output | Out-String).Trim()
        if ([string]::IsNullOrWhiteSpace($message)) {
            $message = "docmost-cli failed: $Label (exit $LASTEXITCODE)"
        }
        foreach ($secret in $Secrets) {
            if (-not [string]::IsNullOrWhiteSpace($secret)) {
                $message = $message -replace [regex]::Escape($secret), '[REDACTED_SECRET]'
            }
        }
        throw "docmost-cli failed while refreshing session: $Label (exit $LASTEXITCODE): $message"
    }
}

$credentials = Read-DocmostCredentialCache -RepoRoot $RepoRoot
if ($null -eq $credentials -or [string]::IsNullOrWhiteSpace($credentials.email) -or [string]::IsNullOrWhiteSpace($credentials.password)) {
    throw 'Docmost credential cache is missing ID/PW. Run Docmost-First-Login.cmd once on this Windows user.'
}

$docmostUrl = if (-not [string]::IsNullOrWhiteSpace($credentials.url)) { $credentials.url } else { $env:DOCMOST_URL }
if ([string]::IsNullOrWhiteSpace($docmostUrl)) {
    throw 'Docmost URL is missing from credential cache.'
}

New-Item -ItemType Directory -Force -Path $configHome, $cacheHome, (Split-Path -Parent $configFile) | Out-Null
[System.IO.File]::WriteAllText($configFile, "[default]`nurl = `"$docmostUrl`"`nemail = `"$($credentials.email)`"`n", [System.Text.UTF8Encoding]::new($false))

$oldPassword = $env:DOCMOST_PASSWORD
$oldUrl = $env:DOCMOST_URL
$oldEmail = $env:DOCMOST_EMAIL
$oldConfig = $env:XDG_CONFIG_HOME
$oldCache = $env:XDG_CACHE_HOME

try {
    $secretsToRedact = @($credentials.password, $credentials.token, $credentials.refreshToken)
    $env:XDG_CONFIG_HOME = $configHome
    $env:XDG_CACHE_HOME = $cacheHome
    $env:DOCMOST_URL = $docmostUrl
    $env:DOCMOST_EMAIL = $credentials.email
    $env:DOCMOST_PASSWORD = $credentials.password

    Invoke-DocmostCliQuiet -Label 'config test' -Arguments @('config', 'test') -Secrets $secretsToRedact
    Invoke-DocmostCliQuiet -Label 'user me' -Arguments @('user', 'me') -Secrets $secretsToRedact

    if (-not (Test-Path -LiteralPath $sessionFile)) {
        throw "Docmost session cache was not created: $sessionFile"
    }
    $session = Get-Content -Raw -LiteralPath $sessionFile | ConvertFrom-Json
    $token = [string](Get-JsonField -Object $session -Name 'token')
    if ([string]::IsNullOrWhiteSpace($token)) {
        throw "Docmost session cache is missing token: $sessionFile"
    }
    $refreshToken = [string](Get-JsonField -Object $session -Name 'refreshToken')
    $sessionUrl = [string](Get-JsonField -Object $session -Name 'url')
    $sessionEmail = [string](Get-JsonField -Object $session -Name 'email')
    if ([string]::IsNullOrWhiteSpace($sessionUrl)) { $sessionUrl = $docmostUrl }
    if ([string]::IsNullOrWhiteSpace($sessionEmail)) { $sessionEmail = $credentials.email }

    $cacheMeta = Write-DocmostCredentialCache `
        -RepoRoot $RepoRoot `
        -Url $sessionUrl `
        -Email $sessionEmail `
        -Password $credentials.password `
        -Token $token `
        -RefreshToken $refreshToken

    $protectScript = Join-Path $PSScriptRoot 'Protect-DocmostPocSecrets.ps1'
    if (Test-Path -LiteralPath $protectScript) {
        & $protectScript -RepoRoot $RepoRoot | Out-Null
    }

    $result = [ordered]@{
        status = 'refreshed'
        reason = $Reason
        updated_at = (Get-Date).ToUniversalTime().ToString('o')
        session_file_exists = $true
        session_token_present = $true
        credential_cache = $cacheMeta.credentialCache
        credential_cache_has_password = $cacheMeta.hasPassword
        credential_cache_has_token = $cacheMeta.hasToken
        credential_cache_has_refresh_token = $cacheMeta.hasRefreshToken
    }
    if ($Json) {
        $result | ConvertTo-Json -Depth 8
    }
    else {
        $result | Format-List
    }
}
finally {
    if ($null -eq $oldPassword) { Remove-Item Env:DOCMOST_PASSWORD -ErrorAction SilentlyContinue } else { $env:DOCMOST_PASSWORD = $oldPassword }
    if ($null -eq $oldUrl) { Remove-Item Env:DOCMOST_URL -ErrorAction SilentlyContinue } else { $env:DOCMOST_URL = $oldUrl }
    if ($null -eq $oldEmail) { Remove-Item Env:DOCMOST_EMAIL -ErrorAction SilentlyContinue } else { $env:DOCMOST_EMAIL = $oldEmail }
    if ($null -eq $oldConfig) { Remove-Item Env:XDG_CONFIG_HOME -ErrorAction SilentlyContinue } else { $env:XDG_CONFIG_HOME = $oldConfig }
    if ($null -eq $oldCache) { Remove-Item Env:XDG_CACHE_HOME -ErrorAction SilentlyContinue } else { $env:XDG_CACHE_HOME = $oldCache }
}
