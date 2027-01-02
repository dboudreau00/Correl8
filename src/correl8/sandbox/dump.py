"""Archives and dumps: keep only what concerns one actor.

The file is walked in memory. Nothing in it is written to disk under its own name, so a hostile path has nowhere to
go. Rows that match the actor's identifiers are returned with secrets masked. Everything else is counted and dropped.
"""
from __future__ import annotations

import bz2
import errno
import gzip
import hashlib
import io
import lzma
import re
import tarfile
import tempfile
import time
import zipfile
from collections.abc import Iterator

from correl8.sandbox.common import Unreadable, clean_name, decode, wide
from correl8.sandbox.masking import label, mask

MAX_FILES, MAX_BYTES, MAX_RATIO, MAX_DEPTH = 50_000, 8 * 1024 ** 3, 300, 3
MAX_MATCHES, MAX_LINE, MAX_ENTRY = 5000, 4000, 16

#: A line is read in pieces this long, so one endless line cannot fill memory. Each piece begins with the end of the one
#: before, and a match near a seam is taken from the piece that shows what stands on both sides of it.
PIECE, SEAM = 1024 * 1024, 4096
#: Around a match in a line that is too long to keep: this much on each side, or less where its own row ends.
AROUND = 1500
MAX_KEPT = 20_000_000           # characters, all matches together
_BETWEEN = re.compile(r"[)}\]]\s{0,3},\s{0,3}(?=[({\[])")
_ENTRY = re.compile(r"\s*[\"']?([^\W\d][\w /.\-]{0,30}?)[\"']?\s*[:=]\s*\S")

BOMB = "A file inside expands far more than a real one would. It looks like an archive bomb."


class Bomb(Unreadable):
    """One file inside that expands without end. The others are still read."""


class Limits:
    def __init__(self, seconds: float = 600):
        self.files = self.bytes = 0
        # Short of the time the reader is given, so that what was found is handed over and not lost with the reader.
        self.until = time.monotonic() + seconds - min(30, seconds / 4)

    def time(self) -> None:
        if time.monotonic() > self.until:
            raise Unreadable("Reading it took too long and stopped. What was found until then is kept.")

    def add(self, size: int) -> None:
        self.time()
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
            raise Bomb(BOMB)
        buffer[:len(data)] = data
        return len(data)


def read(path: str, params: dict) -> dict:
    needles, skipped = _needles(params["needles"])
    if not needles:
        raise Unreadable("Add at least one identifier or a handle of four or more characters to the profile first. "
                         "The dump is searched for those and nothing else is kept.")
    pattern = re.compile("|".join(f"(?P<n{i}>{_bounded(n)})" for i, (n, _) in enumerate(needles)), re.I)
    listing, files, lines, matches, kept, truncated, stopped = [], {}, 0, 0, 0, False, None
    limits, size = Limits(params.get("seconds") or 600), _size(path)
    near = _near([n.lower() for n, _ in needles])
    with open(path, "rb") as f:
        try:
            for name, stream, note in _walk(params.get("filename") or "dump", f, size, limits, 0, params.get("password")):
                entry = {"path": clean_name(name, 400), "note": note}
                listing.append(entry)
                if stream is None:
                    continue
                found, count, total = [], 0, 0
                try:
                    for number, row, context, shared in _rows(stream, pattern, near, entry, limits):
                        count = number
                        if row is None:
                            continue
                        total += 1
                        if matches < MAX_MATCHES and kept < MAX_KEPT:
                            hit = next(k for k, v in pattern.search(row).groupdict().items() if v)
                            found.append({"line": number, "text": mask(context or row, pattern), "needle": needles[int(hit[1:])][1],
                                          "shared": shared})
                            matches += 1
                            kept += len(found[-1]["text"])
                        else:
                            truncated = True
                except Unreadable as exc:
                    stopped, entry["note"] = exc, "not read to its end"
                entry.update(lines=count, matches=total)
                lines += count
                if found:
                    stream.seek(0)          # the file itself, so that one of our own exports is known inside any archive
                    entry["sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
                    files.setdefault(entry["path"], []).extend(found)       # an archive may hold two files of one name
                if stopped:
                    break
        except Unreadable as exc:
            stopped = exc
    bomb = next((e["note"] for e in listing if e["note"] == BOMB), None)
    if (stopped or bomb) and not matches:
        raise stopped or Bomb(bomb)
    if stopped:                       # what was found before is worth having, and must not pass for everything
        listing.append({"path": clean_name(params.get("filename") or "dump", 400), "note": str(stopped)})
        truncated = True
    return {"listing": listing[:MAX_FILES], "files": files, "lines": lines,
            "matched": sum(e.get("matches", 0) for e in listing), "skipped": skipped, "truncated": truncated,
            "needles": [name for _, name in needles]}


def _near(lows: list[str]):
    """Whether a text may hold one of the identifiers: much quicker than the pattern, which is only asked when this says so."""
    def near(text: str) -> bool:
        if not text.isascii():
            return True                # case has too many forms outside ASCII to fold them here
        low = text.lower()
        return any(n in low for n in lows)
    return near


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
        if not 4 <= len(text) <= SEAM // 2:
            skipped.append(text)             # "bob" would match half the dump, and nothing longer is a name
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
        except Exception:  # noqa: BLE001 - a damaged directory fails in more ways than zipfile names
            yield name, None, "damaged archive"
            return
        for info in z.infolist():
            if info.is_dir() and not info.file_size:        # a name that ends in a slash can hold something all the same
                continue
            path = f"{name}/{info.filename}"
            try:
                with z.open(info, pwd=password.encode() if password else None) as raw:
                    yield from _inner(path, raw, info.compress_size, limits, depth, password)
            except Exception as exc:  # noqa: BLE001 - whatever is wrong with one file, the others are still read
                yield path, None, _damage(exc, strange=info.compress_type == 99)
        return
    opener = {b"\x1f\x8b": gzip.open, b"BZ": bz2.open}.get(head[:2]) or (lzma.open if head == b"\xfd7zXZ\x00" else None)
    if opener and depth < MAX_DEPTH:
        try:
            with opener(source) as raw:
                inner = re.sub(r"(?i)\.(gz|bz2|xz|tgz)$", "", name)
                yield from _inner(inner, raw, packed, limits, depth, password)
        except Exception as exc:  # noqa: BLE001
            note = _damage(exc)
            yield name, None, note if note == BOMB else "damaged archive"
        return
    if head.startswith((b"7z\xbc\xaf", b"Rar!")):
        yield name, None, "7z and RAR are not read. Repack it as ZIP"
        return
    if depth < MAX_DEPTH and _is_tar(source):
        opened = False
        try:
            with tarfile.open(fileobj=source, mode="r:") as t:
                opened = True
                for member in t:
                    if member.isfile() and (raw := t.extractfile(member)):
                        yield from _inner(f"{name}/{member.name}", raw, max(member.size, 1), limits, depth, password)
            return
        except Exception as exc:  # noqa: BLE001
            note = _damage(exc)
            if opened:
                yield name, None, note if note == BOMB else "damaged archive, read up to the damage"
                return
            source.seek(0)                  # five letters in the right place do not make an archive: it is searched as it is
    yield name, source, ""


def _damage(exc: Exception, strange: bool = False) -> str:
    """What to say of a file that could not be read. What stops the whole reading goes on up."""
    if isinstance(exc, Bomb):
        return BOMB
    if isinstance(exc, Unreadable):
        raise exc
    if strange:                             # WinZip's AES
        return "locked in a way that is not read. Repack it as an ordinary ZIP"
    return "locked with a password" if isinstance(exc, RuntimeError) and not isinstance(exc, NotImplementedError | RecursionError) \
        else "damaged or unsupported"


def _inner(path, raw, packed, limits, depth, password):
    """A file from inside an archive. Spooled first, because reading an archive needs to seek."""
    with tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024) as spool:
        bounded = Bounded(raw, packed, limits)
        try:
            while chunk := bounded.read(1024 * 1024):
                spool.write(chunk)
        except OSError as exc:
            if exc.errno not in (errno.EFBIG, errno.ENOSPC):
                raise
            yield path, None, "too large to be read"        # this one only: the files after it are read
            return
        spool.seek(0)
        yield from _walk(path, spool, packed, limits, depth + 1, password)


def _is_tar(source) -> bool:
    source.seek(257)
    magic = source.read(5)
    source.seek(0)
    return magic == b"ustar"


def _rows(stream, pattern, near, entry, limits) -> Iterator[tuple[int, str | None, str | None, bool]]:
    """(line number, matching line or None, the entry around it, whether other rows stand on the same line). An entry is lines that read "Label: value" up to the one
    where a label comes back, which is how one victim or one account is written out."""
    head = stream.read(4096)
    stream.seek(0)
    code = wide(head[:4])
    if b"\x00" in head and not code:
        entry["note"] = "not text, not searched"
        return
    block: list[str] = []
    names: set[str] = set()
    hits: list[tuple[int, str]] = []
    number = 0
    for number, text, start, goes_on in _pieces(stream, code):
        if not number % 4096:
            limits.time()
        line = text if goes_on else text.rstrip("\r\n")
        whole = not start and not goes_on
        hit = near(line) and any(True for _ in _matches(line, pattern, start, goes_on))
        name = m[1].lower() if whole and (len(line) <= MAX_LINE or not hit) and (m := _ENTRY.match(line)) else None
        if name is None or name in names or len(block) >= MAX_ENTRY:
            yield from _entry(block, hits, pattern)
            block, names, hits = [], set(), []
        if name is not None:
            block.append(line[:MAX_LINE])
            names.add(name)
            if hit:
                hits.append((number, line))
        elif hit:
            until = 0
            for m in _matches(line, pattern, start, goes_on):
                if m.start() >= until:
                    row, until = _around(line, m, bool(start), goes_on)
                    yield number, row, None, len(row) < len(line.strip())
    yield from _entry(block, hits, pattern)
    yield number, None, None, False


def _entry(block: list[str], hits: list[tuple[int, str]], pattern) -> Iterator[tuple[int, str, str | None, bool]]:
    """One match for an entry with labels that are known. In a list of names and passwords each line stands alone."""
    if not hits:
        return
    known = sum(label(m[1]) is not None and not pattern.search(m[1]) for line in block if (m := _ENTRY.match(line)))
    if known * 2 >= len(block):
        yield *hits[0], "\n".join(block), False
    else:
        for number, line in hits:
            yield number, line, None, False


def _matches(text: str, pattern, start: int, goes_on: bool) -> Iterator[re.Match]:
    """The matches this piece of a line answers for: not those the piece before it or after it sees better."""
    first, last = SEAM if start else 0, len(text) - SEAM if goes_on else len(text) + 1
    return (m for m in pattern.finditer(text) if first <= m.start() < last)


def _around(text: str, m: re.Match, before: bool, after: bool) -> tuple[str, int]:
    """The row a match stands in, and where it ends. Rows that share one line, as in an SQL dump or a JSON export, are taken
    apart, so nobody else's comes along. What is cut off is marked."""
    low, high = max(0, m.start() - AROUND), min(len(text), m.end() + AROUND)
    rows = list(_BETWEEN.finditer(text, low, m.start()))
    following = _BETWEEN.search(text, m.end(), high)
    begin, end = rows[-1].end() if rows else low, following.start() + 1 if following else high
    if len(text) <= MAX_LINE and not before and not after:
        begin, end = begin if rows else 0, end if following else len(text)
    cut_before, cut_after = not rows and (begin > 0 or before), not following and (end < len(text) or after)
    if cut_before and (space := re.compile(r"[\s,;|]").search(text, begin, m.start())):
        begin = space.end()
    return ("…" if cut_before else "") + text[begin:end].strip() + ("…" if cut_after else ""), end


def _pieces(stream, code: str | None) -> Iterator[tuple[int, str, int, bool]]:
    """(line number, text, where in its line the text starts, whether the line goes on after it)."""
    feed = io.TextIOWrapper(stream, code, errors="replace", newline="\n") if code else stream
    number, before, start, left = 1, "", 0, b""
    try:
        while True:
            data = feed.readline(PIECE)
            goes_on = len(data) >= PIECE and data[-1:] not in ("\n", b"\n")
            if not code:
                data = left + data
                data, left = _whole(data) if goes_on else (data, b"")
                data = decode(data)
            if not data and not before:
                return
            text = before + data
            yield number, text, start, goes_on
            if goes_on:
                before = text[-2 * SEAM:]
                start += len(text) - len(before)
            else:
                number, before, start = number + 1, "", 0
    finally:
        if code:
            feed.detach()


def _whole(data: bytes) -> tuple[bytes, bytes]:
    """Cut before a UTF-8 character that is not all there yet: with half of one, a whole piece would be read as something else."""
    for back in range(1, min(4, len(data)) + 1):
        if data[-back] >= 0xC0:
            need = 2 if data[-back] < 0xE0 else 3 if data[-back] < 0xF0 else 4
            return (data[:-back], data[-back:]) if need > back else (data, b"")
        if data[-back] < 0x80:
            break
    return data, b""
