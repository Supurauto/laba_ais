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
