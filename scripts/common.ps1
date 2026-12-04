# Shared helpers for Xenarch PowerShell scripts (dot-source this file).
$ErrorActionPreference = 'Stop'
$script:RepoRoot = Split-Path -Parent $PSScriptRoot
$script:ServiceRoot = Join-Path $env:ProgramFiles 'Xenarch'
$script:ServiceHome = Join-Path $env:ProgramData 'Xenarch'
$script:ServiceMarker = Join-Path $script:ServiceHome 'installed.json'
$script:ServiceAccount = 'xenarch-svc'
$script:TaskName = 'Xenarch Service'

function Write-Step([string]$msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Write-Warn([string]$msg) { Write-Host "WARNING: $msg" -ForegroundColor Yellow }
function Write-Bad([string]$msg) { Write-Host "ERROR: $msg" -ForegroundColor Red }

function Test-IsAdmin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-ServiceInstalled { Test-Path -LiteralPath $script:ServiceMarker }

function Get-XenarchHome {
    if (Test-ServiceInstalled) { return $script:ServiceHome }
    return (Join-Path $env:LOCALAPPDATA 'Xenarch')
}

function Get-WindowsInfo {
    $cv = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
    [pscustomobject]@{ Product = $cv.ProductName; Edition = $cv.EditionID; Display = $cv.DisplayVersion
                       Build = [int]$cv.CurrentBuild; UBR = [int]$cv.UBR }
}

function Assert-WindowsSupported {
    $w = Get-WindowsInfo
    Write-Host ("Windows: {0} {1} build {2}.{3}" -f $w.Product, $w.Display, $w.Build, $w.UBR)
    if ($w.Build -lt 19041) { throw "Windows 10 2004 (build 19041) or newer is required." }
    if ($w.Build -lt 22000) {
        Write-Warn "Windows 10 reached end of mainstream support on 2025-10-14. Without Extended Security Updates the host is unpatched; VM isolation does not compensate for an unpatched host."
    }
}

function ConvertTo-QuotedArg([string]$a) {
    # Windows PowerShell 5.1's Start-Process joins -ArgumentList without quoting, which breaks paths
    # containing spaces (e.g. "hosted agents"). Quote explicitly using Windows command-line rules.
    if ($a -notmatch '[\s"]' -and $a -ne '') { return $a }
    return '"' + ($a -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
}

function Invoke-ElevatedScript([string]$ScriptPath, [string[]]$ScriptArgs = @()) {
    # Runs a script in an elevated Windows PowerShell and returns its exit code.
    $all = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $ScriptPath) + $ScriptArgs
    $argLine = ($all | ForEach-Object { ConvertTo-QuotedArg $_ }) -join ' '
    $p = Start-Process powershell.exe -Verb RunAs -ArgumentList $argLine -Wait -PassThru
    return $p.ExitCode
}

function Get-UvPath {
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if ($uv) { return $uv.Source }
    return $null
}
