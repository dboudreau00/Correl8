from __future__ import annotations

import datetime as dt
import re


class Unreadable(Exception):
    """Something a person can be told about the file."""


def decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Older Russian-language logs are usually windows-1251.
        text = data.decode("cp1251", "replace")
        cyrillic = sum("\u0400" <= c <= "\u04ff" for c in text)
        return text if cyrillic > len(text) * 0.15 else data.decode("latin-1")


def clean_name(name: str, limit: int = 200) -> str:
    """A name or path as inert text: no control or direction-changing characters."""
    return re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]", "\ufffd", name)[:limit]


def iso(value: dt.datetime | None) -> str | None:
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=dt.UTC)).astimezone(dt.UTC).isoformat()


_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%y %H:%M",
            "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%y %H:%M", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M",
            "%b %d %Y %H:%M:%S", "%b %d %Y %H:%M", "%d %b %Y %H:%M:%S", "%d %b %Y %H:%M", "%d.%m.%Y", "%d/%m/%Y")


def parse_time(text, month_first: bool = False) -> dt.datetime | None:
    """A timestamp in one of the shapes chat logs use. A time with no date is not enough. No zone means UTC."""
    text = re.sub(r"[\s,]+", " ", str(text).strip().strip("[]()")).strip()
    if re.fullmatch(r"\d{10}(\.\d+)?", text):
        return dt.datetime.fromtimestamp(float(text), dt.UTC)
    if re.fullmatch(r"\d{13}", text):
        return dt.datetime.fromtimestamp(int(text) / 1000, dt.UTC)
    try:
        return _aware(dt.datetime.fromisoformat(text))
    except ValueError:
        pass
    meridiem = re.search(r"\s?([AaPp])\.?[Mm]\.?$", text)
    if meridiem:
        text = f"{text[:meridiem.start()]} {meridiem[1].upper()}M"
    for f in _FORMATS:
        if month_first:
            f = f.replace("%d/%m", "%m/%d")
        if meridiem:
            f = f.replace("%H", "%I") + " %p"
        try:
            return _aware(dt.datetime.strptime(text, f))
        except ValueError:
            continue
    return None


def _aware(value: dt.datetime) -> dt.datetime:
    return value if value.tzinfo else value.replace(tzinfo=dt.UTC)


_QUOTE_BLOCKS = re.compile(r"\[(quote|code|spoiler)\b[^\]]*\].*?\[/\1\]", re.I | re.S)
_FENCES = re.compile(r"```.*?```", re.S)
_PGP = re.compile(r"-----BEGIN PGP.*?-----END PGP [A-Z ]+-----", re.S)
_URL = re.compile(r"\b(?:https?|tg|xmpp|mailto|magnet)://?\S+|\bwww\.\S+", re.I)
_LONG = re.compile(r"\b(?=\w*\d)[\w+/=-]{24,}\b")        # keys, hashes and addresses
_SIGNATURE = re.compile(r"\n(?:-- ?|_{5,}|={5,}|-{5,})\n.*\Z", re.S)


def own_words(text: str) -> str:
    """What the writer typed, without what they quoted, pasted or sign off with."""
    for pattern in (_PGP, _FENCES, _QUOTE_BLOCKS):
        text = pattern.sub(" ", text)
    text = _SIGNATURE.sub("", text)
    text = "\n".join(line for line in text.split("\n") if not line.lstrip().startswith(">"))
    return _LONG.sub(" ", _URL.sub(" ", text)).strip()
