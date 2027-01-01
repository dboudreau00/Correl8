"""Untrusted files are opened in here and nowhere else.

`run` hands a file to a separate process that has no secrets in its environment, its own limits on memory, time and
output, no network, and no sight of this computer's files. Two ways to run it, chosen by CORREL8_SANDBOX:

- `process`: a child of the caller in namespaces of its own (`confine.py`), for development and single-machine use.
- `spool`: a directory shared with the `parser` container, which has no network at all and holds no credentials.

What comes back is as hostile as the file: a reader that was taken over writes what it likes.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager, suppress
from pathlib import Path

from correl8.config import settings

TASKS = {"image": 90, "text": 60, "chat": 120, "dump": 600, "roster": 60}
MB = 1024 * 1024
#: The most one reading can come to. Parsed, JSON takes up to twenty times its size, so these are no larger than the readers need.
RESULTS = {"image": MB, "text": 16 * MB, "chat": 192 * MB, "dump": 96 * MB, "roster": 64 * MB}
MAX_RESULT = max(RESULTS.values())
#: No job's folder is older than this unless whoever made it was killed. A job waits for its turn at most as long as it may run.
STALE = 2 * max(TASKS.values()) + 300

_NAMED, _OPTIONAL_TEXT, _SCALAR = "named", (str, type(None)), (str, int, float, type(None))
#: What each task answers. A name alone is a type, a list holds one shape, and (_NAMED, shape) is any name to that shape.
_SHAPES = {
    "image": {"format": str, "width": int, "height": int, "exif": (_NAMED, str), "dhash": re.compile("[0-9a-f]{16}"), "display": str,
              "ocr": str, "ocr_state": str},
    "text": {"kind": str, "text": str},
    "chat": {"kind": str, "notes": [str], "messages": [{"speaker": str, "key": str, "at": _OPTIONAL_TEXT, "body": str, "clean": str,
                                                        "seq": int, "ref": _SCALAR, "reply": _SCALAR, "forwarded_from": _OPTIONAL_TEXT}]},
    "dump": {"listing": [{"path": str, "note": str}], "files": (_NAMED, [{"line": int, "text": str, "needle": str}]), "lines": int,
             "matched": int, "skipped": [str], "needles": [str], "truncated": bool},
    "roster": {"notes": [str], "parties": [{"key": str, "name": str, "kind": str, "identifiers": [str]}],
               "ties": [{"source": str, "target": str, "type": str, "role": str, "from": _OPTIONAL_TEXT, "to": _OPTIONAL_TEXT,
                         "evidence": str}]}}


class SandboxError(Exception):
    """The file could not be read. The message is safe to show."""


class Unavailable(SandboxError):
    """There was no reader to read it. The file may be fine, so trying again can help."""


@contextmanager
def run(task: str, path: str, params: dict | None = None):
    """Yields (result, folder). `folder` holds any files the task made and is removed afterwards."""
    if task not in TASKS:
        raise ValueError(task)
    spool = settings().sandbox == "spool"
    base = settings().spool_dir if spool else Path(tempfile.gettempdir())
    folder = base / f"c8-job-{uuid.uuid4()}"
    try:
        _hand_over(task, folder, path, params or {}, spool)
        if spool:
            _wait(folder, TASKS[task] + 30)
        else:
            execute(task, folder, "weak" if settings().allow_weak_sandbox else None)
        yield _result(task, folder), folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _hand_over(task: str, folder: Path, path: str, params: dict, spool: bool) -> None:
    """Put the job in its folder. In the spool a parser that was taken over watches, and may have put a link where a file is
    about to go. So every file has to be new, and is made in the folder that was opened, never through a name again."""
    folder.mkdir(mode=0o777 if spool else 0o700, parents=True)
    try:
        home = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if spool:
                os.fchmod(home, 0o777)
            with open(path, "rb") as source, _new(home, "input") as out:
                shutil.copyfileobj(source, out, MB)
            with _new(home, "params.json") as out:
                out.write(json.dumps(params).encode())
            if spool:
                with _new(home, "task") as out:
                    out.write(task.encode())
                os.rename("task", "ready", src_dir_fd=home, dst_dir_fd=home)
        finally:
            os.close(home)
    except (FileExistsError, NotADirectoryError) as exc:
        raise SandboxError("Something else wrote into the folder shared with the parser, so the file was not handed over. Ask an "
                           "administrator to replace the parser container.") from exc


def _new(home: int, name: str):
    return os.fdopen(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=home), "wb")


def execute(task: str, folder: Path, accepted: str | None = None) -> None:
    """Run one task in a child with an empty environment, and leave nothing of it running."""
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(folder), "TMPDIR": str(folder)}
    command = [sys.executable, "-I", "-m", "correl8.sandbox.child", task, str(TASKS[task]), *([accepted] if accepted else [])]
    child = subprocess.Popen(command, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
    try:
        late = not _ended(child.pid, TASKS[task] + 1)       # the child keeps the time itself. This is for one that no longer does
    finally:
        _end(child, folder)
    from correl8.sandbox.confine import TIMED_OUT
    if late or child.returncode == TIMED_OUT:
        _fail(folder, f"Reading that file took longer than {TASKS[task]} seconds, so it was stopped.")
    elif child.returncode != 0 and not os.path.lexists(folder / "result.json"):
        _fail(folder, "The file made its reader stop. It was not opened anywhere else.")


def _ended(pid: int, seconds: float) -> bool:
    """Without collecting it, so that its number, which is its group's, cannot be given to somebody else yet."""
    deadline = time.monotonic() + seconds
    while os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is None:
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


def _end(child: subprocess.Popen, folder: Path) -> None:
    """Kill what is left of a job. Its namespace has ended with it where it had one. Elsewhere a process can have left its
    group, so the job's folder in its environment gives it away."""
    with suppress(ProcessLookupError):
        os.killpg(child.pid, signal.SIGKILL)
    child.wait()
    mark = f"HOME={folder}".encode()
    for entry in Path("/proc").glob("[0-9]*"):
        with suppress(OSError):
            if mark in (entry / "environ").read_bytes().split(b"\0"):
                os.kill(int(entry.name), signal.SIGKILL)


def _fail(folder: Path, message: str) -> None:
    """In a new file: a reader that was stopped may have left anything under that name."""
    home = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with suppress(OSError):
            os.unlink("result.json", dir_fd=home)
        with _new(home, "result.json") as out:
            out.write(json.dumps({"error": message}).encode())
    finally:
        os.close(home)


def _wait(folder: Path, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while not os.path.lexists(folder / "done"):
        if time.monotonic() > deadline:
            raise Unavailable("The parser service did not answer. Check that it is running.")
        time.sleep(0.1)


def read_output(folder: Path, name: str, limit: int = MAX_RESULT) -> bytes:
    """A file the child wrote. Never follows a link, never waits on a pipe, never reads more than `limit`."""
    home = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=home)
    finally:
        os.close(home)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise SandboxError("The reader produced an unexpected result.")
        data = f.read(limit + 1)                 # it may still be growing
        if len(data) > limit:
            raise SandboxError("The reader produced an unexpected result.")
        return data


def _result(task: str, folder: Path) -> dict:
    try:
        result = _clean(json.loads(read_output(folder, "result.json", RESULTS[task])))
    except (OSError, ValueError, RecursionError, MemoryError) as exc:
        raise SandboxError("The reader produced no result.") from exc
    if isinstance(result, dict) and isinstance(result.get("error"), str):
        raise SandboxError(result["error"][:500])
    if not _fits(result, _SHAPES[task]):
        raise SandboxError("The reader produced an unexpected result.")
    return result


def _clean(value):
    """Without the one character Postgres cannot hold."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return {_clean(k): _clean(v) for k, v in value.items()} if isinstance(value, dict) else value


def _fits(value, shape) -> bool:
    if isinstance(shape, dict):
        return isinstance(value, dict) and all(name in value and _fits(value[name], s) for name, s in shape.items())
    if isinstance(shape, list):
        return isinstance(value, list) and all(_fits(v, shape[0]) for v in value)
    if isinstance(shape, re.Pattern):
        return isinstance(value, str) and shape.fullmatch(value) is not None
    if isinstance(shape, tuple) and shape[0] == _NAMED:
        return isinstance(value, dict) and all(_fits(v, shape[1]) for v in value.values())
    return isinstance(value, shape) and (shape is bool or not isinstance(value, bool))


def protection(result: dict) -> tuple[bool, str]:
    """What the health page says of the reader, from the answer to any file it was given."""
    how = result.get("confined")
    if how == "alone":
        return True, "The reader has no network and cannot see this computer's files."
    if how == "container":
        return True, "The reader runs in the parser container, which has no network and holds no secrets."
    if how == "weak":
        return False, ("The reader has no network, but it can read this computer's files, the .env with the encryption key included. "
                       "CORREL8_ALLOW_WEAK_SANDBOX accepts that. Use the parser container (CORREL8_SANDBOX=spool) instead.")
    return False, "The reader can reach a network, so no file is opened."


def clear_stale(folder: Path) -> None:
    """Jobs whose maker was killed. They hold the file as it is, and the password of a dump."""
    for job in folder.glob("c8-job-*"):
        with suppress(OSError):
            if time.time() - job.lstat().st_mtime > STALE:
                shutil.rmtree(job) if job.is_dir() and not job.is_symlink() else job.unlink()


def serve(spool: Path) -> None:
    """The parser container's loop. One job at a time, and nothing one job started is alive when the next one begins."""
    from correl8.sandbox.confine import undumpable
    undumpable()
    spool.mkdir(parents=True, exist_ok=True)
    cleared = 0.0
    while True:
        busy = False
        for ready in sorted(spool.glob("c8-job-*/ready")):
            busy, folder = True, ready.parent
            try:
                task = ready.read_text()
                ready.unlink()
                if task in TASKS:
                    execute(task, folder, "container")
            except OSError:
                continue
            finally:
                _alone()
                if folder.exists():
                    (folder / "done").touch()
        if time.monotonic() - cleared > 60 or not cleared:
            clear_stale(spool)
            cleared = time.monotonic()
            Path(tempfile.gettempdir(), "correl8-parser.alive").touch()      # the container's health check
        if not busy:
            time.sleep(0.15)


def _alone() -> None:
    """As the first process of the container: end every other one, whatever group or session it moved to."""
    if os.getpid() != 1:
        return
    with suppress(ProcessLookupError):
        os.kill(-1, signal.SIGKILL)
    with suppress(ChildProcessError):
        while os.waitpid(-1, 0)[0]:
            pass
