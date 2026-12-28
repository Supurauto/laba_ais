param([switch]$Quick)

$ErrorActionPreference = 'Stop'
$report = if ($Quick) { 'k6-subscription-quick.html' } else { 'k6-subscription.html' }
$quickValue = ([bool]$Quick).ToString().ToLowerInvariant()
$period = if ($Quick) { '1s' } else { '5s' }

$dockerArgs = @(
    'run', '--rm',
    '-v', "${PSScriptRoot}:/tests",
    '-e', 'K6_WEB_DASHBOARD=true',
    '-e', "K6_WEB_DASHBOARD_PERIOD=$period",
    '-e', "K6_WEB_DASHBOARD_EXPORT=/tests/$report",
    'grafana/k6:1.5.0', 'run', '-e', "K6_QUICK=$quickValue", '/tests/subscription-load.js'
)

& docker @dockerArgs
if ($LASTEXITCODE -ne 0) { throw "k6 exited with code $LASTEXITCODE. Report, if generated: tests/$report" }
Write-Host "Report: tests/$report"
