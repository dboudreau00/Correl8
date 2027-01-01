from __future__ import annotations

import hashlib
from importlib.resources import files

import pytest

from correl8 import identifiers as ids

KEY, TAIL = "A1B2C3D4" * 8, "0123456789AB"
ONION = "a" * 55 + "d"


def found(text):
    return {(f.type, f.norm) for f in ids.extract(text)}


def kinds(text):
    return [f.type for f in ids.extract(text)]


def test_the_vendored_ontology_is_unedited():
    """Change it in NocTORnal and copy it again: src/noctornal_ontology/VENDORED.md."""
    sums = {"__init__.py": "9d16e62d5945c06397383b3ee186048674e5aabb13364bdb8dc09ebb97037077", "definition.py": "dd46ae2cb482f7117cfa0a35eb7f43091f136158b5aff79d2e1c6c3b88dc1f37", "normalisers.py": "57e63b6c8d6cff562b37960c6e601b5e5bf0e5d7cc9a44e7f2df04f80dd33a2a"}
    for name, expected in sums.items():
        text = (files("noctornal_ontology") / name).read_text(encoding="utf-8")
        assert hashlib.sha256(text.encode()).hexdigest() == expected, name


def test_every_offered_type_exists():
    assert set(ids.OFFERED) <= set(ids.TYPES) and set(ids._LABELS.values()) - {"TOX"} <= set(ids.TYPES)


def test_a_tox_id_reduces_to_the_key_that_lasts():
    full, other_nospam = KEY + TAIL, KEY + "BA9876543210"
    a, b = ids.extract(f"tox: {full}"), ids.extract(f"write me {other_nospam.lower()} thanks")
    assert [(f.type, f.norm) for f in a] == [(f.type, f.norm) for f in b] and a[0].type == "TOX_PK" and a[0].strong


@pytest.mark.parametrize("text, kind", [
    ("mail me at some.body+x@example.test ok", "EMAIL"),
    ("bit_forge@jabber.example.test", "JABBER"),
    ("Jabber: bit_forge@example.test", "JABBER"),
    ("contact @bit_forge__shop now", "TELEGRAM_USER"),
    ("TG - bit_forge__shop", "TELEGRAM_USER"),
    ("@bit:matrix.example.test", "MATRIX_MXID"),
    (f"http {ONION}.onion", "ONION"),
    ("05" + "ab" * 32, "SESSION_ID"),
    ("0x" + "ab" * 20, "ETH_ADDR"),
    ("host 192.0.2.44 up", "IPV4"),
    ("ABCD 1234 ABCD 1234 ABCD  1234 ABCD 1234 ABCD 1234", "PGP_FPR"),
])
def test_shapes(text, kind):
    assert kinds(text) == [kind]


def test_a_digest_is_not_taken_for_a_key():
    assert kinds("write to me, tox " + "ab" * 32) == ["TOX_PK"]
    assert kinds("sha256 " + "ab" * 32) == ["HASH_SHA256"]
    assert ids.guess("ab" * 32)[0].type == "TOX_PK", "alone on a line, it may be"


@pytest.mark.parametrize("text", ["999.1.2.3", "version 1.2", "price: 500$", "@ab", "a@b", "", "just words, nothing else"])
def test_things_that_are_not_identifiers(text):
    assert ids.extract(text) == []


def test_the_same_identifier_written_twice_is_one():
    assert len(ids.extract("Bit_Forge@jabber.example.test\njabber: bit_forge@jabber.example.test")) == 1


def test_a_url_is_not_also_read_for_what_is_inside_it():
    assert kinds("https://example.test/u/@somebody?mail=a@example.test") == ["URL"]


def test_make_refuses_what_cannot_be_that_type():
    for kind, value in (("TOX_PK", "zz"), ("TELEGRAM_ID", "abc"), ("NOPE", "x"), ("EMAIL", "no"), ("BTC_ADDR", "hello")):
        assert ids.make(kind, value) is None


def test_handles_are_folded():
    assert ids.handle("  @Bit_Forge ") == ids.handle("bit_forge") == ids.handle("\uff22it_forge") == "bit_forge"


def test_a_very_long_hostile_text_is_read_in_reasonable_time():
    import time
    start = time.perf_counter()
    for text in ("a" * 300_000, "@" * 300_000, "a.b@" * 75_000, "1." * 150_000, "jabber: " * 40_000, "-" * 300_000):
        ids.extract(text)
    assert time.perf_counter() - start < 10
