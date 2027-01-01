"""Messages to the people a change concerns."""
from __future__ import annotations

from correl8.db import Conn, all_rows


def tell_owner(conn: Conn, profile_id, kind: str, message: str, dedupe: str = "") -> None:
    conn.execute("""INSERT INTO alert (user_id, profile_id, kind, message, dedupe)
                    SELECT owner_id, id, %(k)s, %(m)s, %(d)s FROM profile WHERE id = %(p)s
                    ON CONFLICT (user_id, dedupe) WHERE read_at IS NULL DO NOTHING""",
                 {"k": kind, "m": message, "d": f"{kind}:{profile_id}:{dedupe or message}", "p": profile_id})


def tell_admins(conn: Conn, kind: str, message: str, profile_id=None) -> None:
    conn.execute("""INSERT INTO alert (user_id, profile_id, kind, message, dedupe)
                    SELECT id, %(p)s, %(k)s, %(m)s, %(d)s FROM app_user WHERE role = 'ADMIN' AND is_active
                    ON CONFLICT (user_id, dedupe) WHERE read_at IS NULL DO NOTHING""",
                 {"p": profile_id, "k": kind, "m": message, "d": f"{kind}:{message}"})


def shared_identifier(conn: Conn, profile_id, type_: str, norm: str, label: str) -> list[dict]:
    """Other profiles holding the same strong identifier. Both owners hear of it, but an owner who may not open the
    other profile is told only that there is one."""
    others = all_rows(conn, """SELECT p.id, p.display_name, p.owner_id, p.classification, p.visibility
                                 FROM account a JOIN profile p ON p.id = a.profile_id
                                WHERE a.type = %s AND a.norm = %s AND a.profile_id <> %s AND a.strong
                                  AND p.merged_into_id IS NULL""", (type_, norm, profile_id))
    if not others:
        return []
    me = conn.execute("SELECT id, display_name, owner_id, classification, visibility FROM profile WHERE id = %s",
                      (profile_id,)).fetchone()
    for other in others:
        for reader, seen in ((me, other), (other, me)):
            open_to = conn.execute(
                """SELECT u.clearance >= %s::tlp AND (%s = 'TEAM' OR u.id = %s OR EXISTS (SELECT 1 FROM profile_access
                          WHERE profile_id = %s AND user_id = u.id)) AS ok FROM app_user u WHERE u.id = %s""",
                (seen["classification"], seen["visibility"], seen["owner_id"], seen["id"], reader["owner_id"])).fetchone()["ok"]
            name = f"{seen['display_name']} also has it. Compare the two." if open_to else \
                "another profile you cannot open also has it. Ask an administrator who owns it."
            tell_owner(conn, reader["id"], "SHARED_IDENTIFIER", f"{label} is a strong identifier, and {name}",
                       f"{type_}:{norm}:{seen['id']}")
    return others
