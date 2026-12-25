param([switch]$PaymentFailure)

$ErrorActionPreference = 'Stop'
$base = 'http://127.0.0.1'
$credentials = @{
    email = "course-$([guid]::NewGuid().ToString('N'))@example.com"
    password = 'CourseLab-e2e-2026!'
}
$authBody = $credentials | ConvertTo-Json
Invoke-RestMethod "$base/api/auth/register" -Method Post -ContentType 'application/json' -Body $authBody | Out-Null
$login = Invoke-RestMethod "$base/api/auth/login" -Method Post -ContentType 'application/json' -Body $authBody
$headers = @{ Authorization = "Bearer $($login.access_token)" }

function Get-WhenReady($Path, [scriptblock]$Ready) {
    $deadline = (Get-Date).AddSeconds(90)
    do {
        try {
            $data = Invoke-RestMethod "$base$Path" -Headers $headers -TimeoutSec 5
            if (& $Ready $data) { return $data }
        } catch {
            if (!$_.Exception.Response -or [int]$_.Exception.Response.StatusCode -ne 404) {
                throw
            }
        }
        Start-Sleep -Seconds 3
    } while ((Get-Date) -lt $deadline)
    throw "Timeout: $Path"
}

$body = @{
    productId = 1
    quantity = 1
    intervalDays = 30
    simulatePaymentFailure = [bool]$PaymentFailure
} | ConvertTo-Json
$subscription = Invoke-RestMethod "$base/api/subscriptions" -Method Post -Headers $headers -ContentType 'application/json' -Body $body
$subscriptionId = $subscription.id

try {
    if ($subscription.status -ne 'ACTIVE') { throw 'Subscription is not active' }
    Write-Host "[1/4] Subscription $subscriptionId ACTIVE"

    $cycles = Get-WhenReady "/api/subscriptions/$subscriptionId/cycles" {
        param($data)
        @($data | Where-Object { $_.published }).Count -gt 0
    }
    $cycle = @($cycles | Where-Object { $_.published })[0]
    $orderId = $cycle.event.orderId
    Write-Host "[2/4] Published cycle with order $orderId"

    $expected = if ($PaymentFailure) { 'CANCELLED' } else { 'CONFIRMED' }
    $order = Get-WhenReady "/orders/$orderId" {
        param($data)
        $data.status -in @('CONFIRMED', 'CANCELLED')
    }
    if ($order.status -ne $expected -or $order.subscriptionId -ne $subscriptionId) {
        throw "Unexpected order outcome: $($order.status)"
    }
    Write-Host "[3/4] Order $orderId $expected"

    if ($PaymentFailure) {
        try {
            Invoke-RestMethod "$base/api/deliveries/$orderId" -Headers $headers | Out-Null
            throw 'Delivery exists for a cancelled order'
        } catch {
            if (!$_.Exception.Response -or [int]$_.Exception.Response.StatusCode -ne 404) {
                throw
            }
        }
        Write-Host '[4/4] Delivery absent after payment failure'
    } else {
        $delivery = Get-WhenReady "/api/deliveries/$orderId" {
            param($data)
            $data.status -eq 'CREATED' -and $data.trackingNumber
        }
        Write-Host "[4/4] Delivery created: $($delivery.trackingNumber)"
    }
} finally {
    Invoke-RestMethod "$base/api/subscriptions/$subscriptionId/cancel" -Method Post -Headers $headers | Out-Null
}
Write-Host 'PASS: 4/4'
