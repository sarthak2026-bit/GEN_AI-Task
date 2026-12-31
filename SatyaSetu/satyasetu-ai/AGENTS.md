# AGENTS.md — SatyaSetu AI

Instructions for AI coding agents (Claude Code, Codex, Cursor, Copilot, Gemini CLI, …) working in this repo.
Read this before changing anything. It tells you **which free models the app uses, which agent does what,
and how to decide on your own** when you add or change an agent.

---

## 1. What this project is

SatyaSetu AI is a student-first, free AI placement and career preparation platform (ResumeGrill, AI Interviewer,
VaaniSetu voice practice, Personal Study KB, a study and coding assistant, Image Studio) built on a self-correcting
multi-agent RAG engine (Streamlit UI + FastAPI). A LangGraph pipeline routes each question, runs hybrid retrieval,
grades the evidence, rewrites failed queries, falls back to web search and checks every answer for hallucinations
before showing it.

**Positioning copy (use exactly; one source each).** Headline = `src/config.py: APP_TAGLINE` "Your Free AI Placement
Coach — Build Resumes, Conquer Interviews & Boost Your Communication" (System page, API, sign-in caption, landing
`<h1>`, OG image). SEO `<title>` "SatyaSetu AI: Free AI Interviewer & Resume Builder" (50 chars). Tagline "Powered by
13 AI Agents & Self-Correcting RAG — 50 ATS Resume Templates, Adaptive L1–L5 AI Interviewer, 7-Language Voice Practice
(VaaniSetu), Personal Study KB & Image Studio. 100% Free." README technical hook "13 AI Agents. One Goal: Your Offer
Letter." (13 = the graph's nodes in `src/graph.py`; 9 call an LLM). Never claim "unlimited" (a daily fair-use quota
applies), "zero hallucination", or models the code does not use (no GPT-4 / Claude). Student copy lives in
`ui/auth_view.py` (`AUTH_PILLS`), `ui/satya_ui.py: SUGGESTIONS` (Home chips, verified Search; "Quiz my notes" reaches
the Personal KB through the router's "uploaded" rule), `ui/app_pages/assistant.py: ASSISTANT_SUGGESTIONS`, the
Teammates / Automations templates, `landing/` and README. The agents' LLM prompts (`src/agents/prompts.py`) and the
keyword router keep their document-QA wording: they decide routing, not marketing. The two sample PDFs (a fictional
company's HR and security documents) stay: tests and the RAGAS benchmark use them.

**Hard rule: everything must stay free.** Only free-tier APIs and open-source models. The only required
secret is `GROQ_API_KEY`. Every other key is optional and must have a free fallback.

### Commands

```bash
pip install -r requirements.txt
cp .env.example .env                      # paste GROQ_API_KEY
python scripts/generate_sample_data.py    # sample PDFs + eval dataset
python -m src.ingestion.indexer           # build Qdrant + BM25 index (--reset to rebuild)
streamlit run ui/app.py                   # UI  -> http://localhost:8501
uvicorn api.main:app --port 8000          # API -> /healthz, /health, /ask, /ingest (docs/SCALING_10K_FREE.md)
python landing/build.py --out <gh-pages checkout>   # rebuild the public landing site (validates HTML / JSON-LD / XML)
python -m src.graph "your question"       # run the pipeline once, prints JSON with the trace
python -m src.evaluation.benchmark --limit 5   # quick RAGAS check (use --skip-ragas to save quota)
python -m unittest discover -s tests -v   # routing unit tests (no network)
pytest tests/e2e                          # Playwright real-browser E2E (dev deps, section 6a): MANDATORY for UI changes
```

Embedded Qdrant (`./qdrant_db`) allows **one process at a time**: stop Streamlit before running the API,
the indexer or the benchmark.

### Key files

| File | What it holds |
|---|---|
| `src/config.py` | Settings, **LLM factory `get_llm()`** with **Auto model routing + automatic fallback** (`RoutedLLM`, section 3a), the optional OpenAI-compatible providers (`OPTIONAL_PROVIDERS`), the circuit breaker (`cool_down` / `cooling`), the coding detector (`looks_like_code`), model catalog, embedder / reranker / Qdrant singletons |
| `src/quota_governor.py` | **Smart Dynamic Pool Quota Governor** (section 7): today's app-wide use (UTC day; requests, heavy jobs, estimated tokens, cache hits, active users) in Upstash Redis or memory, the pool mode GREEN / AMBER / RED, per-user daily allowances, `admit()` (decide + count) and `check()` (decide only). UI: `satya_ui.enforce_rate_limit(heavy=...)`, `ui/quota_view.py` (BYOK panel, quota notice, admin Daily Pool Status card). Tests: `tests/test_quota_governor.py`, `tests/e2e/test_quota.py` |
| `src/memory.py` | Conversation memory compression: `compress_turns()` folds the turns older than the newest 6 into one short extractive summary once a chat has more than 8 (no LLM call). Used by the Assistant, the Grill Assistant and the AI Interviewer |
| `src/retrieval/cohere_rerank.py` | Optional Cohere Rerank (`COHERE_API_KEY`), applied on top of the local cross-encoder; 4 s timeout, any failure keeps the local order |
| `tests/test_model_routing.py` | Unit tests for the routing chains, manual picks, fallback on 429 / token limit / 503 / timeout, missing keys, optional-provider gating, the circuit breaker, the coding detector ("Class XII (CBSE)" is not code) and memory compression (no network) |
| `src/ai_interviewer/` | AI Interviewer backend: `schema.py` (config, turns, session, sections, lengths, ladder thresholds), `engine.py` (redaction, question plan, L1-5 ladder, streamed questions, silent scoring, closing feedback), `metrics.py` (fillers in English / Hinglish / Hindi, words per minute, camera score, weights that always sum to 100 %, scorecard), `report_pdf.py` (PDF with fpdf2 core fonts, and Markdown). Page: `ui/app_pages/ai_interviewer.py`; browser-only camera monitor: `ui/interview_camera.py` (CCv2). Tests: `tests/test_ai_interviewer.py`, `tests/e2e/test_ai_interviewer.py` |
| `tests/test_answer_routing.py` | Unit tests for 3-tier answer routing through the real graph (fake LLM / retriever / DuckDuckGo): verified KB answers, General AI, web failure hand-off, "not in your documents", cache rules, and the Knowledge base / Web search toggles (KB only: 0 DuckDuckGo calls even for live questions, honest "not in your Knowledge Base", cited verified answers; web only: 0 retrievals; both off: neither; both on: unchanged) |
| `tests/test_kb_delete.py` | Unit tests for deleting a knowledge-base document (in-memory Qdrant / bucket / database stubs): Qdrant points, BM25 chunks, local PDF and bucket copy removed, cached answers invalidated (index fingerprint), no ghost restore, bucket offline → pending-delete mark (never restored, retried later), index failure deletes nothing, guests refused |
| `src/ingestion/indexer.py` → owner helpers | **Personal Knowledge Base** isolation (section 3b): `SHARED_OWNER`, `safe_owner`, `owner_scope`, `owner_of`, `doc_dir`, `owner_filter`; `index_files(paths, owner)` / `delete_document(source, owner)`. Retrieval (`hybrid_retriever.retrieve(owners=...)`), the answer cache (`make_key(owner=...)`), the bucket (`object_store.*(owner=...)`) and the UI (`satya_ui.kb_owner()` / `kb_scope()` / `can_delete_document()`) all take the owner explicitly |
| `tests/test_personal_kb.py` | Unit tests for per-user isolation on a real embedded Qdrant (fake embedder / reranker / bucket): user A's chunks, keyword hits, local file, bucket key and cached answers are invisible to user B; same-file-name isolation and delete; A can't delete B's or shared documents, an admin can delete shared ones (`SharedDeleteAdminRule`, on real accounts: with `ADMIN_EMAILS` an SSO admin with a listed email can, a member, a password account with a listed email, a legacy password admin, a guest and an admin whose role was taken away since sign-in can't); guests can't add or delete (nothing written); legacy owner-less chunks are shared; restore and rebuild put each file back under its owner and never a deleted one; owner ids can't name a path; default mode = own KB + web, KB-only = 0 web calls and the honest reply |
| `api/main.py` | FastAPI service, built by `create_app()`: `GET /healthz` (cheap liveness / readiness, no secrets), `/health`, `POST /ask` (`use_kb` / `use_web`; shared documents only; per-client `API_RATE_LIMIT_PER_MINUTE` + the quota governor as a guest, 429 + `Retry-After`; `X-API-Key` = `API_ADMIN_KEY` is unlimited), `POST /ingest` (needs the admin key, else loopback only). CORS only from `CORS_ORIGINS` (never credentials); every response has `X-Request-Id`, `X-Response-Time-Ms`, `Server-Timing`. Clients are counted by a hash of their address (`API_TRUST_PROXY=1` reads `X-Forwarded-For`). Tests: `tests/test_api.py` |
| `landing/` | Source of the public landing site (GitHub Pages `gh-pages` branch): `index.html` (SEO tags, `SoftwareApplication` + `FAQPage` JSON-LD, a visible FAQ that matches it), `site.css` (inlined into every page: one request, no web fonts, no JS), `build.py` (renders `privacy.html` / `terms.html` from `PRIVACY.md` / `TERMS.md`, writes `sitemap.xml`, `robots.txt`, `404.html`; validates first; never deletes the Search Console `google*.html` file), `make_images.py` (Open Graph image and touch icon from `assets/icon.svg`). Change the policies in the `.md` files, then rebuild |
| `docs/SCALING_10K_FREE.md` | Free-tier scaling runbook: Cloudflare Pages, FastAPI readiness and settings, Supabase Free + pgvector option, Upstash Redis, honest limits and when to pay |
| `ui/accounts.py` → email accounts, sessions, codes | Email/password accounts: `create_account` (full name + email + password; normalized, unique among local accounts, `DUPLICATE_EMAIL`; internal username derived), `authenticate` (email in any case, or a legacy username; `INVALID_LOGIN` points to Forgot password). **Stay signed in**: `create_session` / `user_for_session` / `revoke_session` / `revoke_user_sessions` (opaque token in the `ss_session` cookie, SHA-256 in `auth_sessions`, 30 days, deleted on Sign out; local accounts only). **Forgot password**: `request_password_code` (6-digit `secrets.randbelow` code, scrypt hash in `password_reset_codes`, 10 min, 60 s cooldown + 5 an hour per email, same `OTP_SENT` answer for unknown emails, `EMAIL_NOT_CONFIGURED` when no sender), `verify_password_code` (constant time, 5 wrong tries kill it, single use), `set_password_after_code` (the optional new password). `ADMIN_EMAILS` / Admin · Unlimited never apply to password accounts (unchanged). UI: `ui/auth_view.py` (forms, 3-step reset card, `restore_session`), `ui/session_cookie.py` (sets / clears the cookie with a tiny script). Google sign-in and Guest Mode are separate flows. Tests: `tests/test_auth_otp.py`, `tests/e2e/test_auth_otp.py` |
| `src/auth/email_sender.py` | Free email for the codes: Gmail / any SMTP (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS` = App Password, `SMTP_FROM`), else Resend (`RESEND_API_KEY` + `SMTP_FROM`); never logs a code or credential. Tests capture messages in memory (`capture()`); the offline E2E server (src/e2e_fake.py on) writes them to `SATYASETU_E2E_OUTBOX` inside its temp folder only, so **0 real emails** in tests |
| `tests/test_startup_speed.py` | Page-run speed guards: the Groq model-list check behind every Ask / VaaniSetu rerun (`src/config.py: _groq_live_ids`) reuses a good list for an hour, never repeats a failed check for 5 minutes, refreshes a stale list in the background and runs one check at a time |
| `tests/e2e/` | Playwright E2E suite in real Chromium (section 6a): `conftest.py` (scratch server + temp DB), `seed_db.py`, `test_ui.py`, `test_responsive.py` (every page at 360-1920 px, phones, tablet drawer), `test_autoscroll.py` (smart auto-scroll), `test_home_row.py` (Home quick row), `test_resume_grill.py`, `test_ai_interviewer.py`, `test_quota.py`, `test_knowledge_base.py` (personal add / delete, isolation between two accounts, guests read-only, Knowledge Base only answers), `test_auth_otp.py` (email Create account / Sign in / stay signed in, Forgot password email code), `test_translator.py` (Live Translator Custom source language) |
| `src/e2e_fake.py` | Offline fake chat model for the E2E suite only (on only with `SATYASETU_E2E_FAKE_LLM=1` **and** a temp `satyasetu_e2e_` SQLite DB); web search returns nothing while it is on |
| `ui/glass_theme.py` → `_TURN_SCROLL` | Smart auto-scroll for new turns in chat and VaaniSetu. Each user turn is wrapped in `satya_ui.turn_anchor()` (`.st-key-ssq_<group>_<id>`, `ssnew_` in the run that adds it). Keep `tests/test_page_script.py` passing: `st.html` drops a script silently if it contains `<` before a letter, `/` or `!` |
| `.streamlit/config.toml` | Theme and UI settings (Geist, indigo, 14px base). A byte-for-byte copy lives at the **repository root** (`GenAi-Task/.streamlit/config.toml`), because Streamlit Community Cloud runs from the repo root and loads only that one; edit both (`tests/test_streamlit_config.py` fails if they differ or if either holds a secret) |
| `requirements-dev.txt` | Dev/test-only deps (pytest, Playwright). Never merged into `requirements.txt` |
| `src/graph.py` | The compiled LangGraph `StateGraph` (the agent wiring) |
| `src/agents/nodes.py` | Every agent node + the `decide_*` routing functions |
| `src/agents/prompts.py` | All agent system/user prompts |
| `src/agents/state.py` | `AgentState` and `initial_state()` |
| `src/retrieval/hybrid_retriever.py` | Dense + BM25 + RRF + cross-encoder |
| `src/tools/image_gen.py` | Image Studio (FLUX on Hugging Face, Pollinations backup, prompt enhancer) |
| `src/resume_grill/` | ResumeGrill: `schema.py` (resume / Q&A data + the `build_blocks` model every renderer reads, so empty fields are skipped in one place; `StyleConfig`: every design choice of the live editor (page size, margins, compact fit, font family, sizes, colours, section order, hidden sections; `None` / `""` = the template's own, so a template switch keeps the user's edits); `visible_blocks` drops hidden sections for every renderer and for `resume_to_text`), `templates.py` (50 structurally distinct templates, 10 in each of 5 categories, each with its own margin 11-16 mm / 9-10.5 pt / line height; `search`, accents, sample profile and the fictional `DEMO_PROFILE` of the dummy preview; `PAGE_SIZES` A4 / US Letter / US Legal / Executive, `MARGIN_PRESETS`, `FONT_FAMILIES`; **`look()` merges a template with a StyleConfig into the one `Look` the HTML, PDF and DOCX renderers all draw with**, so the three outputs can't drift; `metrics()` is a view of it; `readability_warnings` = WCAG contrast checks), `render_html.py` (preview scaled from the chosen page size: `--u` = 1 mm of the sheet via container-query units (`--pw` / `--ph`); **one white `.rg-paper` sheet per PDF page**, drawn from the page plan, a section carried over to the next sheet marked `data-cont` without its heading; A4 thumbnails), `render_pdf.py` (fpdf2; core fonts or the bundled OFL TTFs in `ui/static/fonts` (Carlito, Gelasio, Caladea: metric-compatible with Calibri, Georgia, Cambria; also served to the preview via `server.enableStaticServing`); any page size, selectable text, per-column page breaks with keep-together / orphan / widow control; **`paginate()` is the one page plan** for the preview, PDF and DOCX: each section is split into pieces (an entry, a list item, a skill group) that never split across pages, a heading stays with its first piece; auto mode tightens the spacing in up to 3 `FIT_STEPS` (floors: 10 mm margin, 9 pt, line height 1.15) only to remove a nearly empty last page (< 35 % full), and only the values left on the template's own (a size, line height, margin or gap the user set is never changed); `StyleConfig.target_pages` (None = auto, 1-4; + Add Page / - Remove Page) and `page_break_before` (a section's "Start on a new page") pick the page breaks; text is never dropped, `overflow` says when the content can't fit the target; cached; `count_pages` = its page count; Prep Kit PDF by section plus saved Grill Assistant replies), `render_docx.py` (python-docx, the chosen page size and margins, the matching Office font; Prep Kit Markdown by section plus saved replies), `assistant.py` (the Grill Assistant chat: language detection, grounded + redacted messages, `stream_reply` through the router, `unsupported_numbers`), `parser.py` (PDF / DOCX / TXT in memory, section detection, `redact`), `griller.py` (bullet polish, summary; `analyse` = per-section weightage, `new_job` / `run_round` / `add_more` = the batched per-section grill with dedupe, `start_worker` = the same on a background thread the page polls). Page: `ui/app_pages/resume_grill.py` (tabs Templates / Edit & Customize / Resume Grill; the split-screen editor keeps its form in `rg_saved` and writes it back after a tab or Edit / Live Preview switch, because Streamlit rebuilds a widget that was not shown as empty). Tests: `tests/test_resume_grill.py`, `tests/test_resume_grill_editor.py`, `tests/e2e/test_resume_grill.py` |
| `ui/chat_engine.py` | Assistant chat, plugins, attachments, Whisper transcription |
| `ui/voice_engine.py` | Voice mode personas, edge-tts voices, voice panels. `listen()` is the one speech-in path for voice chat, placement practice and the Live Translator: soft speech is detected in the speech band against the clip's own noise floor and boosted, and a clip heard only that way must also pass `soft_transcript_ok` (confident, not repeated) so boosted noise never becomes words. Keep `tests/test_voice_quiet.py` passing. Live Translator **Custom** source (`AUTO_LANG` = `"auto"`, `AUTO_LABEL` "Custom · any language", first in `SOURCE_LANGUAGES`, never a reply language): the user speaks any language or a mix; `listen()` pins no language, script hint or script rewrite (Whisper detects it), `translation_system` / `translate_answer` tell the model to detect it, the search query is always translated to English; Swap is disabled while Custom is picked; `source_name()` = "any language". Tests: `tests/test_translator_custom.py`, `tests/e2e/test_translator.py` |
| `ui/scheduler.py` | Automations (scheduled prompts) |
| `ui/fresh_code.py` | Keeps a running server on the code on disk. Streamlit Community Cloud pulls a push into the live process, and Streamlit only drops changed modules when an open session's watcher saw the change, so a push with no tab open once ran the new voice page against the old `voice_engine` (`AttributeError: ... SOURCE_LANGUAGES`). `ui/app.py` calls `refresh()` at the top of every run, before any project import: when a loaded project module's file (under `ui/` or `src/`) changed, every project module is dropped from `sys.modules` and re-imported by the run, except the stateful ones in `KEEP` (`src`, `src.config`, `src.db`, `src.quota_governor`, `src.cache`, `src.storage`, `src.retrieval`, `src.ingestion`: a change there is logged once and applies at the next restart). Logs `Code updated on disk: re-importing N project modules.` Process-wide registry in `st.cache_resource`. Tests: `tests/test_fresh_code.py` |
| `src/evaluation/benchmark.py` | RAGAS benchmark (Naive vs Hybrid vs SatyaSetu) |

---

## 2. Free model registry (what is in use today)

All defaults live in `src/config.py` → `get_settings()` and can be overridden in `.env`.

| Role | Model (default) | Provider (free tier) | Env var | Why this model |
|---|---|---|---|---|
| **Main writer / verifier** | `openai/gpt-oss-120b` | Groq | `GROQ_MODEL` | Strongest free reasoning; used where answer quality matters |
| **Helper agents** (router, grader, planner, …) | `openai/gpt-oss-20b` | Groq | `FAST_MODEL` | Fast, cheap, higher quota; good enough for JSON decisions |
| **Translation / regional voice, fallback** | `gemini-3.5-flash-lite` | Google AI Studio | `GEMINI_MODEL`, `GOOGLE_API_KEY` | Generous free quota; first choice for translation, backup everywhere else |
| **Long context / coding / Deep Research** | `gemini-helium` | Google AI Studio | `GEMINI_LONG_MODEL` | 1M-token context, free tier |
| **Translation backup** | `qwen/qwen3.8-27b` | Groq | `QWEN_MODEL` (`""` = skip) | Strong multilingual model |
| **Spare Gemini** (end of the RAG and long chains) | `gemini-4-hydrogen` | Google AI Studio | `GEMINI_SPARE_MODEL` (`""` = skip) | Free, 1M context, a separate quota from `gemini-helium` |
| **Optional free fallbacks** (only when the key is set) | Cloudflare Workers AI `@cf/google/gemma-4-26b-a4b-it`, `@cf/qwen/qwen3.8-27b`, `@cf/openai/gpt-oss-120b`; SambaNova `gemma-4-31B-it`, `gpt-oss-120b`; OpenRouter `google/gemma-4-31b-it:free`, `nvidia/nemotron-3-ultra-550b-a55b:free` | OpenAI-compatible (`langchain-openai`) | `CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_API_TOKEN`, `SAMBANOVA_API_KEY`, `OPENROUTER_API_KEY` | Last-resort extra quota; appended after the built-in chain (section 3a). Shown on the Plugins page as Ready / Not configured (optional) |
| **Optional reranker** | Cohere `rerank-v3.5` | Cohere | `COHERE_API_KEY` | Re-orders the top passages on top of the local cross-encoder; off by default |
| **Long-context threshold** | `12000` characters | – | `LONG_CONTEXT_CHARS` | Standard questions above this move to the long-context chain |
| **Preferred provider** | `groq` | – | `LLM_PROVIDER` (`groq`\|`gemini`) | `gemini` moves Google models to the front of every chain |
| **RAGAS judge** | `openai/gpt-oss-20b` | Groq | `EVAL_LLM_MODEL` | Many calls per benchmark → needs the high-quota model |
| **Embeddings** | `BAAI/bge-small-en-v1.5` | Local (sentence-transformers, CPU) | `EMBEDDING_MODEL` | Small, fast, free, good retrieval quality |
| **Reranker** | `cross-encoder/ms-marco-MiniLM-L-6-v2` | Local (CPU) | `RERANKER_MODEL` | Cheap precision boost on top-12 → top-4 |
| **Speech-to-text** | `whisper-large-v3`, then `whisper-large-v3-turbo` | Groq | – (`ui/chat_engine.py: WHISPER_MODELS`) | Best free multilingual STT (Hindi, Bengali, Marathi, …) |
| **Text-to-speech** | Microsoft Edge neural voices (`hi-IN-SwaraNeural`, `en-IN-NeerjaNeural`, …) | `edge-tts` (no key) | – (`ui/voice_engine.py`) | Free, natural Indian voices |
| **Image (fast)** | `black-forest-labs/FLUX.1-schnell` | Hugging Face Inference Providers | `IMAGE_MODEL`, `HF_TOKEN` | 4 steps, very low credit use |
| **Image (detailed)** | `black-forest-labs/FLUX.1-dev` | Hugging Face | – | Better detail, slower, more credits |
| **Image backup** | `pollinations/flux` | Pollinations.ai (no key needed) | `IMAGE_BACKUP`, `POLLINATIONS_API_KEY` | Used when HF has no token / credits |
| **Web search** | DuckDuckGo text search (`ddgs`) | – (no key) | – | Free web evidence for the `web_search` / `web_augment` agents |

### User-pickable chat models (`src/config.py: MODEL_CATALOG`)

| id | Provider | Best for |
|---|---|---|
| `openai/gpt-oss-120b` | Groq | Strongest reasoning, final answers, deep research |
| `openai/gpt-oss-20b` | Groq | Light and fast; helper agents, short replies |
| `qwen/qwen3.8-27b` | Groq | Multilingual (Hindi/Bengali/Marathi/Bhojpuri/Maithili) and code |
| `gemini-helium` | Google | Long context (1M input tokens: big attachments, long threads), free tier |
| `gemini-3.5-flash-lite` | Google | Fast, generous free quota, safe default fallback |

`available_models()` hides Groq models that the account cannot use right now (live list cached 1 hour, a failed check
retried after 5 minutes, refreshed in the background: page runs never wait on it; `tests/test_startup_speed.py`).
**Never hard-code a model id inside a node.** Add it to `MODEL_CATALOG` / settings and go through `get_llm()`.

> Note: `README.md` says the RAGAS judge default is `llama-3.1-8b-instant`, but `src/config.py` and
> `.env.example` use `openai/gpt-oss-20b`. The code is the source of truth; fix the README when you touch it.

---

## 2a. Newer free models (checked online on 2026-12-23)

Checked on the providers' own pages: [Groq models](https://console.groq.com/docs/models),
[Groq rate limits](https://console.groq.com/docs/rate-limits), [Groq deprecations](https://console.groq.com/docs/deprecations),
[Gemini pricing](https://aistudio.google.com/docs/pricing), [Gemini rate limits](https://aistudio.google.com/docs/rate-limits),
[OpenRouter limits](https://openrouter.ai/docs/api-reference/limits).
**Free tiers change often. Re-check these pages before you depend on any row below.**
None of these models is wired into the app yet, except `gemini-4-hydrogen` (the spare at the end of the RAG and long chains, section 3a) and OpenRouter `:free` (an optional fallback, only with `OPENROUTER_API_KEY`). To add one, follow section 6 and add it to `MODEL_CATALOG`.

### Free and useful for this project

| Model id | Provider | Status | What it could do here |
|---|---|---|---|
| `meta-llama/llama-prompt-guard-2-86m` (or the lighter `-22m`) | Groq | Preview | **Prompt-injection guard.** Screen web-search results and uploaded PDF chunks before `generate`, so injected text in a web page or document cannot steer the answer. 512-token input, so check chunk by chunk |
| `openai/gpt-oss-safeguard-20b` | Groq | Preview, 3 RPM | **Safety / policy classifier.** An optional moderation agent for user questions or Image Studio prompts. Low RPM: use only where needed |
| `canopylabs/orpheus-v1-english` | Groq | Preview | English text-to-speech. Keep edge-tts as the default (free, covers Hindi/Bengali/Marathi); this is only an alternative English voice |
| `gemini-4-hydrogen` | Google | Free input, output and caching | Text, image, video, audio and PDF in, text out, 1M input tokens. Spare long-context Gemini model (`gemini-helium`, its twin, is already in `MODEL_CATALOG`). Live API not supported |
| `gemini-3.5-flash-lite` | Google | Free input and output (confirmed) | Already the fallback. On the free tier: no context caching and no Google Search grounding |
| `gemini-transcribe-1` | Google | Free, 30 RPM / 100K TPM / 300 RPD | Speech-to-text **fallback** when the Groq Whisper quota runs out (voice mode, Assistant mic) |
| `gemini-embedding-001`, `gemini-embedding-2` | Google | Free input (batch is paid) | API embeddings. Keep the local `bge-small` unless retrieval quality must improve: switching means a full re-index and per-query API calls |
| `gemini-3.8-flash-tts`, `gemini-3.8-flash-lite-tts` | Google | Listed as free (not verified word for word) | Possible extra TTS voices. Verify before using |

### Free with low limits (use only as a last fallback)

- **OpenRouter `:free` models** (model ids end in `:free`): 20 requests/min and **50 requests/day** with under 10 credits
  bought, 1000/day after that; resets 00:00 UTC. The live list changes weekly and could not be read from the API on
  2026-12-23, so take ids from <https://openrouter.ai/models?max_price=0>. It is OpenAI-compatible, so it would be a new
  third provider in `get_llm()`. Free hosts differ in data policy (some may train on prompts): do not send private
  documents through them.

### Not free, or not worth adding

| Model / provider | Why |
|---|---|
| `minimaxai/minimax-m2.7`, `meta-models/muse-spark-open` (Groq) | Enterprise pricing only |
| `gemini-4-neon`, `gemini-4-carbon`, `gemini-3.8-flash`, `gemini-3.1-pro-preview`, Nano Banana / Lyria / Genie image, music and world models | Paid only (or no free standard tier) |
| Cerebras | Recent third-party reports say there is no permanent free tier any more, only a 30-day trial credit. Not verified on Cerebras's own docs |

### Retired: never use these ids

Groq shut these down (see the deprecations page): `llama-3.1-8b-instant` and `llama-3.3-70b-versatile` (2026-08-16),
`qwen/qwen3.6-27b` (→ `qwen/qwen3.8-27b`), `qwen/qwen3-32b`, `meta-llama/llama-4-scout-17b-16e-instruct`,
`meta-llama/llama-4-maverick-17b-128e-instruct`, `moonshotai/kimi-k2-instruct*`, `groq/compound`, `groq/compound-mini`,
`meta-llama/llama-guard-4-12b` (→ `openai/gpt-oss-safeguard-20b`), `gemma2-9b-it`, `deepseek-r1-distill-llama-70b`,
`mistral-saba-24b`, `qwen-qwq-32b`, `distil-whisper-large-v3-en`, `playai-tts*` (→ Orpheus).
Google: `gemini-2.5-flash` is deprecated and is routed to `gemini-3.5-flash-lite`.

### Free quota to plan around

Groq's rate-limits page shows **10 RPM, 100 requests/day, 8K tokens/min, 200K tokens/day** each for `gpt-oss-120b`,
`gpt-oss-20b` and `qwen/qwen3.8-27b` (Whisper: 10 RPM, 100/day). The page does not say clearly whether these are
Free-plan or Developer-plan numbers; your real limits are at <https://console.groq.com/settings/limits>.
One Pro or Deep question makes about 5-10 LLM calls, so the daily cap is reached quickly. This is why helper agents
use the 20B model, why the Gemini fallback matters, and why the answer cache must stay on.

### Resolved: `gemini-3.5-flash` replaced by `gemini-helium` (2026-12-23)

`gemini-3.5-flash` still exists in the API's model list, but it has no entry on Google's pricing page (so its free
status is unknown), and 3 of 3 test calls returned **HTTP 503 "high demand"**. `gemini-helium` is listed as free and
answered every test call, so it took its place in `MODEL_CATALOG`. A profile, teammate or automation that saved
`gemini-3.5-flash` now falls back to **Auto** (`model_info()` returns the first catalog entry), so nothing breaks.
`available_models()` live-checks only Groq ids; if you add a Gemini id, make one test call first.

---

## 3. The agents in the RAG pipeline (`src/graph.py`)

```
START ─┬─ (thread has history) -> contextualize ─┐
       └─────────────────────────────────────────┴─> router
router ─┬─ Tier 1 vectorstore, quick      -> retrieve
        ├─ Tier 1 vectorstore, pro / deep -> plan -> retrieve
        ├─ Tier 2 web_search              -> web_search ─┬─ results   -> generate
        │                                                └─ 0 / error -> direct_answer (web unavailable note)
        └─ Tier 3 direct_answer           -> direct_answer (General AI) -> END
retrieve -> grade_documents ─┬─ >=1 relevant, quick/pro -> generate
                             ├─ >=1 relevant, deep      -> web_augment -> generate
                             ├─ 0 & retry < 2           -> rewrite_query -> retrieve
                             ├─ 0 & retry >= 2          -> direct_answer ("not in your documents" note)
                             └─ 0 & retry >= 2, KB only -> kb_not_found -> END
generate -> hallucination_check ─┬─ grounded                 -> related -> END
                                 ├─ hallucinated & retry < 2 -> generate (strict)
                                 ├─ otherwise                -> direct_answer ("not verified" note)
                                 └─ otherwise, KB only       -> kb_not_found -> END
```

**Knowledge base / Web search toggles** (`use_kb` / `use_web` in `AgentState`, `run_query` / `stream_query`, the
API's `/ask`; the UI takes them from the Assistant ⌄ tools, whose defaults come from the Plugins page). They are
enforced in code (`forced_route`, and hard blocks inside `retrieve`, `web_search`, `web_augment` and
`direct_answer`), never by a prompt:

| Toggles | Routing |
|---|---|
| both on (default) | the diagram above, unchanged |
| KB only (web off) | router skipped → `vectorstore`; 0 web calls (Deep's `web_augment` adds none); nothing verified after the retries → `kb_not_found`: `P.KB_ONLY_MISS_ANSWER` (or `KB_ONLY_UNVERIFIED_ANSWER`; `MODELS_BUSY_ANSWER` when the writer failed), `answer_type` `kb_miss`, badge **Not in your Knowledge Base**, 0 sources, never cached, never General AI |
| web only (KB off) | the router decides, `vectorstore` becomes `web_search`; `retrieve` returns nothing; the Ask page skips the answer cache |
| both off | router skipped → `direct_answer`; 0 retrieval and 0 web calls |

In the UI, verified Search (Assistant off) passes the tools' state; Assistant on with **only** Knowledge base ticked
runs this pipeline in KB-only mode (a teammate keeps its own tools and chat). Tests: `tests/test_answer_routing.py`
(`KnowledgeBaseOnly`, `WebOnly`, `BothOff`, `BothOnUnchanged`), `tests/e2e/test_knowledge_base.py`.

### 3b. Personal Knowledge Base (owner scope)

`kb_owner` in `AgentState` (`run_query` / `stream_query(kb_owner=...)`) is the signed-in user's id; `retrieve` reads
only `owner_scope(kb_owner)` = (that user, `shared`). `None`, `""` or a guest id = (`shared`,) only: a missing owner
fails safe to the shared documents, never to everyone's. Every layer is keyed by the owner:

| Layer | Isolation |
|---|---|
| Qdrant | `owner_id` in every point's payload (indexed on a remote cluster); every dense search has `must=[owner_filter(scope)]`; a point with no `owner_id` (indexed before this change) counts as shared (`IsEmptyCondition`). Personal chunk ids include the owner, so two users' `notes.pdf` never collide; shared ids are unchanged |
| BM25 | chunks carry `owner_id`; a BM25 index is built per owner scope (LRU-cached), so neither hits nor IDF statistics leak between users |
| Disk | shared: `RAW_PDF_DIR` (`data/raw_pdfs/`); personal: `USER_PDF_DIR/<owner>/` (`data/user_pdfs/`, git-ignored) |
| Supabase Storage | shared: `pdfs/<name>`; personal: `users/<owner>/<name>`; pending-delete marks are `<owner>/<name>` (a bare name = shared) |
| Answer cache | the key holds the owner scope and that scope's index fingerprint (`SCHEMA` `v2`) |
| UI caches | `satya_ui._chunks_frame(stamp, scope)`: one `st.cache_data` entry per owner scope and index stamp (nanosecond mtime + size of the BM25 file), so an entry never holds another user's chunks; whole-index checks use `index_chunk_count()` (a number only) |

Owner ids must match `^[A-Za-z0-9_-]{1,64}$` and never start with `guest-` (`safe_owner` raises), so an id can't name
a path. Permissions (`satya_ui.can_delete_document`): a member adds and deletes only their own documents; shared ones
are "Shared (read-only)" and only an admin deletes them (an admin can never delete another user's personal
document); guests write nothing. "Admin" everywhere in the UI (`satya_ui.is_admin()`) is `accounts.is_workspace_admin`
= the Admin · Unlimited rule (`unlimited_quota`): with `ADMIN_EMAILS`, only a Google (SSO) account with a listed,
verified email, never a password account even if its stored role says admin; without the list, the admin role. A
shared delete is checked again against the stored account, so a role taken away since sign-in no longer counts.
A deleted shared document stays deleted: its name is kept in `app_meta` (`kb_removed_shared`, `indexer.removed_shared`)
and skipped when the shared folder is indexed, so the sample PDFs that ship in `data/raw_pdfs` don't come back on a
fresh disk; indexing the same name again as shared clears it. `indexer.purge_shared_once(marker)` deletes every
shared document once per database; `ui/app.py: cleanup_shared_documents` runs it (marker `shared-2026-12-30`, the
owner's request) only on a Postgres database (the live app), never on SQLite, so unit and E2E runs keep the samples. The API's `/ask` and `/ingest` use the shared scope. Every caller of retrieval
(Ask, the Assistant's Knowledge plugin, VaaniSetu, automations) passes the owner. Tests: `tests/test_personal_kb.py`.

**3-tier answers, no dead ends.** There is no "insufficient verified evidence" reply any more: every path ends in
a real answer. `answer_type` in the result says how it was made and drives the badge: `verified` (Tier 1, checked
against the documents → **Verified grounded**, the only kind the answer cache stores), `web` (Tier 2, checked
against web results → **Web Search**) or `general` (Tier 3 → **General AI**, `is_grounded` false, no documents and
no citations). `general_reason` says why General AI answered: `""` (the router sent it), `kb_gap`, `kb_unverified`,
`web_unavailable` or `web_unverified`; for the last four the node puts a fixed one-line notice
(`prompts.py: *_NOTE`) above the answer. A company-specific question the documents don't cover is **not** sent to
the public web (the web can't know your policy); it gets general guidance under "Not in your documents".
If the LLM router fails, `heuristic_route()` (keywords) picks the tier. Tests: `tests/test_answer_routing.py`.

| Node | Function (`src/agents/nodes.py`) | Job | Routing task (section 3a) |
|---|---|---|---|
| `contextualize` | `contextualize` | Turns a follow-up into a standalone question using thread history | `fast` |
| `router` | `route_question` | Picks Tier 1 `vectorstore` (own documents) / Tier 2 `web_search` (live facts) / Tier 3 `direct_answer` (everything else); keyword fallback `heuristic_route` | `fast` |
| `plan` | `plan_research` | Splits Pro (2-3) / Deep (3-5) questions into sub-queries | `fast` |
| `retrieve` | `retrieve` | Hybrid search: Qdrant dense + BM25 → RRF (top 12) → cross-encoder (top 4) | no LLM |
| `grade_documents` | `grade_documents` | One batch call grading all passages for relevance | `fast` |
| `rewrite_query` | `rewrite_query` | Rewrites the query when nothing relevant was found (max `MAX_RETRIES`=2) | `fast` |
| `web_search` | `web_search` | DuckDuckGo evidence for live questions, capped at `WEB_TIMEOUT_S` = 3.5 s; 0 results / error / rate limit / timeout → `direct_answer` with a notice | no LLM |
| `web_augment` | `web_augment` | Adds trusted web sources in Deep mode | no LLM |
| `generate` | `generate` | Writes the answer with numbered `[n]` citations | `rag` (`long` in Deep Research, or by itself for long input) |
| `hallucination_check` | `check_hallucination` | Groundedness + answer relevance check | `rag` (`long` by itself for long evidence) |
| `related` | `suggest_related` | Three follow-up questions | `fast` |
| `direct_answer` | `direct_answer` | **General AI**: full markdown answer in the user's language, with the thread's history, no retrieval and no citations; also the no-dead-end hand-off (with a one-line notice) | `rag` (`general_task`: `translate` for Indian scripts / translation, `long` in Deep Research; coding moves to `long` by itself) |
| `kb_not_found` | `kb_not_found` | Knowledge Base only mode with nothing verified: the fixed honest reply, no sources, no General AI | no LLM |

`fast=True` in `call_llm_json(...)` / `get_llm(fast=True)` = the `fast` chain; `task=...` picks another chain.
A model picked by the user goes first in every chain (section 3a).

## 3a. Auto model routing and automatic fallback (`src/config.py`)

With the model picker on **Auto**, `get_llm()` returns a `RoutedLLM`. Each call picks a chain of free models from
its **task**, skips models whose provider has no API key, and tries them in order. **Any** error from an Auto
pick (429 rate or token limit, quota used up, 503 / overload, timeout, unreachable, missing model, other provider
error) moves the call to the next model. Nothing crashes for the user unless every model in the chain fails.

| Task (`src.config`) | When | Chain (defaults) |
|---|---|---|
| `TASK_FAST` | Routing, document grading, query rewrite, memory, planning, follow-ups, JSON checks, image prompt enhancer | `gpt-oss-20b` → `gemini-3.5-flash-lite` → `gemini-helium` |
| `TASK_TRANSLATE` | Live Translator, Translator "translate & answer" into a regional language, VaaniSetu replies in Hindi / Hinglish / Bhojpuri / Maithili / Bengali / Marathi, script rewrites, English search-query translation | `gemini-3.5-flash-lite` → `qwen/qwen3.8-27b` (if `QWEN_MODEL` set) → `gemini-helium` → `gpt-oss-120b` |
| `TASK_RAG` (default) | Standard RAG answers, verification, Assistant chat, English voice replies, automations, AI Interviewer questions in English | `gpt-oss-120b` → `gemini-helium` → `gemini-3.5-flash-lite` → `gemini-4-hydrogen` |
| `TASK_LONG` | Input over `LONG_CONTEXT_CHARS` (12,000) chars, 2+ attached files, coding requests, Deep Research `generate` | `gemini-helium` (1M context) → `gpt-oss-120b` → `gemini-3.5-flash-lite` → `gemini-4-hydrogen` |

**Optional providers.** Each provider in `OPTIONAL_PROVIDERS` whose key is set is appended to the end of every chain
with its own model for that task (ids like `cloudflare:@cf/openai/gpt-oss-120b`, shown in notes as
`gpt-oss-120b@cloudflare`). Unconfigured providers never appear in a plan or a note. A template placeholder value
(`your-...`, `replace-...`) counts as not set.

**BYOK and conservation.** `set_request_policy()` (called by `ui/app.py` at the start of every run) sets two
ContextVars: the session's own keys (`use_user_keys`: only the user's Groq / Gemini key is used, never the app's or
an optional provider's; clients built uncached with `_new_groq` / `_new_gemini`; the key is masked in logs with
`scrub_keys`) and `conserve` (quota governor AMBER: `TASK_RAG` runs on the `TASK_FAST` chain with the note
`conserving the free pool`, a heavy picked model is paused; `TASK_LONG` keeps its chain). Every successful call on the
app's keys adds its tokens (reported, else estimated at 4 chars a token) to the governor's pool; BYOK calls never do.

**Circuit breaker.** A model that fails with a quota / outage error is cooled down (`COOLDOWN_SECONDS`: rate-limited
45 s, token quota 90 s, overloaded / timed out / unreachable 30 s, model unavailable 10 min). While it cools down,
later calls move it to the **end** of their plan (a last resort, never dropped) and the note says
`skipped gpt-oss-120b (cooling down: rate-limited)`; a success clears it. Process-wide and in memory only.

**Streaming fallback.** The Assistant, the Grill Assistant and the AI Interviewer stream token by token. If a stream
breaks before its first token with an error that is not a quota / outage error (e.g. a provider whose streaming
endpoint is broken), the same request is retried once without streaming.

**Memory compression.** Past 8 (question, answer) pairs, older turns are sent as one extractive summary
(`src/memory.py`, first sentence of each, at most 1,800 chars) and the newest 6 in full: fewer tokens per call, so
the free tokens-per-minute limits are reached later. The screen still shows the whole chat.

`TASK_RAG` moves to `TASK_LONG` **by itself** per call (`classify_task`): long input, several `--- Attached file:`
blocks, or code (code fences, tracebacks, `def name(` / `class Name:` / `import x` / `from x import y` lines, "write /
debug / fix / implement … code / script / function / regex / query / algorithm / Python / Java / SQL …"). Everyday and
school words such as "class of employees", "import duties", "Class XII (CBSE)", "class 12" or "Class X" do not count as
code (`looks_like_code`; a resume with "Class XII (CBSE)" once went to the long-context chain). Other tasks keep
their chain. `LLM_PROVIDER=gemini` moves Google models to the front of every chain.

**Manual picks.** A model chosen in the picker (or a teammate / automation / voice persona model) goes **first**,
followed by the task's chain. That model falls back **only** on a quota / 429 / token limit / 503 / timeout /
unreachable / missing-model error (`failure_kind()` is not `None`); a bad request or a rejected key is raised to
the user. A saved pick that is no longer in `MODEL_CATALOG` is treated as Auto. Streams fall back only before
their first chunk (switching mid-answer would mix two models' text). Each model gets 1 SDK retry, then the chain moves on.

**Transparency.** Every call records one routing note:

| Note | Meaning |
|---|---|
| `Auto → gpt-oss-20b (fast/control task)` | Auto pick, first model answered |
| `Auto → gemini-helium (long context, 14,343 chars)` | Standard question promoted to long context |
| `Manual → qwen3.8-27b` | The user's pick answered |
| `Fallback → gemini-helium (gpt-oss-120b rate-limited)` | One or more models failed first (each with its reason) |
| `All models failed (…)` / `Stopped, not a quota or outage error (…)` | The error was raised |

Notes go to: the agent step in the **Steps** tab (`details["model_routing"]`, shown with a route icon), the
pipeline result (`result["routing"]`), the usage meter (`usage["routing"]`, `usage["fallbacks"]`), the **Usage**
page (Model fallbacks KPI, Fallbacks and Model routing columns in the activity log) and the log (`satyasetu`).

**Tests.** `python -m unittest discover -s tests -v` (no network). Live check of a real fallback: set
`GROQ_MODEL` to a model id that does not exist and ask a question; the note reads
`Fallback → gemini-helium (… model unavailable)`.

## 4. The other AI agents in the app

| Agent | Where | Models |
|---|---|---|
| **Assistant** (streaming chat, Web + Knowledge-base plugins, attachments) | `ui/chat_engine.py`, `ui/app_pages/assistant.py` | Picked model or default via `get_llm()`; Whisper for voice input |
| **Teammates** (custom assistants with own instructions/model) | `ui/app_pages/teammates.py` | Model saved per teammate |
| **Automations** (scheduled prompts) | `ui/scheduler.py` | Runs `run_query` or `chat_engine.reply` with the automation/teammate model |
| **Voice personas** (4 per language) | `ui/voice_engine.py` | Female: `gemini-3.5-flash-lite` (warm) · Male: `openai/gpt-oss-120b` (precise) · Female: `qwen/qwen3.8-27b` (quick) · Male: `openai/gpt-oss-20b` (practical). `gpt-oss-20b` is swapped to `qwen/qwen3.8-27b` for languages other than English/Hindi |
| **Voice panel** (Interview / Debate / Teacher-student) | `ui/voice_engine.py` | Same personas, two edge-tts speakers |
| **Image prompt enhancer** | `src/tools/image_gen.py: enhance_prompt` | Project LLM (Groq/Gemini) |
| **ResumeGrill bullet polish / summary** | `src/resume_grill/griller.py: polish_bullets, write_summary` | `TASK_FAST` chain; any new number not in the user's text is rejected |
| **ResumeGrill interview grill** | `src/resume_grill/griller.py: analyse, new_job, run_round, add_more, start_worker` | `TASK_RAG` chain. Per section (Skills, Projects, Experience, Technical, HR): recommended 15 (light) to 25 (heavy) from a weightage score, user-adjustable 5-30, "+10 more" up to 60. Batches of at most `BATCH_SIZE` = 8 questions, one section per call, `CONCURRENCY` = 2 calls per round, an `ALREADY_ASKED` list and a rotating `FOCUS` per batch, near-duplicate filter across the whole grill, backoff retry (3 s, 8 s) after the chain itself fell back, bounded calls per section. Runs on a background thread (in-memory job only); the page polls it every second. Resume redacted first (no name / contacts); Experience gets 0 questions when the resume has no jobs, and Experience questions are dropped from other batches |
| **ResumeGrill Grill Assistant** (chat) | `src/resume_grill/assistant.py`, prompt `RESUMEGRILL_CHAT_SYSTEM` | `TASK_RAG` chain for English, `TASK_TRANSLATE` for Hindi / Hinglish (detected from the message, reply in the same language). Streams through the router (fallback before the first chunk). Sends the redacted resume (max 9,000 chars), the numbered question list (max 5,000 chars), the full answers of up to 3 questions the message names ("Q3"), the last 6 turns and the message, all redacted. Mock interview turns end with "Score: N/10"; numbers found in no source are flagged under the reply. History lives in `session_state` only. Messages wait in `rg_chat_queue` (oldest first) until their turn is saved, so a message sent while a reply is still being written never loses the earlier exchange: the interrupted reply is written again first, its quota counted once |
| **AI Interviewer** (adaptive mock interview) | `src/ai_interviewer/engine.py`, prompts `INTERVIEWER_*` | Questions: `TASK_RAG` for English, `TASK_TRANSLATE` for the 6 Indian languages, streamed token by token (fallback before the first chunk, then one non-streaming retry) and rewritten once into the right script if needed. Each answer is scored silently on the `TASK_FAST` JSON chain (0-10 plus subscores); if every model fails, a transparent heuristic marks the score "estimated". Ladder L1-5: >= 7.5 up, 4.5-7.4 hold, < 4.5 down; starts at L1 (L2 for experienced). Plan: Warm-up, then Skills / Projects / Experience (skipped when the resume has none) / Technical / HR by weight, or only the targeted sections; 5 / 10 / 15 / open-ended, or **Custom counts per section** (`InterviewConfig.section_counts`: exactly 1-15 questions per ticked section, in the order Skills → Projects → Experience → Technical → HR & Behavioral, no Warm-up, Experience always 0 without any, total = their sum, 0 refused with `PlanError`; HUD "Projects (2/4) · Overall 4/11 · Level 3/5" from `engine.progress`; the ladder carries across sections; Practice weak section again = 5 fixed questions, `practice_config`). Closing feedback: `TASK_FAST` JSON, padded to exactly 3 strengths and 3 improvements. Resume and answers redacted (no name / contacts); everything in `session_state` only. Voice: edge-tts question audio (cached, in memory), Whisper answers via `voice_engine.listen` (quiet-mic boost). Camera monitor: browser-only (getUserMedia video + MediaPipe tasks-vision from jsDelivr, or the browser's FaceDetector, or a preview only); four percentages are sent once, at End. Scorecard weights 30/20/15/15/10/10 with the camera, the camera's 10 % shared proportionally without it (33.3/22.2/16.7/16.7/11.1), always 100.0 % |
| **Image generator** | `src/tools/image_gen.py: generate_image` | FLUX.1-schnell → FLUX.1-dev → Pollinations |
| **RAGAS judge** | `src/evaluation/benchmark.py` | `EVAL_LLM_MODEL` (Gemini if `LLM_PROVIDER=gemini`) |

---

## 5. How to choose a model (decide on your own)

Use this table when you add a node, a feature or change a default. Pick the **cheapest model that is good enough**:
free-tier quota is the real bottleneck of this project.

| Task type | Use | Reason |
|---|---|---|
| JSON decision, classification, routing, grading, short rewrite, suggestions | `get_llm(fast=True)` → `gpt-oss-20b` | Many calls per question; keep them cheap |
| Translation, script rewrites, regional-language replies | `get_llm(task=TASK_TRANSLATE)` → `gemini-3.5-flash-lite` | Fast, multilingual, generous quota |
| Final user-facing answer, citations, verification, reports | `get_llm()` → `gpt-oss-120b` | Quality and faithfulness matter most |
| Deep analysis that always needs a big context | `get_llm(task=TASK_LONG)` → `gemini-helium` | 1M context; short `rag` input moves here by itself when it gets long |
| Indian languages other than English/Hindi, or code-heavy replies | `qwen/qwen3.8-27b` | Best free multilingual/code model in the catalog |
| Very long input (large attachment, long thread) | `gemini-helium` (spare: `gemini-4-hydrogen`) | 1M-token context window, free |
| Checking web pages / PDF chunks for prompt injection | `meta-llama/llama-prompt-guard-2-86m` (Groq) | Tiny, fast, built for this |
| Moderating user input or image prompts | `openai/gpt-oss-safeguard-20b` (Groq) | Policy classifier; only 3 RPM, use sparingly |
| STT when Groq Whisper is rate-limited | `gemini-transcribe-1` | Free, separate quota |
| Bulk / batch jobs (benchmarks, backfills, many automations) | `gpt-oss-20b` or `gemini-3.5-flash-lite` | Highest free quota |
| Embeddings / reranking | keep local `bge-small` + `MiniLM` cross-encoder | Zero API cost; changing the embedder needs `python -m src.ingestion.indexer --reset` |
| Speech in / out | Groq Whisper / edge-tts | Already free and multilingual |
| Images | FLUX.1-schnell first | Lowest credits; dev only when user asks for detail |

**Rules for every LLM call**

1. Always go through `src/config.py: get_llm()` (or `call_llm_json` in nodes), with the right `task`. It handles
   Auto routing, the fallback chain (section 3a), 1 retry per model, timeouts (60 s), the user's model choice
   (`use_model`), routing notes and token metering (`usage_meter`). Do not create `ChatGroq` /
   `ChatGoogleGenerativeAI` yourself, and do not wrap models in `with_fallbacks`. A UI code path that logs usage
   must pass the usage dict through `usage_fields()` (it keeps the routing notes as text).
2. Agents that must return structure ask for JSON and parse with `parse_json_response`; always handle `None`
   with a safe default (see `route_question`, `grade_documents`).
3. Batch where possible: one grading call for all passages, not one per passage.
4. Every node appends a `_trace(...)` entry so the UI "Agent Reasoning Trace" stays complete.
5. New prompts go in `src/agents/prompts.py`, not inline.
6. Never send the user's name or email to an LLM provider (see `PRIVACY.md`). If you add a new provider or a new
   kind of data sent out, update `PRIVACY.md`.
7. Every new external service needs a free fallback or a graceful "not configured" state; the app must still start
   with only `GROQ_API_KEY`.

## 6. Adding or changing an agent — checklist

1. Write the node in `src/agents/nodes.py` (returns a partial state dict + `trace`), prompt in `prompts.py`,
   new state keys in `state.py` (`AgentState` + `initial_state`).
2. Wire it in `src/graph.py` and, if it branches, add a `decide_*` function. Keep the retry budget bounded
   (`MAX_RETRIES`) so the graph can't loop past `RECURSION_LIMIT`.
3. Pick the routing task with sections 3a and 5 (`fast=True` unless it writes the final answer). A new task or
   chain change goes in `task_chain()`, with a test in `tests/test_model_routing.py`.
4. Update the diagram in `src/graph.py` docstring, the README mermaid chart and the tables in this file.
5. Verify:
   - `python -m src.graph "How many days of paid annual leave do full-time employees get?"` → grounded answer with citations and a sensible `trace`.
   - A web question and a greeting, to hit `web_search` and `direct_answer`.
   - `python -m unittest discover -s tests -v` (routing unit tests, no network).
   - `python -m src.evaluation.benchmark --limit 5 --skip-ragas` (add RAGAS only when needed; it uses quota).
   - `streamlit run ui/app.py` and check the Steps tab shows the new node.
   - `pytest tests/e2e` when the change touches anything a user sees or clicks (section 6a, mandatory).
6. Report honestly: if a free-tier 429 stopped a check, say so instead of claiming it passed.

## 6a. Playwright E2E testing (MANDATORY for UI and user-flow changes)

**Rule.** Before you call any UI or user-flow change ready to push, run the relevant Playwright checks in a
real browser (Chromium) and report the exact pass/fail counts. Use `streamlit.testing.v1.AppTest` and unit
tests too, but they are not enough: they never render CSS or run the browser. So they miss browser-only bugs
like inline `<svg>` stripped by `st.html`, layout overflow and sideways scroll, hidden or unclickable
buttons, CSS that never applies, and JS console errors. A UI change with no passing E2E run is not done.

"UI change" means anything under `ui/` (pages, `glass_theme.py`, `voice_orb.py`, `auth_view.py`, `app.py`,
assets), `.streamlit/config.toml`, or a Streamlit upgrade.

**Setup (once per machine, local only):**

```bash
pip install -r requirements-dev.txt       # = requirements.txt + pytest, playwright, pytest-playwright
python -m playwright install chromium     # the browser (~150 MB, stored outside the repo)
```

**Run:**

```bash
pytest tests/e2e                          # headless Chromium, ~20-30 min (122 tests)
pytest tests/e2e -k vaanisetu             # just one area
pytest tests/e2e --headed --slowmo 300    # watch it
E2E_KEEP_ARTIFACTS=1 pytest tests/e2e     # keep the temp folder (screenshots, server log) and print its path
```

**Isolation. Never weaken it:**
- `conftest.py` starts `streamlit run ui/app.py` on a **free scratch port (never 8501)**, against a **temp
  SQLite DB** (`DATABASE_URL`) and **temp library dir** (`SATYASETU_LIBRARY_DIR`) under `%TEMP%/satyasetu_e2e_*`.
  It seeds one throwaway admin account, one ordinary member (`e2e_member`, for the isolation tests), one usage row
  and one saved session (`seed_db.py`, which refuses to run on any other DB) and
  deletes the folder afterwards. Its shared PDF folder (`RAW_PDF_DIR`) is a temp copy of only the two sample PDFs and
  its personal folders (`USER_PDF_DIR`) are temp too, so a test that adds or deletes a document never touches
  `data/raw_pdfs/` or `data/user_pdfs/` (or a personal PDF kept there).
- It never writes `library/satyasetu.db` or `.env` (the app only reads `.env` for keys). Redis and the
  Supabase object store are switched off for the run.
- Screenshots go only to the temp folder. Never save them in the repo or commit them, nor `test-results/`.
- Tests make **no real LLM or web calls**, so they cost no quota. Every chat model is the offline fake in
  `src/e2e_fake.py` (`SATYASETU_E2E_FAKE_LLM=1`, dummy keys; it refuses to switch on without the temp E2E DB), web
  search returns nothing, TTS returns no audio, the Knowledge plugin searches a temp Qdrant/BM25 index
  (`QDRANT_PATH`, `BM25_PATH`; `QDRANT_URL` blanked), and Hugging Face runs offline (`HF_HUB_OFFLINE=1`, models from
  the local cache). So an E2E test may ask questions; it sees the fake's fixed replies. Checking real answer quality
  belongs in a live check with a temp `DATABASE_URL`, reported separately.

**What the suite covers (`tests/e2e/test_ui.py`, 25 tests):**

| Test | Checks |
|---|---|
| `test_sign_in_card` ×2 | Glass card at 1366×768 and 390×844: "Continue as Guest", Sign in / Create account tabs, logo image loaded, card inside the viewport, no sideways scroll, sidebar hidden |
| `test_guest_one_click_and_exit_hides_sidebar` | One click enters Guest Mode; Exit Guest Mode returns to sign-in with the sidebar hidden |
| `test_locked_sidebar_stays_open_without_sideways_scroll` | Sidebar open (≥200 px), no collapse button, resize handle present, no element in it scrolls sideways, still open after navigating |
| `test_vaanisetu_silent_hub_translator_and_rocket_orb` | Hero, 3 mode cards and the Quick Guide; nothing plays or autoplays; Live Translator tab opens; Rocket Orb is sized, its `.ss-body` uses a CSS `data:image/svg+xml` background and there is **no `<svg>` inside `.ss-voice`** |
| `test_model_picker_inside_ask_box` ×2 | Desktop + mobile: the model picker sits **inside** the ask box beside the mic (empty, typed and multi-line), never covers typed text, is gone from the row below, and picking a model updates its label |
| `test_pickers_clear_of_mic_with_other_fonts` ×4 | Desktop + mobile with Streamlit's default "Source Sans" at a 16px and an 18px base (what Community Cloud shows when the theme does not load; mic and send grow with rem): the depth and model pickers still sit beside the mic without touching it (empty, typed, multi-line) and never cover typed text. Picker offsets in `glass_theme.py` are in rem for this reason |
| `test_top_bar_below_a_solid_header` ×5 | Streamlit's header painted solid, both as locally (empty, page padded 1rem) and as on Community Cloud (a toolbar button, page padded 4.75rem by Streamlit), desktop dark/light and mobile: the status pill, bell, help and Share start below the header, at most 24 px under it (no double gap), and are the topmost element at their centre. Never pin page content into the header's area (`position: fixed; top: 0`) |
| `test_no_search_button_assistant_toggles` | No Search pill; verified Search is the default (depth picker shown in the box); Assistant is an on/off pill (on: Assistant placeholder, no depth picker; click again: back to Search) |
| `test_depth_picker_inside_ask_box` ×2 | Desktop + mobile: search depth ("Quick ⌄") sits **inside** the ask box just left of the model picker, level with it (empty and multi-line), never covers typed text, is gone from the row below; its arrow opens Quick / Pro Search / Deep Research; the pick survives turning Assistant on and off |
| `test_assistant_tools_arrow_inside_pill` | The tools arrow sits inside the Assistant pill (one box, nothing opens to the side); its dropdown opens below, compact like the model menu, with a checkbox per tool; ticking a tool turns Assistant on; choices survive reruns |
| `test_theme_switch_without_rerun_restyles_everything` | Switching dark → light → dark while the page is open (no rerun, so `st.context.theme` lags): sidebar, heading, Assistant pill and logo all follow the theme the browser shows, text stays readable, the page does not move |
| `test_ask_bar_in_a_session` | Seeded saved session (no LLM call): the pinned ask bar has the same in-box depth + model pickers and Assistant arrow, and no selectbox in the row |
| `test_answer_tier_badges` | Seeded Search session with one answer per tier (no LLM call): **Verified grounded** / **Web Search** / **General AI** badges (+ "Not in your documents", "Web search unavailable") and a Knowledge Base only miss (**Not in your Knowledge Base**, never Verified / Web / General AI), General AI answers and the miss show 0 sources, no "insufficient evidence" text |
| `test_image_studio_renders` | Page title, no exception, no sideways scroll |
| `test_usage_shows_fallbacks_kpi_and_routing_column` | Signed-in account: `Model fallbacks` KPI = 1, Activity log has the `Fallbacks` and `Model routing` columns and the seeded routing note |

**Responsive layout (`tests/e2e/test_responsive.py`, 26 tests):**

Breakpoints (all in `RESPONSIVE_CSS`, `ui/glass_theme.py`): below **640 px** `st.columns` stack; below **768 px**
Streamlit's own sidebar drawer; **768-1023 px** the theme's tablet drawer (`.ss-drawer-toggle` in the header's corner
+ `.ss-drawer-scrim`, state in `body[data-ss-drawer]`, added by the page script, which also closes it after a page
link, a session or a settings-menu link, on Escape and on a tap on the scrim); below **1024 px** touch targets
≥ 40 px and the home quick row wraps (the Assistant pill on its own row, then a 2 x 2 grid of the four links); **1024-1279 px** Streamlit's 5rem wide-mode side padding is trimmed to
2rem; from **1600 px** the content is capped at 1500 px and centred.

| Test | Checks |
|---|---|
| `test_every_page_fits` ×14 | 360, 390, 768, 1024, 1366, 1440 and 1920 px, dark and light; sign-in plus every page a signed-in user can open (Ask, VaaniSetu, Image Studio, ResumeGrill, AI Interviewer, Automations, Artifacts, Plugins, Teammates, Library, Profile, Usage, Knowledge base, Observability) and each top-level tab: no sideways page scroll, nothing off the screen, touch targets ≥ 40 px below 1024 px (inline links in a sentence excepted), no text under 11 px (the ResumeGrill paper preview excepted); sidebar locked open from 1024 px, a closed drawer with a ≥ 40 px toggle below that **closes itself** after every link (Profile is opened from the settings menu); home top bar on one row just under the header and not covered; Ask pickers inside the box beside the mic (empty, typed, multi-line); quick row (5 items) one aligned row from 1024 px; below, the Assistant pill fills the first row and the four links form a 2 x 2 grid of equal 40 px pills; KPI cards two to a row on phones, ≥ 3 on laptops; content ≤ 1500 px and centred on wide monitors |
| `test_phone_pages_fit` ×2 | 360×800 dark and 390×844 light, on sign-in, Ask, VaaniSetu hub, Live Translator (setup and live), Image Studio and Usage: no sideways page scroll, no element off the screen (own scroll areas such as tab strips and tables allowed), every touch target ≥ 40 px (chart/table toolbars, "?" help icons and a selectbox's inner chevron excepted). Also: full-width sign-in card; one-row home top bar; pickers beside the mic; compact one-row mode cards (≤ 90 px); stacked full-width translator pickers; Rocket Orb on screen; Usage KPIs in two columns; the drawer toggle is ≥ 40 px and the drawer **closes itself** after every page link |
| `test_phone_drawer_closes_after_picking_a_session` | Opening "More" keeps the drawer open; opening a saved session from it closes it and leaves the page uncovered |
| `test_tablet_drawer` ×2 | 820 dark, 768 light: the page is full width, the theme's toggle (not Streamlit's) with `aria-expanded` / `aria-label`; opens with a scrim that catches taps beside it; closes on Escape, on a scrim tap, after a session, a page link and the settings menu's Profile link; "More" keeps it open; at 1024 px the sidebar is locked open again, no toggle |
| `test_top_bar_clear_of_header_on_tablets_and_wide` ×4 | 768 / 820 / 1920, empty and Community Cloud header, both themes: the top bar starts 0-24 px under the header and is not covered; on tablets the drawer toggle sits inside the header |
| `test_pickers_clear_of_mic_on_tablets` ×3 | 820 with Geist 14 px and Source Sans 16 / 18 px: depth and model pickers beside the 40 px mic and send, never over typed text, `assert_fits` |

**Smart auto-scroll (`tests/e2e/test_autoscroll.py`, 7 tests; questions answered by the offline fake):**

| Test | Checks |
|---|---|
| `test_new_chat_turn_scrolls_into_view` ×4 | 1366×768 dark, 1440×900 light, 820×1180 dark, 390×844 light: opening a long saved session does not scroll; a new question is brought just under the header (or the page is at its end) and clear of the ask bar; a short Q&A that fits shows question and whole answer above the ask bar; no sideways scroll |
| `test_unrelated_reruns_do_not_scroll_back` | After a new turn, the user scrolls up; toggling Assistant off/on, the model menu and a live theme switch (same turn count) leave the scroll position alone |
| `test_vaanisetu_new_turn_scrolls_into_view` ×2 | Laptop + phone, Guest, English voice chat, two typed turns: each question is shown at the top of the transcript box (lower only when the box can't scroll further), the box is on screen under the header, no sideways scroll |

How it works: the script remembers the turn ids already seen in `sessionStorage`, so only a turn it has never
seen scrolls (a `ssnew_` turn at once; another unseen latest turn only once the page is quiet and its
conversation's older turns were seen). Reruns, menus, the theme, the sidebar and opening a session never scroll.
While an answer is written it keeps the question framed (smooth first move, instant small corrections; reduced
motion respected) until the run ends (`data-stale` elements gone) and the page is quiet; any wheel, touch, click or
scroll key stops it. The VaaniSetu transcript boxes use `autoscroll=False` (Streamlit's stick-to-bottom pulled
new questions out of view); the script shows their latest messages when a box first appears.

**Home quick row (`tests/e2e/test_home_row.py`, 9 tests):**

| Test | Checks |
|---|---|
| `test_home_row_one_line_on_laptops` ×5 | 1024 dark, 1366 dark, 1440 light, 1366 light, 1920 light: Assistant, VaaniSetu, Image Studio, ResumeGrill, AI Interviewer in that order on one aligned row, links the same height (and as tall as the Assistant pill in dark), even 0-16 px gaps, nothing clipped, no overlap with the ask box, the model picker still inside the box; ResumeGrill and AI Interviewer have exactly Image Studio's computed style at rest and on hover; the ResumeGrill link opens `/resume_grill` (at 1920: AI Interviewer opens `/ai_interviewer`) |
| `test_home_row_wraps_on_tablets_and_phones` ×3 | 820 dark, 390 light, 360 dark: every item 40-48 px tall, no overlaps, reading order kept, the Assistant's tools arrow beside its switch; the Assistant pill fills the first row, then a 2 x 2 grid of equal link columns (light mode: each link a white pill like the Assistant's) and `assert_fits`; the AI Interviewer link opens `/ai_interviewer` |
| `test_sidebar_lists_ai_interviewer_below_resume_grill` | The sidebar link sits directly below ResumeGrill and opens `/ai_interviewer` |

The hover checks first move the mouse away and wait until no help tooltip is shown: on the wrapped grid the previous
link's tooltip can still cover the next pill.

**AI Interviewer (`tests/e2e/test_ai_interviewer.py`, 11 tests, as a Guest; questions, scores and the report come from
the offline fake, which scores an answer by length: 35+ words 8.6 (up), 10+ words 6.0 (hold), shorter 3.0 (down)):**

| Test | Checks |
|---|---|
| `test_full_interview_flow` | Start disabled until a resume and a role are given; camera off by default with the privacy note; TXT upload; Quick (5 Qs); the HUD (Warm-up, "Difficulty: Level 1/5", "Question 1 / 5", "Camera: off"), End disabled before the first answer; the question shows no name or email; Skip and Repeat shown; three typed answers move the ladder L1 → L2 → L3 → L2 (HUD and the question's level agree); End Interview & Evaluate drops the unanswered question; the large "XX / 100%" score, "3 questions", trail L1 → L2 → L3, weights total 100 %, 5 bars with the camera off (33.3 %), "Not recorded", section scores, delivery snapshot, exactly 3 strengths and 3 improvements, one expander per answered turn; PDF (`%PDF`) and Markdown downloads (score, a 100.0 % total row, Q3, no name); Practice weak section again starts a new 5-question interview |
| `test_custom_counts_per_section` ×2 | 1366 dark, 390 light: Custom counts per section (Focus hidden, default total 12), nothing ticked → "Total: 0 questions", five "0 questions" badges, Start disabled with the hint; Skills 1 · Projects 2 · HR 1 → "Total: 4 questions — Skills 1 · Projects 2 · HR 1"; + then - on a stepper changes the total with 0 layout shift and the panel unmoved (step 4 and Start are one `st.fragment`: a full page run flips the layout wide → centered, which made the page jump on laptops), `fits`; exactly 4 turns in that order (each question names its section), HUD section / overall / level progress ("Projects (2/2)", "Overall 3/4", "Level 2/5"), the last answer opens the 100% scorecard by itself (4 questions, trail L1 → L2 → L2 → L3, only the 3 asked sections, no 5th turn), `fits`; Practice weak section again starts a 5-question round |
| `test_ai_interviewer_fits` ×8 | 390, 768, 1366, 1920 in light and dark: setup, live (after one answer that holds the level) and report fit (`assert_fits` below 1024 px; no sideways scroll and nothing off screen above), report cards stacked on phones and side by side of equal height from 640 px; screenshots of each stage into the temp folder |

**Quota governor (`tests/e2e/test_quota.py`, 7 tests; the pool's mode pinned per session with `?e2e_pool=`):**

| Test | Checks |
|---|---|
| `test_admin_pill_and_pool_meter` ×2 | 1366 and 390, the seeded admin: the Usage page's Daily Pool Status card (GREEN badge, % used, requests, heavy jobs, cache hits saved, active users, reset time; still exactly 6 KPI cards, no admin list shown), the "Admin · Unlimited" pill under the name in the sidebar (drawer on phones), `assert_fits` on the phone |
| `test_guest_sees_no_admin_pill_or_meter` | Guest in GREEN: no pill, no notice, no meter |
| `test_red_reserve_notice_refusal_and_byok` ×2 | 1366 and 390, Guest in RED: the reserve notice on Ask (reset time in UTC and IST, cached answers still work, a collapsed "Use my own free API key"); a new question is refused politely and not added; a wrong key gets a hint and the field is emptied; a (fake) own key turns the notice off and the question is answered; the key is never in the page; Plugins shows it masked (`Groq ••••WXYZ`) and "Clear my key" removes it |
| `test_red_reserve_on_ai_interviewer_setup` | Guest in RED: the reserve notice and BYOK panel on the AI Interviewer setup |
| `test_amber_note_and_answers_still_work` | Guest in AMBER: the "Saving the shared free quota" note, and questions are still answered |

**Email accounts and Forgot password (`tests/e2e/test_auth_otp.py`, 5 tests; codes read from the run's temp outbox,
no real email):**

| Test | Checks |
|---|---|
| `test_create_sign_out_sign_in_and_stay_signed_in` ×2 | 1366 dark, 390 light: Guest entry still shown; Create account has exactly Full name / Email ID / Password (eye button, no username, no confirm field), `fits`; creating signs in and sets the `ss_session` cookie (Lax, an expiry, no email or password in it); a reload stays signed in; Sign out deletes the cookie and a reload stays signed out; the same email again shows the exact duplicate message; Sign in has exactly Email ID / Password with **Forgot password?** between the password field and Sign in (≥ 40 px on the phone); a wrong password names Forgot password?; the email in other case signs in; a reload stays signed in |
| `test_forgot_password_code_signs_in_and_sets_a_new_password` ×2 | 1366 light, 390 dark: Forgot password? carries the typed email; Guest stays visible; Send verification code shows the anti-enumeration message, Verify / Resend / Back to Sign in, never the code; Resend inside 60 s says "Please wait"; a wrong code says "4 attempts left"; the right one signs in (cookie) and shows "Create a new password?" (no Guest button), `fits`; Save new password, Continue, Sign out: the old password fails, the new one works |
| `test_forgot_password_skip_keeps_the_user_signed_in` | 390 light: Skip enters the app, a reload stays signed in, the old password still works |

**Live Translator Custom source (`tests/e2e/test_translator.py`, 2 tests, as a Guest; replies from the offline fake):**

| Test | Checks |
|---|---|
| `test_custom_source_language` ×2 | 1366 dark, 390 light: "Speak in" offers "Custom · any language" first, then every fixed language; "AI replies in" never offers Custom; with Custom picked Swap is disabled, the Custom note shows, Start stays disabled until a reply language is picked, the orb hint reads "Speak any language, hear English."; live: badge "Any language → English", the live Swap disabled, a typed Spanish line shows "You · Any language" and gets a Translate only reply; Change languages keeps Custom; Translate & answer works with it; `fits` on setup and live (the "Or type" box hides Streamlit's 10.5px "Press Enter to submit form" hint: `.st-key-tr_typed`) |

**Knowledge base (`tests/e2e/test_knowledge_base.py`, 7 tests):**

| Test | Checks |
|---|---|
| `test_add_then_delete_a_document` ×2 | 1366 and 390, the seeded admin: upload and index a throwaway PDF into **My Personal Knowledge Base** (row with its pages / chunks, not "Shared"; document count and the personal "N documents" badge +1; the file in the account's own temp folder `USER_PDF_DIR/<id>/`, never the shared one); a Delete button on every personal row (≥ 40 px on the phone, `assert_fits`); the shared section, labelled "Shared" with a Delete button for the admin (never used); the confirmation ("can't be undone", no "Every user loses"); after it the toast "Deleted <file> (N chunks removed).", the row gone, both counts back at once, the file deleted, no error, no sideways scroll |
| `test_personal_documents_stay_private` ×2 | 1366 and 390: the admin uploads a private PDF; the seeded member then sees "0 documents", "No personal documents yet", no row, name or chunk-explorer cell of it, a Documents count equal to the shared rows, the shared rows "Shared (read-only)" with disabled Delete buttons and no confirmation popover (`assert_fits`); the member uploads a PDF **with the same name** (two separate files on disk), deletes it, and the admin's copy is untouched; the admin still sees and deletes theirs |
| `test_guest_sees_the_list_read_only` | 390, Guest: "Sign in to create your personal Knowledge Base", no personal count, only the shared rows ("Shared (read-only)"), a disabled Delete on every row, no confirmation popover, no uploader, no guest folder on disk, `assert_fits` |
| `test_knowledge_base_only_never_falls_back` ×2 | 1366 and 390: Assistant ⌄ with only Knowledge base ticked, "What is today's weather in Delhi?" runs the real pipeline (retrieval + 2 rewrites on the sample PDFs, offline fake) and ends in "I could not find this information in your Knowledge Base." with **Not in your Knowledge Base**, no General AI / Web Search / Verified badge, Sources · 0 |

**ResumeGrill (`tests/e2e/test_resume_grill.py`, 23 tests, as a Guest; grill and chat answered by the offline fake,
which waits 0.4 s per grill batch on the E2E server so the live progress can be seen):**

| Test | Checks |
|---|---|
| `test_resume_grill_page_fits` ×6 | 1366 and 390 wide, dark and light, plus 820 dark and 1920 light: the 3 tabs, 10 gallery cards with thumbnails, the labelled dummy preview before any data, the sample profile; the preview is N separate white sheets with dark text, each exactly one page tall for its width, none blank (N = the PDF's page count, shown by the fit estimate and the page bar). Laptop: editor and preview side by side (editor 40-50 % of the width), no sideways scroll. Below 992 px (phone, tablet): the Edit / Live Preview switch shows one side at a time, `assert_fits` on the gallery, the editor, the live preview and a two-column template (kept side by side as a scaled page) |
| `test_gallery_grid_adapts` ×5 | 360, 768, 1024, 1366, 1920: the gallery is an auto-fit grid of equal cards (1, 2, 2, 3, 4 columns), the Preview buttons line up across each row, the category pills wrap inside their strip (every pill whole, 40 px below 1024 px, nothing scrolls), the dummy sheet is exactly 210 x 297 and on screen |
| `test_gallery_filters_search_and_dummy_preview` ×2 | 1366 and 390: "All 50" shows 50 unique cards, each category pill 10; live search ("fresher", no match message, clear); Preview on new templates shows each instantly with dummy data while the form stays empty; live accent; "My resume" placeholder; the dummy never overwrites the user's form; downloads only for the user's own resume; full-size zoom is 794 px (210 mm) wide |
| `test_live_editor_text_sections_design_and_downloads` | 1366: inline text edit shows in the preview, a renamed heading, "+ Add Custom Section", ↑ / ↓ reorder, hide / show, delete with Undo, the Burgundy accent, the Georgia font (Gelasio in the PDF), the body-size slider, switches to other templates that keep every edit, US Letter (PDF 612 x 792 pt with Gelasio embedded, DOCX 215.9 x 279.4 mm in Georgia), back to A4, Compact 1-Page Fit, zoom 100 % = 794 px, Reset Style, AI bullet polish (offline fake); the form survives Content → Design → Content |
| `test_live_editor_on_a_phone` | 390 dark: section rows (move, hide, more) as full-size touch targets, the Design tab, US Letter, the Live Preview side (sheet in Letter proportions, hidden section gone, downloads), `assert_fits` on each |
| `test_page_controls_add_remove_and_new_page_break` | 1366: the sample is 1 A4 sheet by default ("auto", Remove Page disabled), the page bar sits above the split editor; after a text edit, + Add Page gives 2 sheets ("set to 2", estimate, a 2-page PDF with the edit, a Word file with exactly one page break), then 3; - Remove Page goes back to 2 then 1 with every section (same order), every word and the edit kept, and no overflow notice; "Start on a new page" on Projects makes it head sheet 2 (count back to "auto"), Remove Page drops that break |
| `test_page_controls_on_a_phone` | 390 dark: the page bar on the Edit side (count on its own line, Remove / Add side by side, equal width, 40 px), Add Page, `assert_fits`; the Live Preview side shows the same bar and 2 sheets; Remove Page goes back to 1 sheet and the typed title is still there |
| `test_grill_sections_progress_filters_more_and_practice` | Scanned (empty) PDF gives a clear error; a resume PDF with no internships: recommended 15-25 per section, Experience "0 questions, nothing is invented" (checkbox disabled); untick Technical and set Skills 10 / HR 6 (total and button follow); live progress "Generating Section (n/target)..."; filter counts exact incl. "Experience (0)"; Projects filter; "+10" adds 10 new Projects questions with zero repeats; search; Hard filter; Hide answers / Reveal answer; Prep Kit PDF and Markdown (grouped by section) |
| `test_grill_txt_upload_on_phone` | 390x844: TXT upload, `assert_fits` on the section picker (number steppers 40 px), recommended grill with progress, first 30 cards then "Show more", `assert_fits` on the results |
| `test_grill_this_resume_hands_over_the_built_resume` | A hidden section is left out; "Grill This Resume →" switches to the Grill tab with the built resume (no upload), the hidden section is not offered, Experience count equals its recommendation; the form survives a trip to another page |
| `test_grill_assistant_chat_and_prep_kit` ×3 | 1366, 390 and 820: after a 5-question grill, the chat header counts the questions, 4 quick chips; a chip reply quotes the resume ("Python"); "Make Q2's answer shorter" sends Q2's full answer; a Hindi message gets Devanagari, a Hinglish one gets Hinglish; "Quiz me" gives one mock question, the answer gets "Score: 6/10"; Save Reply to Prep Kit puts the reply in the Markdown and the PDF kit; Clear Chat empties the chat but keeps saved replies; `assert_fits` on the phone and the tablet |

Every test also fails on any **JS console error or uncaught page error**.

**Writing new checks:**
- Target stable hooks. Use `st.container(key=...)` / widget keys, which render as `.st-key-<key>`, and
  Streamlit test ids (`[data-testid='stSidebar']`). Don't target `st-emotion-cache-*` classes; they change
  with every release.
- Navigate with the sidebar links (`go_to(page, "<url_path>")`). A fresh `page.goto()` starts a new session; it is
  signed out unless the browser still holds the `ss_session` "stay signed in" cookie of an email/password sign-in
  (`open_sign_in()` drops that cookie first, so switching accounts acts like another browser).
- Some widgets render twice in the DOM, so use `.filter(visible=True)`.
- `st.dataframe` is a canvas. Assert on its hidden accessible table with `[role='columnheader']` /
  `[role='gridcell']` (`get_by_role` skips hidden elements).
- To check "no scrollbar", test elements whose `overflow-x` is `auto`/`scroll`. Elements with
  `overflow-x: visible` (like the resize-handle hint) never show one.
- Theme-specific CSS goes into the dark or light set in `ui/glass_theme.py`. `inject()` switches between them in
  the browser via `<html data-ss-theme>`. Never pick CSS, colours or images from `st.context.theme.type`: it can
  be stale on a session's first run and right after a theme change (no rerun happens), which once left dark
  styles on a light page. Check both themes, and a live switch between them (`page.emulate_media`).
- Responsive rules that are the same in both themes go into `RESPONSIVE_CSS` in `ui/glass_theme.py` (added
  after each theme's rules, so it wins); page-specific ones (the ResumeGrill gallery and editor) stay in the page.
  The theme's rules are nested inside `html[data-ss-theme=...]`, so a state attribute must live on `body` (or
  deeper), never on `html`. Below 1024 px the sidebar is a drawer: `go_to()` opens it and checks that it closed
  itself (`drawer_go_to()`); `open_drawer()` / `drawer_toggle()` pick Streamlit's toggle below 768 px and the
  theme's from 768 to 1023 px. Add new pages to `PAGES` in `test_responsive.py` so the width matrix covers them.
- Keep `st.chat_input` inside a keyed container in the page flow (as Ask, the Grill Assistant and the AI
  Interviewer do), never at the top level of a page: a page-level chat input is docked, and Streamlit then wraps the
  page in `stAppScrollToBottomContainer` instead of `stMain`, so every theme rule scoped to `stMain` (40 px touch
  targets, the 1500 px cap, the sideways-overflow guard) and the smart auto-scroll stop applying.
- `layout_problems` ignores the clipped part of an `st.progress` fill (it is a full-width bar slid left inside a
  track with `overflow: hidden`).
- `settle()` waits until no element is `data-stale="true"` (a run in progress). The "Running..." status widget
  never appears with `toolbarMode = "minimal"`, so don't wait on it alone.
- Add a test with every new page or flow you build, and update the table above.
- If a test fails, fix the app, not the assertion. Loosen a check only when the browser shows it was wrong,
  and say why in a comment.

## 7. Handling free-tier limits

- 429 / token limit / quota / 503 / timeout → `get_llm()` moves to the next model in the task's chain (section 3a). With only `GROQ_API_KEY` most chains have a single model, so set `GOOGLE_API_KEY` for real resilience.
- Benchmarks make 300–400 calls: use `--limit`, `--sleep`, or `--skip-ragas`.
- App-side protection: answer cache (`ANSWER_CACHE_TTL`, `src/cache/`) and per-user rate limits (`RATE_LIMIT_*`). Cached answers cost 0 tokens — keep cache keys including question, mode, model, instructions, filter and index fingerprint.
- **Smart Dynamic Pool Quota Governor** (`src/quota_governor.py`). Every costly call goes through
  `ui.enforce_rate_limit(heavy=...)` (`heavy=True` for a ResumeGrill grill / "+10 more" and the first question of an
  AI interview). Order: Admin · Unlimited returns at once (still counted in the pool), then the per-minute limits,
  then `quota_governor.admit()`. Pool used = max(request units / `QUOTA_DAILY_REQUESTS`, tokens / `QUOTA_DAILY_TOKENS`),
  request units = requests + heavy x (`QUOTA_HEAVY_WEIGHT` - 1).

  | Mode | Pool used | Members / guests / heavy a day (defaults) | Effect |
  |---|---|---|---|
  | GREEN | < `QUOTA_AMBER_AT` (50 %) | 60 / 20 / 10 | every model |
  | AMBER | 50 % to < `QUOTA_RED_AT` (80 %) | 25 / 8 / 3 | `conserve`: answers on the light chain; a note on Ask |
  | RED | >= 80 % | 0 / 0 / 0 | reserve for admins; cached answers still served; notice with the reset time (00:00 UTC = 05:30 IST) and the BYOK panel |

  Admin · Unlimited = `accounts.unlimited_quota()`: with `ADMIN_EMAILS`, an admin whose SSO email is listed
  (case-insensitive, Gmail dots / +tags ignored: `on_admin_list`; a local account's typed email never counts); without
  the list, any admin (the first account). `admin_emails()` also finds `ADMIN_EMAILS` pasted under a `[section]` of
  the secrets by mistake. `admin_reason(user)` says in plain words why an account is not admin (only its own email).
  BYOK users skip the governor (not counted, not refused) but keep the per-minute limits. A refusal raises
  `ui.QuotaLimited` (a `RateLimited`), shown with `quota_view.handle_refusal()`. Counters name their UTC day, expire an
  hour after it, and store users only as `user_hash()`. Tokens and cache hits are added up in memory and written with
  the next admission (at most two Redis round trips per question). `QUOTA_DAILY_REQUESTS=0` turns it off;
  `QUOTA_FORCE_MODE` pins a mode. The E2E server pins a mode per session with `?e2e_pool=green|amber|red` (honoured
  only while `src/e2e_fake.py` is on).
- Image Studio: HF credits run out → Pollinations backup (`IMAGE_BACKUP=off` disables it).

## 8. Git and deploy

- Ship via the local `satyasetu-deploy` branch → push to `origin satyasetu-hf-spaces`. Never push the local `satyasetu-hf-spaces` branch directly.
- Never commit `.env`, `.streamlit/secrets.toml`, `qdrant_db/`, `library/` or any API key.
- Deploy targets: Hugging Face Spaces (front matter in `README.md`, `app_file: ui/app.py`), Streamlit Community Cloud, Docker (`docker compose up --build`).
