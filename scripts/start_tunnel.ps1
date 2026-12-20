<#
.SYNOPSIS
    Manually expose ONLY the LocalMind FastAPI server (never Ollama!) over HTTPS.

.DESCRIPTION
    Run this script only when you intentionally want to expose your running
    LocalMind gateway on 127.0.0.1:<Port> via Cloudflare Tunnel or ngrok.
    Port 11434 (Ollama) is explicitly forbidden and never tunneled.

.EXAMPLE
    .\scripts\start_tunnel.ps1 -Provider cloudflared -Port 8000
    .\scripts\start_tunnel.ps1 -Provider ngrok -Port 8000
#>

param(
    [ValidateSet("cloudflared", "ngrok")]
    [string]$Provider = "cloudflared",

    [ValidateRange(1, 65535)]
    [int]$Port = 8000
)

if ($Port -eq 11434) {
    Write-Error "Refusing to expose port 11434 (Ollama). Tunnel only the LocalMind FastAPI port (default 8000)."
    exit 1
}

$target = "http://127.0.0.1:$Port"
Write-Host "Starting manual $Provider tunnel to LocalMind at $target"
Write-Host "Ensure LOCALMIND_ADMIN_API_KEY_HASH (or LOCALMIND_ADMIN_API_KEY) is configured first."
Write-Host "Press Ctrl+C to close the tunnel immediately."

if ($Provider -eq "cloudflared") {
    if (-not (Get-Command cloudflared -ErrorAction SilentlyContinue)) {
        Write-Error "cloudflared is not installed. See docs/network_setup.md for installation steps."
        exit 1
    }
    cloudflared tunnel --url $target
} else {
    if (-not (Get-Command ngrok -ErrorAction SilentlyContinue)) {
        Write-Error "ngrok is not installed. See docs/network_setup.md for installation steps."
        exit 1
    }
    ngrok http $target
}
