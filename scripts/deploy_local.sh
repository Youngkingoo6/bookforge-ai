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
gpu_settings="$state/advanced-workers.compose.json"
hot_settings=()
worker_mode=()
if [[ "${1:-}" == --hot-reload || ( "${1:-}" != --no-hot-reload && -f "$state/hot-reload" ) ]]; then
    hot_settings=(-f compose.hot.yaml)
    worker_mode=(--hot-reload)
fi
python3 scripts/configure_gpu_workers.py "$gpu_settings" "${worker_mode[@]}"
compose=(docker compose --env-file "$settings" -f compose.yaml -f "$gpu_settings")
compose+=("${hot_settings[@]}")
lan_ip="${BOOKFORGE_LAN_IP:-$(sed -n 's/^BOOKFORGE_LAN_IP=//p' "$settings")}"
if [[ -n "$lan_ip" ]]; then
    compose+=(-f compose.lan.yaml)
fi
"${compose[@]}" config --quiet
"${compose[@]}" build api gateway
if [[ ! -d "$state/jobs" ]]; then
    config_names=$("${compose[@]}" config --format json | python3 -c \
        'import json, sys; config=json.load(sys.stdin); print(config["name"], config["volumes"]["workbooks"]["name"])')
    read -r project workbooks <<< "$config_names"
    bash scripts/prepare_jobs_directory.sh "$PWD/$state/jobs" "$project" "$workbooks"
fi
"${compose[@]}" up -d --wait --remove-orphans
seed="${BOOKFORGE_MODEL_SEED:-.cache/mineru-home/models}"
if [[ -f "$seed/MinerU-4_models_onnx/.mineru_files.json" ]] &&
    ! "${compose[@]}" exec -T worker test -f /models/models/MinerU-4_models_onnx/.mineru_files.json; then
    "${compose[@]}" cp "$seed" worker:/models/models
    "${compose[@]}" exec -T -u 0 worker chown -R 10001:10001 /models
fi
advanced_model="MinerU2.5-Pro-2605-1.2B-GGUF"
advanced_seed="${BOOKFORGE_ADVANCED_MODEL_SEED:-$seed/$advanced_model}"
if [[ -f "$advanced_seed/.mineru_complete" ]] &&
    ! "${compose[@]}" exec -T worker test -f "/models/models/$advanced_model/.mineru_complete"; then
    tar -C "$advanced_seed" -cf - .mineru_complete .gitattributes \
        MinerU2.5-Pro-2605-1.2B-Q8_0.gguf mmproj-MinerU2.5-Pro-2605-1.2B-Q8_0.gguf |
        "${compose[@]}" exec -T worker bash -euc '
            staging=$(mktemp -d /models/models/.advanced-seed.XXXXXX)
            trap '\''rm -rf "$staging"'\'' EXIT
            tar --no-same-owner -xf - -C "$staging"
            mv -T "$staging" "/models/models/$1"
        ' bash "$advanced_model"
fi
port="$("${compose[@]}" port gateway 8080 | awk -F: 'NR == 1 {print $NF}')"
curl -fsS "http://127.0.0.1:${port}/api/health"
if ((${#hot_settings[@]})); then
    touch "$state/hot-reload"
elif [[ "${1:-}" == --no-hot-reload ]]; then
    rm -f "$state/hot-reload"
fi
printf '\nBookForge local workbench: http://127.0.0.1:%s/\n' "$port"
if [[ -n "$lan_ip" ]]; then
    printf 'BookForge LAN workbench: http://%s:%s/\n' "$lan_ip" "$port"
fi
