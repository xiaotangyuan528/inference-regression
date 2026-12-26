"""Batch report primitives shared by the controller, per-case runner and candidate staging."""
from http.client import HTTPException
import json
from pathlib import Path
import subprocess
import time
import tempfile
from urllib.error import URLError

import delivery


ERRORS = (HTTPException, OverflowError, RuntimeError, ValueError, TypeError, OSError, KeyError, IndexError, subprocess.SubprocessError)


def save(path, data):
    stream = tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", mode="w",
                                         encoding="utf-8", delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            stream.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        for delay in (0.02, 0.05, 0.1, 0.2, None):
            try:
                tmp.replace(path)
                return
            except PermissionError:
                if delay is None:
                    raise
                time.sleep(delay)
    finally:
        tmp.unlink(missing_ok=True)


def describe(exc):
    if isinstance(exc, URLError):
        return delivery.problem(exc)
    if isinstance(exc, subprocess.CalledProcessError):
        return f"{Path(exc.cmd[0]).name} exited {exc.returncode}"
    if isinstance(exc, subprocess.TimeoutExpired):
        return f"{Path(exc.cmd[0]).name} timed out"
    # Unexpected adapter defects may include request payloads or credentials in the message.
    if not isinstance(exc, ERRORS):
        return type(exc).__name__
    return str(exc)[:512]


def blocked(phase, message):
    return dict(status="incomplete", phase=phase, error=message, exitCode=2)
