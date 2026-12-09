# CI / CD Pipeline Overview

## Continuous Integration (Active Now)
[ci.yml](../.github/workflows/ci.yml) runs automatically on every `push` and `pull_request` to `main`:

1. **Backend Tests (`Python 3.12`):** Installs `backend/requirements.txt` and runs `pytest -v backend/tests` (no live Atlas, R2, or API keys required).
2. **Frontend Typecheck & Build (`Node 22`):** Runs `npm ci --prefix frontend` and `npm run build --prefix frontend` (`tsc -b && vite build`).
3. **Docker Compose Validation:** Runs `docker compose config -q` against `docker-compose.yml`.

---

## Continuous Deployment (Wired in Phase 12)
Once the VPS (Ubuntu ≥ 4 vCPU, 8 GB RAM, 40 GB SSD) and domain DNS are ready in **Phase 12**:

1. **Always-On Runtime:** `docker-compose.prod.yml` runs `api`, `worker`, and `caddy` (automatic Let's Encrypt HTTPS + HSTS serving the built React bundle and proxying `/api` / SSE streams).
2. **Auto-Deploy Job:** A `deploy` job in GitHub Actions (conditioned on `needs: [backend, frontend, compose]` and `github.ref == 'refs/heads/main'`) SSHs into the VPS using GitHub Repository Secrets (`VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY`) and runs:
   ```bash
   git pull origin main && docker compose -f docker-compose.prod.yml up -d --build
   ```
3. **Zero-Cost Early Frontend Preview (Optional Before Phase 12):** Connect this GitHub repository to **Vercel Hobby** (`Root Directory: frontend`, `VITE_API_BASE_URL` pointing to your API URL) to get an auto-deployed preview link on every push.
