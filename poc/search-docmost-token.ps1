param(
    [Parameter(Position = 0)]
    [string]$Query,

    [string[]]$Queries,

    [int]$Limit = 50,

    [ValidateSet('page', 'attachment', '')]
    [string]$Type = 'page',

    [switch]$AllPages,

    [switch]$TitleOnly,

    [string]$TitleRegex,

    [string]$OutFile,

    [switch]$Benchmark,

    [switch]$Json,

    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = 'Stop'

$script:KnownTokens = New-Object System.Collections.Generic.List[string]

function Add-KnownToken {
    param([string]$Token)
    if (-not [string]::IsNullOrWhiteSpace($Token) -and -not $script:KnownTokens.Contains($Token)) {
        [void]$script:KnownTokens.Add($Token)
    }
}

function Read-DocmostSession {
    if ($env:DOCMOST_DISABLE_CREDENTIAL_CACHE -eq '1') {
        throw 'Docmost credential cache is disabled by DOCMOST_DISABLE_CREDENTIAL_CACHE=1.'
    }

    $sessionFile = Join-Path $RepoRoot '.poc\cache\docmost-cli\session.json'
    if (-not (Test-Path -LiteralPath $sessionFile)) {
        throw "Session cache not found: $sessionFile"
    }

    $loaded = Get-Content -Raw -LiteralPath $sessionFile | ConvertFrom-Json
    if (-not $loaded.token -or -not $loaded.url) {
        throw "Session cache is missing token or url: $sessionFile"
    }
    Add-KnownToken -Token ([string]$loaded.token)
    return $loaded
}

$script:session = Read-DocmostSession

$effectiveQueries = New-Object System.Collections.Generic.List[string]
if ($Queries) {
    foreach ($q in $Queries) {
        if (-not [string]::IsNullOrWhiteSpace($q)) { [void]$effectiveQueries.Add($q) }
    }
}
if (-not [string]::IsNullOrWhiteSpace($Query)) {
    [void]$effectiveQueries.Add($Query)
}
if ($effectiveQueries.Count -eq 0) {
    throw 'At least one query is required. Use positional Query or -Queries.'
}

if ($Limit -le 0) {
    throw '-Limit must be greater than zero.'
}

function ConvertTo-SafeMessage {
    param([string]$Message, [string]$Token)
    if ([string]::IsNullOrEmpty($Message)) { return 'Unknown error' }
    $safe = $Message
    foreach ($candidate in @($Token) + @($script:KnownTokens.ToArray())) {
        if (-not [string]::IsNullOrEmpty($candidate)) {
            $safe = $safe -replace [regex]::Escape($candidate), '[REDACTED_TOKEN]'
        }
    }
    return $safe
}

function Get-HttpStatusCodeFromError {
    param($ErrorRecord)
    $response = $ErrorRecord.Exception.Response
    if ($null -ne $response -and $null -ne $response.StatusCode) {
        return [int]$response.StatusCode
    }
    return $null
}

function Invoke-DocmostSessionRefresh {
    if ($env:DOCMOST_DISABLE_CREDENTIAL_CACHE -eq '1') {
        throw 'Docmost credential cache is disabled by DOCMOST_DISABLE_CREDENTIAL_CACHE=1.'
    }

    $refreshScript = $env:DOCMOST_SESSION_REFRESH_SCRIPT
    if ([string]::IsNullOrWhiteSpace($refreshScript) -or $env:DOCMOST_TEST_ALLOW_REFRESH_SCRIPT_OVERRIDE -ne '1') {
        $refreshScript = Join-Path $PSScriptRoot 'Refresh-DocmostSession.ps1'
    }
    if (-not (Test-Path -LiteralPath $refreshScript)) {
        throw "Docmost session refresh script not found: $refreshScript"
    }

    try {
        $output = & $refreshScript -RepoRoot $RepoRoot -Reason 'unauthorized-search' -Json 2>&1
    }
    catch {
        $safe = ConvertTo-SafeMessage -Message $_.Exception.Message -Token $script:session.token
        throw "Docmost session refresh failed: $safe"
    }
    $script:session = Read-DocmostSession
}

function Get-ItemsFromResponse {
    param($Response)
    if ($null -eq $Response) { return @() }
    if ($Response.PSObject.Properties.Name -contains 'data') {
        if ($Response.data -is [array]) { return @($Response.data) }
        if ($Response.data -and ($Response.data.PSObject.Properties.Name -contains 'items')) { return @($Response.data.items) }
    }
    if ($Response.PSObject.Properties.Name -contains 'items') { return @($Response.items) }
    if ($Response.PSObject.Properties.Name -contains 'id') { return @($Response) }
    return @()
}

function Get-CursorFromResponse {
    param($Response)
    if ($null -eq $Response) { return $null }
    if ($Response.PSObject.Properties.Name -contains 'data') {
        if ($Response.data -and ($Response.data.PSObject.Properties.Name -contains 'cursor')) { return $Response.data.cursor }
    }
    if ($Response.PSObject.Properties.Name -contains 'cursor') { return $Response.cursor }
    return $null
}

function Invoke-SearchPage {
    param(
        [string]$SearchQuery,
        [string]$Cursor
    )

    $bodyObject = @{ query = $SearchQuery; limit = $Limit }
    if ($Type) { $bodyObject.type = $Type }
    if (-not [string]::IsNullOrEmpty($Cursor)) { $bodyObject.cursor = $Cursor }
    $body = $bodyObject | ConvertTo-Json -Depth 8

    $attempt = 0
    while ($true) {
        try {
            $script:RequestCount++
            return Invoke-RestMethod `
                -Method Post `
                -Uri "$($script:session.url.TrimEnd('/'))/api/search" `
                -Headers @{ Authorization = "Bearer $($script:session.token)" } `
                -ContentType 'application/json; charset=utf-8' `
                -Body $body
        }
        catch {
            $statusCode = Get-HttpStatusCodeFromError -ErrorRecord $_
            if ($statusCode -eq 401 -and $attempt -eq 0) {
                $attempt++
                Invoke-DocmostSessionRefresh
                continue
            }
            $safe = ConvertTo-SafeMessage -Message $_.Exception.Message -Token $script:session.token
            throw "Docmost search request failed for query '$SearchQuery': $safe"
        }
    }
}

function Test-TitleMatch {
    param(
        [string]$Title,
        [string[]]$SearchQueries
    )
    if ($null -eq $Title) { return $false }
    if (-not [string]::IsNullOrWhiteSpace($TitleRegex)) {
        return [regex]::IsMatch($Title, $TitleRegex, [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
    }
    foreach ($q in $SearchQueries) {
        if (-not [string]::IsNullOrWhiteSpace($q) -and $Title.IndexOf($q, [System.StringComparison]::OrdinalIgnoreCase) -ge 0) {
            return $true
        }
    }
    return $false
}

$script:RequestCount = 0
$stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
$byId = [ordered]@{}

foreach ($q in $effectiveQueries) {
    $cursor = $null
    do {
        $response = Invoke-SearchPage -SearchQuery $q -Cursor $cursor
        $items = Get-ItemsFromResponse -Response $response
        foreach ($item in $items) {
            if ($TitleOnly -and -not (Test-TitleMatch -Title ([string]$item.title) -SearchQueries @($effectiveQueries))) {
                continue
            }

            $id = [string]$item.id
            if ([string]::IsNullOrWhiteSpace($id)) {
                $id = "__no_id__$($byId.Count)"
            }

            if (-not $byId.Contains($id)) {
                $byId[$id] = $item
            }
            else {
                $old = $byId[$id]
                $oldRank = 0.0
                $newRank = 0.0
                if ($old.PSObject.Properties.Name -contains 'rank') { [void][double]::TryParse([string]$old.rank, [ref]$oldRank) }
                if ($item.PSObject.Properties.Name -contains 'rank') { [void][double]::TryParse([string]$item.rank, [ref]$newRank) }
                if ($newRank -gt $oldRank) { $byId[$id] = $item }
            }
        }
        $cursor = Get-CursorFromResponse -Response $response
    } while ($AllPages -and -not [string]::IsNullOrWhiteSpace([string]$cursor) -and $byId.Count -lt $Limit)
}

$stopwatch.Stop()
$itemsOut = @($byId.Values | Sort-Object @{ Expression = { if ($_.PSObject.Properties.Name -contains 'rank') { [double]$_.rank } else { 0.0 } }; Descending = $true }, title | Select-Object -First $Limit)

$benchmarkData = [ordered]@{
    elapsedMs = [math]::Round($stopwatch.Elapsed.TotalMilliseconds, 2)
    requestCount = $script:RequestCount
    queryCount = $effectiveQueries.Count
    uniqueCount = $itemsOut.Count
    titleOnly = [bool]$TitleOnly
    allPages = [bool]$AllPages
}

$outputObject = $itemsOut
if ($Benchmark) {
    $outputObject = [ordered]@{
        items = $itemsOut
        benchmark = $benchmarkData
    }
}

if ($OutFile) {
    $outDir = Split-Path -Parent $OutFile
    if (-not [string]::IsNullOrWhiteSpace($outDir)) {
        New-Item -ItemType Directory -Force -Path $outDir | Out-Null
    }
    $jsonText = ConvertTo-Json -InputObject $outputObject -Depth 20
    [System.IO.File]::WriteAllText($OutFile, $jsonText, [System.Text.UTF8Encoding]::new($false))
}

if ($Json -or $Benchmark) {
    ConvertTo-Json -InputObject $outputObject -Depth 20
    return
}

$itemsOut | Select-Object id, slugId, title, @{Name='space'; Expression={$_.space.name}}, updatedAt, rank | Format-Table -AutoSize
