<#
.SYNOPSIS
  Runs one original Qwen Code CLI session for a Xenarch agent inside a Windows Terminal pane.

.DESCRIPTION
  Invoked by the Xenarch launcher. Reads a one-time launch ticket (user-only ACL), deletes it
  immediately, and starts `qwen` with the local proxy endpoint and a scoped, revocable agent
  token. The token lives only in this process' environment (never on a command line, never in a
  persistent environment variable). Upstream provider keys are never present here.
#>
param([Parameter(Mandatory = $true)][string]$Ticket)

$ErrorActionPreference = 'Stop'
$t = Get-Content -LiteralPath $Ticket -Raw -Encoding UTF8 | ConvertFrom-Json
Remove-Item -LiteralPath $Ticket -Force

$status = $t.status_file
function Write-Status([string]$state, $exitCode = $null) {
    $o = [ordered]@{ agent_id = $t.agent_id; state = $state; pid = $PID; started_at = $script:started
                     ended_at = $(if ($state -ne 'running') { [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() } else { $null })
                     exit_code = $exitCode }
    ($o | ConvertTo-Json -Compress) | Set-Content -LiteralPath $status -Encoding UTF8
}
$script:started = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
$host.UI.RawUI.WindowTitle = "$($t.name) [$($t.role)]"
Write-Status 'running'

$mcpFile = $null
$code = 1
try {
    $qwenArgs = @('--auth-type', 'openai', '--model', $t.model, '--approval-mode', $t.approval_mode)
    if ($t.resume) { $qwenArgs += @('--resume', $t.session_id) } else { $qwenArgs += @('--session-id', $t.session_id) }
    if ($t.instructions) { $qwenArgs += @('--append-system-prompt', [string]$t.instructions) }

    if ($t.runtime -eq 'guest') {
        # Guest runtime: the real CLI runs inside the agent VM; this pane is only an SSH TTY.
        # The guest token is a separate, revocable token for the guest proxy listener.
        $ssh = (Get-Command ssh.exe -ErrorAction Stop).Source
        $remote = "cd ~/workspaces/$($t.agent_id) 2>/dev/null || mkdir -p ~/workspaces/$($t.agent_id) && cd ~/workspaces/$($t.agent_id); exec qwen " +
                  (($qwenArgs | ForEach-Object { "'" + ($_ -replace "'", "'\''") + "'" }) -join ' ')
        # Dedicated key created by build-golden-image.ps1; falls back to the default identities.
        $idArgs = @()
        $guestKey = Join-Path $env:USERPROFILE '.ssh\xenarch_guest'
        if (Test-Path $guestKey) { $idArgs = @('-i', $guestKey, '-o', 'IdentitiesOnly=yes') }
        & $ssh -t @idArgs -o "UserKnownHostsFile=$($t.guest_known_hosts)" -o StrictHostKeyChecking=yes `
            -o "SetEnv=OPENAI_BASE_URL=$($t.base_url) OPENAI_MODEL=$($t.model) OPENAI_API_KEY=$($t.token)" `
            $t.guest_ssh_target $remote
        $code = $LASTEXITCODE
    }
    else {
        $qwen = (Get-Command qwen -ErrorAction Stop).Source
        $servers = @($t.mcp_config.mcpServers.PSObject.Properties.Name)
        # Not next to the status files: the launcher reports every JSON file in that folder as a session.
        $mcpDir = Join-Path (Split-Path (Split-Path $status -Parent) -Parent) 'mcp'
        New-Item -ItemType Directory -Force -Path $mcpDir | Out-Null
        $mcpFile = Join-Path $mcpDir "mcp-$($t.agent_id).json"
        ($t.mcp_config | ConvertTo-Json -Depth 8) | Set-Content -LiteralPath $mcpFile -Encoding UTF8
        $qwenArgs += @('--mcp-config', $mcpFile)
        # Restrict MCP servers to the agent's allow-list (also hides servers from the user's global qwen settings).
        $qwenArgs += @('--allowed-mcp-server-names')
        if ($servers.Count -gt 0) { $qwenArgs += $servers } else { $qwenArgs += 'xenarch-none' }

        $env:OPENAI_BASE_URL = $t.base_url
        $env:OPENAI_MODEL = $t.model
        $env:OPENAI_API_KEY = $t.token
        Set-Location -LiteralPath $t.workdir
        Write-Host "Xenarch agent '$($t.name)'  role=$($t.role)  model=$($t.model)  workdir=$($t.workdir)" -ForegroundColor DarkCyan
        & $qwen @qwenArgs
        $code = $LASTEXITCODE
    }
}
catch {
    Write-Host "Xenarch: session failed: $($_.Exception.Message)" -ForegroundColor Red
}
finally {
    Remove-Item Env:OPENAI_API_KEY -ErrorAction SilentlyContinue
    if ($mcpFile) { Remove-Item -LiteralPath $mcpFile -Force -ErrorAction SilentlyContinue }
    Write-Status 'stopped' $code
}
Write-Host "`nSession ended (exit $code). Press Enter to close this pane." -ForegroundColor DarkGray
[void][Console]::ReadLine()
