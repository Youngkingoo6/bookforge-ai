from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from workbench.progress import LOG_TAIL_BYTES, mineru_progress


class MinerUProgressTests(unittest.TestCase):
    def test_hybrid_counts_pages_and_keeps_them_during_ocr(self):
        with TemporaryDirectory() as directory:
            log = Path(directory) / "mineru.log"
            log.write_bytes(
                b"Layout Predict: 100%|##########| 16/16 [00:02<00:00]\r"
                b"Two Step Extraction: 38%|###       | 6/16 [00:54<01:30]\r"
                b"Two Step Extraction: 50%|#####     | 8/16 [01:04<01:20]\r"
            )
            self.assertEqual(mineru_progress(log, started_at=0, batch_size=16), ("extracting", 8))
            with log.open("ab") as stream:
                stream.write(b"Two Step Extraction: 100%|##########| 16/16 [02:00<00:00]\r"
                             b"OCR-det: 20%|##        | 4/20 [00:01<00:04]\r")
            self.assertEqual(mineru_progress(log, started_at=0, batch_size=16), ("recognizing", 16))
            with log.open("ab") as stream:
                stream.write(b"model_list infer finished, file_suffix=pdf, pages=16\n")
            self.assertEqual(mineru_progress(log, started_at=0, batch_size=16), ("saving_batch", 16))

    def test_stale_and_basic_logs_do_not_supply_page_counts(self):
        with TemporaryDirectory() as directory:
            log = Path(directory) / "mineru.log"
            self.assertEqual(mineru_progress(log, started_at=0, batch_size=16), ("starting", None))
            log.write_bytes(b"a" * LOG_TAIL_BYTES + b"\rOCR-rec: 80%|#####| 8/10 [00:04<00:01]\r")
            self.assertEqual(mineru_progress(log, started_at=0, batch_size=10), ("recognizing", None))
            self.assertEqual(mineru_progress(log, started_at=log.stat().st_mtime + 1, batch_size=10),
                             ("starting", None))


class EstimateTests(unittest.TestCase):
    def test_counts_only_fresh_checkpoints_and_in_flight_extraction(self):
        import os
        from workbench.progress import scan_timing
        with TemporaryDirectory() as tmp:
            checkpoints = Path(tmp)
            spans = [(2, 3), (9, 10), (21, 24), (27, 30)]
            old = checkpoints / "2-3.json"
            old.touch()
            os.utime(old, (1, 1))
            self.assertIsNone(scan_timing(spans, checkpoints, 5, 20, []))
            (checkpoints / "9-10.json").touch()
            batches = [{"extracted": 1}, {"extracted": 2}]
            self.assertEqual(scan_timing(spans, checkpoints, 5, 25, batches), 25)
            self.assertIsNone(scan_timing(spans, checkpoints, 5, 2, batches))
            self.assertIsNone(scan_timing(spans, checkpoints, 5, 50, [{"extracted": 8}]))
