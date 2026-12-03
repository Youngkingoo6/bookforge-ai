"""Exercise the workbench against a running PostgreSQL-backed API and worker."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4
from zipfile import ZipFile
from io import BytesIO


def call(base, route, *, method="GET", data=None, headers=None, expected=200):
    request = Request(base + "/api" + route, data=data, method=method, headers=headers or {})
    try:
        with urlopen(request, timeout=15) as reply:
            code, payload = reply.status, reply.read()
    except HTTPError as error:
        code, payload = error.code, error.read()
    assert code == expected, (route, code, expected, payload[:300])
    return payload


def create(base, source, rights, title, model=None, parser="ocr", *, mode=None, expected=202):
    boundary = "BookForgeAcceptance" + uuid4().hex
    chunks = []
    fields = {"rights": rights, "title": title, "parser": parser}
    if mode is not None:
        fields["mode"] = mode
    for name, value in fields.items():
        chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    for name, path in [("pdf_file", source), ("parser_file", model)]:
        if path:
            chunks.extend((
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{path.name}"\r\n'
                'Content-Type: application/octet-stream\r\n\r\n'.encode(),
                path.read_bytes(), b"\r\n",
            ))
    chunks.append(f"--{boundary}--\r\n".encode())
    return json.loads(call(base, "/jobs", method="POST", data=b"".join(chunks), expected=expected,
                           headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                                    "X-BookForge-Client": "local"}))


def post(base, job, action, body=None, expected=202):
    data = json.dumps(body).encode() if body is not None else None
    return json.loads(call(base, f"/jobs/{job}/{action}", method="POST", data=data, expected=expected,
                           headers={"Content-Type": "application/json", "X-BookForge-Client": "local"}))


def wait_status(base, job, expected, timeout=95):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = json.loads(call(base, f"/jobs/{job}"))
        if state["status"] == expected:
            return state
        if state["status"] == "failed" and expected != "failed":
            raise RuntimeError(state["error"])
        time.sleep(.35)
    raise TimeoutError(f"Job {job} did not reach {expected}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:18086")
    parser.add_argument("--model", type=Path, default=Path(".cache/mineru-result.zip"))
    parser.add_argument("--source", type=Path, default=Path("output/pdf/benchmark.pdf"))
    args = parser.parse_args()
    base = args.base
    assert json.loads(call(base, "/health"))["status"] == "ok"
    call(base, "/jobs", method="POST", data=b"", expected=403)
    rejected = create(base, args.source, "OpenStax CC BY 4.0", "Unsupported parser", parser="native", expected=422)
    assert any(item["loc"] == ["body", "parser"] for item in rejected["detail"])
    name = f"BookForge acceptance {uuid4().hex[:8]}"
    job = create(base, args.source, "OpenStax CC BY 4.0, attribution retained", name, args.model, "mineru")["id"]
    state = wait_status(base, job, "review")
    assert state["pages"] == 26 and state["source_sha256"] == sha256(args.source.read_bytes()).hexdigest()
    initial = state["revision"]
    book = json.loads(call(base, f"/jobs/{job}/book"))
    assert len(book["outline"]) == 9
    page = json.loads(call(base, f"/jobs/{job}/pages/25"))
    assert any("速度等于位移除以时间。" in (block.get("text") or "") for block in page["blocks"])
    assert all(block["sources"][0]["page"] == 25 for block in page["blocks"])
    assert call(base, f"/jobs/{job}/pages/25/original").startswith(b"\x89PNG")
    post(base, job, "review", {"revision": initial, "page": 25, "order": ["invalid"]})
    failed = wait_status(base, job, "failed")
    post(base, job, "retry")
    retry = wait_status(base, job, "failed")
    assert retry["operation"] != failed["operation"]
    ids = [block["id"] for block in page["blocks"]]
    post(base, job, "review", {"revision": initial, "page": 25, "order": list(reversed(ids))})
    revised = wait_status(base, job, "review")["revision"]
    assert revised != initial
    assert [b["id"] for b in json.loads(call(base, f"/jobs/{job}/pages/25"))["blocks"]] == list(reversed(ids))
    post(base, job, "export", {"revision": initial, "kindle": True}, expected=409)
    post(base, job, "export", {"revision": revised, "kindle": True})
    ready = wait_status(base, job, "ready")
    assert {"book.epub", "book.azw3", "epubcheck.txt"} <= set(ready["downloads"])
    with ZipFile(BytesIO(call(base, f"/jobs/{job}/download/book.epub"))) as archive:
        assert archive.testzip() is None and archive.read("mimetype") == b"application/epub+zip"
    assert b"No errors or warnings" in call(base, f"/jobs/{job}/download/epubcheck.txt")
    assert b"BOOKMOBI" in call(base, f"/jobs/{job}/download/book.azw3")[:100]
    call(base, f"/jobs/{job}/download/manifest.json", expected=404)
    print(json.dumps({"job": job, "pages": 26, "outline": 9, "source_preview": "PNG",
                      "queued_export": "ready", "failed_retry": "verified",
                      "stale_revision": "rejected", "epubcheck": "clean", "azw3": "verified"}, indent=2))


if __name__ == "__main__":
    main()
