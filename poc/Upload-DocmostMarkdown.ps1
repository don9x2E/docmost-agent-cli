param(
    [Parameter(Mandatory = $true)]
    [string]$MarkdownPath,

    [Parameter(Mandatory = $true)]
    [string]$Title,

    [string]$SpaceId,
    [string]$SpaceSlug,
    [string]$SpaceName,
    [string]$ParentId,
    [string]$ParentTitle,
    [string]$ParentPath,
    [string[]]$VerifyText,
    [string]$OutFile,
    [switch]$AllowDuplicate,
    [switch]$ReplaceExisting,
    [switch]$AllowRichReplace,
    [switch]$UploadLocalImages,
    [string[]]$ImageRoot,
    [switch]$DryRun,
    [switch]$Json,
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$env:PYTHONIOENCODING = 'utf-8'

$helper = Join-Path $PSScriptRoot 'docmost_md_upload.py'
if (-not (Test-Path -LiteralPath $helper)) {
    throw "Upload helper not found: $helper"
}

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
    throw 'python executable not found in PATH'
}

$argsList = @(
    $helper,
    '--repo-root', $RepoRoot,
    '--markdown-path', $MarkdownPath,
    '--title', $Title
)

if ($SpaceId) { $argsList += @('--space-id', $SpaceId) }
if ($SpaceSlug) { $argsList += @('--space-slug', $SpaceSlug) }
if ($SpaceName) { $argsList += @('--space-name', $SpaceName) }
if ($ParentId) { $argsList += @('--parent-id', $ParentId) }
if ($ParentTitle) { $argsList += @('--parent-title', $ParentTitle) }
if ($ParentPath) { $argsList += @('--parent-path', $ParentPath) }
if ($VerifyText) {
    foreach ($snippet in $VerifyText) {
        $argsList += @('--verify-text', $snippet)
    }
}
if ($OutFile) { $argsList += @('--out-file', $OutFile) }
if ($AllowDuplicate) { $argsList += '--allow-duplicate' }
if ($ReplaceExisting) { $argsList += '--replace-existing' }
if ($AllowRichReplace) { $argsList += '--allow-rich-replace' }
if ($UploadLocalImages) { $argsList += '--upload-local-images' }
if ($ImageRoot) {
    foreach ($root in $ImageRoot) {
        if ($root) { $argsList += @('--image-root', $root) }
    }
}
if ($DryRun) { $argsList += '--dry-run' }

& $python.Source @argsList
exit $LASTEXITCODE
