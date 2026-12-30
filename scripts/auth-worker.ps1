# Companion to auth-dev.ps1. No login or email credentials are needed.
param([switch]$Health)
$ErrorActionPreference = 'Stop'
Push-Location (Join-Path $PSScriptRoot '../services/core')
try {
    $env:TWERZ_ENV = 'local'
    $env:TWERZ_DB_HOST = '127.0.0.1'
    $env:TWERZ_DB_PORT = '55433'
    $env:TWERZ_DB_NAME = 'twerz_local'
    if ($env:TWERZ_BUCKET) { throw 'Use the local database storage settings for this demo.' }
    if ($Health) {
        & .venv/Scripts/python.exe -m twerz.worker --health
    } else {
        & .venv/Scripts/python.exe -m twerz.worker
    }
    if ($LASTEXITCODE) { throw 'Check the local worker and database on port 55433.' }
} finally {
    Pop-Location
}
