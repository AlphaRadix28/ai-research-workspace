#!/usr/bin/env bash
set -euo pipefail

# MongoDB Atlas backup (+ optional R2 off-site mirror) for AI Research Workspace.
# Loads .env from repo root if present; safe for cron execution.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ENV_FILE:-$REPO_ROOT/.env}"

if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi

MONGODB_URI="${MONGODB_URI:-}"
MONGODB_DB="${MONGODB_DB:-research_workspace}"
DEFAULT_BACKUP_DIR="${HOME}/backups/ai-research-workspace"
BACKUP_DIR="${BACKUP_DIR:-$DEFAULT_BACKUP_DIR}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
MONGO_OUT_DIR="${BACKUP_DIR}/mongo"
ARCHIVE_PATH="${MONGO_OUT_DIR}/${MONGODB_DB}_${TIMESTAMP}.archive.gz"

if [[ -z "$MONGODB_URI" ]]; then
  echo "ERROR: MONGODB_URI is not set. Export it or configure $ENV_FILE." >&2
  exit 1
fi

if ! command -v mongodump >/dev/null 2>&1; then
  echo "ERROR: mongodump is not installed. Install mongodb-database-tools first." >&2
  exit 1
fi

mkdir -p "$MONGO_OUT_DIR"

echo "[$(date -u +%FT%TZ)] Starting MongoDB dump for database '$MONGODB_DB'..."
mongodump \
  --uri="$MONGODB_URI" \
  --db="$MONGODB_DB" \
  --archive="$ARCHIVE_PATH" \
  --gzip

chmod 600 "$ARCHIVE_PATH"
echo "[$(date -u +%FT%TZ)] Created archive: $ARCHIVE_PATH"

# Optional: upload compressed dump to Cloudflare R2 if configured and aws CLI is present.
if [[ "${BACKUP_UPLOAD_TO_R2:-0}" == "1" ]]; then
  for req_var in R2_ENDPOINT R2_BUCKET R2_ACCESS_KEY_ID R2_SECRET_ACCESS_KEY; do
    if [[ -z "${!req_var:-}" ]]; then
      echo "ERROR: BACKUP_UPLOAD_TO_R2=1 requires $req_var to be set." >&2
      exit 1
    fi
  done

  if ! command -v aws >/dev/null 2>&1; then
    echo "ERROR: BACKUP_UPLOAD_TO_R2=1 requires the AWS CLI ('aws') to be installed." >&2
    exit 1
  fi

  R2_KEY="backups/mongo/$(basename "$ARCHIVE_PATH")"
  echo "[$(date -u +%FT%TZ)] Uploading archive to s3://${R2_BUCKET}/${R2_KEY}..."
  AWS_ACCESS_KEY_ID="$R2_ACCESS_KEY_ID" \
  AWS_SECRET_ACCESS_KEY="$R2_SECRET_ACCESS_KEY" \
  AWS_DEFAULT_REGION="${R2_REGION:-auto}" \
    aws --endpoint-url "$R2_ENDPOINT" s3 cp "$ARCHIVE_PATH" "s3://${R2_BUCKET}/${R2_KEY}"
fi

# Optional: mirror R2 uploads locally (disabled by default to protect VPS disk).
if [[ "${BACKUP_SYNC_R2_LOCAL:-0}" == "1" ]]; then
  for req_var in R2_ENDPOINT R2_BUCKET R2_ACCESS_KEY_ID R2_SECRET_ACCESS_KEY; do
    if [[ -z "${!req_var:-}" ]]; then
      echo "ERROR: BACKUP_SYNC_R2_LOCAL=1 requires $req_var to be set." >&2
      exit 1
    fi
  done

  if ! command -v aws >/dev/null 2>&1; then
    echo "ERROR: BACKUP_SYNC_R2_LOCAL=1 requires the AWS CLI ('aws') to be installed." >&2
    exit 1
  fi

  R2_MIRROR_DIR="${BACKUP_DIR}/r2"
  mkdir -p "$R2_MIRROR_DIR"
  echo "[$(date -u +%FT%TZ)] Syncing s3://${R2_BUCKET} to ${R2_MIRROR_DIR}..."
  AWS_ACCESS_KEY_ID="$R2_ACCESS_KEY_ID" \
  AWS_SECRET_ACCESS_KEY="$R2_SECRET_ACCESS_KEY" \
  AWS_DEFAULT_REGION="${R2_REGION:-auto}" \
    aws --endpoint-url "$R2_ENDPOINT" s3 sync "s3://${R2_BUCKET}" "$R2_MIRROR_DIR" \
      --exclude "backups/*"
fi

echo "[$(date -u +%FT%TZ)] Pruning local dumps older than ${RETENTION_DAYS} days..."
find "$MONGO_OUT_DIR" -type f -name '*.archive.gz' -mtime "+${RETENTION_DAYS}" -delete

echo "[$(date -u +%FT%TZ)] Backup complete."
