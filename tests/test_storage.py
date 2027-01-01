"""Encryption and the three buckets, against a real object store."""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import os

import pytest
import urllib3
from minio import Minio
from minio.commonconfig import COMPLIANCE, GOVERNANCE
from minio.deleteobjects import DeleteObject
from minio.error import S3Error
from minio.retention import Retention

from correl8 import config, crypto, store
from correl8.errors import Refused

C = crypto.CHUNK


def soon(days=1):
    return dt.datetime.now(dt.UTC).replace(microsecond=0) + dt.timedelta(days=days)


def sealed(data: bytes, key: bytes) -> bytes:
    out = io.BytesIO()
    assert crypto.encrypt_stream(io.BytesIO(data), out, key) == len(out.getvalue())
    return out.getvalue()


def opened(data: bytes, key: bytes) -> bytes:
    return b"".join(crypto.decrypt_stream(io.BytesIO(data), key))


@pytest.mark.parametrize("size", [0, 1, C - 1, C, C + 1, 2 * C, 3 * C + 7])
def test_a_file_comes_back_as_it_went_in(size):
    key, data = os.urandom(32), os.urandom(size)
    assert opened(sealed(data, key), key) == data


def test_any_change_to_a_stored_file_is_noticed():
    key = os.urandom(32)
    data = os.urandom(2 * C + 50)
    good, S = sealed(data, key), C + crypto.TAG
    head, a, b, c = good[:12], good[12:12 + S], good[12 + S:12 + 2 * S], good[12 + 2 * S:]
    flipped = bytearray(good)
    flipped[500] ^= 1
    for name, bad in {"flipped": bytes(flipped), "cut at a chunk": head + a + b, "cut inside": good[:-5],
                      "reordered": head + b + a + c, "dropped": head + a + c, "extended": good + c,
                      "another file": head[:4] + os.urandom(8) + a + b + c, "no header": good[4:], "empty": b""}.items():
        with pytest.raises(crypto.Tampered):
            opened(bad, key)
            pytest.fail(name)
    with pytest.raises(crypto.Tampered):
        opened(good, os.urandom(32))


def test_a_wrapped_key_is_bound_to_its_purpose():
    wrapped, kek = crypto.wrap(b"secret", b"one")
    assert crypto.unwrap(wrapped, kek, b"one") == b"secret"
    for blob, kid, purpose in ((wrapped, kek, b"two"), (wrapped, "k9", b"one"), (wrapped[:-1], kek, b"one")):
        with pytest.raises(crypto.Tampered):
            crypto.unwrap(blob, kid, purpose)


def keep(tx, data: bytes, where=store.POSSIBLES, until=None) -> dict:
    received = store.receive(io.BytesIO(data))
    try:
        with tx() as conn:
            return store.put(conn, received, where=where, media_type="text/plain", filename="a.txt", created_by=None,
                             locked_until=until)
    finally:
        os.unlink(received.path)


def raw(blob: dict) -> bytes:
    r = store.client().get_object(store.bucket(blob["bucket"]), blob["object_key"], version_id=blob["version_id"])
    try:
        return r.read()
    finally:
        r.close()
        r.release_conn()


def test_a_stored_file_is_hashed_encrypted_and_readable(tx):
    data = b"a very findable sentence " * 100
    b = keep(tx, data)
    assert bytes(b["sha256"]) == hashlib.sha256(data).digest()
    assert b"findable" not in raw(b)
    path = store.fetch(b)
    with open(path, "rb") as f:
        assert f.read() == data
    os.unlink(path)
    assert store.matches(b)


def test_receiving_has_a_limit_and_leaves_nothing_behind(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    for data, status in ((b"x" * 2048, 413), (b"", 400)):
        with pytest.raises(Refused) as e:
            store.receive(io.BytesIO(data), limit=1024)
        assert e.value.status == status
    assert list(tmp_path.iterdir()) == []


def test_a_replaced_file_no_longer_matches(tx):
    b = keep(tx, b"original")
    other = keep(tx, b"replaced")
    data = raw(other)
    put = store.client().put_object(store.bucket("possibles"), b["object_key"], io.BytesIO(data), len(data))
    assert not store.matches(b | {"version_id": put.version_id})
    with pytest.raises(crypto.Tampered):
        store.fetch(b | {"version_id": put.version_id})


def test_sealed_files_resist_the_storage_administrator(tx):
    """Phase 0: these are the root credentials of the store, aimed at the exact version."""
    b = keep(tx, b"evidence", store.SEALED, soon())
    bucket, key, version = store.bucket("sealed"), b["object_key"], b["version_id"]
    c = store.client()
    assert version
    with pytest.raises(S3Error) as e:
        c.remove_object(bucket, key, version_id=version)
    assert e.value.code in ("AccessDenied", "ObjectLocked", "InvalidRequest", "MethodNotAllowed")
    errors = list(c.remove_objects(bucket, [DeleteObject(key, version)], bypass_governance_mode=True))
    assert errors, "a bulk delete that bypasses governance mode went through"
    for weaker in (Retention(COMPLIANCE, soon() - dt.timedelta(hours=12)), Retention(GOVERNANCE, soon(30))):
        with pytest.raises(S3Error):
            c.set_object_retention(bucket, key, weaker, version_id=version)
    with pytest.raises(S3Error):
        c.delete_object_retention(bucket, key, version_id=version) if hasattr(c, "delete_object_retention") else \
            c.set_object_retention(bucket, key, Retention(GOVERNANCE, soon(2)), version_id=version)
    c.remove_object(bucket, key)          # without a version this only hides it
    assert store.matches(b)


def test_sealing_makes_a_locked_copy_and_leaves_the_original(tx):
    b = keep(tx, b"to be sealed")
    with tx() as conn:
        s = store.seal(conn, b, until=soon(), actor_id=None)
    assert s["bucket"] == "sealed" and bytes(s["sha256"]) == bytes(b["sha256"]) and s["object_key"] != b["object_key"]
    assert store.matches(s) and store.matches(b)


def test_a_lock_can_be_lengthened(tx):
    b = keep(tx, b"evidence", store.SEALED, soon())
    with tx() as conn:
        store.extend_lock(conn, b, soon(5))
    kept = store.client().get_object_retention(store.bucket("sealed"), b["object_key"], version_id=b["version_id"])
    assert kept.mode == COMPLIANCE and kept.retain_until_date == soon(5)


def test_a_locked_bucket_needs_a_date(tx):
    with pytest.raises(ValueError):
        keep(tx, b"evidence", store.SEALED)


def test_a_possible_can_be_deleted_and_keeps_its_hash(tx):
    b = keep(tx, b"not them")
    with tx() as conn:
        store.delete(conn, b)
        gone = store.get(conn, b["id"])
    assert gone["deleted_at"] and bytes(gone["sha256"]) == bytes(b["sha256"])
    with pytest.raises(Refused) as e:
        store.fetch(gone)
    assert e.value.status == 410
    assert raw(b), "the record is committed first, and the bytes go after it"
    assert store.remove_deleted() >= 1
    with pytest.raises(S3Error):
        raw(b)
    with tx() as conn:
        assert store.get(conn, b["id"])["removed_at"]
    assert store.remove_deleted() == 0


def test_a_deletion_that_is_rolled_back_loses_nothing(tx):
    b = keep(tx, b"still wanted")
    with pytest.raises(ZeroDivisionError), tx() as conn:
        store.delete(conn, b)
        1 / 0  # noqa: B018
    store.remove_deleted()
    assert store.matches(b)


def test_only_a_file_that_is_gone_or_different_is_damaged(tx, monkeypatch):
    """Wrong credentials, a missing bucket, a closed port, a broken connection and a missing key say nothing about the file."""
    b, real, prefix = keep(tx, b"evidence"), store.client(), store.bucket
    closed = urllib3.PoolManager(retries=False, timeout=1)
    wrong = Minio(config.settings().s3_endpoint, config.settings().s3_access_key, "not-the-key", secure=False)

    class Broken:
        def __getattr__(self, name):
            return getattr(real, name)

        def get_object(self, *a, **k):
            answer = real.get_object(*a, **k)
            answer.read = lambda *a: (_ for _ in ()).throw(urllib3.exceptions.ProtocolError("connection broken"))
            return answer

    for client in (wrong, Minio("127.0.0.1:9", "a", "b", secure=False, http_client=closed), Broken()):
        monkeypatch.setattr(store, "client", lambda client=client: client)
        for ask in (store.matches, store.fetch):
            with pytest.raises(store.Away, match="Try again"):
                ask(b)
        with pytest.raises(store.Away):
            keep(tx, b"more")
    assert not issubclass(store.Away, crypto.Tampered)
    monkeypatch.setattr(store, "client", lambda: real)
    monkeypatch.setattr(store, "bucket", lambda n: f"{prefix(n)}-nowhere")
    with pytest.raises(store.Away):
        store.matches(b)
    monkeypatch.setattr(store, "bucket", prefix)
    for key in ({"kek_id": "k9"}, {"wrapped_key": b"x" * 60}):
        with pytest.raises(store.Away, match="CORREL8_KEK"):
            store.matches(b | key)
    assert store.matches(b)
    real.remove_object(prefix("possibles"), b["object_key"])
    assert not store.matches(b), "a file that is truly gone is damage"


def test_what_a_killed_process_left_is_swept_and_nothing_younger(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    for name in ("c8-get-old", "c8-get-new", "another"):
        (tmp_path / name).write_text("plain evidence")
    (tmp_path / "c8-job-old").mkdir()
    (tmp_path / "c8-job-old" / "input").write_text("plain evidence")
    for name in ("c8-get-old", "c8-job-old", "another"):
        os.utime(tmp_path / name, (1, 1))
    store.sweep()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["another", "c8-get-new"]


def test_a_sealed_file_cannot_be_deleted_through_the_store(tx):
    b = keep(tx, b"evidence", store.SEALED, soon())
    with pytest.raises(Exception, match="cannot be deleted before"), tx() as conn:
        store.delete(conn, b)
    assert store.matches(b)


def test_a_bucket_without_object_lock_is_refused(monkeypatch):
    monkeypatch.setattr(store, "bucket", lambda n, real=store.bucket("x"): f"{real}-nolock-{n}")
    store.client().make_bucket(store.bucket("sealed"))
    with pytest.raises(RuntimeError, match="without object lock"):
        store.ensure_buckets()
