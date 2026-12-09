"""Live HTTP smoke for Stage E frontend API contract against isolated Postgres."""

from __future__ import annotations

import json
import uuid
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:18000"


def multipart(field: str, filename: str, data: bytes, content_type: str) -> tuple[bytes, str]:
    boundary = "----CiviclensBoundary" + uuid.uuid4().hex
    body = b"".join(
        [
            f"--{boundary}\r\n".encode(),
            (
                f'Content-Disposition: form-data; name="{field}"; '
                f'filename="{filename}"\r\n'
            ).encode(),
            f"Content-Type: {content_type}\r\n\r\n".encode(),
            data,
            b"\r\n",
            f"--{boundary}--\r\n".encode(),
        ]
    )
    return body, boundary


def main() -> None:
    uniq = uuid.uuid4().hex[:8]
    payload = f"CivicLens Stage E smoke {uniq}".encode()

    body, boundary = multipart("file", f"{uniq}.txt", payload, "text/plain")
    req = urllib.request.Request(
        f"{BASE}/api/documents/upload",
        data=body,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req) as resp:
        upload = json.load(resp)
        print("UPLOAD", resp.status, upload)
    assert upload["byte_size"] == len(payload)
    assert upload["status"] in {"ready", "needs_ocr", "failed"}

    body2, boundary2 = multipart("file", f"{uniq}-dup.txt", payload, "text/plain")
    req2 = urllib.request.Request(
        f"{BASE}/api/documents/upload",
        data=body2,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary2}"},
    )
    try:
        urllib.request.urlopen(req2)
        raise SystemExit("expected duplicate 409")
    except urllib.error.HTTPError as exc:
        detail = json.load(exc)
        print("DUP", exc.code, detail)
        assert exc.code == 409
        assert detail["detail"]["existing_id"] == upload["id"]

    with urllib.request.urlopen(f"{BASE}/api/documents") as resp:
        listing = json.load(resp)
        print("LIST", len(listing), any(item["id"] == upload["id"] for item in listing))
        assert any(item["id"] == upload["id"] for item in listing)

    with urllib.request.urlopen(
        f"{BASE}/api/documents/{upload['id']}?include_text=true"
    ) as resp:
        detail = json.load(resp)
        print("DETAIL", detail["id"], detail["status"], (detail.get("raw_text") or "")[:48])
        assert detail["id"] == upload["id"]
        assert "CivicLens" in (detail.get("raw_text") or "")

    with urllib.request.urlopen(f"{BASE}/api/documents/{upload['id']}/status") as resp:
        status = json.load(resp)
        print("STATUS", status)
        assert status["id"] == upload["id"]

    reqd = urllib.request.Request(
        f"{BASE}/api/documents/{upload['id']}",
        method="DELETE",
    )
    with urllib.request.urlopen(reqd) as resp:
        print("DELETE", resp.status)
        assert resp.status == 204

    print("STAGE_E_LIVE_API_SMOKE_OK")


if __name__ == "__main__":
    main()
