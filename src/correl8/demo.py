"""A small case in which every name, word and number is invented, made through the services as a person would make it.

It touches each phase: evidence, graded claims, a group map, a dump, analysis, versions, a review and reports. So it is
the demonstration and an end to end check at once. It locks files that cannot be deleted before their date, so it runs
only on a database with no profiles in it: use a throwaway deployment.
"""
from __future__ import annotations

import base64
import dataclasses
import datetime as dt
import io
import itertools
import json
import os
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from correl8 import (
    accounts,
    attribution,
    behaviour,
    claims,
    demo_art,
    events,
    forums,
    gates,
    groups,
    imports,
    items,
    jobs,
    ledger,
    partners,
    payments,
    profiles,
    reports,
    search,
    security,
    sharing,
    signing,
    store,
    style,
    upkeep,
    versions,
    workspace,
)
from correl8.db import all_rows, one, transaction, value
from correl8.errors import conflict
from correl8.jsonutil import canonical

_ACTOR, _MAKER, _GROUP = "vexmarrow", "quillfen", "Copper Lantern"
_JABBER, _MAIL = "vexmarrow@jabber.example.test", "vexmarrow@mail.example.test"
#: Addresses that add up, as the forms ask for, and that nobody holds: each comes from the hash of a made-up phrase.
_WALLET = "bc1q6k3ac2llejfx0dd4fk7lpjg7rszdefws62ja02"
_TRON = {_ACTOR: "TQYiCdC11f89qkNTGvePcdBbZPZ124JLMz", _MAKER: "TNCy3pJgNPhmzQ51xqZiWBTchtnbQ7DtUE", "exchange": "TVrBc1WiVu3kRVYuE3Ctp7ueGZ1F9GesLy"}
_TOX = "C0FFEE" * 10 + "D00D"
_PEOPLE = {_ACTOR: "user999999999999101", _MAKER: "user999999999999202", "drossel": "user999999999999303"}   # as the chat export names them

_POSTS = (
    f"Selling access to a freight firm in the lowlands. VPN login with a domain user, about four hundred hosts. Escrow only, no "
    f"direct deals. Price is negotiable. Contact {_JABBER}",
    f"New lot today: remote access to a dental supplier, two sites. I work through the forum guarantor and never in private. "
    f"Write to {_JABBER} and say which lot you mean.",
    "The buyer is lying about the last lot. Open an arbitration case and I will show the guarantor the logs. I do not send "
    "anything without escrow. I am here for the money and nothing else.")


def _posts_by_the_actor() -> str:
    """A thousand words and more of forum talk, so the typing signature has something to describe."""
    starts = ("Listen,", "For the record,", "As I said before,", "Honestly,", "Again,", "So,", "Look,", "To be clear,")
    middles = ("the guarantor holds the money until you have logged in", "I do not work with anyone who asks for a free sample",
               "every lot is checked twice before I post it here", "the price does not move because you are in a hurry",
               "my contact stays the same and I answer in the evening", "you get the domain user and the notes I made",
               "if the access dies in the first day we talk about it", "I sell to one buyer and then I close the thread")
    ends = ("and that is the whole of it.", "so read the thread first.", "and I will not repeat myself.", "as the rules here say.")
    return "\n".join(" ".join(x) for x in itertools.islice(itertools.product(starts, middles, ends), 0, None, 2))


def _chat() -> bytes:
    """A channel export in Telegram's shape."""
    said = [(_ACTOR, "the loader you sent works on the test box", None), (_MAKER, "good, the second build is smaller", 1),
            (_ACTOR, "send it over tonight then", 2), (_MAKER, "tonight, same price as before", 3),
            (_ACTOR, "fine, half now and half when it runs", 4), (_MAKER, "agreed, pay the usual wallet", 5),
            ("drossel", "who is handling the freight firm", None), (_ACTOR, "me, the listing is already up", 7),
            ("drossel", "tell me when a buyer writes", 8), (_MAKER, "do not mix the two jobs again", 2)]
    start = int(dt.datetime(2026, 10, 5, 19, 0, tzinfo=dt.UTC).timestamp())
    messages = [{"id": n, "type": "message", "date_unixtime": str(start + n * 240), "from": who, "from_id": _PEOPLE[who], "text": text,
                 **({"reply_to_message_id": reply} if reply else {})} for n, (who, text, reply) in enumerate(said, 1)]
    return json.dumps({"name": "lantern talk (invented)", "type": "private_group", "messages": messages}).encode()


def _screenshot() -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    picture = Image.new("RGB", (900, 260), "white")
    draw = ImageDraw.Draw(picture)
    font = ImageFont.load_default(size=30)
    for row, line in enumerate(("Lot 3: access to a freight firm", "Escrow only. No direct deals.", f"Contact {_JABBER}")):
        draw.text((30, 30 + row * 70), line, fill="black", font=font)
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


def _emblem(ink: str, paper: str, turns: int) -> bytes:
    """The kind of picture a forum account has."""
    from PIL import Image, ImageDraw
    picture = Image.new("RGB", (480, 480), paper)
    draw = ImageDraw.Draw(picture)
    for ring in range(4):
        box = (60 + ring * 45, 60 + ring * 45, 420 - ring * 45, 420 - ring * 45)
        draw.arc(box, turns + ring * 70, turns + ring * 70 + 250, fill=ink, width=22)
    draw.ellipse((222, 222, 258, 258), fill=ink)
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


def _dump() -> bytes:
    rows = ["uid;email;jabber;registered;note", f"1041;{_MAIL};{_JABBER};2025-03-02;paid seller",
            "1042;first.bystander@mail.example.test;;2025-04-11;", "1043;second.bystander@mail.example.test;;2025-05-29;",
            f"1044;{_MAKER}@mail.example.test;{_MAKER}@jabber.example.test;2025-06-07;"]
    return ("\n".join(rows) + "\n").encode()


@contextmanager
def _file(data: bytes):
    received = store.receive(io.BytesIO(data))
    try:
        yield received
    finally:
        os.unlink(received.path)


def _do(service, *args, **kwargs):
    """One action, one transaction, as one request would be."""
    with transaction() as conn:
        return service(conn, *args, **kwargs)


def _read_through(item_ids: list, seconds: int = 180) -> None:
    """Work through the queue here, or wait for a worker that got there first."""
    until = time.monotonic() + seconds
    while True:
        jobs.run_all()
        rows = _do(all_rows, "SELECT title, processing, derived FROM item WHERE id = ANY(%s)", (item_ids,))
        if not any(r["processing"] == "PENDING" for r in rows):
            break
        if time.monotonic() > until:
            raise conflict("The evidence was not read in time. Check that the worker and the parser are running.")
        time.sleep(1)
    failed = [f"{r['title']}: {r['derived'].get('note', '')}" for r in rows if r["processing"] == "FAILED"]
    if failed:
        raise conflict("Some of the demonstration files could not be read.", failed)


def _person(email: str, name: str, role: str) -> tuple[accounts.User, dict]:
    made = _do(accounts.create, ledger.SYSTEM, email=email, name=name, role=role, clearance="RED", sections=list(accounts.SECTIONS))
    user = accounts.User(made["id"], name, email, role, "RED", frozenset(accounts.SECTIONS), None, dt.datetime.now(dt.UTC))
    return user, {"email": email, "role": role, "password": made["password"], "otpauth": made["otpauth"]}


def _people() -> tuple[accounts.User, accounts.User, accounts.User, list[dict]]:
    admin, first = _person("demo.admin@example.test", "Alex Marsh", "ADMIN")
    analyst, second = _person("demo.analyst@example.test", "Robin Vale", "ANALYST")
    reviewer, third = _person("demo.reviewer@example.test", "Sam Okoro", "REVIEWER")
    for key, words in (("PROHIBITED_CONTENT_POLICY", "Demonstration only. Nothing real is stored here."),
                       ("RESPONSIBLE_PERSON", "Alex Marsh, who exists only in this demonstration."),
                       ("LAWFUL_BASIS", "Invented data about invented people.")):
        _do(upkeep.declare, admin, key, words)
    return admin, analyst, reviewer, [first, second, third]


def _profiles(analyst) -> dict:
    def profile(name, about, aliases, ids, roles, kind="INDIVIDUAL", force=False):
        return _do(profiles.create, analyst, kind=kind, display_name=name, subject_basis=about, aliases=aliases, roles=roles,
                   languages=["en"], tags=["demonstration"], force=force, identifiers=[{"type": t, "value": v} for t, v in ids])["id"]

    return {
        "group": profile(_GROUP, "An invented ransomware crew, here to show how Correl8 works.", ["lantern"], [], ["ransomware"], "GROUP"),
        "actor": profile(_ACTOR, "An invented seller of network access, here to show how Correl8 works.", ["vxm", "marrow_v"],
                         [("JABBER", _JABBER), ("TOX_PK", _TOX), ("TELEGRAM_ID", "u:999999999999101"), ("BTC_ADDR", _WALLET), ("EMAIL", _MAIL)],
                         ["initial access broker"]),
        # The shared wallet raises the shared-identifier alert, and would have stopped a second profile being made by mistake.
        "maker": profile(_MAKER, "An invented developer of loaders, here to show how Correl8 works.", ["qfen"],
                         [("JABBER", f"{_MAKER}@jabber.example.test"), ("BTC_ADDR", _WALLET)], ["developer"], force=True),
        "rival": profile("Tin Harbour", "An invented rival crew, here to show how Correl8 works.", ["tinh"], [], ["ransomware"], "GROUP"),
        "money": profile("saltwick", "An invented money mover, here to show how Correl8 works.", ["s4ltwick"],
                         [("JABBER", "saltwick@jabber.example.test")], ["money mover"]),
        "accuser": profile("тихий_порт", "An invented buyer of access, here to show how Correl8 works.", ["quiet_port"],
                           [("TELEGRAM_USER", "@quiet__port")], ["buyer"]),
        "old": profile("mirefoot", "An invented negotiator who stopped posting, here to show how Correl8 works.", ["mf_talks"],
                       [("TOX_PK", "DECADE" * 10 + "F00D")], ["negotiator"])}


def _describe(analyst, p: dict) -> None:
    for key, changes in {
            "actor": {"summary": "Sells access to company networks on two forums, always through a guarantor. Takes jobs for Copper Lantern since "
                                 "October and buys loaders from quillfen.",
                      "first_seen": dt.date(2025, 3, 2), "last_seen": dt.date(2026, 10, 25)},
            "maker": {"summary": "Writes and sells loaders. Shares a payment address with vexmarrow.",
                      "first_seen": dt.date(2025, 6, 7), "last_seen": dt.date(2026, 10, 5)},
            "group": {"summary": "Small crew with a developer, a negotiator and hired sellers of access.",
                      "first_seen": dt.date(2025, 11, 20), "last_seen": dt.date(2026, 10, 5)},
            "rival": {"first_seen": dt.date(2024, 8, 1), "last_seen": dt.date(2026, 7, 30)},
            "money": {"last_seen": dt.date(2026, 9, 2)}, "accuser": {"languages": ["ru", "en"], "last_seen": dt.date(2026, 10, 20)},
            "old": {"status": "DORMANT", "last_seen": dt.date(2025, 12, 11)}}.items():
        _do(profiles.change, analyst, p[key], changes)


def _evidence(analyst, p: dict) -> dict:
    who = p["actor"]
    made = {}
    for key, title, body, month, day in (("sale", "Access sale, forum thread", _POSTS[0], 9, 14),
                                         ("second", "Second listing, another forum", _POSTS[1], 10, 3),
                                         ("dispute", "Answer to a scam accusation", _POSTS[2], 10, 20),
                                         ("posts", "Collected forum posts", _posts_by_the_actor(), 10, 25)):
        made[key] = _do(items.add_text, analyst, who, title=title, body=body, written_by_subject=True,
                        occurred_at=dt.datetime(2026, month, day, 12, 0, tzinfo=dt.UTC))["id"]
    _do(items.add_text, analyst, who, title="Unchecked paste, possibly the same seller",
        body="Someone calling themselves vxm offers access somewhere else. Not looked into yet.")
    made["link"] = _do(items.add_link, analyst, who, url="http://forum.example.test/threads/access-for-sale",
                       title="Thread page of the first listing", note="Address of the sale thread.")["id"]
    for key, data, kind, media, name, title, footing in (
            ("picture", _screenshot(), "IMAGE", "image/png", "listing.png", "Screenshot of the listing", None),
            ("chat", _chat(), "CHAT", "application/json", "lantern-talk.json", "Channel export", "OPEN_GROUP"),
            ("avatar", _emblem("#E8ECEF", "#1B2947", 20), "IMAGE", "image/png", "avatar.png", "Forum avatar", None),
            ("dump", _dump(), "DUMP", "text/csv", "forum-members.csv", "Forum member list", "LEAKED")):
        with _file(data) as received:
            made[key] = _do(items.add_file, analyst, who, received, kind=kind, media_type=media, filename=name, title=title,
                            provenance_class=footing, **({"branding": "AVATAR"} if key == "avatar" else {}))["id"]
    _read_through(list(made.values()))

    for key, relevance, reason in (("second", "HIGH", "Same jabber address and the same way of selling."),
                                   ("dispute", "HIGH", "Posted by the account that made the listings."),
                                   ("posts", "HIGH", "Posts of the forum account that made the listings."),
                                   ("link", "MODERATE", "The thread the first listing was captured from."),
                                   ("avatar", "HIGH", "Used by the forum account that made the listings."),
                                   ("chat", "MODERATE", "The speaker uses the same handle and talks about the listing.")):
        _do(items.set_state, analyst, made[key], "LINKED", reason=reason, relevance=relevance)
    for key, reason in (("sale", "Carries the actor's jabber address."), ("picture", "The listing itself, with the contact address.")):
        _do(items.seal, analyst, made[key], relevance="HIGH", reason=reason)
    _do(profiles.change, analyst, who, {"avatar_item_id": made["avatar"]})
    made["match"] = _do(value, "SELECT id FROM item WHERE parent_id = %s AND kind = 'DUMP_MATCH' ORDER BY title LIMIT 1",
                        (made["dump"],))
    if made["match"] is None:
        raise conflict("The dump gave no matching rows, which it should have. Look at the parser's log.")
    _do(items.set_state, analyst, made["match"], "LINKED", reason="The row holds the actor's address and jabber.", relevance="MODERATE")
    for name, profile_id in ((_ACTOR, p["actor"]), (_MAKER, p["maker"])):
        _do(items.set_speaker, analyst, made["chat"], key=_PEOPLE[name], profile_id=profile_id, incidental=False)
    return made


def _grade(analyst, claim_id, confidence: str, basis: str, why: str) -> None:
    _do(claims.grade, analyst, claim_id, confidence=confidence, reliability="B", credibility="2", basis=basis, rationale=why)


def _claim(analyst, profile_id, section: str, label: str, says: str, support: list, stance: str, grade: tuple, key: bool = False,
           techniques=()) -> None:
    claim = _do(claims.create, analyst, profile_id, section=section, label=label, value_=says, items=support, stance=stance,
                key_judgement=key, techniques=techniques)
    _grade(analyst, claim["id"], *grade)


def _analysis(analyst, p: dict, e: dict) -> None:
    who = p["actor"]
    _claim(analyst, who, "OVERVIEW", "Role", "Sells access to company networks", [e["sale"], e["second"], e["link"]], "OBSERVED",
           ("HIGH", "DIRECT_OBSERVATION", "Two separate listings and the sealed thread say so."), key=True)
    _claim(analyst, who, "ACTIVITY", "Sells through", "A forum guarantor, and refuses private deals", [e["second"], e["dispute"]],
           "OBSERVED", ("MODERATE", "DIRECT_OBSERVATION", "Seen in two posts, neither of them sealed."))
    _claim(analyst, who, "CAPABILITY", "Reach", "Says they hold domain access inside a freight firm", [e["sale"]], "STATED",
           ("LOW", "SELF_CLAIM", "Only the seller's own advertisement says it."), techniques=["T1078.002", "T1133"])

    excerpts = [{"item_id": str(e[key]), "quote": quote, "said_at": dt.datetime(2026, month, day, tzinfo=dt.UTC)}
                for key, quote, month, day in (("sale", "Escrow only, no direct deals", 9, 14),
                                               ("second", "I work through the forum guarantor and never in private", 10, 3),
                                               ("dispute", "I do not send anything without escrow", 10, 20))]
    indicator = _do(behaviour.add_indicator, analyst, who, dimension="TRUST", mode="OBSERVED", excerpts=excerpts,
                    statement="Insists on escrow and a guarantor for every sale.",
                    counter_evidence="No private deal has been seen, but only public forums were read.")
    _grade(analyst, indicator["claim"]["id"], "MODERATE", "DIRECT_OBSERVATION", "The same rule in three posts over five weeks.")
    motive = _do(behaviour.add_motivation, analyst, who, value="personal-gain", rank="PRIMARY", stance="STATED",
                 quote="I am here for the money", item_ids=[e["dispute"]])
    _grade(analyst, motive["claim"]["id"], "LOW", "SELF_CLAIM", "Their own words, once.")
    _do(style.fingerprint, analyst, who)

    together = _do(attribution.add, analyst, who, f"{_ACTOR} and {_MAKER} are two people who trade with each other.")["id"]
    one_person = _do(attribution.add, analyst, who, f"{_ACTOR} and {_MAKER} are one person using two accounts.")["id"]
    for hypothesis, item, stance in ((together, "chat", "CONSISTENT"), (together, "match", "CONSISTENT"),
                                     (one_person, "chat", "INCONSISTENT"), (one_person, "match", "CONSISTENT")):
        _do(attribution.weigh, analyst, hypothesis, e[item], stance)
    for item in ("sale", "second", "dispute", "posts", "link", "picture", "avatar"):
        for hypothesis in (together, one_person):
            _do(attribution.weigh, analyst, hypothesis, e[item], "NOT_APPLICABLE")
    _do(attribution.change, analyst, together, status="LEADING")
    _do(attribution.change, analyst, one_person, status="REJECTED", reason="They answer each other within minutes and haggle over a price.")
    _claim(analyst, who, "ATTRIBUTION", f"Relation to {_MAKER}", "A separate person who shares a payment address",
           [e["chat"], e["match"]], "INFERRED",
           ("MODERATE", "ANALYST_INFERENCE", "The chat shows two people trading. The wallet alone would not."))


def _group_map(analyst, p: dict, e: dict) -> None:
    who = p["actor"]
    tie = _do(groups.add, analyst, who, type="AFFILIATE_OF", direction="OUT", other_id=p["group"], role="affiliate",
              valid_from=dt.date(2026, 10, 1), item_ids=[e["chat"]])
    _grade(analyst, tie["claim"]["id"], "MODERATE", "ANALYST_INFERENCE", "Takes jobs discussed in the group's channel.")

    # A pasted roster on the group's page: names already profiled are matched, the rest get a profile.
    roster = f"name,role,jabber\n{_MAKER},developer,{_MAKER}@jabber.example.test\ndrossel,negotiator,drossel@jabber.example.test\n"
    batch = _do(imports.start, analyst, p["group"], source="ROSTER", text=roster)
    _do(imports.decide, analyst, batch["id"], [{"id": x["id"], "decision": "MATCH" if x["match"] else "NEW"} for x in batch["parties"]],
        [{"id": t["id"], "decision": "ACCEPT"} for t in batch["ties"]])
    _do(imports.apply, analyst, batch["id"])

    # Who answered whom in the chat: a suggestion, which the page draws dashed until somebody accepts it.
    batch = _do(imports.start, analyst, who, source="CHAT", item_id=e["chat"])
    _do(imports.decide, analyst, batch["id"],
        [{"id": x["id"], "decision": "MATCH" if x["match"] else "NAME_ONLY"} for x in batch["parties"]],
        [{"id": t["id"], "decision": "ACCEPT" if _ACTOR in (t["source_name"], t["target_name"]) else "IGNORE"} for t in batch["ties"]])
    _do(imports.apply, analyst, batch["id"])


def _branding(analyst, p: dict) -> None:
    """How each of them presents itself. Tin Harbour's mark is Copper Lantern's in other colours, which the page points out."""
    made = []
    for key, name, title, kind, data, when in (
            ("group", "lantern-mark.png", "Lantern mark", "LOGO", demo_art.crew_logo(demo_art.COPPER), dt.date(2025, 11, 20)),
            ("group", "lantern-header.png", "Board header", "BANNER", demo_art.crew_banner(), dt.date(2026, 2, 3)),
            ("group", "lantern-thread.png", "Recruitment thread", "THREAD", demo_art.crew_thread(), dt.date(2026, 10, 1)),
            ("actor", "marrow-header.png", "Shop header", "BANNER", demo_art.seller_banner(), dt.date(2026, 9, 14)),
            ("actor", "marrow-lots.png", "October advertisement", "ADVERT", demo_art.seller_advert(), dt.date(2026, 10, 3)),
            ("rival", "harbour-mark.png", "Harbour mark", "LOGO", demo_art.crew_logo(demo_art.TIN), dt.date(2024, 8, 1))):
        with _file(data) as received:
            made.append((p[key], _do(items.add_file, analyst, p[key], received, kind="IMAGE", media_type="image/png", filename=name, title=title,
                                     branding=kind, occurred_at=dt.datetime.combine(when, dt.time(12), dt.UTC))["id"], kind))
    _read_through([item for _, item, _ in made])
    for profile_id, item, kind in made:
        _do(items.set_state, analyst, item, "LINKED", relevance="HIGH", reason="Taken from their own thread.")
        if kind == "LOGO":
            _do(profiles.change, analyst, profile_id, {"avatar_item_id": item})


def _neighbours(analyst, p: dict, e: dict) -> None:
    """The people and crews round the actor, so that lists and charts have something in them."""
    accused = _do(groups.add, analyst, p["actor"], type="ACCUSED_SCAM", direction="IN", other_id=p["accuser"], item_ids=[e["dispute"]])
    _grade(analyst, accused["claim"]["id"], "MODERATE", "DIRECT_OBSERVATION", "The actor answers the accusation in the thread.")
    _do(groups.add, analyst, p["group"], type="RIVAL_OF", direction="BOTH", other_id=p["rival"])
    _do(groups.add, analyst, p["money"], type="LAUNDERED_FOR", direction="OUT", other_id=p["group"], role="cash out")
    _do(groups.add, analyst, p["old"], type="MEMBER_OF", direction="OUT", other_id=p["rival"], role="negotiator",
        valid_from=dt.date(2024, 8, 1), valid_to=dt.date(2025, 12, 11))
    for key, title, body in (("money", "Exchange thread", "saltwick offers to change coins for the lantern people at nine percent."),
                             ("accuser", "Жалоба на продавца", "Продавец взял деньги и не дал доступ. Гарант молчит уже два дня."),
                             ("old", "Last post before the silence", "mirefoot says goodbye to the board and asks for the account to be closed.")):
        _do(items.add_text, analyst, p[key], title=title, body=body)


def _money(analyst, p: dict, e: dict) -> None:
    """The first half of what the chat agrees on, and where it went next: an address that is an exchange's and not quillfen's."""
    for name, key in ((_ACTOR, "actor"), (_MAKER, "maker")):
        _do(profiles.add_account, analyst, p[key], type="TRON_ADDR", value=_TRON[name], held_by="ACTOR")
    _do(payments.add, analyst, p["actor"], sender={"value": _TRON[_ACTOR]}, receiver={"value": _TRON[_MAKER]}, asset="USDT", chain="Tron", amount="600",
        txid="fcfa78dec00b1b1c79023683a826627ae4367c342d9a687aa8f4bf6b00674a2c", note="Half now, as they agreed in the chat.",
        paid_at=dt.datetime(2026, 10, 5, 21, 14, tzinfo=dt.UTC), item_ids=[e["chat"]])
    _do(payments.add, analyst, p["maker"], sender={"value": _TRON[_MAKER]}, asset="USDT", chain="Tron", amount="590.5",
        receiver={"value": _TRON["exchange"], "held_by": "EXCHANGE", "holder": "Example Exchange"},
        txid="28f0c25001cc699b201e18f10a3938eec0ba1b8faf67253202420aafe91c6b16", paid_at=dt.datetime(2026, 10, 6, 8, 2, tzinfo=dt.UTC),
        text=f"{_MAKER} writes that the money is at the usual Example Exchange deposit address, {_TRON['exchange']}, and asks who can cash it.",
        relevance="MODERATE", reason="Posted under the same handle a day after the chat.")


def _forums(analyst, p: dict, e: dict) -> None:
    """The forum gave the actor another user ID in the autumn. Two captures show it, and a signed message says that it is the same one."""
    a = _do(forums.add, analyst, p["actor"], forum="Example Forum", uid="48213", handle=_ACTOR, url="http://forum.example.test/members/48213",
            seen_at=dt.datetime(2026, 9, 14, tzinfo=dt.UTC), joined_on=dt.date(2024, 2, 11), posts=318, rank="Seller", status="ACTIVE", item_id=e["sale"])
    a = _do(forums.see, analyst, a["id"], uid="90177", handle=_ACTOR, url="http://forum.example.test/members/90177",
            seen_at=dt.datetime(2026, 10, 20, tzinfo=dt.UTC), joined_on=dt.date(2024, 2, 11), posts=21, rank="Seller", status="ACTIVE", item_id=e["dispute"])
    [c] = a["changes"]
    _do(forums.link, analyst, a["id"], before=c["before"], after=c["after"], basis=["SIGNED_KEY", "JOINED"], confidence="MODERATE", item_id=e["dispute"],
        reason="A message under the new ID is signed with the key used in September.")
    _do(forums.remark, analyst, a["id"], "An administrator offered in public to change user IDs for a fee.")


def _around_it(analyst, reviewer, p: dict, e: dict) -> None:
    who = p["actor"]
    sale = _do(events.create, analyst, title="Access to a freight firm offered for sale", kind="SALE", starts_on=dt.date(2026, 9, 14),
               summary="First listing seen.", participants=[{"profile_id": who, "part": "seller"}], item_ids=[e["sale"]])
    _do(events.grade, analyst, sale["id"], confidence="MODERATE", reliability="B", credibility="2",
        rationale="The thread was captured and sealed the same day.")
    _do(events.create, analyst, title="A buyer accuses the seller of cheating", kind="DISPUTE", starts_on=dt.date(2026, 10, 20),
        participants=[{"profile_id": who, "part": "accused"}, {"name": "an unnamed buyer", "part": "accuser"}], item_ids=[e["dispute"]])
    _do(events.create, analyst, title="Copper Lantern opens a second channel", kind="RECRUITMENT", starts_on=dt.date(2026, 10, 1),
        precision="MONTH", participants=[{"profile_id": p["group"], "part": "recruiter"}], item_ids=[])
    _do(events.create, analyst, title="Tin Harbour's page is taken down", kind="TAKEDOWN", starts_on=dt.date(2026, 7, 30),
        participants=[{"profile_id": p["rival"], "part": "target"}], item_ids=[])
    _do(workspace.add_task, analyst, who, title="Ask for the second forum's member list", assignee_id=analyst.id,
        due=dt.date.today() + dt.timedelta(days=5))
    _do(workspace.add_note, analyst, who, "Watch the second forum for a third listing.")
    _do(workspace.add_task, analyst, who, title="Check the unverified paste", assignee_id=reviewer.id,
        due=dt.date.today() + dt.timedelta(days=14))
    _do(workspace.save_view, analyst, name="Access brokers", kind="INDIVIDUAL", params={"role": "initial access broker"}, shared=True)


def _reports(analyst, reviewer, who) -> list[str]:
    _do(profiles.mark_reviewed, analyst, who)
    made: list[str] = []

    def submit(purpose):
        with gates.remembering(analyst) as conn:
            return versions.submit(conn, analyst, who, purpose=purpose)

    def build(version, types):
        for type_ in types:
            with gates.remembering(analyst) as conn:
                made.append(reports.make(conn, analyst, version["id"], type_=type_)["filename"])

    build(submit("ACTOR"), ("ONE_PAGE", "ACTOR", "STIX", "EVIDENCE_PACK"))
    attributed = submit("ATTRIBUTION")
    _do(versions.review, reviewer, attributed["id"], decision="APPROVED", note="Both explanations were weighed fairly.")
    build(attributed, ("ATTRIBUTION",))
    return made


def _partner(boss, name: str, most: str) -> tuple[dict, Ed25519PrivateKey]:
    """An invented firm that is connected. It is a row and no server: it has no address, so nobody is ever called."""
    key, token = Ed25519PrivateKey.generate(), security.new_token()
    sealed, kek_id = partners._wrap(token, partners.new_secret()[0])
    with transaction() as conn:
        row = one(conn, """INSERT INTO partner (name, their_name, state, we_invited, most, public_key, token_hash, sealed, kek_id, created_by, confirmed_by, confirmed_at, last_ok_at)
                           VALUES (%s, %s, 'ACTIVE', true, %s, %s, %s, %s, %s, %s, %s, now(), now()) RETURNING *""",
                  (name, name, most, key.public_key().public_bytes_raw(), security.token_hash(token), sealed, kek_id, boss.id, boss.id))
        ledger.record(conn, boss, "PARTNER_CONFIRMED", "partner", row["id"], name=name, fingerprint=partners.fingerprint(row))
    return row, key


def _hears(firm: dict, key: Ed25519PrivateKey, thread: str, entries: list[dict], *, got: dict | None = None, **said) -> None:
    """What that firm would send, signed with its key and taken in the way every partner's words are."""
    with transaction() as conn:
        ours, theirs = signing.current(conn).fingerprint, signing.fingerprint(bytes(firm["public_key"]))
        body = canonical({"v": 1, "thread": thread, "number": 1, "at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), "from": theirs, "to": ours, "label": "AMBER",
                          "entries": [{"label": "AMBER", "origin": [theirs]} | e for e in entries]} | said)
        state = {"body": base64.b64encode(body).decode(), "signature": key.sign(sharing._SIGNED + body).hex(), "key": bytes(firm["public_key"]).hex()}
        with partners.guarded(conn):
            told = sharing.absorb(conn, firm, {"states": [state], "got": got or {}})
    if told["problems"]:
        raise conflict("The demonstration of sharing did not work.", told["problems"])


def _firms(boss, analyst, p: dict) -> None:
    """Two invented firms that share with this one: one that sees the actor another way, and one with a crew that looks like ours."""
    boss = dataclasses.replace(boss, master=True)
    _do(partners.set_name, boss, "Larch Analysis")
    _do(partners.allow, boss, True)
    (birch, birch_key), (cedar, cedar_key) = _partner(boss, "Birch Research", "AMBER"), _partner(boss, "Cedar Team", "GREEN")
    _do(partners.choose, boss, birch["id"], [{"profile_id": p["actor"]}], "Birch Research")
    _do(partners.choose, boss, cedar["id"], [{"profile_id": p["group"], "members": True}], "Cedar Team")
    with transaction() as conn:
        page = sharing.for_profile(conn, analyst, p["actor"])
        keys = [r["key"] for r in page["rows"] if r["ours"] and r["ours"]["label"] == "AMBER" and r["type"] in ("alias", "id", "role", "claim")]
        thread = str(sharing.start(conn, analyst, p["actor"], birch["id"], keys))
    _do(sharing.say, analyst, thread, {"verdict": "ADEQUATE", "verdict_reason": "Three sources of our own."})
    _do(sharing.release, analyst, thread, _do(sharing.preview, analyst, thread)["mark"])
    role = next(r for r in page["rows"] if r["type"] == "claim" and r["key"] in keys)
    alias = {"type": "alias", "value": _ACTOR}
    _hears(birch, birch_key, thread, [
        alias, {"type": "alias", "value": "marrow__trade"}, {"type": "id", "kind": "JABBER", "value": _JABBER}, {"type": "id", "kind": "EMAIL", "value": "marrow__trade@mail.example.test"},
        {"type": "claim", "section": role["ours"]["section"], "about": role["ours"]["about"], "value": "Sells for somebody else, and never under this name alone", "confidence": "MODERATE", "sources": 2},
        {"type": "claim", "section": "ACTIVITY", "about": "Last seen", "value": "Left the forum in May after a dispute", "confidence": "LOW", "sources": 1}],
        title="", kind="INDIVIDUAL", got={thread: 1}, answers=[{"key": role["key"], "decision": "DENIED", "reason": "We saw another person answer under this name."}],
        verdict={"value": "NOT_ADEQUATE", "reason": "Two people use this name. Your profile reads as one."})
    _do(sharing.say, analyst, thread, {"note": "Which posts do you mean? We will look at them again."})       # not sent yet
    other = str(uuid.uuid4())
    _hears(cedar, cedar_key, other, [
        alias, {"type": "id", "kind": "JABBER", "value": _JABBER},
        {"type": "claim", "section": role["ours"]["section"], "about": role["ours"]["about"], "value": role["ours"]["value"], "confidence": "LOW", "sources": 1},
        {"type": "language", "value": "pl"}], title=_ACTOR, kind="INDIVIDUAL")
    _do(sharing.place, analyst, other, p["actor"])
    _hears(cedar, cedar_key, str(uuid.uuid4()), [
        {"type": "alias", "value": "lantern"}, {"type": "alias", "value": "Lantern__Desk"}, {"type": "role", "value": "ransomware"},
        {"type": "claim", "section": "OVERVIEW", "about": "How they work", "value": "Buys access, and locks within a week", "confidence": "LOW", "sources": 1}],
        title="Lantern__Desk", kind="GROUP", note="We would like to know what you call them.")


def _read_back(analyst, p: dict) -> None:
    """The ways a person would look at it."""
    who = p["actor"]
    _do(profiles.page, analyst, who)
    _do(profiles.timeline, analyst, who)
    _do(groups.network, analyst, who, 2)
    _do(workspace.compare, analyst, who, p["maker"])
    _do(workspace.home, analyst)
    _do(profiles.export, analyst, who, "identifiers")
    found = _do(search.everything, analyst, _JABBER)
    pasted = _do(search.identifiers, analyst, f"Seen today: {_JABBER} paying {_WALLET}")
    if not found["profiles"] or not any(h["profiles"] for h in pasted):
        raise conflict("The actor could not be found by an identifier, which it should be.")


def run(say: Callable[[str], None] = print, sharing_too: bool = False) -> dict:
    if _do(value, "SELECT 1 FROM profile LIMIT 1"):
        raise conflict("The demo runs only on a database with no profiles in it, so that invented material is never mixed with real.")
    say("Making an invented case. Sealed items and reports stay locked for the periods in the rules file.")
    admin, analyst, reviewer, sign_ins = _people()
    p = _profiles(analyst)
    _describe(analyst, p)
    e = _evidence(analyst, p)
    _branding(analyst, p)
    say("Evidence taken in, read and judged.")
    _analysis(analyst, p, e)
    _group_map(analyst, p, e)
    _neighbours(analyst, p, e)
    _money(analyst, p, e)
    _forums(analyst, p, e)
    _around_it(analyst, reviewer, p, e)
    say("Claims, analysis, group map and events recorded.")
    files = _reports(analyst, reviewer, p["actor"])
    if sharing_too:                 # sharing is off until somebody asks for it, also here
        _firms(admin, analyst, p)
    _read_back(analyst, p)
    _do(ledger.anchor)
    with transaction() as conn:
        verdict = ledger.verify(conn)
        ledger.record(conn, ledger.SYSTEM, "LEDGER_VERIFIED", intact=verdict.intact, rows=verdict.rows, anchors=verdict.anchors,
                      problems=len(verdict.problems))
    if not verdict.intact:
        raise conflict("The ledger did not check out after the demonstration.", verdict.problems)
    say(f"Reports made: {', '.join(files)}.\nThe ledger is intact: {verdict.rows} rows.\n\nSign in with these, shown once:")
    for s in sign_ins:
        say(f"  {s['role']:<9} {s['email']}  {s['password']}\n            {s['otpauth']}")
    return {"profiles": p, "items": e, "reports": files, "sign_ins": sign_ins}
