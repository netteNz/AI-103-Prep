<#
.SYNOPSIS
  Share the local TradeView backend with your own tailnet, so you can open it on another device.

.DESCRIPTION
  TradeView stays bound to 127.0.0.1. Tailscale forwards an HTTPS port on this PC to it.
  TradeView runs with AUTH_DISABLED=1 for the labs, so anyone your tailnet's access rules let
  reach this PC can open it without signing in. It is never put on the public internet.
  The share survives a reboot. Run "stop" when you are done.

.EXAMPLE
  .\week2\scripts\share-tradeview.ps1 start
  .\week2\scripts\share-tradeview.ps1 status
  .\week2\scripts\share-tradeview.ps1 stop
#>
param(
    [ValidateSet('start', 'stop', 'status')] [string] $Action = 'status',
    [ValidateRange(1, 65535)] [int] $Port = 5000,
    [ValidateRange(1, 65535)] [int] $HttpsPort = 8444
)
$ErrorActionPreference = 'Stop'
$target = "http://127.0.0.1:$Port"

function Stop-WithMessage([string] $Message) {
    Write-Host $Message -ForegroundColor Red
    exit 1
}

function Get-TailnetState { tailscale status --json | ConvertFrom-Json }

# What this PC's HTTPS port forwards to now: a URL, 'other' for anything else, or $null if unused.
function Get-ShareTarget {
    $config = tailscale serve status --json | ConvertFrom-Json
    if (-not $config.TCP."$HttpsPort") { return $null }
    $site = $config.Web.PSObject.Properties | Where-Object Name -Like "*:$HttpsPort" | Select-Object -First 1
    $routes = @($site.Value.Handlers.PSObject.Properties)
    if ($routes.Count -eq 1 -and $routes[0].Name -eq '/' -and $routes[0].Value.Proxy) { return $routes[0].Value.Proxy }
    return 'other'
}

function Test-TradeView([string] $BaseUrl) {
    try { (Invoke-WebRequest "$BaseUrl/api/presets" -TimeoutSec 30 -UseBasicParsing).StatusCode -eq 200 }
    catch { $false }
}

function Connect-Tailnet {
    if ((Get-TailnetState).BackendState -eq 'Running') { return }
    # On Windows the service normally waits for the tray app before it connects.
    $app = Join-Path (Split-Path (Get-Command tailscale).Source) 'tailscale-ipn.exe'
    if (-not (Get-Process tailscale-ipn -ErrorAction SilentlyContinue) -and (Test-Path $app)) {
        Write-Host 'Tailscale is not connected. Opening its app...'
        Start-Process $app
    }
    foreach ($i in 1..30) {
        if ((Get-TailnetState).BackendState -eq 'Running') { return }
        Start-Sleep -Seconds 1
    }
    Stop-WithMessage "Tailscale is still '$((Get-TailnetState).BackendState)'. Connect from its tray icon, then run this again."
}

if (-not (Get-Command tailscale -ErrorAction SilentlyContinue)) { Stop-WithMessage 'The tailscale command was not found.' }

switch ($Action) {
    'start' {
        if (-not (Test-TradeView $target)) {
            Stop-WithMessage "TradeView is not answering at $target. Start it first (see Quick Start in week2/HANDOFF.md)."
        }
        Connect-Tailnet
        $current = Get-ShareTarget
        if ($current -and $current -ne $target) {
            Stop-WithMessage "HTTPS port $HttpsPort is already used by another Tailscale share ($current). Pick another with -HttpsPort."
        }
        $state = Get-TailnetState
        # Without this check, 'tailscale serve' can sit waiting for HTTPS to be enabled in a browser.
        if (-not $state.CertDomains) {
            Stop-WithMessage 'HTTPS is off for your tailnet. Turn it on at https://login.tailscale.com/admin/dns, then run this again.'
        }
        if (-not $current) {
            tailscale serve --bg "--https=$HttpsPort" $target | Out-Null
            if ($LASTEXITCODE -ne 0) { Stop-WithMessage 'tailscale serve failed.' }
        }
        if ((Get-ShareTarget) -ne $target) { Stop-WithMessage 'The share was not created. Check: tailscale serve status' }

        $url = "https://$($state.Self.DNSName.TrimEnd('.')):$HttpsPort"
        Write-Host "Sharing TradeView on your tailnet: $url" -ForegroundColor Green
        if (Test-TradeView $url) { Write-Host 'Checked: it answers at that address.' }
        else { Write-Host 'It did not answer yet. The first certificate can take a minute; try the address again.' -ForegroundColor Yellow }
        Write-Host 'No sign-in is required. Run this script with "stop" when you are done.' -ForegroundColor Yellow
    }
    'stop' {
        $current = Get-ShareTarget
        if (-not $current) { Write-Host 'TradeView is not being shared.'; break }
        if ($current -ne $target) { Stop-WithMessage "HTTPS port $HttpsPort belongs to another share ($current). Left alone." }
        tailscale serve "--https=$HttpsPort" off | Out-Null
        if (Get-ShareTarget) { Stop-WithMessage 'The share is still on. Check: tailscale serve status' }
        Write-Host 'Stopped sharing. TradeView itself is still running on this PC.' -ForegroundColor Green
    }
    'status' {
        Write-Host "Tailscale: $((Get-TailnetState).BackendState)"
        Write-Host "TradeView at ${target}: $(if (Test-TradeView $target) { 'answering' } else { 'not answering' })"
        $current = Get-ShareTarget
        Write-Host "HTTPS port ${HttpsPort}: $(if ($current) { "forwards to $current" } else { 'not shared' })"
    }
}
