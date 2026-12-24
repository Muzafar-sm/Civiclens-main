"""A throwaway PostgreSQL cluster for the verification scripts.

It listens on 127.0.0.1 only, lives in a new temporary directory and is deleted
afterwards. It never connects to an existing server.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


def pg_bin_argument() -> Path:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pg-bin", type=Path, default=r"C:\Program Files\PostgreSQL\17\bin")
    return parser.parse_args().pg_bin


@contextmanager
def temporary_cluster(pg_bin: Path, port: int) -> Iterator[str]:
    """Yield the URL of an empty database called ``postgres``."""
    tmp = Path(tempfile.mkdtemp(prefix="civiclens_pg_"))
    # A captured pipe would never close on Windows: the server inherits it.
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ctl = [str(pg_bin / "pg_ctl"), "-D", str(tmp / "data"), "-w"]
    try:
        subprocess.run([str(pg_bin / "initdb"), "-D", str(tmp / "data"), "-U", "verify",
                        "--auth=trust", "-E", "UTF8"], check=True, **quiet)
        options = f"-p {port} -c listen_addresses=127.0.0.1 -c unix_socket_directories="
        subprocess.run([*ctl, "-l", str(tmp / "log"), "-o", options, "start"], check=True, **quiet)
        yield f"postgresql://verify@127.0.0.1:{port}/postgres"
    finally:
        subprocess.run([*ctl, "-m", "immediate", "stop"], **quiet)
        shutil.rmtree(tmp, ignore_errors=True)
