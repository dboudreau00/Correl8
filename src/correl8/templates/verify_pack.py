"""Checks every file in this evidence pack against SHA256SUMS. Needs Python 3 and nothing else: python3 verify.py"""
import hashlib
import pathlib
import sys

root = pathlib.Path(__file__).resolve().parent
bad, listed = [], {"SHA256SUMS"}
for line in (root / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
    expected, name = line.split("  ", 1)
    listed.add(name)
    digest = hashlib.sha256()
    try:
        with open(root / name, "rb") as f:
            while chunk := f.read(1024 * 1024):
                digest.update(chunk)
    except OSError:
        bad.append(f"missing: {name}")
        continue
    if digest.hexdigest() != expected:
        bad.append(f"changed: {name}")
bad += [f"not listed: {p.relative_to(root).as_posix()}" for p in root.rglob("*") if p.is_file() and p.relative_to(root).as_posix() not in listed]
print("\n".join(bad) if bad else f"All {len(listed) - 1} files match.")
sys.exit(1 if bad else 0)
