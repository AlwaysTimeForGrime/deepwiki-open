param(
    [Parameter(Mandatory)]
    [string]$OutputPath,
    [string]$RepositoryRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$TempDirectory = $env:AGENT_TEMPDIRECTORY
)

$ErrorActionPreference = 'Stop'

if ([string]::IsNullOrWhiteSpace($TempDirectory)) {
    $TempDirectory = [IO.Path]::GetTempPath()
}

$RepositoryRoot = [IO.Path]::GetFullPath($RepositoryRoot)
$OutputPath = [IO.Path]::GetFullPath($OutputPath)
$outputDirectory = Split-Path -Parent $OutputPath
New-Item -ItemType Directory -Path $outputDirectory -Force | Out-Null

$cliffScript = Join-Path $RepositoryRoot 'scripts/cliff.ps1'
$powerShell = Join-Path $PSHOME 'pwsh.exe'
& $powerShell -NoLogo -NoProfile -NonInteractive -File $cliffScript -OutputPath $OutputPath
if ($LASTEXITCODE -ne 0) {
    throw "git-cliff failed with exit code $LASTEXITCODE."
}
if (-not (Test-Path -LiteralPath $OutputPath -PathType Leaf)) {
    throw "git-cliff did not create the expected output: $OutputPath"
}

$content = Get-Content -LiteralPath $OutputPath -Raw
if (-not $content.StartsWith('# Changelog')) {
    throw 'Generated changelog is missing the expected # Changelog header.'
}
if ($content.Contains('https://github.com///')) {
    throw 'Generated changelog contains a malformed GitHub link.'
}

$mystCli = Join-Path $RepositoryRoot 'node_modules/.bin/myst.cmd'
if (-not (Test-Path -LiteralPath $mystCli -PathType Leaf)) {
    throw "MyST CLI not found at $mystCli; run npm ci before validating the generated changelog."
}

$validationDirectory = Join-Path $TempDirectory "git-cliff-myst-$([guid]::NewGuid().ToString('N'))"
try {
    New-Item -ItemType Directory -Path $validationDirectory -Force | Out-Null
    Copy-Item -LiteralPath $OutputPath -Destination (Join-Path $validationDirectory 'CHANGELOG.myst.md')
    $mystConfiguration = @'
version: 1
project:
  title: Generated changelog validation
site:
  template: book-theme
'@
    Set-Content -LiteralPath (Join-Path $validationDirectory 'myst.yml') -Value $mystConfiguration -Encoding utf8

    Push-Location $validationDirectory
    try {
        # No --check-links: the changelog is generated from commit messages, so a
        # URL quoted in a commit body would make CI depend on a third party's
        # availability (repowise.dev answered 402 and blocked a release).
        & $mystCli build --html --strict
        if ($LASTEXITCODE -ne 0) {
            throw "MyST validation of the generated changelog failed with exit code $LASTEXITCODE."
        }
    }
    finally {
        Pop-Location
    }
}
finally {
    if (Test-Path -LiteralPath $validationDirectory) {
        Remove-Item -LiteralPath $validationDirectory -Recurse -Force
    }
}
