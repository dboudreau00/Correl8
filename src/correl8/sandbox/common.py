from __future__ import annotations

import datetime as dt
import re

#: Control characters, those that turn the direction of a line, and those that take no place on a page. Tab and line feed are not among them.
#: The one list for names, titles and reports: what is missing from it makes two different names print the same.
UNSEEN = ("\x00-\x08\x0b-\x1f\x7f-\x9f\xad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u2028-\u202e\u2060-\u206f\u2800\u3164\ufe00-\ufe0f\ufeff\uffa0"
          "\ufff0-\ufffb\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff")
_NO_NAME = re.compile(f"[\t\n{UNSEEN}]")


class Unreadable(Exception):
    """Something a person can be told about the file."""


def wide(head: bytes) -> str | None:
    """The encoding a mark at the start names, when it takes more than one byte for each letter. UTF-32 first: its mark begins like UTF-16's."""
    return "utf-32" if head[:4] in (b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff") else "utf-16" if head[:2] in (b"\xff\xfe", b"\xfe\xff") else None


def decode(data: bytes) -> str:
    if code := wide(data[:4]):
        return data.decode(code, "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Older Russian-language logs are usually windows-1251.
        text = data.decode("cp1251", "replace")
        # Read that way, Russian comes out as whole words. Accented Latin text gives stray letters inside Latin words.
        cyrillic = len(re.findall("[\u0400-\u04ff]", text))
        words = sum(map(len, re.findall("[\u0400-\u04ff]{3,}", text)))
        return text if words * 2 > cyrillic else data.decode("latin-1")


def clean_name(name: str, limit: int = 200) -> str:
    """A name or path as inert text: no control or direction-changing characters."""
    return _NO_NAME.sub("\ufffd", name)[:limit]


def iso(value: dt.datetime | None) -> str | None:
    if value is None:
        return None
    value = _aware(value)
    return value.astimezone(dt.UTC).isoformat() if value else None


_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%y %H:%M",
            "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%y %H:%M", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M",
            "%b %d %Y %H:%M:%S", "%b %d %Y %H:%M", "%d %b %Y %H:%M:%S", "%d %b %Y %H:%M", "%d.%m.%Y", "%d/%m/%Y")


def zoned(text) -> bool:
    """Whether a timestamp says which zone it is in. A count of seconds does."""
    text = str(text).strip().strip("[]()")
    return re.fullmatch(r"\d{10}(\.\d+)?|\d{13}", text) is not None or re.search(r"(?:\d[Zz]|[+-]\d\d:?\d\d)$", text) is not None and ":" in text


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


def _aware(value: dt.datetime) -> dt.datetime | None:
    """None for a time so close to the first or the last year that its zone takes it out of the calendar."""
    value = value if value.tzinfo else value.replace(tzinfo=dt.UTC)
    try:
        value.astimezone(dt.UTC)
    except OverflowError:
        return None
    return value


#: What opens a block, and what closes it. Looked for one after the other and not by one pattern: each opening without an end
#: would send that pattern through the rest of the text again, and a page of them would take hours.
_BLOCKS = [(re.compile(a, re.I), re.compile(b, re.I)) for a, b in (
    (r"-----BEGIN PGP", r"-----END PGP [A-Z ]{1,60}-----"), (r"```", r"```"),
    *((rf"\[{tag}\b[^\]]{{0,500}}\]", rf"\[/{tag}\]") for tag in ("quote", "code", "spoiler")))]
_URL = re.compile(r"\b(?:https?|tg|xmpp|mailto|magnet)://?\S+|\bwww\.\S+", re.I)
_LONG = re.compile(r"\b(?=\w*\d)[\w+/=-]{24,}\b")        # keys, hashes and addresses
_SIGNATURE = re.compile(r"\n(?:-- ?|_{5,}|={5,}|-{5,})\n.*\Z", re.S)


def _without(text: str, opening: re.Pattern, closing: re.Pattern) -> str:
    out, at = [], 0
    while (a := opening.search(text, at)) and (b := closing.search(text, a.end())):
        out += [text[at:a.start()], " "]
        at = b.end()
    return "".join(out) + text[at:]


def own_words(text: str) -> str:
    """What the writer typed, without what they quoted, pasted or sign off with."""
    for opening, closing in _BLOCKS:
        text = _without(text, opening, closing)
    text = _SIGNATURE.sub("", text)
    text = "\n".join(line for line in text.split("\n") if not line.lstrip().startswith(">"))
    return _LONG.sub(" ", _URL.sub(" ", text)).strip()
