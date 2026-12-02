param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Args
)

$ErrorActionPreference = 'Stop'

if (-not (Get-Command cz -ErrorAction SilentlyContinue)) {
    throw "Commitizen CLI 'cz' was not found on PATH. Install it with uv tool install commitizen."
}

& cz @Args
exit $LASTEXITCODE
