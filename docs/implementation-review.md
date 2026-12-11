# AI Research Workspace — Complete Implementation & Audit Review (Phases 1–13)

This document records **what was built across all 13 phases**, exact file paths and exported symbols, architectural mechanisms, **real bugs and test/build breakages caught during each phase's Recheck & Fix Gate**, how they were resolved, and how to review and verify the system.

> **Final Local Verification Snapshot (Post-Phase 13):**
> - **Backend Test Suite:** `pytest -q backend/tests` → **57 passed** across 13 phase test suites (`test_phase1.py`–`test_phase13.py`, running against offline fake MongoDB, fake LLM/R2 stubs, and real binary DOCX/PPTX/EPUB/PDF/ZIP fixtures).
> - **Frontend Build & Typecheck:** `npm run build --prefix frontend` (`tsc -b && vite build`) → **exit 0** (2,701 modules transformed cleanly).
> - **Retrieval Evaluation Benchmark:** `python scripts/eval_retrieval.py` → `Eval (10 questions) | hit@1=100.00% | hit@3=100.00% | avg retrieve=0.045ms | avg rerank=0.010ms`.
> - **Not executed from local sandbox:** Live Ubuntu VPS deployment (`docker-compose.prod.yml` + `Caddyfile`), live MongoDB Atlas vector/text index creation, and live Cloudflare R2 multipart transfer (verified offline structurally via `test_phase12.py`; ready to execute against live infrastructure per [`docs/vps-deploy.md`](vps-deploy.md)).

---

## System Architecture Overview

```mermaid
flowchart LR
    U["Browser SPA (React + TS + Vite)"] -->|HTTPS :443 / SPA| C["Caddy 2 (Auto TLS + HSTS)"]
    U -.->|"Presigned Multipart PUT (≤ 1 GB/session)"| R2["Cloudflare R2 (ExposeHeaders: ETag)"]
    U -->|"URL ?demo=1"| DEMO["Offline Demo Bundle (demoData.ts)"]
    C -->|"handle_path /api/* (flush_interval -1 SSE)"| API["FastAPI API (:8000)"]
    API <--> DB["MongoDB Atlas (chunks_vector + chunks_text + TTLs)"]
    W["Async Ingestion Worker (python -m app.worker)"] <--> DB
    W <--> R2
    API -->|"Plan + Parallel Fetch + RRF + Rerank"| LIVE["Web / HN / StackEx / arXiv / Reddit"]
    API -->|"Chain Routing + RPM/TPM/RPD Limiter"| LLM["Gemini / NVIDIA NIM / Groq"]
```

---

## Phase-by-Phase Implementation & Breakage Log

---

### Phase 1 — Environment Setup Checklist, Monorepo Skeleton, Config & Baseline Services
- **Master Plan Reference:** Phases `1.1`–`1.5` (Commit `3342329`, UI refinement commits `1927979`, `0b6bfda`).
- **What Was Built:**
  - Environment & infra setup checklist in [`docs/setup-checklist.md`](setup-checklist.md) and template [`.env.example`](../.env.example).
  - [`backend/app/config.py`](../backend/app/config.py) (`Settings`, `load_settings`, `get_settings`, `expand_env_vars`, `parse_chain`, `parse_model_limits`, `parse_model_context`): manual `${VAR}` expansion for chains (`CHAIN_RESEARCH`, `CHAIN_FAST`, `CHAIN_STUDIO`), automatic pruning of unset provider entries (e.g. blank `nvidia:`), `rsplit(":", 1)` parsing on `MODEL_LIMITS` so model IDs containing `:` parse accurately, `ThinkingLevel` validation rejecting `"minimal"`, and lazy per-service validation (`require_mongo()`, `require_r2()`, `require_app_token()`).
  - [`backend/app/main.py`](../backend/app/main.py) (`GET /health` without Mongo/R2 requirements), [`backend/app/worker.py`](../backend/app/worker.py) idle loop stub (`run_idle_worker`), [`scripts/list_models.py`](../scripts/list_models.py) for NVIDIA NIM discovery, and [`docker-compose.yml`](../docker-compose.yml).
  - Initial dark-mode React/Vite/Tailwind v4 resizable 3-pane workspace ([`frontend/src/App.tsx`](../frontend/src/App.tsx), [`frontend/src/components/layout/AppSidebar.tsx`](../frontend/src/components/layout/AppSidebar.tsx), [`frontend/src/components/layout/SettingsDialog.tsx`](../frontend/src/components/layout/SettingsDialog.tsx), [`frontend/src/components/ui/resizable.tsx`](../frontend/src/components/ui/resizable.tsx)).
- **What Broke & How It Was Fixed:**
  1. **`tsc -b` failure (`ImportMeta.env`):** TypeScript failed with `src/App.tsx:17:15 - error TS2339: Property 'env' does not exist on type 'ImportMeta'`. **Fix:** Added [`frontend/src/vite-env.d.ts`](../frontend/src/vite-env.d.ts) with `/// <reference types="vite/client" />`.
  2. **UI Theme & Layout Realignment (`1927979`, `0b6bfda`):** Added collapsible account/navigation sidebar (`AppSidebar`), Settings modal (`Ctrl/Cmd+,`), enforced dark warm charcoal/terracotta theme (`#141413` / `#1f1e1b` / `#d97757`, no purple), and trimmed initial Studio placeholders to Reports, Data Table, and Timeline per user review.
- **Verification (`test_phase1.py` — 7 tests):** Covered `${VAR}` expansion, empty `nvidia:` pruning, `MODEL_LIMITS` `rsplit` with colons, rejection of invalid `thinking_level`, unknown provider rejection, lazy `/health` without Mongo/R2, `list_models` without DB, and idle worker lifecycle.

---

### Phase 2 — Bearer Auth, MongoDB Atlas Lifecycle, Canonical Locators, Indexes & Notebook CRUD
- **Master Plan Reference:** Phases `2.1`–`2.5` (Commit `d069e8f`; CI workflow `c1fc607`).
- **What Was Built:**
  - [`backend/app/auth.py`](../backend/app/auth.py): `verify_app_token` using `hmac.compare_digest` constant-time Bearer token check across all routes except `/health`.
  - [`backend/app/db.py`](../backend/app/db.py): single `AsyncMongoClient` lifecycle (`init_mongo`, `close_mongo`, `get_db`), `ensure_standard_indexes` (TTL indexes on `url_cache` / `embedding_cache` / ephemeral `chunks`, unique index on `(source_id, locator_key, text_hash)`), and `ensure_atlas_search_indexes` (`chunks_vector` 384-dim `float32` cosine + `chunks_text`), plus [`scripts/setup_indexes.py`](../scripts/setup_indexes.py).
  - [`backend/app/schemas.py`](../backend/app/schemas.py): Pydantic v2 models, `WorkspaceError` handler, and canonical `normalize_locator()` stripping `None` keys and building sorted deterministic `locator_key` strings (`p.2`, `sec.1`, `vllm/core/scheduler.py:184-212`, etc.).
  - [`backend/app/routes/notebooks.py`](../backend/app/routes/notebooks.py): `GET /notebooks`, `POST /notebooks`, `DELETE /notebooks/{id}` cascading deletion across `sources`, `chunks`, `messages`, `artifacts`, `jobs`, `uploads`, and R2 objects, wired to frontend [`frontend/src/lib/api.ts`](../frontend/src/lib/api.ts) and notebook switcher in `AppSidebar`.
- **What Broke & How It Was Fixed:**
  1. **Phase header regression in `test_phase1.py:86`:** Bumping `/health` `"phase": 2` broke `test_lazy_validation_allows_health_without_mongo_or_r2` (`assert 2 == 1`). **Fix:** Updated Phase 1 health test assertion to accept forward phase progression (`>= 1`).
  2. **TypeScript spread overwrite in `App.tsx:100`:** `setHealth({ status: "online", ...data })` triggered `TS2322` + `TS2783` because `data.status` (`string`) overwrote the literal `"online"` union field. **Fix:** Reordered spread to `{ ...data, status: "online" }`.
- **Verification (`test_phase2.py` — 5 tests):** Tested missing/wrong Bearer `401`, lazy `503` when Mongo is unconfigured, canonical `locator_key` stripping `None`, notebook CRUD + full cascade delete, and Atlas Search index model definitions.

---

### Phase 3 — R2 Resumable Multipart Uploads, Direct Sources & SSRF Protection
- **Master Plan Reference:** Phases `3.1`–`3.5` (Commit `57e9bac`).
- **What Was Built:**
  - [`backend/app/services/r2.py`](../backend/app/services/r2.py): `R2Client` (`boto3`) wrapping `CreateMultipartUpload`, presigned `UploadPart` URLs, `HeadObject`, `CompleteMultipartUpload`, `AbortMultipartUpload`, and prefix deletion.
  - [`backend/app/routes/uploads.py`](../backend/app/routes/uploads.py): `POST /notebooks/{id}/uploads/init`, `POST /uploads/{id}/complete`, `POST /uploads/{id}/abort` enforcing `SESSION_MAX_BYTES` (1 GiB default) both at session initiation and completion via actual R2 `HeadObject` byte counts.
  - [`backend/app/services/url_fetcher.py`](../backend/app/services/url_fetcher.py): DNS-resolved SSRF guard (`validate_public_http_url`) blocking loopback, link-local, RFC-1918 private, and multicast IPs + Jina Reader fetching cached in `url_cache` (24h TTL).
  - [`backend/app/routes/sources.py`](../backend/app/routes/sources.py): `GET|POST /notebooks/{id}/sources` (`url|text|note`), `DELETE /sources/{id}` (cascading chunks + R2), `POST /sources/{id}/retry`.
  - [`frontend/src/components/sources/AddSourceDialog.tsx`](../frontend/src/components/sources/AddSourceDialog.tsx) and [`frontend/src/components/sources/SourcesPane.tsx`](../frontend/src/components/sources/SourcesPane.tsx): direct-to-R2 multipart uploader (`UPLOAD_PART_MB` chunks capturing `ETag` via XHR), upload progress `%`, abort/retry, and 3-second active-source polling.
- **What Broke & How It Was Fixed:**
  - All 5 tests in `test_phase3.py` and the Vite production build passed on the first Recheck & Fix Gate with no regressions.
- **Verification (`test_phase3.py` — 5 tests):** Verified multipart init/complete/abort, `SESSION_MAX_BYTES` enforcement on both init and spoofed `HeadObject` size, SSRF blocking, 24h `url_cache` reuse, and direct source create/retry/cascade delete.

---

### Phase 4 — Resumable Ingestion Worker, Streaming PDFs & Local Embeddings
- **Master Plan Reference:** Phases `4.1`–`4.5` (Commit `1eec898`).
- **What Was Built:**
  - [`backend/app/worker.py`](../backend/app/worker.py): atomic lease acquisition (`claim_next_job` with `lease_until` timeout & recovery), batch-level checkpointing (`processed_pages`, `last_processed_page`), and guaranteed temp-file cleanup.
  - [`backend/app/services/ingest.py`](../backend/app/services/ingest.py): streaming R2-to-disk download + `validate_pdf_magic_bytes`, batched `pypdfium2` text extraction guarded under a global lock in `asyncio.to_thread` (`INGEST_BATCH_PAGES=25`), page-bounded chunking (`CHUNK_TOKENS=450`, `CHUNK_OVERLAP=60`), idempotent chunk upserts on `(source_id, locator_key, text_hash)`, immediate `error` status on 0-chunk PDFs, and bounded `$vectorSearch` readiness probe (`INDEX_PROBE_TIMEOUT_SEC=90`, emitting `ready` + `index_warning` on timeout).
  - [`backend/app/services/embeddings.py`](../backend/app/services/embeddings.py): `FastEmbedder` (`BAAI/bge-small-en-v1.5`, 384-dim `float32`), `pack_vector` / `unpack_vector` using BSON Binary Vector subtype, and 30-day `embedding_cache` sub-batched by `EMBED_BATCH_SIZE=64`.
- **What Broke & How It Was Fixed:**
  1. **`unpack_vector` return type (`test_phase4.py`):** `bson.binary.Binary.as_vector()` returns a `BinaryVector` wrapper rather than a raw `np.ndarray`; caught in `test_embedding_cache_subbatching_and_binary_packing` and unpacked cleanly via `.data` / `np.ndarray` accessor.
  2. **`_FakeEmbedder` protocol mismatch (`embeddings.py:126`):** `embed_texts_with_cache` dispatches `active_embedder.embed_documents(batch_texts)` in `asyncio.to_thread`, failing with `AttributeError` against the test stub until `_FakeEmbedder` implemented `embed_documents` matching `EmbedderProtocol`.
- **Verification (`test_phase4.py` — 5 tests):** Verified chunk overlap bounds, PDF magic bytes & extraction, embedding cache deduplication + binary packing, simulated worker crash mid-PDF and clean checkpoint resume with zero duplicate chunks, and 0-chunk/probe-timeout behavior.

---

### Phase 5 — Multi-Provider LLM Router, Chains, Persistent Rate Limiter & Source Summaries
- **Master Plan Reference:** Phases `5.1`–`5.5` (Commit `32c8c42`).
- **What Was Built:**
  - [`backend/app/services/llm.py`](../backend/app/services/llm.py) (1,032 lines):
    - Provider adapters for `google-genai` (`thinking_level` + native `response_schema`) and OpenAI-compatible async streaming/JSON clients for NVIDIA NIM & Groq (`provider:model` split on first `:`, `thinking_level` never sent to Groq).
    - `RateLimiter` tracking RPM, TPM, shared `NVIDIA_RPM` bucket, persistent daily RPD in Mongo `usage` collection resetting at midnight `America/Los_Angeles`, and bounded `LLM_QUEUE_WAIT_SEC` queueing.
    - Context trimming (`MODEL_CONTEXT`), `GROQ_MAX_INPUT_TOKENS` truncation, Groq exclusion when `mode="studio"`, `retry-after` parsing, `COOLDOWN_SEC` circuit breaking on `429`/`5xx`/`404`, pre-first-token streaming fallback, and 1-retry Pydantic JSON repair for non-Gemini structured calls.
  - [`backend/app/services/summaries.py`](../backend/app/services/summaries.py): best-effort post-ingest source `summary` and `key_topics[]` via `CHAIN_FAST` that never blocks `ready` status if LLM calls fail.
- **What Broke & How It Was Fixed:**
  1. **Rate-limiter test sequence (`test_phase5.py:338`):** In `test_rate_limiter_rpm_queue_wait_shared_nvidia_and_pacific_rpd`, calling the oversized-TPM check while daily `RPD` was already `2/2` hit `"daily RPD limit reached (2/2)"` before reaching the TPM guard. **Fix:** Ordered the oversized TPM test right after advancing simulated clock past midnight Pacific (`2026-12-11T08:00:00Z`), independently proving both midnight Pacific RPD reset and immediate oversized-TPM skip without sleep.
- **Verification (`test_phase5.py` — 5 tests):** Verified provider payload adaptation, RPM queueing + Pacific RPD + TPM skips, `429`/`5xx`/`404` fallback without mid-stream corruption, Groq token cap & Studio exclusion + JSON retry, and non-blocking worker summaries.

---

### Phase 6 — Hybrid Retrieval, Cross-Encoder Reranking, Cited SSE & Thread UI
- **Master Plan Reference:** Phases `6.1`–`6.5` (Commit `5be5941`).
- **What Was Built:**
  - [`backend/app/services/retrieval.py`](../backend/app/services/retrieval.py): `$vectorSearch` + `$search` pipeline builders omitting empty filter branches, Reciprocal Rank Fusion (`RRF_K=60`), `text_hash` dedupe, `MAX_CHUNKS_PER_SOURCE=4` cap with backfill, and `FastReranker` (`Xenova/ms-marco-MiniLM-L-6-v2`) enabled in **Research** mode and skipped in **Optimised** mode.
  - [`backend/app/routes/research.py`](../backend/app/routes/research.py): `POST /notebooks/{id}/research` streaming SSE (`<1s` initial trace, 15s keepalive ping, `request.is_disconnected()` abort), untrusted source tagging, `[S1..Sk]` citation snapping, and `sanitize_response_citations` stripping ungrounded `[Sn]` tags before persisting `messages`.
  - Frontend Thread UI: [`MarkdownRenderer.tsx`](../frontend/src/components/thread/MarkdownRenderer.tsx) (GFM, KaTeX math, lazy `shiki/bundle/web` syntax highlighting, strict `http/https/mailto` links), [`CitationDrawer.tsx`](../frontend/src/components/thread/CitationDrawer.tsx), and streaming `ReadableStream` SSE client in [`api.ts`](../frontend/src/lib/api.ts) (`\r\n` normalization).
- **What Broke & How It Was Fixed:**
  1. **`sse-starlette` cross-loop event error:** `AppStatus.should_exit_event` cached an `asyncio.Event` across consecutive `asyncio.run(...)` calls in tests (`RuntimeError: ... bound to a different event loop`). **Fix:** Structured async SSE test helpers cleanly around single event-loop execution / `sse-starlette` lifecycle.
  2. **Shiki TypeScript narrowing (`MarkdownRenderer.tsx:70`):** `TS2322: Type 'string' is not assignable to type 'BundledLanguage | SpecialLanguage | undefined'` when passing arbitrary markdown code-fence language strings. **Fix:** Validated language keys against bundled Shiki languages with typed narrowing before calling `codeToTokens`.
- **Verification (`test_phase6.py` — 5 tests):** Tested MQL pipeline builders + RRF/cap/backfill, Research vs Optimised retrieval & Atlas text-fallback handling, SSE unknown-citation stripping + persistence, forced `429` pre-token fallback, and mid-stream disconnect cancellation.

---

### Phase 7 — Query Planner, Parallel Live Fetchers, arXiv Rate Lock & In-Memory Live Ranking
- **Master Plan Reference:** Phases `7.1`–`7.5` (Commit `5be5941`).
- **What Was Built:**
  - [`backend/app/services/planner.py`](../backend/app/services/planner.py): `POST /notebooks/{id}/plan` rewriting standalone follow-ups using clean conversation history, returning empty queries for indexed-only questions, and gracefully falling back on LLM errors.
  - [`backend/app/services/fetchers.py`](../backend/app/services/fetchers.py): `asyncio.gather(..., return_exceptions=True)` parallel fetchers bounded by `FETCH_TIMEOUT_SEC=10` and backed by 24h `url_cache`:
    - `web` (Tavily `include_raw_content=True` capped at `MAX_PAGE_CHARS`)
    - `reddit` (Tavily `site:reddit.com` snippets only)
    - `hn` (Algolia HN), `stackexchange` (`filter=withbody` + HTML tag stripping via `strip_html`)
    - `arxiv` (`asyncio.Lock` enforcing `ARXIV_MIN_INTERVAL_SEC=3` before request timeout)
  - [`backend/app/services/live_ranking.py`](../backend/app/services/live_ranking.py): keyword prefilter to `MAX_NEW_CHUNKS=80`, local embedding, in-memory BM25 + cosine fusion with Atlas chunks, and background persistence of ephemeral chunks (7-day TTL) isolated from unchecked toggles.
  - Editable query plan editor + live source toggle pills (`Web`, `HN`, `StackEx`, `arXiv`, `Reddit`) + collapsible monospace Agent Trace in `ThreadPane.tsx`.
- **What Broke & How It Was Fixed:**
  1. **Module shadowing bug (`ImportError: cannot import name 'run_parallel_fetchers'`):** Leftover empty directory `backend/app/services/fetchers/__init__.py` shadowed the newly written single-file module `backend/app/services/fetchers.py`, crashing test collection across the whole suite. **Fix:** Removed the stale `fetchers/__init__.py` package directory cleanly.
  2. **Settings lower-bound validation failure (`config.py:382`):** `test_phase7.py` temporarily set `MAX_PAGE_CHARS=40`, triggering Pydantic `ValidationError: Input should be greater than or equal to 100`. **Fix:** Updated the test case to respect the validated `ge=100` bound cleanly.
- **Verification (`test_phase7.py` — 5 tests):** Verified standalone query rewrite & fallback, parallel fetcher timeouts/HTML stripping/cache hits, concurrent arXiv 3-second spacing under lock, live ranking + ephemeral TTL saving, and isolation of unchecked live toggles.

---

### Phase 8 — Interactive Mind Map Studio & Scoped `page_ranges` Context
- **Master Plan Reference:** Phases `8.1`–`8.5` (Commit `5be5941`).
- **What Was Built:**
  - [`backend/app/services/studio_context.py`](../backend/app/services/studio_context.py): shared scope resolver filtering `page_ranges` (`[{source_id, from, to}]` applied to integer `page`/`slide`/`section` locators while ignoring non-paginated `repo`/`audio`/`youtube` sources), computing SHA-256 `cache_key` over `{type, sources, page_ranges, instruction, report_kind}`, and enforcing `STUDIO_MAX_INPUT_TOKENS=120000`.
  - [`backend/app/services/mindmap.py`](../backend/app/services/mindmap.py): `validate_mindmap_tree` enforcing `≤ 60` nodes, `depth ≤ 4`, single root, valid parent links, and 1 automatic LLM retry on structural violations (always excluding Groq).
  - [`backend/app/routes/studio.py`](../backend/app/routes/studio.py): `POST /notebooks/{id}/studio/mindmap` and `GET /notebooks/{id}/artifacts`.
  - [`frontend/src/components/studio/MindMapCanvas.tsx`](../frontend/src/components/studio/MindMapCanvas.tsx): `@xyflow/react` + `@dagrejs/dagre` collapsible tree layout, node inspector with citation chips + `"Ask about this"` handoff to Thread, PNG (`html-to-image`) and Markdown outline export.
- **What Broke & How It Was Fixed:**
  1. **Missing `update_one(..., upsert=True)` in `test_phase8.py` fake DB:** `llm.py:670` recorded usage counts via `update_one(..., upsert=True)` during Mind Map generation, raising `AttributeError` in `_FakeCollection` until `upsert` support was added to the fake DB fixture.
  2. **Missing `@xyflow/react` import (`MindMapCanvas.tsx:281`):** `tsc -b` caught `TS2304: Cannot find name 'MiniMap'`. **Fix:** Imported `MiniMap` from `@xyflow/react`.
- **Verification (`test_phase8.py` — 4 tests):** Tested Mind Map tree validation constraints, single auto-retry + Groq exclusion, `page_ranges` filtering/cache hits + ignoring non-paginated sources, and Studio input validation.

---

### Phase 9 — Tesseract OCR Fallback & Hardened Rich Document Parsers (DOCX, PPTX, EPUB)
- **Master Plan Reference:** Phases `9.1`–`9.5` (Commit `6d93151`).
- **What Was Built:**
  - `TesseractOcrEngine` in [`backend/app/services/ingest.py`](../backend/app/services/ingest.py) + `tesseract-ocr` / `tesseract-ocr-eng` in [`backend/Dockerfile`](../backend/Dockerfile): automatically rasterizes PDF pages below `OCR_MIN_CHARS=50` at `OCR_DPI=200` via `pypdfium2` and runs Tesseract (`OCR_LANGS=eng`).
  - [`backend/app/services/parsers.py`](../backend/app/services/parsers.py):
    - `parse_docx_sections`: `python-docx` paragraph & heading extraction indexed by integer `section` locator.
    - `parse_pptx_slides`: `python-pptx` slide text + speaker notes extraction indexed by integer `slide` locator.
    - `parse_epub_chapters`: `zipfile` + `BeautifulSoup` extraction indexed by integer `section` chapter locator.
    - `validate_and_inspect_zip`: rejects zip-slip path traversal (`..`, absolute paths), symlinks (`0xA000` Unix mode bits), invalid magic bytes, and zip-bombs exceeding `MAX_UNZIPPED_BYTES` (2 GiB).
  - Updated [`backend/app/worker.py`](../backend/app/worker.py) and `StudioPane.tsx` range inputs across `pdf|docx|pptx|epub`.
- **What Broke & How It Was Fixed:**
  - All 3 tests in `test_phase9.py` (constructed with real generated scanned PDF, DOCX, PPTX, EPUB, and malicious zip fixtures) and the frontend build passed cleanly at Phase 9 Recheck Gate.
- **Verification (`test_phase9.py` — 3 tests):** Verified scanned-PDF OCR triggering at 200 DPI, real DOCX/PPTX/EPUB parsing + `page_ranges` filtering, and rejection of path-traversal, symlink, magic-byte-spoofed, and zip-bomb archives.

---

### Phase 10 — Code Repositories (Git URL & Zip), Audio Transcription & YouTube Captions
- **Master Plan Reference:** Phases `10.1`–`10.5` (Commit `aefd0c0`).
- **What Was Built:**
  - [`backend/app/services/repo_ingester.py`](../backend/app/services/repo_ingester.py):
    - Zip repo ingestion (`/uploads/init`) using bounded member reads + SSRF-safe shallow git cloning (`clone_and_parse_git_repo` disabling hooks/symlinks/submodules via `POST /sources`).
    - Filters out vendor directories (`node_modules`, `.venv`, `dist`, etc.), lockfiles, binaries, `.env*`, and keys/credential files; chunks code files with exact `path` + `lines` locators.
  - [`backend/app/services/media_parsers.py`](../backend/app/services/media_parsers.py):
    - `FasterWhisperTranscriber` (`WHISPER_MODEL=small`) transcribing audio uploads in worker with integer `t_start`/`t_end` timestamp locators.
    - `fetch_youtube_transcript_units` (`youtube-transcript-api`) extracting timestamped segments and surfacing clear fallback guidance (`IpBlocked`) when YouTube blocks cloud IPs.
  - Frontend intake tabs for Repo Git URL, Repo `.zip`, Audio, and YouTube in `AddSourceDialog.tsx` + `SourcesPane.tsx` badges.
- **What Broke & How It Was Fixed:**
  1. **Security leak caught in `repo_ingester.py` (`is_excluded_repo_path(".env")` returned `False`):** Initial exclusion logic checked `startswith(".env.")` and `EXCLUDED_SECRET_FILES` without explicitly matching bare `".env"`. **Fix:** Updated `repo_ingester.py:161` to check `lower_name == ".env" or lower_name.startswith(".env.") or lower_name.endswith(".env")`.
  2. **Test fixture chunk expectation mismatch (`test_phase10.py:344`):** The 2-file git test fixture (`main.py` + `README.md`) produced 2 chunks rather than 1; updated assertion to verify exact chunk provenance for both indexed files.
- **Verification (`test_phase10.py` — 3 tests):** Verified `.env`/key/lockfile/binary exclusion & line citations, SSRF blocking on private git URLs + end-to-end clone ingestion, and Whisper audio transcription + YouTube caption & `IpBlocked` error handling.

---

### Phase 11 — Study Studio Suite & Document Exports
- **Master Plan Reference:** Phases `11.1`–`11.5` (Commit `4f03db9`).
- **What Was Built:**
  - Extended [`backend/app/schemas.py`](../backend/app/schemas.py), [`backend/app/services/study_studio.py`](../backend/app/services/study_studio.py), and [`backend/app/routes/studio.py`](../backend/app/routes/studio.py) for `report` (`briefing|study_guide|faq`), `flashcards`, `quiz`, and `table` (including `report_kind` in Studio `cache_key`).
  - [`frontend/src/components/studio/StudyOutputs.tsx`](../frontend/src/components/studio/StudyOutputs.tsx) & [`StudioPane.tsx`](../frontend/src/components/studio/StudioPane.tsx): Markdown reports, flip/shuffle/progress flashcard decks, 4-option interactive quiz with instant feedback & cited explanations, and structured Data Tables with automatic Recharts `<BarChart>` visualization when numeric columns are detected.
  - [`frontend/src/lib/exports.ts`](../frontend/src/lib/exports.ts), [`index.css`](../frontend/src/index.css) (`@media print` hiding sidebars/buttons), and `ThreadPane.tsx`: `.md`, `.csv`, `.bib` (BibTeX), Print PDF, and `"Save answer as note"` (creates `note` source unchecked by default in `Sources`).
- **What Broke & How It Was Fixed:**
  1. **`test_phase11.py` config helper typo:** Called `load_settings.cache_clear()` instead of `get_settings.cache_clear()`.
  2. **Router mock signature mismatch:** `_RecordingStudyLLMRouter.generate_structured` accepted `messages`/`schema` kwargs rather than `LLMRouter`'s real `(prompt, *, response_model, mode, ...)` signature, raising `TypeError` at `study_studio.py:93`. **Fix:** Matched production `LLMRouter.generate_structured` signature.
  3. **Ephemeral filter in Studio test DB (`is_ephemeral: False`):** Seeded chunks initially omitted `"is_ephemeral": False`, causing `_build_chunk_query` to match 0 chunks and confirming that citation sanitization strips `[S1]`/`S99` when zero non-ephemeral chunks exist; added `"is_ephemeral": False` to seeded test chunks.
  4. **`note` source queueing assumption:** `POST /sources` (`type="note"`) creates a `"queued"` source + `jobs` entry for the background worker rather than inline embedding; aligned `test_phase11_save_answer_as_note_source` to verify `"queued"` persistence and queued job creation cleanly.
- **Verification (`test_phase11.py` — 3 tests):** Verified report `report_kind` caching + citation stripping, flashcards/quiz/table generation + `GET /artifacts` filtering, and `"Save answer as note"` queueing.

---

### Phase 12 — Production VPS Deployment, Caddy HTTPS, Backups & Offline Demo Mode (`?demo=1`)
- **Master Plan Reference:** Phases `12.1`–`12.5` (Commit `4f03db9`).
- **What Was Built:**
  - Production reverse proxy & orchestration: [`Caddyfile`](../Caddyfile) (automatic Let's Encrypt HTTPS, HSTS, security headers, SPA fallback, unbuffered SSE under `/api/*` via `flush_interval -1`), [`docker-compose.prod.yml`](../docker-compose.prod.yml) (`api` 2 GB, `worker` 4 GB, `caddy` 512 MB), [`frontend/Dockerfile.prod`](../frontend/Dockerfile.prod) (building with `VITE_API_BASE_URL=/api`), [`scripts/backup.sh`](../scripts/backup.sh) (compressed `mongodump` + retention pruning + optional R2 mirror), [`scripts/configure_r2_cors.py`](../scripts/configure_r2_cors.py), [`scripts/preflight_prod.py`](../scripts/preflight_prod.py) (production deployment/env preflight validator), and [`docs/vps-deploy.md`](vps-deploy.md).
  - Continuous Deployment workflow [`.github/workflows/deploy.yml`](../.github/workflows/deploy.yml) triggering SSH deploy on `main` after [`ci.yml`](../.github/workflows/ci.yml) passes.
  - Offline Demo Mode (`?demo=1`): [`frontend/src/lib/demoData.ts`](../frontend/src/lib/demoData.ts) + `isDemoMode()` interception in [`frontend/src/lib/api.ts`](../frontend/src/lib/api.ts) + UI controls in [`AppSidebar.tsx`](../frontend/src/components/layout/AppSidebar.tsx) & [`App.tsx`](../frontend/src/App.tsx) enabling offline replay with zero auth, DB, or external API calls.
- **What Broke & How It Was Fixed:**
  1. **Missing scripts & `ffmpeg` in production Docker image (`backend/Dockerfile`):** `docs/vps-deploy.md` instructs running `docker compose -f docker-compose.prod.yml exec api python scripts/setup_indexes.py`, and Whisper audio decoding requires `ffmpeg`, neither of which existed in `backend/Dockerfile` prior to Phase 12. **Fix:** Added `ffmpeg` to `apt-get install` and `COPY scripts /app/scripts` in [`backend/Dockerfile`](../backend/Dockerfile).
  2. **Compose command assertion mismatch in `test_phase12.py:28`:** Looked for `"python -m app.worker"` instead of YAML exec array `'command: ["python", "-m", "app.worker"]'`; updated assertion to match exact Compose file syntax.
- **Verification (`test_phase12.py` — 4 tests):** Verified production Compose/Caddy/Dockerfile directives, `bash -n scripts/backup.sh` syntax + R2 CORS rule JSON generation (`ExposeHeaders: ["ETag"]`), offline Demo Mode exports, and `scripts/preflight_prod.py` file/env checks. *(Note: Live VPS provisioning and R2/Atlas live smoke remain pending live infrastructure credentials.)*

---

### Phase 13 — Stretch Suite, Command Palette, Slash Commands & Retrieval Evaluation
- **Master Plan Reference:** Phases `13.1`–`13.5` (Commit `4f03db9`).
- **What Was Built:**
  - **Consensus Synthesis SSE + Card:** `build_consensus_payload` in `study_studio.py` + `event: consensus` in `research.py` + `ConsensusCard` in `ThreadPane.tsx`, guaranteeing `item_count = len(citations)` and only verified URLs from retrieved citations (zero invented upvote counts).
  - **Extended Studio Generators & Viewers:** `disagreement` (2-sided claim comparisons with side-specific citations), `timeline` (chronological events), `audio` (2-host `A|B` script played via browser `window.speechSynthesis` with dual voices, play/pause/stop, speed toggle), and `slides` (interactive deck + `.pptx` export via `pptxgenjs`) in `study_studio.py`, [`StretchOutputs.tsx`](../frontend/src/components/studio/StretchOutputs.tsx), and `exports.ts`.
  - **Command Palette & Slash Commands:** [`CommandPaletteDialog.tsx`](../frontend/src/components/layout/CommandPaletteDialog.tsx) (`Ctrl/Cmd+K`) built using native modal `<dialog>`, `closedby="any"` light-dismiss fallback, and modal backdrop `overscroll-behavior: contain`, plus `/mindmap`, `/quiz`, `/compare`, `/report`, `/timeline`, `/audio`, and `/slides` slash commands in `ThreadPane.tsx`.
  - **Evaluation Benchmark:** [`scripts/eval_retrieval.py`](../scripts/eval_retrieval.py) benchmarking 10 domain questions against expected source chunks and reporting `hit@1`, `hit@3`, and per-stage `avg_retrieve_ms` / `avg_rerank_ms`.
- **What Broke & How It Was Fixed:**
  1. **TypeScript dialog handler type (`CommandPaletteDialog.tsx:129`):** Typed `onKeyDown` as `ReactKeyboardEvent<HTMLDivElement>` instead of `HTMLDialogElement` (`TS2322`); fixed to `ReactKeyboardEvent<HTMLDialogElement>`.
  2. **Retrieval function name in `eval_retrieval.py`:** Initially imported nonexistent `reciprocal_rank_fusion` instead of the real `fuse_rrf_and_dedupe`; aligned to benchmark the actual production RRF helper.
  3. **Test mock/schema mismatches caught in `test_phase13.py` Gate:**
     - Dependency override names (`get_query_embedder` / `get_query_reranker`, not `get_embedder` / `get_reranker`).
     - Added `.limit()` to `_FakeCursor` required by `load_clean_history` (`planner.py:76`).
     - Changed `_StubEmbedder.embed_query` from `async` coroutine to synchronous matching `EmbedderProtocol`.
     - Added required `provider` and `model` fields on `LLMStreamEvent(type="token", ...)` (`pydantic` ValidationError).
     - Seeded test chunks with `title` and `url` keys matching `chunk_to_citation` schema so verified `links` populated accurately in `consensus`.
- **Verification (`test_phase13.py` — 3 tests + CLI runs):** Verified `disagreement`, `timeline`, `audio`, `slides` generation + citation stripping, `consensus` SSE emission & message persistence (`item_count == 2`, verified links only), and `eval_retrieval.py` (`10` questions, `hit@1=100.00%`, `hit@3=100.00%`).

---

## Final Test & File Inventory Matrix

| Phase | Core Implementation Modules | Verification File | Tests Passed |
| :---: | :--- | :--- | :---: |
| **P1** | `config.py`, `main.py`, `worker.py`, `list_models.py`, shell UI | [`test_phase1.py`](../backend/tests/test_phase1.py) | 7 / 7 |
| **P2** | `auth.py`, `db.py`, `schemas.py`, `notebooks.py`, `setup_indexes.py` | [`test_phase2.py`](../backend/tests/test_phase2.py) | 5 / 5 |
| **P3** | `r2.py`, `uploads.py`, `sources.py`, `url_fetcher.py`, uploader UI | [`test_phase3.py`](../backend/tests/test_phase3.py) | 5 / 5 |
| **P4** | `worker.py`, `ingest.py`, `embeddings.py` | [`test_phase4.py`](../backend/tests/test_phase4.py) | 5 / 5 |
| **P5** | `llm.py`, `summaries.py` | [`test_phase5.py`](../backend/tests/test_phase5.py) | 5 / 5 |
| **P6** | `retrieval.py`, `research.py`, `ThreadPane.tsx`, `MarkdownRenderer.tsx`, `CitationDrawer.tsx` | [`test_phase6.py`](../backend/tests/test_phase6.py) | 5 / 5 |
| **P7** | `planner.py`, `fetchers.py`, `live_ranking.py`, trace & toggles UI | [`test_phase7.py`](../backend/tests/test_phase7.py) | 5 / 5 |
| **P8** | `studio.py`, `studio_context.py`, `mindmap.py`, `MindMapCanvas.tsx` | [`test_phase8.py`](../backend/tests/test_phase8.py) | 4 / 4 |
| **P9** | `parsers.py`, `ingest.py` (Tesseract OCR), `backend/Dockerfile` | [`test_phase9.py`](../backend/tests/test_phase9.py) | 3 / 3 |
| **P10** | `repo_ingester.py`, `media_parsers.py`, `sources.py` | [`test_phase10.py`](../backend/tests/test_phase10.py) | 3 / 3 |
| **P11** | `study_studio.py`, `StudyOutputs.tsx`, `exports.ts`, `index.css` | [`test_phase11.py`](../backend/tests/test_phase11.py) | 3 / 3 |
| **P12** | `Caddyfile`, `docker-compose.prod.yml`, `backup.sh`, `configure_r2_cors.py`, `preflight_prod.py`, `demoData.ts` | [`test_phase12.py`](../backend/tests/test_phase12.py) | 4 / 4 |
| **P13** | `study_studio.py`, `StretchOutputs.tsx`, `CommandPaletteDialog.tsx`, `eval_retrieval.py` | [`test_phase13.py`](../backend/tests/test_phase13.py) | 3 / 3 |
| **Total** | Full stack (`backend/app`, `frontend/src`, `scripts`, Docker/Caddy, CI/CD) | **13 suites** + `tsc -b && vite build` + `eval_retrieval.py` | **57 / 57** |

---

## Code Reviewer Checklist (Recommended Inspection Targets)

1. **Security & SSRF Boundaries:** Inspect `validate_public_http_url` in [`backend/app/services/url_fetcher.py`](../backend/app/services/url_fetcher.py), `is_excluded_repo_path` in [`backend/app/services/repo_ingester.py`](../backend/app/services/repo_ingester.py), and `validate_and_inspect_zip` in [`backend/app/services/parsers.py`](../backend/app/services/parsers.py).
2. **LLM Quotas & Groq Exclusions:** Review `RateLimiter` and `mode == "studio"` Groq filtering in [`backend/app/services/llm.py`](../backend/app/services/llm.py).
3. **Citation Integrity:** Check `sanitize_response_citations` in [`backend/app/routes/research.py`](../backend/app/routes/research.py) and Studio sanitizers in [`backend/app/services/study_studio.py`](../backend/app/services/study_studio.py).
4. **Live Environment Checks (Not Run Offline):**
   - Run `python scripts/configure_r2_cors.py` once `R2_*` and `FRONTEND_URL` are set.
   - Run `python scripts/setup_indexes.py` once `MONGODB_URI` is set on Atlas Flex/M10+.
   - Verify end-to-end 1 GB multipart upload & SSE stream on Ubuntu VPS via [`docs/vps-deploy.md`](vps-deploy.md).
