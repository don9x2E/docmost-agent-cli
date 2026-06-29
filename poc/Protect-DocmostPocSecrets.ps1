param(
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [switch]$WhatIf
)

$ErrorActionPreference = 'Stop'

$pocRoot = Join-Path $RepoRoot '.poc'
if (-not (Test-Path -LiteralPath $pocRoot)) {
    New-Item -ItemType Directory -Force -Path $pocRoot | Out-Null
}

$currentIdentity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$targets = @($pocRoot)
$targets += @(Get-ChildItem -LiteralPath $pocRoot -Force -Recurse -ErrorAction SilentlyContinue | Sort-Object @{ Expression = { $_.FullName.Split([IO.Path]::DirectorySeparatorChar).Count } }, FullName | ForEach-Object { $_.FullName })
$targets = $targets | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -Unique

function Protect-OnePath {
    param([string]$Path)

    $item = Get-Item -LiteralPath $Path -Force
    $acl = New-Object System.Security.AccessControl.DirectorySecurity
    if (-not $item.PSIsContainer) {
        $acl = New-Object System.Security.AccessControl.FileSecurity
    }

    $inheritFlags = [System.Security.AccessControl.InheritanceFlags]::None
    $propFlags = [System.Security.AccessControl.PropagationFlags]::None
    if ($item.PSIsContainer) {
        $inheritFlags = [System.Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
    }

    # Remove inherited broad permissions such as BUILTIN\Users or Authenticated Users.
    $acl.SetAccessRuleProtection($true, $false)

    $rules = @(
        [System.Security.AccessControl.FileSystemAccessRule]::new($currentIdentity, [System.Security.AccessControl.FileSystemRights]::Modify, $inheritFlags, $propFlags, [System.Security.AccessControl.AccessControlType]::Allow),
        [System.Security.AccessControl.FileSystemAccessRule]::new('BUILTIN\Administrators', [System.Security.AccessControl.FileSystemRights]::FullControl, $inheritFlags, $propFlags, [System.Security.AccessControl.AccessControlType]::Allow),
        [System.Security.AccessControl.FileSystemAccessRule]::new('NT AUTHORITY\SYSTEM', [System.Security.AccessControl.FileSystemRights]::FullControl, $inheritFlags, $propFlags, [System.Security.AccessControl.AccessControlType]::Allow)
    )

    foreach ($rule in $rules) {
        [void]$acl.AddAccessRule($rule)
    }

    if ($WhatIf) {
        [pscustomobject]@{ Path = $Path; Protected = $false; WhatIf = $true; OwnerUser = $currentIdentity }
        return
    }

    Set-Acl -LiteralPath $Path -AclObject $acl
    [pscustomobject]@{ Path = $Path; Protected = $true; WhatIf = $false; OwnerUser = $currentIdentity }
}

$results = foreach ($target in $targets) {
    Protect-OnePath -Path $target
}

$results
