from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Lock
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import pymupdf

if find_spec("celery"):
    from workbench import worker
else:
    worker = None


@unittest.skipIf(worker is None, "Workbench dependencies required")
class ParallelScanTests(unittest.TestCase):
    def test_gpu_batches_share_evenly_and_respect_page_gaps(self):
        def batches(count, selection=None):
            return worker.scan_ranges("advanced", count, selection, workers=2)

        self.assertEqual(batches(30, [[11, 30]]), [(11, 20), (21, 30)])
        self.assertEqual(batches(1), [(1, 1)])
        self.assertEqual(batches(3), [(1, 2), (3, 3)])
        self.assertEqual(batches(33), [(1, 9), (10, 17), (18, 25), (26, 33)])
        self.assertEqual(batches(30, [[2, 3], [11, 28]]), [(2, 3), (11, 18), (19, 28)])
        self.assertEqual(worker.scan_ranges("advanced", 20), [(1, 16), (17, 20)])
        self.assertEqual(worker.scan_ranges("basic", 20, workers=2), [(1, 20)])

    def test_scheduling_preserves_batch_boundaries_for_retry_and_legacy_projects(self):
        with TemporaryDirectory() as temporary, patch.dict(worker.os.environ, BOOKFORGE_SCAN_WORKERS="2"):
            job = SimpleNamespace(payload=None, directory=Path(temporary), parser="ocr")
            worker.schedule(job, "prepare", {"scan_mode": "advanced"})
            self.assertEqual(job.payload["scan_workers"], 2)
            with patch.dict(worker.os.environ, BOOKFORGE_SCAN_WORKERS="1"):
                worker.schedule(job, "prepare", job.payload)
            self.assertEqual(job.payload["scan_workers"], 2)
            del job.payload["scan_workers"]
            (job.directory / "advanced-ocr-batches").mkdir()
            worker.schedule(job, "prepare", job.payload)
            self.assertEqual(job.payload["scan_workers"], 1)

    def test_scheduled_job_keeps_its_scan_parameters_after_settings_change(self):
        initial = worker.SystemSettings(basic_batch_pages=3, advanced_batch_pages=2, ocr_batch_timeout_seconds=7,
                                        job_timeout_seconds=40, advanced_job_timeout_seconds=80)
        job = SimpleNamespace(payload=None)
        with patch.object(worker, "read_system_settings", return_value=initial):
            worker.schedule(job, "prepare", {"scan_mode": "advanced", "page_ranges": [[2, 7]]})
        with patch.object(worker, "read_system_settings", return_value=worker.SYSTEM):
            settings = worker.job_system_settings(job)
            self.assertEqual(worker.scan_ranges("advanced", 8, job.payload["page_ranges"], settings=settings),
                             [(2, 3), (4, 5), (6, 7)])
            self.assertEqual(worker.scan_ranges("basic", 8, settings=settings), [(1, 3), (4, 6), (7, 8)])
            self.assertEqual(settings.ocr_batch_timeout_seconds, 7)
            self.assertEqual(worker._task_time_limits(settings.advanced_job_timeout_seconds)["soft_time_limit"], 80)
        self.assertEqual(worker.job_system_settings(SimpleNamespace(payload={})), worker.SYSTEM)

    def test_selected_batches_skip_other_pages_and_resume_in_source_order(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with pymupdf.open() as document:
                for _ in range(32):
                    document.new_page()
                document.save(directory / "input.pdf")
            options = {"mode": "advanced", "ocr": True, "source_sha256": "0" * 64,
                       "page_ranges": [[2, 3], [8, 24]]}

            def mineru(_directory, archive, span, **_options):
                first, last = map(int, span.split("-"))
                with ZipFile(archive, "w") as bundle:
                    bundle.writestr("structured_content.json", json.dumps({
                        "metadata": {"producer": {"version": "test"}},
                        "pages": [{"page_idx": index} for index in range(first - 1, last)],
                    }))

            with patch.object(worker, "_run_mineru", side_effect=mineru) as run:
                target = worker._scan_sidecar(directory, **options)
                worker._scan_sidecar(directory, **options)
            self.assertEqual([call.args[2] for call in run.call_args_list], ["2-3", "8-23", "24-24"])
            self.assertEqual([page["page_idx"] for page in json.loads(target.read_text())["pages"]],
                             [1, 2, *range(7, 24)])

    def test_batches_are_claimed_once_and_merged_in_page_order(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with pymupdf.open() as document:
                for _ in range(32):
                    document.new_page()
                document.save(directory / "input.pdf")
            arguments = {"mode": "advanced", "ocr": True, "source_sha256": "0" * 64,
                         "page_ranges": [[11, 30]], "workers": 2}
            plan = worker._scan_plan(directory, **arguments)
            overlap = Barrier(2, timeout=5)
            calls = []
            calls_lock = Lock()

            def mineru(_directory, archive, span, **_options):
                with calls_lock:
                    calls.append(span)
                overlap.wait()
                if span == "11-20":
                    deadline = monotonic() + 5
                    while not (plan[0] / "21-30.json").is_file():
                        self.assertLess(monotonic(), deadline)
                        sleep(.01)
                first, last = map(int, span.split("-"))
                with ZipFile(archive, "w") as bundle:
                    bundle.writestr("structured_content.json", json.dumps({
                        "metadata": {"producer": {"version": "test"}},
                        "pages": [{"page_idx": index} for index in range(first - 1, last)],
                    }))

            with patch.object(worker, "_run_mineru", side_effect=mineru), ThreadPoolExecutor(max_workers=2) as pool:
                tasks = [pool.submit(worker._fill_scan, *plan, "test-operation") for _ in range(2)]
                for task in tasks:
                    task.result(timeout=10)
                merged = worker._scan_sidecar(directory, **arguments)
            self.assertCountEqual(calls, ["11-20", "21-30"])
            self.assertEqual([page["page_idx"] for page in json.loads(merged.read_text())["pages"]], list(range(10, 30)))
            self.assertEqual(list(plan[0].glob("*.active.json")), [])

    def test_failed_gpu_releases_its_batch(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkpoints = root / "advanced-ocr-batches"
            checkpoints.mkdir()
            provenance = {"tier": "advanced", "ocr": True, "device": "gpu", "source_sha256": "0" * 64}
            with patch.object(worker, "_run_mineru", side_effect=RuntimeError("GPU failed")):
                with self.assertRaisesRegex(RuntimeError, "GPU failed"):
                    worker._scan_batch(checkpoints, 1, 16, provenance, "test-operation")
            self.assertFalse((checkpoints / "1-16.active.json").exists())
            self.assertFalse((checkpoints / "1-16.json").exists())
            with worker.file_lock(checkpoints / "1-16.lock", blocking=False) as acquired:
                self.assertTrue(acquired)
