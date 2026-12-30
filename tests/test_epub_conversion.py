"""Temporary EPUB conversions never create a PDF job or publish unchecked files."""

from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, patch
from uuid import uuid4
from zipfile import ZipFile, ZipInfo

if find_spec("fastapi") and find_spec("celery"):
    from workbench import api, epub_conversion as conversion
else:
    conversion = None


@skipUnless(conversion, "Workbench dependencies required")
class EpubConversionTests(IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.object(conversion, "ROOT", self.root))
        self.id = uuid4()
        self.directory = self.root / str(self.id)
        self.directory.mkdir()
        self.source = self.directory / "input.epub"

    def package(self, extra=None):
        with ZipFile(self.source, "w") as book:
            book.writestr("mimetype", b"application/epub+zip")
            book.writestr("META-INF/container.xml", b"<container/>")
            if extra:
                book.writestr(extra, b"placeholder")

    def broken_contents(self, *, label="第一章　练习[1]", target="text/ch.xhtml", extra_nav=""):
        page = """<html xmlns="http://www.w3.org/1999/xhtml"><head><title>目录</title></head><body>
<p><a href="ch.xhtml#missing">第一章 练习</a></p>
<p><a href="ch.xhtml#keep">保留有效链接</a></p>
</body></html>"""
        with ZipFile(self.source, "w") as book:
            book.writestr("mimetype", b"application/epub+zip")
            book.writestr("META-INF/container.xml", """<container version="1.0"
                xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>
                <rootfile full-path="OPS/book.opf" media-type="application/oebps-package+xml"/>
                </rootfiles></container>""")
            book.writestr("OPS/book.opf", """<package xmlns="http://www.idpf.org/2007/opf"
                version="2.0" unique-identifier="uid"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
                <dc:identifier id="uid">test-book</dc:identifier><dc:title>目录测试</dc:title>
                <dc:language>zh</dc:language></metadata><manifest>
                <item id="idx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
                <item id="toc" href="text/toc.xhtml" media-type="application/xhtml+xml"/>
                <item id="ch" href="text/ch.xhtml" media-type="application/xhtml+xml"/>
                </manifest><spine toc="idx"><itemref idref="toc"/><itemref idref="ch"/></spine></package>""")
            book.writestr("OPS/toc.ncx", f"""<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
                <head><meta name="dtb:uid" content="test-book"/></head>
                <docTitle><text>目录测试</text></docTitle><navMap><navPoint id="a" playOrder="1">
                <navLabel><text>{label}</text></navLabel><content src="{target}"/>
                </navPoint>{extra_nav}</navMap></ncx>""")
            book.writestr("OPS/text/toc.xhtml", page)
            book.writestr("OPS/text/ch.xhtml", """<html xmlns="http://www.w3.org/1999/xhtml">
                <head><title>章节</title></head><body><h1>第一章</h1><p id="keep">内容</p></body></html>""")
        column = page.splitlines()[1].index("第一章") + 1
        return (f"ERROR(RSC-012): {self.source}/OPS/text/toc.xhtml(2,{column}): "
                "Fragment identifier is not defined.\nMessages: 0 fatals / 1 error / 0 warnings / 0 infos\n")

    async def test_real_check_repair_recheck_and_calibre_preserve_source(self):
        self.broken_contents()
        original = self.source.read_bytes()
        record = conversion.submit(self.directory, "目录测试")
        await conversion.convert(self.directory, record)
        ready = conversion.read(self.directory)
        self.assertEqual(ready["status"], "ready", (self.directory / "epubcheck.txt").read_text())
        self.assertEqual(ready["repaired_links"], 1)
        self.assertEqual(original, self.source.read_bytes())
        self.assertIn("RSC-012", api.conversion_report(self.id, original=True).path.read_text())
        self.assertIn("0 errors / 0 warnings", api.conversion_report(self.id).path.read_text())
        self.assertTrue(api.conversion_download(self.id).path.is_file())
        fixed = api.conversion_repaired(self.id)
        self.assertEqual(fixed.filename, "目录测试（目录已修复）.epub")
        with ZipFile(self.source) as before, ZipFile(fixed.path) as after:
            self.assertEqual(before.namelist(), after.namelist())
            for name in before.namelist():
                expected = before.read(name)
                if name == "OPS/text/toc.xhtml":
                    expected = expected.replace(b"ch.xhtml#missing", b"ch.xhtml")
                self.assertEqual(expected, after.read(name))
        fixed.path.write_bytes(b"corrupted")
        with self.assertRaises(api.HTTPException) as exc:
            api.conversion_repaired(self.id)
        self.assertEqual(exc.exception.status_code, 409)

    async def test_ambiguous_wrong_or_unverified_target_never_falls_back_to_page_start(self):
        other = """<navPoint id="b"><navLabel><text>第一章 练习</text></navLabel>
                   <content src="text/ch.xhtml#keep"/></navPoint>"""
        for change in ({"label": "第二章"}, {"target": "text/ch.xhtml#keep"}, {"extra_nav": other}):
            with self.subTest(change=change):
                report = self.broken_contents(**change)
                record = conversion.submit(self.directory, "目录测试")
                (self.directory / "epubcheck.txt").write_text(report)
                with patch.object(conversion, "_run", return_value=1) as run:
                    await conversion.convert(self.directory, record)
                    run.assert_awaited_once()
                self.assertIn("RSC-012", conversion.read(self.directory)["error"])
                self.assertFalse((self.directory / "repaired.epub").exists())

    async def test_mixed_findings_and_failed_recheck_block_publication(self):
        report = self.broken_contents()
        self.assertFalse(conversion.broken_links(report.replace("0 warnings", "1 warning"), self.source))
        self.assertFalse(conversion.broken_links(report.replace("1 error", "2 errors"), self.source))
        record = conversion.submit(self.directory, "目录测试")
        (self.directory / "epubcheck.txt").write_text(report)
        with patch.object(conversion, "_run", return_value=1) as run:
            await conversion.convert(self.directory, record)
            self.assertEqual(run.await_count, 2)
            for call in run.await_args_list:
                self.assertEqual(call.args[0][0], "java")
                self.assertIn("--failonwarnings", call.args[0])
        self.assertIn("复检", conversion.read(self.directory)["error"])
        self.assertFalse((self.directory / "repaired.epub").exists())
        with self.assertRaises(api.HTTPException):
            api.conversion_repaired(self.id)
        with self.assertRaises(api.HTTPException):
            api.conversion_download(self.id)

    def test_filename_and_container_checks(self):
        self.assertEqual(conversion.book_title(r"C:\sample\大学物理.EPUB"), "大学物理")
        with self.assertRaises(conversion.ConversionError):
            conversion.book_title("source.pdf")
        self.source.write_bytes(b"not an EPUB")
        with self.assertRaises(conversion.ConversionError):
            conversion.submit(self.directory, "Broken")
        self.assertFalse((self.directory / "state.json").exists())
        self.package()
        with patch.object(conversion, "MIB", 0), self.assertRaisesRegex(conversion.ConversionError, "2 GiB"):
            conversion.check_container(self.source)

    def test_rejects_encryption_and_unsafe_members_before_queuing(self):
        symlink = ZipInfo("link")
        symlink.external_attr = 0o120777 << 16
        for item in ("META-INF/encryption.xml", "META-INF/rights.xml", "../asset", "/root", r"..\asset", symlink):
            with self.subTest(item=item):
                self.package(item)
                with self.assertRaises(conversion.ConversionError):
                    conversion.submit(self.directory, "Test")
                self.assertIsNone(conversion._next())

    async def test_validation_failure_stops_before_conversion(self):
        self.package()
        record = conversion.submit(self.directory, "Test")
        with patch.object(conversion, "_run", side_effect=conversion.ConversionError("Invalid EPUB")) as run:
            await conversion.convert(self.directory, record)
            run.assert_awaited_once()
            self.assertIn("--failonwarnings", run.call_args.args[0])
        self.assertEqual(conversion.read(self.directory)["status"], "failed")
        self.assertIsNone(conversion._next())
        with self.assertRaises(api.HTTPException) as exc:
            api.conversion_download(self.id)
        self.assertEqual(exc.exception.status_code, 409)

    async def test_changed_source_is_not_processed(self):
        self.package()
        record = conversion.submit(self.directory, "Test")
        self.source.write_bytes(b"changed")
        with patch.object(conversion, "_run", new_callable=AsyncMock) as run:
            await conversion.convert(self.directory, record)
            run.assert_not_awaited()
        self.assertEqual(conversion.read(self.directory)["status"], "failed")

    async def test_recovery_download_integrity_and_expiry(self):
        self.package()
        record = conversion.submit(self.directory, "物理")
        conversion._write(self.directory, {**record, "status": "converting"})
        _, directory, pending = conversion._next()
        self.assertEqual(directory, self.directory)

        async def run(command, work, log, timeout):
            log.write_text("ok")
            if command[0] == "ebook-convert":
                Path(command[-1]).write_bytes(bytes(60) + b"BOOKMOBI" + bytes(128))

        with patch.object(conversion, "_run", side_effect=run):
            await conversion.convert(directory, pending)
        ready = conversion.read(directory)
        self.assertEqual(ready["status"], "ready")
        self.assertIsNone(conversion._next())
        self.assertEqual(api.conversion_download(self.id).filename, "物理.azw3")
        self.assertEqual(api.conversion_report(self.id).filename, "epubcheck.txt")
        with self.assertRaises(api.HTTPException):
            api.conversion_download(self.id, "old-edition")
        (directory / "book.azw3").write_bytes(b"changed")
        with self.assertRaises(api.HTTPException):
            api.conversion_download(self.id)
        with patch.object(conversion, "time", return_value=ready["expires"] + 1):
            with self.assertRaises(api.HTTPException) as exc:
                api.conversion_status(self.id)
            self.assertEqual(exc.exception.status_code, 404)
            self.assertIsNone(conversion._next())
            self.assertFalse(directory.exists())
