$ErrorActionPreference = 'Stop'
$base = 'http://127.0.0.1'
$credentials = @{
    email = "course-$([guid]::NewGuid().ToString('N'))@example.com"
    password = 'CourseLab-e2e-2026!'
} | ConvertTo-Json
Invoke-RestMethod "$base/api/auth/register" -Method Post -ContentType 'application/json' -Body $credentials | Out-Null
$login = Invoke-RestMethod "$base/api/auth/login" -Method Post -ContentType 'application/json' -Body $credentials
$headers = @{ Authorization = "Bearer $($login.access_token)" }

$body = @{ quantity = 2; intervalDays = 30 } | ConvertTo-Json
$subscription = Invoke-RestMethod "$base/api/subscriptions" -Method Post -Headers $headers -ContentType 'application/json' -Body $body
$id = $subscription.id

try {
    if ($subscription.status -ne 'ACTIVE') { throw 'Subscription is not active' }
    $deadline = (Get-Date).AddSeconds(60)
    do {
        $cycles = Invoke-RestMethod "$base/api/subscriptions/$id/cycles" -Headers $headers
        $published = @($cycles | Where-Object { $_.published })
        if ($published.Count) { break }
        Start-Sleep -Seconds 3
    } while ((Get-Date) -lt $deadline)

    if ($published.Count -ne 1 -or $published[0].event.eventType -ne 'SubscriptionCycleDue') {
        throw 'Expected one published SubscriptionCycleDue event'
    }
    $items = @($published[0].event.payload.items)
    if ($items.Count -ne 2 -or $items[0].productId -eq $items[1].productId) {
        throw 'Expected two distinct books in the surprise cycle'
    }
    Write-Host "Surprise books: $($items.productId -join ', ')"
    Write-Host "Kafka event: $($published[0].event.eventId)"
    Write-Host "Order ID: $($published[0].event.orderId)"
} finally {
    $cancelled = Invoke-RestMethod "$base/api/subscriptions/$id/cancel" -Method Post -Headers $headers
}
if ($cancelled.status -ne 'CANCELLED') { throw 'Subscription was not cancelled' }
Write-Host 'PASS: Subscription created, first cycle published, subscription cancelled'
