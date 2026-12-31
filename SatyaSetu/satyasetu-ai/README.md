---
title: SatyaSetu AI
emoji: 🌉
colorFrom: indigo
colorTo: blue
sdk: streamlit
sdk_version: 1.68.0
app_file: ui/app.py
pinned: false
---

# 🌉 SatyaSetu AI

## Your Free AI Placement Coach — Build Resumes, Conquer Interviews & Boost Your Communication

> Powered by 13 AI Agents & Self-Correcting RAG — 50 ATS Resume Templates, Adaptive L1–L5 AI Interviewer, 7-Language Voice Practice (VaaniSetu), Personal Study KB & Image Studio. 100% Free.

**[Launch the app](https://satyasetu-ai.streamlit.app)** · **[Website](https://sarthak2026-bit.github.io/GEN_AI-Task/)** · no sign-up needed (Guest Mode)

SatyaSetu AI is a student-first placement and career preparation platform:

| For students | What you get |
|---|---|
| **ResumeGrill** | 50 ATS-friendly templates, a live editor (fonts, colours, margins, page size), matching PDF and Word downloads, section-wise interview questions with model answers and a Grill Assistant chatbot |
| **AI Interviewer** | A mock interview built from your resume that adapts from Level 1 to Level 5 with every answer, typed or spoken in 7 languages, an optional browser-only camera (MediaPipe: the video never leaves the browser) and a scorecard whose weights always total 100% |
| **VaaniSetu** | Voice practice in Hindi, Hinglish, English, Bhojpuri, Maithili, Bengali and Marathi: voice chat, interview / debate / teacher-student panels and a Live Translator with a **Custom** any-language option |
| **Personal Study KB** | Upload your notes, syllabus and project reports; only your account can see them, and answers cite the page |
| **Smart Study & Coding Assistant** | DSA, code, concepts and HR rounds; every answer is labelled Verified grounded, Web Search or General AI |
| **Image Studio** | Free FLUX.1 text-to-image with a Pollinations backup, for project, slide and poster visuals |

### 13 AI Agents. One Goal: Your Offer Letter.

Under the hood is a self-correcting multi-agent RAG engine: one LangGraph graph of **13 agent nodes** (9 call an
LLM; 4 are tools: hybrid retrieval, web search, web augment and the honest Knowledge Base miss). It routes each
question, runs hybrid retrieval (Qdrant dense + BM25, RRF, cross-encoder), grades the evidence, rewrites failed
queries, falls back to web search, and checks answers from your documents or the web against their sources before
you see them. When it can't verify an answer it says so and labels it, instead of passing it off as verified. Models
are routed per task with automatic fallback: Groq `openai/gpt-oss-120b` / `gpt-oss-20b`, Gemini
`gemini-3.5-flash-lite` / `gemini-helium` / `gemini-4-hydrogen` and `qwen/qwen3.8-27b`; speech uses Groq Whisper
`large-v3` and `edge-tts`.

The whole stack is **free and open source**, with a fair daily quota for everyone. The only thing you need to run it
yourself is a free Groq API key.

---

## ✨ Features

| Capability | Implementation |
|---|---|
| Search modes | **Quick** (one hybrid search), **Pro Search** (a planner splits the question into 2-3 searches), **Deep Research** (3-5 searches plus web sources, written as a structured report) |
| Thread memory | Follow-ups ("and for managers?") are rewritten into standalone questions from the thread before searching |
| Query routing | LLM router: `vectorstore` / `web_search` / `direct_answer` |
| Hybrid retrieval | Qdrant dense (`BAAI/bge-small-en-v1.5`) + BM25 (`rank_bm25`), fused with Reciprocal Rank Fusion (top-12) |
| Reranking | Cross-encoder `ms-marco-MiniLM-L-6-v2` (top-4) |
| Self-correction | Batch relevance grader (one LLM call) → query rewriter loop (max 2) → DuckDuckGo fallback |
| Hallucination guard | Groundedness + answer-relevance checker → strict regeneration → safe fallback |
| Citations | Numbered `[1]` / `[1, 3]` markers mapped to source cards with trust labels (Internal document, Government, Academic, Web) and hover previews |
| Related questions | Three follow-up suggestions after every answer |
| Accounts | Sign-up / sign-in with salted scrypt password hashes and lockout, or single sign-on via `st.login` (Google, Microsoft, any OIDC). First account is the admin; roles gate admin pages |
| Profile and personalization | "Introduce yourself", answer language (English, Hindi, Hinglish, ...), answer style, default depth and model; data export and account deletion |
| Assistant (chat) | Gemini-style streaming chat for writing, analysis and code, with Web and Knowledge-base plugins (cited `[n]`), file attachments (PDF/TXT/MD/CSV) and voice input (Groq Whisper) |
| Teammates | Saved assistants with their own instructions, plugins, model and conversation starters (like custom GPTs / Gems) |
| Projects and sessions | Sessions saved per user in `library/`; projects add custom instructions and a document scope |
| Automations | Scheduled prompts (hourly / daily / weekdays / weekly) that save their answer as a session |
| Artifacts | Saved answers, auto-saved Deep Research reports and notes; edit, Markdown and printable HTML export |
| ResumeGrill | 50 structurally distinct ATS-friendly templates (5 categories), a live split-screen editor, one page plan shared by the preview, PDF (fpdf2) and Word (python-docx) downloads, a per-section interview grill (5-30 questions per section, "+10 more") and the Grill Assistant chat; the resume is redacted (no name or contacts) before any AI call |
| AI Interviewer | Adaptive mock interview from your resume: L1-L5 ladder (≥ 7.5 up, < 4.5 down), Quick (5) / Standard (10) / Full (15) / Open-Ended or custom counts per section, streamed questions with edge-tts audio, Whisper answers, silent scoring, a browser-only MediaPipe camera monitor and a 100% scorecard with PDF and Markdown reports |
| Personal Study KB | Each signed-in account's own PDFs, isolated in Qdrant (owner filter), BM25, disk, the bucket and the answer cache; Knowledge Base only mode never falls back to the web or General AI |
| Voice mode | Talk out loud with an AI assistant in **Hindi, Hinglish, English, Bhojpuri, Maithili, Bengali or Marathi** (the Live Translator also takes any spoken language with **Custom**). Pick a language, then one of four assistants (two female, two male), each on its own model (Gemini Flash-Lite, GPT-OSS 120B, Qwen, GPT-OSS 20B) with its own voice and personality. Speech in via Groq Whisper, speech out via free Microsoft Edge neural voices (Bhojpuri and Maithili use the Hindi voices). A **Voice panel** runs spoken practice sessions between you and the AI: Interview (you ask, or the AI interviews you), Debate (pick your side) and Teacher and student (the AI teaches, you learn) |
| Image Studio | Free text-to-image with **FLUX.1 schnell** (fast) or **FLUX.1 dev** (detailed) through Hugging Face Inference Providers, with optional AI prompt enhancement (Groq/Gemini), Square / Landscape / Portrait sizes, automatic model fallback, a free Pollinations.ai backup engine when Hugging Face is out of credits (`IMAGE_BACKUP=off` disables it) and PNG download. Best with a free `HF_TOKEN` |
| Usage | Per-user questions, tokens (from the provider), LLM calls and latency over time |
| Transparency | Expandable **Agent Reasoning Trace** in the UI and in every API response |
| LLMs | Groq `openai/gpt-oss-120b` writes and verifies answers, `openai/gpt-oss-20b` runs the helper agents (saves free-tier quota), Gemini `gemini-3.5-flash-lite` (translation, fallback), `gemini-helium` (1M-token long context and coding), `gemini-4-hydrogen` (spare) and Groq `qwen/qwen3.8-27b` (multilingual), routed per task with automatic fallback and a circuit breaker, plus a per-question model picker |
| Evaluation | RAGAS benchmark: Naive RAG vs Hybrid RAG vs SatyaSetu AI |
| Delivery | Streamlit UI, FastAPI, Docker, docker-compose, one-click `run.sh` / `run.bat` |

---

## 🖥️ The console

The Streamlit UI is a signed-in workspace with a native light/dark theme (`.streamlit/config.toml`). The sidebar has **New session, Automations, Artifacts, Plugins, More**, then your **Teammates**, **Projects** and recent **Sessions**, and your profile at the bottom.

| Page | What it gives you |
|---|---|
| **Ask** | One ask box with a compact **search depth** picker (Quick / Pro Search / Deep Research) and **model picker inside it** (next to the mic), an **Assistant** on/off pill (off = verified Search, the default), an arrow inside the **Assistant** pill that opens a dropdown of its tools (**Web search**, **Knowledge base**), project picker, file attachments and voice. Search answers have **Answer / Sources / Steps** tabs with numbered source cards, a live agent timeline, related questions, copy / export / save / rewrite; Assistant replies stream token by token. A **Voice** link opens voice mode |
| **Voice** | **Talk**: choose a language, choose an assistant (name, gender, model and style on each card), then speak or type; it greets you and answers aloud. Model and speed can be changed. **Voice panel**: pick a topic, a format and your role, plus the AI's voice and model; the AI opens, you reply by voice or text, and after the chosen number of turns it wraps up. Download or save the transcript |
| **Teammates** | Create, edit and chat with custom assistants; four starter templates |
| **Automations** | Schedule prompts, run now, enable/disable, open past runs |
| **Artifacts** | Search, filter, preview, edit and download saved answers, reports and notes |
| **Plugins** | Default Assistant tools and the status of voice, attachments, model fallback and single sign-on |
| **Library** | All sessions (search, filter by project, open, delete) and project management |
| **Profile** | Account, personalization, password, data export (.zip), account deletion |
| **Usage** | Questions per day, tokens per day, mode mix and an activity log |
| **Knowledge base** | Index KPIs, **My Personal Knowledge Base** (each signed-in user's own PDFs: only they can see, search and delete them, with a short confirmation), the **Shared sample documents (read-only)** (an admin may delete them; guests only read them), PDF upload and indexing into the personal base, index maintenance (admin), a **retrieval playground** that shows how dense, BM25, RRF and cross-encoder each rank the passages, and a chunk explorer |
| **Observability** | Session telemetry: grounded-answer rate, latency, self-corrections, routing mix and per-agent timing |
| **Evaluation** (admin) | RAGAS scorecard against the best baseline, quality and latency by system, per-question drill-down and the evaluation dataset |
| **System** (admin) | Members and roles, provider switch, API key entry, health checks (including vector-store lock detection), the agent graph, and the retrieval and model configuration |

### Accounts and sign-in

* **Built-in accounts (default):** *Create account* asks only for a full name, an email ID and a password; *Sign in* for the email ID and password (accounts made earlier can still type their username). Without `ADMIN_EMAILS` the first account becomes the admin; with it, admin and Admin · Unlimited come only from a verified Google sign-in (see below), never from a password account. Passwords are stored only as salted scrypt hashes in the app database (`users` table; see *Durable storage*), and an account locks for 5 minutes after 5 wrong passwords. **Stay signed in:** a reload or a new tab keeps you signed in for 30 days (an opaque `ss_session` cookie; only its hash is stored, in `auth_sessions`; *Sign out* ends it at once). **Forgot password?** emails a 6-digit code (10 minutes, single use, 5 tries, 60 s between requests); the right code signs you in, and a new password is optional. To send real codes, add free Gmail SMTP settings (`SMTP_USER` + a Gmail App Password as `SMTP_PASS`, optional `SMTP_HOST` / `SMTP_PORT` / `SMTP_FROM`) or `RESEND_API_KEY` + `SMTP_FROM` above `[auth]` in the secrets (see `.streamlit/secrets.toml.example`); without them the screen says email sending is not configured, and recovery codes (Profile page) or an admin's reset code still work.
* **Single sign-on — "Continue with Google" (recommended for teams):** add an `[auth]` section to `.streamlit/secrets.toml` (locally; see `.streamlit/secrets.toml.example`) or to *App settings → Secrets* on Streamlit Community Cloud, with your OpenID Connect client (Google, Microsoft Entra, Okta, Auth0). The sign-in screen then shows *Continue with Google* (or *Continue with single sign-on* for other providers) next to the built-in accounts and Guest Mode, and **Plugins → Single sign-on** shows *Ready*. A first sign-in creates the account automatically; later sign-ins reopen it (matched by the provider's stable user id). Note: Streamlit Community Cloud resets the app's disk on every reboot or redeploy, so without durable storage the local database (accounts, sessions) starts empty again there and a returning user gets a fresh account; set `DATABASE_URL` (see *Durable storage* below) or run on a host with a persistent disk. In Google Cloud, also *publish* the OAuth consent screen (Audience → Publish app), or only the listed test users can sign in. To keep admin rights with you across those resets, add `ADMIN_EMAILS = ["you@example.com"]` above `[auth]` in the secrets: admin then comes only from that list, and only through a verified Google sign-in (the first account no longer becomes admin). Sessions survive refreshes via a signed cookie. The redirect URI is your app URL + `/oauth2callback`, e.g. `https://<your-app>.streamlit.app/oauth2callback`.
* Each user's sessions, projects, teammates, automations, artifacts and usage live in `library/users/<id>/`.
* **Durable storage (recommended on Streamlit Community Cloud):** everything users create goes through one database adapter, `src/db.py` (SQLAlchemy): tables `users`, `projects`, `project_members`, `chat_sessions`, `chat_messages`, `usage_events`, plus `teammates`, `automations`, `artifacts`, `app_meta`, `auth_sessions` (stay-signed-in token hashes) and `password_reset_codes` (hashed email codes). Tables are created if missing and a nullable column added later is added to an older database on start. Without `DATABASE_URL` it is a local SQLite file, `library/satyasetu.db`. To keep data across Streamlit Cloud reboots, create a free [Supabase](https://supabase.com) project, click *Connect*, copy the *Session pooler* (port 5432) or *Transaction pooler* (port 6543) URI, put your database password in it, and add `DATABASE_URL = "postgresql://..."` above `[auth]` in *App settings → Secrets* (locally: `.env` or `.streamlit/secrets.toml`). `postgres://` URLs are accepted; the adapter adds `sslmode=require`, uses `NullPool` and turns off prepared statements so both poolers work. Tables are created on first start. If the database can't be reached at start-up, the app waits with a *Try again* screen instead of starting empty. **Plugins → Durable storage** and the **System** page show which database is in use. To copy an existing local library in once: `python -m src.db_backfill --dry-run`, then `python -m src.db_backfill` (old `library/*.json` files) or `python -m src.db_backfill --from-db sqlite:///library/satyasetu.db` (a local SQLite database); it only adds missing records and never changes or deletes the source. Knowledge-base uploads (PDFs, Qdrant vectors, BM25) stay on local disk. Deleting a document (signed-in accounts; Guests are read-only) removes its Qdrant points, its BM25 chunks (cached answers that used it are never served again, because the index fingerprint changes), the local PDF and its copy in the Supabase Storage bucket; if the bucket can't be reached, the document is marked deleted in `app_meta` so a restart never restores it, and the bucket delete is retried at the next restore. Note: Supabase pauses free projects after a week without activity; resume it in the Supabase dashboard if the app shows *Database unavailable*.

---

## 🧠 Architecture

**13 AI Agents. One Goal: Your Offer Letter.** The graph below is the engine behind the Assistant, the Personal Study
KB and VaaniSetu's grounded answers.

```mermaid
flowchart TD
    Q([User question]) -- "follow-up in a thread" --> M[🧵 Thread memory<br/>standalone question]
    Q -- "new thread" --> R{🧭 Query Router}
    M --> R
    R -- "Tier 3 · direct_answer" --> D[✨ General AI<br/>auto-routed model, no citations] --> E([END])
    R -- "Tier 2 · web_search" --> W[🌐 Web Search<br/>DuckDuckGo]
    R -- "Tier 1 · vectorstore · Pro / Deep" --> P[🗺️ Research Planner<br/>2-5 sub-queries]
    R -- "Tier 1 · vectorstore · Quick" --> RT
    P --> RT[🔎 Hybrid Retrieve<br/>Qdrant dense + BM25 per query<br/>RRF → Cross-Encoder]
    RT --> G{⚖️ Evidence Grader<br/>one batch call}
    G -- "≥1 relevant · Quick / Pro" --> GEN[🧠 Answer Writer<br/>numbered citations]
    G -- "≥1 relevant · Deep" --> WA[🌐 Web Research<br/>adds trusted web sources] --> GEN
    G -- "0 relevant & retry < 2" --> RW[✍️ Query Rewriter<br/>retry_count + 1] --> RT
    G -- "0 relevant & retry ≥ 2<br/>'not in your documents'" --> D
    G -- "0 relevant & retry ≥ 2<br/>Knowledge Base only" --> KB[🔒 Not in your Knowledge Base<br/>fixed reply, no LLM call] --> E
    W -- results --> GEN
    W -- "0 results / error<br/>'web search unavailable'" --> D
    GEN --> H{🛡️ Hallucination &<br/>Answer Grader}
    H -- grounded --> REL[💡 Related Questions] --> E
    H -- "hallucinated & retry < 2" --> GEN
    H -- "otherwise<br/>'not verified'" --> D
    H -- "otherwise<br/>Knowledge Base only" --> KB
```

**3-tier answers, no dead ends.** Tier 1 (`vectorstore`) answers questions about your own documents with
inline citations and the **Verified grounded** badge. Tier 2 (`web_search`) answers live / current questions from
DuckDuckGo with web citations and the **Web Search** badge. Tier 3 (`direct_answer`) answers everything else
(explanations, coding, writing, career advice, Hindi / Hinglish chat) straight from the auto-routed model with the
**General AI** badge and no citations. When the documents don't cover a question, web search is unavailable or an
answer can't be verified, the General AI writer still answers, after a one-line notice saying so. General AI
answers are never labelled grounded and never cached.

**Knowledge base / Web search toggles** (the Assistant ⌄ dropdown; defaults on the Plugins page; `use_kb` / `use_web`
on the API's `/ask`) are enforced in code, in Search and in Assistant mode:

| Toggles | What happens |
|---|---|
| Both on (default) | The 3-tier routing above, unchanged |
| **Knowledge base only** (web off) | Always Tier 1, with no router call and **0 web calls** (Deep Research adds no web sources). A verified answer gets **Verified grounded** with `[n]` citations; when nothing in the documents can be verified after the retries, the fixed reply *"I could not find this information in your Knowledge Base. Try uploading the relevant document or turning on Web search."* (badge **Not in your Knowledge Base**, 0 sources): never General AI, never the web |
| Web search only (KB off) | The knowledge base is never searched (0 retrieval calls, no cached KB answer); web search, then General AI when the web has nothing |
| Both off | General AI straight away: 0 retrieval and 0 web calls |

```
satyasetu-ai/
├── data/raw_pdfs/                 # shared PDFs (the samples; read-only for members)
├── data/user_pdfs/<user id>/      # each account's personal PDFs (git-ignored)
├── data/eval_dataset.json         # 33 Q&A pairs in 5 categories (grounded, cross-doc, web, ambiguous, false premise)
├── scripts/generate_sample_data.py
├── src/
│   ├── config.py                  # settings, LLM factory, embedder/reranker/Qdrant singletons
│   ├── ingestion/                 # pdf_loader.py, indexer.py
│   ├── retrieval/                 # hybrid_retriever.py
│   ├── agents/                    # state.py, prompts.py, nodes.py
│   ├── graph.py                   # compiled LangGraph StateGraph
│   └── evaluation/benchmark.py    # RAGAS benchmark
├── api/main.py                    # FastAPI: /healthz, /health, /ask, /ingest (CORS, request ids, fair use)
├── landing/                       # public landing site source: build.py -> gh-pages (SEO, JSON-LD, legal pages)
├── docs/SCALING_10K_FREE.md       # free-tier scaling runbook (Cloudflare Pages, API, Supabase, Redis)
├── ui/app.py                      # Streamlit entry point: navigation, branding, first-run setup
├── ui/app_pages/                  # assistant (Ask), teammates, automations, artifacts, plugins,
│                                  # library, profile, usage, knowledge_base, observability, evaluation, system
├── ui/accounts.py                 # sign-up / sign-in, scrypt hashing, lockout, SSO mapping, roles
├── ui/auth_view.py                # sign-in screen
├── ui/library.py                  # per-user sessions, projects, teammates, automations, artifacts, usage (JSON)
├── ui/chat_engine.py              # Assistant: streaming chat, plugins, attachments, voice transcription
├── ui/scheduler.py                # automations scheduler (background thread)
├── src/tools/image_gen.py         # Image Studio: FLUX.1 via Hugging Face InferenceClient, prompt enhancer
├── ui/voice_engine.py             # Voice mode: edge-tts voices, spoken replies, two-speaker panels
├── ui/satya_ui.py                 # shared rendering: agent steps, numbered sources, evidence drawer, query log
├── .streamlit/config.toml         # light/dark console theme
├── run.sh / run.bat               # one-click launchers
└── Dockerfile / docker-compose.yml
```

---

## 🚀 One-Click Run

**Prerequisite:** Python **3.10 – 3.13** (PyTorch does not ship wheels for newer versions yet). Get a free Groq key at <https://console.groq.com/keys>.

### Windows
Double-click **`run.bat`** (or run it from a terminal).

### macOS / Linux
```bash
chmod +x run.sh && ./run.sh
```

The script:
1. finds a compatible Python and creates `.venv`
2. installs dependencies (once; CPU-only PyTorch on Linux)
3. creates `.env` from `.env.example` and asks you to **paste your `GROQ_API_KEY`**
4. generates the two sample PDFs (a fictional company's HR and security documents, used by the tests and the RAGAS benchmark) and `eval_dataset.json`, then builds the Qdrant + BM25 index
5. opens the UI at **http://localhost:8501**

On the first query, the embedding and reranker models (~150 MB) download from Hugging Face.

### Manual setup (optional)
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                     # then paste GROQ_API_KEY
python scripts/generate_sample_data.py
python -m src.ingestion.indexer                          # --reset to rebuild
streamlit run ui/app.py
```

### FastAPI service
```bash
uvicorn api.main:app --port 8000        # docs at http://localhost:8000/docs
curl http://localhost:8000/healthz      # cheap liveness/readiness (no secrets)
curl -X POST http://localhost:8000/ask -H "Content-Type: application/json" \
     -d '{"question": "Within how many hours must a cyber incident be reported to CERT-In?"}'

# Pro Search, as a follow-up in a thread, scoped to one document
curl -X POST http://localhost:8000/ask -H "Content-Type: application/json" \
     -d '{"question": "And who must be informed internally?", "mode": "pro",
          "history": [{"question": "Within how many hours must a cyber incident be reported to CERT-In?", "answer": "Within 6 hours [1]."}],
          "sources": ["FinTech_Security_SOP.pdf"]}'
# Knowledge Base only (no web), or web only
curl -X POST http://localhost:8000/ask -H "Content-Type: application/json" \n     -d '{"question": "What is the leave policy?", "use_kb": true, "use_web": false}'
curl -X POST http://localhost:8000/ingest -F "files=@my_policy.pdf"   # from this machine, or with X-API-Key
```

Before exposing the API (for example to a static frontend), set `API_ADMIN_KEY` (needed as `X-API-Key` for
`/ingest`) and `CORS_ORIGINS` (the frontend's origin). `/ask` has per-client limits (`API_RATE_LIMIT_PER_MINUTE`,
default 10) and uses the daily quota governor; refusals are `429` with `Retry-After`. Every response carries
`X-Request-Id` and `X-Response-Time-Ms`. Details: [docs/SCALING_10K_FREE.md](docs/SCALING_10K_FREE.md).
> The embedded Qdrant store (`./qdrant_db`) allows **one process at a time**. Stop Streamlit before starting the API, or use Docker Compose, which runs a shared Qdrant server.

### Docker
```bash
docker compose up --build        # Qdrant server + UI (:8501) + API (:8000)
# or the UI alone, with embedded Qdrant:
docker build -t satyasetu-ai . && docker run --env-file .env -p 8501:8501 satyasetu-ai
```

---

## ☁️ Deploy on Streamlit Community Cloud (free)

1. Push this folder to a public GitHub repo, with `satyasetu-ai/` as the repo root.
2. Go to <https://share.streamlit.io> → **Create app**, pick the repo, set **Main file path** to `ui/app.py`.
3. Under **Advanced settings**, choose **Python 3.11** and add these secrets:
   ```toml
   GROQ_API_KEY = "gsk_..."
   # GOOGLE_API_KEY = "..."   # optional fallback
   ```
4. Click **Deploy**. On first boot the app generates the sample PDFs and builds the index by itself.

> Streamlit Cloud storage is ephemeral. Add the free cloud layers below so nothing is lost on a reboot.

### 🏗️ Scale-out architecture (all free tiers, all optional)

Every layer is switched on by its secret and falls back to a local default when the secret is missing, so local
development needs none of them.

| Layer | Free service | Secret(s) | Without it |
|---|---|---|---|
| Accounts, chats, usage | Supabase Postgres | `DATABASE_URL` | SQLite file `library/satyasetu.db` |
| Uploaded PDFs | Supabase Storage (1 GB) | `SUPABASE_URL`, `SUPABASE_SERVICE_KEY` (`SUPABASE_BUCKET`) | `data/raw_pdfs/` (shared) and `data/user_pdfs/` (`USER_PDF_DIR`, personal) on disk |
| Vector search | Qdrant Cloud (1 GB cluster) | `QDRANT_URL`, `QDRANT_API_KEY` | Embedded Qdrant in `./qdrant_db` |
| Answer cache + rate limits | Upstash Redis | `REDIS_URL` (`rediss://…`) | In-memory, per server process |

How it behaves:

- **Stateless app servers.** With all four set, any number of Streamlit replicas share the same users, documents,
  index and cache, and a reboot loses nothing. Uploaded PDFs are copied to Storage and restored to a fresh disk at
  start-up; with Qdrant Cloud the BM25 keyword index is rebuilt from Qdrant automatically (`BM25_SYNC_SECONDS`).
- **Personal Knowledge Bases.** Every chunk carries an `owner_id` (the account's internal id; the shared samples
  have none or `shared`). Each search reads only the asking user's documents plus the shared ones, in every layer:
  a Qdrant `owner_id` filter, a BM25 keyword index built per owner scope, `data/user_pdfs/<id>/` on disk,
  `users/<id>/` in the Storage bucket (shared files stay under `pdfs/`), and answer-cache keys that include the
  owner scope and its own index fingerprint. Guests and the API read the shared documents only.
- **Resilient database.** Connections use TCP keep-alives, a dropped connection is retried once, recently read data
  is served while the database reconnects, and a "Connection lost — Try again" screen replaces tracebacks.
- **Instant repeated answers.** A verified, grounded, non-web answer to the first question of a chat is reused for
  `ANSWER_CACHE_TTL` seconds (default 6 h). The key includes the question, mode, model, instructions, document
  filter, the owner scope and that scope's index fingerprint (another user's cached answer is never served), so re-indexing invalidates old answers by itself. Cached answers use 0 tokens.
- **Fair use.** `RATE_LIMIT_PER_MINUTE` (10 per account), `RATE_LIMIT_GUEST_PER_MINUTE` (4 per guest session) and
  `RATE_LIMIT_GUESTS_TOTAL_PER_MINUTE` (30 for all guests) protect the free LLM quota; users see a friendly
  "wait N seconds" message. Cached answers do not count.
- **Smart pool quota governor** (`src/quota_governor.py`). Instead of a fixed number of chats a day, the app counts
  its whole daily free-tier use (UTC day, in Redis or in memory) and picks a mode: **GREEN** below 50 % (members 60,
  guests 20 questions a day, 10 ResumeGrill / AI Interviewer runs), **AMBER** from 50 % (25 / 8 / 3, and answers use
  the light models gpt-oss-20b / Gemini Flash-Lite) and **RED** from 80 % (the last 20 % is reserved for admins;
  others get cached answers, the reset time in UTC and IST, and can paste their own free Groq or Gemini key for the
  browser session). Admins (`ADMIN_EMAILS`, or the first account without that list) are never limited and see a
  **Daily Pool Status** card on the Usage page. All thresholds are `QUOTA_*` settings (table below).
- **Supabase keep-alive.** Free Supabase projects pause after 7 idle days. The GitHub Action
  `.github/workflows/supabase_keepalive.yml` (at the repository root) pings the database every 3 days. Add the
  `DATABASE_URL` repository secret, and keep the file on the default branch (GitHub only schedules from it).

Health of each layer: **Plugins → Built-in capabilities** (everyone) and **System → Health checks** (admins).

---

## 📊 Evaluation (RAGAS)

```bash
python -m src.evaluation.benchmark                 # 33 questions x 3 systems + RAGAS
python -m src.evaluation.benchmark --category grounded_fact   # the original 15 single-fact questions
python -m src.evaluation.benchmark --limit 5       # quick run
python -m src.evaluation.benchmark --skip-ragas    # cheap metrics only (no judge LLM)
```

The judge LLM is Groq `openai/gpt-oss-20b` by default (`EVAL_LLM_MODEL`), which has a higher free quota. Embeddings for answer relevancy use `bge-small`. Results go to `results/benchmark_results.csv`, `results/benchmark_summary.csv` and `results/benchmark_summary.md`.

| System | Faithfulness | Answer Relevancy | Context Precision | Context Recall | Answer Token Recall | Gold Source Hit | Has Citation | Latency (s) |
|---|---|---|---|---|---|---|---|---|
| Naive RAG (dense only) | _run benchmark_ | | | | | | | |
| Hybrid RAG (RRF + rerank) | | | | | | | | |
| **SatyaSetu AI** (agentic) | | | | | | | | |

*Paste the table from `results/benchmark_summary.md` here after a run.* The full benchmark makes roughly 300–400 LLM calls. Free tiers are rate limited, so use `--limit` or `--sleep` if you hit 429 errors.

---

## ⚙️ Configuration (`.env`)

| Variable | Default | Purpose |
|---|---|---|
| `GROQ_API_KEY` | – | **Required** (free) |
| `GOOGLE_API_KEY` | – | Optional Gemini backup |
| `LLM_PROVIDER` | `groq` | `groq` or `gemini` (the other provider becomes the automatic fallback) |
| `QDRANT_PATH` / `QDRANT_URL` / `QDRANT_API_KEY` | `qdrant_db` / – / – | Embedded store, or a Qdrant server / Qdrant Cloud |
| `DATABASE_URL` | – | Postgres (Supabase) for accounts and the library; SQLite when unset |
| `SUPABASE_URL` / `SUPABASE_SERVICE_KEY` / `SUPABASE_BUCKET` | – / – / `satyasetu-docs` | Durable PDF storage |
| `REDIS_URL` | – | Shared answer cache and rate limits (Upstash); in-memory when unset |
| `ANSWER_CACHE_TTL` | `21600` | Seconds to reuse a verified answer (0 = off) |
| `RATE_LIMIT_PER_MINUTE` / `RATE_LIMIT_GUEST_PER_MINUTE` / `RATE_LIMIT_GUESTS_TOTAL_PER_MINUTE` | `10` / `4` / `30` | Questions per minute (0 = no limit) |
| `QUOTA_DAILY_REQUESTS` / `QUOTA_DAILY_TOKENS` | `300` / `1000000` | The shared daily pool (request units, estimated tokens); `QUOTA_DAILY_REQUESTS=0` turns the governor off |
| `QUOTA_AMBER_AT` / `QUOTA_RED_AT` / `QUOTA_HEAVY_WEIGHT` | `50` / `80` / `3` | % of the pool where AMBER and RED start; one heavy job = 3 requests |
| `QUOTA_MEMBER_DAILY` / `QUOTA_GUEST_DAILY` / `QUOTA_HEAVY_DAILY` | `60,25,0` / `20,8,0` / `10,3,0` | Per-user daily allowance in GREEN, AMBER, RED |
| `QUOTA_FORCE_MODE` | – | `green` / `amber` / `red` pins the mode for everyone |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `512` / `64` | Recursive character chunking |
| `FUSION_TOP_K` / `RERANK_TOP_K` | `12` / `4` | Hybrid fusion and rerank depth |
| `MAX_RETRIES` | `2` | Self-correction budget |

---

## 🧯 Troubleshooting

- **`torch` fails to install:** you are probably on Python 3.14+. Install Python 3.12 and delete `.venv`.
- **"Storage folder qdrant_db is already accessed by another instance":** only one process can open the embedded Qdrant at a time. Close the other app, or use Docker Compose.
- **429 / rate-limit errors:** free-tier limits. Add `GOOGLE_API_KEY` for automatic fallback, or wait a minute.
- **Web search returns nothing:** DuckDuckGo throttles anonymous traffic sometimes. SatyaSetu then returns the safe fallback instead of guessing.

---

*Sample PDFs describe a **fictional** company (Navyuga FinServe Pvt. Ltd.) and exist only for demos.*
