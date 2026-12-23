$ErrorActionPreference = 'Stop'
$base = 'http://127.0.0.1'
$headers = @{} # здесь будет храниться JWT после логина

# Функция для выполнения HTTP-запросов к API
function Invoke-Api($method, $path, $body = $null) {
    # формируем парметры для запроса
    $params = @{
        Method     = $method
        Uri        = "$base$path"
        Headers    = $headers
        TimeoutSec = 10
    }
    # Если тело запроса передано, преобразуем в JSON
    if ($null -ne $body) {
        $params.ContentType = 'application/json'
        $params.Body = $body | ConvertTo-Json -Depth 6 -Compress
    }
    # Выполняем запрос с указанными параметрами
    Invoke-RestMethod @params
}

try {
    # Генерируем уникального тестового пользователя
    $runId = [guid]::NewGuid().ToString('N')
    $credentials = @{
        email    = "e2e-$runId@example.com"
        password = "Lab9-$runId"
    }
    # регистрация
    $registered = Invoke-Api POST '/api/auth/register' $credentials
    $userId = $registered.user.id
    if (!$userId) { throw 'Registration returned no user ID' }
    Write-Host "[1/7] Registered user $userId"
    # авторизация и получение JWT
    $login = Invoke-Api POST '/api/auth/login' $credentials
    if (!$login.access_token) { throw 'Login returned no JWT' }
    $headers = @{ Authorization = "Bearer $($login.access_token)" }
    Write-Host '[2/7] Login OK, JWT received'
    # получаем товар из каталога
    $catalog = Invoke-Api GET '/api/catalog/products?limit=1'
    if ($catalog.products.Count -lt 1) { throw 'Catalog is empty' }
    $book = $catalog.products[0]
    Write-Host "[3/7] Catalog OK: product=$($book.id), price=$($book.price)"
    # состояние аналитики до создания заказа
    $before = Invoke-Api GET '/analytics/summary'
    $body = @{
        userId                 = $userId
        items                  = @(@{ productId = $book.id; quantity = 1 })
        totalAmount            = $book.price
        autoPay                = $true
        simulatePaymentFailure = $false
    }
    # создаем заказ
    $created = Invoke-Api POST '/orders' $body
    $orderId = $created.orderId
    if (!$orderId -or $created.eventType -ne 'OrderCreated') {
        throw 'OrderCreated was not returned'
    }
    Write-Host "[4/7] OrderCreated: $orderId"
    # ждем оплату 
    $deadline = (Get-Date).AddSeconds(90)
    do {
        $history = Invoke-Api GET "/debug/orders/$orderId/events"
        $types = @($history.events | ForEach-Object { $_.eventType })
        if ($types -contains 'OrderCancelled') { throw "Order $orderId cancelled" }
        if ($types -contains 'OrderPaid') { break }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)

    if ($types -notcontains 'OrderPaid') {
        throw "Timeout waiting for OrderPaid: $orderId"
    }
    Write-Host '[5/7] Payment processed: OrderPaid recorded'
    # ждем подтверждения заказа
    $deadline = (Get-Date).AddSeconds(60)
    do {
        try {
            $order = Invoke-Api GET "/orders/$orderId"
        }
        catch {
            if (!$_.Exception.Response -or [int]$_.Exception.Response.StatusCode -ne 404) {
                throw
            }
            $order = $null
        }

        if ($order.status -eq 'CONFIRMED') { break }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)

    if ($order.status -ne 'CONFIRMED') {
        throw "Order $orderId was not confirmed"
    }
    Write-Host "[6/7] Order $orderId is CONFIRMED"
    # проверяем, что аналитика обновилась
    $deadline = (Get-Date).AddSeconds(60)
    do {
        $after = Invoke-Api GET '/analytics/summary'
        $updated = (
            $after.totalOrders -ge ($before.totalOrders + 1) -and
            $after.ordersByStatus.CONFIRMED -ge ($before.ordersByStatus.CONFIRMED + 1) -and
            $after.paidAmount -ge ($before.paidAmount + $book.price)
        )

        if ($updated) { break }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)

    if (!$updated) { throw 'Analytics did not record the expected increase' }

    Write-Host "[7/7] Analytics OK: confirmed $($before.ordersByStatus.CONFIRMED) -> $($after.ordersByStatus.CONFIRMED), paidAmount $($before.paidAmount) -> $($after.paidAmount)"
    Write-Host 'PASS: 7/7'
    exit 0
}
catch {
    Write-Host "FAIL: $($_.Exception.Message)"
    exit 1
}