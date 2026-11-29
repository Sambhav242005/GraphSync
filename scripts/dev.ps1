#Requires -Version 7.2
param(
    [switch]$Fixtures,
    [ValidateRange(1024, 65535)][int]$WebPort = 3000,
    [ValidateRange(1024, 65535)][int]$ApiPort = 8000
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$backendPath = Join-Path $root 'backend'
$frontendPath = Join-Path $root 'frontend'
$python = Join-Path $backendPath '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw 'Install the backend dependencies with uv sync --locked --project backend.'
}
if (-not (Test-Path -LiteralPath (Join-Path $frontendPath 'node_modules/next'))) {
    throw 'Install the frontend dependencies with npm.cmd ci --prefix frontend.'
}
if ($WebPort -eq $ApiPort) { throw 'The frontend and API need different ports.' }

$settings = @{
    GRAPHSYNC_API_TOKEN = if ($env:GRAPHSYNC_API_TOKEN) {
        $env:GRAPHSYNC_API_TOKEN
    } else {
        [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
    }
    GRAPHSYNC_API_PORT = "$ApiPort"
    GRAPHSYNC_FIXTURES = if ($Fixtures) { '1' } else { '0' }
    NEXT_TELEMETRY_DISABLED = '1'
}
$previous = @{}
$api = $null
try {
    foreach ($key in $settings.Keys) {
        $previous[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
        [Environment]::SetEnvironmentVariable($key, $settings[$key], 'Process')
    }
    $api = Start-Process -FilePath $python -ArgumentList @(
        '-B', '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', "$ApiPort"
    ) -WorkingDirectory $backendPath -WindowStyle Hidden -PassThru
    $deadline = [DateTime]::UtcNow.AddSeconds(15)
    $healthy = $false
    while ([DateTime]::UtcNow -lt $deadline -and -not $api.HasExited) {
        try {
            $response = Invoke-RestMethod "http://127.0.0.1:$ApiPort/api/v1/health" -TimeoutSec 1
            if ($response.status -eq 'ok' -and $response.api_version -eq 'v1') {
                $healthy = $true
                break
            }
        } catch {
            # The server may still be initializing SQLite.
        }
        Start-Sleep -Milliseconds 250
    }
    if (-not $healthy -or $api.HasExited) { throw "The GraphSync API did not start on port $ApiPort." }

    Push-Location -LiteralPath $frontendPath
    try {
        npm.cmd run dev -- --port $WebPort
        if ($LASTEXITCODE -ne 0) { throw "Next.js exited with code $LASTEXITCODE." }
    } finally {
        Pop-Location
    }
} finally {
    if ($api -and -not $api.HasExited) { $api.Kill($true) }
    foreach ($key in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($key, $previous[$key], 'Process')
    }
}
