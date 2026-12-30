"""Short-lived, local EPUB conversions, separate from PDF projects."""

import asyncio
from contextlib import suppress
import json
import logging
import os
from pathlib import Path
import re
import shutil
import signal
import stat
from tempfile import TemporaryDirectory
from time import time
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib

from bookforge.extract import digest_file
from .epub_repair import broken_links, repair_toc
from .storage import DATA, EPUBCHECK, file_lock
from .system_settings import MIB

ROOT = DATA / ".epub-conversions"
RETENTION = 24 * 3600
LOGGER = logging.getLogger(__name__)


class ConversionError(ValueError):
    """A diagnostic that can be shown without exposing local paths or book contents."""


def book_title(name):
    if not name or not name.lower().endswith(".epub"):
        raise ConversionError("请选择扩展名为 .epub 的电子书。")
    stem = name.replace("\\", "/").rsplit("/", 1)[-1][:-5]
    return re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "-", stem).strip(" .")[:60] or "BookForge"


def check_container(path):
    # Do not extract user files into the project tree. Reject unsafe archives
    # and encryption before asking either reader to open the package.
    try:
        with ZipFile(path) as book:
            members = book.infolist()
            if len(members) > 50000 or sum(item.file_size for item in members) > 2048 * MIB:
                raise ConversionError("EPUB 解压后超过 2 GiB 或包含超过 50000 个文件。")
            seen = set()
            for item in members:
                name = item.filename
                if (name != item.orig_filename or name in seen or "\\" in name or ":" in name
                        or any(part in ("", ".", "..") for part in name.removesuffix("/").split("/"))
                        or stat.S_ISLNK(item.external_attr >> 16)
                        or item.compress_type not in (ZIP_STORED, ZIP_DEFLATED)):
                    raise ConversionError("EPUB 内含不支持的文件路径或压缩方式。")
                seen.add(name)
                if item.flag_bits & 1 or name.lower() in ("meta-inf/encryption.xml", "meta-inf/rights.xml"):
                    raise ConversionError("检测到加密或版权保护标记。仅支持有权转换且未加密的 EPUB。")
            if ("META-INF/container.xml" not in seen or book.getinfo("mimetype").file_size != 20
                    or book.read("mimetype") != b"application/epub+zip"):
                raise ConversionError("缺少有效的 EPUB 文件标识或容器信息。")
    except (BadZipFile, KeyError, UnicodeError, NotImplementedError, zlib.error, EOFError) as exc:
        raise ConversionError("无法打开 EPUB，请检查文件是否完整。") from exc


def _write(directory, record):
    staged = directory / "state.tmp"
    staged.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    staged.replace(directory / "state.json")
    return record


def submit(directory, title):
    source = directory / "input.epub"
    check_container(source)
    return _write(directory, dict(id=directory.name, title=title, status="queued", created=time(),
                                  source_size=source.stat().st_size, source_sha256=digest_file(source)))


def read(directory):
    record = json.loads((directory / "state.json").read_text(encoding="utf-8"))
    if record.get("expires", float("inf")) <= time():
        raise FileNotFoundError
    return record


def result(directory, record, *, repaired=False):
    if record["status"] != "ready":
        raise ConversionError(record.get("error", "转换尚未完成。"))
    output = directory / ("repaired.epub" if repaired else "book.azw3")
    expected = record.get("repaired_sha256" if repaired else "sha256")
    if not expected or not output.is_file() or digest_file(output) != expected:
        raise ConversionError("转换文件不完整，请重新转换。")
    return output


async def _run(command, work, log, timeout):
    # An isolated home keeps user calibre plugins, credentials and server
    # configuration out of the conversion process.
    env = {"PATH": os.environ["PATH"], "LANG": "C.UTF-8", "HOME": str(work),
           "TMPDIR": str(work), "CALIBRE_CONFIG_DIRECTORY": str(work / "config")}
    with log.open("wb") as stream:
        process = await asyncio.create_subprocess_exec(*command, cwd=work, env=env,
            stdout=stream, stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        try:
            code = await asyncio.wait_for(process.wait(), timeout)
        except (asyncio.CancelledError, TimeoutError):
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
            raise
        return code


async def _validated_input(directory, record, work, source):
    log = directory / "epubcheck.txt"
    command = ["java", "-Xmx512m", "-jar", str(EPUBCHECK), "--locale", "en", "--failonwarnings"]
    if not await _run([*command, str(source)], work, log, 180):
        return source, 0

    with log.open("rb") as stream:
        report = stream.read(4 * MIB).decode("utf-8", errors="replace")
    links = broken_links(report, source)
    if not links:
        issue = re.search(r"^(?:FATAL|ERROR|WARNING)\(([A-Z]+-\d+)\)", report, re.M)
        code = f"（{issue[1]}）" if issue else ""
        raise ConversionError(f"EPUBCheck 校验未通过{code}，请查看报告并修复源文件。")

    _write(directory, {**record, "status": "repairing"})
    candidate = work / "repaired.epub"
    if not await asyncio.to_thread(repair_toc, source, links, candidate):
        raise ConversionError(f"发现 {len(links)} 处失效的书内链接（RSC-012）。"
                              "无法从导航目录唯一确认全部目标，请根据报告检查链接。")
    # Keep both checks. Only the fully revalidated copy can reach Calibre.
    log.replace(directory / "epubcheck-original.txt")
    if await _run([*command, str(candidate)], work, log, 180):
        raise ConversionError("目录链接修复后仍未通过 EPUBCheck，请查看复检报告。")
    with log.open("a", encoding="utf-8") as stream:
        stream.write(f"\n以上为修复副本的复检结果。已按原书导航目录修复 {len(links)} 处失效链接（RSC-012）。\n")
    return candidate, len(links)


async def convert(directory, record):
    source = directory / "input.epub"
    try:
        _write(directory, {**record, "status": "checking"})
        if await asyncio.to_thread(digest_file, source) != record["source_sha256"]:
            raise ConversionError("上传的文件已变更，请重新选择。")
        with TemporaryDirectory(dir=directory) as scratch:
            work = Path(scratch)
            validated, repairs = await _validated_input(directory, record, work, source)
            _write(directory, {**record, "status": "converting"})
            target = work / "book.azw3"
            if await _run(["ebook-convert", str(validated), str(target)], work, directory / "calibre.txt", 300):
                raise ConversionError("Calibre 转换失败，请检查电子书的内容和资源。")
            with target.open("rb") as stream:
                stream.seek(60)
                if stream.read(8) != b"BOOKMOBI":
                    raise ConversionError("转换结果格式异常，请检查源文件。")
            checksum = await asyncio.to_thread(digest_file, target)
            size = target.stat().st_size
            outcome = dict(status="ready", sha256=checksum, size=size)
            if repairs:
                outcome.update(repaired_links=repairs, repaired_sha256=await asyncio.to_thread(digest_file, validated))
                validated.replace(directory / "repaired.epub")
            target.replace(directory / "book.azw3")
    except ConversionError as exc:
        outcome = dict(status="failed", error=str(exc))
    except TimeoutError:
        outcome = dict(status="failed", error="处理超时，请检查文件大小与内容后重试。")
    except Exception:
        LOGGER.exception("EPUB conversion failed for %s", directory.name)
        outcome = dict(status="failed", error="本地转换服务异常，请检查 EPUBCheck 和 Calibre 后重试。")
    _write(directory, {**record, **outcome, "expires": time() + RETENTION,
                       "report": (directory / "epubcheck.txt").is_file()})


def _next():
    pending = []
    for directory in ROOT.iterdir():
        if not re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", directory.name):
            continue
        try:
            if not (directory / "state.json").exists():
                # Uploads interrupted before publishing a record have no expiry field.
                if directory.stat().st_mtime + RETENTION < time():
                    shutil.rmtree(directory, ignore_errors=True)
                continue
            record = read(directory)
            if record["status"] in ("queued", "checking", "repairing", "converting"):
                pending.append((record["created"], directory, record))
        except FileNotFoundError:
            shutil.rmtree(directory, ignore_errors=True)
        except (ValueError, KeyError, OSError):
            LOGGER.exception("Cannot read EPUB conversion %s", directory.name)
    return min(pending, default=None)


async def run_queue():
    # One converter at a time across API processes. An interrupted checking or
    # converting step is replayed after restart, with an atomic output publish.
    while True:
        try:
            if ROOT.is_dir():
                with file_lock(ROOT / ".worker.lock", blocking=False) as acquired:
                    if acquired and (task := await asyncio.to_thread(_next)):
                        await convert(task[1], task[2])
                        continue
        except Exception:
            LOGGER.exception("Standalone EPUB queue failed")
        await asyncio.sleep(1)
