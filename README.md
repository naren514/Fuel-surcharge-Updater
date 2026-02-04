# fuel-updater

Fuel Surcharge Updater: **EIA (US diesel national average) → Oracle OTM rate factor**.

This service fetches the latest weekly U.S. on-highway diesel national average from the **EIA API v2**, compares it to the **latest effective date** in OTM for a given Rate Factor Source, and **POSTs a new rate factor** if the EIA week is newer.

## What it does

- Calls EIA v2 for series `EMD_EPD2D_PTE_NUS_DPG` (latest weekly value, $/gal)
- Fetches current OTM rate factors for a `rateFactorSourceId`
- Finds the item with the **max effectiveDate**
- If `EIA_period_date > OTM_latest_effective_date`:
  - posts a new rate factor to OTM with:
    - `effectiveDate = EIA_period_date` (date-only)
    - `expirationDate = effectiveDate + 7 days` (date-only)
    - `factorValue = EIA price`

Decision is **date-only** (ignores value differences).

## Environment variables

Required:
- `EIA_API_KEY`
- `OTM_BASE` (base URL, e.g. `https://...`)
- `OTM_USER`
- `OTM_PASS`

Optional:
- `RATE_FACTOR_SOURCE_ID` (default: `THG.DOE_NATIONAL_AVERAGE`)
- `DOMAIN_NAME` (default: `THG`)
- `DEBUG` (`1` to include tracebacks in API errors)

## Run locally (API)

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

export EIA_API_KEY=...
export OTM_BASE=...
export OTM_USER=...
export OTM_PASS=...

uvicorn main:app --reload --port 8080
```

Endpoints:
- `GET /healthz`
- `GET /ui` (simple button UI)
- `POST /run?dry_run=1` (dry run)
- `POST /run` (executes + posts if needed)

## Run via Docker

```bash
docker build -t fuel-updater .
docker run --rm -p 8080:8080 \
  -e EIA_API_KEY=... \
  -e OTM_BASE=... \
  -e OTM_USER=... \
  -e OTM_PASS=... \
  fuel-updater
```

## Deploy as a scheduled process (Google Cloud Run + Cloud Scheduler)

This service is container-ready and works well with **Cloud Run** (for hosting) + **Cloud Scheduler** (to trigger it on a schedule).

### 1) Build & deploy to Cloud Run

From this repo directory:

```bash
# Set these
PROJECT_ID="your-gcp-project"
REGION="us-central1"
SERVICE_NAME="fuel-surcharge-updater"

gcloud config set project "$PROJECT_ID"

# Build container and push to Artifact Registry (Cloud Build)
gcloud builds submit --tag "gcr.io/$PROJECT_ID/$SERVICE_NAME" .

# Deploy to Cloud Run
gcloud run deploy "$SERVICE_NAME" \
  --image "gcr.io/$PROJECT_ID/$SERVICE_NAME" \
  --region "$REGION" \
  --allow-unauthenticated
```

**Set secrets / env vars** (recommended: Secret Manager; simplest: Cloud Run env vars):

```bash
gcloud run services update "$SERVICE_NAME" \
  --region "$REGION" \
  --set-env-vars "EIA_API_KEY=..." \
  --set-env-vars "OTM_BASE=..." \
  --set-env-vars "OTM_USER=..." \
  --set-env-vars "OTM_PASS=..." \
  --set-env-vars "RATE_FACTOR_SOURCE_ID=THG.DOE_NATIONAL_AVERAGE" \
  --set-env-vars "DOMAIN_NAME=THG"
```

Get the Cloud Run URL:

```bash
gcloud run services describe "$SERVICE_NAME" --region "$REGION" --format='value(status.url)'
```

### 2) Create a Cloud Scheduler job to trigger `/run`

Cloud Scheduler can hit the Cloud Run endpoint on a schedule.

Example (weekly, Mondays 10:00 AM Toronto time):

```bash
RUN_URL="https://YOUR_CLOUD_RUN_URL/run"

gcloud scheduler jobs create http fuel-surcharge-updater-weekly \
  --schedule="0 10 * * 1" \
  --time-zone="America/Toronto" \
  --uri="$RUN_URL" \
  --http-method=POST \
  --headers="Content-Type=application/json" \
  --message-body='{}'
```

#### Security note (recommended)

Instead of `--allow-unauthenticated`, you can require authentication and have Cloud Scheduler use OIDC:

- Deploy Cloud Run **without** `--allow-unauthenticated`
- Create the scheduler job with `--oidc-service-account-email` (a service account with permission to invoke the service)

(If you want, tell me your GCP project + region and I’ll write the exact commands for the locked-down version.)

## Notes

- OTM calls use HTTP Basic Auth.
- Pagination is followed via `links[rel=next]` (capped).
- SSL verify is enabled by default.
