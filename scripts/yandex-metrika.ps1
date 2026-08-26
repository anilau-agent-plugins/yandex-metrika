param([Parameter(ValueFromRemainingArguments = $true)][string[]]$PythonArgs)
$ErrorActionPreference = 'Stop'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$scriptPath = Join-Path $PSScriptRoot 'yandex_metrika.py'
$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) { $python = Get-Command python3 -ErrorAction SilentlyContinue }
if (-not $python) { throw 'Python 3.10-3.13 is required. Ask the agent to run runtime install-guide.' }
& $python.Source -B $scriptPath @PythonArgs
exit $LASTEXITCODE
