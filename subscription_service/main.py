import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from random import sample
from threading import Event, Thread
from typing import Annotated
from uuid import uuid4

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from opentelemetry import propagate
from pydantic import BaseModel, ConfigDict, Field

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
TEST_MODE = os.getenv("SUBSCRIPTION_TEST_MODE", "false").lower() == "true"
UserId = Annotated[int, Header(alias="X-User-Id", gt=0)]
SUBSCRIPTION_FIELDS = """
    id, product_id AS productId, quantity, interval_days AS intervalDays,
    status, next_order_at AS nextOrderAt
"""


class CreateSubscription(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(gt=0)
    intervalDays: int = Field(ge=1, le=365)


SUBSCRIPTIONS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS subscriptions (
        id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        product_id INTEGER,
        quantity INTEGER NOT NULL,
        interval_days INTEGER NOT NULL,
        status TEXT NOT NULL,
        next_order_at TEXT NOT NULL,
        simulate_payment_failure INTEGER NOT NULL DEFAULT 0
    )
"""


def initialize_database():
    with database(DATABASE_PATH) as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(SUBSCRIPTIONS_SCHEMA)
        columns = {
            row["name"]: row for row in connection.execute("PRAGMA table_info(subscriptions)")
        }
        if columns["product_id"]["notnull"]:
            # Preserve the selected book of existing subscriptions.
            connection.execute("ALTER TABLE subscriptions RENAME TO subscriptions_legacy")
            connection.execute(SUBSCRIPTIONS_SCHEMA)
            failure_column = (
                "simulate_payment_failure"
                if "simulate_payment_failure" in columns else "0"
            )
            connection.execute(f"""
                INSERT INTO subscriptions (
                    id, user_id, product_id, quantity, interval_days,
                    status, next_order_at, simulate_payment_failure
                )
                SELECT id, user_id, product_id, quantity, interval_days,
                       status, next_order_at, {failure_column}
                FROM subscriptions_legacy
            """)
            connection.execute("DROP TABLE subscriptions_legacy")
        elif "simulate_payment_failure" not in columns:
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


def catalog_request(client, url, params=None):
    headers = {}
    propagate.inject(headers)
    try:
        response = client.get(url, params=params, headers=headers)
    except httpx.RequestError as exc:
        raise HTTPException(502, "Каталог недоступен") from exc

    if response.status_code == 404:
        raise HTTPException(404, "Книга не найдена")
    if response.status_code != 200:
        raise HTTPException(502, "Ошибка ответа каталога")
    return response.json()


def catalog_books(client):
    page_size = 100
    books = {}
    offset = 0
    while True:
        response = catalog_request(client, CATALOG_URL, {
            "limit": page_size, "offset": offset,
        })
        page = response["products"]
        for book in page:
            books[book["id"]] = book
        offset += len(page)
        if len(page) < page_size or offset >= response["total"]:
            return list(books.values())


def require_enough_books(books, quantity):
    if len(books) < quantity:
        raise HTTPException(422, "В каталоге недостаточно разных книг для подписки")


def select_books(subscription, client):
    quantity = subscription["quantity"]
    if subscription["product_id"] is not None:
        book = catalog_request(client, f'{CATALOG_URL}/{subscription["product_id"]}')
        return [{"productId": book["id"], "quantity": quantity, "unitPrice": book["price"]}]

    books = catalog_books(client)
    require_enough_books(books, quantity)
    with database(DATABASE_PATH) as connection:
        previous_cycle = connection.execute("""
            SELECT event FROM subscription_cycles
            WHERE subscription_id = ? ORDER BY due_at DESC LIMIT 1
        """, (subscription["id"],)).fetchone()

    previous_ids = set()
    if previous_cycle:
        previous_payload = json.loads(previous_cycle["event"])["payload"]
        previous_ids = {item["productId"] for item in previous_payload.get("items", [])}

    fresh = [book for book in books if book["id"] not in previous_ids]
    repeated = [book for book in books if book["id"] in previous_ids]
    chosen = sample(fresh, min(quantity, len(fresh)))
    chosen += sample(repeated, quantity - len(chosen))
    return [
        {"productId": book["id"], "quantity": 1, "unitPrice": book["price"]}
        for book in chosen
    ]


def schedule_cycle(subscription, client):
    with tracer.start_as_current_span("schedule_subscription_cycle"):
        items = select_books(subscription, client)
        total = sum(Decimal(str(item["unitPrice"])) * item["quantity"] for item in items)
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
                "items": items,
                "totalAmount": float(round(total, 2)),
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
def create_subscription(
    data: CreateSubscription, request: Request, user_id: UserId,
    simulatePaymentFailure: bool = False,
):
    if simulatePaymentFailure and not TEST_MODE:
        raise HTTPException(403, "Тестовый отказ оплаты отключён")
    require_enough_books(catalog_books(request.app.state.catalog_client), data.quantity)
    subscription_id = str(uuid4())
    next_order_at = datetime.now(timezone.utc).isoformat()
    with database(DATABASE_PATH) as connection:
        connection.execute("""
            INSERT INTO subscriptions (
                id, user_id, quantity, interval_days,
                status, next_order_at, simulate_payment_failure
            ) VALUES (?, ?, ?, ?, 'ACTIVE', ?, ?)
        """, (
            subscription_id, user_id, data.quantity,
            data.intervalDays, next_order_at, simulatePaymentFailure,
        ))
    return {
        "id": subscription_id,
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
    return [{key: value for key, value in dict(row).items() if value is not None} for row in rows]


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
