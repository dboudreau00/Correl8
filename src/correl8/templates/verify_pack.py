"""Checks a Correl8 evidence pack or ledger export. Needs Python 3 and nothing else: python3 verify.py

What it checks, in this order:
  1. the signature on manifest.json, made with the Ed25519 key in signing-key.pub
  2. every file against the hashes in that signed manifest, and against SHA256SUMS
  3. every exhibit against the hash its entry in the manifest gives
  4. for a ledger export, the chain: each row's hash is recomputed from the row before it

It prints the fingerprint of the signing key. A good signature shows only that the holder of that key signed this
manifest. Ask the sender for the fingerprint by another channel (Correl8 shows it in Settings and on the cover of every
report) and compare. Exit code 0 when everything holds, 1 when anything does not.
"""
# Written for any Python 3 a recipient may have, so without the newer ways of putting a value into a sentence.
# ruff: noqa: UP031
import hashlib
import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent
UNSIGNED = {"manifest.json", "manifest.sig", "signing-key.pub", "SHA256SUMS"}

# -- Ed25519, verification only (RFC 8032, section 5.1.7). Small and slow, and it keeps no secret. ------------------------

P = 2 ** 255 - 19
L = 2 ** 252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, P - 2, P) % P
ROOT_OF_MINUS_ONE = pow(2, (P - 1) // 4, P)


def _x_of(y, sign):
    if y >= P:
        return None
    x2 = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P:
        x = x * ROOT_OF_MINUS_ONE % P
    if (x * x - x2) % P:
        return None
    return P - x if (x & 1) != sign else x


def _point(encoded):
    y = int.from_bytes(encoded, "little")
    sign, y = y >> 255, y & ((1 << 255) - 1)
    x = _x_of(y, sign)
    return None if x is None else (x, y, 1, x * y % P)


def _add(a, b):
    e = (a[1] - a[0]) * (b[1] - b[0]) % P
    f = (a[1] + a[0]) * (b[1] + b[0]) % P
    g = 2 * a[3] * b[3] * D % P
    h = 2 * a[2] * b[2] % P
    return ((f - e) * (h - g) % P, (h + g) * (f + e) % P, (h - g) * (h + g) % P, (f - e) * (f + e) % P)


def _times(n, point):
    out = (0, 1, 1, 0)
    while n:
        if n & 1:
            out = _add(out, point)
        point, n = _add(point, point), n >> 1
    return out


def _same(a, b):
    return (a[0] * b[2] - b[0] * a[2]) % P == 0 and (a[1] * b[2] - b[1] * a[2]) % P == 0


_BASE_Y = 4 * pow(5, P - 2, P) % P
BASE = (_x_of(_BASE_Y, 0), _BASE_Y, 1, _x_of(_BASE_Y, 0) * _BASE_Y % P)


def ed25519_verify(public, signature, message):
    """True when `signature` (64 bytes) is the Ed25519 signature of `message` under `public` (32 bytes)."""
    if len(public) != 32 or len(signature) != 64:
        return False
    key, r = _point(public), _point(signature[:32])
    s = int.from_bytes(signature[32:], "little")
    if key is None or r is None or s >= L:
        return False
    k = int.from_bytes(hashlib.sha512(signature[:32] + public + message).digest(), "little") % L
    return _same(_times(s, BASE), _add(r, _times(k, key)))


# -- the checks -----------------------------------------------------------------------------------------------

def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                return digest.hexdigest()
            digest.update(chunk)


def from_this_computer(path):
    """What the reader's own computer puts into a folder it shows, and the file this is being printed into."""
    if path.is_symlink():
        return False
    if path.name in (".DS_Store", "Thumbs.db", "desktop.ini") or path.name.startswith("._"):
        return True
    try:
        return os.path.samestat(os.fstat(sys.stdout.fileno()), path.stat())
    except (OSError, ValueError, AttributeError):
        return False


def present():
    """(every file there is, those of them that did not come with the pack and are no reason to doubt it)."""
    there = [p for p in ROOT.rglob("*") if p.is_file() or p.is_symlink()]
    own = {p.relative_to(ROOT).as_posix() for p in there if from_this_computer(p)}
    return {p.relative_to(ROOT).as_posix() for p in there} - own, own


def check_listed(listed, what, bad):
    """Every file a list names is there and has the hash the list gives."""
    good = 0
    for name, expected in sorted(listed.items()):
        target = ROOT / name
        if not target.is_file() or ROOT not in target.resolve().parents:
            bad.append("missing: %s (named in %s)" % (name, what))
        elif sha256_of(target) != expected:
            bad.append("changed: %s (does not match %s)" % (name, what))
        else:
            good += 1
    return good


def check_signature(bad, said):
    try:
        manifest = (ROOT / "manifest.json").read_bytes()
        signature = bytes.fromhex((ROOT / "manifest.sig").read_text(encoding="ascii").strip())
        words = (ROOT / "signing-key.pub").read_text(encoding="ascii").split()
        public = bytes.fromhex(words[words.index("ed25519") + 1])
    except (OSError, ValueError, IndexError):
        bad.append("not signed: manifest.json, manifest.sig or signing-key.pub is missing or cannot be read")
        return None
    fingerprint = hashlib.sha256(public).hexdigest()
    said.append("Signing key   %s" % fingerprint)
    if not ed25519_verify(public, signature, manifest):
        bad.append("signature: manifest.json was not signed by the key in signing-key.pub, or was changed afterwards")
        return None
    said.append("Signature     good. It is worth as much as your knowledge that this fingerprint is the sender's.")
    try:
        return json.loads(manifest.decode("utf-8"))
    except ValueError:
        bad.append("manifest.json cannot be read")
        return None


def check_files(manifest, bad, said):
    sums = {}
    try:
        for line in (ROOT / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
            expected, name = line.split("  ", 1)
            sums[name] = expected
    except (OSError, ValueError):
        bad.append("missing or unreadable: SHA256SUMS")
    check_listed(sums, "SHA256SUMS", bad)
    signed = (manifest or {}).get("files")
    if isinstance(signed, dict):
        good = check_listed(signed, "the signed manifest", bad)
        said.append("Files         %d match the signed manifest" % good)
    elif manifest is not None:
        bad.append("manifest.json lists no files, so nothing ties the files to the signature")
        signed = {}
    else:
        signed = {}
    there, own = present()
    if own - set(sums):
        said.append("Passed over   %s (put here by this computer, and no part of the pack)" % ", ".join(sorted(own - set(sums))))
    for name in sorted(there - set(sums) - {"SHA256SUMS"}):
        bad.append("not listed: %s (SHA256SUMS does not name it)" % name)
    for name in sorted(there - set(signed) - UNSIGNED):
        if manifest is not None:
            bad.append("not in the signed manifest: %s" % name)
    for entry in (manifest or {}).get("exhibits") or []:
        if entry.get("file") and (ROOT / entry["file"]).is_file() and sha256_of(ROOT / entry["file"]) != entry.get("sha256"):
            bad.append("changed: exhibit %s does not match the hash in its entry" % entry.get("exhibit"))


def check_ledger(manifest, bad, said):
    path = ROOT / "ledger.jsonl"
    if not path.is_file():
        return
    rows, first, last, before, breaks, hashes = 0, None, None, None, 0, {}
    at, back = "", []
    with open(path, encoding="utf-8") as f:
        for number, line in enumerate(f, 1):
            try:
                row = json.loads(line)
                seq, payload = row["seq"], row["payload"]
                previous, stated = bytes.fromhex(row["prev_hash"]), bytes.fromhex(row["hash"])
                inside, stamp = json.loads(payload)[:2]
                if str(stamp)[:19] < at:                # to the second: a clock that is being set right moves by less
                    back.append(seq)
                at = str(stamp)[:19]
            except (ValueError, KeyError, TypeError, IndexError):
                bad.append("ledger.jsonl line %d cannot be read" % number)
                continue
            if hashlib.sha256(previous + payload.encode("utf-8")).digest() != stated:
                bad.append("row %s was changed: its hash does not match its content" % seq)
            if inside != seq:
                bad.append("row %s holds the content of row %s" % (seq, inside))
            if before is not None:
                if seq == before[0] + 1 and previous != before[1]:
                    bad.append("row %s does not follow row %s: the chain is broken there" % (seq, before[0]))
                elif seq <= before[0]:
                    bad.append("row %s is out of order" % seq)
                elif seq != before[0] + 1:
                    breaks += 1
            elif seq == 1 and previous != b"\x00":
                bad.append("row 1 does not start the chain")
            rows, last, before = rows + 1, seq, (seq, stated)
            first = seq if first is None else first
            hashes[seq] = row["hash"]
    want = manifest or {}
    for key, found in (("rows", rows), ("first_seq", first), ("last_seq", last)):
        if key in want and want[key] != found:
            bad.append("the manifest says %s is %s, and the file has %s" % (key, want[key], found))
    if want.get("last_hash") and last is not None and hashes.get(last) != want["last_hash"]:
        bad.append("the last row is not the one the manifest names")
    if breaks and want.get("complete"):
        bad.append("rows are missing from a run the manifest calls unbroken (at %d places)" % breaks)
    matched = 0
    try:
        anchors = json.loads((ROOT / "anchors.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        anchors = []
        bad.append("anchors.json is missing or cannot be read")
    for anchor in anchors:
        if anchor.get("seq") in hashes:
            if hashes[anchor["seq"]] != anchor.get("hash"):
                bad.append("row %s does not match the copy of it that was locked away" % anchor["seq"])
            else:
                matched += 1
    if first is None:
        said.append("Ledger        no rows")
        return
    said.append("Ledger        rows %s to %s, %d in all, each hash recomputed; %d match a locked anchor" % (first, last, rows, matched))
    if back:
        said.append("              The clock was set back: row %s has an earlier time than the row before it%s. The order of the rows is proved, "
                    "and those times are not." % (back[0], "" if len(back) == 1 else ", and so have %d others" % (len(back) - 1)))
    further = max([a.get("seq") or 0 for a in anchors] + [(want.get("ledger_head") or {}).get("seq") or 0])
    if want.get("complete") and further > last:
        said.append("              The ledger went on to row %s at least. Rows after %s are not in this file." % (further, last))
    if breaks or not want.get("complete"):
        said.append("              This is a chosen part of the ledger. Each row here is proved to be as it was written. That no "
                    "row is missing between them cannot be shown from a part: ask for an unbroken run for that.")
    else:
        said.append("              An unbroken run: no row is missing between the first and the last.")


def main():
    bad, said = [], []
    manifest = check_signature(bad, said)
    check_files(manifest, bad, said)
    check_ledger(manifest, bad, said)
    print("\n".join(said))
    if bad:
        print("\nNOT VERIFIED. Do not rely on this copy.")
        print("\n".join("  " + line for line in bad))
        return 1
    print("\nVerified. Now compare the signing key's fingerprint with the one the sender gives you by another channel.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
