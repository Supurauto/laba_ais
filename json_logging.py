import json
import logging
from datetime import datetime, timezone

try:
    from opentelemetry import trace
except ImportError:
    trace = None

class JsonFormatter(logging.Formatter):
    def __init__(self, service_name):
        super().__init__()
        self.service_name = service_name # Сохранили название сервиса, который формирует логи

    def format(self, record):
        entry = {
            "timestamp": datetime.fromtimestamp(
                record.created, tz=timezone.utc
            ).isoformat(),
            "service_name": self.service_name,
            "level": record.levelname,
            "message": record.getMessage(),
        }
        entry["trace_id"] = None
        # Проверяем, доступен ли OpenTelemetry.
        if trace is not None:
            # Получаем контекст текущего спана.
            context = trace.get_current_span().get_span_context()
            if context.is_valid:
                entry["trace_id"] = format(context.trace_id, "032x")
        
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)

        return json.dumps(entry, ensure_ascii=False)

# Функция настройки JSON-логирования для приложения
def configure_json_logging(service_name):
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter(service_name))

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.INFO)

    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True