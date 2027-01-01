"""What a CTI team hands on: ATT&CK techniques on capability claims, indicators with patterns, and a table of them."""
from __future__ import annotations

import json

import make
import psycopg
import pytest
import stix2
import wallets
from api import Browser, browser, error
from test_gates_versions import start, stored, submit
from test_ownership import add
from test_profiles import new, page, table, word
from test_reports_exports import fetch, order, text

from correl8 import indicators

CLAIM = {"section": "CAPABILITY", "label": "Initial access", "value": "Sends invoices with a loader attached."}


# -- techniques -----------------------------------------------------------------------------------------------

def test_a_technique_is_known_by_its_shape():
    assert indicators.techniques([" t1566.001", "T1566", "T1566.001 ", ""]) == ["T1566", "T1566.001"]
    assert indicators.technique_url("T1566.001") == "https://attack.mitre.org/techniques/T1566/001/"


@pytest.mark.parametrize("bad", ["T156", "T1566.1", "TA0001", "1566", "T1566.0001", "T1566 T1204", "<b>T1566</b>"])
def test_what_is_no_technique_is_refused(tx, bad):
    b = browser()
    pid = new(b)
    assert "ATT&CK technique id" in error(b.post(f"/profiles/{pid}/claims", json=CLAIM | {"techniques": [bad]}), 400)["message"]
    c = b.post(f"/profiles/{pid}/claims", json=CLAIM).json()
    with pytest.raises(psycopg.errors.CheckViolation), tx() as conn:
        conn.execute("UPDATE claim SET techniques = %s WHERE id = %s", ([bad], c["id"]))


def test_techniques_belong_to_capability_and_are_part_of_what_was_graded(tx):
    b = browser()
    pid = new(b)
    assert "under Capability" in error(b.post(f"/profiles/{pid}/claims", json=CLAIM | {"section": "ACTIVITY", "techniques": ["T1566"]}), 400)["message"]
    c = b.post(f"/profiles/{pid}/claims", json=CLAIM | {"techniques": ["T1566.001"]}).json()
    assert c["techniques"] == ["T1566.001"]
    with tx() as conn:
        from correl8 import claims
        from correl8.db import one
        claims.attach(conn, b.user, c["id"], make.item(conn, one(conn, "SELECT * FROM profile WHERE id = %s", (pid,)), b.user)["id"], "SUPPORTS")
        make.grade(conn, b.user, c)
    same = b.patch(f"/claims/{c['id']}", json={"label": CLAIM["label"], "techniques": ["t1566.001"]}).json()
    assert same["confidence"] == "MODERATE", "the same techniques are no change"
    now = b.patch(f"/claims/{c['id']}", json={"techniques": ["T1566.001", "T1204"]}).json()
    assert now["techniques"] == ["T1204", "T1566.001"] and now["confidence"] is None, "nobody graded that"
    row = next(r for r in b.get(f"/profiles/{pid}/history").json()["rows"] if r["action"] == "CLAIM_CHANGED")
    assert row["detail"]["now"]["techniques"] == ["T1204", "T1566.001"]


# -- as STIX --------------------------------------------------------------------------------------------------

def strict(raw: bytes) -> dict:
    """The bundle as `stix2` reads it, which checks each object and each pattern. Only the two fields OpenCTI asks for are not in STIX."""
    parsed = json.loads(raw)
    for o in parsed["objects"]:
        o.pop("x_opencti_type", None)
    out: dict = {}
    for o in stix2.parse(parsed, allow_custom=False).objects:
        out.setdefault(o["type"], []).append(o)
    return out


def test_techniques_and_indicators_leave_as_stix_objects(tx):
    u, p, _ = start(tx, display_name=word())
    b, digest, address, txid = Browser(u), wallets.sha256(word()), wallets.tron(word()), wallets.txid(word())
    pid = p["id"]
    for type_, value, more in (("IPV4", "192.0.2.44", {"first_seen": "2026-10-01", "last_seen": "2026-10-09"}), ("DOMAIN", "Panel.Example.test", {}),
                               ("URL", "https://panel.example.test/it's/gate.php?a=1", {}), ("HASH_SHA256", digest.upper(), {}), ("HASH_MD5", "b2" * 16, {}),
                               ("IPV6", "2001:db8::1", {"held_by": "OTHER", "holder": "Example Hosting"}), ("TRON_ADDR", address, {"held_by": "EXCHANGE"}),
                               ("TELEGRAM_USER", "@some__body", {}), ("TXID", txid, {})):
        add(b, pid, type_, value, **more)
    with tx() as conn:
        seal = stored(conn, p, u, word().encode(), "SEALED")
        good = make.claim(conn, p, u, seal, section="CAPABILITY", label="Initial access", techniques=["T1566.001", "T1204"])
        make.grade(conn, u, good)
    b.post(f"/profiles/{pid}/accounts/reviewed", json={})
    v = submit(u, p)
    said = text(fetch(u, order(u, v)))
    assert "ATT&CK T1204, T1566.001" in said
    raw = fetch(u, order(u, v, "STIX"))
    o = strict(raw)
    actor = next(t for t in o["threat-actor"] if t["name"] == p["display_name"])
    found = {i["pattern"]: i for i in o["indicator"]}
    assert set(found) == {"[ipv4-addr:value = '192.0.2.44']", "[domain-name:value = 'panel.example.test']", f"[file:hashes.'SHA-256' = '{digest}']",
                          f"[file:hashes.'MD5' = '{'b2' * 16}']", "[ipv6-addr:value = '2001:db8::1']",
                          "[url:value = 'https://panel.example.test/it\\'s/gate.php?a=1']"}
    assert str(found["[ipv4-addr:value = '192.0.2.44']"]["valid_from"]).startswith("2026-10-01")
    about = {r["source_ref"]: r for r in o["relationship"] if r["source_ref"].startswith("indicator--")}
    theirs = found["[ipv6-addr:value = '2001:db8::1']"]
    for i in o["indicator"]:
        r = about[i["id"]]
        assert r["target_ref"] == actor["id"] and r["relationship_type"] == ("related-to" if i is theirs else "indicates")
    assert theirs["indicator_types"] == ["unknown"] and "belongs to Example Hosting, not to the actor" in theirs["description"]
    assert o["file"][0]["id"] == stix2.v21.File(hashes=dict(o["file"][0]["hashes"])).id
    (wallet,) = [x for x in o["user-account"] if x.get("user_id") == address]
    assert next(r for r in o["relationship"] if r["target_ref"] == wallet["id"])["description"] == "Not the actor's own. It belongs to an exchange, name not known."
    assert txid not in raw.decode() and "no object for them: 1 of its transaction ids" in o["report"][0]["description"]
    techniques = {a["name"]: a for a in o["attack-pattern"]}
    assert set(techniques) == {"T1204", "T1566.001"}
    (ref,) = techniques["T1566.001"]["external_references"]
    assert (ref["source_name"], ref["external_id"], ref["url"]) == ("mitre-attack", "T1566.001", "https://attack.mitre.org/techniques/T1566/001/")
    uses = [r for r in o["relationship"] if r["relationship_type"] == "uses"]
    assert {r["target_ref"] for r in uses} == {a["id"] for a in o["attack-pattern"]} and all(r["source_ref"] == actor["id"] and r["confidence"] == 50 for r in uses)
    assert {x["id"] for x in o["indicator"] + o["attack-pattern"] + uses} <= set(o["report"][0]["object_refs"])


def test_an_exchange_address_does_not_set_a_common_name_apart(tx):
    from correl8 import stix
    mark = {"classification": "AMBER", "platform": "", "value": "x", "norm": wallets.tron(), "type_label": "Tron address", "held_by": "EXCHANGE", "holder": ""}
    content = {"profile": {"display_name": "admin", "classification": "AMBER", "name_shared": False}, "accounts": [mark], "stix_gates": []}
    assert stix.actor_name(content) is None
    assert stix.actor_name(content | {"accounts": [mark | {"held_by": "ACTOR"}]}).startswith("admin (Tron address T")


# -- as a table -----------------------------------------------------------------------------------------------

def test_the_table_of_indicators_has_what_a_soc_needs_and_nothing_its_reader_may_not_see(tx):
    b, low = browser(), browser(clearance="AMBER")
    pid = new(b, display_name=word())
    with tx() as conn:
        from correl8.db import one
        p = one(conn, "SELECT * FROM profile WHERE id = %s", (pid,))
        plain, secret = make.item(conn, p, b.user, title="Panel login"), make.item(conn, p, b.user, title="Informer's note", classification="RED")
    add(b, pid, "URL", "http://panel.example.test/gate", item_id=str(plain["id"]), first_seen="2026-10-01")
    add(b, pid, "EMAIL", "desk@mail.example.test", item_id=str(secret["id"]))
    add(b, pid, "IPV6", "2001:db8::1", held_by="OTHER", holder="=Example Hosting")
    add(b, pid, "JABBER", "some__body@jabber.example.test")
    rows = table(b.get(f"/profiles/{pid}/export.csv", params={"table": "indicators"}))
    assert rows[0] == ["type", "value", "defanged_value", "tlp", "first_seen", "last_seen", "belongs_to", "source_item", "source_item_id"]
    by = {r[1]: r for r in rows[1:]}
    assert by["http://panel.example.test/gate"][2:8] == ["hxxp://panel[.]example[.]test/gate", "TLP:AMBER", "2026-10-01", "", "", "Panel login"]
    assert by["desk@mail.example.test"][2:4] == ["desk[@]mail[.]example[.]test", "TLP:RED"] and by["2001:db8::1"][2] == "2001[:]db8[:][:]1"
    assert by["2001:db8::1"][6] == "'=Example Hosting" and len(by) == 3, "a handle is no indicator"
    theirs = low.get(f"/profiles/{pid}/export.csv", params={"table": "indicators"})
    assert len(table(theirs)) == 3 and "desk" not in theirs.text and "Informer" not in theirs.text
    assert any(r["action"] == "PROFILE_EXPORTED" and r["detail"]["table"] == "indicators" for r in b.get(f"/profiles/{pid}/history").json()["rows"])
    error(browser().get(f"/profiles/{new(b, visibility='RESTRICTED')}/export.csv", params={"table": "indicators"}), 404)
    assert page(low, pid)
