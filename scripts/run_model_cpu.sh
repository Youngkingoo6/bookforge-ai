#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
test -r output/pdf/benchmark.pdf
mkdir -p .cache
export CUDA_VISIBLE_DEVICES='' OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 HF_HUB_DISABLE_TELEMETRY=1
timing='wall_seconds=%e peak_rss_kib=%M exit=%x'
case "${1:-}" in
  marker)
    uv venv --allow-existing --python 3.14.5 .cache/marker
    uv pip sync --python .cache/marker/bin/python requirements-marker-cpu.lock
    export HF_HOME="$PWD/.cache/hf-marker"
    /usr/bin/time -f "$timing" .cache/marker/bin/marker_single output/pdf/benchmark.pdf \
      --mode fast --keep_headers_footers --disable_multiprocessing --disable_tqdm \
      --output_format json --output_dir .cache/marker-result 2>&1 | tee .cache/marker-run.log
    ;;
  mineru)
    uv venv --allow-existing --python 3.14.5 .cache/mineru
    uv pip sync --python .cache/mineru/bin/python requirements-mineru-cpu.lock
    export MINERU_HOME="$PWD/.cache/mineru-home" HF_HOME="$PWD/.cache/hf-mineru"
    export MINERU_MODEL_ONNX_DEVICE=cpu MINERU_MODEL_SMALL_BACKEND=onnx
    export MINERU_TELEMETRY_DISABLED=1 MINERU_INTRA_OP_NUM_THREADS=4
    /usr/bin/time -f "$timing" .cache/mineru/bin/mineru-kit parse output/pdf/benchmark.pdf \
      --tier basic --pages all --format zip -o .cache/mineru-result.zip 2>&1 | tee .cache/mineru-cpu.log
    ;;
  *)
    echo "usage: $0 marker|mineru" >&2
    exit 2
    ;;
esac
