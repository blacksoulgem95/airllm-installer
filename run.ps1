<#
    Run a script (or any Python arguments) inside the AirLLM venv.
    Example: .\run.ps1 smoke_test.py --model Qwen/Qwen3-0.6B
#>
[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)] [string[]] $Rest
)

$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$venv = if ($env:AIRLLM_VENV) { $env:AIRLLM_VENV } else { Join-Path $dir "venv" }
$python = Join-Path $venv "Scripts\python.exe"

if (-not (Test-Path $python)) {
    throw "Venvo non trovata in $venv : esegui prima .\install.ps1"
}

& $python @Rest
exit $LASTEXITCODE
