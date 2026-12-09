param(
    [switch]$OneCatalog
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$report = if ($OneCatalog) { 'k6-one-catalog.html' } else { 'k6-two-catalogs.html' }
$restoreCatalog = $false

Push-Location $projectRoot

try {
    $running = @(docker compose ps --status running --services)
    if ($LASTEXITCODE -ne 0) { throw 'Cannot read Docker Compose status' }

    foreach ($service in 'catalog-1', 'catalog-2') {
        if ($running -notcontains $service) {
            throw "$service is not running. Start the stack with docker compose up -d"
        }
    }

    if ($OneCatalog) {
        $restoreCatalog = $true
        docker compose stop catalog-1
        if ($LASTEXITCODE -ne 0) { throw 'Cannot stop catalog-1' }
    }

    docker compose ps -a catalog-1 catalog-2
    if ($LASTEXITCODE -ne 0) { throw 'Cannot read Catalog status' }

    docker run --rm `
        -v "${PSScriptRoot}:/tests" `
        -e K6_WEB_DASHBOARD=true `
        -e "K6_WEB_DASHBOARD_EXPORT=/tests/$report" `
        grafana/k6 run /tests/load.js

    if ($LASTEXITCODE -ne 0) { throw 'k6 run failed' }

    Write-Host "Report: tests/$report"
}
finally {
    try {
        if ($restoreCatalog) {
            docker compose start catalog-1
            if ($LASTEXITCODE -ne 0) { throw 'Cannot restore catalog-1' }
        }
    }
    finally {
        Pop-Location
    }
}