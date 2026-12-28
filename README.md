# laba_ais

## Запуск проекта

Установите Docker с Docker Compose. В папке с `docker-compose.yml` создайте
файл `.env` и добавьте строку `JWT_SECRET=<ваш случайный секрет>`,
подставив своё значение.

1. Запустите систему командой `docker compose up -d`.
2. Проверьте состояние сервисов командой `docker compose ps -a`.

Для `kafka-init` статус `Exited (0)` означает, что топики Kafka успешно подготовлены.
## Подписка «Книга-сюрприз»

`POST /api/subscriptions` через Gateway с Bearer JWT принимает:

```json
{"quantity": 2, "intervalDays": 30}
```

Первый цикл доступен сразу, затем заказы планируются через заданное
число дней. В одной подборке книги уникальны. В следующем цикле
Subscription сначала выбирает книги, которых не было в предыдущем.
Если таких книг недостаточно, он дополняет подборку другими книгами
из каталога. При нехватке разных книг создание вернёт 422.
Цикл уже существующей подписки отложится до появления нужного количества книг.
Подписки, ранее оформленные на конкретную книгу, сохраняют свои условия.

### Проверка

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tests\subscription-smoke.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\tests\subscription-e2e.ps1 -TwoCycles
```

`-TwoCycles` переводит дату следующего заказа только у подписки,
которую создал сам тест. Для проверки двух полностью разных подборок
в каталоге должны быть хотя бы четыре книги.

Проверка отмены заказа при отказе оплаты:

```powershell
$env:SUBSCRIPTION_TEST_MODE = 'true'
docker compose up -d --wait subscription
powershell -NoProfile -ExecutionPolicy Bypass -File .\tests\subscription-e2e.ps1 -PaymentFailure
Remove-Item Env:SUBSCRIPTION_TEST_MODE
docker compose up -d --wait subscription
```

Параметр `simulatePaymentFailure` для этого теста принимается только
при `SUBSCRIPTION_TEST_MODE=true`.

### Нагрузка k6 на «Книгу-сюрприз»

Запускайте тест на локальном стенде. Он один раз регистрирует пользователя
и получает JWT. Каждая итерация оформляет подписку на две книги, ждёт
первый цикл, проверяет оплаченный заказ и доставку и отменяет подписку.
Тестовый аккаунт, заказы и доставки остаются в базе.

Проверка из трёх последовательных сценариев под обычным лимитом:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tests\subscription-load.ps1 -Quick
```

Двухминутный профиль повышает интенсивность до 30 **новых сценариев**
в минуту. Каждый сценарий делает несколько HTTP-запросов, поэтому
штатные 100 запросов за 15 минут на IP исчерпываются ещё во время
теста. Для замера обработки подписок временно увеличьте общий лимит
только на тестовом стенде и затем верните исходное значение:

```powershell
$previousLimit = $env:GATEWAY_GENERAL_LIMIT
try {
    $env:GATEWAY_GENERAL_LIMIT = '3000'
    docker compose up -d --build --no-deps --wait api-gateway
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось запустить API Gateway' }
    docker compose exec -T nginx nginx -s reload
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось перечитать конфигурацию Nginx' }
    powershell -NoProfile -ExecutionPolicy Bypass -File .\tests\subscription-load.ps1
    if ($LASTEXITCODE -ne 0) { throw 'Тест k6 завершился с ошибкой' }
} finally {
    $env:GATEWAY_GENERAL_LIMIT = $previousLimit
    docker compose up -d --no-deps --wait api-gateway
    docker compose exec -T nginx nginx -s reload
}
```

Лимит логина сохраняется и в ходе теста расходуется один раз. В выводе
`subscriptions_delivered` показывает число созданных доставок,
`subscription_cycle_success` — долю завершённых покупок, а
`subscription_delivery_duration` — время от оформления подписки
до обнаружения доставки. Эта задержка включает интервалы опроса.
Число HTTP-запросов и их задержки k6 выводит отдельно. Временный
404 при ожидании заказа или доставки допускается до тайм-аута.

Отчёты выгружаются в `tests/k6-subscription.html` и
`tests/k6-subscription-quick.html`. Они содержат результаты текущего запуска.
