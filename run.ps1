# Meraki FW Manager launcher (Windows)
# Usage: right-click > Run with PowerShell, or from a terminal: .\run.ps1
# Set your API key once per session, or store it in your user environment:
#   [Environment]::SetEnvironmentVariable("MERAKI_API_KEY", "<key>", "User")

if (-not $env:MERAKI_API_KEY) {
    $env:MERAKI_API_KEY = Read-Host "Paste your Meraki API key (input is not stored)"
}
if (-not $env:MERAKI_API_KEY) {
    Write-Host "No key provided - exiting." -ForegroundColor Yellow
    exit 1
}

Set-Location -Path $PSScriptRoot
Start-Process "http://127.0.0.1:8474/"
python server.py
