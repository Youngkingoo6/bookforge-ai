"""Read progress from the current MinerU batch without waiting for its checkpoint."""

import os
import re
from math import ceil


EXTRACTED_COUNT = re.compile(r"\|\s*(\d+)/(\d+)\s*\[")
LOG_TAIL_BYTES = 64 * 1024


def scan_timing(spans, checkpoints, started_at, elapsed, batches):
    """Estimate only OCR time, excluding pages reused from previous attempts."""
    processed = 0
    saved = 0
    for first, last in spans:
        try:
            modified = (checkpoints / f"{first}-{last}.json").stat().st_mtime
        except OSError:
            continue
        saved += last - first + 1
        if modified >= started_at:
            processed += last - first + 1
    extracted = sum(batch.get("extracted", 0) for batch in batches)
    processed += extracted
    remaining = sum(last - first + 1 for first, last in spans) - saved - extracted
    if elapsed >= 5 and processed >= 2 and remaining > 0:
        return ceil(remaining * elapsed / processed)
    return None


def mineru_progress(log_path, *, started_at, batch_size):
    stage = "starting"
    extracted = None
    try:
        with log_path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if info.st_mtime < started_at:
                return stage, extracted
            stream.seek(max(0, info.st_size - LOG_TAIL_BYTES))
            lines = stream.read(LOG_TAIL_BYTES).decode("utf-8", errors="replace").splitlines()
    except OSError:
        return stage, extracted

    for line in lines:
        if line.startswith("Layout Predict:"):
            stage = "layout"
        elif line.startswith("Two Step Extraction:"):
            stage = "extracting"
            count = EXTRACTED_COUNT.search(line)
            if count and int(count[2]) == batch_size:
                extracted = max(extracted or 0, min(int(count[1]), batch_size))
        elif line.startswith(("OCR-det:", "OCR-rec:", "MFD Predict:", "MFR Predict:", "Table-")):
            stage = "recognizing"
        elif "infer finished, file_suffix=pdf" in line or line.startswith("Parsed "):
            stage = "saving_batch"
    return stage, extracted
