# Архитектура книжного магазина

Приложение состоит из микросервисов, которые запускаются через Docker Compose.
Клиент обращается к HTTP API через Nginx и API Gateway. Оформление заказа начинается
с HTTP-запроса, а оплата, обновление аналитики и отправка уведомления выполняются
асинхронно через Kafka.

## Схема контейнеров (C4)

```mermaid
C4Container
    title Книжный магазин - схема контейнеров
    Person(user, "Пользователь", "Работает с API книжного магазина")

    System_Boundary(shop, "Книжный магазин") {
        Container(nginx, "Nginx", "Nginx", "Вход на порту 80 и балансировка каталога на внутреннем порту 8080")
        Container(gateway, "API Gateway", "Python", "Маршрутизация, проверка JWT и ограничение запросов")
        Container(auth, "Auth", "Python", "Регистрация, вход и выдача JWT")
        Container(catalog, "Catalog × 2", "Python", "Два экземпляра: catalog-1 и catalog-2")
        Container(graphql, "GraphQL", "Python", "Объединяет данные о заказах и товарах")
        Container(order, "Order", "Python", "Создание заказов и изменение статуса")
        Container(payment, "Payment", "Python", "Обработка оплаты")
        Container(notification, "Notification", "Python", "Обработка уведомлений")
        Container(analytics, "Analytics", "Python", "Статистика заказов")
        ContainerQueue(kafka, "Kafka", "Apache Kafka", "События заказов и результаты оплаты")
        Container(consul, "Consul", "Consul", "Реестр экземпляров Catalog")
        ContainerDb(authdb, "Пользователи", "SQLite", "auth.db")
        ContainerDb(orderdb, "Заказы", "SQLite", "events.db и order_read.db")
        ContainerDb(notifydb, "Уведомления", "SQLite", "notifications.db")
        ContainerDb(statsdb, "Аналитика", "SQLite", "analytics.db")
        ContainerDb(pg, "PostgreSQL", "PostgreSQL 16", "База bookstore, том postgres_data")
    }

    Rel(user, nginx, "Вызывает API", "HTTP")
    Rel(nginx, gateway, "Передаёт внешние запросы", "HTTP")
    Rel(gateway, auth, "Регистрация и вход", "HTTP")
    Rel(gateway, nginx, "Передаёт запрос каталога", "HTTP :8080")
    Rel(nginx, catalog, "Выбирает экземпляр", "HTTP")
    Rel(catalog, consul, "Регистрирует экземпляр", "HTTP")
    Rel(gateway, graphql, "Передаёт GraphQL-запрос", "HTTP")
    Rel(graphql, order, "Получает заказы", "HTTP")
    Rel(graphql, catalog, "Получает товары через catalog-1", "HTTP")
    Rel(gateway, order, "Создание и чтение заказов", "HTTP")
    Rel(gateway, analytics, "Получает статистику", "HTTP")
    Rel(order, kafka, "Публикует события заказа", "orders-events")
    Rel(kafka, payment, "Передаёт событие создания заказа", "orders-events")
    Rel(payment, kafka, "Публикует результат оплаты", "payment-results")
    Rel(kafka, order, "Передаёт результат оплаты", "payment-results")
    Rel(kafka, analytics, "Передаёт события для статистики", "orders-events")
    Rel(kafka, notification, "Передаёт события для уведомлений", "orders-events")
    Rel(auth, authdb, "Хранит пользователей")
    Rel(order, orderdb, "Хранит события и состояние заказов")
    Rel(notification, notifydb, "Хранит данные уведомлений")
    Rel(analytics, statsdb, "Хранит статистику")
```

## Описание сервисов

| Сервис Docker Compose | Назначение |
|---|---|
| `nginx` | Принимает внешние запросы. На внутреннем порту 8080 распределяет запросы каталога между двумя экземплярами. |
| `api-gateway` | Выбирает сервис по маршруту, проверяет JWT для защищённых маршрутов, ограничивает частоту запросов. |
| `auth` | Регистрирует пользователей, проверяет учётные данные и выдаёт JWT. |
| `catalog-1`, `catalog-2` | Обслуживают каталог книг. Каждый экземпляр хранит свой список товаров в памяти и регистрируется в Consul. |
| `graphql` | Запрашивает заказы в Order и сведения о книгах в Catalog, формирует общий ответ. |
| `order` | Создаёт заказ, сохраняет его события, публикует их в Kafka и обновляет статус после оплаты. |
| `payment` | Получает событие заказа, обрабатывает оплату и публикует её результат. |
| `notification` | Получает события заказов и обрабатывает уведомления. |
| `analytics` | Получает события заказов, обновляет статистику и предоставляет её через API. |
| `kafka`, `kafka-init`, `kafka-ui` | Брокер сообщений, однократное создание топиков и интерфейс просмотра Kafka. |
| `consul` | Показывает зарегистрированные экземпляры Catalog. |
| `postgres` | Предоставляет базу `bookstore` с постоянным томом `postgres_data`. В текущей версии бизнес-сервисы используют SQLite и память. |
| `promtail`, `loki` | Promtail собирает логи контейнеров и передаёт их в Loki. |
| `prometheus` | Периодически опрашивает `/metrics` у сервисов и хранит метрики. |
| `jaeger` | Принимает трейсы OpenTelemetry и показывает путь запроса между сервисами. |
| `grafana` | Отображает технический и бизнес-дашборды, позволяет исследовать метрики, логи и трейсы. |

## Путь заказа

1. Пользователь регистрируется, входит в систему и получает JWT.
2. Пользователь просматривает каталог и отправляет запрос на создание заказа с автоматической оплатой.
3. Order создаёт заказ со статусом `PENDING` и публикует `OrderCreated` в Kafka.
4. Payment обрабатывает событие и публикует результат в `payment-results`.
5. Order получает результат. При успешной оплате заказ переходит в `CONFIRMED`.
6. Analytics обновляет статистику, а Notification обрабатывает уведомление.
   В Jaeger можно проследить операции этих сервисов по общему идентификатору трейса.