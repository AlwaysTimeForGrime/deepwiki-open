$ErrorActionPreference = 'Stop'
$repositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $repositoryRoot 'bench\.venv\Scripts\python.exe'
$script = Join-Path $PSScriptRoot 'ado_pr.py'

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Bench virtual environment is missing. Create bench/.venv before running the ADO PR helper.'
}

& $python $script @args
exit $LASTEXITCODE
