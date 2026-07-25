"""Prometheus exporter for RevenueCat overview metrics and webhook events."""

import collections
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests
from prometheus_client import REGISTRY, Counter, Gauge, start_http_server

API_BASE = "https://api.revenuecat.com/v2"

GAUGES = {
    "active_trials": Gauge("revenuecat_active_trials", "Active trials (total)"),
    "active_subscriptions": Gauge("revenuecat_active_subscriptions", "Active subscriptions (total)"),
    "mrr": Gauge("revenuecat_mrr_usd", "Monthly recurring revenue"),
    "revenue": Gauge("revenuecat_revenue_28d_usd", "Revenue, last 28 days"),
    "new_customers": Gauge("revenuecat_new_customers_28d", "New customers, last 28 days"),
    "active_users": Gauge("revenuecat_active_users_28d", "Active users, last 28 days"),
}
OTHER = Gauge(
    "revenuecat_overview_metric",
    "RevenueCat overview metric with no dedicated gauge",
    ["id", "unit", "period"],
)
FETCH_SUCCESS = Gauge("revenuecat_fetch_success", "1 if the last RevenueCat API fetch succeeded")
LAST_FETCH = Gauge("revenuecat_last_fetch_timestamp_seconds", "Unix time of the last successful fetch")

RECENT = Gauge(
    "revenuecat_recent_transaction_purchased_at_seconds",
    "Purchase time of a recent RevenueCat transaction; display fields ride on labels",
    ["event_id", "user", "store", "product", "type", "revenue", "expires"],
)
WEBHOOK_EVENTS = Counter(
    "revenuecat_webhook_events",
    "Production RevenueCat webhook events received, by friendly type",
    ["type"],
)
WEBHOOK_REQUESTS = Counter(
    "revenuecat_webhook_requests",
    "Webhook HTTP requests, by outcome",
    ["status"],
)

RECENT_EVENTS = collections.deque(maxlen=int(os.environ.get("RC_RECENT_EVENTS_LIMIT", "25")))
RECENT_LOCK = threading.Lock()

# Event types that show up in the recent-transactions table; everything else
# (cancellations, billing issues, ...) is only counted in WEBHOOK_EVENTS.
TRANSACTION_TYPES = {"trial", "new_subscription", "conversion", "renewal", "purchase", "product_change"}

STORES = {
    "APP_STORE": "App Store",
    "MAC_APP_STORE": "Mac App Store",
    "PLAY_STORE": "Play Store",
    "AMAZON": "Amazon",
    "STRIPE": "Stripe",
    "RC_BILLING": "Web",
    "PROMOTIONAL": "Promotional",
}

log = logging.getLogger("revenuecat_exporter")


def fetch_overview(project_id, api_key, currency):
    resp = requests.get(
        f"{API_BASE}/projects/{project_id}/metrics/overview",
        headers={"Authorization": f"Bearer {api_key}"},
        params={"currency": currency},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["metrics"]


def update_gauges(metrics):
    for metric in metrics:
        gauge = GAUGES.get(metric["id"])
        if gauge is not None:
            gauge.set(metric["value"])
        else:
            OTHER.labels(
                id=metric["id"],
                unit=metric.get("unit", ""),
                period=metric.get("period", ""),
            ).set(metric["value"])


def classify_event(event):
    etype = event.get("type", "")
    if etype == "INITIAL_PURCHASE":
        return "trial" if event.get("period_type") == "TRIAL" else "new_subscription"
    if etype == "RENEWAL":
        return "conversion" if event.get("is_trial_conversion") else "renewal"
    if etype == "NON_RENEWING_PURCHASE":
        return "purchase"
    return etype.lower()


def mask_user_id(app_user_id):
    uid = (app_user_id or "").removeprefix("$RCAnonymousID:")
    if len(uid) <= 8:
        return uid
    return f"{uid[:4]}…{uid[-4:]}"


def _format_revenue(price):
    return f"${price:.2f}" if price else "—"


def _format_expires(expiration_ms):
    if not expiration_ms:
        return "—"
    return datetime.fromtimestamp(expiration_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def _refresh_recent_gauge():
    RECENT.clear()
    for entry in RECENT_EVENTS:
        RECENT.labels(**entry["labels"]).set(entry["value"])


def handle_webhook_event(event):
    if event.get("type") == "TEST" or event.get("environment") != "PRODUCTION":
        return
    friendly = classify_event(event)
    WEBHOOK_EVENTS.labels(type=friendly).inc()
    if friendly not in TRANSACTION_TYPES:
        return
    store = event.get("store", "")
    entry = {
        "labels": {
            "event_id": event.get("id", ""),
            "user": mask_user_id(event.get("app_user_id")),
            "store": STORES.get(store, store.replace("_", " ").title()),
            "product": event.get("product_id", ""),
            "type": friendly,
            "revenue": _format_revenue(event.get("price")),
            "expires": _format_expires(event.get("expiration_at_ms")),
        },
        "value": (event.get("purchased_at_ms") or event.get("event_timestamp_ms") or 0) / 1000,
    }
    with RECENT_LOCK:
        RECENT_EVENTS.append(entry)
        _refresh_recent_gauge()


class _WebhookHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        token = self.server.auth_token
        if not token:
            WEBHOOK_REQUESTS.labels(status="disabled").inc()
            return self._respond(503, "webhook disabled: RC_WEBHOOK_AUTH_TOKEN not configured")
        if self.headers.get("Authorization") != token:
            WEBHOOK_REQUESTS.labels(status="unauthorized").inc()
            return self._respond(401, "unauthorized")
        try:
            length = int(self.headers.get("Content-Length", 0))
            event = json.loads(self.rfile.read(length))["event"]
        except (ValueError, KeyError, TypeError):
            WEBHOOK_REQUESTS.labels(status="invalid").inc()
            return self._respond(400, "bad payload")
        handle_webhook_event(event)
        WEBHOOK_REQUESTS.labels(status="ok").inc()
        self._respond(200, "ok")

    def _respond(self, code, text):
        body = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        log.info("webhook: " + fmt, *args)


def start_webhook_server(port, auth_token):
    server = ThreadingHTTPServer(("", port), _WebhookHandler)
    server.auth_token = auth_token
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="webhook")
    thread.start()
    return server, thread


def poll_once(project_id, api_key, currency):
    try:
        update_gauges(fetch_overview(project_id, api_key, currency))
    except Exception:
        log.exception("RevenueCat fetch failed; keeping last-good values")
        FETCH_SUCCESS.set(0)
        return False
    FETCH_SUCCESS.set(1)
    LAST_FETCH.set(time.time())
    return True


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    project_id = os.environ["RC_PROJECT_ID"]
    api_key = os.environ["RC_API_KEY"]
    currency = os.environ.get("RC_CURRENCY", "USD")
    interval = int(os.environ.get("RC_POLL_INTERVAL_SECONDS", "600"))
    port = int(os.environ.get("PORT", "9000"))

    webhook_port = int(os.environ.get("RC_WEBHOOK_PORT", "9001"))
    webhook_token = os.environ.get("RC_WEBHOOK_AUTH_TOKEN")

    start_http_server(port)
    start_webhook_server(webhook_port, webhook_token)
    if webhook_token:
        log.info("Webhook receiver on :%d", webhook_port)
    else:
        log.warning("RC_WEBHOOK_AUTH_TOKEN not set; webhook receiver on :%d is disabled (503)", webhook_port)
    log.info("Serving metrics on :%d, polling every %ds", port, interval)
    while True:
        poll_once(project_id, api_key, currency)
        time.sleep(interval)


if __name__ == "__main__":
    main()
