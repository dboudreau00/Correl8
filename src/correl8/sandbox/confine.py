"""What the reader gives up before it opens a file. Linux only, and nothing here needs a privilege or a package.

With namespaces of its own the reader has no network, sees no other process, and finds itself in a file system that holds
the system's libraries, this program and its job folder: no home folder, no .env, no /proc, no sockets. Docker's default
profile refuses new namespaces. There the parser container is the wall, and Landlock, which Docker allows, keeps one job
from the folders of the others.
"""
from __future__ import annotations

import ctypes
import os
import resource
import signal
import struct
import sys
import time
from contextlib import suppress
from pathlib import Path

GB = 1024 ** 3
TIMED_OUT = 124                   # what the keeper leaves with when the time is up
problem: list[str] = []          # why the file system could not be made private
_libc = ctypes.CDLL(None, use_errno=True)
_PDEATHSIG, _DUMPABLE, _NO_NEW_PRIVS = 1, 4, 38
_MS_BIND, _MS_REC, _MS_PRIVATE, _MNT_DETACH = 0x1000, 0x4000, 0x40000, 2
# The newer system calls have one number on every machine. pivot_root does not.
_PIVOT_ROOT = {"x86_64": 155, "aarch64": 41, "riscv64": 41}.get(os.uname().machine)
_MOUNT_SETATTR, _LANDLOCK_CREATE, _LANDLOCK_ADD, _LANDLOCK_RESTRICT = 442, 444, 445, 446
_SYSTEM = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/etc/ld.so.cache", "/etc/alternatives", "/etc/localtime", "/dev/null")


def _check(result: int) -> int:
    if result < 0:
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
    return result


def _prctl(option: int, value: int) -> int:
    return _libc.prctl(ctypes.c_int(option), *(ctypes.c_ulong(v) for v in (value, 0, 0, 0)))


def limits() -> None:
    for what, amount in ((resource.RLIMIT_AS, 3 * GB), (resource.RLIMIT_FSIZE, GB), (resource.RLIMIT_NOFILE, 256),
                         (resource.RLIMIT_CPU, 600), (resource.RLIMIT_CORE, 0)):
        with suppress(ValueError, OSError):
            resource.setrlimit(what, (amount, amount))


def undumpable() -> None:
    """Another process of the same user can then neither attach to this one nor read its memory or environment."""
    _prctl(_DUMPABLE, 0)


def leave(seconds: float) -> str:
    """Give up everything that can be given up, and say how it went: "alone" in namespaces of its own, "container" where the
    network is gone all the same, "exposed" when only the network is, and "" when not even that. With namespaces this
    returns in a new process. The old one waits for it, and ends it and whatever it started when the time is up."""
    uid, gid = os.getuid(), os.getgid()
    try:
        os.unshare(os.CLONE_NEWUSER | os.CLONE_NEWNET | os.CLONE_NEWNS | os.CLONE_NEWPID | os.CLONE_NEWIPC)
        for name, text in (("setgroups", "deny"), ("uid_map", f"{uid} {uid} 1"), ("gid_map", f"{gid} {gid} 1")):
            Path(f"/proc/self/{name}").write_text(text)
    except OSError:
        limits()
        offline = False
        with suppress(OSError):
            offline = os.listdir("/sys/class/net") == ["lo"]
        _no_gains()
        return "container" if offline else ""
    if child := os.fork():
        _keep(child, seconds)
    _prctl(_PDEATHSIG, signal.SIGKILL)
    limits()
    how = "alone"
    try:
        _private_files(Path.cwd())
    except OSError as exc:
        how = "exposed"
        problem.append(str(exc))
    _no_gains()
    return how


def _keep(child: int, seconds: float) -> None:
    """Never returns. The child is the first process of its own namespace, so when it ends the kernel ends all the others."""
    end, status = time.monotonic() + seconds, None
    while status is None and time.monotonic() < end:
        done, code = os.waitpid(child, os.WNOHANG)
        status = code if done else None
        if status is None:
            time.sleep(0.01)
    if status is None:
        os.kill(child, signal.SIGKILL)
        os.waitpid(child, 0)
        os._exit(TIMED_OUT)
    os._exit(1 if os.waitstatus_to_exitcode(status) else 0)


def _no_gains() -> None:
    """Nothing started from here on can have more rights, and what rights the new namespaces gave are dropped."""
    _check(_prctl(_NO_NEW_PRIVS, 1))
    _check(_libc.capset(struct.pack("<Ii", 0x20080522, 0), bytes(24)))


def _mount(source: str, target: str, kind: str | None = None, flags: int = 0) -> None:
    _check(_libc.mount(source.encode(), target.encode(), kind.encode() if kind else None, ctypes.c_ulong(flags), None))


def _read_only(target: str, below: bool = True) -> None:
    """Read-only and without set-user-ID programs, with everything mounted below it."""
    attributes = struct.pack("QQQQ", 0x1 | 0x2, 0, 0, 0)
    _check(_libc.syscall(ctypes.c_long(_MOUNT_SETATTR), ctypes.c_int(-100), target.encode(), ctypes.c_uint(0x8000 if below else 0), attributes,
                         ctypes.c_size_t(len(attributes))))


def _needed() -> list[str]:
    """What the reader may see, shortest path first. A folder that holds an .env is never in it."""
    program = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    paths = {p for p in (*_SYSTEM, program, *map(os.path.abspath, sys.path))
             if os.path.exists(p) and not os.path.exists(os.path.join(p, ".env"))}
    return [p for p in sorted(paths) if not any(p.startswith(other.rstrip("/") + "/") for other in paths if other != p)]


def _private_files(job: Path) -> None:
    """A new root with only what reading needs, all of it read-only but the job folder. The old root is let go."""
    if _PIVOT_ROOT is None:
        raise OSError("this processor is not known")
    _mount("none", "/", None, _MS_REC | _MS_PRIVATE)
    base = "/proc"                # any folder would do. This one always exists, and nothing below it is needed
    _mount("none", base, "tmpfs")
    try:
        for path in _needed():
            target = base + path
            if path in _SYSTEM and os.path.islink(path):
                os.makedirs(os.path.dirname(target), exist_ok=True)
                os.symlink(os.readlink(path), target)
                continue
            if os.path.isdir(path):
                os.makedirs(target, exist_ok=True)
            else:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                open(target, "w").close()
            _mount(path, target, None, _MS_BIND | _MS_REC)
            _read_only(target)
        os.makedirs(base + str(job), exist_ok=True)
        _mount(str(job), base + str(job), None, _MS_BIND)
        _read_only(base, below=False)
        os.chdir(base)
        _check(_libc.syscall(ctypes.c_long(_PIVOT_ROOT), b".", b"."))
    except OSError:
        os.chdir(job)
        _libc.umount2(base.encode(), _MNT_DETACH)
        raise
    _check(_libc.umount2(b".", _MNT_DETACH))
    os.chdir(job)


def landlock(job: Path) -> bool:
    """Only the job folder may be written, and no folder beside it opened. False where the kernel does not have it."""
    abi = _libc.syscall(ctypes.c_long(_LANDLOCK_CREATE), None, ctypes.c_size_t(0), ctypes.c_uint(1))
    if abi < 1:
        return False
    # Every right over files this kernel knows: 13 at first, then moving between folders, cutting short, and device control.
    everything = (1 << (13 if abi == 1 else 14 if abi == 2 else 15 if abi < 5 else 16)) - 1
    rules = _libc.syscall(ctypes.c_long(_LANDLOCK_CREATE), struct.pack("Q", everything), ctypes.c_size_t(8), ctypes.c_uint(0))
    if rules < 0:
        return False
    read, of_a_file = 0b1101, 0b111 | 1 << 14 | 1 << 15          # run, read and list; and the rights that a file can have
    open_to = dict.fromkeys(_needed(), read) | {"/dev/null": 0b110, str(job): everything}
    try:
        for path, rights in open_to.items():
            fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            try:
                rights &= everything if os.path.isdir(path) else everything & of_a_file
                _check(_libc.syscall(ctypes.c_long(_LANDLOCK_ADD), ctypes.c_int(rules), ctypes.c_int(1),
                                     struct.pack("=Qi", rights, fd), ctypes.c_uint(0)))
            finally:
                os.close(fd)
        _check(_libc.syscall(ctypes.c_long(_LANDLOCK_RESTRICT), ctypes.c_int(rules), ctypes.c_uint(0)))
        return True
    except OSError:
        return False
    finally:
        os.close(rules)
