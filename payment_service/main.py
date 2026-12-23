import logging
import threading
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5
from prometheus_client import start_http_server

from grpc_server import start_grpc_server
from shared import (
    ORDERS_TOPIC,
    PAYMENTS_TOPIC,
    consume,
    publish,
)
from json_logging import configure_json_logging
from tracing import configure_tracing

# Настраиваем трассировку и логирование
tracer = configure_tracing("payment")
configure_json_logging("payment")
# Настраиваем логирование с указанием уровня INFO и формата сообщений
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [Payment] %(message)s",
)
logger = logging.getLogger("payment")

stop_event = threading.Event()


def handle_order_event(event):
    if event["eventType"] != "OrderCreated":
        return

    process_payment(event)
# Создаем спан для трассировки обработки события оплаты
@tracer.start_as_current_span("process_payment")
def process_payment(event):
    payload = event["payload"]

    payload = event["payload"]

    if not payload.get("autoPay", True):
        logger.info(
            "Автооплата выключена: orderId=%s",
            event["orderId"],
        )
        return

    order_id = event["orderId"]

    if payload.get("simulatePaymentFailure", False):
        logger.error("Учебный отказ оплаты: orderId=%s", order_id)
        event_type = "PaymentFailed"
        result_payload = {
            "reason": "Учебная имитация отказа оплаты",
        }

    else:
        event_type = "PaymentCompleted"
        result_payload = {
            "transactionId": str(
                uuid5(
                    NAMESPACE_URL,
                    f"lab4-payment:{order_id}",
                )
            ),
        }

    result = {
        "eventId": str(
            uuid5(
                NAMESPACE_URL,
                f"payment-result:{event['eventId']}",
            )
        ),
        "orderId": order_id,
        "eventType": event_type,
        "payload": result_payload,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "sourceEventId": event["eventId"],
    }

    publish(PAYMENTS_TOPIC, result)

    logger.info(
        "Результат оплаты: orderId=%s, event=%s",
        order_id,
        event_type,
    )


if __name__ == "__main__":
    start_http_server(8000)
    grpc_server = start_grpc_server()

    try:
        consume(
            ORDERS_TOPIC,
            "payment-orders",
            handle_order_event,
            stop_event,
        )
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        grpc_server.stop(grace=5).wait()