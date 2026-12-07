# Phase 1 — Infrastructure & Account Setup Checklist

Complete these steps before moving past Phase 1 (Mongo/R2 are **not** required for `GET /health` or `scripts/list_models.py` in Phase 1).

## 1. Ubuntu VPS (Phase 12 Production Target)
- Minimum spec: **≥ 4 vCPU, 8 GB RAM, 40 GB SSD**, Ubuntu 24.04 LTS.
- Install Docker Engine + Docker Compose plugin.
- Open firewall ports `80` and `443` (for Caddy automatic HTTPS in Phase 12) and keep `8000` bound to localhost/Docker network.

## 2. Cloudflare R2 (Private Bucket + CORS)
- Create a **private** R2 bucket (e.g., `research-workspace-uploads`).
- Create an R2 API Token with **Object Read & Write** scoped to that bucket; save:
  - `R2_ENDPOINT=https://<account_id>.r2.cloudflarestorage.com`
  - `R2_BUCKET=<bucket_name>`
  - `R2_ACCESS_KEY_ID=...`
  - `R2_SECRET_ACCESS_KEY=...`
- **Mandatory Bucket CORS Policy** (required for browser presigned multipart `PUT` and returning part `ETag`s to `/uploads/{id}/complete`):
```json
[
  {
    "AllowedOrigins": ["http://localhost:5173"],
    "AllowedMethods": ["PUT", "GET", "HEAD"],
    "AllowedHeaders": ["*"],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 3600
  }
]
```
*(In Phase 12, add your production `https://` domain to `AllowedOrigins`.)*

## 3. MongoDB Atlas (Paid Flex or M10+)
- Provision a paid Atlas cluster (**Flex** or **M10+** — Free M0's 512 MB cap cannot hold 1 GB document corpora + 384-dim vectors).
- Configure Database User + Network Access (allow local dev IP now; VPS IP in Phase 12).
- Save `MONGODB_URI`.
- Note: The two required Search indexes (`chunks_vector` and `chunks_text`) will be provisioned in **Phase 2**.

## 4. API Keys & Model Selection
1. Generate keys from provider dashboards:
   - `GEMINI_API_KEY` (Google AI Studio — verify live RPM/TPM/RPD limits at `aistudio.google.com/rate-limit`)
   - `NVIDIA_API_KEY` (`build.nvidia.com` — verify shared `NVIDIA_RPM` in dashboard)
   - `GROQ_API_KEY` (`console.groq.com` — optional fallback)
   - `TAVILY_API_KEY` (`tavily.com` — needed from Phase 7)
   - `JINA_API_KEY` (optional, raises Reader RPM)
   - `STACKEXCHANGE_KEY` (optional, raises daily Stack Exchange quota)
2. Generate a strong `APP_TOKEN`:
   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
3. Run `python3 scripts/list_models.py` once `NVIDIA_API_KEY` is set in `.env`, then pick exact verified model IDs for `NVIDIA_SMART` and `NVIDIA_FAST`.
