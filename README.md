# laba_ais

## Запуск проекта

Установите Docker с Docker Compose. В папке с `docker-compose.yml` создайте
файл `.env` и добавьте строку `JWT_SECRET=<ваш случайный секрет>`,
подставив своё значение.

1. Запустите систему командой `docker compose up -d`.
2. Проверьте состояние сервисов командой `docker compose ps -a`.

Для `kafka-init` статус `Exited (0)` означает, что топики Kafka успешно подготовлены.