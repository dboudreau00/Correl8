"""Full review of 0.5.0, area 2: every GET route, asked by people who may not open a closed profile, a stricter label or a restricted section."""
from __future__ import annotations

import importlib
import re
import uuid

import make
import pytest
import wallets
from api import Browser
from test_gates_versions import ready, stored, submit
from test_reports_exports import order

from correl8 import alerts
from correl8.api import ROUTERS
from correl8.db import Jsonb, all_rows, value

MARK = "zqx"        # every secret word starts with it


def secret(what: str) -> str:
    return f"{MARK}{what}{uuid.uuid4().hex[:8]}"


def sent(r, *codes):
    assert r.status_code in (codes or (200, 202, 204)), (r.request.method, str(r.request.url), r.text[:600])
    return r.json() if r.content and "json" in r.headers.get("content-type", "") else None


def gets() -> list[str]:
    out = []
    for name in ROUTERS:
        for route in importlib.import_module(f"correl8.api.{name}").router.routes:
            if "GET" in route.methods and not route.path.startswith(("/partners", "/sharing", "/auth")):
                out.append(route.path)
    return out


#: Tables whose ids a route takes, by the word before {id}.
KIND = {"profiles": ("profile",), "items": ("item",), "events": ("event",), "imports": ("import_batch",), "versions": ("profile_version",), "reports": ("report",)}


def ids_of(conn, table: str, pid) -> list[str]:
    if table == "profile":
        return [str(pid)]
    if table == "event":
        return [str(r["id"]) for r in all_rows(conn, "SELECT event_id AS id FROM event_participant WHERE profile_id = %s", (pid,))]
    return [str(r["id"]) for r in all_rows(conn, f"SELECT id FROM {table} WHERE profile_id = %s", (pid,))]


TABLES = ("profile", "item", "event", "import_batch", "profile_version", "report", "claim", "alias", "account", "payment", "forum_account", "note", "task", "hypothesis",
          "indicator", "motivation")


def urls(route: str, conn_ids: dict, extra_ids=()) -> list[str]:
    """The route filled in with every id of its kind."""
    out = [route]
    if "{id}" in route:
        kind = route.split("/")[1]
        out = [route.replace("{id}", i) for t in KIND.get(kind, ()) for i in conn_ids.get(t, [])]
    if "{fmt}" in route:
        out = [u.replace("{fmt}", "csv") for u in out]
    return out


QUERIES = {
    "/profiles/{id}/export.csv": [{"table": t} for t in ("identifiers", "claims", "evidence", "timeline", "relationships", "payments", "indicators", "forums")],
    "/profiles/{id}/history": [{"limit": 200}], "/ledger": [{"limit": 200}, {"limit": 200, "view": "exports"}], "/profiles/{id}/network": [{"depth": 1}, {"depth": 2}],
    "/profiles/{id}/gates": [{"purpose": p} for p in ("ACTOR", "ATTRIBUTION", "STIX", "WORKING")],
    "/profiles": [{"limit": 200}, {"limit": 200, "sort": "completeness"}, {"limit": 200, "q": "gorse"}], "/items": [{"limit": 200}, {"limit": 200, "expiring": "true"}, {"limit": 200, "branding": "any"}],
    "/events": [{"limit": 200}], "/reports": [{"limit": 200}], "/alerts": [{"limit": 200}], "/tasks": [{}, {"mine": "true"}, {"done": "true"}], "/items/{id}/custody": [{"limit": 200}],
}


def sweep(b, have: dict, words: list[str], *, skip=()) -> list[tuple]:
    """(route, what) for everything of `words` that came back. Asks for each secret word as well: a search for it finds nothing."""
    found = []
    for route in gets():
        if route in skip:
            continue
        for url in urls(route, have):
            asked = QUERIES.get(route, [{}])
            if route == "/search":
                asked = [{"q": w} for w in words]
            elif route == "/profiles/similar":
                asked = [{"name": w} for w in words]
            elif route == "/compare":
                asked = [{"a": have["profile"][0], "b": have["other"][0]}]
            elif route in ("/profiles", "/items", "/events", "/reports"):      # not .csv: test_search_words_of_an_export_are_the_masters
                asked = [*asked, *({"q": w} for w in words)]
            for params in asked:
                r = b.get(url, params=params)
                assert r.status_code < 500, (url, params, r.text)
                echoed = str(params)
                body = r.text
                for w in words:
                    if w in body and not (w in echoed and route in ("/search",) and body.count(w) == 0):
                        found.append((route, str(params)[:60] if w not in echoed else "asked for it", w, body[max(0, body.find(w) - 160):body.find(w) + 60]))
                if "q" in params and params["q"] in words and r.status_code == 200 and "csv" not in url:
                    d = r.json()
                    n = d.get("total", 0) + sum((d.get("totals") or {}).values()) + len(d.get("forums", [])) + sum(len(i["profiles"]) + i["items"] + len(i["marked"]) + len(i["payments"]) for i in d.get("identifiers", []))
                    if n:
                        found.append((route, "a search counts it", params["q"], str(d)[:300]))
                if "name" in params and r.status_code == 200 and r.json():
                    found.append((route, "look-alike", params["name"], r.text[:200]))
    return found


def say(found) -> str:
    seen, out = set(), []
    for route, how, w, near in found:
        key = (route, how, re.sub(r"[0-9a-f]{8}$", "", w))
        if key not in seen:
            seen.add(key)
            out.append(f"{route} [{how}] {w}: ...{near}")
    return "\n".join(out)


@pytest.fixture
def closed(tx):
    """An open page that belongs to `low`, tied in every way to one that was open too and has been closed since."""
    with tx() as conn:
        high, low = make.user(conn), make.user(conn, clearance="AMBER")
        viewer, rev, admin = (make.user(conn, r, clearance="RED") for r in ("VIEWER", "REVIEWER", "ADMIN"))
        p, _ = ready(conn, low, kind="INDIVIDUAL", display_name="gorse_" + uuid.uuid4().hex[:6])
        c, _ = ready(conn, high, kind="INDIVIDUAL", display_name=secret("name"), summary=secret("summary"), case_reference=secret("case"), officer_in_case=secret("officer"),
                     legal_basis=secret("legal"), tags=[secret("tag")], roles=[secret("role")])
        g = make.profile(conn, high, secret("crew"), kind="GROUP")
    b, a, at, cat = Browser(high), Browser(low), f"/profiles/{p['id']}", f"/profiles/{c['id']}"
    sent(b.patch(cat, json={"subject_basis": "Because of " + secret("basis")}))
    sent(b.post(f"{cat}/aliases", json={"value": secret("alias"), "note": secret("aliasnote")}))
    mine, theirs, tox = wallets.btc(uuid.uuid4().hex), wallets.btc(uuid.uuid4().hex), uuid.uuid4().hex.upper() * 2
    for url, kind, v in ((at, "BTC_ADDR", mine), (cat, "BTC_ADDR", theirs), (at, "TOX_PK", tox), (cat, "TOX_PK", tox)):
        sent(b.post(f"{url}/accounts", json={"type": kind, "value": v, "note": secret("accnote") if url == cat else ""}))
    sent(b.post(f"{cat}/accounts", json={"type": "EMAIL", "value": secret("mail") + "@example.test", "platform": secret("platform")}))
    sent(b.post(f"{cat}/accounts", json={"type": "BTC_ADDR", "value": mine, "held_by": "EXCHANGE", "holder": secret("holder")}), 200, 409)
    with tx() as conn:
        pi = stored(conn, p, low, b"open text", title="Open item", kind="IMAGE", branding="LOGO", dhash=6148914691236517205)
        group = value(conn, "SELECT origin_group FROM item WHERE id = %s", (pi["id"],))
        ci = stored(conn, c, high, b"closed text", title=secret("itemtitle"), description=secret("itemdesc"), text_body=secret("itemtext"), group=group, exhibit_ref=secret("ref"), kind="IMAGE", branding="LOGO", dhash=6148914691236517205)
        chat = stored(conn, p, low, b"chat", kind="CHAT", provenance_class="OPEN_GROUP", title="Open chat", derived=Jsonb({"chat": {"kind": "x", "notes": []}}))
        conn.execute("INSERT INTO chat_speaker (item_id, speaker_key, speaker, message_count, profile_id) VALUES (%s, 'k', 'somebody', 3, %s)", (chat["id"], c["id"]))
        conn.execute("INSERT INTO item_identifier (item_id, type, value, norm, strong) VALUES (%s, 'TOX_PK', %s, %s, true) ON CONFLICT DO NOTHING", (pi["id"], tox, tox))
        conn.execute("INSERT INTO task (profile_id, title, assignee_id, created_by) VALUES (%s, %s, %s, %s)", (c["id"], secret("task"), low.id, high.id))
        conn.execute("""INSERT INTO style_comparison (profile_id, other_id, language, words, other_words, background, band, reasons, inputs, sides, created_by)
                        VALUES (%s, %s, 'en', 9, 9, 0, 'NO_BACKGROUND', '[]', '[]', '[]', %s)""", (p["id"], c["id"], high.id))
    sent(b.post(f"{cat}/notes", json={"body": secret("note")}))
    sent(b.post(f"{cat}/claims", json={"section": "OVERVIEW", "label": secret("claimlabel"), "value": secret("claimvalue"), "item_ids": [str(ci["id"])]}))
    sent(b.post(f"{cat}/hypotheses", json={"statement": secret("hypothesis")}))
    sent(b.post(f"{at}/relationships", json={"type": "COMMUNICATES_WITH", "direction": "BOTH", "other_id": str(c["id"]), "role": secret("tierole"), "item_ids": [str(pi["id"])]}))
    sent(b.post(f"{at}/relationships", json={"type": "MEMBER_OF", "direction": "OUT", "other_id": str(g["id"]), "role": secret("grouprole"), "item_ids": [str(pi["id"])]}))
    who = lambda *ps: [{"profile_id": str(x["id"]), "name": None, "part": ""} for x in ps]  # noqa: E731
    day = {"kind": "SALE", "starts_on": "2026-05-01", "precision": "DAY", "classification": "AMBER", "summary": "", "location": ""}
    sent(b.post("/events", json=day | {"title": "Open event", "participants": who(p, c), "item_ids": [str(pi["id"]), str(ci["id"])]}))
    sent(b.post("/events", json=day | {"title": secret("event"), "summary": secret("eventsummary"), "location": secret("place"), "participants": who(c), "item_ids": [str(ci["id"])]}))
    for url, item, note in ((at, pi, "open"), (cat, ci, secret("paynote"))):
        sent(b.post(f"{url}/payments", json={"sender": {"value": mine}, "receiver": {"value": theirs}, "amount": "0.5" if url == at else "0.7", "asset": "BTC", "chain": "Bitcoin",
                                             "paid_at": "2026-05-01T10:00:00Z", "note": note, "item_ids": [str(item["id"])]}))
    forum = "forum-" + uuid.uuid4().hex[:8]
    for url, more in ((at, {}), (cat, {"url": "http://forum.example.test/" + secret("url"), "note": secret("sightnote"), "account_note": secret("forumnote"), "rank": secret("rank")})):
        sent(b.post(f"{url}/forums", json={"forum": forum, "uid": "4242", "handle": "glass__otter", "seen_at": "2026-05-03T00:00:00Z"} | more))
    sent(b.post(f"{cat}/forums", json={"forum": secret("forum"), "uid": secret("uid"), "seen_at": "2026-05-03T00:00:00Z"}))
    made = sent(a.post(f"{at}/imports", json={"source": "CHAT", "item_id": str(chat["id"])}))
    sent(a.put(f"/imports/{made['id']}/decisions", json={"parties": [{"id": made["parties"][0]["id"], "decision": "MATCH"}]}))
    sent(b.put(f"{cat}/access", json={"people": [{"user_id": str(low.id), "can_write": True}]}))
    sent(a.get(cat)), sent(a.get("/compare", params={"a": str(p["id"]), "b": str(c["id"])}))
    with tx() as conn:
        for x in all_rows(conn, "SELECT id FROM claim WHERE profile_id IN (%s, %s) AND confidence IS NULL", (p["id"], c["id"])):
            make.grade(conn, high, x, "LOW")
        conn.execute("UPDATE profile SET accounts_reviewed_at = clock_timestamp() WHERE id IN (%s, %s)", (p["id"], c["id"]))
    v, vc = submit(low, p), submit(high, c)
    order(low, v), order(high, vc)
    with tx() as conn:
        alerts.shared_branding(conn, pi["id"]), alerts.shared_branding(conn, ci["id"])
        alerts.tell_admins(conn, "SEALED_RULED_OUT", "Somebody ruled out an item that was sealed evidence.", c["id"])
    b = Browser(high)
    # Now it is closed.
    for x in (c, g):
        sent(b.patch(f"/profiles/{x['id']}", json={"visibility": "RESTRICTED"}))
    sent(b.put(f"{cat}/access", json={"people": []}))
    with tx() as conn:
        have = {t: ids_of(conn, t, p["id"]) + ids_of(conn, t, c["id"]) for t in TABLES}
        have["other"] = [str(c["id"])]
        hidden = {t: ids_of(conn, t, c["id"]) for t in TABLES}
        shared = {i for t in TABLES for i in ids_of(conn, t, p["id"])}
        words = sorted({m for r in all_rows(conn, """SELECT row_to_json(x)::text AS t FROM (SELECT display_name, summary, subject_basis, case_reference, officer_in_case, legal_basis, tags, roles FROM profile
                                                        WHERE id IN (%(c)s, %(g)s)) x
                       UNION ALL SELECT value || note FROM alias WHERE profile_id = %(c)s UNION ALL SELECT value || ' ' || platform || ' ' || note || ' ' || holder FROM account WHERE profile_id = %(c)s
                       UNION ALL SELECT title || ' ' || description || ' ' || text_body || ' ' || exhibit_ref FROM item WHERE profile_id = %(c)s UNION ALL SELECT body FROM note WHERE profile_id = %(c)s
                       UNION ALL SELECT label || ' ' || value FROM claim WHERE profile_id = %(c)s UNION ALL SELECT statement FROM hypothesis WHERE profile_id = %(c)s
                       UNION ALL SELECT title FROM task WHERE profile_id = %(c)s UNION ALL SELECT note FROM payment WHERE profile_id = %(c)s
                       UNION ALL SELECT title || ' ' || summary || ' ' || location FROM event WHERE id IN (SELECT event_id FROM event_participant WHERE profile_id = %(c)s)
                       UNION ALL SELECT forum || ' ' || note FROM forum_account WHERE profile_id = %(c)s
                       UNION ALL SELECT uid || ' ' || url || ' ' || s.note || ' ' || rank FROM forum_sighting s JOIN forum_account f ON f.id = s.account_id WHERE f.profile_id = %(c)s
                       UNION ALL SELECT role FROM relationship WHERE source_id = %(p)s""", {"c": c["id"], "g": g["id"], "p": p["id"]}) for m in re.findall(MARK + r"[a-z]+[0-9a-f]{8}", r["t"] or "")})
    secret_ids = sorted({i for t in hidden for i in hidden[t]} - shared)
    return dict(high=high, low=low, viewer=viewer, rev=rev, admin=admin, have=have, hidden=hidden, words=words, ids=[*secret_ids, str(g["id"])], p=p, c=c)


def test_the_sweep_finds_them_for_whoever_may_open_them(closed):
    """That the sweep looks where things are: its owner gets nearly every word back."""
    found = {w for _, _, w, _ in sweep(Browser(closed["high"]), closed["have"], closed["words"])}
    assert not set(closed["words"]) - found, set(closed["words"]) - found


def test_the_sweep_finds_what_is_stricter(stricter):
    found = {w for _, _, w, _ in sweep(Browser(stricter["high"]), stricter["have"], stricter["words"])}
    assert not set(stricter["words"]) - found, set(stricter["words"]) - found


@pytest.mark.parametrize("who", ["low", "viewer", "rev", "admin"])
def test_nothing_of_a_closed_profile_comes_back(closed, who):
    b = Browser(closed[who])
    assert len(closed["words"]) > 30, closed["words"]
    found = sweep(b, closed["have"], closed["words"])
    # Ids, with no words asked for. The ledger gives ids to auditors: test_an_auditor_gets_no_id_of_a_thing_they_cannot_open.
    for route in gets():
        for url in urls(route, closed["have"]):
            for params in QUERIES.get(route, [{}]) if route not in ("/search", "/profiles/similar", "/compare") else []:
                if route in ("/ledger", "/items/{id}/custody"):
                    continue
                text = b.get(url, params=params).text
                found += [(route, "an id", i, text[max(0, text.find(i) - 200):text.find(i) + 60]) for i in closed["ids"] if i in text and i not in url]
    assert not found, "\n" + say(found)


def _message(r) -> tuple:
    return (r.status_code, r.json()["error"]["message"] if r.status_code >= 400 and "json" in r.headers.get("content-type", "") else "")


def everything() -> list[tuple[str, str]]:
    out = []
    for name in ROUTERS:
        for route in importlib.import_module(f"correl8.api.{name}").router.routes:
            if "{" in route.path and not route.path.startswith(("/partners", "/sharing", "/users", "/auth", "/views", "/report-templates")) and not route.path.endswith("/sharing"):
                out += [(m, route.path) for m in route.methods if m != "HEAD"]
    return out


SINGLE = {"profiles": "profile", "items": "item", "events": "event", "imports": "import_batch", "versions": "profile_version", "reports": "report", "claims": "claim",
          "aliases": "alias", "accounts": "account", "payments": "payment", "notes": "note", "tasks": "task", "hypotheses": "hypothesis", "indicators": "indicator",
          "motivations": "motivation", "relationships": "relationship", "merges": "merge"}


def bodies(path: str, method: str, ids: dict) -> dict | None:
    x = str(uuid.uuid4())
    table = {
        "/merge": {"loser_id": x, "reason": "Same key."}, "/split": {"display_name": "half", "subject_basis": "Because it is another one.", "alias_ids": [x]},
        "/access": {"people": []}, "/aliases": {"value": "other_one"}, "/accounts": {"type": "EMAIL", "value": "a@example.test"}, "/state": {"state": "LINKED", "relevance": "LOW", "reason": "It is."},
        "/seal": {"relevance": "LOW", "reason": "It is."}, "/retention": {"until": "2027-06-01T00:00:00Z", "reason": "Keep it."}, "/move": {"profile_id": ids["mine"], "reason": "It belongs there."},
        "/speakers": {"key": "k", "profile_id": None, "incidental": False}, "/same-source-as": {"item_id": None}, "/relationships": {"type": "COMMUNICATES_WITH", "direction": "BOTH", "other_name": "x__y"},
        "/imports": {"source": "CHAT", "item_id": x}, "/decisions": {}, "/lines": {"line": "x"}, "/grade": {"confidence": "LOW", "reliability": "B", "credibility": "2", "basis": "SELF_CLAIM", "rationale": "So."},
        "/withdraw": {"reason": "No longer."}, "/claims": {"section": "OVERVIEW", "label": "x", "value": "y", "item_ids": []}, "/notes": {"body": "x"}, "/tasks": {"title": "x"},
        "/hypotheses": {"statement": "One or two."}, "/style/compare": {"other_id": ids["mine"]}, "/versions": {"purpose": "ACTOR", "include_identity": False, "overrides": []},
        "/review": {"decision": "RETURNED", "note": "No."}, "/reports": {"type": "ACTOR", "include": []}, "/payments": {"sender": {"value": wallets.btc("x")}, "amount": "1", "asset": "BTC"},
        "/payments/read": {"text": "x"}, "/accounts/paste": {"text": "x", "accounts": [{"type": "EMAIL", "value": "a@example.test", "held_by": "ACTOR", "holder": ""}]}, "/clusters": {"cluster": "x", "account_ids": [x]},
        "/forums": {"forum": "x", "uid": "1", "seen_at": "2026-05-01T00:00:00Z"}, "/sightings": {"uid": "1", "seen_at": "2026-05-01T00:00:00Z"}, "/take-back": {"reason": "A slip."},
        "/links": {"before": x, "after": x, "basis": ["STAFF"], "confidence": "LOW", "reason": "So."}, "/remarks": {"reason": "So."}, "/checks": {"result": "THERE"},
        "/items/text": {"body": "x"}, "/items/link": {"url": "http://forum.example.test/x"}, "/reports/custom": {"title": "Some report", "parts": ["SUMMARY"], "appendices": []},
        "/motivations": {"value": "revenge", "rank": "PRIMARY", "stance": "INFERRED"}, "/owner": {"reason": "They have left the firm."},
        "/indicators": {"dimension": "TRUST", "statement": "Says no.", "mode": "OBSERVED", "counter_evidence": "None seen.", "excerpts": [
            {"item_id": x, "quote": f"one two {n}", "said_at": "2026-05-01T00:00:00Z"} for n in range(3)]}}
    for end in sorted(table, key=len, reverse=True):
        if path.endswith(end):
            if end == "/grade" and "/events/" in path:
                return {k: v for k, v in table[end].items() if k != "basis"}
            return table[end]
    if method == "PUT":
        return {"assessments": {"assessed": False, "reason": "Not looked at."}}.get(path.split("/")[3] if len(path.split("/")) > 3 else "", {"stance": "CONSISTENT"} if "hypotheses" in path else {"role": "SUPPORTS", "note": ""})
    if method == "PATCH":
        return {"profiles": {"summary": "x"}, "items": {"title": "x"}, "events": {"title": "x"}, "claims": {"label": "x"}, "accounts": {"note": "x"}, "tasks": {"title": "x"},
                "hypotheses": {"status": "OPEN"}, "payments": {"note": "x"}, "relationships": {"role": "x"}}[path.split("/")[1]]
    return {} if method == "POST" else None


def parity(b, hidden: dict, mine: str) -> list[str]:
    """Where a thing one may not open answers in another way than one that never was."""
    out, skipped = [], []
    for method, path in everything():
        kind = {"forums": {"sightings": "forum_sighting", "links": "forum_link", "remarks": "forum_remark"}.get(path.split("/")[2], "forum_account"),
                "style": "style_comparison"}.get(path.split("/")[1]) or SINGLE.get(path.split("/")[1])
        for id_ in (hidden.get(kind) or [])[:2]:
            def fill(i, path=path):
                return path.replace("{id}", i).replace("{fmt}", "csv").replace("{section}", "GROUPS").replace("{item_id}", str(uuid.UUID(int=7)))
            body = bodies(path, method, {"mine": mine})
            kw = {"params": {"table": "claims"} if path.endswith("export.csv") else {}} | ({"json": body} if body is not None and method not in ("GET", "DELETE") else {})
            if path.endswith("/upload"):
                kw = {"data": {"kind": "FILE"}, "files": {"file": ("a.txt", b"x")}}
            if path.endswith("/repair"):
                kw = {"files": {"file": ("a.txt", b"x")}}
            there, never = (b.request(method, fill(i), **kw) for i in (id_, str(uuid.uuid4())))
            if never.status_code == 400:
                skipped.append(f"{method} {path}: {never.text[:200]}")
            if _message(there) != _message(never):
                out.append(f"{method} {path} ({kind}): {_message(there)} against {_message(never)}")
    print("could not be asked:", skipped)
    return sorted(set(out))


@pytest.mark.parametrize("who", ["low", "admin"])
def test_a_closed_thing_answers_like_one_that_never_was(tx, closed, who):
    c = closed["c"]["id"]
    with tx() as conn:
        hidden = dict(closed["hidden"])
        hidden["forum_sighting"] = [str(r["id"]) for r in all_rows(conn, "SELECT s.id FROM forum_sighting s JOIN forum_account f ON f.id = s.account_id WHERE f.profile_id = %s", (c,))]
        hidden["relationship"] = [str(r["id"]) for r in all_rows(conn, "SELECT id FROM relationship WHERE target_id = %s", (c,))]
        hidden["style_comparison"] = [str(r["id"]) for r in all_rows(conn, "SELECT id FROM style_comparison WHERE other_id = %s", (c,))]
        src = make.item(conn, closed["c"], closed["high"])
        hidden["import_batch"] = [str(value(conn, "INSERT INTO import_batch (profile_id, source, item_id, created_by) VALUES (%s, 'CHAT', %s, %s) RETURNING id", (c, src["id"], closed["high"].id)))]
        hidden["event"] = hidden["event"][1:]
        k = make.claim(conn, closed["c"], closed["high"], section="IDEOLOGY", label="x", stance="INFERRED")
        hidden["motivation"] = [str(value(conn, "INSERT INTO motivation (profile_id, value, rank, claim_id, created_by) VALUES (%s, 'revenge', 'PRIMARY', %s, %s) RETURNING id", (c, k["id"], closed["high"].id)))]
    found = parity(Browser(closed[who]), hidden, str(closed["p"]["id"]))
    assert not found, "\n" + "\n".join(found)


@pytest.fixture
def stricter(tx):
    """One open page with things on it above the reader, in each way they can be: entered so, or raised later, and in closed sections."""
    with tx() as conn:
        high, low, rev = make.user(conn), make.user(conn, clearance="AMBER", sections=()), make.user(conn, "REVIEWER", clearance="AMBER", sections=())
        p, _ = ready(conn, low, display_name="gorse_" + uuid.uuid4().hex[:6])
        q = make.profile(conn, low)
    b, at = Browser(high), f"/profiles/{p['id']}"
    with tx() as conn:
        red = stored(conn, p, high, b"red text", classification="RED", title=secret("itemtitle"), text_body=secret("itemtext"), description=secret("itemdesc"), exhibit_ref=secret("ref"),
                     source_url="http://forum.example.test/" + secret("source"))
        later = stored(conn, p, high, b"later text", title=secret("latertitle"), text_body=secret("latertext"))
        says = stored(conn, p, high, b"posts", title="Posts", text_body="one two three. four five six. seven eight nine.")
        conn.execute("INSERT INTO task (profile_id, title, created_by) VALUES (%s, 'Open task', %s)", (p["id"], high.id))
    for i, n in ((red, 1), (later, 2)):
        sent(b.post(f"{at}/accounts", json={"type": "EMAIL", "value": secret("mail") + "@example.test", "platform": secret("platform"), "note": secret("accnote"), "item_id": str(i["id"])}))
        sent(b.post(f"{at}/claims", json={"section": "OVERVIEW", "label": secret("claimlabel"), "value": secret("claimvalue"), "item_ids": [str(i["id"])]}))
        sent(b.post(f"{at}/payments", json={"sender": {"value": wallets.btc(uuid.uuid4().hex)}, "receiver": {"value": wallets.btc(uuid.uuid4().hex)}, "amount": f"0.{n}", "asset": "BTC",
                                            "paid_at": "2026-05-01T10:00:00Z", "note": secret("paynote"), "item_ids": [str(i["id"])]}))
        sent(b.post(f"{at}/forums", json={"forum": secret("forum"), "uid": secret("uid"), "handle": secret("handle"), "seen_at": "2026-05-03T00:00:00Z", "item_id": str(i["id"]), "note": secret("sightnote")}))
        sent(b.post("/events", json={"title": secret("event"), "summary": secret("eventsummary"), "location": secret("place"), "kind": "SALE", "starts_on": "2026-05-01", "precision": "DAY",
                                     "classification": "AMBER", "participants": [{"profile_id": str(p["id"]), "name": None, "part": ""}], "item_ids": [str(i["id"])]}))
        sent(b.post(f"{at}/relationships", json={"type": "COMMUNICATES_WITH", "direction": "BOTH", "other_name": secret("tiename"), "role": secret("tierole"), "item_ids": [str(i["id"])]}))
    sent(b.post(f"{at}/hypotheses", json={"statement": "It is " + secret("person"), "names_person": True}))
    sent(b.post(f"{at}/claims", json={"section": "IDENTITY", "label": secret("idlabel"), "value": secret("idvalue"), "item_ids": [str(says["id"])]}))
    sent(b.post(f"{at}/motivations", json={"value": "revenge", "rank": "PRIMARY", "stance": "INFERRED", "item_ids": [str(says["id"])]}))
    sent(b.post(f"{at}/indicators", json={"dimension": "TRUST", "statement": secret("indicator"), "mode": "OBSERVED", "counter_evidence": secret("counter"), "excerpts": [
        {"item_id": str(says["id"]), "quote": x, "said_at": f"2026-05-0{n}T00:00:00Z"} for n, x in enumerate(("one two three", "four five six", "seven eight nine"), 1)]}))
    sent(b.put(f"{at}/assessments/IDEOLOGY", json={"assessed": False, "reason": "Because " + secret("assessment")}))
    with tx() as conn:
        for c in all_rows(conn, "SELECT id, section FROM claim WHERE profile_id = %s AND confidence IS NULL AND section <> 'IDENTITY'", (p["id"],)):
            make.grade(conn, high, c, "LOW")
        conn.execute("UPDATE profile SET accounts_reviewed_at = clock_timestamp() WHERE id = %s", (p["id"],))
    v = submit(high, p)
    order(high, v)
    b = Browser(high)
    sent(b.patch(f"/items/{later['id']}", json={"classification": "RED"}))
    sent(b.get(f"{at}/style"))
    with tx() as conn:
        have = {t: ids_of(conn, t, p["id"]) for t in TABLES}
        have["other"] = [str(q["id"])]
        words = sorted({m for r in all_rows(conn, """SELECT value || ' ' || platform || ' ' || note AS t FROM account WHERE profile_id = %(p)s UNION ALL
            SELECT title || ' ' || description || ' ' || text_body || ' ' || exhibit_ref || coalesce(source_url, '') FROM item WHERE profile_id = %(p)s UNION ALL
            SELECT label || ' ' || value FROM claim WHERE profile_id = %(p)s UNION ALL SELECT statement FROM hypothesis WHERE profile_id = %(p)s UNION ALL
            SELECT note FROM payment WHERE profile_id = %(p)s UNION ALL SELECT title || ' ' || summary || ' ' || location FROM event WHERE id IN (SELECT event_id FROM event_participant WHERE profile_id = %(p)s) UNION ALL
            SELECT forum FROM forum_account WHERE profile_id = %(p)s UNION ALL SELECT uid || ' ' || handle || ' ' || s.note FROM forum_sighting s JOIN forum_account f ON f.id = s.account_id
             WHERE f.profile_id = %(p)s UNION ALL SELECT role || ' ' || target_name FROM relationship WHERE source_id = %(p)s UNION ALL
            SELECT statement || ' ' || counter_evidence FROM indicator WHERE profile_id = %(p)s UNION ALL SELECT reason FROM section_assessment WHERE profile_id = %(p)s""", {"p": p["id"]})
                        for m in re.findall(MARK + r"[a-z]+[0-9a-f]{8}", r["t"] or "")})
        ids = [str(r["id"]) for r in all_rows(conn, """SELECT id FROM item WHERE id IN (%(a)s, %(b)s) UNION SELECT id FROM claim WHERE profile_id = %(p)s AND (classification = 'RED' OR section IN ('IDENTITY', 'IDEOLOGY', 'BEHAVIOUR'))
            UNION SELECT id FROM payment WHERE profile_id = %(p)s UNION SELECT id FROM forum_account WHERE profile_id = %(p)s UNION SELECT id FROM hypothesis WHERE profile_id = %(p)s AND names_person
            UNION SELECT id FROM motivation WHERE profile_id = %(p)s UNION SELECT id FROM indicator WHERE profile_id = %(p)s UNION SELECT a.id FROM account a WHERE a.item_id IN (%(a)s, %(b)s)
            UNION SELECT id FROM event WHERE classification = 'RED'""", {"a": red["id"], "b": later["id"], "p": p["id"]})]
        hidden = {"item": [str(red["id"]), str(later["id"])], "payment": ids_of(conn, "payment", p["id"]), "forum_account": ids_of(conn, "forum_account", p["id"]),
                  "claim": [str(r["id"]) for r in all_rows(conn, "SELECT id FROM claim WHERE profile_id = %s AND (classification = 'RED' OR section IN ('IDENTITY', 'IDEOLOGY', 'BEHAVIOUR')) ORDER BY section", (p["id"],))],
                  "account": [str(r["id"]) for r in all_rows(conn, "SELECT id FROM account WHERE item_id IN (%s, %s)", (red["id"], later["id"]))],
                  "event": ids_of(conn, "event", p["id"]), "hypothesis": [str(r["id"]) for r in all_rows(conn, "SELECT id FROM hypothesis WHERE profile_id = %s AND names_person", (p["id"],))],
                  "motivation": ids_of(conn, "motivation", p["id"]), "indicator": ids_of(conn, "indicator", p["id"]), "report": ids_of(conn, "report", p["id"]),
                  "relationship": [str(r["id"]) for r in all_rows(conn, "SELECT id FROM relationship WHERE source_id = %s", (p["id"],))],
                  "forum_sighting": [str(r["id"]) for r in all_rows(conn, "SELECT s.id FROM forum_sighting s JOIN forum_account f ON f.id = s.account_id WHERE f.profile_id = %s", (p["id"],))]}
    return dict(high=high, low=low, rev=rev, have=have, words=words, ids=ids, hidden=hidden, p=p, q=q)


@pytest.mark.parametrize("who", ["low", "rev"])
def test_nothing_above_the_reader_comes_back(stricter, who):
    b = Browser(stricter[who])
    assert len(stricter["words"]) > 25
    found = sweep(b, stricter["have"], stricter["words"])
    for route in gets():
        for url in urls(route, stricter["have"]):
            for params in QUERIES.get(route, [{}]) if route not in ("/search", "/profiles/similar", "/compare") else []:
                if route == "/ledger":
                    continue
                text = b.get(url, params=params).text
                found += [(route, "an id", i, text[max(0, text.find(i) - 200):text.find(i) + 60]) for i in stricter["ids"] if i in text and i not in url]
    assert not found, "\n" + say(found)


def test_a_stricter_thing_answers_like_one_that_never_was(stricter):
    found = parity(Browser(stricter["low"]), stricter["hidden"], str(stricter["q"]["id"]))
    assert not found, "\n" + "\n".join(found)
