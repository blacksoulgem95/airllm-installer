<#
    Install / update / check AirLLM on Windows using a dedicated venv.
    Examples:
      .\install.ps1
      .\install.ps1 -Update
      .\install.ps1 -Version 4.0.1 -Torch cu128 -Extras bitsandbytes
      .\install.ps1 -Schedule
#>
[CmdletBinding()]
param(
    [string] $Python = "python",
    [string] $Version = "",
    [string] $Venv = "",
    [string] $Torch = "",
    [string] $Extras = "",
    [switch] $Force,
    [switch] $Update,
    [switch] $Check,
    [switch] $Status,
    [switch] $Verify,
    [switch] $Schedule,
    [switch] $Unschedule,
    [switch] $Yes,
    [Parameter(ValueFromRemainingArguments = $true)] [string[]] $Rest
)

$ErrorActionPreference = "Stop"
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$core = Join-Path $dir "airllm_installer.py"
$taskName = "AirLLM Auto Update"

function Get-PythonLauncher {
    if (Get-Command $Python -ErrorAction SilentlyContinue) { return @($Python) }
    if (Get-Command "py" -ErrorAction SilentlyContinue) { return @("py", "-3") }
    throw "Python non trovato. Installa Python 3.10+ da https://www.python.org/downloads/ (spunta 'Add Python to PATH')."
}

if ($Schedule -or $Unschedule) {
    if (-not (Get-Command "Register-ScheduledTask" -ErrorAction SilentlyContinue)) {
        throw "Register-ScheduledTask non disponibile: esegui da PowerShell con privilegi di amministratore."
    }
    $existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($existing) { Unregister-ScheduledTask -TaskName $taskName -Confirm:$false }

    if ($Unschedule) {
        Write-Host "Scheduled task rimosso: $taskName"
        exit 0
    }

    $updateScript = Join-Path $dir "update.ps1"
    $action = New-ScheduledTaskAction -Execute "powershell.exe" `
        -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$updateScript`""
    $trigger = New-ScheduledTaskTrigger -Daily -At "04:00"
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1)
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
        -Settings $settings -Description "Controllo e aggiornamento giornaliero di AirLLM" -Force | Out-Null
    Write-Host "Scheduled task attivo: $taskName (ogni giorno alle 04:00)"
    exit 0
}

$launcher = Get-PythonLauncher
$command = "install"
if ($Update) { $command = "update" }
if ($Check) { $command = "check" }
if ($Status) { $command = "status" }
if ($Verify) { $command = "verify" }

$coreArgs = @($command)
if ($Version) { $coreArgs += @("--version", $Version) }
if ($Venv) { $coreArgs += @("--venv", $Venv) }
if ($Torch) { $coreArgs += @("--torch", $Torch) }
if ($Extras) { $coreArgs += @("--extras", $Extras) }
if ($Force) { $coreArgs += "--force" }
if ($Yes) { $coreArgs += "--yes" }
if ($Rest) { $coreArgs += $Rest }

& $launcher[0] @($launcher[1..($launcher.Count - 1)]) $core @coreArgs
exit $LASTEXITCODE
