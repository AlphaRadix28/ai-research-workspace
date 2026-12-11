# Production VPS Deployment Guide

This guide covers deploying **AI Research Workspace** to a single Ubuntu 24.04 VPS (recommended: **≥ 4 vCPU, 8 GB RAM, 40 GB SSD**) with automatic HTTPS via Caddy, continuous deployment via GitHub Actions, and automated MongoDB Atlas backups.

---

## 1. Provision & Harden the Ubuntu VPS

1. Update packages and install Docker + Git + MongoDB Database Tools (for backups):
   ```bash
   sudo apt-get update && sudo apt-get upgrade -y
   sudo apt-get install -y ca-certificates curl git ufw mongodb-database-tools awscli
   curl -fsSL https://get.docker.com | sudo sh
   sudo usermod -aG docker "$USER"
   ```
   *(Re-login after `usermod` so Docker works without `sudo`.)*

2. Configure UFW firewall (ports `80`/`443` for Caddy, `22` for SSH; keep `8000` closed to the public internet):
   ```bash
   sudo ufw default deny incoming
   sudo ufw default allow outgoing
   sudo ufw allow OpenSSH
   sudo ufw allow 80/tcp
   sudo ufw allow 443/tcp
   sudo ufw allow 443/udp
   sudo ufw enable
   ```

3. Optional 2 GB swapfile (useful headroom alongside the 8 GB RAM budget):
   ```bash
   sudo fallocate -l 2G /swapfile
   sudo chmod 600 /swapfile
   sudo mkswap /swapfile
   echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
   sudo swapon -a
   ```

---

## 2. DNS, Atlas Network Access & R2 CORS

1. **DNS:** Point an `A` record for your domain (for example `research.yourdomain.com`) to your VPS public IPv4 address.
2. **MongoDB Atlas:** Under **Network Access**, add your VPS public IPv4 address.
3. **Cloudflare R2 Bucket CORS:** Update the bucket CORS policy so browser presigned multipart uploads work over HTTPS and expose part `ETag` headers:
   ```json
   [
     {
       "AllowedOrigins": ["https://research.yourdomain.com"],
       "AllowedMethods": ["PUT", "GET", "HEAD"],
       "AllowedHeaders": ["*"],
       "ExposeHeaders": ["ETag"],
       "MaxAgeSeconds": 3600
     }
   ]
   ```

---

## 3. Clone & Configure `.env` on the VPS

```bash
git clone <YOUR_GITHUB_REPO_URL> ~/ai-research-workspace
cd ~/ai-research-workspace
cp .env.example .env
chmod 600 .env
```

Edit `.env` and ensure production values are set:

```dotenv
# Domain used by Caddyfile for automatic Let's Encrypt HTTPS
DOMAIN=research.yourdomain.com

# CORS origin allowed by FastAPI
FRONTEND_URL=https://research.yourdomain.com

# Browser calls Caddy at /api/* which strips /api and proxies to api:8000
VITE_API_BASE_URL=/api

# Strong secret token generated with:
# python3 -c "import secrets; print(secrets.token_urlsafe(32))"
APP_TOKEN=replace-with-strong-random-token
```

Fill in `MONGODB_URI`, `R2_*`, `GEMINI_API_KEY`, `NVIDIA_API_KEY`, `NVIDIA_SMART`, `NVIDIA_FAST`, `TAVILY_API_KEY`, and any optional keys (`GROQ_API_KEY`, `JINA_API_KEY`, `STACKEXCHANGE_KEY`).

---

## 4. First Boot & Index Verification

Run the preflight validator on the VPS before booting:

```bash
cd ~/ai-research-workspace
python3 scripts/preflight_prod.py
docker compose -f docker-compose.prod.yml config -q
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml ps
```

*(Note: `docker-compose.prod.yml` persists local `fastembed`/HuggingFace weights across rebuilds in the `model_cache` Docker volume and bounds container logs to `10m` x `3` files per service.)*

Verify the stack through Caddy HTTPS:

```bash
curl -fsS "https://research.yourdomain.com/api/health"
```

Apply Cloudflare R2 production CORS and verify Atlas Search & Vector Search indexes:

```bash
docker compose -f docker-compose.prod.yml exec api python scripts/configure_r2_cors.py
docker compose -f docker-compose.prod.yml exec api python scripts/setup_indexes.py
```

---

## 5. Automated Continuous Deployment (GitHub Actions)

1. Push `.github/workflows/ci.yml` and `.github/workflows/deploy.yml` on `main`.
2. Add a dedicated SSH deploy key on the VPS (`ssh-keygen -t ed25519 -C "github-deploy" -f ~/.ssh/deploy_key`) and append `~/.ssh/deploy_key.pub` to `~/.ssh/authorized_keys`.
3. In your GitHub repository under **Settings → Secrets and variables → Actions**, add:

| Secret | Required | Value |
| :--- | :---: | :--- |
| `VPS_HOST` | Yes | VPS public IP or hostname |
| `VPS_USER` | Yes | SSH username (e.g. `ubuntu`) |
| `VPS_SSH_KEY` | Yes | Private key contents from `~/.ssh/deploy_key` |
| `VPS_APP_DIR` | Yes | Repo path on VPS (e.g. `/home/ubuntu/ai-research-workspace`) |
| `VPS_PORT` | No | Custom SSH port (defaults to `22`) |
| `VPS_KNOWN_HOSTS` | No | Pinned output of `ssh-keyscan -H <VPS_HOST>` |

Whenever **CI** passes on `main`, [deploy.yml](../.github/workflows/deploy.yml) automatically SSHs into the VPS, pulls `origin/main`, and runs `docker compose -f docker-compose.prod.yml up -d --build --remove-orphans`.

---

## 6. Automated Backups & Restore

[scripts/backup.sh](../scripts/backup.sh) dumps the MongoDB Atlas database (`--archive --gzip`), optionally uploads the snapshot to Cloudflare R2 (`BACKUP_UPLOAD_TO_R2=1`), and prunes dumps older than `BACKUP_RETENTION_DAYS` (default `14` days).

Test manually:

```bash
cd ~/ai-research-workspace
./scripts/backup.sh
# Or with off-site R2 upload:
BACKUP_UPLOAD_TO_R2=1 ./scripts/backup.sh
```

Schedule daily at 03:15 UTC (`crontab -e`):

```cron
15 3 * * * BACKUP_UPLOAD_TO_R2=1 /home/ubuntu/ai-research-workspace/scripts/backup.sh >> /home/ubuntu/backups/backup.log 2>&1
```

Restore from an archive:

```bash
source ~/ai-research-workspace/.env
mongorestore --uri="$MONGODB_URI" --archive=/path/to/research_workspace_TIMESTAMP.archive.gz --gzip --drop
```
