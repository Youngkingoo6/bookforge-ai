"""Small, read-only device snapshots obtained from the actual Celery workers."""

import csv
import os
import subprocess
from threading import Lock
from time import monotonic

from celery.worker.control import inspect_command
from kombu.exceptions import OperationalError


@inspect_command()
def bookforge_devices(state):
    queues = state.consumer.task_consumer.queues if state.consumer.task_consumer else []
    result = {"primary": any(q.name == "bookforge" for q in queues)}
    index = os.environ.get("BOOKFORGE_GPU_INDEX")
    if index is None or not index.isdecimal():
        return result
    # Each GPU worker sees only its assigned card. Its container-local index
    # (often 0) is not the index shown by the host.
    result["gpu"] = {"index": int(index)}
    try:
        output = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,memory.free,utilization.gpu",
             "--format=csv,noheader,nounits"], check=True, capture_output=True, text=True, timeout=1)
        row, = csv.reader(output.stdout.splitlines(), skipinitialspace=True)
        name, used, total, free, load = row
        result["gpu"].update(name=name, used_mib=int(used), total_mib=int(total),
                             free_mib=int(free), utilization=int(load) if load.isdecimal() else None)
    except (OSError, subprocess.SubprocessError, ValueError, csv.Error):
        pass
    return result


_lock = Lock()
_snapshot = None
_expires = 0


def device_snapshot(queue):
    global _expires, _snapshot
    with _lock:
        if _snapshot is not None and monotonic() < _expires:
            return _snapshot
        expected = (int(os.getenv("BOOKFORGE_SCAN_WORKERS", "1"))
                    if os.getenv("BOOKFORGE_ADVANCED_DEVICE") == "gpu" else 0)
        try:
            replies = queue.control.broadcast("bookforge_devices", reply=True, timeout=1.5,
                                              limit=max(expected, 1))
            workers = [data for reply in replies for data in reply.values()
                       if isinstance(data, dict) and "primary" in data]
        except (OperationalError, *queue.connection().connection_errors):
            workers = []
        cards = [worker["gpu"] for worker in workers if "gpu" in worker]
        _snapshot = {"primary": any(w["primary"] for w in workers), "expected_gpus": expected,
                     "gpus": sorted(cards, key=lambda card: card["index"])}
        _expires = monotonic() + 5
        return _snapshot
