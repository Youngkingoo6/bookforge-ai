#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
state="bookforge-data"
mkdir -p "$state"
settings="$state/compose.env"
if [[ ! -e "$settings" ]]; then
    (umask 077; set -o noclobber; printf 'BOOKFORGE_DB_PASSWORD=%s\nBOOKFORGE_PORT=%s\n' \
        "$(openssl rand -hex 24)" "${BOOKFORGE_PORT:-18088}" > "$settings")
fi
compose=(docker compose --env-file "$settings")
"${compose[@]}" config --quiet
"${compose[@]}" build api gateway
"${compose[@]}" up -d --wait
seed="${BOOKFORGE_MODEL_SEED:-.cache/mineru-home/models}"
if [[ -f "$seed/MinerU-4_models_onnx/.mineru_files.json" ]] &&
    ! "${compose[@]}" exec -T worker test -f /models/models/MinerU-4_models_onnx/.mineru_files.json; then
    "${compose[@]}" cp "$seed" worker:/models/models
    "${compose[@]}" exec -T -u 0 worker chown -R 10001:10001 /models
fi
port="$("${compose[@]}" port gateway 8080 | cut -d: -f2)"
curl -fsS "http://127.0.0.1:${port}/api/health"
printf '\nBookForge local workbench: http://127.0.0.1:%s/\n' "$port"
