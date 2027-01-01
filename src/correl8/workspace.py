"""The loose end of the work: notes, tasks, saved views, two profiles side by side, and the home page."""
from __future__ import annotations

from types import SimpleNamespace

from correl8 import access, branding, ledger, views
from correl8.accounts import User
from correl8.db import Conn, Jsonb, all_rows, one, value
from correl8.errors import conflict, invalid, not_found

# -- notes ----------------------------------------------------------------------------------------------------

_NOTES = "SELECT n.id, n.body, n.created_at, n.created_by, u.name FROM note n JOIN app_user u ON u.id = n.created_by"


def _note(row: dict) -> dict:
    return {"id": row["id"], "body": row["body"], "by": views.person(row["created_by"], row["name"]), "at": row["created_at"]}


def notes(conn: Conn, profile_id) -> list[dict]:
    """The caller has opened the profile."""
    return [_note(r) for r in all_rows(
        conn, _NOTES + " WHERE n.profile_id = %s AND n.deleted_at IS NULL ORDER BY n.created_at DESC, n.id", (profile_id,))]


def add_note(conn: Conn, user: User, profile_id, body: str) -> dict:
    access.open_profile(conn, user, profile_id, write=True)
    if not body.strip() or len(body) > 20_000:
        raise invalid("Write a note of up to 20,000 characters.")
    note_id = value(conn, "INSERT INTO note (profile_id, body, created_by) VALUES (%s, %s, %s) RETURNING id",
                    (profile_id, body.strip(), user.id))
    ledger.record(conn, user, "NOTE_ADDED", "note", note_id, profile_id)
    access.touched(conn, profile_id)
    return _note(one(conn, _NOTES + " WHERE n.id = %s", (note_id,)))


def remove_note(conn: Conn, user: User, note_id) -> None:
    from correl8 import profiles
    row = profiles.part(conn, user, "note", note_id, "That note")
    if row["deleted_at"]:
        raise not_found("That note")
    conn.execute("UPDATE note SET deleted_at = now() WHERE id = %s", (row["id"],))
    ledger.record(conn, user, "NOTE_REMOVED", "note", row["id"], row["profile_id"])
    access.touched(conn, row["profile_id"])


# -- tasks ----------------------------------------------------------------------------------------------------

_TASKS = f"""SELECT t.id, t.title, t.due, t.assignee_id, t.done_at, u.name AS assignee_name, p.id AS profile_id, p.kind,
                    p.display_name, p.classification
               FROM task t JOIN profile p ON p.id = t.profile_id LEFT JOIN app_user u ON u.id = t.assignee_id
              WHERE {access.VISIBLE}"""


def _task(row: dict) -> dict:
    return {**{k: row[k] for k in ("id", "title", "due", "done_at")},
            "profile": views.profile_ref({**row, "id": row["profile_id"]}),
            "assignee": views.person(row["assignee_id"], row["assignee_name"])}


def _found(conn: Conn, user: User, where: str, order: str = "t.done_at DESC NULLS FIRST, t.due NULLS LAST, t.created_at, t.id",
           **params) -> list[dict]:
    return [_task(r) for r in all_rows(conn, f"{_TASKS} AND {where} ORDER BY {order}", access.params(user, **params))]


def tasks_of(conn: Conn, user: User, profile_id) -> list[dict]:
    return _found(conn, user, "t.profile_id = %(profile)s", profile=profile_id)


def tasks(conn: Conn, user: User, *, mine: bool = False, done: bool = False) -> list[dict]:
    where = "p.merged_into_id IS NULL AND (t.done_at IS NOT NULL) = %(done)s" + (" AND t.assignee_id = %(uid)s" if mine else "")
    return _found(conn, user, where, done=done)


def _may_see(conn: Conn, profile_id, assignee_id) -> None:
    """A task names its profile, so it goes only to somebody who may open it."""
    if assignee_id and value(conn, """SELECT 1 FROM app_user u JOIN profile p ON p.id = %s
            WHERE u.id = %s AND u.is_active AND u.clearance >= p.classification AND (p.visibility = 'TEAM' OR p.owner_id = u.id
                  OR EXISTS (SELECT 1 FROM profile_access a WHERE a.profile_id = p.id AND a.user_id = u.id))""",
                             (profile_id, assignee_id)) is None:
        raise conflict("That person cannot open this profile, so they would not see the task. Give them access first, or "
                       "choose somebody else.")


def _title(text: str | None) -> str:
    text = (text or "").strip()
    if not 1 <= len(text) <= 300:
        raise invalid("Say what is to be done, in up to 300 characters.")
    return text


def add_task(conn: Conn, user: User, profile_id, *, title: str, due=None, assignee_id=None) -> dict:
    access.open_profile(conn, user, profile_id, write=True)
    _may_see(conn, profile_id, assignee_id)
    task_id = value(conn, "INSERT INTO task (profile_id, title, due, assignee_id, created_by) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                    (profile_id, _title(title), due, assignee_id, user.id))
    ledger.record(conn, user, "TASK_ADDED", "task", task_id, profile_id)
    return _found(conn, user, "t.id = %(task)s", task=task_id)[0]


def change_task(conn: Conn, user: User, task_id, changes: dict) -> dict:
    """`changes` holds only what was sent: title, due, assignee_id, done."""
    from correl8 import profiles
    row = profiles.part(conn, user, "task", task_id, "That task")
    title = _title(changes["title"]) if "title" in changes else row["title"]
    due, assignee = changes.get("due", row["due"]), changes.get("assignee_id", row["assignee_id"])
    if "assignee_id" in changes:
        _may_see(conn, row["profile_id"], assignee)
    done = changes.get("done")
    conn.execute("""UPDATE task SET title = %(title)s, due = %(due)s, assignee_id = %(who)s,
                           done_at = CASE WHEN %(done)s::boolean IS NULL THEN done_at WHEN %(done)s THEN coalesce(done_at, now()) END
                     WHERE id = %(id)s""", {"title": title, "due": due, "who": assignee, "done": done, "id": row["id"]})
    ledger.record(conn, user, "TASK_CHANGED", "task", row["id"], row["profile_id"], fields=sorted(changes), done=done)
    return _found(conn, user, "t.id = %(task)s", task=row["id"])[0]


# -- saved views ----------------------------------------------------------------------------------------------

def _view(user: User, row: dict) -> dict:
    return {**{k: row[k] for k in ("id", "name", "kind", "params", "shared")}, "mine": row["owner_id"] == user.id}


def saved_views(conn: Conn, user: User) -> list[dict]:
    return [_view(user, r) for r in all_rows(
        conn, "SELECT * FROM saved_view WHERE owner_id = %s OR shared ORDER BY lower(name), id", (user.id,))]


def save_view(conn: Conn, user: User, *, name: str, kind: str, params: dict, shared: bool = False) -> dict:
    """A filter set. Anybody may keep their own; sharing one changes what others see, so it needs write access."""
    if shared:
        access.need_writer(user)
    if not 1 <= len(name.strip()) <= 80 or kind not in ("INDIVIDUAL", "GROUP"):
        raise invalid("Give the view a name of up to 80 characters, for actors or for groups.")
    if len(params) > 30 or any(len(k) > 40 or len(v) > 200 for k, v in params.items()):
        raise invalid("That is too much to keep in one view.")
    row = one(conn, "INSERT INTO saved_view (owner_id, name, kind, params, shared) VALUES (%s, %s, %s, %s, %s) RETURNING *",
              (user.id, name.strip(), kind, Jsonb(params), shared))
    ledger.record(conn, user, "VIEW_SAVED", "view", row["id"], shared=shared)
    return _view(user, row)


def remove_view(conn: Conn, user: User, view_id) -> None:
    """Your own, or a shared one when you administer."""
    if value(conn, "DELETE FROM saved_view WHERE id = %s AND (owner_id = %s OR (shared AND %s)) RETURNING id",
             (view_id, user.id, user.is_admin)) is None:
        raise not_found("That view")
    ledger.record(conn, user, "VIEW_REMOVED", "view", view_id)


# -- side by side ---------------------------------------------------------------------------------------------

def _names(conn: Conn, card: dict) -> dict:
    """{folded: as written} of everything one profile is called."""
    from correl8.identifiers import handle
    rows = all_rows(conn, "SELECT value FROM alias WHERE profile_id = %s ORDER BY created_at, value", (card["id"],))
    out: dict = {}
    for text in [card["display_name"], *(r["value"] for r in rows)]:
        out.setdefault(handle(text), text)
    return out


def compare(conn: Conn, user: User, a_id, b_id) -> dict:
    """Compare. Both must be readable, and only what the reader may open of each is set beside the other."""
    from correl8 import profiles, style
    if str(a_id) == str(b_id):
        raise invalid("Choose two different profiles.")
    a_id, b_id = (access.open_profile(conn, user, i)["id"] for i in (a_id, b_id))
    a, b = profiles.cards(conn, user, [a_id, b_id])
    a_accounts, b_accounts = (profiles.accounts_of(conn, user, i) for i in (a_id, b_id))
    held = {(x["type"], x["norm"]) for x in b_accounts if x["held_by"] == "ACTOR"}
    a_names, b_names = _names(conn, a), _names(conn, b)
    similar = all_rows(conn, """SELECT x.v AS a, y.v AS b FROM unnest(%s::text[]) AS x(v), unnest(%s::text[]) AS y(v)
                                 WHERE similarity(x.v, y.v) >= 0.4 ORDER BY similarity(x.v, y.v) DESC, x.v, y.v LIMIT 50""",
                       ([v for k, v in a_names.items() if k not in b_names], [v for k, v in b_names.items() if k not in a_names]))
    # The same source: counted as one origin, or the very same file.
    pairs = all_rows(conn, """SELECT i.id AS a, j.id AS b FROM item i JOIN blob bi ON bi.id = i.blob_id
                                 JOIN item j ON j.profile_id = %(b)s JOIN blob bj ON bj.id = j.blob_id
                                WHERE i.profile_id = %(a)s AND (j.origin_group = i.origin_group OR bj.sha256 = bi.sha256)
                                  AND i.classification <= %(clearance)s::tlp AND j.classification <= %(clearance)s::tlp
                                  AND i.purged_at IS NULL AND j.purged_at IS NULL ORDER BY i.created_at, j.created_at LIMIT 50""",
                     access.params(user, a=a_id, b=b_id))
    alike = branding.between(conn, user, a_id, b_id)
    wanted = [p[k] for p in pairs + alike for k in ("a", "b")]
    items = {c["id"]: c for c in views.item_cards(conn, all_rows(conn, views.ITEM + " WHERE i.id = ANY(%s)", (wanted,)), user)}
    theirs = {str(g["id"] or g["name"].casefold()) for g in b["groups"]}
    merged = profiles.merges(conn, user, "(m.winner_id, m.loser_id) IN ((%s, %s), (%s, %s))", (a_id, b_id, b_id, a_id))
    compared = style.comparison_between(conn, user, a_id, b_id)
    for here, there in ((a_id, b_id), (b_id, a_id)):
        ledger.record(conn, user, "PROFILES_COMPARED", "profile", here, here, other=there)
    return {"a": a, "b": b,
            "shared_accounts": [x for x in a_accounts if x["held_by"] == "ACTOR" and (x["type"], x["norm"]) in held],
            "shared_aliases": [v for k, v in a_names.items() if k in b_names],
            "similar_aliases": similar,
            "shared_sources": [{"a": items[p["a"]], "b": items[p["b"]]} for p in pairs],
            "shared_branding": [{"a": items[p["a"]], "b": items[p["b"]], "same_file": p["same_file"]} for p in alike],
            "shared_groups": [{"name": g["name"], "id": g["id"]} for g in a["groups"] if str(g["id"] or g["name"].casefold()) in theirs],
            "style": compared,
            "previous_merge": merged[0] if merged else None}


# -- home -----------------------------------------------------------------------------------------------------

def _some(limit: int) -> SimpleNamespace:
    return SimpleNamespace(limit=limit, offset=0)


def _plain(cards: list[dict]) -> list[dict]:
    """ItemCard as the contract has it: `items.cards` adds the profile, which Home does not carry."""
    return [{k: v for k, v in card.items() if k != "profile"} for card in cards]


def home(conn: Conn, user: User) -> dict:
    """Home. Every count and list holds only what this reader may open."""
    from correl8 import events, items, profiles, versions
    p = access.params(user)
    mine = f"SELECT p.id FROM profile p WHERE p.merged_into_id IS NULL AND {access.VISIBLE}"

    def ids(where: str, order: str, limit: int) -> list:
        return [r["id"] for r in all_rows(conn, f"{mine} AND {where} ORDER BY {order} LIMIT {limit}", p)]

    waiting = "i.state = 'POSSIBLE' AND i.purged_at IS NULL"
    possibles = items.cards(conn, user, waiting, {}, _some(5), order="i.created_at, i.id")
    expiring = items.cards(conn, user, waiting + " AND i.retention_until <= now() + interval '14 days'", {}, _some(10),
                           order="i.retention_until, i.id")
    kinds = {r["kind"]: r["n"] for r in all_rows(
        conn, f"SELECT p.kind, count(*) AS n FROM profile p WHERE p.merged_into_id IS NULL AND {access.VISIBLE} GROUP BY p.kind", p)}
    sealed = items.cards(conn, user, "i.state = 'SEALED'", {}, _some(1))["total"]
    from correl8 import reports
    out = {"tasks": tasks(conn, user, mine=True),
           "reviews": versions.waiting_for(conn, user),
           "reopened": profiles.cards(conn, user, ids("p.work_state = 'REOPENED'", "p.owner_id = %(uid)s DESC, p.updated_at DESC", 10)),
           "recent": profiles.cards(conn, user, ids("TRUE", "p.updated_at DESC, p.id", 8)),
           "possibles": {"total": possibles["total"], "oldest": _plain(possibles["rows"])},
           "expiring": {"total": expiring["total"], "rows": _plain(expiring["rows"])},
           "events": events.cards(conn, user, limit=5),
           "totals": {"actors": kinds.get("INDIVIDUAL", 0), "groups": kinds.get("GROUP", 0), "sealed": sealed,
                     "reports": reports.listing(conn, user, limit=1)["total"]}}
    if possibles["rows"] or expiring["rows"]:
        ledger.record(conn, user, "HOME_OPENED")       # titles and excerpts of evidence are on the page
    return out
