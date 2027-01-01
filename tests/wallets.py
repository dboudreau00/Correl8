"""Wallet addresses for tests: invented, and every one adds up. Each comes from the hash of a made-up name, so nobody has the
key to any of them, and the same name always gives the same address."""
from __future__ import annotations

import hashlib

from correl8 import checksums as c


def _bytes(name: str, size: int) -> bytes:
    return hashlib.shake_256(b"an invented wallet of correl8 tests: " + name.encode()).digest(size)


def btc(name: str = "a") -> str:
    return c.segwit_encode("bc", 0, _bytes(name, 20))


def btc_taproot(name: str = "a") -> str:
    return c.segwit_encode("bc", 1, _bytes(name, 32))


def btc_old(name: str = "a", *, script: bool = False) -> str:
    return c.b58check_encode((b"\x05" if script else b"\x00") + _bytes(name, 20))


def ltc(name: str = "a") -> str:
    return c.segwit_encode("ltc", 0, _bytes(name, 20))


def ltc_old(name: str = "a", *, version: int = 0x30) -> str:
    return c.b58check_encode(bytes([version]) + _bytes(name, 20))


def bch(name: str = "a", *, script: bool = False) -> str:
    return c.cashaddr_encode(int(script), _bytes(name, 20))


def tron(name: str = "a") -> str:
    return c.b58check_encode(b"\x41" + _bytes(name, 20))


def eth(name: str = "a") -> str:
    """With its checksum, which is in the capitals."""
    digits = _bytes(name, 20).hex()
    marks = c.keccak256(digits.encode()).hex()
    return "0x" + "".join(d.upper() if int(m, 16) > 7 else d for d, m in zip(digits, marks, strict=False))


def sol(name: str = "a") -> str:
    return c.b58encode(b"\x7f" + _bytes(name, 31))


def sol_signature(name: str = "a") -> str:
    return c.b58encode(b"\x7f" + _bytes(name, 63))


def xmr(name: str = "a", *, prefix: int = 18) -> str:
    data = bytes([prefix]) + _bytes(name, 72 if prefix == 19 else 64)
    data += c.keccak256(data)[:4]
    out = ""
    for at in range(0, len(data), 8):
        block = data[at:at + 8]
        n, part = int.from_bytes(block, "big"), ""
        for _ in range({8: 11, 5: 7}[len(block)]):
            n, r = divmod(n, 58)
            part = c.B58[r] + part
        out += part
    return out


def invoice(name: str = "a", amount: str = "2500u") -> str:
    """The shape of a BOLT 11 invoice: a time, one field and a signature, none of which mean anything."""
    data = [b & 31 for b in _bytes(name, 7 + 55 + 104)]
    return c.bech32_encode("lnbc" + amount, data)


def txid(name: str = "a") -> str:
    return _bytes(name, 32).hex()


def sha256(name: str = "a") -> str:
    return hashlib.sha256(b"an invented file: " + name.encode()).hexdigest()


def slip(address: str) -> str:
    """The same address with one letter typed wrong, near the end."""
    at = len(address) - 3
    wrong = next(x for x in ("q", "p", "z", "3", "4") if x != address[at].lower())
    return address[:at] + wrong + address[at + 1:]
