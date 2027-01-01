"""Whether a wallet address adds up. Every format here carries its own check, so that a slip in typing is caught and not
kept as somebody else's wallet.

Written from the specifications: BIP 173 and BIP 350 (Bech32, Bech32m), the CashAddr specification of Bitcoin Cash, BOLT 11
(Lightning invoices), ERC-55 (mixed-case Ethereum addresses), and the address prefixes in the sources of Litecoin, Tron and
Monero. Nothing here asks a network anything.
"""
from __future__ import annotations

import hashlib
import re

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58 = {c: n for n, c in enumerate(B58)}
B32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_B32 = {c: n for n, c in enumerate(B32)}


# -- base58 ---------------------------------------------------------------------------------------------------

def b58decode(text: str) -> bytes | None:
    n = 0
    for c in text:
        if c not in _B58:
            return None
        n = n * 58 + _B58[c]
    zeros = len(text) - len(text.lstrip("1"))
    return bytes(zeros) + n.to_bytes((n.bit_length() + 7) // 8, "big")


def b58encode(data: bytes) -> str:
    n, out = int.from_bytes(data, "big"), ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return "1" * (len(data) - len(data.lstrip(b"\0"))) + out


def _twice(data: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()[:4]


def b58check(text: str) -> bytes | None:
    """What a Base58Check text holds, version byte first, or None when its last four bytes do not fit the rest."""
    data = b58decode(text)
    return data[:-4] if data and len(data) > 4 and _twice(data[:-4]) == data[-4:] else None


def b58check_encode(data: bytes) -> str:
    return b58encode(data + _twice(data))


def script_hash(text: str, versions: tuple[int, ...]) -> bytes | None:
    """The 21 bytes of a pay-to-hash address whose first is one of `versions`."""
    data = b58check(text)
    return data if data and len(data) == 21 and data[0] in versions else None


# -- bech32 ---------------------------------------------------------------------------------------------------

BECH32, BECH32M = 1, 0x2bc830a3


def _polymod(values) -> int:
    chk = 1
    for v in values:
        b = chk >> 25
        chk = (chk & 0x1ffffff) << 5 ^ v
        for i, g in enumerate((0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3)):
            if b >> i & 1:
                chk ^= g
    return chk


def _expand(hrp: str) -> list[int]:
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def bech32(text: str) -> tuple[str, list[int], int] | None:
    """(readable part, data without the checksum, which constant it was made with). Mixed case is refused, as the BIP asks.
    The length is the caller's to judge: an invoice is longer than an address may be."""
    if text.lower() != text and text.upper() != text:
        return None
    hrp, mark, rest = text.lower().rpartition("1")
    if not mark or not hrp or len(rest) < 6 or any(c not in _B32 for c in rest):
        return None
    data = [_B32[c] for c in rest]
    made_with = _polymod(_expand(hrp) + data)
    return (hrp, data[:-6], made_with) if made_with in (BECH32, BECH32M) else None


def bech32_encode(hrp: str, data: list[int], constant: int = BECH32) -> str:
    check = _polymod(_expand(hrp) + data + [0] * 6) ^ constant
    return hrp + "1" + "".join(B32[d] for d in [*data, *(check >> 5 * (5 - i) & 31 for i in range(6))])


def regroup(data, size: int, to: int, *, pad: bool) -> list[int] | None:
    """Groups of `size` bits as groups of `to` bits. Without `pad`, None when what is left over is not empty padding."""
    acc = bits = 0
    out = []
    for v in data:
        acc = acc << size | v
        bits += size
        while bits >= to:
            bits -= to
            out.append(acc >> bits & (1 << to) - 1)
        acc &= (1 << bits) - 1
    if pad:
        return out + ([acc << to - bits] if bits else [])
    return out if bits < size and not acc else None


def segwit(text: str, hrp: str) -> bool:
    """A native address of a chain that writes them as Bitcoin does."""
    got = bech32(text) if len(text) <= 90 else None
    if got is None or got[0] != hrp or not got[1]:
        return False
    version, program = got[1][0], regroup(got[1][1:], 5, 8, pad=False)
    return version <= 16 and program is not None and 2 <= len(program) <= 40 and (version or len(program) in (20, 32)) \
        and got[2] == (BECH32M if version else BECH32)


def segwit_encode(hrp: str, version: int, program: bytes) -> str:
    return bech32_encode(hrp, [version, *regroup(program, 8, 5, pad=True)], BECH32M if version else BECH32)


# -- cashaddr -------------------------------------------------------------------------------------------------

_CASH = "bitcoincash"


def _cash_polymod(values) -> int:
    c = 1
    for d in values:
        top = c >> 35
        c = (c & 0x07ffffffff) << 5 ^ d
        for i, g in enumerate((0x98f2bc8e61, 0x79b76d99e2, 0xf33e5fb3c4, 0xae2eabe2a8, 0x1e4f43e470)):
            if top >> i & 1:
                c ^= g
    return c ^ 1


def cashaddr(text: str) -> str | None:
    """A Bitcoin Cash address in the one form it is compared in, with its prefix, whichever of its two forms it came in."""
    if text.lower() == text or text.upper() == text:
        bare = text.lower().removeprefix(_CASH + ":")
        if bare and all(c in _B32 for c in bare):
            data = [_B32[c] for c in bare]
            held = regroup(data[:-8], 5, 8, pad=False)
            if _cash_polymod([ord(c) & 31 for c in _CASH] + [0] + data) == 0 and held and held[0] >> 3 in (0, 1) \
                    and len(held) - 1 == (20, 24, 28, 32, 40, 48, 56, 64)[held[0] & 7]:
                return f"{_CASH}:{bare}"
    old = script_hash(text, (0, 5))         # as before 2018, in the letters of Bitcoin
    return cashaddr_encode(0 if old[0] == 0 else 1, old[1:]) if old else None


def cashaddr_encode(kind: int, digest: bytes, prefix: str = _CASH) -> str:
    """Of 20 bytes, which is all an ordinary address holds."""
    data = regroup(bytes([kind << 3]) + digest, 8, 5, pad=True)
    check = _cash_polymod([ord(c) & 31 for c in prefix] + [0] + data + [0] * 8)
    return f"{prefix}:" + "".join(B32[d] for d in [*data, *(check >> 5 * (7 - i) & 31 for i in range(8))])


# -- keccak, which is not the SHA-3 of hashlib ------------------------------------------------------------------

_MASK = (1 << 64) - 1
_ROUNDS = (0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000, 0x000000000000808B, 0x0000000080000001,
           0x8000000080008081, 0x8000000000008009, 0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
           0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003, 0x8000000000008002, 0x8000000000000080,
           0x000000000000800A, 0x800000008000000A, 0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008)
#: (lane it goes to, how far it is turned), for the 24 lanes that move, in the order they are visited.
_TURNS = ((10, 1), (7, 3), (11, 6), (17, 10), (18, 15), (3, 21), (5, 28), (16, 36), (8, 45), (21, 55), (24, 2), (4, 14), (15, 27), (23, 41),
          (19, 56), (13, 8), (12, 25), (2, 43), (20, 62), (14, 18), (22, 39), (9, 61), (6, 20), (1, 44))


def _permute(a: list[int]) -> None:
    for constant in _ROUNDS:
        c = [a[x] ^ a[x + 5] ^ a[x + 10] ^ a[x + 15] ^ a[x + 20] for x in range(5)]
        for x in range(5):
            d = c[x - 1] ^ (c[(x + 1) % 5] << 1 & _MASK | c[(x + 1) % 5] >> 63)
            for y in range(0, 25, 5):
                a[x + y] ^= d
        moving = a[1]
        for to, turn in _TURNS:
            a[to], moving = (moving << turn & _MASK | moving >> 64 - turn), a[to]
        for y in range(0, 25, 5):
            row = a[y:y + 5]
            for x in range(5):
                a[y + x] = row[x] ^ ~row[(x + 1) % 5] & _MASK & row[(x + 2) % 5]
        a[0] ^= constant


def keccak256(data: bytes) -> bytes:
    """Keccak as Ethereum and Monero took it over, before SHA-3 changed its padding."""
    rate = 136
    padded = bytearray(data) + b"\x01" + bytes(-(len(data) + 1) % rate)
    padded[-1] |= 0x80
    state = [0] * 25
    for block in range(0, len(padded), rate):
        for lane in range(rate // 8):
            state[lane] ^= int.from_bytes(padded[block + lane * 8:block + lane * 8 + 8], "little")
        _permute(state)
    return b"".join(lane.to_bytes(8, "little") for lane in state[:4])


# -- each kind of address ---------------------------------------------------------------------------------------

def bitcoin(text: str) -> bool:
    return segwit(text, "bc") or script_hash(text, (0x00, 0x05)) is not None


def litecoin(text: str) -> str | None:
    """A Litecoin address in the one form it is compared in. Old script addresses began with 3, as Bitcoin's do, and the same
    script is written with M now."""
    if segwit(text, "ltc"):
        return text.lower()
    held = script_hash(text, (0x30, 0x32, 0x05))
    return held and b58check_encode(b"\x32" + held[1:] if held[0] == 0x05 else held)


def tron(text: str) -> bool:
    return script_hash(text, (0x41,)) is not None


def solana(text: str) -> bool:
    """Solana has no checksum: an address is 32 bytes and nothing else. All zeros is the system program, which is nobody."""
    data = b58decode(text) if 32 <= len(text) <= 44 else None
    return data is not None and len(data) == 32 and any(data)


def solana_signature(text: str) -> bool:
    data = b58decode(text) if 80 <= len(text) <= 88 else None
    return data is not None and len(data) == 64 and any(data)


def ethereum(text: str) -> bool:
    """ERC-55: capitals in an address are its checksum. One written in a single case has none."""
    digits = text[2:]
    if not re.fullmatch(r"0[xX][0-9a-fA-F]{40}", text):
        return False
    if digits in (digits.lower(), digits.upper()):
        return True
    marks = keccak256(digits.lower().encode()).hex()
    return all(c == (c.upper() if int(m, 16) > 7 else c.lower()) for c, m in zip(digits, marks, strict=False))


#: How many bytes of a Monero address become how many characters.
_BLOCKS = {11: 8, 7: 5}


def monero(text: str) -> bool:
    """Base58 in blocks of eight bytes, then four bytes of Keccak. An ordinary address, a subaddress or an integrated one."""
    if len(text) not in (95, 106):
        return False
    data = b""
    for at in range(0, len(text), 11):
        part = text[at:at + 11]
        n = 0
        for c in part:
            if c not in _B58:
                return False
            n = n * 58 + _B58[c]
        if n >> 8 * _BLOCKS[len(part)]:
            return False
        data += n.to_bytes(_BLOCKS[len(part)], "big")
    return data[0] in ((18, 42) if len(text) == 95 else (19,)) and keccak256(data[:-4])[:4] == data[-4:]


_INVOICE = re.compile(r"ln(?:bc|tb|tbs|bcrt)(?:([1-9]\d*)([munp]?))?")


def invoice(text: str) -> bool:
    """BOLT 11. The data after the amount holds a time of 35 bits and a signature of 520, whatever else there is."""
    got = bech32(text)
    said = _INVOICE.fullmatch(got[0]) if got else None
    return said is not None and got[2] == BECH32 and len(got[1]) >= 7 + 104 and not (said[2] == "p" and not said[1].endswith("0"))
