param([switch]$PaymentFailure, [switch]$TwoCycles)
if ($PaymentFailure -and $TwoCycles) { throw 'Use -TwoCycles with the success scenario' }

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
    quantity = 2
    intervalDays = 30
} | ConvertTo-Json
$createUri = "$base/api/subscriptions"
if ($PaymentFailure) { $createUri += '?simulatePaymentFailure=true' }
$subscription = Invoke-RestMethod $createUri -Method Post -Headers $headers -ContentType 'application/json' -Body $body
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
    $books = @($cycle.event.payload.items | ForEach-Object { $_.productId })
    if ($books.Count -ne 2 -or $books[0] -eq $books[1]) {
        throw 'Expected two distinct books in the surprise cycle'
    }
    Write-Host "[2/4] Published cycle with order $orderId. Books: $($books -join ', ')"

    $expected = if ($PaymentFailure) { 'CANCELLED' } else { 'CONFIRMED' }
    $order = Get-WhenReady "/orders/$orderId" {
        param($data)
        $data.status -in @('CONFIRMED', 'CANCELLED')
    }
    if ($order.status -ne $expected -or $order.subscriptionId -ne $subscriptionId) {
        throw "Unexpected order outcome: $($order.status)"
    }
    if (Compare-Object @($books | Sort-Object) @($order.items.productId | Sort-Object)) {
        throw 'Order items do not match the published selection'
    }
    if ($order.totalAmount -ne $cycle.event.payload.totalAmount) {
        throw 'Order amount does not match the published amount'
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

    if ($TwoCycles) {
        # Advance only the test subscription. Ordinary requests cannot force a cycle.
        $advance = "import sqlite3,sys; from datetime import datetime,timezone; db=sqlite3.connect('/data/subscriptions.db'); db.execute('UPDATE subscriptions SET next_order_at = ? WHERE id = ?', (datetime.now(timezone.utc).isoformat(),sys.argv[1])); db.commit()"
        docker compose exec -T subscription python -c $advance $subscriptionId
        if ($LASTEXITCODE -ne 0) { throw 'Could not advance the test subscription' }

        $cycles = Get-WhenReady "/api/subscriptions/$subscriptionId/cycles" {
            param($data)
            @($data | Where-Object { $_.published }).Count -ge 2
        }
        $second = @($cycles | Where-Object { $_.published })[1].event
        $secondBooks = @($second.payload.items | ForEach-Object { $_.productId })
        if ($second.payload.subscriptionId -ne $subscriptionId -or
            $second.payload.cycleId -eq $cycle.event.payload.cycleId -or
            $second.orderId -eq $orderId -or
            $secondBooks.Count -ne 2 -or $secondBooks[0] -eq $secondBooks[1] -or
            @($secondBooks | Where-Object { $_ -in $books }).Count -gt 0) {
            throw 'The second cycle did not receive a different selection (requires at least four books in Catalog)'
        }
        Get-WhenReady "/api/deliveries/$($second.orderId)" {
            param($data)
            $data.status -eq 'CREATED'
        } | Out-Null
        Write-Host "Second cycle $($second.payload.cycleId). Books: $($secondBooks -join ', '). Delivery created."
    }
} finally {
    Invoke-RestMethod "$base/api/subscriptions/$subscriptionId/cancel" -Method Post -Headers $headers | Out-Null
}
Write-Host 'PASS: 4/4'
