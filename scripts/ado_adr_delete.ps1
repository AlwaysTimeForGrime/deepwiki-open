<#
.SYNOPSIS
    Delete Change Request work items that represent superseded ADRs.

.DESCRIPTION
    Deletes by work item id, or by ADR tag (e.g. adr/0006) which resolves ids via WIQL.
    Destroys the item permanently (`destroy=true`); the ADR file in docs/ADR stays put.

.EXAMPLE
    moon run ado-adr-delete -- --tag adr/0006 --yes
    moon run ado-adr-delete -- --id 123,124 --yes
#>
[CmdletBinding()]
param(
    [string]$Tag,
    [int[]]$Id,
    [switch]$Yes
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

if (-not ($Tag -or $Id)) { throw 'Specify -Tag adr/NNNN or -Id <work item ids>.' }
if (-not $Yes) { throw 'Refusing to delete without -Yes.' }

$collection = 'https://192.168.1.5:8445/DefaultCollection'
$project = 'deepwiki-open'
$base = "$collection/$project"

function Get-Setting {
    param([string]$Name)
    foreach ($scope in 'Process', 'User', 'Machine') {
        $value = [Environment]::GetEnvironmentVariable($Name, $scope)
        if ($value) { return $value }
    }
    return $null
}

$user = Get-Setting 'AZURE_USERNAME'
$pass = Get-Setting 'AZURE_PASSWORD'
if (-not $user -or -not $pass) { throw 'AZURE_USERNAME / AZURE_PASSWORD are not set (Process, User, or Machine).' }

function Invoke-Ado {
    param([string]$Method, [string]$Url, [string]$Body)
    $args = @('-k', '-s', '-w', "|HTTP:%{http_code}", '--ntlm', '-u', "${user}:${pass}", '-X', $Method)
    if ($Body) {
        $file = Join-Path $env:TEMP 'ado-delete-body.json'
        [IO.File]::WriteAllText($file, $Body, [Text.UTF8Encoding]::new($false))
        $args += @('-H', 'Content-Type: application/json', '--data-binary', "@$file")
    }
    $raw = (curl.exe @args $Url) -join "`n"
    $mark = $raw.LastIndexOf('|HTTP:')
    if ($mark -lt 0) { throw "No status code from $Url" }
    [pscustomobject]@{
        Code = [int]$raw.Substring($mark + 6).Trim()
        Body = $raw.Substring(0, $mark)
    }
}

function Resolve-AdoIds {
    param([string]$AdrTag)
    $escaped = $AdrTag -replace "'", "''"
    $query = @{ query = "SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = '$project' AND [System.Tags] CONTAINS '$escaped'" } | ConvertTo-Json -Compress
    $r = Invoke-Ado -Method POST -Url "$base/_apis/wit/wiql?api-version=7.1" -Body $query
    if ($r.Code -ne 200) { throw "WIQL failed ($($r.Code)): $($r.Body)" }
    ($r.Body | ConvertFrom-Json -AsHashtable).workItems | ForEach-Object { $_.id }
}

$ids = if ($Id) { $Id } else { @(Resolve-AdoIds -AdrTag $Tag) }
if (-not $ids -or $ids.Count -eq 0) { Write-Host "No work items matched $Tag"; exit 0 }

Write-Host "Deleting $($ids.Count) item(s): $($ids -join ', ')"
$failed = @()
foreach ($workItemId in $ids) {
    $r = Invoke-Ado -Method DELETE -Url "$base/_apis/wit/workitems/$workItemId`?destroy=true&api-version=7.1"
    if ($r.Code -notin 200, 204) {
        $failed += "$workItemId ($($r.Code)): $($r.Body)"
        continue
    }
    $check = Invoke-Ado -Method GET -Url "$base/_apis/wit/workitems/$workItemId`?api-version=7.1"
    if ($check.Code -ne 404) { $failed += "$workItemId still present after delete ($($check.Code))" }
    else { Write-Host "  deleted $workItemId" }
}

if ($failed) { throw ("Delete failed:`n  " + ($failed -join "`n  ")) }
Write-Host "Done."
