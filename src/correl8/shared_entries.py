"""What one firm can tell another about a profile, entry by entry.

An entry is one thing said: a name, an identifier, a claim, an event, a tie, a picture. Its key is worked out here from what it says,
on both sides, so two firms that say the same have the same key, and a partner cannot make two things look alike by what it calls them.

`of_profile` reads ours for one person. `read` checks one that arrived. Neither changes anything.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import unicodedata

from correl8 import access, signing, views
from correl8.accounts import TLP, User
from correl8.db import Conn, all_rows
from correl8.errors import Refused
from correl8.identifiers import OFFERED, TYPES, handle, make, on_forum
from correl8.jsonutil import canonical
from correl8.vocab import LABELS, RELATIONSHIPS

#: The sections of a profile a claim can leave from. The others name people or say what somebody believes, and are for named people here.
#: A section that is added later stays until it is put in this list.
SECTIONS = ("OVERVIEW", "ACTIVITY", "CAPABILITY", "GROUPS", "STYLE")
NOT_CHOSEN = "This profile was not chosen for this firm. An administrator chooses them under Sharing, API access."
#: In the order they are shown.
KINDS = ("alias", "id", "forum", "status", "summary", "role", "language", "claim", "event", "tie", "picture")
#: The most entries one state may hold, and the most a picture may weigh.
MOST, PICTURE = 2000, 3 * 1024 * 1024
#: What makes an entry say something else than before, beside its key: only what taking it would change on an entry that is there already. A grade, a
#: stance or a role in a group does not. Two firms that use the same words say the same, and adding theirs again would only double it.
_MEANS = {"id": ("held_by", "holder"), "status": ("value",), "summary": ("value",), "forum": ("joined_on", "key_fpr")}
#: Removed from words that arrive: control characters, and what takes no place on a screen. The two joiners stay: Persian and several
#: Indian scripts are written with them.
_UNSEEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\xad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b\u200e\u200f\u202a-\u202e\u2060-\u206f"
                     r"\u3164\ud800-\udfff\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff]")


def clean(v) -> str:
    """Words from outside that are shown but decide nothing, without what cannot be seen or stored."""
    return _UNSEEN.sub("", str(v or ""))


class Unreadable(ValueError):
    """An entry that does not have the shape of its kind."""


def fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", _UNSEEN.sub("", text)).casefold().split())


def words(text: str) -> str:
    """For what somebody wrote as a statement: a raised five stays a raised five, where a name folds it."""
    return " ".join(unicodedata.normalize("NFC", _UNSEEN.sub("", text)).casefold().split())


def apart(entries: dict, e: dict) -> dict:
    """`e`, under a key of its own when what is under its key already says the same about another period."""
    had = entries.get(e["key"])
    if had and e["type"] in ("claim", "tie") and (had.get("valid_from"), had.get("valid_to")) != (e.get("valid_from"), e.get("valid_to")):
        return e | {"key": f"{e['key']}:{e.get('valid_from') or ''}"}
    return e


def _mark(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:24]


def key(e: dict) -> str:
    """What an entry is about, the same wherever it is worked out."""
    kind = e["type"]
    if kind == "alias":
        said = handle(_UNSEEN.sub("", e["value"]))
    elif kind == "id":
        said = f"{e['kind']}:{e['norm']}"
    elif kind == "forum":
        from correl8 import forums
        said = f"{forums.key(e['forum'])}:{e['seen_on']}:{e['status']}:{forums.user_id(e['uid'])}:{handle(e['handle'])}:{_mark(e['url']) if e['url'] else ''}"
    elif kind in ("role", "language"):
        said = fold(e["value"])
    elif kind in ("status", "summary"):
        return kind
    elif kind == "claim":
        return f"claim:{e['section']}:{_mark(words(e['about']))}:{_mark(words(e['value']))}"
    elif kind == "event":
        return f"event:{e['kind']}:{e['starts_on']}:{e.get('ends_on') or ''}:{_mark(words(e['title']))}"
    elif kind == "tie":
        said = f"{e['relation']}:{e['direction']}:{fold(e['name'])}"
    else:
        return f"picture:{e['sha256']}"
    return f"{kind}:{said if len(said) <= 200 else _mark(said)}"


def group(e: dict) -> str:
    """Entries of one group answer one question, so that two different answers stand side by side."""
    if e["type"] == "claim":
        return f"claim:{e['section']}:{_mark(words(e['about']))}"
    return e["type"]


def digest(e: dict) -> str:
    """Changes when the entry says something else, and so has to be decided again."""
    return hashlib.sha256(canonical([e["key"], *(e.get(k) or "" for k in _MEANS.get(e["type"], ()))])).hexdigest()[:32]


def in_words(e: dict) -> str:
    """One line for a person: in a receipt, in a refusal."""
    kind = e["type"]
    if kind == "id":
        whose = "" if e["held_by"] == "ACTOR" else f" ({LABELS['held_by'][e['held_by']]}{': ' + e['holder'] if e['holder'] else ''})"
        return f"{views.type_label(e['kind'])} {e['value']}{whose}"
    if kind == "forum":
        shown = ", ".join(x for x in (e["uid"] and f"user ID {e['uid']}", e["handle"] and f"name {e['handle']}") if x) or e["url"]
        return f"{e['forum']} showed {shown} on {e['seen_on']}"
    if kind == "claim":
        return f"{e['about']}: {e['value']}"
    if kind == "event":
        return f"{LABELS['event_kind'][e['kind']]}, {e['starts_on']}{' to ' + e['ends_on'] if e['ends_on'] else ''}: {e['title']}"
    if kind == "tie":
        t = RELATIONSHIPS[e["relation"]]
        return f"{t['inverse'] if e['direction'] == 'IN' else t['label']} {e['name']}{', ' + e['role'] if e['role'] else ''}"
    if kind == "picture":
        return f"Picture ({LABELS['branding'][e['branding']].lower()}): {e['title']}"
    if kind == "status":
        return f"Status: {LABELS['status'][e['value']]}"
    return f"{ {'alias': 'Also known as', 'summary': 'Summary', 'role': 'Role', 'language': 'Language'}[kind]}: {e['value']}"


#: What an entry says beside its one line, in the order it is shown.
_DETAILS = (("url", "Address"), ("status", "The forum says"), ("joined_on", "Joined"), ("key_fpr", "PGP key"), ("summary", "What happened"), ("location", "Where"), ("part", "Their part"), ("platform", "Platform"), ("first_seen", "First seen"), ("last_seen", "Last seen"),
            ("stance", "How it is known"), ("valid_from", "From"), ("valid_to", "Until"))
#: What `in_words`, the grade beside it, its label and its origin say already, or what is only a name for the words.
_SAID = {"type", "value", "kind", "held_by", "holder", "section", "about", "title", "starts_on", "ends_on", "relation", "direction", "name", "role", "branding", "sha256", "size", "forum", "uid", "handle", "seen_on",
         "label", "origin", "confidence", "sources"}


def details(e: dict) -> list[dict]:
    """[{name, text}]: every word of an entry that its one line leaves out, so that nobody sends or takes what they were not shown."""
    out = [{"name": name, "text": LABELS["stance"][e[k]] if k == "stance" else LABELS["forum_status"][e[k]] if k == "status" else e[k]} for k, name in _DETAILS
           if e.get(k) and (k != "status" or e["type"] == "forum" and e[k] != "UNKNOWN")]
    if e["type"] == "event" and e["precision"] != "DAY":
        out.append({"name": "Known to the", "text": LABELS["precision"][e["precision"]].lower()})
    return out


def _finished(e: dict, origin: list[str], label: str) -> dict:
    e["key"] = key(e)
    return e | {"group": group(e), "digest": digest(e), "origin": origin, "label": label}


# -- what arrives ----------------------------------------------------------------------------------------------

def text(v, limit: int, *, need: bool = False) -> str:
    """Words from outside, without what cannot be seen or stored. Too long is not cut: half a sentence can say the opposite."""
    if v is None and not need:
        return ""
    if not isinstance(v, str) or len(v) > limit:
        raise Unreadable("text")
    v = _UNSEEN.sub("", v).strip()
    if need and not v:
        raise Unreadable("empty")
    return v


def _choice(v, among, *, need: bool = True):
    if v is None and not need:
        return None
    if not isinstance(v, str) or v not in among:
        raise Unreadable("choice")
    return v


def _day(v, *, need: bool = False) -> str | None:
    if v is None and not need:
        return None
    try:
        if not isinstance(v, str) or len(v) != 10:
            raise ValueError
        day = dt.date.fromisoformat(v)
    except ValueError:
        raise Unreadable("day") from None
    if not 1970 <= day.year <= 2100:
        raise Unreadable("day")
    return day.isoformat()


def _span(a: str | None, b: str | None) -> None:
    if a and b and b < a:
        raise Unreadable("days")


def _grade(raw: dict) -> dict:
    n = raw.get("sources")
    return {"confidence": _choice(raw.get("confidence"), LABELS["confidence"], need=False),
            "sources": n if isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= 100_000 else 0}


def _read(raw: dict, kind: str) -> dict:
    if kind in ("alias", "role", "language"):
        out = {"value": text(raw.get("value"), 200, need=True)}
        if kind == "alias" and not handle(out["value"]):
            raise Unreadable("alias")
        return out
    if kind == "status":
        return {"value": _choice(raw.get("value"), LABELS["status"])}
    if kind == "summary":
        return {"value": text(raw.get("value"), 20_000, need=True)}
    if kind == "id":
        # Only the kinds a person here can add. Numbers of papers and bank accounts say who somebody is, and that stays with each firm.
        found = make(_choice(raw.get("kind"), [t for t in OFFERED if t in TYPES]), text(raw.get("value"), 2000, need=True))
        if found is None:
            raise Unreadable("identifier")
        found = on_forum(found, text(raw.get("platform"), 120))
        out = {"kind": found.type, "value": found.value, "norm": found.norm, "platform": text(raw.get("platform"), 120),
               "held_by": _choice(raw.get("held_by") or "ACTOR", LABELS["held_by"]), "holder": text(raw.get("holder"), 200),
               "first_seen": _day(raw.get("first_seen")), "last_seen": _day(raw.get("last_seen"))}
        _span(out["first_seen"], out["last_seen"])
        if out["held_by"] == "ACTOR" and out["holder"]:
            raise Unreadable("holder")
        return out
    if kind == "forum":
        from correl8 import forums
        out = {"forum": text(raw.get("forum"), 100, need=True), "uid": " ".join(text(raw.get("uid"), 200).split()),
               "handle": " ".join(text(raw.get("handle"), 200).split()), "url": text(raw.get("url"), 2000),
               "seen_on": _day(raw.get("seen_on"), need=True), "status": _choice(raw.get("status"), LABELS["forum_status"]), "joined_on": _day(raw.get("joined_on")),
               "key_fpr": text(raw.get("key_fpr"), 64), **({"sources": _grade(raw)["sources"]} if "sources" in raw else {})}
        if not forums.key(out["forum"]) or not (out["uid"] or out["handle"] or out["url"]) or out["handle"] and not handle(out["handle"]) \
                or out["url"] and not re.match(r"https?://[^\s/]", out["url"]) or out["key_fpr"] and make("PGP_FPR", out["key_fpr"]) is None:
            raise Unreadable("forum")
        return out
    if kind == "claim":
        out = {"section": _choice(raw.get("section"), SECTIONS), "about": text(raw.get("about"), 200, need=True),
               "value": text(raw.get("value"), 20_000, need=True), "stance": _choice(raw.get("stance"), LABELS["stance"], need=False),
               "valid_from": _day(raw.get("valid_from")), "valid_to": _day(raw.get("valid_to")), **_grade(raw)}
        _span(out["valid_from"], out["valid_to"])
        return out
    if kind == "event":
        out = {"kind": _choice(raw.get("kind"), LABELS["event_kind"]), "title": text(raw.get("title"), 300, need=True),
               "starts_on": _day(raw.get("starts_on"), need=True), "ends_on": _day(raw.get("ends_on")),
               "precision": _choice(raw.get("precision"), LABELS["precision"]), "summary": text(raw.get("summary"), 20_000),
               "location": text(raw.get("location"), 300), "part": text(raw.get("part"), 100), **_grade(raw)}
        _span(out["starts_on"], out["ends_on"])
        return out
    if kind == "tie":
        out = {"relation": _choice(raw.get("relation"), RELATIONSHIPS), "direction": _choice(raw.get("direction"), ("OUT", "IN", "BOTH")),
               "name": text(raw.get("name"), 200, need=True), "role": text(raw.get("role"), 80),
               "valid_from": _day(raw.get("valid_from")), "valid_to": _day(raw.get("valid_to")), **_grade(raw)}
        if (out["direction"] == "BOTH") == bool(RELATIONSHIPS[out["relation"]]["directed"]):
            raise Unreadable("direction")
        _span(out["valid_from"], out["valid_to"])
        return out
    size = raw.get("size")
    if not isinstance(raw.get("sha256"), str) or not re.fullmatch("[0-9a-f]{64}", raw["sha256"]) or not isinstance(size, int) or not 0 < size <= PICTURE:
        raise Unreadable("picture")
    return {"sha256": raw["sha256"], "size": size, "branding": _choice(raw.get("branding"), LABELS["branding"]), "title": text(raw.get("title"), 300) or "Picture"}


def read(raw, most: str) -> dict:
    """An entry from a partner, in its checked form, or `Unreadable`. `most` is the label of the state it came in."""
    if not isinstance(raw, dict):
        raise Unreadable("entry")
    kind = _choice(raw.get("type"), KINDS)
    label = _choice(raw.get("label"), TLP[:TLP.index(most) + 1])
    origin = raw.get("origin")
    if not isinstance(origin, list) or not 1 <= len(origin) <= 20 or not all(isinstance(o, str) and re.fullmatch("[0-9a-f]{64}", o) for o in origin):
        raise Unreadable("origin")
    return _finished({"type": kind} | _read(raw, kind), sorted(set(origin)), label)


#: What leaves of each kind. `key`, `group` and `digest` are worked out again by whoever reads it.
def outgoing(e: dict) -> dict:
    return {k: v for k, v in e.items() if k not in ("key", "group", "digest", "norm", "stays", "from_partner", "told", "object") and v not in (None, "")}


# -- ours ------------------------------------------------------------------------------------------------------

def ours_everywhere(conn: Conn) -> set[str]:
    """The fingerprints of every signing key this installation has had."""
    return {k.fingerprint for k in signing.every(conn)}


#: Judged to be about the subject. What only waits as a possible vouches for nobody's words.
_JUDGED = ("LINKED", "SEALED")
#: Who stands behind a thing: one row for each text or file that supports it, with the firms and the label when that came from a partner.
_RESTS = """SELECT x.{of} AS id, i.origin_group, i.state, r.origin, r.label, t.partner_id FROM {table} x JOIN item i ON i.id = x.item_id
              LEFT JOIN share_receipt r ON r.item_id = i.id LEFT JOIN share_thread t ON t.id = r.thread_id
             WHERE x.{of} = ANY(%s) AND i.state <> 'RULED_OUT' AND i.origin <> 'CORREL8_EXPORT' {more}"""


def _rests(conn: Conn, table: str, of: str, ids: list, more: str = "") -> dict:
    out: dict = {}
    for r in all_rows(conn, _RESTS.format(table=table, of=of, more=more), (ids,)) if ids else []:
        out.setdefault(r["id"], []).append(r)
    return out


def _from(us: str, rests: list[dict], told: list[dict]) -> tuple[list[str], list[dict]]:
    """(the firms it began with, what partners told us that it rests on). One judged piece of our own makes it ours to say. Without one it is
    theirs if it was ever taken from them."""
    theirs = [r for r in rests if r["origin"]] + [r for r in told if r["origin"]]
    if not theirs:
        return [us], []
    firms = {o for r in theirs for o in r["origin"]}
    ours = [r for r in rests if r["origin"] is None and r["state"] in _JUDGED]
    # A row without an origin says that the words were ours before a partner's support was added to them.
    if ours or any(not r["origin"] for r in told):
        # Ours to say. We are a second origin only with something that was not found to be the same source as what they told us.
        groups = {r["origin_group"] for r in rests if r["origin"]}
        if any(r["origin_group"] not in groups for r in ours) or not ours:
            return [us], []
        return sorted(firms), []
    return sorted(firms), [{"partner_id": r["partner_id"], "label": r["label"]} for r in theirs]


class _Told:
    """What was ever taken from a partner, found by what it became here, and by what it says on this profile."""

    def __init__(self, conn: Conn, pid):
        self._conn, self._by_object, self._by_key, self._elsewhere = conn, {}, {}, set()
        for r in all_rows(conn, """SELECT d.key, d.digest, d.origin, d.label, d.object_id, t.partner_id, t.profile_id FROM share_told d JOIN share_thread t ON t.id = d.thread_id
                                    WHERE t.profile_id = %(p)s OR d.object_id IN (
                                          SELECT id FROM alias WHERE profile_id = %(p)s UNION SELECT id FROM account WHERE profile_id = %(p)s
                                          UNION SELECT id FROM claim WHERE profile_id = %(p)s UNION SELECT id FROM relationship WHERE %(p)s IN (source_id, target_id)
                                          UNION SELECT event_id FROM event_participant WHERE profile_id = %(p)s
                                          UNION SELECT s.id FROM forum_sighting s JOIN forum_account f ON f.id = s.account_id WHERE f.profile_id = %(p)s)""", {"p": pid}):
            if r["object_id"]:
                self._by_object.setdefault(r["object_id"], []).append(r)
            if r["profile_id"] == pid:
                self._by_key.setdefault(r["key"], []).append(r)
        # A name that was added to another profile and is still there, as after a merge with one that had it already: ours here is not that one.
        self._elsewhere = {r["id"] for r in all_rows(conn, "SELECT id FROM alias WHERE id = ANY(%s) AND profile_id <> %s", (list(self._by_object), pid))}

    def of(self, e: dict, object_id=None) -> list[dict]:
        rows = self._by_key.get(e["key"], [])
        if e["type"] in ("status", "summary"):          # one key for whatever it says: only their words are theirs
            rows = [r for r in rows if r["digest"] == e["digest"]]
        if e["type"] == "alias":
            rows = [r for r in rows if r["object_id"] not in self._elsewhere]
        return rows + self._by_object.get(object_id, [])

    def holder(self, e: dict) -> list[dict]:
        """Whose an identifier is, as a partner told us. Our evidence is for the identifier, and not for that."""
        return [r for r in self._by_key.get(e["key"], []) if r["digest"] == e["digest"]] if e["held_by"] != "ACTOR" else []

    def names(self, profile_ids: list) -> dict:
        """{profile id: {key of a name: rows}} for the profiles at the other end of a tie."""
        out: dict = {}
        for r in all_rows(self._conn, """SELECT t.profile_id, d.key, d.origin, d.label, t.partner_id FROM share_told d JOIN share_thread t ON t.id = d.thread_id
                                          WHERE t.profile_id = ANY(%s) AND d.key LIKE 'alias:%%'""", (profile_ids,)):
            out.setdefault(r["profile_id"], {}).setdefault(r["key"], []).append(r)
        return out


def of_profile(conn: Conn, user: User, p: dict) -> list[dict]:
    """Every entry of a profile the caller has opened, for this reader. `from_partner` lists what others told us that an entry rests on,
    and `stays` says why it can never leave."""
    from correl8 import claims, events, forums, groups, policy
    pid, home, us = p["id"], p["classification"], signing.current(conn).fingerprint
    told, out = _Told(conn, pid), {}

    def add(e: dict, label: str = home, rests: list[dict] | None = None, stays: str | None = None, *, is_: object = None, named: list[dict] = ()) -> None:
        """`is_` is the row it is here, and `named` what partners told us that it names, whatever it rests on."""
        e = _finished(e, [us], access.strictest(home, label))
        if is_:
            e["object"] = str(is_)
        certain = [*named, *(told.holder(e) if e["type"] == "id" else ())]
        e["origin"], e["from_partner"] = _from(us, [], certain) if certain else _from(us, rests or [], told.of(e, is_))
        # What was told to us under a label does not go on under a looser one.
        label = e["label"] = access.strictest(e["label"], *(r["label"] for r in e["from_partner"]))
        e["stays"] = stays or (None if label in ("CLEAR", "GREEN", "AMBER") else f"{LABELS['tlp'][label]} never leaves this firm.")
        e = apart(out, e)
        out.setdefault(e["key"], e)

    for row in ({"id": None, "value": p["display_name"]}, *all_rows(conn, "SELECT id, value FROM alias WHERE profile_id = %s ORDER BY created_at, value", (pid,))):
        if handle(row["value"]):
            add({"type": "alias", "value": row["value"]}, is_=row["id"])
    accounts = all_rows(conn, f"""SELECT a.*, i.classification AS item_label, h.classification AS home_label, h.id <> a.profile_id AND h.visibility = 'RESTRICTED' AS closed
                                    FROM account a LEFT JOIN item i ON i.id = a.item_id LEFT JOIN profile h ON h.id = i.profile_id
                                   WHERE a.profile_id = %(id)s AND {access.ACCOUNT_SEEN} ORDER BY a.strong DESC, a.type, a.norm""", access.params(user, id=pid))
    rests = _rests(conn, "account", "id", [a["id"] for a in accounts])
    for a in accounts:
        add({"type": "id", "kind": a["type"], "value": a["value"], "norm": a["norm"], "platform": a["platform"], "held_by": a["held_by"], "holder": a["holder"],
             "first_seen": _iso(a["first_seen"]), "last_seen": _iso(a["last_seen"])}, access.strictest(a["item_label"] or home, a["home_label"] or home), rests.get(a["id"]),
            "It was read from a profile that only named people may open." if a["closed"] else None, is_=a["id"])
    add({"type": "status", "value": p["status"]}) if p["status"] != "UNKNOWN" else None
    add({"type": "summary", "value": p["summary"]}) if p["summary"].strip() else None
    for kind, words in (("role", p["roles"]), ("language", p["languages"])):
        for w in words:
            add({"type": kind, "value": w})

    seen = [(f["forum"], s) for f in forums.for_profile(conn, user, pid) for s in reversed(f["sightings"])]
    rests = _rests(conn, "forum_sighting", "id", [s["id"] for _, s in seen])
    for forum, s in seen:
        add({"type": "forum", "forum": forum, "uid": s["uid"], "handle": s["handle"], "url": s["url"], "seen_on": _iso(s["seen_at"]), "status": s["status"],
             "joined_on": _iso(s["joined_on"]), "key_fpr": s["key_fpr"], "sources": _sources(rests.get(s["id"])) if s["counts"] else 0}, s["classification"], rests.get(s["id"]), is_=s["id"])
    ties = groups.for_profile(conn, user, pid)
    of_ties = {t["claim"]["id"] for t in ties if t["claim"]} | {r["claim_id"] for r in all_rows(
        conn, "SELECT r.claim_id FROM relationship r JOIN claim c ON c.id = r.claim_id WHERE c.profile_id = %s", (pid,))}
    said = [c for c in claims.for_profile(conn, user, pid, policy.current(conn)["content"]) if c["section"] in SECTIONS and c["id"] not in of_ties]
    rests = _rests(conn, "claim_item", "claim_id", [c["id"] for c in said] + list(of_ties), "AND x.role = 'SUPPORTS'")
    for c in said:
        add({"type": "claim", "section": c["section"], "about": c["label"], "value": c["value"], "stance": c["stance"], "confidence": c["confidence"],
             "sources": _sources(rests.get(c["id"])), "valid_from": _iso(c["valid_from"]), "valid_to": _iso(c["valid_to"])}, c["classification"], rests.get(c["id"]), is_=c["id"])
    happened = events.for_profile(conn, user, pid)
    rests = rests | _rests(conn, "event_item", "event_id", [e["id"] for e in happened])
    for e in happened:
        part = next((x["part"] for x in e["participants"] if x.get("profile") and str(x["profile"]["id"]) == str(pid)), "")
        add({"type": "event", "kind": e["kind"], "title": e["title"], "starts_on": _iso(e["starts_on"]), "ends_on": _iso(e["ends_on"]), "precision": e["precision"],
             "summary": e["summary"], "location": e["location"], "part": part or "", "confidence": e["confidence"], "sources": _sources(rests.get(e["id"]))},
            e["classification"], rests.get(e["id"]), is_=e["id"])
    ends = {r["id"]: r for r in all_rows(conn, """SELECT r.id, r.classification, o.visibility, o.classification AS other_label, c.classification AS claim_label
              FROM relationship r LEFT JOIN claim c ON c.id = r.claim_id LEFT JOIN profile o ON o.id = CASE WHEN r.source_id = %(p)s THEN r.target_id ELSE r.source_id END
             WHERE r.id = ANY(%(ids)s)""", {"p": pid, "ids": [t["id"] for t in ties]})}
    names = told.names([t["other"]["id"] for t in ties if t["other"]["id"]])
    for t in ties:
        if t["suggested"]:          # nobody here has said that it is so
            continue
        end, claim_id = ends[t["id"]], t["claim"] and t["claim"]["id"]
        add({"type": "tie", "relation": t["type"], "direction": t["direction"], "name": t["other"]["name"], "role": t["role"], "valid_from": _iso(t["valid_from"]),
             "valid_to": _iso(t["valid_to"]), "confidence": t["claim"] and t["claim"]["confidence"], "sources": _sources(rests.get(claim_id))},
            # The label of what a tie rests on is kept on its claim, and the tie is no less secret than that.
            access.strictest(end["classification"], end["other_label"] or "CLEAR", end["claim_label"] or "CLEAR"), rests.get(claim_id),
            "Only named people may open the profile at the other end." if end["visibility"] == "RESTRICTED" else None, is_=t["id"],
            named=names.get(t["other"]["id"], {}).get(f"alias:{handle(t['other']['name'])}", []))
    for i in all_rows(conn, """SELECT i.id, i.title, i.branding, i.classification, encode(b.sha256, 'hex') AS sha256, b.size, encode(o.sha256, 'hex') AS original, o.size AS original_size,
                                      r.origin, r.label, t.partner_id
                                 FROM item i JOIN blob b ON b.id = i.display_blob_id JOIN blob o ON o.id = i.blob_id
                                 LEFT JOIN share_receipt r ON r.item_id = i.id LEFT JOIN share_thread t ON t.id = r.thread_id
                                WHERE i.profile_id = %(id)s AND i.kind = 'IMAGE' AND i.branding IS NOT NULL AND i.state <> 'RULED_OUT' AND i.purged_at IS NULL
                                  AND i.classification <= %(clearance)s::tlp ORDER BY i.created_at, i.id""", access.params(user, id=pid)):
        # A picture taken from a partner goes by the bytes that came, which is how the two sides know it for the same one.
        sha, size = (i["original"], i["original_size"]) if i["origin"] else (i["sha256"], i["size"])
        add({"type": "picture", "sha256": sha, "size": size, "branding": i["branding"], "title": i["title"]}, i["classification"],
            [i] if i["origin"] else None, None if size <= PICTURE else "The picture is larger than a partner accepts.")
    return sorted(out.values(), key=lambda e: KINDS.index(e["type"]))


def _iso(day) -> str | None:
    return day.isoformat()[:10] if day else None


def _sources(rests: list[dict] | None) -> int:
    """Separate sources among what was judged. What only waits as a possible does not count."""
    return len({r["origin_group"] for r in rests or [] if r["state"] in _JUDGED})


def why_not(e: dict, partner_id, most: str | None, covered: bool) -> str | None:
    """Why this entry of ours does not go to this partner, in words, or None when it may."""
    if e["stays"]:
        return e["stays"]
    if not covered:
        return NOT_CHOSEN
    if most is None:
        return "Nothing may leave for this firm yet. An administrator allows it under Sharing, API access."
    if TLP.index(e["label"]) > TLP.index(most):
        return f"It is {LABELS['tlp'][e['label']]}, and this firm gets {LABELS['tlp'][most]} at most."
    for told in e["from_partner"]:
        if str(told["partner_id"]) == str(partner_id):
            return "It came from this firm."
        if told["label"] not in ("CLEAR", "GREEN"):
            return f"Another firm told us under {LABELS['tlp'][told['label']]}. It is theirs to pass on."
    return None


def now(conn: Conn, p: dict) -> dict[str, dict]:
    """{key: entry} of what is on this profile, read as its owner would with every clearance. For deciding, never for showing."""
    reader = User(str(p["owner_id"]), "Correl8", "", "VIEWER", "RED", frozenset(access.RESTRICTED), "", dt.datetime(2000, 1, 1, tzinfo=dt.UTC))
    return {e["key"]: e for e in of_profile(conn, reader, p)}


def have(conn: Conn, p: dict) -> dict[str, str]:
    """{key: digest} of what is on this profile, whoever may read it. For counting what is new, never for showing."""
    return {k: e["digest"] for k, e in now(conn, p).items()}


def refusal(e: dict, exc: Refused) -> dict:
    return {"key": e["key"], "what": in_words(e)[:300], "why": exc.message}


__all__ = ["KINDS", "MOST", "Unreadable", "apart", "details", "digest", "have", "words", "in_words", "of_profile", "outgoing", "ours_everywhere", "read", "text", "why_not"]
