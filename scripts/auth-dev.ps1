#requires -Version 5.1
# Run with powershell.exe -NoProfile -File .\scripts\auth-dev.ps1
param([switch]$CheckOnly, [switch]$Transfer, [switch]$Email, [switch]$Preview, [switch]$Gmail, [switch]$LegacyProof, [switch]$IssueTransfer)
$ErrorActionPreference = 'Stop'
if ($Gmail) { $Email = $true }
if (($LegacyProof -or $IssueTransfer) -and ($Email -or $Transfer -or $Preview -or ($LegacyProof -and $IssueTransfer))) {
    throw 'Use each previous-account command on its own.'
}
if ($Preview -and ($Transfer -or $Email)) {
    throw 'Preview uses only simulated sign-in and a disposable database.'
}
function Read-AuthSecret([string]$Prompt) {
    $secret = Read-Host $Prompt -AsSecureString
    try {
        return [System.Net.NetworkCredential]::new('', $secret).Password
    } finally {
        $secret.Dispose()
    }
}
Set-Location "$PSScriptRoot/.."
$env:TWERZ_ENV = 'local'
$env:TWERZ_DB_HOST = '127.0.0.1'
$env:TWERZ_DB_PORT = '55433'
$env:TWERZ_DB_NAME = 'twerz_local'
$env:TWERZ_ORIGIN = 'http://localhost:5174'
$env:TWERZ_LOCAL_IDENTITY = 'false'
$env:TWERZ_LEGACY_PROOF = $LegacyProof.IsPresent.ToString()
$env:TWERZ_PUBLIC_SIGNUP = (!$LegacyProof).ToString()
$env:TWERZ_INTEGRATIONS = 'false'

# Keep the original internal project ID so existing database volumes stay attached.
docker compose --progress quiet -p vasooliguard-auth-dev --env-file .env -f infra/compose.yaml up -d --wait db
if ($LASTEXITCODE) { throw 'Could not start the auth database.' }
Set-Location services/core
if ($Preview) {
    if ($CheckOnly) { throw 'Use -Preview on its own.' }
    npm.cmd --prefix ../../apps/web run build
    if ($LASTEXITCODE) { throw 'Could not build the preview.' }
    $env:PYTHONPATH = "$PWD/tests"
    Write-Host 'Temporary preview at http://localhost:5175/signup. Use a private window and owner@example.test.'
    & .venv/Scripts/python.exe ../../apps/web/preview_email.py
    exit $LASTEXITCODE
}
& .venv/Scripts/python.exe -m alembic current --check-heads
if ($LASTEXITCODE) { throw 'Check the auth database migrations before starting.' }
if ($CheckOnly -and !$Gmail) { exit 0 }
if ($IssueTransfer) {
    & .venv/Scripts/python.exe -m twerz.account_transfer
    exit $LASTEXITCODE
}

$env:TWERZ_ISSUER = 'https://accounts.google.com'
$env:TWERZ_MIGRATION_ENABLED = $Transfer.IsPresent.ToString()
$env:TWERZ_EMAIL_ENABLED = $Email.IsPresent.ToString()
if ($LegacyProof) {
    $env:TWERZ_ISSUER = (Read-Host 'Original Auth0 issuer including https:// and trailing slash').Trim()
    $env:TWERZ_CLIENT_ID = (Read-Host 'Original Auth0 client ID').Trim()
    $env:TWERZ_CLIENT_SECRET = Read-AuthSecret 'Original Auth0 client secret'
} elseif ($Email) {
    if ($Gmail) {
        $env:TWERZ_SMTP_HOST = 'smtp.gmail.com'
        $env:TWERZ_SMTP_PORT = '465'
        $env:TWERZ_SMTP_USERNAME = (Read-Host 'Gmail sender address').Trim()
        $env:TWERZ_SMTP_SENDER = $env:TWERZ_SMTP_USERNAME
        $env:TWERZ_SMTP_PASSWORD = (Read-AuthSecret 'Google app password for this sender (16 characters)') -replace ' ', ''
        if ($env:TWERZ_SMTP_PASSWORD.Length -ne 16) { throw 'Use the 16-character app password from Google.' }
    }
    & .venv/Scripts/python.exe -c "from twerz.email_login import Sender; Sender()"
    if ($LASTEXITCODE) { throw 'Configure approved TWERZ_SMTP settings before enabling email.' }
    if ($Gmail) {
        & .venv/Scripts/python.exe -m twerz.check_sender
        if ($LASTEXITCODE) { throw 'Sender check failed. The existing API has not been changed.' }
        if ($CheckOnly) { exit 0 }
    }
    Write-Host 'Sender configuration loaded. Delivery has not been tested.'
} else {
    Write-Host 'Google only. Use -Preview to try email locally, or -Email with approved SMTP settings.'
}
if (!$LegacyProof) {
    $env:TWERZ_CLIENT_ID = (Read-Host 'Google Web application Client ID').Trim()
    if ($env:TWERZ_CLIENT_ID -notmatch '^[a-zA-Z0-9_-]+\.apps\.googleusercontent\.com$') {
        throw 'Use the Google Cloud Web application Client ID.'
    }
    $env:TWERZ_CLIENT_SECRET = Read-AuthSecret 'Google Web application Client Secret'
}
$env:TWERZ_FACTOR_KEY = Read-AuthSecret 'Saved factor encryption key'
if (!$env:TWERZ_CLIENT_ID -or !$env:TWERZ_CLIENT_SECRET -or !$env:TWERZ_FACTOR_KEY) {
    throw 'All three application settings are required.'
}
& .venv/Scripts/python.exe -c "from twerz.config import Settings; Settings()"
if ($LASTEXITCODE) { throw 'Check the application settings before switching APIs.' }
while ([System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains 8001) {
    Write-Host 'Port 8001 is busy. Finish any legacy account transfers first. Keep Vite on 5174 running.'
    [void](Read-Host 'Stop the old API with Ctrl+C in its own terminal, then press Enter here to retry')
}
Write-Host "Starting API for http://localhost:5174/login (email codes: $env:TWERZ_EMAIL_ENABLED)"
& .venv/Scripts/python.exe -m uvicorn twerz.api:create_app --factory --host 127.0.0.1 --port 8001 --no-access-log
