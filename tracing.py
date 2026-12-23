from opentelemetry import propagate, trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import SpanKind

# Функция настройки трассировки для приложения (OpenTelemetry)
def configure_tracing(service_name):
    # Настраиваем трассировку с указанием имени сервиса
    provider = TracerProvider(
        resource=Resource.create({"service.name": service_name})
    )
    exporter = OTLPSpanExporter(
        endpoint="http://jaeger:4318/v1/traces"
    )
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)

    return trace.get_tracer(service_name)


def trace_http(app, tracer):
    async def wrapped(scope, receive, send):
        # Проверяем, является ли запрос HTTP-запросом. Если нет, просто передаем управление дальше.
        if scope["type"] != "http":
            return await app(scope, receive, send)

        headers = {
            key.decode("latin-1"): value.decode("latin-1")
            for key, value in scope["headers"]
        }
        # Извлекаем контекст родительского спана из заголовков запроса.
        parent_context = propagate.extract(headers)
        method = scope["method"]

        # Создаем новый спан для текущего HTTP-запроса и берем код ответа 
        with tracer.start_as_current_span(
            method,
            context=parent_context,
            kind=SpanKind.SERVER,
        ) as span:
            async def send_with_status(message):
                if message["type"] == "http.response.start":
                    span.set_attribute(
                        "http.response.status_code",
                        message["status"],
                    )
                await send(message)

            try:
                await app(scope, receive, send_with_status)
            # Определяем маршрут и обновляем имя спана, если маршрут доступен.
            finally:
                route = scope.get("route")
                if route is not None:
                    span.update_name(f"{method} {route.path}")

    return wrapped