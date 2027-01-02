"""The text inside a document, for search and identifier extraction. Nothing is rendered."""
from __future__ import annotations

import re
import zipfile

from correl8.sandbox.common import Unreadable, decode, wide

LIMIT = 2_000_000
#: The first bytes of the pictures that sandbox/image.py opens, and the start of a Telegram export: one chat, or all of them.
_PICTURE = re.compile(rb"\x89PNG\r\n|\xff\xd8\xff|GIF8[79]a|RIFF....WEBP|BM.{4}\x00\x00\x00\x00", re.S).match
_TELEGRAM = re.compile(r'\s*\{(?=.{0,3000}"messages"\s*:\s*\[)(?=.{0,3000}"type"\s*:\s*"(?:\w+_(?:chat|group|supergroup|channel)|saved_messages)")', re.S)


def read(path: str, params: dict) -> dict:
    more = False
    with open(path, "rb") as f:
        head = f.read(8)
    if head.startswith(b"%PDF"):
        kind, (text, more) = "pdf", _pdf(path)
    elif head.startswith(b"PK\x03\x04"):
        kind, text = ("docx", _docx(path)) if _office(path) else ("zip", "")
    else:
        with open(path, "rb") as f:
            data = f.read(LIMIT * 4)
            more = bool(f.read(1))
        if _PICTURE(data):
            return {"kind": "binary", "text": "", "looks_like": "IMAGE"}
        if b"\x00" in data[:4096] and not wide(data[:4]):
            return {"kind": "binary", "text": "", "looks_like": None}
        kind, text = "text", decode(data)
        if text.lstrip()[:200].lower().startswith(("<!doctype html", "<html", "<?xml")) or "</div>" in text[:20000]:
            kind, text = "html", strip_html(text)
    other = "CHAT" if kind == "text" and _TELEGRAM.match(text[:4000]) else "DUMP" if kind == "zip" else None
    return {"kind": kind, "text": text[:LIMIT].replace("\x00", ""), "looks_like": other, "cut": more or len(text) > LIMIT}


def strip_html(text: str) -> str:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(text, "html.parser")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    return "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())


def _pdf(path: str) -> tuple[str, bool]:
    from pypdf import PdfReader
    reader = PdfReader(path)
    if reader.is_encrypted and not reader.decrypt(""):
        raise Unreadable("That PDF is locked with a password.")
    out, size = [], 0
    for page in reader.pages[:2000]:
        out.append(page.extract_text() or "")
        size += len(out[-1])
        if size > LIMIT:
            break
    return "\n".join(out), len(out) < len(reader.pages)


def _office(path: str) -> bool:
    """A document in a ZIP says so inside. Any other ZIP is an archive."""
    with zipfile.ZipFile(path) as z:
        return not {"[Content_Types].xml", "word/document.xml"}.isdisjoint(z.namelist())


def _docx(path: str) -> str:
    from bs4 import BeautifulSoup
    with zipfile.ZipFile(path) as z:
        try:
            info = z.getinfo("word/document.xml")
        except KeyError:
            return ""
        if info.file_size > 100_000_000:
            raise Unreadable("That document unpacks to more than its reader is allowed.")
        soup = BeautifulSoup(z.read(info), "html.parser")
    return "\n".join("".join(t.get_text() for t in p.find_all("w:t")) for p in soup.find_all("w:p"))
