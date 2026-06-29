param(
    [string]$DocmostUrl = $env:DOCMOST_URL,
    [string]$DocmostEmail = $env:DOCMOST_EMAIL,
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)

$publicExampleDocmostUrl = 'https://docmost.example.com'

function Get-ExistingDocmostUrl {
    param([string]$ConfigFile)
    if (-not (Test-Path -LiteralPath $ConfigFile)) { return $null }
    $text = Get-Content -Raw -LiteralPath $ConfigFile
    $match = [regex]::Match($text, '(?m)^\s*url\s*=\s*"([^"]+)"')
    if ($match.Success) { return $match.Groups[1].Value }
    return $null
}

$configHome = Join-Path $RepoRoot '.poc\config'
$cacheHome = Join-Path $RepoRoot '.poc\cache'
$statusFile = Join-Path $RepoRoot '.poc\live-setup-status.json'
$sessionFile = Join-Path $cacheHome 'docmost-cli\session.json'
$configFile = Join-Path $configHome 'docmost-cli\config.toml'

if ([string]::IsNullOrWhiteSpace($DocmostUrl)) {
    $DocmostUrl = Get-ExistingDocmostUrl -ConfigFile $configFile
}
if ([string]::IsNullOrWhiteSpace($DocmostUrl)) {
    $inputUrl = Read-Host "DOCMOST_URL [$publicExampleDocmostUrl]"
    $DocmostUrl = if ([string]::IsNullOrWhiteSpace($inputUrl)) { $publicExampleDocmostUrl } else { $inputUrl }
}
if ([string]::IsNullOrWhiteSpace($DocmostEmail)) {
    $DocmostEmail = Read-Host 'DOCMOST_EMAIL (ID)'
}
if ([string]::IsNullOrWhiteSpace($DocmostEmail)) {
    throw 'Docmost email is required.'
}

$credentialScript = Join-Path $PSScriptRoot 'Docmost-CredentialCache.ps1'

if (Test-Path -LiteralPath $credentialScript) {
    . $credentialScript
}
if (Get-Command Test-DocmostCredentialCacheDisabled -ErrorAction SilentlyContinue) {
    if (Test-DocmostCredentialCacheDisabled) {
        throw 'Docmost credential cache is disabled by DOCMOST_DISABLE_CREDENTIAL_CACHE=1.'
    }
}

New-Item -ItemType Directory -Force -Path $configHome, $cacheHome, (Split-Path -Parent $configFile) | Out-Null

$env:XDG_CONFIG_HOME = $configHome
$env:XDG_CACHE_HOME = $cacheHome
$env:DOCMOST_URL = $DocmostUrl
$env:DOCMOST_EMAIL = $DocmostEmail
[System.IO.File]::WriteAllText($configFile, "[default]`nurl = `"$($env:DOCMOST_URL)`"`nemail = `"$($env:DOCMOST_EMAIL)`"`n", [System.Text.UTF8Encoding]::new($false))

function Write-StatusFile {
    param([hashtable]$Data)
    $json = $Data | ConvertTo-Json -Depth 6
    [System.IO.File]::WriteAllText($statusFile, $json, [System.Text.UTF8Encoding]::new($false))
}

function Get-SessionSecretCandidates {
    $secrets = New-Object System.Collections.Generic.List[string]
    if (-not [string]::IsNullOrWhiteSpace($env:DOCMOST_PASSWORD)) {
        [void]$secrets.Add($env:DOCMOST_PASSWORD)
    }
    if (Test-Path -LiteralPath $sessionFile) {
        try {
            $cachedSession = Get-Content -Raw -LiteralPath $sessionFile | ConvertFrom-Json
            foreach ($field in @('token', 'refreshToken')) {
                if ($cachedSession.PSObject.Properties.Name -contains $field) {
                    $value = [string]$cachedSession.$field
                    if (-not [string]::IsNullOrWhiteSpace($value)) {
                        [void]$secrets.Add($value)
                    }
                }
            }
        }
        catch {
            # Ignore malformed cache while building a redaction list.
        }
    }
    return @($secrets.ToArray())
}

function ConvertTo-SafeMessage {
    param(
        [string]$Message,
        [string[]]$Secrets = @()
    )
    if ([string]::IsNullOrEmpty($Message)) { return '' }
    $safe = $Message
    foreach ($secret in $Secrets) {
        if (-not [string]::IsNullOrWhiteSpace($secret)) {
            $safe = $safe -replace [regex]::Escape($secret), '[REDACTED_SECRET]'
        }
    }
    return $safe
}

function Invoke-DocmostCli {
    param(
        [string]$Label,
        [string[]]$Arguments
    )
    Write-Host ''
    Write-Host "--- $Label ---"
    $output = & uvx --from docmost-cli docmost-cli @Arguments 2>&1
    $exitCode = $LASTEXITCODE
    $safeOutput = ConvertTo-SafeMessage -Message (($output | Out-String).TrimEnd()) -Secrets (Get-SessionSecretCandidates)
    if (-not [string]::IsNullOrWhiteSpace($safeOutput)) {
        Write-Host $safeOutput
    }
    if ($exitCode -ne 0) {
        throw "docmost-cli failed: $Label (exit $exitCode): $safeOutput"
    }
}

Write-StatusFile @{
    status = 'waiting_password'
    updated_at = (Get-Date).ToString('o')
    url = $env:DOCMOST_URL
    email = $env:DOCMOST_EMAIL
}

Write-Host ''
Write-Host 'Docmost live .poc session setup'
Write-Host "URL/Email은 $RepoRoot\.poc config에 저장됩니다."
Write-Host 'ID는 Docmost 로그인 email을 입력하면 됩니다.'
Write-Host '비밀번호는 Windows DPAPI(CurrentUser)로 암호화해 이 Windows 사용자만 읽을 수 있게 저장합니다.'
Write-Host ''

$securePassword = Read-Host 'DOCMOST_PASSWORD' -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($securePassword)
try {
    $env:DOCMOST_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)

    Invoke-DocmostCli 'config test' @('config', 'test')
    Invoke-DocmostCli 'user me' @('user', 'me')
    Invoke-DocmostCli 'workspace info' @('workspace', 'info')

    $sessionFields = @()
    $tokenPresent = $false
    $refreshTokenPresent = $false
    $sessionToken = $null
    $sessionRefreshToken = $null
    if (Test-Path -LiteralPath $sessionFile) {
        $session = Get-Content -Raw -LiteralPath $sessionFile | ConvertFrom-Json
        $sessionFields = @($session.PSObject.Properties.Name | Where-Object { $_ -notin @('token', 'refreshToken') })
        $tokenPresent = [bool]($session.PSObject.Properties.Name -contains 'token')
        $refreshTokenPresent = [bool]($session.PSObject.Properties.Name -contains 'refreshToken')
        if ($tokenPresent) { $sessionToken = [string]$session.token }
        if ($refreshTokenPresent) { $sessionRefreshToken = [string]$session.refreshToken }
    }

    $credentialCacheStatus = $null
    if (Get-Command Write-DocmostCredentialCache -ErrorAction SilentlyContinue) {
        $credentialCacheStatus = Write-DocmostCredentialCache `
            -RepoRoot $RepoRoot `
            -Url $env:DOCMOST_URL `
            -Email $env:DOCMOST_EMAIL `
            -Password $env:DOCMOST_PASSWORD `
            -Token $sessionToken `
            -RefreshToken $sessionRefreshToken
    }
    $credentialCacheName = 'unavailable'
    $credentialCacheHasPassword = $false
    $credentialCacheHasToken = $false
    $credentialCacheHasRefreshToken = $false
    if ($credentialCacheStatus) {
        $credentialCacheName = $credentialCacheStatus.credentialCache
        $credentialCacheHasPassword = $credentialCacheStatus.hasPassword
        $credentialCacheHasToken = $credentialCacheStatus.hasToken
        $credentialCacheHasRefreshToken = $credentialCacheStatus.hasRefreshToken
    }

    Write-StatusFile @{
        status = 'success'
        updated_at = (Get-Date).ToString('o')
        url = $env:DOCMOST_URL
        email = $env:DOCMOST_EMAIL
        session_file_exists = (Test-Path -LiteralPath $sessionFile)
        session_token_present = $tokenPresent
        session_refresh_token_present = $refreshTokenPresent
        session_fields_without_token = $sessionFields
        credential_cache = $credentialCacheName
        credential_cache_has_password = $credentialCacheHasPassword
        credential_cache_has_token = $credentialCacheHasToken
        credential_cache_has_refresh_token = $credentialCacheHasRefreshToken
    }

    $protectScript = Join-Path $PSScriptRoot 'Protect-DocmostPocSecrets.ps1'
    if (Test-Path -LiteralPath $protectScript) {
        & $protectScript -RepoRoot $RepoRoot | Out-Null
    }

    Write-Host ''
    Write-Host '완료: 실제 Docmost 세션 캐시와 DPAPI 보호 ID/PW 캐시가 .poc\cache 아래에 준비되었습니다.'
    Write-Host '이 창은 닫아도 됩니다.'
}
catch {
    Write-StatusFile @{
        status = 'failed'
        updated_at = (Get-Date).ToString('o')
        url = $env:DOCMOST_URL
        email = $env:DOCMOST_EMAIL
        error = $_.Exception.Message
    }
    Write-Error $_
}
finally {
    if ($bstr) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
    Remove-Item Env:DOCMOST_PASSWORD -ErrorAction SilentlyContinue
}
