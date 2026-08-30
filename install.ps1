#Requires -Version 5.1
<#
  Installer for meraki-fw-manager (Windows). Run in PowerShell:
    irm https://raw.githubusercontent.com/rtravellin/meraki-fw-manager/main/install.ps1 | iex

  Downloads the latest release zip and installs it to the target directory.
  Re-running upgrades in place; the data\ directory (snapshots, captures) is
  never touched.

  Environment overrides:
    MFM_INSTALL_DIR  Install directory (default: ~\meraki-fw-manager).
    MFM_REPO         owner/name of the source repo (default below).
    GITHUB_TOKEN     Optional GitHub token, only to lift API rate limits.
#>
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = `
    [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$repo = if ($env:MFM_REPO) { $env:MFM_REPO } else { 'rtravellin/meraki-fw-manager' }
$dest = if ($env:MFM_INSTALL_DIR) { $env:MFM_INSTALL_DIR } else { Join-Path $HOME 'meraki-fw-manager' }

$headers = @{ 'User-Agent' = 'meraki-fw-manager-installer' }
if ($env:GITHUB_TOKEN) { $headers['Authorization'] = "Bearer $($env:GITHUB_TOKEN)" }

try {
    $release = Invoke-RestMethod "https://api.github.com/repos/$repo/releases/latest" -Headers $headers
} catch {
    throw "Could not reach the latest release of $repo. Check your connection and try again."
}
$asset = $release.assets | Where-Object { $_.name -like '*.zip' } | Select-Object -First 1
if (-not $asset) { throw "Release $($release.tag_name) has no zip asset." }
Write-Host "Latest release: $($release.tag_name) ($($asset.name))"

$tmp = Join-Path ([IO.Path]::GetTempPath()) "mfm-install-$PID"
New-Item -ItemType Directory -Path $tmp -Force | Out-Null
try {
    $zip = Join-Path $tmp $asset.name
    $dl = $headers.Clone()
    $dl['Accept'] = 'application/octet-stream'
    Invoke-WebRequest "https://api.github.com/repos/$repo/releases/assets/$($asset.id)" `
        -Headers $dl -OutFile $zip -UseBasicParsing
    Expand-Archive -Path $zip -DestinationPath $tmp -Force

    $src = Join-Path $tmp 'meraki-fw-manager'
    if (-not (Test-Path $src)) { throw "Unexpected zip layout in $($asset.name)." }
    if (-not (Test-Path $dest)) { New-Item -ItemType Directory -Path $dest -Force | Out-Null }
    Get-ChildItem $src | ForEach-Object {
        Copy-Item $_.FullName -Destination $dest -Recurse -Force
        Write-Host "  $($_.Name)"
    }
} finally {
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Host "Installed $($release.tag_name) to $dest" -ForegroundColor Green

$python = Get-Command python3, python -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $python) {
    Write-Host ""
    Write-Host "Python 3 was not found on PATH." -ForegroundColor Yellow
    Write-Host "Install it first: Microsoft Store 'Python 3.12' or winget install Python.Python.3.12"
}
Write-Host ""
Write-Host "Next steps:"
Write-Host "  1. Get your Meraki API key: Dashboard > your profile > API access."
Write-Host "  2. Run $(Join-Path $dest 'run.ps1') - it asks for the key and opens the browser."
Write-Host "  3. See $(Join-Path $dest 'QUICKSTART.md') for the first pre/post capture."
