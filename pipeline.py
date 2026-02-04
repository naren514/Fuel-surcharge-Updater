# pipeline.py
# Flow: OTM latest (by date) -> EIA latest (date) -> if EIA date > OTM date, POST (date-only eff/exp)

from __future__ import annotations

import os
import sys
import time
import datetime as dt
from typing import Dict, Any, List, Optional, Tuple

import requests
from requests.auth import HTTPBasicAuth

# -------- Settings --------
TIMEOUT = 25
VERIFY_SSL = True
RATE_FACTOR_SOURCE_ID_DEFAULT = "THG.DOE_NATIONAL_AVERAGE"

# -------- Small utils --------
def _clean(s: Optional[str]) -> str:
    return (s or "").strip()

def _as_date(val: Optional[str]) -> Optional[dt.date]:
    """Parse 'YYYY-MM-DD' or ISO8601-with-Z to a date (UTC date component)."""
    if not val:
        return None
    val = val.strip()
    fmts = ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S.%fZ")
    for f in fmts:
        try:
            d = dt.datetime.strptime(val, f)
            return d.date()
        except ValueError:
            continue
    return None

def _week_window_dates(monday: dt.date) -> Tuple[str, str]:
    """
    Return date-only strings for effective/expiration:
    - effectiveDate.value: 'YYYY-MM-DD' (monday)
    - expirationDate.value: 'YYYY-MM-DD' (monday + 7)
    """
    eff = monday.isoformat()
    exp = (monday + dt.timedelta(days=7)).isoformat()
    return eff, exp

# -------- OTM: list + latest --------
def _otm_url(otm_base: str, rfs_id: str) -> str:
    return f"{_clean(otm_base).rstrip('/')}/logisticsRestApi/resources-int/v2/rateFactorSources/{_clean(rfs_id)}/rateFactors"

def _http_get_json(url: str, user: str, pwd: str) -> Dict[str, Any]:
    headers = {"Accept": "*/*"}  # per your requirement
    resp = requests.get(
        url,
        headers=headers,
        auth=HTTPBasicAuth(_clean(user), _clean(pwd)),
        timeout=TIMEOUT,
        verify=VERIFY_SSL,
    )
    print(f">>> GET {url}")
    print(f"<<< status: {resp.status_code}")
    if resp.status_code >= 400:
        print("<<< body:", resp.text[:2000], file=sys.stderr)
        resp.raise_for_status()
    return resp.json() if resp.text else {}

def _follow_next_link(js: Dict[str, Any]) -> Optional[str]:
    links = js.get("links") or []
    if isinstance(links, list):
        for lk in links:
            if isinstance(lk, dict) and lk.get("rel") == "next":
                href = (lk.get("href") or "").strip()
                if href:
                    return href
    return None

def otm_list_ratefactors(
    otm_base: str,
    rfs_id: str,
    user: str,
    pwd: str,
    *,
    follow_pagination: bool = True,
    page_cap: int = 10,
) -> List[Dict[str, Any]]:
    """Fetch all current rate factors (following pagination if present)."""
    url = _otm_url(otm_base, rfs_id)
    all_items: List[Dict[str, Any]] = []
    pages = 0
    while True:
        pages += 1
        js = _http_get_json(url, user, pwd)
        items = js.get("items") or []
        if not isinstance(items, list):
            items = []
        all_items.extend(items)
        if not follow_pagination or pages >= page_cap:
            break
        nxt = _follow_next_link(js)
        if not nxt:
            break
        url = nxt
    print(f"<<< collected {len(all_items)} items across {pages} page(s)")
    return all_items

def _get_effective_value(item: Dict[str, Any]) -> Optional[str]:
    eff = item.get("effectiveDate")
    if isinstance(eff, dict):
        return eff.get("value")
    if isinstance(eff, str):
        return eff
    return None

def otm_latest_ratefactor(
    otm_base: str,
    rfs_id: str,
    user: str,
    pwd: str,
) -> Optional[Dict[str, Any]]:
    """Return the item with the max effectiveDate (by date)."""
    items = otm_list_ratefactors(otm_base, rfs_id, user, pwd)
    best_it = None
    best_dt: Optional[dt.date] = None
    for it in items:
        eff_dt = _as_date(_get_effective_value(it))
        if eff_dt is None:
            continue
        if best_dt is None or eff_dt > best_dt:
            best_dt, best_it = eff_dt, it
    if best_it:
        print(">>> latest OTM effectiveDate:", _get_effective_value(best_it))
    return best_it

# -------- OTM: POST (singular; date-only eff/exp) --------
def otm_post_ratefactor(
    otm_base: str,
    rfs_id: str,
    effective_date_yyyy_mm_dd: str,  # date-only
    value: float,
    domain_name: str,
    expiration_date_yyyy_mm_dd: str,  # date-only
    user: str,
    pwd: str,
) -> Dict[str, Any]:
    """POST a single rateFactor (singular payload) with Basic auth (no insert/update dates)."""
    url = _otm_url(otm_base, rfs_id)

    payload = {
        "effectiveDate": {"value": effective_date_yyyy_mm_dd},   # date-only
        "expirationDate": {"value": expiration_date_yyyy_mm_dd}, # date-only
        "factorValue": float(value),
        "isProcessed": False,
        "domainName": domain_name,
    }
    headers = {
        "Accept": "*/*",
        "Content-Type": "application/vnd.oracle.resource+json;type=singular",
    }

    print(">>> OTM POST:", url)
    print("Payload:", payload)
    resp = requests.post(
        url,
        json=payload,
        headers=headers,
        auth=HTTPBasicAuth(_clean(user), _clean(pwd)),
        timeout=TIMEOUT,
        verify=VERIFY_SSL,
    )
    print("<<< OTM POST status:", resp.status_code)
    if resp.status_code >= 400:
        print("<<< body:", resp.text[:2000], file=sys.stderr)
        resp.raise_for_status()
    return {"request_payload": payload, "response": (resp.json() if resp.text else {"status": "no-body"})}

# -------- EIA v2: latest national diesel --------
def fetch_eia_us_diesel() -> Tuple[dt.date, float]:
    """
    Fetch the latest weekly U.S. on-highway diesel national average via EIA API v2.
    Series: EMD_EPD2D_PTE_NUS_DPG (value in $/gal), sorted desc, length=1.
    """
    api_key = _clean(os.getenv("EIA_API_KEY"))
    if not api_key:
        raise RuntimeError("EIA_API_KEY not set")

    base = "https://api.eia.gov/v2/petroleum/pri/gnd/data/"
    params = {
        "frequency": "weekly",
        "data[0]": "value",
        "facets[series][]": "EMD_EPD2D_PTE_NUS_DPG",
        "sort[0][column]": "period",
        "sort[0][direction]": "desc",
        "length": 1,
        "offset": 0,
        "api_key": api_key,
    }

    for attempt in range(1, 5):
        r = requests.get(base, params=params, timeout=TIMEOUT)
        try:
            r.raise_for_status()
            js = r.json()
            data = js.get("response", {}).get("data", [])
            if not data:
                raise RuntimeError("EIA API returned no rows")
            row = data[0]
            period = dt.date.fromisoformat(row["period"])  # e.g., "2025-09-08"
            value = float(row["value"])
            print(">>> EIA latest:", period, value)
            return period, value
        except Exception:
            if attempt == 4:
                raise
            time.sleep(1.5 * attempt)

# -------- Orchestrator --------
def run_pipeline(
    *,
    otm_base: str,
    otm_user: str,
    otm_pass: str,
    rate_factor_source_id: str,
    domain_name: str,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Rule:
      - Only compare effective dates.
      - Post only if EIA period date > latest OTM effective date.
      - Ignore value differences.
    """
    # EIA
    eia_monday, eia_price = fetch_eia_us_diesel()
    eff_date_str, exp_date_str = _week_window_dates(eia_monday)

    # OTM latest (by date)
    latest = otm_latest_ratefactor(otm_base, rate_factor_source_id, otm_user, otm_pass)
    latest_eff_val = _get_effective_value(latest) if latest else None
    latest_eff_date = _as_date(latest_eff_val) if latest_eff_val else None

    # Decide by date only
    should_post = (latest_eff_date is None) or (eia_monday > latest_eff_date)

    if not should_post:
        return {
            "status": "already_set_or_newer_not_needed",
            "reason": "EIA period date is not later than OTM latest effective date",
            "eia": {"period": eia_monday.isoformat(), "price": eia_price},
            "otm_latest": {"effectiveDate": latest_eff_val} if latest_eff_val else {"effectiveDate": None},
        }

    if dry_run:
        return {
            "status": "dry_run",
            "reason": "EIA period is later than OTM latest effective date",
            "eia": {"period": eia_monday.isoformat(), "price": eia_price},
            "otm_latest": {"effectiveDate": latest_eff_val} if latest_eff_val else {"effectiveDate": None},
            "would_post": {
                "effectiveDate": eff_date_str,
                "expirationDate": exp_date_str,
                "factorValue": eia_price,
                "isProcessed": False,
                "domainName": domain_name,
            },
        }

    # POST (date-only eff/exp)
    post_result = otm_post_ratefactor(
        otm_base,
        rate_factor_source_id,
        eff_date_str,
        eia_price,           # value is posted but not used for the decision
        domain_name,
        exp_date_str,
        otm_user,
        otm_pass,
    )
    return {
        "status": "posted",
        "eia": {"period": eia_monday.isoformat(), "price": eia_price},
        "otm_latest_before": {"effectiveDate": latest_eff_val} if latest_eff_val else {"effectiveDate": None},
        "otm_post": post_result,
    }

# -------- CLI (optional quick test) --------
if __name__ == "__main__":
    OTM_BASE = _clean(os.getenv("OTM_BASE"))
    OTM_USER = _clean(os.getenv("OTM_USER"))
    OTM_PASS = _clean(os.getenv("OTM_PASS"))
    RFS_ID   = _clean(os.getenv("RATE_FACTOR_SOURCE_ID") or RATE_FACTOR_SOURCE_ID_DEFAULT)
    DOMAIN   = _clean(os.getenv("DOMAIN_NAME") or "THG")
    DRY_RUN  = (_clean(os.getenv("DRY_RUN")) in ("1", "true", "True"))

    missing = [k for k, v in {
        "EIA_API_KEY": _clean(os.getenv("EIA_API_KEY")),
        "OTM_BASE": OTM_BASE,
        "OTM_USER": OTM_USER,
        "OTM_PASS": OTM_PASS,
    }.items() if not v]
    if missing:
        print(f"Missing env vars: {', '.join(missing)}", file=sys.stderr)
        sys.exit(1)

    result = run_pipeline(
        otm_base=OTM_BASE,
        otm_user=OTM_USER,
        otm_pass=OTM_PASS,
        rate_factor_source_id=RFS_ID,
        domain_name=DOMAIN,
        dry_run=DRY_RUN,
    )
    import json
    print(json.dumps(result, indent=2))
