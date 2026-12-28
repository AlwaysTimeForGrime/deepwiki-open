#Requires -Version 7.0
# Re-applies the TypeScript 7 (native-preview) workaround for Devin Desktop.
#
# Devin Desktop is a Windsurf-derived VS Code build whose extension control list
# (extensionsGallery.controlUrl -> marketplace.windsurf.com/.../extensions-control)
# marks `typescriptteam.native-preview` as "malicious" and auto-uninstalls it.
# Blanking controlUrl disables that sweep; the extension is then planted from
# the official Microsoft VSIX if it is not already registered.
#
# A Devin app update may restore controlUrl — just re-run this task.
param([switch]$Check)

$ErrorActionPreference = 'Stop'

$extId       = 'typescriptteam.native-preview'
$extDir      = Join-Path $env:USERPROFILE '.devin-next\extensions'
$extJsonPath = Join-Path $extDir 'extensions.json'
$productJson = Join-Path $env:LOCALAPPDATA 'Programs\Devin Next\resources\app\product.json'

$ok = $true

# --- 1. controlUrl -----------------------------------------------------------
if (-not (Test-Path $productJson)) {
    Write-Error "product.json not found at $productJson"
}
$prod = Get-Content $productJson -Raw | ConvertFrom-Json
if ($prod.extensionsGallery.controlUrl) {
    if ($Check) {
        Write-Host "controlUrl is set: $($prod.extensionsGallery.controlUrl)"
        $ok = $false
    } else {
        $prod.extensionsGallery.controlUrl = ''
        $prod | ConvertTo-Json -Depth 100 | Set-Content $productJson -Encoding utf8
        Write-Host 'Blanked extensionsGallery.controlUrl in product.json'
    }
} else {
    Write-Host 'controlUrl already disabled'
}

# --- 2. extension installed + registered ------------------------------------
$installed = $false
if (Test-Path $extJsonPath) {
    $entries = Get-Content $extJsonPath -Raw | ConvertFrom-Json -AsHashtable
    $installed = [bool]($entries | Where-Object { $_.identifier.id -eq $extId })
}

if ($installed) {
    Write-Host "$extId already installed"
} elseif ($Check) {
    Write-Host "$extId is NOT installed"
    $ok = $false
} else {
    $vsix = Get-ChildItem "$env:USERPROFILE\typescriptteam.native-preview-*.vsix",
                          "$env:USERPROFILE\Downloads\typescriptteam.native-preview-*.vsix" -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $vsix) {
        Write-Error "No typescriptteam.native-preview-*.vsix found in `$HOME or Downloads; download the official Microsoft VSIX first."
    }

    $pkg = [System.IO.Compression.ZipFile]::OpenRead($vsix.FullName)
    try {
        $entry = $pkg.GetEntry('extension/package.json')
        $reader = New-Object IO.StreamReader($entry.Open())
        $manifest = $reader.ReadToEnd() | ConvertFrom-Json
        $reader.Close()
    } finally { $pkg.Dispose() }

    $version = $manifest.version
    $platform = if ($vsix.Name -match 'win32-x64') { 'win32-x64' } else { 'universal' }
    $folderName = "$extId-$version-$platform"
    $dest = Join-Path $extDir $folderName

    $tmp = Join-Path $env:TEMP ("ts7-" + [guid]::NewGuid())
    Copy-Item $vsix.FullName "$tmp.zip"
    Expand-Archive "$tmp.zip" $tmp -Force
    New-Item -ItemType Directory -Force $dest | Out-Null
    Copy-Item "$tmp\extension\*" $dest -Recurse -Force
    Remove-Item $tmp, "$tmp.zip" -Recurse -Force
    Write-Host "Extracted $folderName"

    $entries = @(Get-Content $extJsonPath -Raw | ConvertFrom-Json -AsHashtable) |
        Where-Object { $_.identifier.id -ne $extId }
    $entries += [pscustomobject]@{
        identifier = [pscustomobject]@{ id = $extId; uuid = [guid]::NewGuid().ToString() }
        version = $version
        location = [pscustomobject]@{
            '$mid'  = 1
            path    = '/' + ($dest -replace '\\', '/' -replace '^([A-Za-z]):', { $_.Groups[1].Value.ToLower() + ':' })
            scheme  = 'file'
        }
        relativeLocation = $folderName
        metadata = [pscustomobject]@{
            installedTimestamp   = [long]([DateTimeOffset]::Now.ToUnixTimeMilliseconds())
            pinned               = $true
            source               = 'vsix'
            publisherDisplayName = 'TypeScriptTeam'
            publisherId          = 'TypeScriptTeam'
            targetPlatform       = $platform
            isPreReleaseVersion  = $false
            hasPreReleaseVersion = $false
        }
    }
    $entries | ConvertTo-Json -Depth 20 | Set-Content $extJsonPath -Encoding utf8
    Write-Host "Registered $extId@$version"
}

if ($Check) { exit ($ok ? 0 : 1) }
Write-Host ''
Write-Host 'Done. Fully quit and relaunch Devin Desktop for the changes to take effect.'
