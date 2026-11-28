<# Aggiorna AirLLM e le dipendenze nella venv. #>
[CmdletBinding()]
param(
    [string] $Python = "python",
    [Parameter(ValueFromRemainingArguments = $true)] [string[]] $Rest
)

$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
& (Join-Path $dir "install.ps1") -Python $Python -Update @Rest
exit $LASTEXITCODE
