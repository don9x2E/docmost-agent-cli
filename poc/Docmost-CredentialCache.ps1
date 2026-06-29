function Test-DocmostCredentialCacheDisabled {
    return ($env:DOCMOST_DISABLE_CREDENTIAL_CACHE -eq '1')
}

function Get-DocmostCredentialCacheFile {
    param([string]$RepoRoot = (Split-Path -Parent $PSScriptRoot))
    return (Join-Path $RepoRoot '.poc\cache\docmost-cli\credentials.dpapi.json')
}

function Get-DocmostJsonProperty {
    param($Object, [string]$Name)
    if ($null -eq $Object) { return '' }
    if ($Object.PSObject.Properties.Name -contains $Name) {
        return [string]$Object.$Name
    }
    return ''
}

function Protect-DocmostText {
    param([Parameter(Mandatory = $true)][string]$Text)
    Add-Type -AssemblyName System.Security
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($Text)
    $protected = [System.Security.Cryptography.ProtectedData]::Protect(
        $bytes,
        $null,
        [System.Security.Cryptography.DataProtectionScope]::CurrentUser
    )
    return [Convert]::ToBase64String($protected)
}

function Unprotect-DocmostText {
    param([Parameter(Mandatory = $true)][string]$EncryptedText)
    Add-Type -AssemblyName System.Security
    $protected = [Convert]::FromBase64String($EncryptedText.Trim())
    $bytes = [System.Security.Cryptography.ProtectedData]::Unprotect(
        $protected,
        $null,
        [System.Security.Cryptography.DataProtectionScope]::CurrentUser
    )
    return [System.Text.Encoding]::UTF8.GetString($bytes)
}

function Write-DocmostCredentialCache {
    param(
        [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
        [string]$Url,
        [string]$Email,
        [string]$Password,
        [string]$Token,
        [string]$RefreshToken
    )

    if (Test-DocmostCredentialCacheDisabled) {
        throw 'Docmost credential cache is disabled by DOCMOST_DISABLE_CREDENTIAL_CACHE=1.'
    }

    $payload = [ordered]@{
        url = $Url
        email = $Email
        password = $Password
        token = $Token
        refreshToken = $RefreshToken
    }
    $plain = $payload | ConvertTo-Json -Depth 8 -Compress
    $encrypted = Protect-DocmostText -Text $plain

    $cacheFile = Get-DocmostCredentialCacheFile -RepoRoot $RepoRoot
    $cacheDir = Split-Path -Parent $cacheFile
    New-Item -ItemType Directory -Force -Path $cacheDir | Out-Null

    $cache = [ordered]@{
        version = 1
        scope = 'CurrentUser'
        protectedBy = 'Windows DPAPI'
        encrypted = $encrypted
        updatedAt = (Get-Date).ToUniversalTime().ToString('o')
    }
    [System.IO.File]::WriteAllText($cacheFile, ($cache | ConvertTo-Json -Depth 8), [System.Text.UTF8Encoding]::new($false))

    return [pscustomobject]@{
        credentialCache = 'configured'
        fileExists = $true
        protectedBy = 'Windows DPAPI'
        hasUrl = -not [string]::IsNullOrWhiteSpace($Url)
        hasEmail = -not [string]::IsNullOrWhiteSpace($Email)
        hasPassword = -not [string]::IsNullOrWhiteSpace($Password)
        hasToken = -not [string]::IsNullOrWhiteSpace($Token)
        hasRefreshToken = -not [string]::IsNullOrWhiteSpace($RefreshToken)
    }
}

function Read-DocmostCredentialCache {
    param([string]$RepoRoot = (Split-Path -Parent $PSScriptRoot))

    if (Test-DocmostCredentialCacheDisabled) {
        throw 'Docmost credential cache is disabled by DOCMOST_DISABLE_CREDENTIAL_CACHE=1.'
    }

    $cacheFile = Get-DocmostCredentialCacheFile -RepoRoot $RepoRoot
    if (-not (Test-Path -LiteralPath $cacheFile)) {
        return $null
    }

    $cache = Get-Content -Raw -LiteralPath $cacheFile | ConvertFrom-Json
    if (-not $cache.encrypted) {
        return $null
    }

    $plain = Unprotect-DocmostText -EncryptedText ([string]$cache.encrypted)
    $payload = $plain | ConvertFrom-Json

    return [pscustomobject]@{
        url = Get-DocmostJsonProperty -Object $payload -Name 'url'
        email = Get-DocmostJsonProperty -Object $payload -Name 'email'
        password = Get-DocmostJsonProperty -Object $payload -Name 'password'
        token = Get-DocmostJsonProperty -Object $payload -Name 'token'
        refreshToken = Get-DocmostJsonProperty -Object $payload -Name 'refreshToken'
    }
}

function Get-DocmostCredentialCacheStatus {
    param([string]$RepoRoot = (Split-Path -Parent $PSScriptRoot))

    if (Test-DocmostCredentialCacheDisabled) {
        return [pscustomobject]@{
            credentialCache = 'disabled'
            fileExists = $false
            readable = $false
            hasPassword = $false
            hasToken = $false
            hasRefreshToken = $false
        }
    }

    $cacheFile = Get-DocmostCredentialCacheFile -RepoRoot $RepoRoot
    if (-not (Test-Path -LiteralPath $cacheFile)) {
        return [pscustomobject]@{
            credentialCache = 'missing'
            fileExists = $false
            readable = $false
            hasPassword = $false
            hasToken = $false
            hasRefreshToken = $false
        }
    }

    try {
        $payload = Read-DocmostCredentialCache -RepoRoot $RepoRoot
        return [pscustomobject]@{
            credentialCache = 'configured'
            fileExists = $true
            readable = $null -ne $payload
            hasPassword = [bool]($payload -and $payload.password)
            hasToken = [bool]($payload -and $payload.token)
            hasRefreshToken = [bool]($payload -and $payload.refreshToken)
        }
    }
    catch {
        return [pscustomobject]@{
            credentialCache = 'unreadable'
            fileExists = $true
            readable = $false
            hasPassword = $false
            hasToken = $false
            hasRefreshToken = $false
        }
    }
}
