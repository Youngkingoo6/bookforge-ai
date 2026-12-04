"""Generate a local Compose overlay with one BookForge worker per eligible V100."""

import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from xml.etree import ElementTree


def output(*command):
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def other_services_gpus():
    containers = output("docker", "ps", "--filter", "label=com.docker.compose.project=bookforge",
                        "--format", "{{.ID}}").split()
    processes = output("nvidia-smi", "--query-compute-apps=gpu_uuid,pid", "--format=csv,noheader,nounits")
    occupied = set()
    for row in csv.reader(processes.splitlines(), skipinitialspace=True):
        if len(row) != 2 or not row[1].isdigit():
            continue
        uuid, pid = row
        try:
            cgroups = Path(f"/proc/{pid}/cgroup").read_text()
        except FileNotFoundError:
            continue
        except OSError:
            cgroups = ""
        if not any(container in cgroups for container in containers):
            occupied.add(uuid)
    return occupied


def discover_cards():
    if not shutil.which("nvidia-smi"):
        return []
    requested = os.getenv("BOOKFORGE_ADVANCED_GPU_INDEX")
    card_rows = output("nvidia-smi", "--query-gpu=index,uuid,pci.bus_id,name,compute_cap",
                       "--format=csv,noheader,nounits")
    gpu_details = ElementTree.fromstring(output("nvidia-smi", "-q", "-x"))
    minors = {card.findtext("uuid"): card.findtext("minor_number", "") for card in gpu_details.findall("gpu")}
    occupied = other_services_gpus()
    devices = []
    for index, uuid, bus, name, compute in csv.reader(card_rows.splitlines(), skipinitialspace=True):
        if (requested and requested not in (index, uuid)) or compute != "7.0" or "V100" not in name:
            continue
        if uuid in occupied:
            print(f"GPU {index} is in use outside BookForge.", file=sys.stderr)
            continue
        minor = minors.get(uuid, "")
        if not minor.isdigit():
            continue
        drm = Path("/sys/bus/pci/devices") / bus[4:].lower() / "drm"
        renders = list(drm.glob("renderD*"))
        card_nodes = [node for node in drm.glob("card[0-9]*") if node.name[4:].isdigit()]
        if len(renders) != 1 or len(card_nodes) != 1:
            continue
        nodes = [Path("/dev/dri") / node.name for node in (renders[0], card_nodes[0])]
        # Docker must retain access to the GPU and control nodes when it updates the container's cgroup.
        nodes.extend(Path("/dev") / name for name in (f"nvidia{minor}", "nvidiactl", "nvidia-modeset"))
        nodes.extend(node for name in ("nvidia-uvm", "nvidia-uvm-tools")
                     if (node := Path("/dev") / name).is_char_device())
        if all(node.is_char_device() for node in nodes):
            devices.append((index, uuid, nodes))
    if requested and not devices:
        raise SystemExit(f"Validated V100 GPU {requested} is unavailable.")
    return devices


def compose_overlay(cards, hot_reload=False):
    services = {}
    for position, (index, uuid, nodes) in enumerate(cards):
        gpu = {
            "gpus": [{"driver": "nvidia", "device_ids": [uuid]}],
            "devices": [f"{node}:{node}" for node in nodes],
            "group_add": sorted({str(node.stat().st_gid) for node in nodes if node.parent == Path("/dev/dri")}),
            "environment": {"BOOKFORGE_ADVANCED_DEVICE": "gpu", "BOOKFORGE_GPU_INDEX": index,
                            "NVIDIA_DRIVER_CAPABILITIES": "graphics,compute,utility",
                            "VK_DRIVER_FILES": "/etc/bookforge/nvidia-vulkan-icd.json", "GGML_VK_VISIBLE_DEVICES": "0"},
            "volumes": ["./deploy/nvidia-vulkan-icd.json:/etc/bookforge/nvidia-vulkan-icd.json:ro"],
        }
        if position == 0:
            gpu["environment"]["BOOKFORGE_SCAN_HELPERS"] = str(len(cards) - 1)
            services["worker"] = gpu
        else:
            gpu.update(extends={"file": "compose.yaml", "service": "worker"},
                       command=["celery", "-A", "workbench.worker:QUEUE", "worker", "--concurrency", "1",
                                "--queues", "bookforge.gpu", "--loglevel", "INFO"])
            services[f"worker-gpu-{index}"] = gpu
    if cards:
        services["api"] = {"environment": {"BOOKFORGE_ADVANCED_DEVICE": "gpu",
                                           "BOOKFORGE_SCAN_WORKERS": str(len(cards))}}
    if hot_reload:
        services.setdefault("worker", {})
        for name, service in services.items():
            if not name.startswith("worker"):
                continue
            command = service.get("command", ["celery", "-A", "workbench.worker:QUEUE", "worker",
                                                "--concurrency", "1", "--loglevel", "INFO"])
            service["command"] = ["python", "/app/hot_reload_worker.py", *command]
            service.setdefault("volumes", []).extend([
                "./bookforge:/app/bookforge:ro", "./workbench:/app/workbench:ro",
                "./scripts/hot_reload_worker.py:/app/hot_reload_worker.py:ro",
            ])
    return {"services": services}


if __name__ == "__main__":
    destination = Path(sys.argv[1])
    cards = discover_cards()
    staging = destination.with_suffix(".tmp")
    staging.write_text(json.dumps(compose_overlay(cards, "--hot-reload" in sys.argv[2:]), indent=2) + "\n",
                       encoding="utf-8")
    staging.replace(destination)
    print("BookForge GPUs:", ", ".join(index for index, _, _ in cards) or "none")
