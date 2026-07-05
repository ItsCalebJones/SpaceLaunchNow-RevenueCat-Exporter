import exporter

SAMPLE = [
    {"id": "active_trials", "value": 35, "unit": "#", "period": "P0D"},
    {"id": "active_subscriptions", "value": 461, "unit": "#", "period": "P0D"},
    {"id": "mrr", "value": 842.5, "unit": "$", "period": "P28D"},
    {"id": "revenue", "value": 1423.0, "unit": "$", "period": "P28D"},
    {"id": "new_customers", "value": 2483, "unit": "#", "period": "P28D"},
    {"id": "active_users", "value": 51025, "unit": "#", "period": "P28D"},
]


def value(name, labels=None):
    return exporter.REGISTRY.get_sample_value(name, labels or {})


def test_known_ids_map_to_named_gauges():
    exporter.update_gauges(SAMPLE)
    assert value("revenuecat_active_trials") == 35
    assert value("revenuecat_active_subscriptions") == 461
    assert value("revenuecat_mrr_usd") == 842.5
    assert value("revenuecat_revenue_28d_usd") == 1423.0
    assert value("revenuecat_new_customers_28d") == 2483
    assert value("revenuecat_active_users_28d") == 51025


def test_unknown_id_falls_through_to_labeled_gauge():
    exporter.update_gauges([{"id": "brand_new", "value": 7, "unit": "#", "period": "P7D"}])
    assert value("revenuecat_overview_metric", {"id": "brand_new", "unit": "#", "period": "P7D"}) == 7


def test_poll_once_success_sets_health_gauges(monkeypatch):
    monkeypatch.setattr(exporter, "fetch_overview", lambda *a: SAMPLE)
    assert exporter.poll_once("proj", "key", "USD") is True
    assert value("revenuecat_fetch_success") == 1
    assert value("revenuecat_last_fetch_timestamp_seconds") > 0


def test_poll_once_failure_keeps_last_good_and_flips_success(monkeypatch):
    monkeypatch.setattr(exporter, "fetch_overview", lambda *a: SAMPLE)
    exporter.poll_once("proj", "key", "USD")
    good_ts = value("revenuecat_last_fetch_timestamp_seconds")

    def boom(*a):
        raise RuntimeError("api down")

    monkeypatch.setattr(exporter, "fetch_overview", boom)
    assert exporter.poll_once("proj", "key", "USD") is False
    assert value("revenuecat_fetch_success") == 0
    assert value("revenuecat_mrr_usd") == 842.5
    assert value("revenuecat_last_fetch_timestamp_seconds") == good_ts
