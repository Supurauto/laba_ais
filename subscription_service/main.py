import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from threading import Event, Thread
from typing import Annotated
from uuid import uuid4

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from opentelemetry import propagate
from pydantic import BaseModel, Field

from json_logging import configure_json_logging
from metrics import observe_metrics
from shared import database, publish
from tracing import configure_tracing, trace_http

configure_json_logging("subscription")
tracer = configure_tracing("subscription")
logger = logging.getLogger(__name__)

DATABASE_PATH = "/data/subscriptions.db"
CATALOG_URL = "http://nginx:8080/api/catalog/products"
TOPIC = "subscription-events"
UserId = Annotated[int, Header(alias="X-User-Id", gt=0)]
SUBSCRIPTION_FIELDS = """
    id, product_id AS productId, quantity, interval_days AS intervalDays,
    status, next_order_at AS nextOrderAt
"""


class CreateSubscription(BaseModel):
    productId: int = Field(gt=0)
    quantity: int = Field(gt=0)
    intervalDays: int = Field(ge=1, le=365)
    simulatePaymentFailure: bool = False


def initialize_database():
    with database(DATABASE_PATH) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS subscriptions (
                id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                quantity INTEGER NOT NULL,
                interval_days INTEGER NOT NULL,
                status TEXT NOT NULL,
                next_order_at TEXT NOT NULL,
                simulate_payment_failure INTEGER NOT NULL DEFAULT 0
            )
        """)
        columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(subscriptions)")
        }
        if "simulate_payment_failure" not in columns:
            connection.execute("""
                ALTER TABLE subscriptions
                ADD COLUMN simulate_payment_failure INTEGER NOT NULL DEFAULT 0
            """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS subscription_cycles (
                event_id TEXT PRIMARY KEY,
                subscription_id TEXT NOT NULL,
                due_at TEXT NOT NULL,
                event TEXT NOT NULL,
                trace_context TEXT NOT NULL,
                published INTEGER NOT NULL DEFAULT 0,
                UNIQUE (subscription_id, due_at)
            )
        """)


def fetch_product(client, product_id):
    headers = {}
    propagate.inject(headers)
    try:
        response = client.get(f"{CATALOG_URL}/{product_id}", headers=headers)
    except httpx.RequestError as exc:
        raise HTTPException(502, "Каталог недоступен") from exc

    if response.status_code == 404:
        raise HTTPException(404, "Книга не найдена")
    if response.status_code != 200:
        raise HTTPException(502, "Ошибка ответа каталога")
    return response.json()


def schedule_cycle(subscription, client):
    with tracer.start_as_current_span("schedule_subscription_cycle"):
        product = fetch_product(client, subscription["product_id"])
        due_at = subscription["next_order_at"]
        next_order_at = (
            datetime.fromisoformat(due_at)
            + timedelta(days=subscription["interval_days"])
        ).isoformat()
        event = {
            "eventId": str(uuid4()),
            "eventType": "SubscriptionCycleDue",
            "orderId": str(uuid4()),
            "payload": {
                "subscriptionId": subscription["id"],
                "cycleId": str(uuid4()),
                "userId": subscription["user_id"],
                "productId": subscription["product_id"],
                "quantity": subscription["quantity"],
                "totalAmount": round(product["price"] * subscription["quantity"], 2),
                "simulatePaymentFailure": bool(subscription["simulate_payment_failure"]),
            },
        }
        trace_headers = {}
        propagate.inject(trace_headers)

        with database(DATABASE_PATH) as connection:
            result = connection.execute("""
                UPDATE subscriptions SET next_order_at = ?
                WHERE id = ? AND next_order_at = ? AND status = 'ACTIVE'
            """, (next_order_at, subscription["id"], due_at))
            if result.rowcount:
                connection.execute("""
                    INSERT INTO subscription_cycles
                        (event_id, subscription_id, due_at, event, trace_context)
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    event["eventId"], subscription["id"], due_at,
                    json.dumps(event), json.dumps(trace_headers),
                ))


def run_scheduler(stop_event, client):
    while not stop_event.is_set():
        try:
            now = datetime.now(timezone.utc).isoformat()
            with database(DATABASE_PATH) as connection:
                due = connection.execute("""
                    SELECT * FROM subscriptions
                    WHERE status = 'ACTIVE' AND next_order_at <= ?
                    ORDER BY next_order_at LIMIT 50
                """, (now,)).fetchall()

            for subscription in due:
                if stop_event.is_set():
                    break
                try:
                    schedule_cycle(subscription, client)
                except HTTPException as exc:
                    logger.warning("Подписка %s: %s", subscription["id"], exc.detail)

            with database(DATABASE_PATH) as connection:
                pending = connection.execute("""
                    SELECT event, event_id, trace_context FROM subscription_cycles
                    WHERE published = 0 ORDER BY due_at LIMIT 50
                """).fetchall()

            for row in pending:
                if stop_event.is_set():
                    break
                parent = propagate.extract(json.loads(row["trace_context"]))
                with tracer.start_as_current_span("publish_subscription_cycle", context=parent):
                    publish(TOPIC, json.loads(row["event"]))
                with database(DATABASE_PATH) as connection:
                    connection.execute(
                        "UPDATE subscription_cycles SET published = 1 WHERE event_id = ?",
                        (row["event_id"],),
                    )
        except Exception:
            logger.exception("Ошибка обработки очередного цикла подписки")
        stop_event.wait(2)


@asynccontextmanager
async def lifespan(app):
    initialize_database()
    stop_event = Event()
    with httpx.Client(timeout=3.0, trust_env=False) as client:
        app.state.catalog_client = client
        worker = Thread(target=run_scheduler, args=(stop_event, client), daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop_event.set()
            worker.join(timeout=10)


app = FastAPI(title="BookStore — Subscription", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/subscriptions", status_code=201)
def create_subscription(data: CreateSubscription, request: Request, user_id: UserId):
    fetch_product(request.app.state.catalog_client, data.productId)
    subscription_id = str(uuid4())
    next_order_at = datetime.now(timezone.utc).isoformat()
    with database(DATABASE_PATH) as connection:
        connection.execute("""
            INSERT INTO subscriptions (
                id, user_id, product_id, quantity, interval_days,
                status, next_order_at, simulate_payment_failure
            ) VALUES (?, ?, ?, ?, ?, 'ACTIVE', ?, ?)
        """, (
            subscription_id, user_id, data.productId, data.quantity,
            data.intervalDays, next_order_at, data.simulatePaymentFailure,
        ))
    return {
        "id": subscription_id, "productId": data.productId,
        "quantity": data.quantity, "intervalDays": data.intervalDays,
        "status": "ACTIVE", "nextOrderAt": next_order_at,
    }


@app.get("/api/subscriptions")
def list_subscriptions(user_id: UserId):
    with database(DATABASE_PATH) as connection:
        rows = connection.execute(
            f"SELECT {SUBSCRIPTION_FIELDS} FROM subscriptions WHERE user_id = ? ORDER BY id",
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/subscriptions/{subscription_id}/cancel")
def cancel_subscription(subscription_id: str, user_id: UserId):
    with database(DATABASE_PATH) as connection:
        result = connection.execute("""
            UPDATE subscriptions SET status = 'CANCELLED'
            WHERE id = ? AND user_id = ?
        """, (subscription_id, user_id))
        if not result.rowcount:
            raise HTTPException(404, "Подписка не найдена")
    return {"id": subscription_id, "status": "CANCELLED"}


@app.get("/api/subscriptions/{subscription_id}/cycles")
def list_cycles(subscription_id: str, user_id: UserId):
    with database(DATABASE_PATH) as connection:
        if not connection.execute(
            "SELECT id FROM subscriptions WHERE id = ? AND user_id = ?",
            (subscription_id, user_id),
        ).fetchone():
            raise HTTPException(404, "Подписка не найдена")
        rows = connection.execute("""
            SELECT event, due_at, published FROM subscription_cycles
            WHERE subscription_id = ? ORDER BY due_at
        """, (subscription_id,)).fetchall()
    return [
        {"dueAt": row["due_at"], "published": bool(row["published"]),
         "event": json.loads(row["event"])}
        for row in rows
    ]


app = observe_metrics(trace_http(app, tracer))
