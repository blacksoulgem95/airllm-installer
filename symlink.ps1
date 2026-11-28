<#
    Create a global `airllm-installer` command on Windows (a small .cmd shim).
    Examples:
      .\symlink.ps1
      .\symlink.ps1 -BinDir "C:\Tools\bin"
      .\symlink.ps1 -Remove
#>
[CmdletBinding()]
param(
    [string] $BinDir = "",
    [string] $Name = "airllm-installer",
    [string] $ShellName = "airllm",
    [switch] $NoShell,
    [switch] $Remove,
    [switch] $NoPathUpdate
)

$ErrorActionPreference = "Stop"
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$core = Join-Path $dir "airllm_installer.py"

if (-not $BinDir) {
    $BinDir = Join-Path $env:LOCALAPPDATA "Programs\airllm-installer\bin"
}

New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
$shim = Join-Path $BinDir "$Name.cmd"
$shellShim = Join-Path $BinDir "$ShellName.cmd"

if ($Remove) {
    foreach ($candidate in @($shim, $shellShim)) {
        if (Test-Path $candidate) {
            Remove-Item $candidate -Force
            Write-Host "Removed: $candidate"
        } else {
            Write-Host "Nothing to remove: $candidate"
        }
    }
    exit 0
}

if (-not (Test-Path $core)) {
    throw "Core non trovato: $core"
}

# Find a Python launcher: prefer python.exe, fall back to the `py -3` launcher.
$pythonCommand = Get-Command "python" -ErrorAction SilentlyContinue
if ($pythonCommand) {
    $invoke = '"' + $pythonCommand.Source + '" "' + $core + '" %*'
} elseif (Get-Command "py" -ErrorAction SilentlyContinue) {
    $invoke = 'py -3 "' + $core + '" %*'
} else {
    throw "Python non trovato. Installa Python 3.10+ da https://www.python.org/downloads/"
}

Set-Content -Path $shim -Value "@echo off`r`n$invoke" -Encoding ASCII
Write-Host "Created: $shim"
Write-Host "  -> $invoke"

if (-not $NoShell) {
    $shellScript = Join-Path $dir "airllm_shell.ps1"
    if (-not (Test-Path $shellScript)) {
        throw "Shell script non trovato: $shellScript"
    }
    $shellInvoke = 'powershell -NoProfile -ExecutionPolicy Bypass -File "' + $shellScript + '" %*'
    Set-Content -Path $shellShim -Value "@echo off`r`n$shellInvoke" -Encoding ASCII
    Write-Host "Created: $shellShim"
    Write-Host "  -> dedicated venv shell + TUI"
}

if (-not $NoPathUpdate) {
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not $userPath) { $userPath = "" }
    if ($userPath -notlike "*$BinDir*") {
        [Environment]::SetEnvironmentVariable("Path", "$userPath;$BinDir", "User")
        Write-Host "Added $BinDir to the user PATH (new shells will see it)."
    } else {
        Write-Host "Directory already in the user PATH."
    }
    if ($env:PATH -notlike "*$BinDir*") {
        $env:PATH += ";$BinDir"
    }
}

Write-Host "Try: $Name help  |  $ShellName tui  |  $ShellName (interactive shell)"
