"""Archives and dumps: keep only what concerns one actor.

The file is walked in memory. Nothing in it is written to disk under its own name, so a hostile path has nowhere to
go. Rows that match the actor's identifiers are returned with secrets masked. Everything else is counted and dropped.
"""
from __future__ import annotations

import bz2
import gzip
import io
import lzma
import re
import tarfile
import tempfile
import zipfile
from collections.abc import Iterator

from correl8.sandbox.common import Unreadable, clean_name, decode

MAX_FILES, MAX_BYTES, MAX_RATIO, MAX_DEPTH = 50_000, 8 * 1024 ** 3, 300, 3
MAX_MATCHES, MAX_LINE = 5000, 4000
MASK = "••••••"

_HIDDEN = r"pass(?:word|wd|phrase)?|pwd|pw|token|secret|cookie|session(?:id)?|api[_-]?key|auth|pin|cvv|seed|mnemonic|пароль"
_SECRET_FIELD = re.compile(rf"(?i)(\b(?:[\w-]*(?:{_HIDDEN})[\w-]*)[\"']?\s*[:=]\s*[\"']?)([^\"'\s,;}}][^\"',;}}\n]*)")
_LABELLED = re.compile(r"^\s*[\"']?[\w /-]{2,24}[\"']?\s*[:=]\s*\S")
_LOGIN = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


class Limits:
    def __init__(self):
        self.files = self.bytes = 0

    def add(self, size: int) -> None:
        self.bytes += size
        if self.bytes > MAX_BYTES:
            raise Unreadable("The archive unpacks to more than 8 GB, so reading stopped.")

    def file(self) -> None:
        self.files += 1
        if self.files > MAX_FILES:
            raise Unreadable(f"The archive holds more than {MAX_FILES:,} files, so reading stopped.")


class Bounded(io.RawIOBase):
    """Counts bytes as they are unpacked and stops at the ratio limit, whatever the archive claims about itself."""
    def __init__(self, source, packed: int, limits: Limits):
        self._s, self._limit, self._n, self._limits = source, max(packed, 1) * MAX_RATIO + 50 * 1024 * 1024, 0, limits

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        data = self._s.read(len(buffer))
        self._n += len(data)
        self._limits.add(len(data))
        if self._n > self._limit:
            raise Unreadable("A file inside expands far more than a real one would. It looks like an archive bomb.")
        buffer[:len(data)] = data
        return len(data)


def read(path: str, params: dict) -> dict:
    needles, skipped = _needles(params["needles"])
    if not needles:
        raise Unreadable("Add at least one identifier or a handle of four or more characters to the profile first. "
                         "The dump is searched for those and nothing else is kept.")
    pattern = re.compile("|".join(f"(?P<n{i}>{_bounded(n)})" for i, (n, _) in enumerate(needles)), re.I)
    listing, files, lines, matches, truncated = [], {}, 0, 0, False
    limits, size = Limits(), _size(path)
    with open(path, "rb") as f:
        for name, stream, note in _walk(params.get("filename") or "dump", f, size, limits, 0, params.get("password")):
            entry = {"path": clean_name(name, 400), "note": note}
            listing.append(entry)
            if stream is None:
                continue
            found, count, total = [], 0, 0
            for number, row, context in _rows(stream, pattern, entry):
                count = number
                if row is None:
                    continue
                total += 1
                if matches < MAX_MATCHES:
                    hit = next(k for k, v in pattern.search(row).groupdict().items() if v)
                    found.append({"line": number, "text": mask(context or row, pattern),
                                  "needle": needles[int(hit[1:])][1]})
                    matches += 1
                else:
                    truncated = True
            entry.update(lines=count, matches=total)
            lines += count
            if found:
                files[entry["path"]] = found
    return {"listing": listing[:MAX_FILES], "files": files, "lines": lines,
            "matched": sum(e.get("matches", 0) for e in listing), "skipped": skipped, "truncated": truncated,
            "needles": [label for _, label in needles]}


def _size(path: str) -> int:
    import os
    return os.path.getsize(path)


def _needles(raw: list[dict]) -> tuple[list[tuple[str, str]], list[str]]:
    seen, keep, skipped = set(), [], []
    for n in raw:
        text = n["value"].strip()
        if text.lower() in seen:
            continue
        seen.add(text.lower())
        if len(text) < 4:
            skipped.append(text)             # "bob" would match half the dump
        else:
            keep.append((text, n["label"]))
    return keep[:400], skipped


def _bounded(text: str) -> str:
    return rf"(?<![\w]){re.escape(text)}(?![\w])" if text[0].isalnum() and text[-1].isalnum() else re.escape(text)


def _walk(name, source, packed, limits, depth, password) -> Iterator[tuple[str, object, str]]:
    """Every file inside, as (path, readable stream or None, note)."""
    limits.file()
    head = source.read(6)
    source.seek(0)
    if head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06"):
        if depth >= MAX_DEPTH:
            yield name, None, "nested too deep, not opened"
            return
        try:
            z = zipfile.ZipFile(source)
        except zipfile.BadZipFile:
            yield name, None, "damaged archive"
            return
        for info in z.infolist():
            if info.is_dir():
                continue
            path = f"{name}/{info.filename}"
            try:
                with z.open(info, pwd=password.encode() if password else None) as raw:
                    yield from _inner(path, raw, info.compress_size, limits, depth, password)
            except RuntimeError:
                yield path, None, "locked with a password"
            except (zipfile.BadZipFile, NotImplementedError, EOFError):
                yield path, None, "damaged or unsupported"
        return
    opener = {b"\x1f\x8b": gzip.open, b"BZ": bz2.open}.get(head[:2]) or (lzma.open if head == b"\xfd7zXZ\x00" else None)
    if opener and depth < MAX_DEPTH:
        try:
            with opener(source) as raw:
                inner = re.sub(r"(?i)\.(gz|bz2|xz|tgz)$", "", name)
                yield from _inner(inner, raw, packed, limits, depth, password)
        except (OSError, EOFError, lzma.LZMAError):
            yield name, None, "damaged archive"
        return
    if head.startswith((b"7z\xbc\xaf", b"Rar!")):
        yield name, None, "7z and RAR are not read. Repack it as ZIP"
        return
    if depth < MAX_DEPTH and _is_tar(source):
        with tarfile.open(fileobj=source, mode="r:") as t:
            for member in t:
                if member.isfile() and (raw := t.extractfile(member)):
                    yield from _inner(f"{name}/{member.name}", raw, max(member.size, 1), limits, depth, password)
        return
    yield name, source, ""


def _inner(path, raw, packed, limits, depth, password):
    """A file from inside an archive. Spooled first, because reading an archive needs to seek."""
    with tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024) as spool:
        bounded = Bounded(raw, packed, limits)
        while chunk := bounded.read(1024 * 1024):
            spool.write(chunk)
        spool.seek(0)
        yield from _walk(path, spool, packed, limits, depth + 1, password)


def _is_tar(source) -> bool:
    source.seek(257)
    magic = source.read(5)
    source.seek(0)
    return magic == b"ustar"


def _rows(stream, pattern, entry) -> Iterator[tuple[int, str | None, str | None]]:
    """(line number, matching line or None, the labelled block around it). A block is kept whole only when its lines
    read "Label: value", which is how one victim or one account is written out."""
    head = stream.read(4096)
    stream.seek(0)
    wide = head[:2] in (b"\xff\xfe", b"\xfe\xff")
    if b"\x00" in head and not wide:
        entry["note"] = "not text, not searched"
        return
    if wide:
        source = iter(decode(stream.read(200_000_000)).split("\n"))
    else:
        source = (decode(line[:MAX_LINE * 4]) for line in _lines(stream))
    block: list[str] = []
    hit_at = 0
    number = 0
    for number, line in enumerate(source, 1):
        line = line.rstrip("\r\n")[:MAX_LINE]
        labelled = bool(_LABELLED.match(line))
        if not labelled or len(block) >= 12:
            if hit_at:
                yield hit_at, _hit(block, pattern), "\n".join(block)
            block, hit_at = [], 0
        if labelled:
            block.append(line)
            if not hit_at and pattern.search(line):
                hit_at = number
        elif pattern.search(line):
            yield number, line, None
    if hit_at:
        yield hit_at, _hit(block, pattern), "\n".join(block)
    yield number, None, None


def _hit(block, pattern) -> str:
    return next(line for line in block if pattern.search(line))


def _lines(stream) -> Iterator[bytes]:
    """Lines, never longer than 1 MiB, so one endless line cannot fill memory."""
    while line := stream.readline(1024 * 1024):
        yield line


def mask(text: str, pattern) -> str:
    """Hide passwords, tokens and cookies. The real values never leave this process."""
    return "\n".join(_mask_line(line, pattern) for line in text.split("\n"))


def _mask_line(line: str, pattern) -> str:
    masked = _SECRET_FIELD.sub(lambda m: m[1] + MASK, line)
    if masked != line:
        return masked
    # login:password lists, with or without the site in front.
    for sep in ("\t", "|", ";", ":", ","):
        scheme = re.match(r"\s*[a-z][a-z0-9+.-]*://", line, re.I) if sep == ":" else None
        start = scheme.end() if scheme else 0
        parts = line[start:].split(sep)
        if len(parts) < 2 or len(parts) > 8:
            continue
        for i, part in enumerate(parts[:-1]):
            if _LOGIN.fullmatch(part.strip()) or pattern.fullmatch(part.strip()):
                return line[:start] + sep.join(parts[:i + 1] + [MASK] * (len(parts) - i - 1))
    return line
