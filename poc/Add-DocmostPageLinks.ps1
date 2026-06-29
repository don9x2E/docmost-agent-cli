param(
    [string]$PageId,

    [Parameter(Mandatory = $true)]
    [string]$LinksJson,

    [string]$OutFile,
    [switch]$AllowDuplicate,
    [switch]$DryRun,
    [switch]$Json,
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$env:PYTHONIOENCODING = 'utf-8'

$helper = Join-Path $PSScriptRoot 'docmost_json_links.py'
if (-not (Test-Path -LiteralPath $helper)) {
    throw "JSON link helper not found: $helper"
}

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
    throw 'python executable not found in PATH'
}

$argsList = @(
    $helper,
    '--repo-root', $RepoRoot,
    '--links-json', $LinksJson
)

if ($PageId) { $argsList += @('--page-id', $PageId) }
if ($OutFile) { $argsList += @('--out-file', $OutFile) }
if ($AllowDuplicate) { $argsList += '--allow-duplicate' }
if ($DryRun) { $argsList += '--dry-run' }

& $python.Source @argsList
exit $LASTEXITCODE
