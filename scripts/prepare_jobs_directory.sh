#!/usr/bin/env bash
set -euo pipefail

target="$1"
project="$2"
volume="$3"
[[ ! -e "$target" && ! -L "$target" ]] || exit 0
staging=$(mktemp -d "$(dirname "$target")/.jobs-migration.XXXXXXXX")
stopped=()
complete=false

cleanup() {
    if [[ "$complete" == false ]]; then
        if ((${#stopped[@]})); then docker start "${stopped[@]}" >/dev/null || true; fi
        printf 'Jobs migration stopped. The original volume remains available. Staging: %s\n' "$staging" >&2
    fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM

mounts=(--mount "type=bind,source=$staging,target=/destination")
if docker volume inspect "$volume" >/dev/null 2>&1; then
    mounts+=(--mount "type=volume,source=$volume,target=/legacy,readonly")
    filter="label=com.docker.compose.project=$project"
    gateway=$(docker ps -q --filter "$filter" --filter 'label=com.docker.compose.service=gateway')
    api=$(docker ps -q --filter "$filter" --filter 'label=com.docker.compose.service=api')
    database=$(docker ps -q --filter "$filter" --filter 'label=com.docker.compose.service=db')
    mapfile -t workers < <(docker ps --filter "$filter" --format '{{.ID}} {{.Label "com.docker.compose.service"}}' |
        awk '$2 == "worker" || $2 ~ /^worker-gpu-/ {print $1}')
    if [[ -n "$gateway" ]]; then
        stopped+=("$gateway")
        docker stop "$gateway" >/dev/null
    fi
    check_idle() {
        if [[ -z "$database" || ( -z "$api" && "${#workers[@]}" == 0 ) ]]; then return; fi
        active=$(docker exec "$database" psql -U bookforge -d bookforge -Atc \
            "SELECT count(*) FROM bookforge_jobs WHERE status IN ('queued','running','deleting');")
        if [[ "$active" != 0 ]]; then
            printf 'Wait for active BookForge jobs to finish before moving the data directory.\n' >&2
            exit 1
        fi
    }
    check_idle
    if [[ -n "$api" ]]; then
        stopped+=("$api")
        docker stop "$api" >/dev/null
    fi
    check_idle
    if ((${#workers[@]})); then
        stopped+=("${workers[@]}")
        docker stop "${workers[@]}" >/dev/null
    fi
fi

docker run --rm -i --network none --user 0:0 "${mounts[@]}" bookforge/workbench:local python - <<'PY'
from hashlib import file_digest
from pathlib import Path
import os
import stat
import subprocess

source = Path('/legacy/jobs')
destination = Path('/destination')


def manifest(root):
    entries = {}
    hardlinks = {}
    for path in sorted(root.rglob('*')):
        relative = str(path.relative_to(root))
        info = path.lstat()
        kind = stat.S_IFMT(info.st_mode)
        data = None
        if stat.S_ISREG(info.st_mode):
            inode = (info.st_dev, info.st_ino)
            if inode not in hardlinks:
                with path.open('rb') as file:
                    hardlinks[inode] = (relative, file_digest(file, 'sha256').hexdigest())
            data = hardlinks[inode]
        elif stat.S_ISLNK(info.st_mode):
            data = os.readlink(path)
        entries[relative] = (kind, stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid, data)
    return entries


if source.is_dir():
    subprocess.run(['cp', '-a', '/legacy/jobs/.', '/destination/'], check=True)
    original = manifest(source)
    if manifest(destination) != original:
        raise SystemExit('Copied jobs failed checksum or metadata verification')
    print(f'Verified {len(original)} copied files and directories', flush=True)
os.chown(destination, 10001, 10001)
destination.chmod(0o755)
PY

mv -T -- "$staging" "$target"
complete=true
