"""Conversations into messages: Telegram exports, chat logs, spreadsheets, saved forum threads."""
from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter

from correl8.sandbox.common import Unreadable, clean_name, decode, iso, own_words, parse_time, zoned

LIMIT, ROOM = 200_000, 180_000_000          # messages, and bytes in all of them together
LONGEST, FILE = 50_000, 400_000_000         # letters of one message, and bytes of the file
UTC = "Times carry no zone and were read as UTC."


def read(path: str, params: dict) -> dict:
    with open(path, "rb") as f:
        text = decode(f.read(FILE))
        more = bool(f.read(1))
    start = text.lstrip()[:1]
    notes: list[str] = []
    lost: Counter = Counter()           # entries without a word, and messages whose picture or file is not in the text
    if start == "{" or start == "[" and re.match(r"\s*\[\s*[\[{\]]", text):      # "[2026-03-01 10:00] name:" is a log
        kind, messages = _json(text, notes, lost)
    elif start == "<" or "</div>" in text[:50000]:
        kind, messages = _html(text, notes, lost)
    else:
        kind, messages = _csv(text, lost)
        if not messages:
            lost.clear()
            kind, messages = _log(text, notes, lost)
    if not messages:
        raise Unreadable("No messages were found. Correl8 reads Telegram JSON exports, chat logs, CSV, and saved "
                         "XenForo or MyBB threads.")
    if more:
        notes.append("The file is larger than 400 MB. What comes after that was not read.")
    if lost["local"] and UTC not in notes:
        notes.append(UTC)
    if n := sum(m.pop("cut") for m in messages):
        notes.append(f"{n:,} message{' is' if n == 1 else 's are'} longer than {LONGEST:,} letters. Only the first {LONGEST:,} of each are kept here.")
    if n := lost["empty"]:
        notes.append("1 entry without words was left out, such as a picture, a file or somebody joining." if n == 1 else
                     f"{n:,} entries without words were left out, such as pictures, files and people joining.")
    if n := lost["files"]:
        notes.append(f"{n:,} message{' has' if n == 1 else 's have'} a picture or a file beside the words. It is not shown.")
    if len(messages) > LIMIT:
        notes.append(f"Only the first {LIMIT:,} messages were kept.")
    messages, room = messages[:LIMIT], ROOM
    for i, m in enumerate(messages):
        m["seq"] = i
        room -= len(json.dumps(m, ensure_ascii=False).encode("utf-8", "replace")) + 2
        if room < 0:
            notes.append(f"It holds more text than is kept. Only the first {i:,} messages were kept.")
            messages = messages[:i]
            break
    untimed = sum(m["at"] is None for m in messages)
    if untimed:
        notes.append(f"{untimed:,} messages carry no full date.")
    return {"kind": kind, "messages": messages, "notes": notes}


def _message(speaker, body, at=None, key=None, ref=None, reply=None, clean=None, forwarded=None) -> dict:
    speaker = clean_name(str(speaker or "").strip(), 200) or "(unknown)"
    body = str(body).replace("\x00", "")
    body, cut = body[:LONGEST], len(body) > LONGEST
    return {"cut": cut, "speaker": speaker, "key": clean_name(str(key), 200) if key else speaker.lower(), "at": iso(at),
            "body": body, "clean": own_words(body) if clean is None else clean, "ref": ref, "reply": reply,
            "forwarded_from": forwarded and clean_name(forwarded, 200)}


# -- JSON -----------------------------------------------------------------------------------------------------

def _json(text: str, notes: list[str], lost: Counter):
    data = json.loads(text)
    if isinstance(data, dict) and isinstance(data.get("chats"), dict):
        chats = data["chats"].get("list", [])
        notes.append(f"The export holds {len(chats)} chats. They were read as one, in order.")
        # Numbers begin again in each chat, so an answer is looked for in its own.
        return "telegram", [m for n, c in enumerate(chats) for m in _telegram(c, lost, f"{n}:" if len(chats) > 1 else None)]
    if isinstance(data, dict) and isinstance(data.get("messages"), list):
        first = next((m for m in data["messages"] if isinstance(m, dict)), {})
        if "from_id" in first or "date_unixtime" in first or first.get("type") in ("message", "service"):
            return "telegram", _telegram(data, lost)
        data = data["messages"]
    if isinstance(data, list):
        return "json", _rows([r for r in data if isinstance(r, dict)], lost)
    raise Unreadable("That JSON is not a chat Correl8 knows.")


def _telegram(chat: dict, lost: Counter, place: str | None = None) -> list[dict]:
    out = []
    within = lambda id_: id_ if place is None or id_ is None else f"{place}{id_}"  # noqa: E731
    for m in chat.get("messages", []):
        if not isinstance(m, dict) or m.get("type") != "message":
            lost["empty"] += 1
            continue
        parts = m.get("text", "")
        parts = [parts] if isinstance(parts, str) else parts
        parts = [p if isinstance(p, str | dict) else str(p) for p in parts] if isinstance(parts, list) else [str(parts)]
        plain = "".join(p if isinstance(p, str) else str(p.get("text", "")) for p in parts)
        if not plain.strip():
            lost["empty"] += 1
            continue
        lost["files"] += bool(m.get("photo") or m.get("file"))
        # Forwarded words are somebody else's. So are quotes and code inside a message.
        source = str(m.get("forwarded_from") or "").strip() or "(unknown)" if "forwarded_from" in m or "forwarded_from_id" in m else None
        typed = "" if source else "".join(
            p if isinstance(p, str) else (str(p.get("text", "")) if p.get("type") in (
                "bold", "italic", "underline", "strikethrough", "spoiler", "plain", "mention_name", "custom_emoji") else " ")
            for p in parts)
        at = parse_time(m.get("date_unixtime") or m.get("date") or "")
        lost["local"] += at is not None and not zoned(m.get("date_unixtime") or m.get("date"))      # the clock of whoever exported it
        out.append(_message(m.get("from") or "(deleted account)", plain, at, m.get("from_id"), within(m.get("id")),
                            within(m.get("reply_to_message_id")), own_words(typed), source))
    return out


# -- tables ---------------------------------------------------------------------------------------------------

_COLUMNS = {"speaker": ("speaker", "author", "from", "nick", "nickname", "user", "username", "sender", "handle", "name"),
            "body": ("message", "text", "body", "content", "msg", "post"),
            "at": ("timestamp", "datetime", "date", "time", "sent_at", "posted_at", "created_at"),
            "key": ("user_id", "uid", "author_id", "sender_id", "from_id"),
            "ref": ("message_id", "id", "post_id", "msg_id"), "reply": ("reply_to", "reply_to_id", "parent_id")}


def _rows(rows: list[dict], lost: Counter) -> list[dict]:
    if not rows:
        return []
    have = {str(k).strip().lower(): k for k in rows[0]}
    pick = {field: next((have[n] for n in names if n in have), None) for field, names in _COLUMNS.items()}
    if not pick["speaker"] or not pick["body"]:
        return []
    get = lambda r, f: r.get(pick[f]) if pick[f] else None  # noqa: E731
    said = [r for r in rows if str(get(r, "body") or "").strip()]
    lost["empty"] += len(rows) - len(said)
    lost["local"] += any(parse_time(get(r, "at") or "") and not zoned(get(r, "at")) for r in said)
    return [_message(get(r, "speaker"), get(r, "body"), parse_time(get(r, "at") or ""), get(r, "key"), get(r, "ref"),
                     get(r, "reply")) for r in said]


def _csv(text: str, lost: Counter):
    head = text.lstrip("\ufeff").split("\n", 1)[0].lower()
    if not any(c in head for c in ",;\t"):
        return "csv", []
    csv.field_size_limit(10_000_000)
    delimiter = max(",;\t", key=head.count)
    names = {h.strip().strip('"') for h in head.split(delimiter)}
    if not names & set(_COLUMNS["speaker"]) or not names & set(_COLUMNS["body"]):
        return "csv", []
    return "csv", _rows(list(csv.DictReader(io.StringIO(text.lstrip("\ufeff")), delimiter=delimiter)), lost)


# -- logs -----------------------------------------------------------------------------------------------------

_DATE = r"(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})"
_TIME = r"\d{1,2}:\d{2}(?::\d{2})?(?:\s?[AaPp]\.?[Mm]\.?)?"
_WHO = r"[^\s:<>\[\]][^:<>\[\]\n]{0,39}?"
_STAMPED = [re.compile(p) for p in (
    rf"^[\[(](?P<at>{_DATE}[,T ]+{_TIME})[\])]\s*<?(?P<who>{_WHO})>?\s*:\s?(?P<body>.*)$",
    rf"^[\[(]?(?P<at>{_DATE}[,T ]+{_TIME})[\])]?\s*<(?P<who>{_WHO})>\s?(?P<body>.*)$",
    rf"^(?P<at>{_DATE}[,T ]+{_TIME})\s+-\s+(?P<who>{_WHO}):\s(?P<body>.*)$",
    rf"^(?P<at>{_DATE}[,T ]+{_TIME})\s+(?P<who>[^\s:]{{1,40}}):\s(?P<body>.*)$",
    rf"^[\[(](?P<at>{_TIME})[\])]\s*<?(?P<who>{_WHO})(?:>\s*|:\s)(?P<body>.*)$")]
_BARE = [re.compile(rf"^<(?P<who>{_WHO})>\s?(?P<body>.*)$"), re.compile(r"^(?P<who>[^\s:]{1,32}):\s(?P<body>\S.*)$")]
_DAY = re.compile(rf"^(?:-+\s*)?(?:Conversation with .+? at |Session Start: |Day changed to )?(?P<day>{_DATE})\b[^:]*$")


def _log(text: str, notes: list[str], lost: Counter):
    lines = text.replace("\r\n", "\n").split("\n")
    sample = [line for line in lines[:4000] if line.strip()]
    counts = {p: sum(bool(p.match(line)) for line in sample) for p in _STAMPED + _BARE}
    pattern = max(_STAMPED, key=counts.get)
    if counts[pattern] < max(1, len(sample) * 0.1):
        pattern = max(_BARE, key=counts.get)
        if counts[pattern] < max(2, len(sample) * 0.4):
            return "log", []
    dates = [m["at"] for line in sample if (m := pattern.match(line)) and "at" in pattern.groupindex]
    month_first = _month_first(dates, notes)
    out, day = [], None
    for line in lines:
        if m := pattern.match(line):
            at = m.groupdict().get("at")
            stamp = parse_time(at if not at or re.match(_DATE, at) else f"{day} {at}" if day else "", month_first) if at else None
            out.append([m["who"].strip(), [m["body"]], stamp])
        elif (d := _DAY.match(line.strip())) and len(line) < 120:
            day = d["day"]
        elif out and line.strip():
            out[-1][1].append(line)
    if out and all(o[2] is None for o in out) and not dates:
        notes.append("The log has no times, so activity hours cannot be worked out.")
    elif out:
        notes.append(UTC)
    said = [o for o in out if "".join(o[1]).strip()]
    lost["empty"] += len(out) - len(said)
    return "log", [_message(who, "\n".join(body), at) for who, body, at in said]


def _month_first(dates: list[str], notes: list[str]) -> bool:
    pairs = [(int(m[1]), int(m[2])) for d in dates if d and (m := re.match(r"(\d{1,2})/(\d{1,2})/", d))]
    if not pairs or any(a > 12 for a, _ in pairs):
        return False
    if any(b > 12 for _, b in pairs):
        return True
    notes.append("Dates like 03/04 could be read two ways. They were read as day first.")
    return False


# -- saved forum threads --------------------------------------------------------------------------------------

def _html(text: str, notes: list[str], lost: Counter):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(text, "html.parser")
    out = []
    for post in soup.select("article.message[data-author]"):                      # XenForo 2
        body, when = post.select_one(".bbWrapper"), post.select_one("time[datetime]")
        if body is None:
            lost["empty"] += 1
            continue
        user = post.select_one(".message-name [data-user-id]")
        lost["local"] += when is not None and not zoned(when["datetime"])
        full = body.get_text("\n", strip=True)
        for quoted in body.select("blockquote, .bbCodeBlock, pre, code"):
            quoted.decompose()
        out.append(_message(post["data-author"], full, parse_time(when["datetime"]) if when else None,
                            user and f"uid:{user['data-user-id']}", clean=own_words(body.get_text("\n", strip=True))))
    if out:
        return "xenforo", out
    for post in soup.select("div.post"):                                           # MyBB
        body, who = post.select_one(".post_body"), post.select_one(".author_information strong a, .author_information a")
        if body is None or who is None:
            lost["empty"] += 1
            continue
        when, uid = post.select_one(".post_date"), re.search(r"uid=(\d+)|user-(\d+)", who.get("href", ""))
        full = body.get_text("\n", strip=True)
        for quoted in body.select("blockquote, .codeblock, .mycode_quote"):
            quoted.decompose()
        stamp = re.search(rf"{_DATE},?\s+{_TIME}", when.get_text(" ", strip=True)) if when else None
        out.append(_message(who.get_text(strip=True), full,
                            parse_time(stamp[0].replace("-", "/"), month_first=True) if stamp else None,
                            uid and f"uid:{uid[1] or uid[2]}", clean=own_words(body.get_text("\n", strip=True))))
    if out:
        notes.append("MyBB dates were read month first, its default.")
        lost["local"] += 1
        return "mybb", out
    from correl8.sandbox.text import strip_html
    return _log(strip_html(text), notes, lost)                                           # Pidgin's HTML logs
