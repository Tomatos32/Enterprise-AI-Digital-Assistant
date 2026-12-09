#!/usr/bin/env sh
set -eu

if [ "${SKIP_DB_INIT:-false}" != "true" ]; then
    echo "[entrypoint] Running idempotent database bootstrap (init_db)..."
    python -m backend.scripts.init_db
fi

if [ "${AUTO_INGEST_ON_START:-false}" = "true" ]; then
    echo "[entrypoint] Running Qdrant knowledge base ingestion..."
    python -m backend.scripts.ingest_knowledge
fi

exec "$@"
