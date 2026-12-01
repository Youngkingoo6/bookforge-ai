#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
test -x .cache/mineru/bin/mineru-kit
test -d .cache/mineru-home/models
test -r output/pdf/benchmark.pdf

gpu="${1:-0}"
bus="$(nvidia-smi -i "$gpu" --query-gpu=pci.bus_id --format=csv,noheader)"
device_dir="/sys/bus/pci/devices/${bus:4}/drm"
device_dir="${device_dir,,}"
render_nodes=("$device_dir"/renderD*)
card_nodes=("$device_dir"/card[0-9]*)
test "${#render_nodes[@]}" -eq 1
test "${#card_nodes[@]}" -eq 1
render_device="/dev/dri/${render_nodes[0]##*/}"
card_device="/dev/dri/${card_nodes[0]##*/}"
test -c "$render_device"
test -c "$card_device"

run_dir="$(mktemp -d "$PWD/.cache/mineru-v100.XXXXXX")"
runtime="$(dirname "$(dirname "$(readlink -f .cache/mineru/bin/python)")")"
echo "Results: $run_dir"
mkdir "$run_dir/libs"
for lib in libvulkan.so.1 libGL.so.1 libGLX.so.0 libGLdispatch.so.0 libX11.so.6 libXext.so.6 \
    libxcb.so.1 libXau.so.6 libXdmcp.so.6 libbsd.so.0 libmd.so.0 libgomp.so.1 libglib-2.0.so.0 \
    libgthread-2.0.so.0 libgobject-2.0.so.0 libpcre2-8.so.0 libffi.so.8; do
    cp -L "/lib/x86_64-linux-gnu/$lib" "$run_dir/libs/"
done
# NVIDIA's EGL ICD entry supports the headless container without an X server.
sed 's/libGLX_nvidia.so.0/libEGL_nvidia.so.0/' /usr/share/vulkan/icd.d/nvidia_icd.json > "$run_dir/nvidia-icd.json"
sha256sum "$run_dir/libs/"* "$run_dir/nvidia-icd.json" > "$run_dir/runtime-sha256.txt"

container_name="bookforge-mineru-v100-$$"
nvidia-smi --query-gpu=index,pci.bus_id,memory.used,utilization.gpu \
    --format=csv,noheader,nounits --loop-ms=250 > "$run_dir/gpu-telemetry.csv" &
monitor=$!
cleanup() {
    kill "$monitor" 2>/dev/null || true
    wait "$monitor" 2>/dev/null || true
    docker rm -f "$container_name" >/dev/null 2>&1 || true
}
trap cleanup EXIT

/usr/bin/time -f 'wall_seconds=%e exit=%x' timeout --kill-after=10s 180s docker run --rm \
    --name "$container_name" --network none --gpus "device=$gpu" \
    --device "$render_device" --device "$card_device" --device /dev/nvidia-modeset \
    --group-add "$(stat -c %g "$render_device")" --user "$(id -u):$(id -g)" \
    --cpuset-cpus "${BOOKFORGE_CPUSET:-20-23}" --shm-size 256m \
    -e NVIDIA_DRIVER_CAPABILITIES=graphics,compute,utility -e HOME=/tmp \
    -e VK_DRIVER_FILES=/evidence/nvidia-icd.json -e LD_LIBRARY_PATH=/evidence/libs \
    -e MINERU_HOME=/mineru-home -e MINERU_MODEL_SOURCE=local -e MINERU_MODEL_ONNX_DEVICE=gpu \
    -e MINERU_MODEL_SMALL_BACKEND=onnx -e MINERU_TELEMETRY_DISABLED=1 -e MINERU_INTRA_OP_NUM_THREADS=4 \
    -e OMP_NUM_THREADS=4 -e OPENBLAS_NUM_THREADS=4 \
    --mount "type=bind,src=$PWD,dst=$PWD,readonly" \
    --mount "type=bind,src=$PWD/.cache/mineru-home,dst=/mineru-home" \
    --mount "type=bind,src=$runtime,dst=$runtime,readonly" \
    --mount "type=bind,src=$run_dir,dst=/evidence" -w "$PWD" \
    nvidia/cuda@sha256:29e5e3425e2e0f5a4e97c9fb4695ba4887cd78210a43cf94c3bcafc6ab01c5e6 bash -euc '
        export XDG_RUNTIME_DIR="$(mktemp -d)"
        nvidia-smi --query-gpu=index,name,pci.bus_id,memory.total,memory.free --format=csv
        test "$(nvidia-smi --list-gpus | wc -l)" -eq 1
        .cache/mineru/bin/python -c "from mineru.model.runtime.vulkan import enumerate_vulkan_devices; devices = enumerate_vulkan_devices(); print(devices); assert len(devices) == 1 and devices[0].vendor_id == 4318, devices"
        .cache/mineru/bin/mineru-kit parse output/pdf/benchmark.pdf --tier basic --pages all --format zip -o /evidence/mineru-result.zip
    ' 2>&1 | tee "$run_dir/run.log"
