<#
.SYNOPSIS
  Updates Xenarch from the configured Git remote (fast-forward only), rebuilds, and refreshes the
  installed service copy (Administrator prompt) if the service is installed.
#>
param([switch]$Yes)
. "$PSScriptRoot\scripts\common.ps1"
Push-Location $RepoRoot
try {
    $dirty = (& git status --porcelain --untracked-files=no)
    if ($dirty) { throw "Local changes present. Commit or stash them first; update.ps1 never overwrites your changes." }
    Write-Step "git pull --ff-only"
    & git pull --ff-only
    if ($LASTEXITCODE -ne 0) { throw "fast-forward update not possible" }
    & (Get-UvPath) sync --python 3.12 --extra analysis
    Push-Location frontend; try { & npm ci --no-audit --no-fund; & npm run build } finally { Pop-Location }
    if (-not (Get-Command qwen -ErrorAction SilentlyContinue)) { Write-Warn "qwen missing" }
    elseif ($Yes -or (Read-Host "Update Qwen Code CLI too? [y/N]") -match '^(y|j)') { & npm install -g '@qwen-code/qwen-code@latest' }
    if (Test-ServiceInstalled) {
        Write-Step "Refreshing installed service (Administrator prompt)"
        $a = @('-InteractiveUser', "$env:USERDOMAIN\$env:USERNAME", '-Update')
        $marker = Get-Content $ServiceMarker -Raw | ConvertFrom-Json
        if ($marker.hyperv) { $a += '-EnableHyperV' }
        $code = Invoke-ElevatedScript (Join-Path $RepoRoot 'scripts\install-service.ps1') $a
        if ($code -ne 0) { throw "service refresh failed (exit $code). Log: $env:ProgramData\Xenarch-install.log" }
    }
} finally { Pop-Location }
Write-Step "Updated."
