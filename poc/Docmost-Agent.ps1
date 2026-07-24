param(
    [ValidateSet('Status', 'SetupSession', 'Search', 'UploadMarkdown', 'AddLinksJson', 'Protect', 'NewPackage')]
    [string]$Action = 'Status',

    [string]$DocmostUrl,
    [string]$DocmostEmail,

    [Parameter(Position = 0)]
    [string]$Query,
    [string[]]$Queries,
    [int]$Limit = 20,
    [switch]$AllPages,
    [switch]$TitleOnly,
    [string]$TitleRegex,

    [string]$MarkdownPath,
    [string]$Title,
    [string]$SpaceId,
    [string]$SpaceSlug,
    [string]$SpaceName,
    [string]$ParentId,
    [string]$ParentTitle,
    [string]$ParentPath,
    [string[]]$VerifyText,
    [switch]$AllowDuplicate,
    [switch]$ReplaceExisting,
    [switch]$UploadLocalImages,
    [string[]]$ImageRoot,

    [string]$PageId,
    [string]$LinksJson,

    [string]$Version,
    [string]$OutDir,

    [string]$OutFile,
    [switch]$DryRun,
    [switch]$Json,
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$env:PYTHONIOENCODING = 'utf-8'

function Invoke-ChildScript {
    param(
        [Parameter(Mandatory = $true)][string]$ScriptName,
        [hashtable]$Parameters
    )
    $scriptPath = Join-Path $PSScriptRoot $ScriptName
    if (-not (Test-Path -LiteralPath $scriptPath)) {
        throw "Required script not found: $scriptPath"
    }
    if ($Parameters) {
        & $scriptPath @Parameters
    }
    else {
        & $scriptPath
    }
    exit $LASTEXITCODE
}

function Write-ObjectOutput {
    param([object]$Value)
    if ($Json) {
        $Value | ConvertTo-Json -Depth 10
    }
    else {
        $Value | Format-List
    }
}

switch ($Action) {
    'Status' {
        $sessionFile = Join-Path $RepoRoot '.poc\cache\docmost-cli\session.json'
        $configFile = Join-Path $RepoRoot '.poc\config\docmost-cli\config.toml'
        $credentialScript = Join-Path $PSScriptRoot 'Docmost-CredentialCache.ps1'
        if (Test-Path -LiteralPath $credentialScript) {
            . $credentialScript
        }
        $credentialStatus = $null
        if (Get-Command Get-DocmostCredentialCacheStatus -ErrorAction SilentlyContinue) {
            $credentialStatus = Get-DocmostCredentialCacheStatus -RepoRoot $RepoRoot
        }
        $credentialCacheName = 'unknown'
        $credentialCacheFileExists = $false
        $credentialCacheReadable = $false
        $credentialCacheHasPassword = $false
        $credentialCacheHasToken = $false
        $credentialCacheHasRefreshToken = $false
        if ($credentialStatus) {
            $credentialCacheName = $credentialStatus.credentialCache
            $credentialCacheFileExists = $credentialStatus.fileExists
            $credentialCacheReadable = $credentialStatus.readable
            $credentialCacheHasPassword = $credentialStatus.hasPassword
            $credentialCacheHasToken = $credentialStatus.hasToken
            $credentialCacheHasRefreshToken = $credentialStatus.hasRefreshToken
        }
        $result = [ordered]@{
            status = 'missing-session'
            repoRoot = $RepoRoot
            sessionFile = $sessionFile
            configFile = $configFile
            sessionFileExists = (Test-Path -LiteralPath $sessionFile)
            configFileExists = (Test-Path -LiteralPath $configFile)
            tokenPresent = $false
            refreshTokenPresent = $false
            url = $null
            email = $null
            sessionFieldsWithoutToken = @()
            credentialCache = $credentialCacheName
            credentialCacheFileExists = $credentialCacheFileExists
            credentialCacheReadable = $credentialCacheReadable
            credentialCacheHasPassword = $credentialCacheHasPassword
            credentialCacheHasToken = $credentialCacheHasToken
            credentialCacheHasRefreshToken = $credentialCacheHasRefreshToken
        }
        if ($credentialStatus -and $credentialStatus.credentialCache -eq 'disabled') {
            $result.status = 'credential-cache-disabled'
            $result.sessionFileExists = $false
            Write-ObjectOutput $result
            return
        }
        if (Test-Path -LiteralPath $sessionFile) {
            $session = Get-Content -Raw -LiteralPath $sessionFile | ConvertFrom-Json
            $fields = @($session.PSObject.Properties.Name)
            $result.status = 'ready'
            $result.tokenPresent = [bool]($fields -contains 'token')
            $result.refreshTokenPresent = [bool]($fields -contains 'refreshToken')
            $result.url = $session.url
            $result.email = $session.email
            $result.sessionFieldsWithoutToken = @($fields | Where-Object { $_ -notin @('token', 'refreshToken', 'password', 'encrypted') })
            $result.sessionLastWriteTime = (Get-Item -LiteralPath $sessionFile).LastWriteTime.ToString('o')
        }
        Write-ObjectOutput $result
    }
    'SetupSession' {
        $params = @{ RepoRoot = $RepoRoot }
        if ($DocmostUrl) { $params.DocmostUrl = $DocmostUrl }
        if ($DocmostEmail) { $params.DocmostEmail = $DocmostEmail }
        Invoke-ChildScript -ScriptName 'setup-live-docmost-session.ps1' -Parameters $params
    }
    'Search' {
        $params = @{ Limit = $Limit; RepoRoot = $RepoRoot }
        if ($Query) { $params.Query = $Query }
        if ($Queries) { $params.Queries = $Queries }
        if ($AllPages) { $params.AllPages = $true }
        if ($TitleOnly) { $params.TitleOnly = $true }
        if ($TitleRegex) { $params.TitleRegex = $TitleRegex }
        if ($OutFile) { $params.OutFile = $OutFile }
        if ($Json) { $params.Json = $true }
        Invoke-ChildScript -ScriptName 'search-docmost-token.ps1' -Parameters $params
    }
    'UploadMarkdown' {
        if (-not $MarkdownPath -or -not $Title) {
            throw 'UploadMarkdown requires -MarkdownPath and -Title.'
        }
        $params = @{ MarkdownPath = $MarkdownPath; Title = $Title; RepoRoot = $RepoRoot }
        if ($SpaceId) { $params.SpaceId = $SpaceId }
        if ($SpaceSlug) { $params.SpaceSlug = $SpaceSlug }
        if ($SpaceName) { $params.SpaceName = $SpaceName }
        if ($ParentId) { $params.ParentId = $ParentId }
        if ($ParentTitle) { $params.ParentTitle = $ParentTitle }
        if ($ParentPath) { $params.ParentPath = $ParentPath }
        if ($VerifyText) { $params.VerifyText = $VerifyText }
        if ($OutFile) { $params.OutFile = $OutFile }
        if ($AllowDuplicate) { $params.AllowDuplicate = $true }
        if ($ReplaceExisting) { $params.ReplaceExisting = $true }
        if ($UploadLocalImages) { $params.UploadLocalImages = $true }
        if ($ImageRoot) { $params.ImageRoot = $ImageRoot }
        if ($DryRun) { $params.DryRun = $true }
        if ($Json) { $params.Json = $true }
        Invoke-ChildScript -ScriptName 'Upload-DocmostMarkdown.ps1' -Parameters $params
    }
    'AddLinksJson' {
        if (-not $LinksJson) {
            throw 'AddLinksJson requires -LinksJson.'
        }
        $params = @{ LinksJson = $LinksJson; RepoRoot = $RepoRoot }
        if ($PageId) { $params.PageId = $PageId }
        if ($OutFile) { $params.OutFile = $OutFile }
        if ($AllowDuplicate) { $params.AllowDuplicate = $true }
        if ($DryRun) { $params.DryRun = $true }
        if ($Json) { $params.Json = $true }
        Invoke-ChildScript -ScriptName 'Add-DocmostPageLinks.ps1' -Parameters $params
    }
    'Protect' {
        Invoke-ChildScript -ScriptName 'Protect-DocmostPocSecrets.ps1' -Parameters @{ RepoRoot = $RepoRoot }
    }
    'NewPackage' {
        $params = @{ RepoRoot = $RepoRoot }
        if ($Version) { $params.Version = $Version }
        if ($OutDir) { $params.OutDir = $OutDir }
        if ($Json) { $params.Json = $true }
        Invoke-ChildScript -ScriptName 'New-DocmostAgentPackage.ps1' -Parameters $params
    }
}
