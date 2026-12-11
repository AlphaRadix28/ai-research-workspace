# AI Research Workspace

Personal AI-powered research notebook supporting large document ingestion (up to 1 GB per session via direct-to-R2 multipart uploads), hybrid MongoDB Atlas Search (`$vectorSearch` + `$search` with Reciprocal Rank Fusion), live web/academic/repo discovery, citation-grounded streaming Q&A, and Studio artifacts (Reports, Data Tables, Timelines).

---

## Architecture

```mermaid
flowchart LR
    U["Browser (React + Vite SPA)"] -->|HTTPS :443| C["Caddy Reverse Proxy"]
    U -.->|"Presigned Multipart PUT (≤ 1 GB)"| R2["Cloudflare R2"]
    C -->|Static SPA /srv| U
    C -->|"handle_path /api/* (SSE flush_interval -1)"| API["FastAPI API (:8000)"]
    API <--> DB["MongoDB Atlas (Docs + Vector & Text Indexes)"]
    W["Async Ingestion Worker"] <--> DB
    W <--> R2
    API -->|Fallback Chain| LLM["Gemini / NVIDIA NIM / Groq"]
```

---

## Stack Overview

- **Backend:** FastAPI (`backend/app`), Pydantic v2, MongoDB (`pymongo`), `fastembed` (`BAAI/bge-small-en-v1.5`, 384-dim CPU embeddings + `Xenova/ms-marco-MiniLM-L-6-v2` reranker), Tesseract OCR, `faster-whisper`, direct Cloudflare R2 S3 presigning (`boto3`).
- **Frontend:** React + TypeScript + Vite (`frontend/src`) with Studio suite (`Mind Map`, `Reports`, `Flashcards`, `Quiz`, `Data Table` + Recharts), exports (`.md`, `.csv`, `.bib`, print PDF), and offline Demo Mode (`?demo=1`).
- **Production Proxy:** Caddy 2 (`Caddyfile`, `frontend/Dockerfile.prod`, `docker-compose.prod.yml`) with automatic Let's Encrypt TLS, security headers, SPA fallback, and unbuffered SSE proxying under `/api/*`.
- **CI / CD:** [CI workflow](.github/workflows/ci.yml) (pytest, TypeScript/Vite build, Compose check) + [VPS Deploy workflow](.github/workflows/deploy.yml) after CI succeeds on `main`.

---

## Local Development

### 1. Environment Configuration

```bash
cp .env.example .env
```

See [docs/setup-checklist.md](docs/setup-checklist.md) for provisioning Cloudflare R2 (including `ExposeHeaders: ["ETag"]` CORS), MongoDB Atlas, and API keys (`GEMINI_API_KEY`, `NVIDIA_API_KEY`, optional `GROQ_API_KEY`, `TAVILY_API_KEY`).

### 2. Run Locally (Python + Vite)

**Backend API:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
uvicorn app.main:app --app-dir backend --reload --host 0.0.0.0 --port 8000
```

**Worker (separate terminal, from Phase 2+):**
```bash
source .venv/bin/activate
PYTHONPATH=backend python -m app.worker
```

**Frontend:**
```bash
npm ci --prefix frontend
npm run dev --prefix frontend
```

Open `http://localhost:5173`.

### 3. Run Locally with Docker Compose

```bash
docker compose up --build
```

### 4. Verify Tests & Frontend Build

```bash
.venv/bin/pytest -v backend/tests
npm run build --prefix frontend
```

---

## Production Deployment & Operations

- **VPS Deployment & Hardening:** [docs/vps-deploy.md](docs/vps-deploy.md)
- **CI/CD Pipeline Notes:** [docs/ci-cd.md](docs/ci-cd.md)
- **Full Implementation & Phase Audit Review (Phases 1–13):** [docs/implementation-review.md](docs/implementation-review.md)
- **Backups:** [scripts/backup.sh](scripts/backup.sh) creates gzipped `mongodump` archives with retention pruning and optional off-site upload to Cloudflare R2 (`BACKUP_UPLOAD_TO_R2=1`).
