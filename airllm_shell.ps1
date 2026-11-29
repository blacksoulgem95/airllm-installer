<#
    `airllm` alias target on Windows: a dedicated shell with the venv active.
      .\airllm_shell.ps1              -> interactive (airllm) shell
      .\airllm_shell.ps1 tui          -> management TUI
      .\airllm_shell.ps1 python -V    -> run a command inside the venv
#>
[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)] [string[]] $Rest
)

$ErrorActionPreference = "Stop"
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$venv = if ($env:AIRLLM_VENV) { $env:AIRLLM_VENV } else { Join-Path $dir "venv" }
$activate = Join-Path $venv "Scripts\Activate.ps1"

if (-not (Test-Path $activate)) {
    throw "Venvo non trovata in $venv. Esegui prima .\install.ps1"
}

. $activate
$env:AIRLLM_HOME = $dir

if ($Rest.Count -gt 0) {
    $remaining = @()
    if ($Rest.Count -gt 1) { $remaining = $Rest[1..($Rest.Count - 1)] }
    $coreCommands = @("serve", "models", "install", "update", "check", "status",
                      "verify", "smoketest", "smoke", "test", "doctor", "schedule", "uninstall")
    if ($Rest[0] -eq "tui") {
        & python (Join-Path $dir "airllm_tui.py") @remaining
        exit $LASTEXITCODE
    }
    if ($Rest[0] -eq "chat") {
        & python (Join-Path $dir "airllm_tui.py") --tab chat @remaining
        exit $LASTEXITCODE
    }
    if ($coreCommands -contains $Rest[0]) {
        & python (Join-Path $dir "airllm_installer.py") @Rest
        exit $LASTEXITCODE
    }
    $command = $Rest[0]
    & $command @remaining
    exit $LASTEXITCODE
}

$commandText = @"
. '$activate'
function prompt { "(airllm) " + (Get-Location).Path + "> " }
Write-Host "AirLLM shell ready (python: $((Get-Command python).Source))"
"@

& powershell -NoLogo -NoExit -Command $commandText
