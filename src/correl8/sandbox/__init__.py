"""Untrusted files are opened in here and nowhere else.

`run` hands a file to a separate process that has no secrets in its environment, its own limits on memory, time and
output, and no network. Two ways to run it, chosen by CORREL8_SANDBOX:

- `process`: a child of the caller, for development and single-machine use.
- `spool`: a directory shared with the `parser` container, which has no network at all and holds no credentials.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from correl8.config import settings

TASKS = {"image": 90, "text": 60, "chat": 120, "dump": 600, "roster": 60}
MAX_RESULT = 256 * 1024 * 1024


class SandboxError(Exception):
    """The file could not be read. The message is safe to show."""


@contextmanager
def run(task: str, path: str, params: dict | None = None):
    """Yields (result, folder). `folder` holds any files the task made and is removed afterwards."""
    if task not in TASKS:
        raise ValueError(task)
    spool = settings().sandbox == "spool"
    base = settings().spool_dir if spool else Path(tempfile.gettempdir())
    folder = base / f"c8-job-{uuid.uuid4()}"
    try:
        folder.mkdir(mode=0o777 if spool else 0o700, parents=True)
        shutil.copyfile(path, folder / "input")
        (folder / "params.json").write_text(json.dumps(params or {}))
        if spool:
            folder.chmod(0o777)
            (folder / "task").write_text(task)
            os.replace(folder / "task", folder / "ready")
            _wait(folder, TASKS[task] + 30)
        else:
            execute(task, folder)
        yield _result(folder), folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def execute(task: str, folder: Path) -> None:
    """Run one task in a child with an empty environment."""
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(folder), "TMPDIR": str(folder)}
    try:
        done = subprocess.run([sys.executable, "-I", "-m", "correl8.sandbox.child", task], cwd=folder, env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              timeout=TASKS[task], close_fds=True)
        if done.returncode != 0 and not (folder / "result.json").exists():
            _fail(folder, "The file made its reader stop. It was not opened anywhere else.")
    except subprocess.TimeoutExpired:
        _fail(folder, f"Reading that file took longer than {TASKS[task]} seconds, so it was stopped.")


def _fail(folder: Path, message: str) -> None:
    (folder / "result.json").write_text(json.dumps({"error": message}))
    (folder / "done").touch()


def _wait(folder: Path, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while not (folder / "done").exists():
        if time.monotonic() > deadline:
            raise SandboxError("The parser service did not answer. Check that it is running.")
        time.sleep(0.1)


def read_output(folder: Path, name: str, limit: int = MAX_RESULT) -> bytes:
    """A file the child wrote. Never follows a link, never reads more than `limit`."""
    fd = os.open(folder / name, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise SandboxError("The reader produced an unexpected result.")
        return f.read()


def _result(folder: Path) -> dict:
    try:
        result = json.loads(read_output(folder, "result.json"))
    except (OSError, ValueError) as exc:
        raise SandboxError("The reader produced no result.") from exc
    if result.get("error"):
        raise SandboxError(str(result["error"])[:500])
    return result


def serve(spool: Path) -> None:
    """The parser container's loop."""
    spool.mkdir(parents=True, exist_ok=True)
    while True:
        busy = False
        for ready in sorted(spool.glob("c8-job-*/ready")):
            busy, folder = True, ready.parent
            try:
                task = ready.read_text()
                ready.unlink()
                if task in TASKS:
                    execute(task, folder)
            except OSError:
                continue
            finally:
                if folder.exists():
                    (folder / "done").touch()
        if not busy:
            time.sleep(0.15)
