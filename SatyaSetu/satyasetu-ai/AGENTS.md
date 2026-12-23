# AGENTS.md — SatyaSetu AI

Instructions for AI coding agents (Claude Code, Codex, Cursor, Copilot, Gemini CLI, …) working in this repo.
Read this before changing anything. It tells you **which free models the app uses, which agent does what,
and how to decide on your own** when you add or change an agent.

---

## 1. What this project is

SatyaSetu AI is a self-correcting multi-agent RAG app over enterprise PDFs (Streamlit UI + FastAPI).
A LangGraph pipeline routes each question, runs hybrid retrieval, grades the evidence, rewrites failed queries,
falls back to web search and checks every answer for hallucinations before showing it.

**Hard rule: everything must stay free.** Only free-tier APIs and open-source models. The only required
secret is `GROQ_API_KEY`. Every other key is optional and must have a free fallback.

### Commands

```bash
pip install -r requirements.txt
cp .env.example .env                      # paste GROQ_API_KEY
python scripts/generate_sample_data.py    # sample PDFs + eval dataset
python -m src.ingestion.indexer           # build Qdrant + BM25 index (--reset to rebuild)
streamlit run ui/app.py                   # UI  -> http://localhost:8501
uvicorn api.main:app --port 8000          # API -> /health, /ingest, /ask
python -m src.graph "your question"       # run the pipeline once, prints JSON with the trace
python -m src.evaluation.benchmark --limit 5   # quick RAGAS check (use --skip-ragas to save quota)
```

Embedded Qdrant (`./qdrant_db`) allows **one process at a time**: stop Streamlit before running the API,
the indexer or the benchmark.

### Key files

| File | What it holds |
|---|---|
| `src/config.py` | Settings, **LLM factory `get_llm()`**, provider fallback, model catalog, embedder / reranker / Qdrant singletons |
| `src/graph.py` | The compiled LangGraph `StateGraph` (the agent wiring) |
| `src/agents/nodes.py` | Every agent node + the `decide_*` routing functions |
| `src/agents/prompts.py` | All agent system/user prompts |
| `src/agents/state.py` | `AgentState` and `initial_state()` |
| `src/retrieval/hybrid_retriever.py` | Dense + BM25 + RRF + cross-encoder |
| `src/tools/image_gen.py` | Image Studio (FLUX on Hugging Face, Pollinations backup, prompt enhancer) |
| `ui/chat_engine.py` | Assistant chat, plugins, attachments, Whisper transcription |
| `ui/voice_engine.py` | Voice mode personas, edge-tts voices, voice panels |
| `ui/scheduler.py` | Automations (scheduled prompts) |
| `src/evaluation/benchmark.py` | RAGAS benchmark (Naive vs Hybrid vs SatyaSetu) |

---

## 2. Free model registry (what is in use today)

All defaults live in `src/config.py` → `get_settings()` and can be overridden in `.env`.

| Role | Model (default) | Provider (free tier) | Env var | Why this model |
|---|---|---|---|---|
| **Main writer / verifier** | `openai/gpt-oss-120b` | Groq | `GROQ_MODEL` | Strongest free reasoning; used where answer quality matters |
| **Helper agents** (router, grader, planner, …) | `openai/gpt-oss-20b` | Groq | `FAST_MODEL` | Fast, cheap, higher quota; good enough for JSON decisions |
| **Automatic fallback** | `gemini-3.5-flash-lite` | Google AI Studio | `GEMINI_MODEL`, `GOOGLE_API_KEY` | Generous free quota; kicks in on Groq errors / 429s |
| **Primary provider switch** | `groq` | – | `LLM_PROVIDER` (`groq`\|`gemini`) | The other provider becomes the fallback |
| **RAGAS judge** | `openai/gpt-oss-20b` | Groq | `EVAL_LLM_MODEL` | Many calls per benchmark → needs the high-quota model |
| **Embeddings** | `BAAI/bge-small-en-v1.5` | Local (sentence-transformers, CPU) | `EMBEDDING_MODEL` | Small, fast, free, good retrieval quality |
| **Reranker** | `cross-encoder/ms-marco-MiniLM-L-6-v2` | Local (CPU) | `RERANKER_MODEL` | Cheap precision boost on top-12 → top-4 |
| **Speech-to-text** | `whisper-large-v3`, then `whisper-large-v3-turbo` | Groq | – (`ui/chat_engine.py: WHISPER_MODELS`) | Best free multilingual STT (Hindi, Bengali, Marathi, …) |
| **Text-to-speech** | Microsoft Edge neural voices (`hi-IN-SwaraNeural`, `en-IN-NeerjaNeural`, …) | `edge-tts` (no key) | – (`ui/voice_engine.py`) | Free, natural Indian voices |
| **Image (fast)** | `black-forest-labs/FLUX.1-schnell` | Hugging Face Inference Providers | `IMAGE_MODEL`, `HF_TOKEN` | 4 steps, very low credit use |
| **Image (detailed)** | `black-forest-labs/FLUX.1-dev` | Hugging Face | – | Better detail, slower, more credits |
| **Image backup** | `pollinations/flux` | Pollinations.ai (no key needed) | `IMAGE_BACKUP`, `POLLINATIONS_API_KEY` | Used when HF has no token / credits |
| **Web search** | DuckDuckGo (text + news), Google News fallback, arXiv | – (no key) | – | Free web evidence for the `web_search` / `web_augment` agents |

### User-pickable chat models (`src/config.py: MODEL_CATALOG`)

| id | Provider | Best for |
|---|---|---|
| `openai/gpt-oss-120b` | Groq | Strongest reasoning, final answers, deep research |
| `openai/gpt-oss-20b` | Groq | Light and fast; helper agents, short replies |
| `qwen/qwen3.8-27b` | Groq | Multilingual (Hindi/Bengali/Marathi/Bhojpuri/Maithili) and code |
| `gemini-3.5-flash` | Google | Long context (big attachments, long threads) |
| `gemini-3.5-flash-lite` | Google | Fast, generous free quota, safe default fallback |

`available_models()` hides Groq models that the account cannot use right now (live list cached 1 hour).
**Never hard-code a model id inside a node.** Add it to `MODEL_CATALOG` / settings and go through `get_llm()`.

> Note: `README.md` says the RAGAS judge default is `llama-3.1-8b-instant`, but `src/config.py` and
> `.env.example` use `openai/gpt-oss-20b`. The code is the source of truth; fix the README when you touch it.

---

## 3. The agents in the RAG pipeline (`src/graph.py`)

```
START ─┬─ (thread has history) -> contextualize ─┐
       └─────────────────────────────────────────┴─> router
router ─┬─ vectorstore, quick       -> retrieve
        ├─ vectorstore, pro / deep  -> plan -> retrieve
        ├─ web_search               -> web_search -> generate
        └─ direct_answer            -> direct_answer -> END
retrieve -> grade_documents ─┬─ >=1 relevant, quick/pro -> generate
                             ├─ >=1 relevant, deep      -> web_augment -> generate
                             ├─ 0 & retry < 2           -> rewrite_query -> retrieve
                             └─ 0 & retry >= 2          -> web_search -> generate
generate -> hallucination_check ─┬─ grounded                 -> related -> END
                                 ├─ hallucinated & retry < 2 -> generate (strict)
                                 └─ otherwise                -> fallback -> related -> END
```

| Node | Function (`src/agents/nodes.py`) | Job | Model tier |
|---|---|---|---|
| `contextualize` | `contextualize` | Turns a follow-up into a standalone question using thread history | **fast** |
| `router` | `route_question` | Picks `vectorstore` / `web_search` / `direct_answer` | **fast** |
| `plan` | `plan_research` | Splits Pro (2-3) / Deep (3-5) questions into sub-queries | **fast** |
| `retrieve` | `retrieve` | Hybrid search: Qdrant dense + BM25 → RRF (top 12) → cross-encoder (top 4) | no LLM |
| `grade_documents` | `grade_documents` | One batch call grading all passages for relevance | **fast** |
| `rewrite_query` | `rewrite_query` | Rewrites the query when nothing relevant was found (max `MAX_RETRIES`=2) | **fast** |
| `web_search` | `web_search` | DuckDuckGo evidence when the KB can't answer | no LLM |
| `web_augment` | `web_augment` | Adds trusted web sources in Deep mode | no LLM |
| `generate` | `generate` | Writes the answer with numbered `[n]` citations | **main** |
| `hallucination_check` | `check_hallucination` | Groundedness + answer relevance check | **main** |
| `related` | `suggest_related` | Three follow-up questions | **fast** |
| `fallback` | `fallback` | Safe "insufficient verified evidence" answer | no LLM |
| `direct_answer` | `direct_answer` | Greetings / general questions without retrieval | **fast** |

`fast=True` in `call_llm_json(...)` / `get_llm(fast=True)` = `FAST_MODEL`, unless the user picked a model.
Everything else uses `GROQ_MODEL` (or the picked model). Both fall back to Gemini automatically.

## 4. The other AI agents in the app

| Agent | Where | Models |
|---|---|---|
| **Assistant** (streaming chat, Web + Knowledge-base plugins, attachments) | `ui/chat_engine.py`, `ui/app_pages/assistant.py` | Picked model or default via `get_llm()`; Whisper for voice input |
| **Teammates** (custom assistants with own instructions/model) | `ui/app_pages/teammates.py` | Model saved per teammate |
| **Automations** (scheduled prompts) | `ui/scheduler.py` | Runs `run_query` or `chat_engine.reply` with the automation/teammate model |
| **Voice personas** (4 per language) | `ui/voice_engine.py` | Female: `gemini-3.5-flash-lite` (warm) · Male: `openai/gpt-oss-120b` (precise) · Female: `qwen/qwen3.8-27b` (quick) · Male: `openai/gpt-oss-20b` (practical). `gpt-oss-20b` is swapped to `qwen/qwen3.8-27b` for languages other than English/Hindi |
| **Voice panel** (Interview / Debate / Teacher-student) | `ui/voice_engine.py` | Same personas, two edge-tts speakers |
| **Image prompt enhancer** | `src/tools/image_gen.py: enhance_prompt` | Project LLM (Groq/Gemini) |
| **Image generator** | `src/tools/image_gen.py: generate_image` | FLUX.1-schnell → FLUX.1-dev → Pollinations |
| **RAGAS judge** | `src/evaluation/benchmark.py` | `EVAL_LLM_MODEL` (Gemini if `LLM_PROVIDER=gemini`) |

---

## 5. How to choose a model (decide on your own)

Use this table when you add a node, a feature or change a default. Pick the **cheapest model that is good enough**:
free-tier quota is the real bottleneck of this project.

| Task type | Use | Reason |
|---|---|---|
| JSON decision, classification, routing, grading, short rewrite, suggestions | `get_llm(fast=True)` → `gpt-oss-20b` | Many calls per question; keep them cheap |
| Final user-facing answer, citations, verification, reports | `get_llm()` → `gpt-oss-120b` | Quality and faithfulness matter most |
| Indian languages other than English/Hindi, or code-heavy replies | `qwen/qwen3.8-27b` | Best free multilingual/code model in the catalog |
| Very long input (large attachment, long thread) | `gemini-3.5-flash` | Long context window |
| Bulk / batch jobs (benchmarks, backfills, many automations) | `gpt-oss-20b` or `gemini-3.5-flash-lite` | Highest free quota |
| Embeddings / reranking | keep local `bge-small` + `MiniLM` cross-encoder | Zero API cost; changing the embedder needs `python -m src.ingestion.indexer --reset` |
| Speech in / out | Groq Whisper / edge-tts | Already free and multilingual |
| Images | FLUX.1-schnell first | Lowest credits; dev only when user asks for detail |

**Rules for every LLM call**

1. Always go through `src/config.py: get_llm()` (or `call_llm_json` in nodes). It handles the provider
   order, Gemini fallback, retries (3), timeouts (60 s), the user's model choice (`use_model`) and token metering
   (`usage_meter`). Do not create `ChatGroq` / `ChatGoogleGenerativeAI` yourself.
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
3. Pick the tier with section 5 (`fast=True` unless it writes the final answer).
4. Update the diagram in `src/graph.py` docstring, the README mermaid chart and the tables in this file.
5. Verify:
   - `python -m src.graph "How many days of paid annual leave do full-time employees get?"` → grounded answer with citations and a sensible `trace`.
   - A web question and a greeting, to hit `web_search` and `direct_answer`.
   - `python -m src.evaluation.benchmark --limit 5 --skip-ragas` (add RAGAS only when needed; it uses quota).
   - `streamlit run ui/app.py` and check the Steps tab shows the new node.
6. Report honestly: if a free-tier 429 stopped a check, say so instead of claiming it passed.

## 7. Handling free-tier limits

- 429 / rate limit → `get_llm()` already falls back to the other provider; make sure `GOOGLE_API_KEY` is set for real resilience.
- Benchmarks make 300–400 calls: use `--limit`, `--sleep`, or `--skip-ragas`.
- App-side protection: answer cache (`ANSWER_CACHE_TTL`, `src/cache/`) and per-user rate limits (`RATE_LIMIT_*`). Cached answers cost 0 tokens — keep cache keys including question, mode, model, instructions, filter and index fingerprint.
- Image Studio: HF credits run out → Pollinations backup (`IMAGE_BACKUP=off` disables it).

## 8. Git and deploy

- Ship via the local `satyasetu-deploy` branch → push to `origin satyasetu-hf-spaces`. Never push the local `satyasetu-hf-spaces` branch directly.
- Never commit `.env`, `.streamlit/secrets.toml`, `qdrant_db/`, `library/` or any API key.
- Deploy targets: Hugging Face Spaces (front matter in `README.md`, `app_file: ui/app.py`), Streamlit Community Cloud, Docker (`docker compose up --build`).
