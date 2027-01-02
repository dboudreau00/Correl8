"""A report put together by hand from a frozen version: chosen parts, and exhibits printed in full as appendices.

Its author picks what goes in, and picking can mislead. So the report says that it is a selection, names what was left out,
and keeps the register, the marks on doubtful claims and the scale whatever was picked. Everything comes from the version and
from what was frozen beside it (`versions.attachable`). What is read again, such as the text of an exhibit, is held to its frozen
hash. The live rows are asked for two things, and both only ever take away: whether an item still stands, and who is not a subject.
"""
from __future__ import annotations

import datetime as dt
import io
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor

from correl8 import access, exports, gates, ledger, reports, versions
from correl8.accounts import TLP, User
from correl8.db import Conn, all_rows, one, value
from correl8.errors import Refused, conflict, invalid, not_found
from correl8.jsonutil import plain
from correl8.vocab import LABELS

#: In the order they are printed, with the section of the claims each one holds.
STANDARD = {"SUMMARY": None, "KEY_JUDGEMENTS": None, "IDENTIFIERS": "OVERVIEW", "BRANDING": None, "TIMELINE": "ACTIVITY", "PAYMENTS": None, "GROUPS": "GROUPS",
            "CAPABILITY": "CAPABILITY", "STYLE": "STYLE", "ATTRIBUTION": "ATTRIBUTION", "GAPS": None}
EXTRA = {"BEHAVIOUR": "BEHAVIOUR", "IDEOLOGY": "IDEOLOGY", "IDENTITY": "IDENTITY", "REASONING": None, "NOTES": None, "SOURCES": None,
         "IMAGE_DETAILS": None, "REJECTED": None, "CUSTODY": None}
PARTS = STANDARD | EXTRA
ALWAYS = ["Cover with the label and the review", "What was left out", "Evidence register", "How to read the confidence scale"]

MOST_APPENDICES, MOST_MESSAGES, MOST_IN_ALL = 40, 500, 1000
#: Characters of one text at most and at least, of all texts together, of all messages together, and how far one message is cut
#: as there are more of them.
_TEXT, _SHORT, _WORDS, _CHATTER, _CUTS = 20_000, 5000, 200_000, 200_000, (4000, 1000, 200)
#: Custody rows printed. Mere looks go first when there are more.
_ROWS, _LOOKS = 200, ("ITEM_OPENED", "ITEM_IMAGE_SHOWN", "CHAT_READ", "ITEM_VERIFIED")
_OUTSIDE = "You are not cleared for this section."


# -- what there is to choose from -------------------------------------------------------------------------------

def _level(label: str) -> int:
    return TLP.index(label)


def _offered(conn: Conn, user: User, v: dict, content: dict, offer: dict | None) -> tuple[dict[str, dict], _Names]:
    """({id: item}, names): what this reader may attach, each under the stricter of its frozen label and the one it has now. One that
    is no longer accepted here is left out, and so is one above the reader, and neither is mentioned."""
    if offer is not None:
        frozen = offer["items"]
    else:       # from before this was kept: the exhibits, with what can be printed of them read now
        now = {r["id"]: r for r in plain(versions.attachable(conn, v["profile_id"], "RED", [e["id"] for e in content["exhibits"]]))}
        frozen = [e | {k: now[e["id"]][k] for k in ("branding", "chat", "shown", "read_sha256")} for e in content["exhibits"] if e["id"] in now]
    live = {str(r["id"]): r for r in all_rows(conn, """
        SELECT i.id, i.classification, left(coalesce(nullif(i.text_body, ''), i.description), 600) AS begins,
               ARRAY(SELECT s.speaker_key FROM chat_speaker s WHERE s.item_id = i.id AND s.incidental) AS incidental,
               i.derived->'chat'->'notes' AS notes, i.state IN ('LINKED', 'SEALED') AND i.purged_at IS NULL AS stands
          FROM item i WHERE i.id = ANY(%s::uuid[]) AND i.profile_id = %s""",
        ([i["id"] for i in frozen], v["profile_id"]))}
    out, chats = {}, []
    for i in frozen:
        now = live.get(i["id"])
        if now is None or _level(label := access.strictest(i["classification"], now["classification"])) > _level(user.clearance):
            continue
        # The notes of a version from before they were frozen are read now. They only add doubt.
        chat = i["chat"] and {"notes": now["notes"] or []} | i["chat"] | {
            "speakers": [s | {"incidental": s["incidental"] or s["key"] in now["incidental"]} for s in i["chat"]["speakers"]]}
        if chat:        # numbered as frozen, also where the chat itself has fallen since
            chats.append({"id": i["id"], "number": i["number"], "classification": i["classification"], "chat": chat})
        if now["stands"]:
            out[i["id"]] = i | {"classification": label, "chat": chat, "excerpt": " ".join(now["begins"].split())[:240]}
    return out, _Names(chats)


def _notes(conn: Conn, user: User, offer: dict | None) -> list[dict]:
    """Notes frozen with the version, without those their authors took back since."""
    notes = [n for n in (offer or {"notes": []})["notes"] if _level(n["classification"]) <= _level(user.clearance)]
    kept = {str(r["id"]) for r in all_rows(conn, "SELECT id FROM note WHERE id = ANY(%s::uuid[]) AND deleted_at IS NULL", ([n["id"] for n in notes],))}
    return [n for n in notes if n["id"] in kept]


def _approved(version: dict) -> bool:
    return any(r["kind"] == "INDEPENDENT" and r["decision"] == "APPROVED" for r in version["reviews"])


def _restricted(user: User, v: dict, version: dict, content: dict, part: str) -> tuple[int | None, str]:
    """(claims in it, why it cannot be chosen). Somebody without the clearance hears that, and not whether there is anything."""
    would_be = reports.select(content, [part] if part in reports.OPTIONAL else [], identity=part == "IDENTITY")
    if part not in user.sections or not versions.cleared(user, would_be["classification"], would_be["sections"]):
        return None, _OUTSIDE
    there = [c for c in would_be["claims"] if c["section"] == part]
    if v["purpose"] == "WORKING":
        return 0, "Never part of unfinished work."
    if part == "IDENTITY" and not content["include_identity"]:
        return 0, "This version was submitted without naming anybody."
    if part == "IDENTITY" and not _approved(version):
        return len(there), "Somebody else has to approve the version first."
    return len(there), "" if there else "This version holds none."


def _parts(user: User, v: dict, version: dict, content: dict, offer: dict | None, items: dict, notes: list) -> list[dict]:
    c = reports.select(content, (), identity=False)
    shut = "" if versions.cleared(user, c["classification"], c["sections"]) else "This version holds material you are not cleared for."
    inside = lambda section: sum(x["section"] == section for x in c["claims"])  # noqa: E731
    counts = {"KEY_JUDGEMENTS": len(c["key_judgements"]), "IDENTIFIERS": len(c["accounts"]) + len(c["aliases"]) + len(c["forums"] or ()), "BRANDING": len(c["branding"]),
              "TIMELINE": len(c["events"]) + inside("ACTIVITY"), "PAYMENTS": len(c["payments"] or ()), "GROUPS": len(c["relationships"]), "CAPABILITY": inside("CAPABILITY"),
              "STYLE": len(c["fingerprints"]), "ATTRIBUTION": len(c["hypotheses"]) + inside("ATTRIBUTION"), "NOTES": len(notes),
              "REJECTED": len(c["rejected"]),
              "IMAGE_DETAILS": sum(i["kind"] == "IMAGE" for i in items.values())}
    nothing = {"BRANDING": "" if "branding" in content else "This version is from before pictures were kept with it. Attach them instead.",
               "PAYMENTS": "" if "payments" in content else "This version is from before payments were kept with it.",
               "NOTES": "This version holds none." if offer else "This version is from before notes were kept with it.",
               "REJECTED": "This version holds none.", "IMAGE_DETAILS": "There is no picture to attach."}
    out = []
    for key in PARTS:
        count, why = _restricted(user, v, version, content, key) if key in access.RESTRICTED else (counts.get(key), "")
        if not count and not why:
            why = nothing.get(key, "")
        if shut:
            count, why = None, shut
        out.append({"key": key, "label": LABELS["report_part"][key], "group": "STANDARD" if key in STANDARD else "EXTRA",
                    "on": key in STANDARD and not why, "available": not why, "why": why, "needs_reason": key in access.RESTRICTED, "count": count})
    return out


def options(conn: Conn, user: User, version_id) -> dict:
    """ReportOptions. It lists titles and the first words of evidence, so it is a reading of it."""
    v = versions.open_version(conn, user, version_id)
    content = versions.content_of(conn, v)
    offer = versions.offer_of(conn, v, content)
    version, (items, names) = versions.shaped(conn, user, [v])[0], _offered(conn, user, v, content, offer)
    rests_on = {i["id"] for c in content["claims"] if _level(c["classification"]) <= _level(user.clearance)
                and (c["section"] not in access.RESTRICTED or c["section"] in user.sections) for i in c["items"] if i["role"] == "SUPPORTS"}
    ledger.record(conn, user, "REPORT_PLANNED", "version", v["id"], v["profile_id"], number=v["number"], shown=len(items))
    return {"parts": _parts(user, v, version, content, offer, items, _notes(conn, user, offer)), "fixed": ALWAYS,
            "appendices": [{"item_id": i["id"], **{k: i[k] for k in ("title", "kind", "state", "branding", "classification", "occurred_at", "captured_at", "excerpt")},
                            "has_image": i["shown"] is not None, "cited": i["id"] in rests_on,
                            "chat": i["chat"] and {"messages": i["chat"]["messages"], "speakers": [
                                s | {"mask": names.number(i, s) if names.hides(s) else None} for s in i["chat"]["speakers"]]}} for i in items.values()],
            "classification": v["classification"], "templates": templates(conn, user)}


# -- making one -------------------------------------------------------------------------------------------------

def make(conn: Conn, user: User, version_id, *, title: str, recipient: str = "", introduction: str = "", parts=(), reason: str | None = None,
         appendices=()) -> dict:
    """ReportRow. Call it inside `gates.remembering`. `appendices` are {item_id, note, chat}."""
    v = versions.open_version(conn, user, version_id)
    access.open_profile(conn, user, v["profile_id"], write=True)       # held until the report is stored
    v = versions.load(conn, version_id)
    if v["state"] not in ("COMPLETE", "WORKING"):
        raise conflict("Reports are made from a completed version, and this one is not complete.", [versions.may_review(user, v)["why"]])
    content = versions.content_of(conn, v)
    why = versions.outdated(conn, v, content)
    if why:
        raise conflict("The evidence under this version changed, so no new report can be made from it. Submit a new version.", why)
    gates.need_intact(conn, v["profile_id"])
    offer = versions.offer_of(conn, v, content)
    version, (items, names), notes = versions.shaped(conn, user, [v])[0], _offered(conn, user, v, content, offer), _notes(conn, user, offer)
    title, recipient, introduction, reason = (_line(title), _line(recipient), introduction.strip(), (reason or "").strip())
    for p in parts:
        access.need_section(user, p)
    asked = [a | {"item": items.get(str(a["item_id"]))} for a in appendices]
    named = [a for a in asked if a["chat"] and a["chat"]["show_incidental"]]
    wrong = _problems(_parts(user, v, version, content, offer, items, notes), title, parts, asked)
    restricted = [p for p in PARTS if p in parts and p in access.RESTRICTED]
    if (restricted or named) and len(reason) < 5:
        wrong.append("Say why " + " and ".join(["the restricted sections"] * bool(restricted) + ["the names of people who are not subjects"] * bool(named))
                     + " are included. The reason is printed and recorded.")
    if wrong:
        raise invalid("This report cannot be made as it was put together.", wrong)
    part = _selected(versions.with_reviews(conn, content), parts)
    chats, withheld = _transcripts(conn, asked, names), _withheld(conn, names, asked)
    room = max(_SHORT, min(_TEXT, _WORDS // max(1, len(asked) - len(chats))))
    part["appendices"] = [_appendix(conn, n, a, chats.get(n), "IMAGE_DETAILS" in parts, room) for n, a in enumerate(asked)]
    part["notes"] = notes if "NOTES" in parts else []
    _register(part, asked)
    for rows in ("appendices", "exhibits", "branding", "rejected"):
        part[rows] = [x | {"title": _without_names(x["title"], withheld)} for x in part[rows]]
    part["classification"] = versions.strictest_in(part)
    doubted, kept = _doubted(content), _doubted(part)
    made = {"title": title, "recipient": recipient, "introduction": introduction, "parts": [p for p in PARTS if p in parts],
            "left_out": [LABELS["report_part"][p] for p in PARTS if p not in parts], "by": user.name, "restricted": restricted, "named": bool(named),
            **{k: doubted[k] - kept[k] for k in doubted}, "older": offer is None,
            "apart": [s for s in ("GROUPS", "STYLE") if s in content["sections"] and s not in parts],
            "recorded": {s: s in content["sections"] for s in reports.OPTIONAL}, "taken_back": len((offer or {"notes": []})["notes"]) - len(notes),
            "letters": {a["id"]: [x["letter"] for x in part["appendices"] if x["id"] == a["id"]] for a in part["appendices"]},
            "custody": _custody(conn, part["exhibits"]) if "CUSTODY" in parts else None}

    def page(version: dict, now: dt.datetime) -> tuple[str, dict]:
        pictures = reports.pictures(conn, (reports.in_gallery(part) if "BRANDING" in parts else []) + [a for a in part["appendices"] if a["shown"]])
        context = reports._context(version, part, "CUSTOM", reason if restricted or named else "", now, content["sections"]) | {
            "custom": made, "working": v["state"] == "WORKING", "reasons": "REASONING" in parts, "sources": "SOURCES" in parts}
        return reports._env().get_template("custom.html").render(context), _quick(pictures)
    return reports._store(conn, user, v, part, "CUSTOM", reason if restricted or named else "", page=page, called=title, parts=made["parts"],
                          recipient=recipient or None, appendices=[
                              {"item": a["item"]["id"], **({"from": x["chat"]["first"], "to": x["chat"]["last"], "messages": x["chat"]["shown"],
                                                            "names_shown": a["chat"]["show_incidental"] if a["chat"] else False} if x["chat"] else {})}
                              for a, x in zip(asked, part["appendices"], strict=True)])


def _line(text: str) -> str:
    return " ".join(text.split())


def _problems(offered: list[dict], title: str, parts, asked: list[dict]) -> list[str]:
    wrong = [] if 3 <= len(title) <= 120 else ["Give the report a title of 3 to 120 characters."]
    wrong += [f"{p['label']}: {p['why']}" for p in offered if p["key"] in parts and not p["available"]]
    if not parts and not asked:
        wrong.append("Choose at least one part or one appendix.")
    if len(asked) > MOST_APPENDICES:
        wrong.append(f"Attach at most {MOST_APPENDICES} appendices.")
    if any(a["item"] is None for a in asked):
        wrong.append("Something attached is not in this version, or no longer counts as evidence. Open the choices again.")
    seen = set()
    for a in asked:
        if (i := a["item"]) and not i["chat"]:          # two stretches of one chat may well stand apart
            wrong += [f"“{i['title']}” is attached twice."] if i["id"] in seen else []
            wrong += [f"“{i['title']}” is not a chat, so no messages can be chosen from it."] if a["chat"] else []
            seen.add(i["id"])
    return wrong


def _doubted(content: dict) -> dict[str, int]:
    """Claims with something against them, answered or not, and claims whose grade was lowered, with those of ties that are on another
    page. None in a restricted section is counted: that would say what is in one."""
    rows = [c for c in content["claims"] if c["section"] not in access.RESTRICTED] + [r for r in content["relationships"] if r["claim_elsewhere"]]
    return {"contradicted": sum(bool(x.get("has_open_contradiction") or x.get("contradiction_note") or x.get("against")
                                     or any(i["role"] == "CONTRADICTS" for i in x.get("items", ()))) for x in rows),
            "lowered": sum(bool(x.get("lowered_from")) for x in rows)}


def _selected(content: dict, parts) -> dict:
    """The version's content with only what the chosen parts print, so that the label, the register and the later checks are of that."""
    c = reports.select(content, [s for s in reports.OPTIONAL if s in parts], identity="IDENTITY" in parts, branding="BRANDING" in parts)
    reports.judgements(c)
    sections, key = {s for p, s in PARTS.items() if p in parts}, "KEY_JUDGEMENTS" in parts
    c["claims"] = [x for x in c["claims"] if key and x["key_judgement"] or x["section"] in sections and not (x["section"] == "OVERVIEW" and x["key_judgement"])]
    if not key:
        c["key_judgements"], c["claims"] = [], [x | {"key_judgement": False} for x in c["claims"]]
    kept = {x["id"] for x in c["claims"]}
    for part, names in (("IDENTIFIERS", ("accounts", "aliases", "forums")), ("TIMELINE", ("events",)), ("PAYMENTS", ("payments",)), ("STYLE", ("fingerprints", "comparisons")),
                        ("ATTRIBUTION", ("hypotheses",)), ("REJECTED", ("rejected",))):
        if part not in parts:
            c |= {name: [] for name in names}
    # A claim about a tie names the profile at the other end, and is held to that one's label wherever it is printed.
    c["relationships"] = [r for r in c["relationships"] if "GROUPS" in parts or r["claim_id"] in kept]
    if "SUMMARY" not in parts:
        c["profile"]["summary"] = c["profile"]["subject_basis"] = ""
    rests_on = reports.cited(c)
    c["exhibits"] = [e for e in c["exhibits"] if e["id"] in rests_on]
    c.pop("classification")
    c["sections"] = versions.sections_in(c)
    return c


def _register(part: dict, asked: list[dict]) -> None:
    """Everything attached is in the register too, under its own number and its present label."""
    known = {e["id"]: e for e in part["exhibits"]}
    for a in asked:
        i = a["item"]
        known[i["id"]] = known.get(i["id"], i) | {"classification": i["classification"]}
    part["exhibits"] = [{k: v for k, v in e.items() if k != "chat"} for e in sorted(known.values(), key=lambda e: int(e["number"][1:]))]


def _custody(conn: Conn, exhibits: list[dict]) -> dict:
    total = value(conn, "SELECT count(*) FROM ledger WHERE object_type = 'item' AND object_id = ANY(%s::uuid[])", ([e["id"] for e in exhibits],))
    rows = exports.custody(conn, exhibits, without=_LOOKS if total > _ROWS else (), limit=_ROWS)
    acts = value(conn, "SELECT count(*) FROM ledger WHERE object_type = 'item' AND object_id = ANY(%s::uuid[]) AND action <> ALL(%s)",
                 ([e["id"] for e in exhibits], list(_LOOKS)))
    return {"rows": rows, "more": total - len(rows), "late": max(0, acts - len(rows)) if total > _ROWS else 0}


# -- appendices -------------------------------------------------------------------------------------------------

def _letter(n: int) -> str:
    return (chr(64 + n // 26) if n >= 26 else "") + chr(65 + n % 26)


def _changed(title: str) -> Refused:
    return conflict(f"What was read from “{title}” is not what this version was made with, so the report was not built.",
                    ["Open it in Evidence, and submit a new version. If that fails as well, tell an administrator."])


def _blocks(text: str) -> list[str]:
    """Text in pieces of a page or less, which are laid out far faster than one long one."""
    lines = text.split("\n")
    return ["\n".join(lines[n:n + 30]) for n in range(0, len(lines), 30)]


def _appendix(conn: Conn, n: int, a: dict, chat: dict | None, details: bool, room: int) -> dict:
    i, out = a["item"], {"text": None, "cut": 0, "rows": None, "details": None}
    if not chat and i["kind"] not in ("LINK", "DUMP") and (details or i["kind"] != "IMAGE"):
        read = one(conn, f"""SELECT left(i.text_body, %s) AS text, length(i.text_body) AS size, i.derived->'image' AS image, {versions.READ_HASH} AS mark
                               FROM item i WHERE i.id = %s""", (room, i["id"]))
        if bytes(read["mark"]).hex() != i["read_sha256"]:
            raise _changed(i["title"])
        out["cut"] = max(0, read["size"] - room)
        if i["kind"] == "IMAGE":
            facts = read["image"] or {}
            out["details"] = {"size": f"{facts['width']} by {facts['height']} pixels, {facts.get('format', '')}" if facts.get("width") else "Not known",
                              "exif": sorted((facts.get("exif") or {}).items()), "frames": facts.get("frames") or 1,
                              "fields": facts.get("exif_fields") or 0, "ocr": _blocks(read["text"]) if read["text"].strip() else []}
        elif i["kind"] == "DUMP_MATCH":
            out["rows"] = read["text"].split("\n\n")
        else:
            out["text"] = _blocks(read["text"]) if read["text"].strip() else []
    return out | {"letter": _letter(n), "note": a["note"].strip(), "chat": chat, **{k: i[k] for k in (
        "id", "number", "title", "kind", "state", "branding", "classification", "occurred_at", "captured_at", "sealed_at", "locked_until", "source_url",
        "acquisition", "provenance_class", "authority", "origin", "sha256", "shown", "deleted")}}


#: Letters and marks that leave no trace on the page, beside the categories below. U+FFFD is what the reader of a chat puts for one.
_BLANK = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\ufe00-\ufe0f\ufffd\U000e0100-\U000e01ef]")


def _shows(ch: str) -> bool:
    return ch.isspace() or unicodedata.category(ch) not in ("Cc", "Cf", "Cn", "Co", "Cs") and not _BLANK.match(ch)


def _fold(name: str) -> str:
    """A name as a reader takes it in: two that look alike are one."""
    return " ".join("".join(filter(_shows, unicodedata.normalize("NFKC", name))).casefold().split())


def _as_given(name: str) -> str:
    return f"{name} (name as given)" if re.match(r"speaker\W*\d", _fold(name)) else name


class _Names:
    """What a speaker is called where names are withheld. Everybody in the version's chats has a number, marked or not, so that the
    builder, each appendix and each report from the version say the same one, whoever is marked later. It is one number where it
    is surely one person: under one durable id, or under one name in two chats. Somebody marked as no subject in one chat is
    withheld in all. The strictest chats are numbered last, so that nobody finds numbers missing."""

    #: An account number long enough to belong to one holder wherever it is seen. A forum's own "uid:12" is not.
    _DURABLE = re.compile(r"(?!uid:)\D{0,12}\d{6,}")
    #: What the reader of a chat writes where there was no name.
    _NOBODY = ("", "(unknown)", "(deleted account)")

    def __init__(self, items: list[dict]):
        self.by_key: dict = {}
        by_name: dict = {}
        marked, last = [], 0
        for i in sorted(items, key=lambda i: (_level(i["classification"]), int(i["number"][1:]))):
            speakers = i["chat"]["speakers"]
            here = {self.by_key.get(self._mark(i, s["key"])) for s in speakers}       # two accounts in one chat are two people, whatever they are called
            for s in speakers:
                mine, name = self._mark(i, s["key"]), _fold(s["name"])
                if mine not in self.by_key:
                    n = by_name.get(name)
                    if not n or n in here:
                        n = last = last + 1
                    self.by_key[mine] = n
                    here.add(n)
                    if name not in self._NOBODY:
                        by_name.setdefault(name, n)
            marked += [(i, s) for s in speakers if s["incidental"]]
        self.keys = {s["key"] for _, s in marked if self._DURABLE.fullmatch(s["key"])}
        #: {name: what is printed for it}
        self.names = {name: self.number(i, s) for i, s in reversed(marked) if (name := _fold(s["name"])) not in self._NOBODY}

    def _mark(self, item: dict, key: str):
        return key if self._DURABLE.fullmatch(key) else (item["id"], key)

    def hides(self, speaker: dict) -> bool:
        return speaker["incidental"] or speaker["key"] in self.keys or _fold(speaker["name"]) in self.names

    def number(self, item: dict, speaker: dict) -> str:
        return f"Speaker {self.by_key[self._mark(item, speaker['key'])]}"


def _withheld(conn: Conn, names: _Names, asked: list[dict]) -> dict[str, str]:
    """{name: number} of everybody whose name is withheld in an attached chat, under each name their messages carry."""
    out: dict = {}
    for a in asked:
        if a["item"]["chat"] and not (a["chat"] and a["chat"]["show_incidental"]):
            hidden = {s["key"]: names.number(a["item"], s) for s in a["item"]["chat"]["speakers"] if names.hides(s)}
            for r in all_rows(conn, "SELECT DISTINCT speaker_key, speaker FROM chat_message WHERE item_id = %s AND speaker_key = ANY(%s) ORDER BY 1, 2",
                              (a["item"]["id"], list(hidden))):
                if (name := _fold(r["speaker"])) not in names._NOBODY:
                    out.setdefault(name, hidden[r["speaker_key"]])
    return out


def _loose(text: str) -> tuple[str, list[int]]:
    """Text as names are looked for in a title, which is often the name of a file, and where each letter of it stood."""
    out, at = [], []
    for n, ch in enumerate(text):
        if not _shows(ch):
            continue
        for c in " " if ch.isspace() or ch in "_-.+@" else ch.casefold():
            if c != " " or out and out[-1] != " ":
                out.append(c)
                at.append(n)
    return "".join(out), at


def _without_names(title: str, withheld: dict[str, str]) -> str:
    """A title with the number in place of each withheld name."""
    edge = lambda c, look: look if c.isdigit() or c.lower() != c.upper() else ""  # noqa: E731 - many scripts put no space between words
    for name, number in sorted(withheld.items(), key=lambda x: -len(x[0])):
        name = _loose(name)[0].strip()
        whole = unicodedata.normalize("NFKC", title)
        text, at = _loose(whole)
        found = list(re.finditer(edge(name[0], r"(?<![^\W_])") + re.escape(name) + edge(name[-1], r"(?![^\W_])"), text)) if name else []
        for m in reversed(found):
            whole = whole[:at[m.start()]] + number + whole[at[m.end() - 1] + 1:]
        title = whole if found else title
    return title


def _transcripts(conn: Conn, asked: list[dict], names: _Names) -> dict[int, dict]:
    """{place among the appendices: transcript} for the chats."""
    chats = [(n, a["item"], a["chat"] or {"from_seq": None, "to_seq": None, "speakers": None, "show_incidental": False})
             for n, a in enumerate(asked) if a["item"]["chat"]]
    picked, wrong, checked = {}, [], set()
    for n, item, want in chats:
        if item["id"] not in checked:
            now = versions.chat_hash(conn, item["id"])
            if any(bytes(now[k]).hex() != item["chat"][k] for k in ("digest", "unsure") if k in item["chat"]):
                raise _changed(item["title"])
            checked.add(item["id"])
        known = {s["key"] for s in item["chat"]["speakers"]}
        if want["speakers"] is not None and not set(want["speakers"]) <= known:
            wrong.append(f"“{item['title']}” has no such speaker.")
            continue
        where = """item_id = %(id)s AND (%(a)s::int IS NULL OR seq >= %(a)s) AND (%(b)s::int IS NULL OR seq <= %(b)s)
                   AND (%(who)s::text[] IS NULL OR speaker_key = ANY(%(who)s))"""
        params = {"id": item["id"], "a": want["from_seq"], "b": want["to_seq"], "who": want["speakers"]}
        count = value(conn, f"SELECT count(*) FROM chat_message WHERE {where}", params)
        if not 1 <= count <= MOST_MESSAGES:
            wrong.append(f"“{item['title']}”: that is {count:,} messages. Choose at most {MOST_MESSAGES}." if count else
                         f"“{item['title']}”: no message falls in what was chosen.")
            continue
        picked[n] = (where, params, count)
    if sum(count for *_, count in picked.values()) > MOST_IN_ALL:
        wrong.append(f"The chats come to more than {MOST_IN_ALL:,} messages together. Choose fewer, or make a second report.")
    if wrong:
        raise invalid("This report cannot be made as it was put together.", wrong)
    out = {}
    for n, item, want in chats:
        where, params, _ = picked[n]
        rows = all_rows(conn, f"""SELECT seq, speaker_key, speaker, sent_at AS at, left(body, {_CUTS[0]}) AS body, length(body) AS size, reply_to,
                                         forwarded_from, btrim(clean) = '' AS unsure
                                    FROM chat_message WHERE {where} ORDER BY seq""", params)
        out[n] = _transcript(item, rows, names, want["show_incidental"])
    lines = [m for t in out.values() for m in t["lines"]]
    limit = next((c for c in _CUTS if sum(min(m["size"], c) for m in lines) <= _CHATTER), _CUTS[-1])
    for m in lines:
        m["body"] = m["body"][:limit]
        m["cut"] = m["size"] - len(m["body"])
    return out


def _transcript(item: dict, rows: list[dict], names: _Names, show: bool) -> dict:
    speakers = {s["key"]: s for s in item["chat"]["speakers"]}
    first, total, lines, said, held = item["chat"]["first"], item["chat"]["messages"], [], {}, {}
    after = first - 1
    for r in rows:
        who = speakers[r["speaker_key"]]
        # The name on the message, which may differ from the one kept for its speaker, counts as well.
        if not show and (names.hides(who) or names.hides(who | {"name": r["speaker"]})):
            name, masked = names.number(item, who), True
        else:       # two people who go by one name here, which is how one is taken for the other, are told apart
            holders = held.setdefault(_fold(r["speaker"]), [])
            if who["key"] not in holders:
                holders.append(who["key"])
            place, masked, name = holders.index(who["key"]) + 1, False, _as_given(r["speaker"])
            name = name if place == 1 else f"{name} ({place}, another account)"
        said[name, masked] = said.get((name, masked), 0) + 1
        source = r["forwarded_from"]
        lines.append({"seq": r["seq"], "who": name, "masked": masked, "at": r["at"], "body": r["body"], "size": r["size"],
                      "forwarded": source and (not show and names.names.get(_fold(source)) or _as_given(source)), "unsure": r["unsure"],
                      "answers": r["reply_to"], "gap": r["seq"] - after - 1})
        after = r["seq"]
    return {"first": rows[0]["seq"], "last": after, "total": total, "shown": len(rows), "lines": lines, "notes": item["chat"]["notes"],
            "said": [{"who": name, "masked": masked, "messages": n} for (name, masked), n in said.items()],
            "speakers_left": len(speakers) - len({r["speaker_key"] for r in rows}), "withheld": sum(masked for _, masked in said),
            "rest": first + total - 1 - after}


def _quick(pictures: dict[str, bytes]) -> dict[str, bytes]:
    """The same pixels as PNG, packed side by side: WeasyPrint would pack each of them twice, one after the other."""
    from PIL import Image

    def png(data: bytes) -> bytes:
        out = io.BytesIO()
        with Image.open(io.BytesIO(data), formats=("WEBP",)) as im:
            im.convert("RGB").save(out, "PNG", compress_level=1)
        return out.getvalue()
    with ThreadPoolExecutor(4) as pool:
        return dict(zip(pictures, pool.map(png, pictures.values()), strict=True))


# -- templates ------------------------------------------------------------------------------------------------

def _template(user: User, row: dict) -> dict:
    """One shared before its author was asked about the words in it keeps them to its author."""
    mine = row["owner_id"] == user.id
    return {**{k: row[k] for k in ("id", "name", "parts", "recipient", "introduction", "appendix_kinds", "shared")}, "mine": mine} \
        | ({} if mine or row["share_words"] else {"recipient": "", "introduction": ""})


def templates(conn: Conn, user: User) -> list[dict]:
    """Your own and the shared ones."""
    return [_template(user, r) for r in all_rows(conn, "SELECT * FROM report_template WHERE owner_id = %s OR shared ORDER BY lower(name), id", (user.id,))]


def save_template(conn: Conn, user: User, *, name: str, parts, recipient: str = "", introduction: str = "", appendix_kinds=(), shared: bool = False,
                  share_words: bool = False) -> dict:
    """What to choose next time. It picks no evidence and keeps no reason: whoever uses it gives one again. `share_words` says that
    the recipient and the introduction are meant for everybody too."""
    access.need_writer(user)
    if not 1 <= len(name := _line(name)) <= 80:
        raise invalid("Give the template a name of up to 80 characters.")
    recipient, introduction = _line(recipient), introduction.strip()
    if shared and (recipient or introduction) and not share_words:
        raise invalid("Everybody with an account could read the recipient and the introduction. Leave them out, or say that they are to be shared.")
    row = one(conn, """INSERT INTO report_template (owner_id, name, parts, recipient, introduction, appendix_kinds, shared, share_words)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
              (user.id, name, [p for p in PARTS if p in parts], recipient, introduction, list(dict.fromkeys(appendix_kinds)), shared, shared and share_words))
    ledger.record(conn, user, "TEMPLATE_SAVED", "template", row["id"], shared=shared)
    return _template(user, row)


def remove_template(conn: Conn, user: User, template_id) -> None:
    """Your own, or a shared one when you administer."""
    if value(conn, "DELETE FROM report_template WHERE id = %s AND (owner_id = %s OR (shared AND %s)) RETURNING id",
             (template_id, user.id, user.is_admin)) is None:
        raise not_found("That template")
    ledger.record(conn, user, "TEMPLATE_REMOVED", "template", template_id)
