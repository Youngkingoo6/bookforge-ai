"""Reload a Celery worker after its current task completes."""

from pathlib import Path
import signal
import subprocess
import sys
from time import sleep


def source_version():
    files = {}
    for directory in (Path("/app/bookforge"), Path("/app/workbench")):
        for path in directory.rglob("*.py"):
            try:
                info = path.stat()
            except FileNotFoundError:
                continue
            files[path] = (info.st_mtime_ns, info.st_size)
    return files


def run(command):
    stopping = False

    def stop(_signal, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not stopping:
        version = source_version()
        worker = subprocess.Popen(command)
        print(f"BookForge worker started (pid {worker.pid})", flush=True)
        while not stopping and source_version() == version:
            if worker.poll() is not None:
                return worker.returncode
            sleep(1)
        if not stopping:
            print("BookForge source changed. Waiting for current work before reload.", flush=True)
        if worker.poll() is None:
            worker.terminate()
            worker.wait()
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
