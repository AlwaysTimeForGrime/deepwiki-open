param(
    [string]$OutputPath = (Join-Path (Split-Path -Parent $PSScriptRoot) 'docs/CHANGELOG.myst.md'),
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Args
)

$ErrorActionPreference = 'Stop'

if (-not (Get-Command git-cliff -ErrorAction SilentlyContinue)) {
    throw "git-cliff CLI was not found on PATH. Install git-cliff before generating the changelog."
}

$repoRoot = Split-Path -Parent $PSScriptRoot
$configPath = Join-Path $repoRoot 'cliff.toml'

& git-cliff --config $configPath --output $OutputPath @Args
exit $LASTEXITCODE
