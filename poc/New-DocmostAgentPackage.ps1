param(
    [string]$Version = (Get-Date -Format 'yyyyMMdd-HHmmss'),
    [string]$OutDir,
    [switch]$NoZip,
    [switch]$Json,
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)

if (-not $OutDir) {
    $OutDir = Join-Path $RepoRoot 'dist'
}

$packageName = "docmost-agent-tools-$Version"
$outRoot = [System.IO.Path]::GetFullPath($OutDir)
$stage = [System.IO.Path]::GetFullPath((Join-Path $outRoot $packageName))
if (-not $stage.StartsWith($outRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "Refusing to create package outside OutDir: $stage"
}

if (Test-Path -LiteralPath $stage) {
    Remove-Item -LiteralPath $stage -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $stage | Out-Null

$entries = @(
    @{ Source = 'README.md'; Target = 'README.md' },
    @{ Source = 'LICENSE'; Target = 'LICENSE' },
    @{ Source = 'bin\docmost-agent.js'; Target = 'bin\docmost-agent.js' },
    @{ Source = 'Docmost-First-Login.cmd'; Target = 'Docmost-First-Login.cmd' },
    @{ Source = 'poc\Docmost-Agent.ps1'; Target = 'poc\Docmost-Agent.ps1' },
    @{ Source = 'poc\setup-live-docmost-session.ps1'; Target = 'poc\setup-live-docmost-session.ps1' },
    @{ Source = 'poc\search-docmost-token.ps1'; Target = 'poc\search-docmost-token.ps1' },
    @{ Source = 'poc\Upload-DocmostMarkdown.ps1'; Target = 'poc\Upload-DocmostMarkdown.ps1' },
    @{ Source = 'poc\Add-DocmostPageLinks.ps1'; Target = 'poc\Add-DocmostPageLinks.ps1' },
    @{ Source = 'poc\Docmost-CredentialCache.ps1'; Target = 'poc\Docmost-CredentialCache.ps1' },
    @{ Source = 'poc\Refresh-DocmostSession.ps1'; Target = 'poc\Refresh-DocmostSession.ps1' },
    @{ Source = 'poc\Protect-DocmostPocSecrets.ps1'; Target = 'poc\Protect-DocmostPocSecrets.ps1' },
    @{ Source = 'poc\docmost_auth.py'; Target = 'poc\docmost_auth.py' },
    @{ Source = 'poc\docmost_md_upload.py'; Target = 'poc\docmost_md_upload.py' },
    @{ Source = 'poc\docmost_json_links.py'; Target = 'poc\docmost_json_links.py' },
    @{ Source = 'poc\README.md'; Target = 'poc\README.md' },
    @{ Source = 'poc\AGENT_QUICKSTART.md'; Target = 'poc\AGENT_QUICKSTART.md' },
    @{ Source = 'poc\examples\docmost-links.example.json'; Target = 'poc\examples\docmost-links.example.json' }
)

$copied = New-Object System.Collections.Generic.List[object]
foreach ($entry in $entries) {
    $source = Join-Path $RepoRoot $entry.Source
    if (-not (Test-Path -LiteralPath $source)) {
        throw "Package source file not found: $source"
    }
    $target = Join-Path $stage $entry.Target
    $targetDir = Split-Path -Parent $target
    New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
    Copy-Item -LiteralPath $source -Destination $target -Force
    [void]$copied.Add([ordered]@{
        'path' = $entry.Target.Replace('\', '/')
        'bytes' = (Get-Item -LiteralPath $target).Length
        'sha256' = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant()
    })
}

$unsafe = Get-ChildItem -LiteralPath $stage -Force -Recurse | Where-Object {
    $_.FullName -match '\\.poc(\\|$)' -or $_.Name -eq 'session.json' -or $_.Name -eq 'credentials.dpapi.json' -or $_.FullName -match 'search-results'
}
if ($unsafe) {
    throw "Unsafe runtime file entered package: $($unsafe[0].FullName)"
}

$manifest = [ordered]@{
    'name' = 'docmost-agent-tools'
    'version' = $Version
    'builtAt' = (Get-Date).ToUniversalTime().ToString('o')
    'packageName' = $packageName
    'safety' = [ordered]@{
        'excludesRuntimePoc' = $true
        'excludesSessionToken' = $true
        'excludesDpapiCredentialCache' = $true
        'existingPageLinkPolicy' = 'Use AddLinksJson; never Markdown round-trip existing rich pages.'
    }
    'files' = @($copied.ToArray())
}
$manifestPath = Join-Path $stage 'manifest.json'
[System.IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 10), [System.Text.UTF8Encoding]::new($false))

$zipPath = $null
if (-not $NoZip) {
    $zipPath = Join-Path $outRoot "$packageName.zip"
    if (Test-Path -LiteralPath $zipPath) {
        Remove-Item -LiteralPath $zipPath -Force
    }
    Compress-Archive -LiteralPath $stage -DestinationPath $zipPath -Force
}

$receipt = [ordered]@{
    'status' = 'packaged'
    'version' = $Version
    'packageDir' = $stage
    'zipPath' = $zipPath
    'fileCount' = $copied.Count + 1
    'manifest' = $manifestPath
}

if ($Json) {
    $receipt | ConvertTo-Json -Depth 10
}
else {
    $receipt | Format-List
}
