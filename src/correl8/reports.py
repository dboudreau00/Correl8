"""Finished files: reports, working exports, STIX bundles and evidence packs.

Each is built from a frozen version, never from the live page, and kept in the locked reports bucket. Words in a report
come from analysts and from the people they track, so every value a template prints goes through `show`: what is
invisible or changes the reading direction is spelled out, and links are broken so that nobody opens one by accident.
"""
from __future__ import annotations

import copy
import datetime as dt
import io
import logging
import math
import os
import re
import unicodedata
from functools import lru_cache
from importlib.resources import files

from jinja2 import Environment, FunctionLoader, StrictUndefined
from markupsafe import Markup

from correl8 import (
    access,
    alerts,
    crypto,
    exports,
    forums,
    gates,
    groups,
    ledger,
    ownership,
    payments,
    store,
    versions,
    views,
    when,
)
from correl8.accounts import TLP, User
from correl8.db import Conn, all_rows, one, value
from correl8.errors import Refused, conflict, invalid, not_found
from correl8.sandbox.common import UNSEEN
from correl8.vocab import DIMENSIONS, LABELS, MOTIVATIONS

log = logging.getLogger("correl8.reports")
TYPES = tuple(LABELS["report_type"])
OPTIONAL = ("BEHAVIOUR", "IDEOLOGY")
#: Reports that carry branding pictures, and how many one prints. The rest are exhibits like these.
_BRANDED, _MOST_PICTURES = ("ACTOR", "EVIDENCE_PACK"), 12
_PDF = "application/pdf"
_FILES = {"STIX": ("json", "application/stix+json;version=2.1"), "EVIDENCE_PACK": ("zip", "application/zip")}


# -- text that is safe to read --------------------------------------------------------------------------------

_UNSEEN = re.compile(f"[{UNSEEN}]")
_SCHEME = re.compile(r"(?i)\b(https?|ftps?)(?=://)")
_OTHER_SCHEME = re.compile(r"(?i)\b(?!hxxps?:|fxps?:)(javascript|data|mailto|tg|file|magnet|tox|xmpp|[a-z][a-z0-9+.-]{1,20}(?=://)):(?=\S)")
_DOTS = "[.\u3002\uff0e\uff61]"
_DOMAIN = re.compile(rf"(?<=[\w-]){_DOTS}(?=(?:[\w-]{{1,63}}{_DOTS}){{0,12}}(?:[^\W\d_]{{2,63}}|xn--[\w-]{{1,59}})(?![\w-]))")
_IPV4 = re.compile(r"(?<![\d.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\d.])")


def visible(text: str) -> str:
    """Control, direction and invisible characters, written out. A name must not read as something it is not."""
    return "".join(ch if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp") and not _UNSEEN.match(ch)
                   else f"[U+{ord(ch):04X}]" for ch in text)


def defang(text: str) -> str:
    text = _OTHER_SCHEME.sub(r"\1[:]", _SCHEME.sub(lambda m: {"h": "hxxp", "f": "fxp"}[m[1][0].lower()] + ("s" if m[1][-1] in "sS" else ""), text))
    return _DOMAIN.sub("[.]", _IPV4.sub(r"\1[.]\2[.]\3[.]\4", text))


def show(v) -> str:
    return "" if v is None else defang(visible(v)) if isinstance(v, str) else str(v)


def _when(v, with_time: bool = False) -> str:
    if not v:
        return "not known"
    t = dt.datetime.fromisoformat(v) if isinstance(v, str) else v
    day = f"{t.day} {t:%b %Y}"
    return f"{day}, {t:%H:%M} UTC" if with_time and isinstance(t, dt.datetime) else day


def _event_day(e: dict) -> str:
    first = dt.date.fromisoformat(e["starts_on"])
    said = {"YEAR": f"{first:%Y}", "MONTH": f"{first:%B %Y}"}.get(e["precision"], _when(e["starts_on"]))
    if e.get("starts_time"):        # a time of day, as it was entered and in UTC
        return when.event_times(e)
    if not e["ends_on"] or e["ends_on"] == e["starts_on"]:
        return said
    last = dt.date.fromisoformat(e["ends_on"])
    until = {"YEAR": f"{last:%Y}", "MONTH": f"{last:%B %Y}"}.get(e["precision"], _when(e["ends_on"]))
    return said if until == said else f"{said} to {until}"


def _word(kind: str, code) -> str:
    return LABELS[kind].get(code, str(code)) if code is not None else ""


@lru_cache
def _env() -> Environment:
    def source(name: str):
        return (files("correl8") / "templates" / name).read_text(encoding="utf-8")
    env = Environment(loader=FunctionLoader(source), autoescape=True, undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True,
                      finalize=lambda v: v if isinstance(v, Markup) else show(v))
    env.filters |= {"day": _when, "time": lambda v: _when(v, True), "event_day": _event_day, "zip": zip}
    env.globals["moment"] = when.moment
    env.globals |= {"word": _word, "dimensions": DIMENSIONS, "motivations": MOTIVATIONS, "labels": LABELS, "belongs": ownership.belongs,
                    "how_much": payments.how_much, "end_of": payments.in_report, "outside": forums.OUTSIDE}
    return env


def _pdf(html: str, pictures: dict[str, bytes] | None = None) -> bytes:
    """PDF/A, with every fetch refused but that of `pictures`, {address: WebP or PNG}, which are in memory already. A report that asks
    for anything outside itself is not finished, it is a fault."""
    from weasyprint import HTML
    from weasyprint.urls import FatalURLFetchingError, URLFetcherResponse

    def given(url, *_, **__):
        if pictures is None or url not in pictures:
            raise FatalURLFetchingError(url)
        return URLFetcherResponse(url, pictures[url], {"Content-Type": "image/webp" if pictures[url][:4] == b"RIFF" else "image/png"})
    try:
        return HTML(string=html, url_fetcher=given).write_pdf(pdf_variant="pdf/a-2u", dpi=300)
    except FatalURLFetchingError as exc:
        raise RuntimeError("a report tried to fetch something") from exc


# -- choosing what goes in ------------------------------------------------------------------------------------

def select(content: dict, include, *, identity: bool = True, top: str = "RED", branding: bool = True) -> dict:
    """A copy of a version's content with only what this output may carry. Exhibits nothing cites any more go too, and
    those that stay keep their numbers, so E3 is the same file in every report from a version."""
    c = copy.deepcopy(content)
    identity = identity and c["include_identity"]
    shut = {s for s in OPTIONAL if s not in include} | (set() if identity else {"IDENTITY"})
    low = lambda rows: [r for r in rows if TLP.index(r.get("classification") or "CLEAR") <= TLP.index(top)]  # noqa: E731
    c["left_out"] = [s for s in content["sections"] if s in shut and s in OPTIONAL]
    c["include_identity"] = identity
    c["claims"] = [x for x in low(c["claims"]) if x["section"] not in shut]
    kept = {x["id"] for x in c["claims"]}
    c["key_judgements"] = [j for j in c["key_judgements"] if j in kept or j not in {x["id"] for x in content["claims"]}]
    for name, section in (("indicators", "BEHAVIOUR"), ("motivations", "IDEOLOGY")):
        c[name] = [] if section in shut else [x for x in c[name] if x["claim_id"] in kept]
    c["hypotheses"] = [h for h in c["hypotheses"] if identity or not h["names_person"]]
    c["relationships"] = [r for r in c["relationships"] if (not r["claim_id"] or r["claim_elsewhere"] or r["claim_id"] in kept) and low([r]) and low([r["other"]])]
    c["accounts"], c["events"], c["rejected"] = low(c["accounts"]), low(c["events"]), low(c["rejected"])
    c["payments"] = low(c["payments"]) if "payments" in c else None       # None: a version from before they were kept with it
    c["forums"] = forums.low(c["forums"], top) if "forums" in c else None       # None as well
    for end in (x[side] for x in c["payments"] or () for side in ("sender", "receiver") if x[side]):
        end["profiles"] = low(end["profiles"])
    c["fingerprints"], c["comparisons"] = low(c["fingerprints"]), [x for x in low(c["comparisons"]) if low([x["other"]])]
    c["branding"] = low(c.get("branding", [])) if branding else []       # versions from before it was kept have none
    c["claims"] = groups.named_in(c["claims"], c["relationships"])
    for x in c["claims"]:
        x["items"] = low(x["items"])
    rests_on = cited(c)
    c["exhibits"] = [e for e in low(c["exhibits"]) if e["id"] in rests_on]
    c.pop("classification")
    c["sections"], c["classification"] = versions.sections_in(c), versions.strictest_in(c)
    # Why a restricted section was not assessed is said only in a file that lists the section, and so is closed to the rest.
    c["assessments"] = [a | {"reason": ""} if a["section"] in access.RESTRICTED and a["section"] not in c["sections"] else a for a in c["assessments"]]
    return c


def cited(c: dict) -> set:
    """Ids of the exhibits that something in this content rests on."""
    return {i["id"] for x in c["claims"] for i in x["items"]} | {i for e in c["events"] for i in e["items"]} \
        | {a["item_id"] for a in c["accounts"]} | {i for h in c["hypotheses"] for i in h["stances"]} \
        | {q["item_id"] for x in c["indicators"] for q in x["excerpts"]} | {b["id"] for b in c["branding"]} \
        | {i for p in c["payments"] or () for i in p["items"]} | {s["item_id"] for a in c["forums"] or () for s in a["sightings"]}


def judgements(content: dict) -> list[dict]:
    """The claims behind the key judgements. One with no claim under it fails the build: it would be somebody's word."""
    by_id = {c["id"]: c for c in content["claims"]}
    loose = [j for j in content["key_judgements"] if j not in by_id]
    if loose or any(c["key_judgement"] and c["id"] not in content["key_judgements"] for c in content["claims"]):
        raise conflict("A key judgement in this version has no claim behind it, so the report was not built.",
                       ["Submit a new version. If that fails as well, tell an administrator."])
    return [by_id[j] for j in content["key_judgements"]]


def _chart(content: dict) -> dict | None:
    """The actor and up to fourteen ties around it, as coordinates for a drawing."""
    ties = {}
    for r in content["relationships"]:
        ties.setdefault((r["other"]["id"] or r["other"]["display_name"]), r)
    shown = list(ties.values())[:14]
    if not shown:
        return None
    nodes = []
    for n, r in enumerate(shown):
        angle = 2 * math.pi * n / len(shown) - math.pi / 2
        x, y = 320 + 235 * math.cos(angle), 150 + 112 * math.sin(angle)
        name = show(r["other"]["display_name"])
        nodes.append({"x": round(x, 1), "y": round(y, 1), "name": name[:22] + ("..." if len(name) > 22 else ""), "label": r["label"], "sign": r["sign"], "w": 3.9 * len(r["label"]) + 4,
                      "mx": round((x * 1.15 + 320 * 0.85) / 2, 1), "my": round((y * 1.15 + 150 * 0.85) / 2, 1)})
    name = show(content["profile"]["display_name"])
    return {"nodes": nodes, "centre": name[:22] + ("..." if len(name) > 22 else ""), "more": len(ties) - len(shown)}


def _gallery(content: dict) -> dict:
    """The pictures an actor report prints, by kind. The newest of every kind comes before the second newest of any, so that
    thirty avatars do not push out the one logo."""
    by_kind = {k: [b for b in content["branding"] if b["branding"] == k] for k in LABELS["branding"]}
    chosen = sorted(((n, k) for k, rows in by_kind.items() for n in range(len(rows))), key=lambda c: c[0])[:_MOST_PICTURES]
    kinds = [(k, rows[:sum(c[1] == k for c in chosen)]) for k, rows in by_kind.items()]
    return {"kinds": [(k, rows) for k, rows in kinds if rows], "more": len(content["branding"]) - len(chosen)}


def in_gallery(content: dict) -> list[dict]:
    return [b for _, rows in _gallery(content)["kinds"] for b in rows]


def pictures(conn: Conn, rows: list[dict]) -> dict[str, bytes]:
    """{address in the page: bytes} of these pictures, each the very copy whose hash the version holds. They were remade by the
    confined reader, and anything that is not the WebP it makes is refused."""
    out: dict[str, bytes] = {}
    for b in (b for b in rows if b["shown"] and f"picture:{b['shown']}" not in out):
        blob = one(conn, "SELECT d.* FROM item i JOIN blob d ON d.id = i.display_blob_id WHERE i.id = %s AND d.sha256 = %s",
                   (b["id"], bytes.fromhex(b["shown"])))
        try:
            if blob is None:
                raise crypto.Tampered("another copy is shown now")
            with store.handle(blob) as f:
                data = f.read()
        except crypto.Tampered as exc:
            raise conflict(f"The copy of “{b['title']}” that this version was made with is not there any more, so the report was not built.",
                           ["Open the picture in Evidence, and tell an administrator if it is not shown."]) from exc
        if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
            raise conflict(f"The stored copy of “{b['title']}” is not a picture, so the report was not built.", ["Tell an administrator."])
        out[f"picture:{b['shown']}"] = data
    return out


def _context(version: dict, content: dict, type_: str, include_reason: str, now: dt.datetime, recorded=None) -> dict:
    """`recorded` are the sections of the whole version, where `content` is a choice from it."""
    recorded = content["sections"] + content["left_out"] if recorded is None else recorded
    numbers = {c["id"]: f"C{n}" for n, c in enumerate(content["claims"], 1)}
    approved = next((r for r in reversed(version["reviews"]) if r["decision"] == "APPROVED"), None)
    return {"c": content, "p": content["profile"], "v": version, "type": type_, "now": now, "judgements": judgements(content),
            "chart": _chart(content), "gallery": _gallery(content), "numbers": numbers, "by_id": {c["id"]: c for c in content["claims"]},
            "exhibit": {e["id"]: e["number"] for e in content["exhibits"]}, "include_reason": include_reason, "approved": approved,
            "working": type_ == "WORKING", "title": LABELS["report_type"][type_], "custom": None, "reasons": True, "sources": True,
            "assessed": {a["section"]: a for a in content["assessments"]},
            "unassessed": [a for a in content["assessments"] if not a["assessed"] and a["section"] not in recorded]}


def html(version: dict, content: dict, type_: str, include_reason: str = "", now: dt.datetime | None = None) -> str:
    """The page a PDF is made from. `version` is a Version as the API shapes it."""
    page = "one_page.html" if type_ == "ONE_PAGE" else "report.html"
    return _env().get_template(page).render(_context(version, content, type_, include_reason, now or dt.datetime.now(dt.UTC)))


# -- making ---------------------------------------------------------------------------------------------------

def _types_for(v: dict) -> list[str]:
    return ["ONE_PAGE", v["purpose"], "STIX", "EVIDENCE_PACK"] if v["purpose"] in ("ACTOR", "ATTRIBUTION") else []


def possible(conn: Conn, user: User, v: dict, content: dict) -> list[str]:
    """Report types this person could ask for now."""
    from correl8 import stix
    if not user.can_write or v["state"] not in ("COMPLETE", "WORKING") or versions.outdated(conn, v, content):
        return []
    nameless = select(content, (), identity=False)
    custom = ["CUSTOM"] if versions.cleared(user, nameless["classification"], nameless["sections"]) else []
    plain = select(content, ())
    if v["state"] == "WORKING" or not versions.cleared(user, plain["classification"], plain["sections"]):
        return custom
    return [t for t in _types_for(v) if (t != "STIX" or not stix.refusals(content)) and (t != "EVIDENCE_PACK" or plain["exhibits"])] + custom


def refused(v: dict, content: dict, offered: list[str]) -> list[dict]:
    """[{type, why}] of the reports that the others of this version can be made beside. `offered` is what `possible` gave: when it
    holds no report at all, the reason is another one, and is said elsewhere."""
    from correl8 import stix
    if "ONE_PAGE" not in offered:
        return []
    why = {"STIX": " ".join(stix.refusals(content)), "EVIDENCE_PACK": "Nothing in this version rests on evidence."}
    return [{"type": t, "why": why[t]} for t in _types_for(v) if t not in offered and t in why]


def make(conn: Conn, user: User, version_id, *, type_: str, include=(), include_reason: str = "") -> dict:
    """Build one file from a completed version and lock it away. Call it inside `gates.remembering`."""
    from correl8 import stix
    v = versions.open_version(conn, user, version_id)
    access.open_profile(conn, user, v["profile_id"], write=True)       # held until the report is stored
    v = versions.load(conn, version_id)
    include, reason = sorted(set(include)), include_reason.strip()
    if type_ not in TYPES or set(include) - set(OPTIONAL):
        raise invalid("That is not a report Correl8 makes.")
    if type_ not in _types_for(v):
        raise invalid("A working export is made from the profile page." if type_ == "WORKING" else
                      f"Version {v['number']} was not submitted for that. Submit the profile as {_word('purpose', type_).lower()} first."
                      if type_ in ("ACTOR", "ATTRIBUTION") else "Reports are made from submitted versions.")
    if v["state"] != "COMPLETE":
        raise conflict("Reports are made from a completed version, and this one is not complete.", [versions.may_review(user, v)["why"]])
    content = versions.content_of(conn, v)
    why = versions.outdated(conn, v, content)
    if why:
        raise conflict("The evidence under this version changed, so no new report can be made from it. Submit a new version.", why)
    gates.need_intact(conn, v["profile_id"])
    for s in include:
        access.need_section(user, s)
        if s not in v["sections"]:
            raise invalid(f"This version holds no {_word('claim_section', s).lower()} section to include.")
    if include and len(reason) < 5:
        raise invalid("Say why the restricted sections are included. The reason is printed and recorded.")
    if type_ == "STIX":
        stop = stix.refusals(content)
        if "BEHAVIOUR" in include:
            stop.append("Behaviour is never part of a STIX export.")
        if stop:
            raise conflict("This version cannot be exported as STIX.", stop)
        part = select(content, include, identity=False, top=stix.TOP, branding=False)
    else:
        part = select(versions.with_reviews(conn, content), include, branding=type_ in _BRANDED)
    return _store(conn, user, v, part, type_, reason if include else "")


def make_working(conn: Conn, user: User, profile_id) -> dict:
    """A watermarked copy of the page as it stands, without restricted sections."""
    v = versions.working(conn, user, profile_id)
    gates.need_intact(conn, v["profile_id"])
    return _store(conn, user, v, select(versions.content_of(conn, v), ()), "WORKING", "")


def _store(conn: Conn, user: User, v: dict, content: dict, type_: str, reason: str, *, page=None, called: str = "", **more) -> dict:
    """`page(version, now)` gives the HTML and the pictures of a custom report, `called` what its file name ends in, and `more`
    goes into the ledger row."""
    from correl8 import stix
    if not versions.cleared(user, content["classification"], content["sections"]):
        raise Refused(403, "This version holds material you are not cleared for, so you cannot make this report from it.")
    version = versions.shaped(conn, user, [v], printing=True)[0]
    # Everything slow comes first: the ledger is written last, because nothing else can be recorded while it is held.
    checked = gates.rehash(conn, [e["id"] for e in content["exhibits"]]) if type_ not in ("WORKING", "STIX") else []
    ours: dict = {}
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    from correl8 import audit
    # The signing key's fingerprint and the head of the ledger at this moment, for the cover and the pack's manifest.
    version["seal"] = audit.seal(conn)
    if type_ == "STIX":
        ours["bundle.json"] = stix.bundle(version, content)
        received = store.receive(io.BytesIO(ours["bundle.json"]))
    elif type_ == "EVIDENCE_PACK":
        exports.hold_back(conn, content["exhibits"])
        readme = _env().get_template("pack_readme.txt").render(v=version, c=content, p=exports.case_file(conn, content), now=now)
        received, ours = exports.evidence_pack(conn, version, content, readme)
    else:
        version["latest"] = v["latest"]
        text, shown = page(version, now) if page else \
            (html(version, content, type_, reason, now), pictures(conn, in_gallery(content)) if type_ == "ACTOR" else {})
        # Our own file, so the limit on uploads is not for it.
        received = store.receive(io.BytesIO(_pdf(text, shown)), exports.PACK_LIMIT)
    try:
        ext, media = _FILES.get(type_, ("pdf", _PDF))
        slug, end = (re.sub(r"[^a-z0-9]+", "-", x.lower()).strip("-")[:60].strip("-") for x in (content["profile"]["display_name"], called))
        name = f"{slug or 'profile'}-v{v['number']}-{type_.lower().replace('_', '-')}{'-' + end if end else ''}.{ext}"
        days = value(conn, "SELECT (content->'retention'->>'report_days')::int FROM policy_version WHERE id = "
                     "(SELECT policy_id FROM profile_version WHERE id = %s)", (v["id"],))
        blob = store.put(conn, received, where=store.REPORTS, media_type=media, filename=name, created_by=user.id,
                         locked_until=now + dt.timedelta(days=days))
    finally:
        os.unlink(received.path)
    exports.remember(conn, ours | {name: received})
    id_ = value(conn, """INSERT INTO report (version_id, profile_id, type, sections, classification, blob_id, created_by, include_reason)
                         VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (v["id"], v["profile_id"], type_, content["sections"], content["classification"], blob["id"], user.id, reason))
    versions.holds(conn, "report", id_, content)
    checked = gates.rehashed(conn, user, checked)
    ledger.record(conn, user, "REPORT_MADE", "report", id_, v["profile_id"], type=type_, version=v["number"], sections=content["sections"],
                  sha256=received.sha256.hex(), include_reason=reason or None, exhibits=[e["id"] for e in content["exhibits"]], files_checked=checked, **more)
    return _shape(one(conn, _ROW + "WHERE r.id = %s", (id_,)))


# -- reading --------------------------------------------------------------------------------------------------

_ROW = """SELECT r.*, v.number, greatest(r.classification, (SELECT max(l.classification) FROM report_holds h JOIN labelled l ON l.id = h.object_id
                                                             WHERE h.report_id = r.id)) AS label, b.sha256, b.size, b.filename, b.locked_until, u.name AS by_name,
                 p.kind, p.display_name, p.classification AS profile_classification
            FROM report r JOIN profile_version v ON v.id = r.version_id JOIN blob b ON b.id = r.blob_id
            JOIN profile p ON p.id = r.profile_id JOIN app_user u ON u.id = r.created_by """
#: A file cannot be shown in part, so one holding anything this reader may not open is absent. That counts what was labelled
#: higher since it was made.
_READABLE = f"""{access.VISIBLE} AND r.classification <= %(clearance)s::tlp AND NOT r.sections && %(shut)s::text[]
                AND NOT EXISTS (SELECT 1 FROM report_holds h JOIN labelled l ON l.id = h.object_id
                                 WHERE h.report_id = r.id AND l.classification > %(clearance)s::tlp)
                AND NOT EXISTS (SELECT 1 FROM report_holds h JOIN profile q ON q.id = h.object_id WHERE h.report_id = r.id AND NOT {access.under(access.VISIBLE, "p", "q")})"""


def _params(user: User, **more) -> dict:
    return access.params(user, shut=[s for s in access.RESTRICTED if s not in user.sections], **more)


def _shape(r: dict) -> dict:
    return {**{k: r[k] for k in ("id", "type", "sections", "size", "filename", "locked_until", "superseded_at", "superseded_reason", "created_at")},
            "classification": r["label"],
            "profile": {"id": r["profile_id"], "kind": r["kind"], "display_name": r["display_name"], "classification": r["profile_classification"]},
            "version": r["number"], "sha256": bytes(r["sha256"]).hex(), "created_by": views.person(r["created_by"], r["by_name"])}


def for_profile(conn: Conn, user: User, profile_id) -> list[dict]:
    return [_shape(r) for r in all_rows(conn, _ROW + f"WHERE r.profile_id = %(id)s AND {_READABLE} ORDER BY r.created_at DESC, r.id",
                                        _params(user, id=profile_id))]


def listing(conn: Conn, user: User, *, profile_id=None, type_: str | None = None, superseded: bool | None = None, q: str | None = None,
            limit: int = 50, offset: int = 0) -> dict:
    """Page<ReportRow>, newest first."""
    find = "%" + re.sub(r"([\\%_])", r"\\\1", q.strip()) + "%" if q and q.strip() else None
    params = _params(user, id=profile_id, type=type_, old=superseded, q=find, limit=limit, offset=offset)
    where = f"""WHERE {_READABLE} AND (%(id)s::uuid IS NULL OR r.profile_id = %(id)s) AND (%(type)s::text IS NULL OR r.type = %(type)s)
                  AND (%(old)s::boolean IS NULL OR (r.superseded_at IS NOT NULL) = %(old)s)
                  AND (%(q)s::text IS NULL OR p.display_name ILIKE %(q)s OR b.filename ILIKE %(q)s)"""
    return {"rows": [_shape(r) for r in all_rows(conn, _ROW + where + " ORDER BY r.created_at DESC, r.id LIMIT %(limit)s OFFSET %(offset)s", params)],
            "total": value(conn, f"SELECT count(*) FROM report r JOIN profile p ON p.id = r.profile_id JOIN blob b ON b.id = r.blob_id {where}", params)}


def _open(conn: Conn, user: User, report_id) -> dict:
    row = one(conn, _ROW + f"WHERE r.id = %(id)s AND {_READABLE}", _params(user, id=report_id))
    if row is None:
        raise not_found("That report")
    return row


def download(conn: Conn, user: User, report_id) -> tuple[str, str, str]:
    """(local path, file name, media type). The caller removes the file. Raises `crypto.Tampered` when the stored file
    is not the one that was made."""
    row = _open(conn, user, report_id)
    blob = store.get(conn, row["blob_id"])
    path = store.fetch(blob)
    try:
        ledger.record(conn, user, "REPORT_DOWNLOADED", "report", row["id"], row["profile_id"], type=row["type"], version=row["number"],
                      sha256=bytes(row["sha256"]).hex(), superseded=row["superseded_at"] is not None)
    except BaseException:
        os.unlink(path)
        raise
    return path, ("SUPERSEDED-" if row["superseded_at"] else "") + row["filename"], blob["media_type"]


def damaged(conn: Conn, user: User, report_id) -> None:
    """On record, in a transaction of its own, because the download that found it is refused."""
    row = _open(conn, user, report_id)
    ledger.record(conn, user, "REPORT_DAMAGED", "report", row["id"], row["profile_id"], sha256=bytes(row["sha256"]).hex())
    alerts.tell_admins(conn, "INTEGRITY", f"A stored report ({row['filename']}) no longer matches its hash. Check the storage server.", row["profile_id"])


def is_ours(conn: Conn, sha256: bytes) -> bool:
    """Whether Correl8 made this file. Such a file is marked CORREL8_EXPORT on arrival and never supports a claim."""
    return value(conn, """SELECT 1 WHERE EXISTS (SELECT 1 FROM exported_file WHERE sha256 = %(s)s)
                              OR EXISTS (SELECT 1 FROM blob WHERE sha256 = %(s)s AND bucket = 'reports')
                              OR EXISTS (SELECT 1 FROM blob b JOIN item i ON i.blob_id = b.id WHERE b.sha256 = %(s)s AND i.origin = 'ANALYSIS_STYLE')
                              -- Part of a pack that came back. Not an exhibit in it that also arrived on its own.
                              OR (EXISTS (SELECT 1 FROM blob b JOIN item i ON i.blob_id = b.id WHERE b.sha256 = %(s)s AND i.origin = 'CORREL8_EXPORT')
                                  AND NOT EXISTS (SELECT 1 FROM blob b JOIN item i ON i.blob_id = b.id WHERE b.sha256 = %(s)s AND i.origin = 'EXTERNAL'))""",
                 {"s": sha256}) is not None


def is_ours_text(conn: Conn, text: str) -> bool:
    """Whether these are the words of one of our own analyses, tables or packs, whatever became of the spaces and line breaks."""
    return bool(text.strip("\ufeff \r\n\t")) and value(conn, "SELECT 1 FROM exported_file WHERE sha256 = %s", (exports.text_mark(text),)) is not None
