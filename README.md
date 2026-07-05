# SpaceLaunchNow RevenueCat Exporter

Tiny Prometheus exporter that polls the [RevenueCat API v2 overview-metrics
endpoint](https://www.revenuecat.com/docs/api-v2) and serves the results as
gauges on `:9000/metrics`. Prometheus scrapes read cached values — the
RevenueCat API is only hit once per poll interval.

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

On API failure the exporter keeps serving last-good values and flips
`revenuecat_fetch_success` to 0 — alert on that or on staleness.

## Configuration

| Env var | Required | Default | Notes |
| --- | --- | --- | --- |
| `RC_API_KEY` | yes | — | RevenueCat v2 secret key, **read-only metrics scope** |
| `RC_PROJECT_ID` | yes | — | e.g. `projbe17841f` |
| `RC_CURRENCY` | no | `USD` | |
| `RC_POLL_INTERVAL_SECONDS` | no | `600` | |
| `PORT` | no | `9000` | |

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
