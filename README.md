# Urban Air Quality Assistant

A production-ready web application that helps families and communities navigate severe winter smog and urban air pollution with live air quality telemetry, 24-hour outlooks, and personalized, lower-emission daily action plans.

## Features

- **City Geocoding & Browser Geolocation**: Search cities globally or use your device's location via the Open-Meteo Geocoding API (no API key required).
- **Live Air Quality & 24-Hour Forecast**: Displays US AQI, EPA category with icon + text indicators, PM2.5, PM10, NO2, O3, and a 24-hour forecast summary (peak AQI, lowest AQI, best outdoor/ventilation window, and trend).
- **Household-Tailored Action Plans**: Personalizes guidance for children, older adults, asthma/respiratory-sensitive members, commute mode, cooking fuel, work-from-home status, and HEPA air purifier availability.
- **Strict Structured Gemini Advice + Deterministic Fallback**: Uses the official `google-genai` SDK with Pydantic-validated JSON output. Automatically falls back to deterministic category- and profile-aware guidance if Gemini is unconfigured, times out, or returns invalid output — never exposing raw errors.
- **Security & Efficiency**: Per-IP sliding-window rate limiting, strict Pydantic v2 validation, prompt-injection sanitization, defensive HTTP security headers (CSP, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`), restrictive CORS, `textContent`-only DOM rendering, shared `httpx.AsyncClient` with retries, and TTL caching.
- **Accessible & Lightweight UI**: Plain HTML/CSS/JS with zero build steps, WCAG AA color contrast, non-color status cues, keyboard navigation, ARIA live regions, and `prefers-reduced-motion` support.

## Architecture

```text
+-------------------------------------------------------------------+
|                     Browser (Plain HTML/CSS/JS)                   |
|        Semantic HTML · textContent DOM · ARIA live regions        |
+---------------------------------+---------------------------------+
                                  | HTTPS (GET/POST JSON)
                                  v
+-------------------------------------------------------------------+
|                  FastAPI Application (app/main.py)                |
|  SecurityHeadersMiddleware · CORS · Structured JSON Logs · /health|
+---------------------------------+---------------------------------+
                                  |
             +--------------------+--------------------+
             v                                         v
+----------------------------+            +-------------------------+
|  routes/air_quality.py     |            |  routes/advice.py       |
|  (HTTP + Depends + Rate)   |            |  (HTTP + Depends + Rate)|
+-------------+--------------+            +------------+------------+
              |                                        |
              v                                        v
+----------------------------+            +-------------------------+
|  services/aqi_service.py   | <----------+ services/advice_service |
|  EPA bands · 24h summary   |            |  SHA-256 cache · Prompt |
|  Geocode & AQI TTL caches  |            |  Sanitizer · Fallback   |
+-------------+--------------+            +------------+------------+
              |                                        |
              v                                        v
+----------------------------+            +-------------------------+
|  clients/open_meteo.py     |            |  clients/gemini.py      |
|  Shared httpx.AsyncClient  |            |  google-genai async SDK |
|  Timeouts & exponential    |            |  Strict JSON schema     |
|  backoff retries           |            |  + timeout guard        |
+-------------+--------------+            +------------+------------+
              |                                        |
              v                                        v
     Open-Meteo APIs (No Key)                 Google Gemini API
```

## Local Setup

1. **Create and activate a Python 3.12 virtual environment**:
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .\.venv\Scripts\Activate.ps1
   # macOS / Linux:
   source .venv/bin/activate
   ```

2. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment variables**:
   ```bash
   cp .env.example .env
   ```
   Add your `GEMINI_API_KEY` in `.env` (optional: if omitted, the app cleanly serves deterministic rule-based guidance).

4. **Run the server**:
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port 8080 --reload
   ```
   Open `http://localhost:8080`.

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `GEMINI_API_KEY` | *(unset)* | Google Gemini API key (required only for live AI advice; never exposed to frontend) |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Primary Gemini model ID |
| `GEMINI_FALLBACK_MODEL` | *(unset)* | Optional secondary Gemini model ID tried if the primary model keeps failing |
| `GEMINI_TIMEOUT_SECONDS` | `12.0` | Timeout before falling back to deterministic advice |
| `ENVIRONMENT` | `production` | `development`, `production`, or `test` (`docs` enabled only in `development`) |
| `LOG_LEVEL` | `INFO` | Structured JSON log level |
| `PORT` | `8080` | Listening port (set automatically by Cloud Run) |
| `ALLOWED_ORIGINS` | *(empty)* | Comma-separated CORS origins (empty restricts to same-origin) |
| `RATE_LIMIT_REQUESTS` | `60` | Max requests per IP per window |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | Sliding rate-limit window in seconds |
| `AQI_CACHE_TTL_SECONDS` | `600` | In-memory cache TTL for live AQI responses |
| `GEOCODE_CACHE_TTL_SECONDS` | `3600` | In-memory cache TTL for geocoding lookups |
| `ADVICE_CACHE_TTL_SECONDS` | `1800` | In-memory cache TTL for Gemini advice keyed by `sha256(category + profile)` |

## Running Tests

All external HTTP and Gemini calls are mocked in the test suite:

```bash
pytest -v
```

## Deploying to Google Cloud Run

1. **Authenticate and configure your GCP project**:
   ```bash
   gcloud auth login
   gcloud config set project YOUR_GCP_PROJECT_ID
   gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com secretmanager.googleapis.com
   ```

2. **Store `GEMINI_API_KEY` in Secret Manager** (recommended):
   ```bash
   printf '%s' "YOUR_GEMINI_API_KEY" | gcloud secrets create gemini-api-key --data-file=-
   ```
   Grant the Cloud Run runtime service account access to the secret:
   ```bash
   PROJECT_NUMBER=$(gcloud projects describe YOUR_GCP_PROJECT_ID --format="value(projectNumber)")
   gcloud secrets add-iam-policy-binding gemini-api-key \
     --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
     --role="roles/secretmanager.secretAccessor"
   ```

3. **Build and deploy directly from source to Cloud Run**:
   ```bash
   gcloud run deploy urban-air-quality-assistant \
     --source . \
     --region us-central1 \
     --platform managed \
     --allow-unauthenticated \
     --port 8080 \
     --cpu 1 \
     --memory 512Mi \
     --min-instances 0 \
     --max-instances 5 \
     --set-env-vars "ENVIRONMENT=production,LOG_LEVEL=INFO,GEMINI_MODEL=gemini-3.8-flash" \
     --set-secrets "GEMINI_API_KEY=gemini-api-key:latest"
   ```

4. **Verify deployment**:
   ```bash
   SERVICE_URL=$(gcloud run services describe urban-air-quality-assistant --region us-central1 --format="value(status.url)")
   curl -s "${SERVICE_URL}/health"
   ```

## Disclaimer

This application provides general environmental guidance and is **not medical advice**. Consult a qualified healthcare professional for personal health or respiratory concerns.
