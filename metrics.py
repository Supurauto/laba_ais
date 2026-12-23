from time import perf_counter

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Histogram,
    generate_latest,
)


HTTP_REQUESTS = Counter(
    "http_requests_total",
    "Number of completed HTTP requests",
    ["method", "endpoint", "status"],
)

HTTP_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    ["method", "endpoint"],
)

ERRORS = Counter(
    "errors_total",
    "Number of HTTP requests returning status 400 or higher",
)


def observe_metrics(app):
    async def wrapped(scope, receive, send):
        # Проверяем, является ли запрос HTTP-запросом. Если нет, просто передаем управление дальше.
        if scope["type"] != "http":
            return await app(scope, receive, send)
        # Проверяем, является ли путь запроса "/metrics". Если да, возвращаем метрики Prometheus.
        if scope["path"] == "/metrics":
            await send({
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", CONTENT_TYPE_LATEST.encode("ascii")),
                ],
            })
            await send({
                "type": "http.response.body",
                "body": generate_latest(),
            })
            return

        method = scope["method"]
        started = perf_counter()
        status = 500

        async def capture_status(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await app(scope, receive, capture_status)
        # Определяем маршрут и обновляем имя спана, если маршрут доступен.
        finally:
            route = scope.get("route")
            endpoint = getattr(route, "path", "unmatched")
            # Увеличиваем счетчики и наблюдаем длительность запроса
            HTTP_REQUESTS.labels(method, endpoint, str(status)).inc()
            HTTP_DURATION.labels(method, endpoint).observe(
                perf_counter() - started
            )
            if status >= 400:
                ERRORS.inc()

    return wrapped