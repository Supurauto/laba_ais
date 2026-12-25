import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from threading import Event, Thread
from typing import Annotated
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException
from json_logging import configure_json_logging
from metrics import observe_metrics
from shared import ORDERS_TOPIC, consume, database
from tracing import configure_tracing, trace_http

configure_json_logging("delivery")
tracer = configure_tracing("delivery")
logger = logging.getLogger(__name__)
DATABASE_PATH = "/data/delivery.db"
UserId = Annotated[int, Header(alias="X-User-Id", gt=0)]


def initialize_database():
    with database(DATABASE_PATH) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS subscription_orders (
                order_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                subscription_id TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS deliveries (
                order_id TEXT PRIMARY KEY,
                tracking_number TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)


def handle_order_event(event):
    order_id = event["orderId"]
    kind = event["eventType"]
    payload = event["payload"]
    with database(DATABASE_PATH) as connection:
        if kind == "OrderCreated" and payload.get("subscriptionId"):
            connection.execute("""
                INSERT INTO subscription_orders (order_id, user_id, subscription_id)
                VALUES (?, ?, ?) ON CONFLICT(order_id) DO NOTHING
            """, (order_id, payload["userId"], payload["subscriptionId"]))

        if kind == "OrderPaid":
            with tracer.start_as_current_span("create_delivery"):
                result = connection.execute("""
                    INSERT INTO deliveries (order_id, tracking_number, status, created_at)
                    SELECT order_id, ?, 'CREATED', ? FROM subscription_orders
                    WHERE order_id = ? ON CONFLICT(order_id) DO NOTHING
                """, (str(uuid4()), datetime.now(timezone.utc).isoformat(), order_id))
                if result.rowcount:
                    logger.info("Доставка создана для заказа %s", order_id)


@asynccontextmanager
async def lifespan(app):
    initialize_database()
    stop_event = Event()
    worker = Thread(
        target=consume,
        args=(ORDERS_TOPIC, "delivery-orders", handle_order_event, stop_event),
        daemon=True,
    )
    worker.start()
    try:
        yield
    finally:
        stop_event.set()
        worker.join(timeout=10)


app = FastAPI(title="BookStore — Delivery", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/deliveries/{order_id}")
def get_delivery(order_id: str, user_id: UserId):
    with database(DATABASE_PATH) as connection:
        row = connection.execute("""
            SELECT d.order_id AS orderId, d.tracking_number AS trackingNumber,
                   d.status, d.created_at AS createdAt
            FROM deliveries AS d
            JOIN subscription_orders AS o ON o.order_id = d.order_id
            WHERE d.order_id = ? AND o.user_id = ?
        """, (order_id, user_id)).fetchone()
    if row is None:
        raise HTTPException(404, "Доставка не найдена")
    return dict(row)


app = observe_metrics(trace_http(app, tracer))
