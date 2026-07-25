# SpaceLaunchNow RevenueCat Exporter

Tiny Prometheus exporter that polls the [RevenueCat API v2 overview-metrics
endpoint](https://www.revenuecat.com/docs/api-v2) and serves the results as
gauges on `:9000/metrics`. Prometheus scrapes read cached values — the
RevenueCat API is only hit once per poll interval.

It also runs a [RevenueCat webhook](https://www.revenuecat.com/docs/integrations/webhooks)
receiver on `:9001` that keeps the most recent production transactions
(trials, new subs, renewals, conversions) in memory and exposes them as
labeled series — this powers the Grafana "Recent Transactions" table. The
buffer is in-memory only (the exporter stays stateless), but that does not
lose data: Prometheus persists every scraped series, and the dashboard
table reads history via `last_over_time(...[30d])`, so it survives
exporter restarts up to Prometheus's retention window.

Deployed to the SpaceLaunchNow cluster via
[SpaceLaunchNow-GitOps](https://github.com/ItsCalebJones/SpaceLaunchNow-GitOps)
(`manifests/infrastructure/revenuecat-exporter/`).

## Metrics

| Metric | Source id |
| --- | --- |
| `revenuecat_active_trials` | `active_trials` |
| `revenuecat_active_subscriptions` | `active_subscriptions` |
| `revenuecat_mrr_usd` | `mrr` |
| `revenuecat_revenue_28d_usd` | `revenue` |
| `revenuecat_new_customers_28d` | `new_customers` |
| `revenuecat_active_users_28d` | `active_users` |
| `revenuecat_overview_metric{id,unit,period}` | any id not listed above |
| `revenuecat_fetch_success` | 1/0 — last API fetch outcome |
| `revenuecat_last_fetch_timestamp_seconds` | unix time of last success |
| `revenuecat_recent_transaction_purchased_at_seconds{event_id,user,store,product,type,revenue,expires}` | last N production transactions from webhooks; value = purchase unix time |
| `revenuecat_webhook_events_total{type}` | production webhook events by friendly type (`trial`, `new_subscription`, `conversion`, `renewal`, `cancellation`, ...) |
| `revenuecat_webhook_requests_total{status}` | webhook HTTP outcomes (`ok`, `unauthorized`, `invalid`, `disabled`) |

On API failure the exporter keeps serving last-good values and flips
`revenuecat_fetch_success` to 0 — alert on that or on staleness.

Webhook notes: the `user` label is masked (`82fa…db36`), sandbox and `TEST`
events are ignored, and non-transaction events (cancellations, billing
issues) are only counted, never shown in the recent-transactions series.
The receiver requires the request `Authorization` header to exactly match
`RC_WEBHOOK_AUTH_TOKEN`; without that env var it answers 503.

## Configuration

| Env var | Required | Default | Notes |
| --- | --- | --- | --- |
| `RC_API_KEY` | yes | — | RevenueCat v2 secret key, **read-only metrics scope** |
| `RC_PROJECT_ID` | yes | — | e.g. `projbe17841f` |
| `RC_CURRENCY` | no | `USD` | |
| `RC_POLL_INTERVAL_SECONDS` | no | `600` | |
| `PORT` | no | `9000` | metrics port |
| `RC_WEBHOOK_PORT` | no | `9001` | webhook receiver port |
| `RC_WEBHOOK_AUTH_TOKEN` | no | — | required `Authorization` header value; unset = webhook disabled (503) |
| `RC_RECENT_EVENTS_LIMIT` | no | `25` | ring-buffer size for recent transactions |

## Local development

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -v

$env:RC_API_KEY = "sk_..."; $env:RC_PROJECT_ID = "projbe17841f"
.venv\Scripts\python exporter.py
# curl http://localhost:9000/metrics
```

## Releasing

1. Tag: `git tag vX.Y.Z && git push origin vX.Y.Z`
2. CI builds and pushes `registry.digitalocean.com/sln-prod-registry-01/sln-revenuecat-exporter:vX.Y.Z`
   (requires the `DIGITALOCEAN_ACCESS_TOKEN_SLN` repo secret).
3. Bump `image:` in the GitOps deployment manifest and let ArgoCD sync.
