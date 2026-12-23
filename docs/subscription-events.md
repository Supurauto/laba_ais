# Событие SubscriptionCycleDue

Сервис Subscription публикует событие в топик Kafka `subscription-events`.
Order читает событие и создаёт заказ с идентификатором `orderId`.

```json
{
  "eventId": "c85fea02-774b-47dc-9018-4dcaaef0a950",
  "eventType": "SubscriptionCycleDue",
  "orderId": "3147dac9-4324-4c12-a70e-9afda877acbb",
  "payload": {
    "subscriptionId": "35a41457-d4bd-40ef-a99b-ae0c3f05d229",
    "cycleId": "c1be26ad-bd89-4d97-8038-6e17c786b366",
    "userId": 4,
    "productId": 1,
    "quantity": 1,
    "totalAmount": 650.0,
    "simulatePaymentFailure": false
  }
}
```

- Первый цикл доступен сразу после создания подписки. Следующая дата вычисляется прибавлением `intervalDays` к дате текущего цикла.
- Subscription записывает событие и двигает дату очередного цикла в одной транзакции. При сбое публикации отправляется сохранённое событие с прежними ID и суммой. После подтверждения Kafka в журнале циклов появляется `published: true`.
- Order обеспечивает уникальность пары `subscriptionId` и `cycleId`. Kafka использует `orderId` как ключ сообщения.
- Отмена останавливает планирование новых циклов. Уже сохранённый цикл может продолжиться.
- `simulatePaymentFailure` включает учебный отказ оплаты.

## HTTP API подписок

Все операции идут через Gateway с заголовком `Authorization: Bearer <JWT>`.

| Метод | Путь | Результат |
|---|---|---|
| POST | `/api/subscriptions` | `201`, новая подписка |
| GET | `/api/subscriptions` | `200`, список своих подписок |
| POST | `/api/subscriptions/{id}/cancel` | `200`, подписка отменена |
| GET | `/api/subscriptions/{id}/cycles` | `200`, циклы своей подписки и подтверждение публикации |

Для создания подписки передаются `productId`, `quantity` и `intervalDays`.
Необязательное поле `simulatePaymentFailure` используется в учебном E2E.
