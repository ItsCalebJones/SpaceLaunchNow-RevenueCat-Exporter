"""Tests for the RevenueCat webhook receiver and recent-transactions metrics."""

import collections
import json
from datetime import datetime, timezone

import pytest
import requests

import exporter

RECENT = "revenuecat_recent_transaction_purchased_at_seconds"

PURCHASED_MS = 1753300000000
EXPIRES_MS = 1784836000000
EXPIRES_DATE = datetime.fromtimestamp(EXPIRES_MS / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def make_event(**over):
    event = {
        "id": "evt-base",
        "type": "INITIAL_PURCHASE",
        "app_user_id": "$RCAnonymousID:82fa4c7d9e2f1a3b5c6d7e8f90a1db36",
        "product_id": "sln_production_yearly",
        "store": "APP_STORE",
        "environment": "PRODUCTION",
        "period_type": "NORMAL",
        "price": 19.99,
        "purchased_at_ms": PURCHASED_MS,
        "expiration_at_ms": EXPIRES_MS,
    }
    event.update(over)
    return event


def value(name, labels=None):
    return exporter.REGISTRY.get_sample_value(name, labels or {})


@pytest.fixture(autouse=True)
def fresh_buffer(monkeypatch):
    monkeypatch.setattr(exporter, "RECENT_EVENTS", collections.deque(maxlen=25))
    exporter.RECENT.clear()


# --- classification -------------------------------------------------------

def test_classify_trial_start():
    assert exporter.classify_event(make_event(period_type="TRIAL")) == "trial"


def test_classify_new_subscription():
    assert exporter.classify_event(make_event(period_type="NORMAL")) == "new_subscription"


def test_classify_trial_conversion():
    event = make_event(type="RENEWAL", is_trial_conversion=True)
    assert exporter.classify_event(event) == "conversion"


def test_classify_renewal():
    event = make_event(type="RENEWAL", is_trial_conversion=False)
    assert exporter.classify_event(event) == "renewal"


def test_classify_one_time_purchase():
    assert exporter.classify_event(make_event(type="NON_RENEWING_PURCHASE")) == "purchase"


def test_classify_cancellation():
    assert exporter.classify_event(make_event(type="CANCELLATION")) == "cancellation"


# --- masking and label formatting ----------------------------------------

def test_mask_user_id_strips_prefix_and_keeps_ends():
    masked = exporter.mask_user_id("$RCAnonymousID:82fa4c7d9e2f1a3b5c6d7e8f90a1db36")
    assert masked == "82fa…db36"


def test_mask_user_id_short_ids_unchanged():
    assert exporter.mask_user_id("user42") == "user42"


# --- recent transactions gauge -------------------------------------------

def expected_labels(**over):
    labels = {
        "event_id": "evt-base",
        "user": "82fa…db36",
        "store": "App Store",
        "product": "sln_production_yearly",
        "type": "new_subscription",
        "revenue": "$19.99",
        "expires": EXPIRES_DATE,
    }
    labels.update(over)
    return labels


def test_transaction_event_lands_in_recent_gauge():
    exporter.handle_webhook_event(make_event())
    assert value(RECENT, expected_labels()) == PURCHASED_MS / 1000


def test_trial_shows_dash_revenue():
    exporter.handle_webhook_event(make_event(id="evt-trial", period_type="TRIAL", price=0))
    labels = expected_labels(event_id="evt-trial", type="trial", revenue="—")
    assert value(RECENT, labels) == PURCHASED_MS / 1000


def test_missing_expiration_shows_dash():
    exporter.handle_webhook_event(make_event(id="evt-noexp", expiration_at_ms=None))
    labels = expected_labels(event_id="evt-noexp", expires="—")
    assert value(RECENT, labels) == PURCHASED_MS / 1000


def test_play_store_label():
    exporter.handle_webhook_event(make_event(id="evt-play", store="PLAY_STORE"))
    labels = expected_labels(event_id="evt-play", store="Play Store")
    assert value(RECENT, labels) == PURCHASED_MS / 1000


def test_buffer_evicts_oldest(monkeypatch):
    monkeypatch.setattr(exporter, "RECENT_EVENTS", collections.deque(maxlen=2))
    exporter.handle_webhook_event(make_event(id="evt-1"))
    exporter.handle_webhook_event(make_event(id="evt-2"))
    exporter.handle_webhook_event(make_event(id="evt-3"))
    assert value(RECENT, expected_labels(event_id="evt-1")) is None
    assert value(RECENT, expected_labels(event_id="evt-2")) == PURCHASED_MS / 1000
    assert value(RECENT, expected_labels(event_id="evt-3")) == PURCHASED_MS / 1000


def test_sandbox_events_ignored():
    exporter.handle_webhook_event(make_event(id="evt-sandbox", environment="SANDBOX"))
    assert value(RECENT, expected_labels(event_id="evt-sandbox")) is None


def test_non_transaction_events_counted_but_not_tabled():
    before = value("revenuecat_webhook_events_total", {"type": "cancellation"}) or 0
    exporter.handle_webhook_event(make_event(id="evt-cancel", type="CANCELLATION"))
    assert value("revenuecat_webhook_events_total", {"type": "cancellation"}) == before + 1
    assert value(RECENT, expected_labels(event_id="evt-cancel", type="cancellation")) is None


def test_test_events_ignored_entirely():
    before = value("revenuecat_webhook_events_total", {"type": "test"})
    exporter.handle_webhook_event(make_event(id="evt-test", type="TEST"))
    assert value("revenuecat_webhook_events_total", {"type": "test"}) == before


# --- webhook HTTP server --------------------------------------------------

@pytest.fixture
def webhook_server():
    server, thread = exporter.start_webhook_server(0, "sekrit")
    port = server.server_address[1]
    yield f"http://127.0.0.1:{port}"
    server.shutdown()
    thread.join(timeout=5)


def post_event(url, event, auth="sekrit"):
    headers = {"Content-Type": "application/json"}
    if auth is not None:
        headers["Authorization"] = auth
    return requests.post(url, data=json.dumps({"api_version": "1.0", "event": event}), headers=headers, timeout=5)


def test_webhook_accepts_authorized_event(webhook_server):
    resp = post_event(webhook_server, make_event(id="evt-http"))
    assert resp.status_code == 200
    assert value(RECENT, expected_labels(event_id="evt-http")) == PURCHASED_MS / 1000


def test_webhook_rejects_bad_auth(webhook_server):
    resp = post_event(webhook_server, make_event(id="evt-bad"), auth="wrong")
    assert resp.status_code == 401
    assert value(RECENT, expected_labels(event_id="evt-bad")) is None


def test_webhook_rejects_malformed_json(webhook_server):
    resp = requests.post(webhook_server, data="not json", headers={"Authorization": "sekrit"}, timeout=5)
    assert resp.status_code == 400


def test_webhook_disabled_without_token():
    server, thread = exporter.start_webhook_server(0, None)
    port = server.server_address[1]
    try:
        resp = post_event(f"http://127.0.0.1:{port}", make_event(id="evt-off"))
        assert resp.status_code == 503
        assert value(RECENT, expected_labels(event_id="evt-off")) is None
    finally:
        server.shutdown()
        thread.join(timeout=5)
