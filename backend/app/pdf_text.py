"""Read PDF text in a separate process: PDF bytes on stdin, JSON on stdout.

Run only by app.services.extraction. It imports nothing from the application, so
a hostile document meets as little code and as few secrets as possible.
"""

from __future__ import annotations

import io
import json
import sys

from pdfminer.high_level import extract_text_to_fp
from pdfminer.layout import LAParams
from pdfminer.pdfpage import PDFPage

_MEMORY_BYTES = 1024 * 1024 * 1024


def main() -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (_MEMORY_BYTES, _MEMORY_BYTES))
    except ImportError:
        pass  # Windows development machines have no equivalent
    data = sys.stdin.buffer.read()
    pages = sum(1 for _ in PDFPage.get_pages(io.BytesIO(data)))
    text = io.StringIO()
    extract_text_to_fp(io.BytesIO(data), text, laparams=LAParams())
    # PostgreSQL text cannot hold NUL, which damaged fonts can produce.
    result = {"pages": pages, "text": text.getvalue().replace("\x00", "")}
    sys.stdout.buffer.write(json.dumps(result).encode("ascii"))


if __name__ == "__main__":
    main()
