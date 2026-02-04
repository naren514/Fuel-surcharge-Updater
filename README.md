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

## Notes

- OTM calls use HTTP Basic Auth.
- Pagination is followed via `links[rel=next]` (capped).
- SSL verify is enabled by default.
