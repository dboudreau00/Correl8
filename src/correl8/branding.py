"""How an actor or a group presents itself, and who else uses the same pictures. Groups rebrand and artwork is reused, so a
picture that looks like one on another profile is a lead. It is only ever a suggestion, and nothing is graded on it.

Two pictures look alike when they are the same file, or when the reader's difference hashes (sandbox/image.py) are within `NEAR`
of 64 bits. Measured on 1,140 invented emblems, round marks, banners, threads and advertisements, and on stock photos and icons:
saving again as JPEG or WebP, other sizes down to 100 pixels, and a tenth to a fifth more or less light, contrast or colour stay
within 6 bits nine times in ten, and turning every hue by 15 degrees 86 times in 100. Of 369,000 pairs of different pictures, 19
came that close, leaving aside round marks with other letters in them, where one pair in 24 did.

What it cannot find: a crop, a mirrored or turned picture, a picture inside a screenshot, one drawn again, light and dark
swapped, and another ground round the same mark. It cannot tell two round marks with different letters apart for sure. And a
picture with almost nothing in it, such as a blank, a colour slope, two halves, or a page of text on a white ground, is only
ever found as the same file."""
from __future__ import annotations

from correl8 import access, views
from correl8.accounts import User
from correl8.db import Conn, all_rows

KINDS = ("AVATAR", "LOGO", "BANNER", "THREAD", "ADVERT", "SITE", "OTHER")
NEAR = 6
#: How often neighbouring bits of a hash must differ: across, down, and both together. Below that the picture has almost no
#: structure, and its hash is that of many others: a blank is all zeros, and two halves are eight equal rows.
_EACH_WAY, _BOTH_WAYS = 8, 24
#: The most look-alikes given for one picture, the same file first and then the closest. A forum's stock avatar has no end of them.
MOST = 50

#: Pictures `i` that count. What was ruled out or deleted says nothing about a profile any more.
COUNTED = "i.kind = 'IMAGE' AND i.state <> 'RULED_OUT' AND i.purged_at IS NULL"
#: The same for the other picture, `o`, on profile `p`.
_OTHER = f"{access.under(COUNTED, 'i', 'o')} AND o.id <> m.id AND p.merged_into_id IS NULL"


def _structured(h: str) -> str:
    """SQL: whether a hash says enough about its picture. Its eight rows of eight bits lie one after the other."""
    across, down = f"bit_count((({h} # ({h} >> 1)) & 0x7f7f7f7f7f7f7f7f)::bit(64))", f"bit_count((({h} # ({h} >> 8)) & 0x00ffffffffffffff)::bit(64))"
    return f"{across} >= {_EACH_WAY} AND {down} >= {_EACH_WAY} AND {across} + {down} >= {_BOTH_WAYS}"


def _alike(conn: Conn, mine: str, theirs: str, params: dict) -> list[dict]:
    """{mine, id, profile_id, title, branding, classification, same_file}: pictures `o` that look like the pictures `i` chosen by
    `mine`. `theirs` is the condition on `o`, its profile `p` and the picture `m` it is like, and says who may see it."""
    return all_rows(conn, f"""
        WITH m AS MATERIALIZED (SELECT i.id, i.profile_id, i.branding, i.dhash, b.sha256, i.created_at
                                  FROM item i JOIN blob b ON b.id = i.blob_id WHERE {COUNTED} AND {mine}),
             found AS (SELECT m.id AS mine, o.id AS other, 0 AS bits, true AS same
                         FROM m JOIN blob b ON b.sha256 = m.sha256 JOIN item o ON o.blob_id = b.id
                       UNION ALL
                       SELECT m.id, o.id, bit_count((o.dhash # m.dhash)::bit(64)), false
                         FROM m JOIN item o ON o.dhash IS NOT NULL AND bit_count((o.dhash # m.dhash)::bit(64)) <= {NEAR}
                        WHERE {_structured("m.dhash")} AND {_structured("o.dhash")}),
             seen AS (SELECT f.mine, o.id, o.profile_id, o.title, o.branding, o.classification, bool_or(f.same) AS same_file,
                             row_number() OVER (PARTITION BY f.mine ORDER BY bool_or(f.same) DESC, o.profile_id = m.profile_id, min(f.bits),
                                                                             o.created_at, o.id) AS place, m.created_at AS mine_at
                        FROM found f JOIN m ON m.id = f.mine JOIN item o ON o.id = f.other JOIN profile p ON p.id = o.profile_id
                       WHERE {_OTHER} AND {theirs}
                       GROUP BY f.mine, o.id, m.profile_id, m.created_at)
        SELECT mine, id, profile_id, title, branding, classification, same_file FROM seen WHERE place <= {MOST}
         ORDER BY mine_at, mine, place""", params)


def of_profile(conn: Conn, user: User, profile_id) -> dict:
    """Branding. A look-alike on a page or in an item this reader may not open is absent, and nothing says so."""
    from correl8 import profiles
    pid = access.open_profile(conn, user, profile_id)["id"]
    rows = all_rows(conn, f"""{views.ITEM} WHERE i.profile_id = %(id)s AND i.branding IS NOT NULL AND {COUNTED}
                                AND i.classification <= %(clearance)s::tlp
                              ORDER BY coalesce(i.occurred_at, i.captured_at) DESC, i.captured_at DESC, i.id""", access.params(user, id=pid))
    alike: dict = {}
    for r in _alike(conn, "i.id = ANY(%(ids)s::uuid[])", f"o.classification <= %(clearance)s::tlp AND {access.VISIBLE}",
                    access.params(user, ids=[r["id"] for r in rows])) if rows else []:
        alike.setdefault(r["mine"], []).append(r)
    known = views.refs(conn, user, [r["profile_id"] for found in alike.values() for r in found])
    assets = []
    for row, card in zip(rows, views.item_cards(conn, rows, user), strict=True):
        size = row["derived"].get("image") or {}
        assets.append(card | {"width": size.get("width"), "height": size.get("height"), "looks_like": [
            {"item_id": r["id"], "title": r["title"], "branding": r["branding"], "profile": known[r["profile_id"]], "same_file": r["same_file"]}
            for r in alike.get(row["id"], []) if r["profile_id"] in known]})
    profiles.opened(conn, user, pid)
    return {"assets": assets}


def between(conn: Conn, user: User, a_id, b_id) -> list[dict]:
    """{a, b, same_file} for pictures of two profiles the caller has opened, at least one of each pair a branding picture."""
    return [{"a": r["mine"], "b": r["id"], "same_file": r["same_file"]} for r in _alike(
        conn, "i.profile_id = %(a)s AND i.classification <= %(clearance)s::tlp",
        "o.profile_id = %(b)s AND o.classification <= %(clearance)s::tlp AND (m.branding IS NOT NULL OR o.branding IS NOT NULL)",
        access.params(user, a=a_id, b=b_id))][:MOST]


def elsewhere(conn: Conn, item_id, other_id=None) -> list[dict]:
    """Look-alikes of one picture on other profiles, or on that one, whoever may open them. The caller says who hears of it."""
    return _alike(conn, "i.id = %(id)s", "o.profile_id <> m.profile_id AND (%(other)s::uuid IS NULL OR o.profile_id = %(other)s)",
                  {"id": item_id, "other": other_id})
