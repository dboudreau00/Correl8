"""Fictional people and material for tests. Rows go straight in, without storage, unless a test is about storage."""
from __future__ import annotations

import datetime as dt
import os
import uuid

from correl8.accounts import SECTIONS, User
from correl8.db import one, value

SOON = dt.datetime.now(dt.UTC) + dt.timedelta(days=30)


def user(conn, role="ANALYST", clearance="RED", sections=SECTIONS, name=None) -> User:
    tag = uuid.uuid4().hex[:10]
    row = one(conn, """INSERT INTO app_user (email, name, password_hash, totp_secret, role, clearance, sections, must_change_password)
                       VALUES (%s, %s, 'x', 'x', %s, %s, %s, false) RETURNING *""",
              (f"{tag}@example.test", name or f"Test {tag}", role, clearance, sorted(sections)))
    session = value(conn, """INSERT INTO session (user_id, token_hash, expires_at) VALUES (%s, %s, now() + interval '1 hour')
                             RETURNING id""", (row["id"], os.urandom(32)))
    return User(row["id"], row["name"], row["email"], role, clearance, frozenset(sections), session, dt.datetime.now(dt.UTC))


def master(u: User) -> User:
    """The same administrator with the master flag, which only the owner of the tables can set. Call it once the account is committed."""
    import dataclasses

    import psycopg
    with psycopg.connect(os.environ["CORREL8_OWNER_DATABASE_URL"], autocommit=True) as conn:
        conn.execute("UPDATE app_user SET is_master = true WHERE id = %s", (u.id,))
    return dataclasses.replace(u, master=True)


def profile(conn, owner: User, name=None, **more) -> dict:
    fields = {"kind": "INDIVIDUAL", "display_name": name or f"actor_{uuid.uuid4().hex[:8]}",
              "subject_basis": "Sells access to networks, in this story.", "owner_id": owner.id, "created_by": owner.id} | more
    return one(conn, f"INSERT INTO profile ({', '.join(fields)}) VALUES ({', '.join(['%s'] * len(fields))}) RETURNING *",
               tuple(fields.values()))


def blob(conn, bucket="possibles", sha=None, locked_until=None) -> dict:
    return one(conn, """INSERT INTO blob (sha256, blake3, size, media_type, bucket, object_key, version_id, locked_until,
                                          wrapped_key, kek_id)
                        VALUES (%s, %s, 1, 'text/plain', %s, %s, 'v1', %s, 'x', 'k1') RETURNING *""",
               (sha or os.urandom(32), os.urandom(32), bucket, str(uuid.uuid4()),
                locked_until or (SOON if bucket != "possibles" else None)))


def item(conn, p: dict, u: User, state="LINKED", *, group=None, **more) -> dict:
    intake = blob(conn)
    judged = state != "POSSIBLE"
    fields = {"profile_id": p["id"], "kind": "TEXT", "state": state, "title": f"Item {uuid.uuid4().hex[:6]}",
              "blob_id": intake["id"], "origin_group": group or uuid.uuid4(), "relevance": "MODERATE" if judged else None,
              "relevance_reason": "Same handle and key." if judged else "", "processing": "DONE", "created_by": u.id} | more
    if state == "SEALED":
        fields |= {"sealed_blob_id": blob(conn, "sealed", intake["sha256"])["id"], "sealed_at": dt.datetime.now(dt.UTC),
                   "sealed_by": u.id}
    return one(conn, f"INSERT INTO item ({', '.join(fields)}) VALUES ({', '.join(['%s'] * len(fields))}) RETURNING *",
               tuple(fields.values()))


def claim(conn, p: dict, u: User, *items: dict, section="OVERVIEW", **more) -> dict:
    from correl8 import claims
    return claims.create(conn, u, p["id"], section=section, label=more.pop("label", "Role"), value_="Initial access broker",
                         items=[i["id"] for i in items], **more)


def grade(conn, u: User, c: dict, confidence="MODERATE", basis="DIRECT_OBSERVATION", **more) -> dict:
    from correl8 import claims
    return claims.grade(conn, u, c["id"], confidence=confidence, reliability="B", credibility="2", basis=basis,
                        rationale="Two captured threads say so.", **more)


def hypothesis(conn, p, u, statement, names_person=False, weighed=True) -> dict:
    """An explanation, held against an item of the page unless it is only thought of."""
    h = one(conn, "INSERT INTO hypothesis (profile_id, statement, names_person, created_by) VALUES (%s, %s, %s, %s) RETURNING *", (p["id"], statement, names_person, u.id))
    if weighed:
        on = one(conn, "SELECT id FROM item WHERE profile_id = %s AND state IN ('LINKED', 'SEALED') AND origin = 'EXTERNAL' ORDER BY state DESC, id LIMIT 1", (p["id"],)) or item(conn, p, u)
        conn.execute("INSERT INTO hypothesis_item (hypothesis_id, item_id, stance, updated_by) VALUES (%s, %s, 'CONSISTENT', %s)", (h["id"], on["id"], u.id))
    return h
