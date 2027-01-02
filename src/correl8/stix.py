"""A version as a STIX 2.1 bundle, shaped so that OpenCTI reads it as it was meant.

Two traps drive the details. OpenCTI takes an actor's identity from its lower-cased name and type alone, so two people
called "admin" become one record: a common or shared name is sent with one of its identifiers. And it files an actor
without `x_opencti_type` as a group. RED and AMBER+STRICT never leave, nor does a real identity, a behaviour profile or
a possible. Every object carries Correl8 as its origin, and ids follow from ours, so a second export updates the first.

What can be matched on a network or a disk also leaves as an indicator with a pattern. An identifier that belongs to somebody
else says so, and is tied to the actor as something used and not as theirs. STIX has no object for a transaction id or an
invoice: a payment carries its transaction id as a reference, and one that stands alone is counted in the report.
"""
from __future__ import annotations

import datetime as dt
import json
import uuid

from correl8 import indicators, ownership, payments
from correl8.accounts import TLP
from correl8.identifiers import COMMON_HANDLES, HASHES, handle
from correl8.jsonutil import plain
from correl8.vocab import LABELS

TOP = "AMBER"
CONFIDENCE = {"LOW": 15, "MODERATE": 50, "HIGH": 85}
_OURS = uuid.UUID("5d0f7c1e-3a52-4f0c-9a6e-0c8f2b7d9e41")
#: The namespace STIX 2.1 gives for the ids of observables (section 2.9).
_OBSERVED = uuid.UUID("00abedb4-aa42-466c-9c01-fed23315a9b7")
#: The TLP markings STIX 2.1 itself defines, which every consumer knows.
_TLP = {"CLEAR": ("613f2e26-407d-48c7-9eca-b8e91df99dc9", "white"), "GREEN": ("34098fce-860f-48ae-8e50-ebd3cc5e41da", "green"),
        "AMBER": ("f88d31f6-486f-44da-b317-01333bde0b82", "amber")}
_NETWORK = {"IPV4": "ipv4-addr", "IPV6": "ipv6-addr", "DOMAIN": "domain-name", "ONION": "domain-name", "EMAIL": "email-addr",
            "URL": "url", "SOCIAL_URL": "url"}
_ACCOUNT = {"TELEGRAM_ID": "telegram", "TELEGRAM_USER": "telegram", "DISCORD_ID": "discord", "SKYPE_ID": "skype", "JABBER": "jabber",
            "TOX_PK": "tox", "MATRIX_MXID": "matrix", "SIGNAL_ACI": "signal", "THREEMA_ID": "threema", "WIRE_HANDLE": "wire"}
#: Neither an account nor anything else STIX knows.
_NO_OBJECT = {"TXID", "LN_INVOICE"}
_LOGINS = {"TELEGRAM_USER", "JABBER", "MATRIX_MXID", "SKYPE_ID", "WIRE_HANDLE"}


def _id(kind: str, *parts) -> str:
    return f"{kind}--{uuid.uuid5(_OURS, '/'.join([kind, *map(str, parts)]))}"


def _canonical(v) -> str:
    return json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _time(v: str) -> str:
    """Milliseconds, which is all STIX promises to keep."""
    t = dt.datetime.fromisoformat(v)
    t = t if t.tzinfo else t.replace(tzinfo=dt.UTC)
    return t.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def _clean(text: str) -> str:
    from correl8.reports import visible
    return visible(text).strip()


def refusals(content: dict) -> list[str]:
    """Why this version may not leave as STIX. Empty when it may."""
    out = []
    p = content["profile"]
    if TLP.index(p["classification"]) > TLP.index(TOP):
        out.append(f"The profile is {LABELS['tlp'][p['classification']]}. Nothing above {LABELS['tlp'][TOP]} is ever exported as STIX.")
    out += [f"{g['label']}: {g['detail']}" for g in content["stix_gates"] if not g["ok"]]
    if not out and actor_name(content) is None:
        out.append(f"“{_clean(p['display_name'])}” is too common a name to send on its own. Add an account or identifier that sets it apart.")
    return out


def actor_name(content: dict) -> str | None:
    """A name that will not merge with somebody else's. None when there is nothing to set a common one apart."""
    p = content["profile"]
    name = _clean(p["display_name"])
    if handle(name) not in COMMON_HANDLES and not p["name_shared"]:
        return name
    theirs = [a for a in content["accounts"] if a.get("held_by", ownership.OWN) == ownership.OWN]
    for a in theirs:                          # strong ones come first
        if TLP.index(a["classification"]) <= TLP.index(TOP) and handle(a["value"]) != handle(name):
            return f"{name} ({_clean(a['platform'] or a['type_label'])} {_clean(a['norm'])[:24]})"
    for a in theirs:                          # the same handle on a named forum is enough
        if a["platform"] and TLP.index(a["classification"]) <= TLP.index(TOP):
            return f"{name} ({_clean(a['platform'])})"
    return None


def _marking(label: str) -> dict:
    id_, word = _TLP[label]
    return {"type": "marking-definition", "spec_version": "2.1", "id": f"marking-definition--{id_}", "created": "2017-01-20T00:00:00.000Z",
            "definition_type": "tlp", "name": f"TLP:{word.upper()}", "definition": {"tlp": word}}


def _pattern(a: dict) -> str | None:
    """What a detection tool looks for, in STIX's own pattern language. None for what is no indicator."""
    value = a["norm"].replace("\\", "\\\\").replace("'", "\\'")
    if a["type"] in HASHES:
        return f"[file:hashes.'{HASHES[a['type']]}' = '{value}']"
    return f"[{_NETWORK[a['type']]}:value = '{value}']" if a["type"] in indicators.NETWORK else None


def _observable(a: dict) -> dict:
    if a["type"] in _NETWORK:
        kind, said = _NETWORK[a["type"]], {"value": a["norm"]}
    elif a["type"] in HASHES:
        kind, said = "file", {"hashes": {HASHES[a["type"]]: a["norm"]}}
    else:
        kind = "user-account"
        said = {"account_type": _ACCOUNT.get(a["type"], a["type"].lower().replace("_", "-")),
                "account_login" if a["type"] in _LOGINS else "user_id": a["norm"]}
    return {"type": kind, "spec_version": "2.1", "id": f"{kind}--{uuid.uuid5(_OBSERVED, _canonical(said))}", **said}


def _kind(kind: str) -> dict:
    return {"x_opencti_type": "Threat-Actor-Individual", "resource_level": "individual"} if kind == "INDIVIDUAL" else \
        {"x_opencti_type": "Threat-Actor-Group"}


def bundle(version: dict, content: dict) -> bytes:
    """The bundle, for content `reports.select` has already cut down. What is above `TOP` is refused here as well."""
    if TLP.index(content["classification"]) > TLP.index(TOP) or content["indicators"] or content["include_identity"]:
        raise ValueError("content that may not be exported reached the STIX writer")
    version, p = plain(version), content["profile"]
    made = _time(version["created_at"])
    tool = {"type": "identity", "spec_version": "2.1", "id": _id("identity", "correl8"), "created": "2026-01-01T00:00:00.000Z",
            "modified": "2026-01-01T00:00:00.000Z", "name": "Correl8", "identity_class": "system",
            "description": "The tool that made these objects. They are its own output and must not come back to it as evidence."}
    labels: set[str] = set()

    def thing(kind: str, label: str, id_: str, created: str, source: str, **fields) -> dict:
        labels.add(label)
        return {"type": kind, "spec_version": "2.1", "id": id_, "created": min(_time(created), made), "modified": made, "created_by_ref": tool["id"],
                "object_marking_refs": [_marking(label)["id"]], "external_references": [{"source_name": "correl8", "external_id": source}],
                **{k: v for k, v in fields.items() if v not in (None, "", [])}}

    claims = [c for c in content["claims"] if c["confidence"]]
    sure = {c["id"]: CONFIDENCE[c["confidence"]] for c in claims}
    name = actor_name(content)
    if name is None:
        raise ValueError("a common name reached the STIX writer alone")
    names = [a for a in map(_clean, [p["display_name"], *content["aliases"]]) if a and a != name and handle(a) not in COMMON_HANDLES]
    first, last = (_time(p[k]) if p[k] else None for k in ("first_seen", "last_seen"))
    ranks = {r: [m["value"] for m in content["motivations"] if m["rank"] == r] for r in ("PRIMARY", "SECONDARY", "PERSONAL")}
    actor = thing("threat-actor", p["classification"], _id("threat-actor", p["id"]), p["created_at"], p["id"], name=name,
                  description=_clean(p["summary"]), aliases=list(dict.fromkeys(names)), roles=[_clean(r) for r in p["roles"]],
                  first_seen=first, last_seen=last if not (first and last) or last >= first else None,
                  primary_motivation=next(iter(ranks["PRIMARY"]), None), secondary_motivations=ranks["SECONDARY"],
                  personal_motivations=ranks["PERSONAL"], confidence=min(sure.values(), default=None), **_kind(p["kind"]))
    objects = [actor]
    seen = {actor["id"]}

    def add(o: dict) -> str:
        if o["id"] not in seen:
            seen.add(o["id"])
            objects.append(o)
        return o["id"]

    def observed(a: dict, label: str) -> str:
        labels.add(label)
        return add(_observable(a) | {"object_marking_refs": [_marking(label)["id"]]})

    spare = 0
    for a in content["accounts"]:
        whose = ownership.belongs(a.get("held_by", ownership.OWN), _clean(a.get("holder", "")))
        if a["type"] in _NO_OBJECT:
            spare += 1
            continue
        ref = observed(a, a["classification"])
        add(thing("relationship", a["classification"], _id("relationship", p["id"], "account", a["id"]), p["created_at"], a["id"],
                  relationship_type="related-to", source_ref=actor["id"], target_ref=ref,
                  description=f"Not the actor's own. It belongs to {whose}." if whose else LABELS["control"][a["control"]]))
        if pattern := _pattern(a):
            seen_at = _time(a["first_seen"]) if a["first_seen"] else made
            found = add(thing("indicator", a["classification"], _id("indicator", a["id"]), p["created_at"], a["id"], name=_clean(a["norm"]),
                              description=f"{a['type_label']} recorded with this actor." + (f" It belongs to {whose}, not to the actor." if whose else ""),
                              indicator_types=["unknown" if whose else "attribution"], pattern=pattern, pattern_type="stix", pattern_version="2.1",
                              valid_from=seen_at))
            add(thing("relationship", a["classification"], _id("relationship", p["id"], "indicator", a["id"]), p["created_at"], a["id"],
                      relationship_type="related-to" if whose else "indicates", source_ref=found, target_ref=actor["id"],
                      description=f"Used by the actor, and belongs to {whose}." if whose else None))
    pages = 0
    for a in content.get("forums") or ():
        for s in a["sightings"]:
            if not (s["uid"] or s["handle"]):
                pages += 1
                continue
            labels.add(s["classification"])
            about = {"type": "user-account", "spec_version": "2.1", "account_type": "forum", **({"user_id": _clean(s["uid"])} if s["uid"] else {}),
                     **({"account_login": _clean(s["handle"])} if s["handle"] else {}), "display_name": f"{_clean(s['handle'] or s['uid'])} on {_clean(a['forum'])}"}
            about["id"] = f"user-account--{uuid.uuid5(_OBSERVED, _canonical({k: about[k] for k in ('account_type', 'user_id', 'account_login') if k in about} | {'forum': _clean(a['forum'])}))}"
            ref = add(about | {"object_marking_refs": [_marking(s["classification"])["id"]]})
            add(thing("relationship", s["classification"], _id("relationship", p["id"], "forum", s["id"]), s["created_at"], s["id"], relationship_type="related-to",
                      source_ref=actor["id"], target_ref=ref, start_time=_time(s["seen_at"]),
                      description=f"Shown by {_clean(a['forum'])}, whose staff can change it. {' '.join(a['doubts'])}".strip()))
    for x in content["payments"] or ():
        if x["sender"] is None or x["receiver"] is None or {x["sender"]["type"], x["receiver"]["type"]} & _NO_OBJECT:
            spare += 1
            continue
        ends = [observed(x[side], x["classification"]) for side in ("sender", "receiver")]
        said = [f"Paid {payments.how_much(x)}{' on ' + x['chain'] if x['chain'] else ''}.", x["note"],
                *(f"The {side} belongs to {ownership.belongs(x[side]['held_by'], x[side]['holder'])}." for side in ("sender", "receiver") if x[side]["held_by"])]
        o = thing("relationship", x["classification"], _id("relationship", "payment", x["id"]), x["created_at"], x["id"], relationship_type="related-to",
                  source_ref=ends[0], target_ref=ends[1], description=_clean(" ".join(s for s in said if s)), start_time=_time(x["paid_at"]) if x["paid_at"] else None)
        if x["txid"]:
            o["external_references"] = [*o["external_references"], {"source_name": "transaction", "external_id": x["txid"],
                                                                    **({"description": _clean(x["chain"])} if x["chain"] else {})}]
        add(o)
    unsafe = set()
    for r in content["relationships"]:
        other = r["other"]
        if not other["id"] or not r["confidence"]:          # only somebody who is profiled, under a graded claim
            continue
        # A name that somebody else carries too would hand this tie to whichever of them the other platform knows.
        if handle(other["display_name"]) in COMMON_HANDLES or other.get("name_shared", True):
            unsafe.add(other["id"])
            continue
        label = max(other["classification"], r["classification"], key=TLP.index)
        ref = add(thing("threat-actor", other["classification"], _id("threat-actor", other["id"]), made, other["id"],
                        name=_clean(other["display_name"]), **_kind(other["kind"])))
        ends = (ref, actor["id"]) if r["direction"] == "IN" else (actor["id"], ref)
        start, stop = (_time(r[k]) if r[k] else None for k in ("valid_from", "valid_to"))
        add(thing("relationship", label, _id("relationship", r["id"]), r["created_at"], r["id"], relationship_type="related-to",
                  source_ref=ends[0], target_ref=ends[1], description=_clean(f"{r['label']} {r['role']}"), start_time=start,
                  stop_time=stop if not (start and stop) or stop > start else None, confidence=CONFIDENCE[r["confidence"]]))
    for c in claims:
        add(thing("note", c["classification"], _id("note", c["id"]), c["created_at"], c["id"], abstract=_clean(c["label"]),
                  content=_clean(f"{c['value']}\n\nWhy: {c['rationale']}\nSource {c['reliability']}, information {c['credibility']}. "
                                 f"{LABELS['basis'][c['basis']]}."),
                  object_refs=[actor["id"]], confidence=sure[c["id"]]))
        for t in c.get("techniques", ()):
            # Named by its id, because the catalogue is not here. OpenCTI and others know it by the reference. The id is public.
            technique = add(thing("attack-pattern", "CLEAR", _id("attack-pattern", t), tool["created"], t, name=t, external_references=[
                {"source_name": "mitre-attack", "external_id": t, "url": indicators.technique_url(t)}]))
            add(thing("relationship", c["classification"], _id("relationship", c["id"], "uses", t), c["created_at"], c["id"], relationship_type="uses",
                      source_ref=actor["id"], target_ref=technique, description=_clean(f"{c['label']}: {c['value']}")[:1000], confidence=sure[c["id"]]))
    add(thing("report", content["classification"], _id("report", version["id"]), made, version["id"],
              name=f"{name}, version {version['number']}", report_types=["threat-actor"], published=made,
              description=f"Made by Correl8 under policy {content['policy']['version']}." + (
                  f" Ties to {len(unsafe)} profile{'' if len(unsafe) == 1 else 's'} were left out, because others share the name." if unsafe else "") + (
                  f" Left out, because STIX has no object for them: {spare} of its transaction ids, invoices and payments without both ends." if spare else "") + (
                  f" {'A forum page' if pages == 1 else f'{pages} forum pages'} that showed no user ID and no name {'was' if pages == 1 else 'were'} left out too." if pages else ""),
              object_refs=[o["id"] for o in objects]))
    everything = [tool, *(_marking(label) for label in sorted(labels, key=TLP.index)), *objects]
    return json.dumps({"type": "bundle", "id": _id("bundle", version["id"], *content["sections"]), "objects": everything},
                      ensure_ascii=False, indent=1).encode()
