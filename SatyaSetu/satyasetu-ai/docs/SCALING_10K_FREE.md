# Scaling SatyaSetu AI to 10,000 registered users on free tiers

A short runbook: what runs where today, what to switch on next, and where the free tiers honestly stop.
Everything here costs ₹0 and needs no credit card. **Free tiers change often: check each provider's pricing page
before you rely on a number below** (they are from the last time this was written, not live).

## 1. The honest picture first

10,000 *registered* users is not 10,000 at once. A typical free tool sees 5-10 % of its users on a given day
(500-1,000 daily users) and a few dozen at the same time. **Hosting is not the bottleneck; the free AI quota is.**
One Pro or Deep answer makes 5-10 model calls, and Groq's free models allow on the order of a hundred to a thousand
requests a day each. So the plan is to make every model call count:

| Lever | Where | Effect |
|---|---|---|
| Answer cache | `src/cache/answer_cache.py` (Upstash Redis) | A repeated question costs 0 tokens. Keyed per owner scope, so a private document's answer is never served to another user |
| Quota governor | `src/quota_governor.py` | Shares the day's pool fairly: GREEN / AMBER (light models) / RED (reserve), per-user allowances. The API uses it too |
| Model fallback chain | `src/config.py` (`get_llm`) | Groq → Gemini → optional Cloudflare / SambaNova / OpenRouter keys, each with its own free quota |
| BYOK | Plugins page, quota notice | A user pastes their own free Groq / Gemini key; their questions stop drawing on the shared pool |
| Browser-side compute | `ui/interview_camera.py` | The interview camera already runs in the browser. Next candidates: speech-to-text with the browser's Web Speech API as a fallback, and in-browser embeddings (transformers.js) for attachments |

## 2. Architecture today and next

```
Today                                         Next (all optional, all free)
─────                                         ─────────────────────────────
GitHub Pages: landing site (static)   ───►    Cloudflare Pages: landing + a static chat frontend (global CDN, 0 sleep)
Streamlit Community Cloud: the app    ───►    keeps running as is (sleeps when idle; .github/workflows/app_keepalive.yml)
FastAPI (api/main.py): local / Docker ───►    Hugging Face Spaces (Docker, CPU): the API the static frontend calls
Supabase Postgres + Storage           ───►    same; pgvector later (section 5)
Qdrant (embedded or Qdrant Cloud)     ───►    Qdrant Cloud free cluster
Upstash Redis (cache, limits, quota)  ───►    same
```

## 3. Static frontend on Cloudflare Pages (landing, 0 sleep)

Static files on a CDN never sleep and load in well under a second anywhere.

1. Cloudflare dashboard → Workers & Pages → Create → Pages → Connect to Git → pick this repository and the
   `gh-pages` branch. Build command: *none*. Output directory: `/`.
2. You get `https://<project>.pages.dev`. To make it the main address later, update `SITE` in `landing/build.py`
   (canonical URL, sitemap, Open Graph) and rebuild. Until then GitHub Pages stays canonical, which avoids
   duplicate-content signals.
3. The site is built from `landing/` with `python landing/build.py --out <gh-pages checkout>` (validates HTML,
   JSON-LD and XML first; never deletes the Search Console verification file).

Free tier (Cloudflare Pages): unlimited static requests and bandwidth, 500 builds a month. Vercel Hobby is an
alternative but is for **non-commercial** use only.

## 4. FastAPI backend readiness (`api/main.py`)

| Endpoint | What it does |
|---|---|
| `GET /healthz` | Liveness + readiness: `status`, `version`, `uptime_s`, `ready`, `checks.llm_configured`, `checks.index_present`. No model, index or network call; no secret. For load balancers, uptime monitors and `app_keepalive.yml` (`API_HEALTH_URL`) |
| `GET /health` | Detailed: provider status (booleans and model names only) and shared index stats |
| `POST /ask` | The full pipeline. Body: `question`, `mode` (`quick` / `pro` / `deep`), `history`, `sources`, `use_kb`, `use_web` (both default `true`; `use_kb` only = strict Knowledge Base, `use_web` only = 0 retrieval), `include_trace`, `include_documents`. Reads the **shared** documents only (personal Knowledge Bases stay in the signed-in app). Fair use: `API_RATE_LIMIT_PER_MINUTE` per client, then the daily quota governor as a guest; refusals are `429` with `Retry-After` |
| `POST /ingest` | Index PDFs into the shared index (optionally `reset`). Needs `X-API-Key: <API_ADMIN_KEY>`; without that setting only requests from the same machine are accepted |

Every response has `X-Request-Id` (yours, if it is a safe token of up to 64 characters, else a new one),
`X-Response-Time-Ms` and `Server-Timing`. Send your own `X-Request-Id` from the frontend to match a browser
request to the server log.

| Setting | Default | Meaning |
|---|---|---|
| `CORS_ORIGINS` | *(empty: no cross-origin access)* | Comma-separated origins allowed to call the API from a browser, e.g. `https://satyasetu.pages.dev,https://sarthak2026-bit.github.io`. `*` allows any origin, but never with credentials (the API uses no cookies) |
| `API_ADMIN_KEY` | *(empty)* | Required as `X-API-Key` for `/ingest`; also lifts the `/ask` limits. **Set it before exposing the API**, and never put it in frontend code |
| `API_RATE_LIMIT_PER_MINUTE` | `10` | `/ask` per client per minute (Redis when configured, else memory) |
| `API_TRUST_PROXY` | *(off)* | `1` = use the first `X-Forwarded-For` hop as the client address. Only behind a proxy you control (Cloudflare, HF Spaces); otherwise every client shares one limit, or a client could fake its address |

Clients are counted by a short SHA-256 hash of their address, never the raw IP.

**Where to host it for free:** a Hugging Face Docker Space (CPU basic: 2 vCPU, 16 GB RAM; sleeps after about 48 h
without visits, and the keep-alive workflow can ping `/healthz`). The embedding and reranker models need about
1 GB of RAM, so 512 MB free web services (for example Render's free tier, which also spins down after 15 idle
minutes) are too small. Run it with `uvicorn api.main:app --host 0.0.0.0 --port 7860` and put the same secrets
as the Streamlit app in the Space's settings.

## 5. Data: Supabase Free, and pgvector later

Supabase Free: 500 MB database, 1 GB file storage, 50,000 monthly active users, 2 projects; a project pauses after
7 days without activity (`.github/workflows/supabase_keepalive.yml` prevents that).

What 500 MB holds: accounts, chats and usage rows are small (a few KB per chat). Roughly 10,000 users with a
modest history fit; long chat histories are the first thing to watch (Supabase → Reports → Database size).

**pgvector migration option** (only when Qdrant Cloud's free cluster becomes the limit, or to run one service
instead of two): `create extension vector;`, a `chunks` table with `owner_id text`, `source text`,
`embedding vector(384)` (bge-small) and an HNSW index, every query filtered by `owner_id = any($scope)`. Keep the
retriever's interface (`retrieve(..., owners=...)`) so the rest of the app does not change. Vectors count against
the same 500 MB, so this suits a small corpus; Qdrant Cloud's free 1 GB cluster holds far more vectors.

## 6. Upstash Redis: cache, limits and the quota governor

One free Redis database holds the answer cache, per-minute limits and the daily pool counters for every replica.
Free tier: about 500,000 commands a month and 256 MB. The governor makes at most two round trips per question, so
budget about 5-10 commands per question including the cache: roughly 50,000-100,000 questions a month. If Redis is
unreachable, everything falls back to process memory (per replica) without errors.

## 7. When to move to low-cost or freemium

Move a layer only when its dashboard shows it near the limit, cheapest first:

| Signal | First step |
|---|---|
| RED mode most afternoons (the shared quota runs out) | Encourage BYOK; add the optional free fallback providers' keys; then consider a paid Groq Developer plan (pay per token, no monthly fee) |
| Streamlit app slow or out of memory with many users at once | Move the UI to the static frontend + API (sections 3-4), or a small paid VM |
| Supabase over ~400 MB or near 50,000 MAU | Trim old usage rows; then Supabase Pro |
| Redis near 500,000 commands a month | Longer cache TTL for popular questions; then Upstash pay-as-you-go |
| Qdrant Cloud cluster near 1 GB | pgvector for small corpora (section 5), or a paid Qdrant tier |

## 8. One-time checklist after deploying

1. Merge `.github/workflows/*.yml` into the default branch (`main`); GitHub schedules only from there. Add the
   `DATABASE_URL` secret for the Supabase keep-alive; optionally the `APP_URL` / `API_HEALTH_URL` variables.
2. Publish the landing site (`gh-pages`), then in Google Search Console: Sitemaps → submit `sitemap.xml` again, and
   URL Inspection → Request indexing for the home page. Check the structured data with
   <https://search.google.com/test/rich-results>.
3. Optional: connect `gh-pages` to Cloudflare Pages (section 3).
