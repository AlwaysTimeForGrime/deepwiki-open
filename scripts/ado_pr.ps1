$ErrorActionPreference = 'Stop'
$repositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $repositoryRoot 'api\.venv\Scripts\python.exe'
$script = Join-Path $PSScriptRoot 'ado_pr.py'

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'API virtual environment is missing. Create api/.venv before running the ADO PR helper.'
}

& $python $script @args
exit $LASTEXITCODE
