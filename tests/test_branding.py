"""How a profile presents itself: branding pictures, the ones on other profiles that look like them, who hears of it, and the
pictures a report prints."""
from __future__ import annotations

import io
import json
import zipfile

import make
import psycopg
import pypdf
import pytest
from api import Browser, error
from PIL import Image, ImageDraw, ImageEnhance
from psycopg.errors import CheckViolation, InsufficientPrivilege
from test_evidence import contract, desk, judge, read, run_jobs, sent  # noqa: F401
from test_gates_versions import ready, submit
from test_reports_exports import fetch, order, text

from correl8 import branding, crypto, migrate, profiles, reports, store
from correl8.db import all_rows, one, value
from correl8.sandbox.image import _dhash

KINDS = {"AVATAR": "Avatar", "LOGO": "Logo", "BANNER": "Banner", "THREAD": "Thread design", "ADVERT": "Advertisement", "SITE": "Site", "OTHER": "Other"}


@pytest.fixture(autouse=True)
def alone(tx, _database):
    """Every test looks at its own pictures. Those of the tests before it are deleted ones."""
    with tx() as conn:
        # Not one that a finished report of an earlier test cites: the database keeps those. Without its mark it looks like nothing.
        conn.execute("""UPDATE item i SET dhash = NULL, branding = NULL WHERE kind = 'IMAGE' AND purged_at IS NULL
                           AND EXISTS (SELECT 1 FROM report_holds h WHERE h.object_id = i.id)""")
        conn.execute("""UPDATE item i SET purged_at = now() WHERE kind = 'IMAGE' AND purged_at IS NULL
                           AND NOT EXISTS (SELECT 1 FROM report_holds h WHERE h.object_id = i.id)""")


# -- pictures -------------------------------------------------------------------------------------------------

def lantern(ink="#C9793A", ground="#17110C", size=(480, 480)) -> Image.Image:
    im = Image.new("RGB", (480, 480), ground)
    d = ImageDraw.Draw(im)
    for n, fill in enumerate((ink, ground, ink)):
        d.polygon([(240, 40 + n * 45), (410 - n * 40, 150), (410 - n * 40, 330), (240, 440 - n * 45), (70 + n * 40, 330), (70 + n * 40, 150)], fill=fill)
    d.polygon([(240, 190), (290, 270), (240, 330), (190, 270)], fill="#F2C38B")
    return im.resize(size)


def harbour() -> Image.Image:
    im = Image.new("RGB", (480, 480), "#CFDDE5")
    d = ImageDraw.Draw(im)
    for n in range(5):
        d.rectangle((30 + n * 90, 200 - n % 2 * 160, 85 + n * 90, 360 - n % 3 * 60), fill="#1A252C")
    d.arc((60, 200, 420, 470), 10, 170, fill="#7F99A8", width=34)
    return im


def board() -> Image.Image:
    im = Image.new("RGB", (900, 600), "#101626")
    d = ImageDraw.Draw(im)
    for n in range(6):
        d.rectangle((40 + n % 3 * 60, 30 + n * 95, 360 + n % 2 * 420, 90 + n * 95), fill=("#8FAEFF", "#1B2947", "#E8ECEF")[n % 3])
    return im


def png(im: Image.Image, fmt="PNG", **how) -> bytes:
    out = io.BytesIO()
    im.save(out, fmt, **how)
    return out.getvalue()


def again(im: Image.Image, fmt: str, quality: int) -> Image.Image:
    return Image.open(io.BytesIO(png(im, fmt, quality=quality))).convert("RGB")


def put(conn, p, u, im: Image.Image | None, kind="AVATAR", state="LINKED", **more) -> dict:
    """A picture that has been read, without storage."""
    mark = {"dhash": int.from_bytes(bytes.fromhex(_dhash(im)), "big", signed=True)} if im else {}
    return make.item(conn, p, u, state, kind="IMAGE", branding=kind, **mark | more)


def gallery(b, p) -> dict:
    """{title: [titles of its look-alikes]}"""
    r = b.get(f"/profiles/{p['id']}/branding")
    assert r.status_code == 200, r.text
    return {a["title"]: [x["title"] for x in a["looks_like"]] for a in r.json()["assets"]}


def told(b) -> list[str]:
    return [r["message"] for r in b.get("/alerts").json()["rows"] if r["kind"] == "SHARED_BRANDING"]


# -- the main path --------------------------------------------------------------------------------------------

def test_a_logo_goes_in_is_shown_filtered_and_taken_off(tx, desk):  # noqa: F811
    b, u, p = desk
    for kind, more in (("FILE", "LOGO"), ("IMAGE", "STICKER")):
        r = b.post(f"/profiles/{p['id']}/items/upload", files={"file": ("a.png", png(lantern()), "image/png")}, data={"kind": kind, "branding": more})
        error(r, 400, "invalid")
    card = sent(b, p, png(lantern()), "IMAGE", "logo.png", branding="LOGO", title="Crew logo", occurred_at="2026-03-01T00:00:00Z")
    plain = sent(b, p, png(board()), "IMAGE", "board.png", title="Screenshot")
    assert set(card) == contract("ItemCard") and card["branding"] == "LOGO" and plain["branding"] is None
    (waiting,) = b.get(f"/profiles/{p['id']}/branding").json()["assets"]
    assert set(waiting) == contract("BrandAsset") and waiting["width"] is None and waiting["processing"] == "PENDING"
    run_jobs()

    r = b.patch(f"/items/{plain['id']}", json={"branding": "THREAD"})
    assert r.status_code == 200 and r.json()["branding"] == "THREAD"
    assets = b.get(f"/profiles/{p['id']}/branding").json()["assets"]
    assert [(a["title"], a["branding"], a["width"], a["height"], a["has_image"]) for a in assets] == [
        ("Screenshot", "THREAD", 900, 600, True), ("Crew logo", "LOGO", 480, 480, True)], "newest first"
    of = lambda q: {r["title"] for r in b.get(f"/items?profile_id={p['id']}&{q}").json()["rows"]}  # noqa: E731
    assert of("branding=any") == {"Screenshot", "Crew logo"} and of("branding=LOGO") == {"Crew logo"} and of("branding=SITE") == set()
    error(b.get("/items?branding=STICKER"), 400, "invalid")
    details = {e["title"]: e["detail"] for e in b.get(f"/profiles/{p['id']}/timeline").json() if e["kind"] == "EVIDENCE"}
    assert details == {"Screenshot": "Thread design, possible", "Crew logo": "Logo, possible"}
    assert b.get("/meta").json()["labels"]["branding"] == KINDS and set(KINDS) == set(branding.KINDS)

    assert b.patch(f"/items/{plain['id']}", json={"branding": None}).json()["branding"] is None
    assert set(gallery(b, p)) == {"Crew logo"}
    changes = [c["detail"] for c in read(b, plain["id"])["custody"] if c["action"] == "ITEM_CHANGED"]
    assert [(c["was"], c["now"]) for c in changes] == [({"branding": "THREAD"}, {"branding": None}), ({"branding": None}, {"branding": "THREAD"})]
    note = b.post(f"/profiles/{p['id']}/items/text", json={"title": "Words", "body": "words"}).json()
    error(b.patch(f"/items/{note['id']}", json={"branding": "LOGO"}), 400, "invalid")
    with pytest.raises(CheckViolation), tx() as conn:
        make.item(conn, p, u, branding="LOGO")

    judge(b, card, "RULED_OUT")
    assert gallery(b, p) == {}


def test_a_sealed_picture_takes_a_kind_and_nothing_else(tx, desk):  # noqa: F811
    b, u, p = desk
    card = sent(b, p, png(lantern()), "IMAGE", "a.png")
    run_jobs()
    assert b.post(f"/items/{card['id']}/seal", json={"relevance": "HIGH", "reason": "Their own avatar."}).status_code == 200
    r = b.patch(f"/items/{card['id']}", json={"branding": "AVATAR", "pinned": True})
    assert r.status_code == 200 and (r.json()["branding"], r.json()["state"]) == ("AVATAR", "SEALED")
    error(b.patch(f"/items/{card['id']}", json={"branding": "LOGO", "title": "Another"}), 409, "conflict")
    d = read(b, card["id"])
    assert d["branding"] == "AVATAR" and d["custody"][1]["detail"]["now"] == {"branding": "AVATAR", "pinned": True}
    with pytest.raises(InsufficientPrivilege), tx() as conn:
        conn.execute("UPDATE item SET title = 'Another' WHERE id = %s", (card["id"],))


def test_pictures_read_before_this_get_their_hash(scratch, monkeypatch):
    """Migration 0017 on a database that has pictures in it."""
    app, owner = scratch
    files = migrate.migration_files()
    with psycopg.connect(owner) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    monkeypatch.setattr(migrate, "migration_files", lambda: [f for f in files if f[0] < "0017"])
    migrate.migrate(owner, app)
    from psycopg.rows import dict_row

    from correl8.db import Jsonb
    with psycopg.connect(owner, row_factory=dict_row) as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        for mark in ("f0e1d2c3b4a59687", "0123456789abcdef", "nonsense"):
            make.item(conn, p, u, kind="IMAGE", title=mark, derived=Jsonb({"dhash": mark}))
        make.item(conn, p, u, "SEALED", kind="IMAGE", title="ffffffffffffffff", derived=Jsonb({"dhash": "f" * 16}))
    monkeypatch.undo()
    assert migrate.migrate(owner, app) == [n for n, _ in files if n >= "0017"]
    with psycopg.connect(owner, row_factory=dict_row) as conn:
        got = {r["title"]: r["dhash"] for r in all_rows(conn, "SELECT title, dhash FROM item")}
    assert got.pop("nonsense") is None and {t: h & (1 << 64) - 1 for t, h in got.items()} == {t: int(t, 16) for t in got} and len(got) == 3


# -- look-alikes ----------------------------------------------------------------------------------------------

@pytest.fixture
def pair(tx):
    """One analyst with two profiles, and the first has the lantern for its avatar."""
    with tx() as conn:
        u = make.user(conn)
        p, q = make.profile(conn, u), make.profile(conn, u)
        put(conn, p, u, lantern(), title="first")
    return Browser(u), u, p, q


CHANGED = {
    "saved as JPEG": lambda im: again(im, "JPEG", 60), "saved as WebP": lambda im: again(im, "WEBP", 50), "half the size": lambda im: im.resize((240, 240)),
    "a thumbnail": lambda im: again(im.resize((100, 100)), "JPEG", 75), "larger": lambda im: im.resize((900, 900)),
    "a little lighter": lambda im: ImageEnhance.Brightness(im).enhance(1.15), "paler": lambda im: ImageEnhance.Color(im).enhance(.6),
    "more contrast": lambda im: ImageEnhance.Contrast(im).enhance(1.15), "another metal": lambda im: lantern("#B9854A"),
    "all at once": lambda im: again(ImageEnhance.Brightness(im.resize((200, 200))).enhance(.9), "JPEG", 70)}


@pytest.mark.parametrize("how", CHANGED)
def test_a_changed_copy_is_found_from_both_sides(tx, pair, how):
    b, u, p, q = pair
    with tx() as conn:
        put(conn, q, u, CHANGED[how](lantern()), None, title="second")
    (asset,) = b.get(f"/profiles/{p['id']}/branding").json()["assets"]
    (found,) = asset["looks_like"]
    assert (found["title"], found["branding"], found["same_file"], found["profile"]["id"]) == ("second", None, False, str(q["id"]))
    for one_, two in ((p, q), (q, p)):
        (shared,) = b.get(f"/compare?a={one_['id']}&b={two['id']}").json()["shared_branding"]
        assert {shared["a"]["title"], shared["b"]["title"]} == {"first", "second"} and not shared["same_file"]
        assert shared["a"]["profile_id"] == str(one_["id"]) and set(shared["a"]) == contract("ItemCard")


def test_different_pictures_and_empty_ones_are_not_found(tx, pair):
    b, u, p, q = pair
    halves, slope = Image.new("RGB", (400, 400), "white"), Image.linear_gradient("L").rotate(90).convert("RGB")
    ImageDraw.Draw(halves).rectangle((0, 0, 200, 400), fill="black")
    faint = Image.new("RGB", (400, 400), "white")
    ImageDraw.Draw(faint).text((150, 190), "vex", fill="#888888")
    empty = {"white": Image.new("RGB", (300, 300), "white"), "blue": Image.new("RGB", (200, 90), "#1B2947"), "halves": halves, "slope": slope, "faint": faint}
    with tx() as conn:
        for name, im in {"harbour": harbour(), "board": board()}.items():
            put(conn, q, u, im, title=name)
        for name, im in empty.items():      # each beside a copy of itself, which a blank cannot be known by
            put(conn, p, u, im, title=name)
            put(conn, q, u, again(im.resize((150, 150)), "JPEG", 80), title=f"{name} again")
    assert gallery(b, p) == {"first": [], **{n: [] for n in empty}}
    assert gallery(b, q) == {"harbour": [], "board": [], **{f"{n} again": [] for n in empty}}
    assert b.get(f"/compare?a={p['id']}&b={q['id']}").json()["shared_branding"] == []


def test_the_same_file_is_found_even_before_it_is_read(tx, pair):
    b, u, p, q = pair
    with tx() as conn:
        mine = put(conn, p, u, None, "LOGO", title="mine")
        sha = value(conn, "SELECT sha256 FROM blob WHERE id = %s", (mine["blob_id"],))
        put(conn, q, u, None, "BANNER", title="theirs", blob_id=make.blob(conn, sha=sha)["id"])
        put(conn, q, u, lantern(), title="closer look")
    (found,) = next(a for a in b.get(f"/profiles/{p['id']}/branding").json()["assets"] if a["title"] == "mine")["looks_like"]
    assert found["title"] == "theirs" and found["same_file"] and found["branding"] == "BANNER"
    shared = b.get(f"/compare?a={p['id']}&b={q['id']}").json()["shared_branding"]
    assert {(s["a"]["title"], s["b"]["title"], s["same_file"]) for s in shared} == {("mine", "theirs", True), ("first", "closer look", False)}


def test_what_was_ruled_out_or_deleted_does_not_count(tx, pair):
    b, u, p, q = pair
    with tx() as conn:
        put(conn, q, u, lantern(), state="RULED_OUT", title="not theirs")
        gone = put(conn, q, u, lantern(), state="RULED_OUT", title="gone")
        conn.execute("UPDATE item SET state = 'POSSIBLE', purged_at = now() WHERE id = %s", (gone["id"],))
        plain = put(conn, q, u, lantern(), None, title="plain")
        put(conn, q, u, lantern(), None, title="plain too")
    assert {t: sorted(like) for t, like in gallery(b, p).items()} == {"first": ["plain", "plain too"]}
    shared = b.get(f"/compare?a={p['id']}&b={q['id']}").json()["shared_branding"]
    assert {s["b"]["title"] for s in shared} == {"plain", "plain too"}, "a plain picture beside a branding one"
    assert b.get(f"/items/{plain['id']}").json()["branding"] is None
    with tx() as conn:
        conn.execute("UPDATE item SET state = 'RULED_OUT' WHERE title = 'first' AND profile_id = %s", (p["id"],))
    assert b.get(f"/compare?a={p['id']}&b={q['id']}").json()["shared_branding"] == [], "two plain pictures are not branding"


def test_nothing_hints_at_a_closed_profile_or_a_closed_item(tx):
    with tx() as conn:
        boss, low = make.user(conn), make.user(conn, clearance="AMBER")
        mine = make.profile(conn, low, "open_actor")
        put(conn, mine, low, lantern(), title="first")
        put(conn, mine, low, harbour(), title="alone")
        shut, high = make.profile(conn, boss, "shut_actor", visibility="RESTRICTED"), make.profile(conn, boss, "red_actor", classification="RED")
        seen = make.profile(conn, boss, "seen_actor")
        put(conn, shut, boss, lantern(), title="hidden one")
        put(conn, high, boss, lantern(), title="hidden two", classification="RED")
        put(conn, seen, boss, lantern(), title="hidden three", classification="RED")
    b = Browser(low)
    r = b.get(f"/profiles/{mine['id']}/branding")
    assert all(a["looks_like"] == [] for a in r.json()["assets"])
    first, alone = ({k: v for k, v in a.items() if k not in ("id", "title", "created_at", "captured_at")} for a in r.json()["assets"])
    assert first == alone, "exactly as for a picture that is like no other"
    assert b.get(f"/compare?a={mine['id']}&b={seen['id']}").json()["shared_branding"] == []
    assert gallery(b, seen) == {}
    error(b.get(f"/profiles/{shut['id']}/branding"), 404)
    (asset, _) = sorted(Browser(boss).get(f"/profiles/{mine['id']}/branding").json()["assets"], key=lambda a: -len(a["looks_like"]))
    assert {x["title"] for x in asset["looks_like"]} == {"hidden one", "hidden two", "hidden three"}, "the one who may open them sees them"


# -- who hears of it ------------------------------------------------------------------------------------------

@pytest.fixture
def owners(tx, desk):  # noqa: F811
    """The desk with a picture coming in, and somebody else whose profile has one like it."""
    b, u, p = desk
    with tx() as conn:
        other = make.user(conn, clearance="AMBER")
        q = make.profile(conn, other, f"tin_harbour_{make.uuid.uuid4().hex[:6]}")
        put(conn, q, other, lantern(), "LOGO", title="Their mark")
        put(conn, q, other, lantern("#B9854A"), "LOGO", title="Their mark in brass")
    return b, p, Browser(other), q


def test_both_owners_hear_once_when_it_has_been_read(tx, owners):
    b, p, other, q = owners
    card = sent(b, p, png(again(lantern(), "JPEG", 70)), "IMAGE", "a.png", branding="AVATAR", title="New face")
    assert told(b) == [] == told(other)
    run_jobs()
    assert told(b) == [f"Avatar “New face” looks like a picture on {q['display_name']}. Compare the two."]
    (said,) = told(other)
    assert said.startswith("Logo “Their mark") and said.endswith("looks like a picture on bit_forge. Compare the two."), "the closest of theirs, and not one for each"
    for kind in ("LOGO", None, "SITE"):          # called something else, taken off and put back
        b.patch(f"/items/{card['id']}", json={"branding": kind})
    assert len(told(b)) == len(told(other)) == 1

    b.patch(f"/profiles/{p['id']}", json={"visibility": "RESTRICTED"})
    (said,) = told(other)
    assert "bit_forge" not in said and "cannot open" in said and "Their mark" in said
    b.patch(f"/profiles/{p['id']}", json={"visibility": "TEAM"})
    b.patch(f"/items/{card['id']}", json={"classification": "RED"})
    (said,) = told(other)
    assert "bit_forge" not in said and "Their mark" not in said


def test_a_plain_picture_is_told_of_when_it_is_called_branding(tx, owners):
    b, p, other, q = owners
    card = sent(b, p, png(lantern()), "IMAGE", "a.png")
    run_jobs()
    assert told(b) == [] == told(other)
    b.patch(f"/items/{card['id']}", json={"branding": "AVATAR"})
    assert len(told(b)) == len(told(other)) == 1


def test_an_owner_who_is_not_cleared_hears_nothing(tx, owners):
    b, p, other, q = owners
    sent(b, p, png(lantern()), "IMAGE", "a.png", branding="AVATAR", classification="RED")
    run_jobs()
    assert len(told(b)) == 1 and told(other) == []


# -- moving ---------------------------------------------------------------------------------------------------

def test_merge_undo_and_split_carry_it(tx, pair):
    b, u, p, q = pair
    with tx() as conn:
        second = put(conn, q, u, lantern(), "BANNER", title="second")
    assert gallery(b, p) == {"first": ["second"]}
    assert b.post(f"/profiles/{p['id']}/merge", json={"loser_id": str(q["id"]), "reason": "The same crew."}).status_code == 204
    assert gallery(b, p) == {"first": ["second"], "second": ["first"]}
    with tx() as conn:
        m = value(conn, "SELECT id FROM profile_merge WHERE loser_id = %s", (q["id"],))
    assert b.post(f"/merges/{m}/undo").status_code == 204
    assert gallery(b, p) == {"first": ["second"]} and gallery(b, q) == {"second": ["first"]}
    new = b.post(f"/profiles/{q['id']}/split", json={"display_name": "a third crew", "subject_basis": "Another crew with the same art.",
                                                     "item_ids": [str(second["id"])]}).json()
    assert gallery(b, q) == {} and gallery(b, new) == {"second": ["first"]}
    assert b.get(f"/items/{second['id']}").json()["branding"] == "BANNER"


# -- reports --------------------------------------------------------------------------------------------------

def stored(conn, p, u, im: Image.Image, kind, *, tint=0, **more) -> dict:
    """A picture with its file and its display copy in storage."""
    def keep(data, media):
        got = store.receive(io.BytesIO(data))
        try:
            return store.put(conn, got, where="possibles", media_type=media, filename="p.png", created_by=u.id)
        finally:
            make.os.unlink(got.path)
    im = im.copy()
    im.putpixel((0, 0), (tint, tint, tint))         # so that no two files are the same
    return make.item(conn, p, u, more.pop("state", "LINKED"), kind="IMAGE", branding=kind, blob_id=keep(png(im), "image/png")["id"],
                     display_blob_id=keep(png(im, "WEBP", quality=86), "image/webp")["id"], **more)


def pictures_in(pdf: bytes) -> list[Image.Image]:
    """Each once: every page of a report lists what all of them use."""
    return [i.image.convert("RGB") for i in {i.data: i for page in pypdf.PdfReader(io.BytesIO(pdf)).pages for i in page.images}.values()]


def smoothed(pdf: bytes) -> int:
    """Pictures that ask the reader to smooth them, which PDF/A-2 forbids (6.2.8)."""
    return sum(str(x.get_object().get("/Interpolate")).lower() == "true" for page in pypdf.PdfReader(io.BytesIO(pdf)).pages
               for x in page["/Resources"].get("/XObject", {}).get_object().values())


def far(a: Image.Image, b: Image.Image) -> float:
    a, b = (x.resize((60, 60)).tobytes() for x in (a, b))
    return sum(abs(x - y) for x, y in zip(a, b, strict=True)) / len(a)


def test_the_actor_report_prints_the_frozen_pictures(tx):
    with tx() as conn:
        u = make.user(conn)
        p, _ = ready(conn, u)
        logo = stored(conn, p, u, lantern(), "LOGO", title="Crew logo", occurred_at="2026-05-03T00:00:00Z")
        stored(conn, p, u, board(), "BANNER", title="Board <b>banner</b>")
        stored(conn, p, u, harbour(), "AVATAR", state="POSSIBLE", title="Nobody judged this")
        stored(conn, p, u, harbour(), None, title="A plain screenshot")
    v = submit(u, p)
    pdf = fetch(u, order(u, v))
    said = text(pdf)
    at = [said.index(w) for w in ("Identity: handles", "Branding", "Crew logo", "Used 3 May 2026", "Board <b>banner</b>", "Activity timeline", "Evidence register")]
    assert at == sorted(at) and "Nobody judged this" not in said and "plain screenshot" not in said
    shown = pictures_in(pdf)
    assert smoothed(pdf) == 0
    assert len(shown) == 2 and min(far(i, lantern()) for i in shown) < 6 and min(far(i, board()) for i in shown) < 6
    assert pictures_in(fetch(u, order(u, v, "ONE_PAGE"))) == []
    bundle = fetch(u, order(u, v, "STIX")).decode()
    assert "Crew logo" not in bundle and "image" not in bundle and json.loads(bundle)["type"] == "bundle"
    with zipfile.ZipFile(io.BytesIO(fetch(u, order(u, v, "EVIDENCE_PACK")))) as z:
        (entry,) = [e for e in json.loads(z.read("manifest.json"))["exhibits"] if e["item_id"] == str(logo["id"])]
        assert Image.open(io.BytesIO(z.read(entry["file"]))).size == (480, 480) and f"{entry['exhibit']} Crew logo" in said

    # Another copy in its place is not the picture that was approved.
    with tx() as conn:
        new = stored(conn, p, u, harbour(), None, title="other")
        conn.execute("UPDATE item SET display_blob_id = %s WHERE id = %s", (new["display_blob_id"], logo["id"]))
    r = Browser(u).post(f"/versions/{v['id']}/reports", json={"type": "ACTOR", "include": []})
    assert "Crew logo" in error(r, 409, "conflict")["message"]


def test_ruling_out_a_printed_picture_supersedes_the_report(tx):
    with tx() as conn:
        u = make.user(conn)
        p, _ = ready(conn, u)
        logo = stored(conn, p, u, lantern(), "LOGO")
    v = submit(u, p)
    r = order(u, v)
    judge(Browser(u), logo, "RULED_OUT")
    (row,) = [x for x in Browser(u).get(f"/reports?profile_id={p['id']}").json()["rows"] if x["id"] == r["id"]]
    assert row["superseded_at"]
    order(u, v, status=409)


def test_twelve_are_shown_and_the_rest_are_counted():
    rows = [{"id": str(n), "branding": "LOGO" if n == 14 else "AVATAR", "title": str(n), "shown": None, "occurred_at": None, "captured_at": None} for n in range(15)]
    got = reports._gallery({"branding": rows})
    assert [k for k, _ in got["kinds"]] == ["AVATAR", "LOGO"] and got["more"] == 3, "one kind does not push out another"
    assert [r["title"] for r in got["kinds"][0][1]] == [str(n) for n in range(11)]


def test_only_the_actor_report_prints_them_unasked_and_an_old_version_has_none(tx):
    with tx() as conn:
        u = make.user(conn)
        p, _ = ready(conn, u)
        stored(conn, p, u, lantern(), "LOGO", title="Crew logo")
    v = submit(u, p, purpose="ATTRIBUTION")
    with tx() as conn:
        content = value(conn, "SELECT content FROM profile_version WHERE id = %s", (v["id"],))
    assert [b["title"] for b in content["branding"]] == ["Crew logo"], "a custom report may ask for them"
    standard = reports.select(content, (), branding="ATTRIBUTION" in reports._BRANDED)
    assert standard["branding"] == [] and "Crew logo" not in str(standard["exhibits"])
    del content["branding"]
    assert reports.select(content, ())["branding"] == []


def test_the_fetcher_gives_only_the_pictures_it_was_handed():
    webp = png(lantern(), "WEBP")
    pdf = reports._pdf('<img src="picture:aa">', {"picture:aa": webp})
    assert len(pictures_in(pdf)) == 1
    for url in ("picture:ab", "picture:aa/../b", "PICTURE:aa", "http://127.0.0.1:1/x.png", "file:///etc/hostname", "data:image/png;base64,AAAA"):
        with pytest.raises(RuntimeError, match="tried to fetch"):
            reports._pdf(f'<img src="{url}">', {"picture:aa": webp})
    with pytest.raises(RuntimeError, match="tried to fetch"):
        reports._pdf('<img src="picture:aa">')


def test_a_copy_that_was_changed_in_storage_is_not_printed(tx, monkeypatch):
    with tx() as conn:
        u = make.user(conn)
        p, _ = ready(conn, u)
        logo = stored(conn, p, u, lantern(), "LOGO", title="Crew logo")
    v = submit(u, p)
    real = store.handle
    for bad in ("tampered", "not a picture"):
        def handle(blob, bad=bad):
            if blob["id"] != logo["display_blob_id"]:
                return real(blob)
            if bad == "tampered":
                raise crypto.Tampered("the hash does not match")
            return io.BytesIO(b"<svg xmlns='http://www.w3.org/2000/svg'/>")
        monkeypatch.setattr(store, "handle", handle)
        r = Browser(u).post(f"/versions/{v['id']}/reports", json={"type": "ACTOR", "include": []})
        assert "Crew logo" in error(r, 409, "conflict")["message"]


def test_the_avatar_is_set_as_before(tx, desk):  # noqa: F811
    b, u, p = desk
    card = sent(b, p, png(lantern()), "IMAGE", "a.png", branding="AVATAR")
    run_jobs()
    assert not b.get(f"/profiles/{p['id']}").json()["profile"]["avatar"], "calling a picture an avatar does not choose it"
    assert b.patch(f"/profiles/{p['id']}", json={"avatar_item_id": card["id"]}).status_code == 204
    assert b.get(f"/profiles/{p['id']}/avatar").status_code == 200
    with tx() as conn:
        assert str(profiles.avatar_item(conn, u, p["id"])) == card["id"] and one(conn, "SELECT dhash FROM item WHERE id = %s", (card["id"],))["dhash"]
