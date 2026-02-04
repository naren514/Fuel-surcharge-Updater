# main.py
import os
import traceback
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse

from pipeline import run_pipeline

app = FastAPI(title="Fuel Surcharge Updater (EIA → OTM)")

# Env config (strip to avoid stray whitespace/newlines)
OTM_BASE = (os.getenv("OTM_BASE") or "").strip()
OTM_USER = (os.getenv("OTM_USER") or "").strip()
OTM_PASS = (os.getenv("OTM_PASS") or "").strip()
RATE_FACTOR_SOURCE_ID = (os.getenv("RATE_FACTOR_SOURCE_ID") or "THG.DOE_NATIONAL_AVERAGE").strip()
DOMAIN_NAME = (os.getenv("DOMAIN_NAME") or "THG").strip()
DEBUG = (os.getenv("DEBUG") or "0") in ("1", "true", "True")

@app.get("/healthz", response_class=PlainTextResponse)
def healthz():
    return "ok"

@app.get("/ui", response_class=HTMLResponse)
def ui():
    return """
    <html>
      <head><title>Fuel Surcharge Updater</title></head>
      <body style="font-family: system-ui; margin: 40px;">
        <h2>Fuel Surcharge Updater</h2>
        <p>Fetches EIA v2, checks OTM latest, posts if needed (date-only effective/expiration).</p>
        <button onclick="runNow()" style="padding:10px 16px;">Run Now</button>
        <label style="margin-left:12px;">
          <input id="dry" type="checkbox" /> Dry run (no POST)
        </label>
        <pre id="out" style="margin-top:20px; white-space: pre-wrap;"></pre>
        <script>
        async function runNow() {
          const dry = document.getElementById('dry').checked ? '?dry_run=1' : '';
          const r = await fetch('/run' + dry, {method:'POST'});
          const t = await r.text();
          document.getElementById('out').textContent = t;
        }
        </script>
      </body>
    </html>
    """

@app.post("/run", response_class=JSONResponse)
def run(request: Request):
    dry_run = request.query_params.get("dry_run") in ("1", "true", "True")

    missing = [k for k, v in {
        "EIA_API_KEY": os.getenv("EIA_API_KEY"),
        "OTM_BASE": OTM_BASE,
        "OTM_USER": OTM_USER,
        "OTM_PASS": OTM_PASS,
    }.items() if not v]
    if missing:
        raise HTTPException(status_code=500, detail=f"Missing env vars: {', '.join(missing)}")

    try:
        result = run_pipeline(
            otm_base=OTM_BASE,
            otm_user=OTM_USER,
            otm_pass=OTM_PASS,
            rate_factor_source_id=RATE_FACTOR_SOURCE_ID,
            domain_name=DOMAIN_NAME,
            dry_run=dry_run,
        )
        return result
    except Exception as e:
        detail = {"error": str(e)}
        if DEBUG:
            detail["traceback"] = traceback.format_exc()
        raise HTTPException(status_code=500, detail=detail)
