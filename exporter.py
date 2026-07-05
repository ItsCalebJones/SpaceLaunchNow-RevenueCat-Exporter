"""Prometheus exporter for RevenueCat overview metrics."""

import logging
import os
import time

import requests
from prometheus_client import REGISTRY, Gauge, start_http_server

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

    start_http_server(port)
    log.info("Serving metrics on :%d, polling every %ds", port, interval)
    while True:
        poll_once(project_id, api_key, currency)
        time.sleep(interval)


if __name__ == "__main__":
    main()
