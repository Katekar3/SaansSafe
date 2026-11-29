# SaansSafe — Urban Air Quality Assistant

A production-ready web app that helps families and communities navigate severe winter smog and urban air pollution. It combines live air quality data, a 24-hour outlook, and a GenAI-powered daily plan tailored to the household, with the estimated impact of every recommendation explained.

**Live demo:** _add your deployed URL here_

## Features

- **Location search & geolocation:** search any city or use device location (Open-Meteo Geocoding API, no key required).
- **Live air quality & 24-hour outlook:** US AQI, EPA category with icon and text, PM2.5, PM10, NO2, O3, plus peak AQI, lowest AQI, best outdoor/ventilation window and trend.
- **Household-tailored plans:** adapts to children, older adults, asthma/respiratory sensitivity, commute mode, cooking fuel, work-from-home status and HEPA purifier availability.
- **Daily routine, indoor air hacks and sustainable alternatives:** every tip includes the action, the reason, and an honestly labeled estimate of its impact.
- **GenAI with a resilient provider chain:** Groq (primary) → Gemini (optional backup) → deterministic rule-based guidance. Output is strict JSON validated by Pydantic, so the app never shows a raw error. The UI badge shows which source produced the plan.
- **Security & efficiency:** per-IP sliding-window rate limiting, strict input validation, prompt-injection sanitization, security headers (CSP, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`), restrictive CORS, `textContent`-only DOM rendering, a shared async HTTP client with retries and backoff, and TTL caching.
- **Accessible & lightweight UI:** plain HTML/CSS/JS with no build step, WCAG AA contrast, non-color status cues, keyboard navigation, ARIA live regions and `prefers-reduced-motion` support.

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
              v                            primary → secondary → rules
+----------------------------+            +-------------------------+
|  clients/open_meteo.py     |            |  clients/groq.py        |
|  Shared httpx.AsyncClient  |            |  clients/gemini.py      |
|  Timeouts & backoff retries|            |  (LLMClient interface)  |
+-------------+--------------+            +------------+------------+
              |                                        |
              v                                        v
     Open-Meteo APIs (No Key)               Groq API / Google Gemini API
```

## Project Structure

```text
app/
  main.py                    # app factory, lifespan wiring, middleware, /health
  config.py                  # settings and constants
  security.py, cache.py      # rate limiter, security headers, TTL cache
  routes/                    # HTTP layer (air_quality.py, advice.py)
  services/
    aqi_service.py           # AQI bands, 24h forecast summary
    advice_service.py        # cache + provider chain orchestration
    advice_prompt.py         # system prompt and prompt builder
    fallback_advice.py       # deterministic rule-based advice
  clients/
    llm_interface.py         # LLMClient protocol and errors
    groq.py, gemini.py       # LLM providers
    open_meteo.py            # AQI and geocoding client
  models/schemas.py          # Pydantic models
  static/                    # index.html, style.css, app.js
tests/                       # pytest suite (all external calls mocked)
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
   Add your `GROQ_API_KEY` (free key from the Groq console). `GEMINI_API_KEY` is optional and used as a backup. If no key is set, the app serves deterministic rule-based guidance.

4. **Run the server**:
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port 8080 --reload
   ```
   Open `http://localhost:8080`.

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `LLM_PROVIDER` | `groq` | Primary provider: `groq` or `gemini`. The other one is used as backup if its key is set |
| `GROQ_API_KEY` | *(unset)* | Groq API key (server-side only, never exposed to the frontend) |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | Groq model ID |
| `GROQ_TIMEOUT_SECONDS` | `12.0` | Timeout before moving to the next provider |
| `GEMINI_API_KEY` | *(unset)* | Optional Google Gemini API key for backup advice |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Primary Gemini model ID |
| `GEMINI_FALLBACK_MODEL` | *(unset)* | Optional second Gemini model tried if the primary keeps failing |
| `GEMINI_TIMEOUT_SECONDS` | `12.0` | Gemini request timeout |
| `ENVIRONMENT` | `production` | `development`, `production` or `test` (API docs are enabled only in `development`) |
| `LOG_LEVEL` | `INFO` | Structured JSON log level |
| `PORT` | `8080` | Listening port |
| `ALLOWED_ORIGINS` | *(empty)* | Comma-separated CORS origins (empty restricts to same-origin) |
| `RATE_LIMIT_REQUESTS` | `60` | Max requests per IP per window |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | Sliding rate-limit window in seconds |
| `AQI_CACHE_TTL_SECONDS` | `600` | Cache TTL for live AQI responses |
| `GEOCODE_CACHE_TTL_SECONDS` | `3600` | Cache TTL for geocoding lookups |
| `ADVICE_CACHE_TTL_SECONDS` | `1800` | Cache TTL for advice, keyed by `sha256(AQI category + profile)` |

## Running Tests

All external HTTP and LLM calls are mocked, so the suite needs no API keys and uses no quota:

```bash
pytest -v
```

## Deployment

### Vercel

1. Push the repository to GitHub and import it at `vercel.com/new`. Vercel detects the FastAPI app (`app/main.py`) automatically.
2. Add environment variables in the project settings: `GROQ_API_KEY`, `GROQ_MODEL`, `LLM_PROVIDER=groq`.
3. Deploy, then check `/health`.

Note: the in-memory cache and rate limiter are per-instance on serverless platforms, so they reset more often than on a single server.

### Google Cloud Run

A production `Dockerfile` is included (slim image, non-root user, listens on `PORT`).

```bash
gcloud auth login
gcloud config set project YOUR_GCP_PROJECT_ID
gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com secretmanager.googleapis.com

printf '%s' "YOUR_GROQ_API_KEY" | gcloud secrets create groq-api-key --data-file=-
PROJECT_NUMBER=$(gcloud projects describe YOUR_GCP_PROJECT_ID --format="value(projectNumber)")
gcloud secrets add-iam-policy-binding groq-api-key \
  --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor"

gcloud run deploy saanssafe \
  --source . \
  --region us-central1 \
  --allow-unauthenticated \
  --port 8080 \
  --memory 512Mi \
  --max-instances 5 \
  --set-env-vars "ENVIRONMENT=production,LLM_PROVIDER=groq,GROQ_MODEL=openai/gpt-oss-120b" \
  --set-secrets "GROQ_API_KEY=groq-api-key:latest"

curl -s "$(gcloud run services describe saanssafe --region us-central1 --format='value(status.url)')/health"
```

## Disclaimer

This application provides general environmental guidance and is **not medical advice**. Consult a qualified healthcare professional for personal health or respiratory concerns.
