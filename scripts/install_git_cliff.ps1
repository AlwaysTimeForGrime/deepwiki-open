param(
    [string]$ToolsDirectory = $env:AGENT_TOOLSDIRECTORY
)

$ErrorActionPreference = 'Stop'

# Pin both values from the official Windows x64 v2.14.2 GitHub release asset.
# Update the version, asset URL, and SHA-256 together when upgrading git-cliff.
$version = '2.14.2'
$archiveSha256 = '6ece2112b3f4af462190ecbea4aeb1315fff6af415629b597f84319073c31131'
$assetName = "git-cliff-$version-x86_64-pc-windows-msvc.zip"
$downloadUrl = "https://github.com/orhun/git-cliff/releases/download/v$version/$assetName"

if ([string]::IsNullOrWhiteSpace($ToolsDirectory)) {
    throw 'Agent.ToolsDirectory is required to cache git-cliff for the pipeline agent.'
}
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'The pinned git-cliff release asset requires a Windows agent.'
}
if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
    throw 'The pinned git-cliff release asset requires an x64 Windows agent.'
}

$ToolsDirectory = [IO.Path]::GetFullPath($ToolsDirectory)
$installDirectory = Join-Path $ToolsDirectory "git-cliff\$version\x64"
$executable = Join-Path $installDirectory 'git-cliff.exe'
$metadataPath = Join-Path $installDirectory 'install.json'
$lockPath = Join-Path $ToolsDirectory "git-cliff-$version.install.lock"
New-Item -ItemType Directory -Path $ToolsDirectory -Force | Out-Null

$lock = $null
for ($attempt = 0; $attempt -lt 60 -and -not $lock; $attempt++) {
    try {
        $lock = [IO.File]::Open($lockPath, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    }
    catch [IO.IOException] {
        Start-Sleep -Seconds 1
    }
}
if (-not $lock) {
    throw "Timed out waiting for the git-cliff $version tool-cache lock."
}

function Test-CachedGitCliff {
    if (-not (Test-Path -LiteralPath $executable -PathType Leaf) -or -not (Test-Path -LiteralPath $metadataPath -PathType Leaf)) {
        return $false
    }

    try {
        $metadata = Get-Content -LiteralPath $metadataPath -Raw | ConvertFrom-Json
        $executableSha256 = (Get-FileHash -LiteralPath $executable -Algorithm SHA256).Hash
        $versionOutput = (& $executable --version 2>&1 | Out-String).Trim()
        return $LASTEXITCODE -eq 0 -and
            $metadata.version -eq $version -and
            $metadata.archiveSha256 -eq $archiveSha256 -and
            $metadata.executableSha256 -eq $executableSha256 -and
            $versionOutput -eq "git-cliff $version"
    }
    catch {
        return $false
    }
}

$workDirectory = Join-Path ([IO.Path]::GetTempPath()) "git-cliff-$version-$([guid]::NewGuid().ToString('N'))"
$stagingDirectory = Join-Path $ToolsDirectory ".git-cliff-$version-$([guid]::NewGuid().ToString('N'))"
try {
    if (-not (Test-CachedGitCliff)) {
        if (Test-Path -LiteralPath $installDirectory) {
            Remove-Item -LiteralPath $installDirectory -Recurse -Force
        }

        $archivePath = Join-Path $workDirectory $assetName
        $extractDirectory = Join-Path $workDirectory 'extract'
        New-Item -ItemType Directory -Path $extractDirectory -Force | Out-Null
        Invoke-WebRequest -Uri $downloadUrl -OutFile $archivePath

        $downloadedSha256 = (Get-FileHash -LiteralPath $archivePath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($downloadedSha256 -ne $archiveSha256) {
            throw "git-cliff archive SHA-256 mismatch: expected $archiveSha256, got $downloadedSha256."
        }

        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [System.IO.Compression.ZipFile]::ExtractToDirectory($archivePath, $extractDirectory)
        $sourceExecutable = Get-ChildItem -LiteralPath $extractDirectory -Filter 'git-cliff.exe' -File -Recurse | Select-Object -First 1
        if (-not $sourceExecutable) {
            throw "The official git-cliff archive did not contain git-cliff.exe."
        }

        New-Item -ItemType Directory -Path $stagingDirectory -Force | Out-Null
        Copy-Item -LiteralPath $sourceExecutable.FullName -Destination (Join-Path $stagingDirectory 'git-cliff.exe')
        $stagedExecutable = Join-Path $stagingDirectory 'git-cliff.exe'
        $executableSha256 = (Get-FileHash -LiteralPath $stagedExecutable -Algorithm SHA256).Hash
        $metadata = @{
            version = $version
            archiveSha256 = $archiveSha256
            executableSha256 = $executableSha256
        } | ConvertTo-Json
        [IO.File]::WriteAllText((Join-Path $stagingDirectory 'install.json'), $metadata, [Text.Encoding]::UTF8)

        New-Item -ItemType Directory -Path (Split-Path -Parent $installDirectory) -Force | Out-Null
        Move-Item -LiteralPath $stagingDirectory -Destination $installDirectory
    }

    $versionOutput = (& $executable --version 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $versionOutput -ne "git-cliff $version") {
        throw "Cached git-cliff verification failed: $versionOutput"
    }

    Write-Host "Using $versionOutput from $installDirectory"
    Write-Host "##vso[task.prependpath]$installDirectory"
}
finally {
    $lock.Dispose()
    if (Test-Path -LiteralPath $workDirectory) {
        Remove-Item -LiteralPath $workDirectory -Recurse -Force
    }
    if (Test-Path -LiteralPath $stagingDirectory) {
        Remove-Item -LiteralPath $stagingDirectory -Recurse -Force
    }
}
