"""Finding identifiers in text, and the one form each is compared in.

The types and normal forms are NocTORnal's (`noctornal_ontology`), so a Tox key or a wallet reduces to the same value
in both. A strong identifier points at one holder. A weak one can be reused, recycled or shared.
"""
from __future__ import annotations

import ipaddress
import re
import unicodedata
from dataclasses import dataclass

from noctornal_ontology import SELECTOR_TYPES, normalise

TYPES = {t.key: t for t in SELECTOR_TYPES}
#: Types a person can add by hand, most used first.
OFFERED = ("TELEGRAM_ID", "TELEGRAM_USER", "TOX_PK", "JABBER", "SESSION_ID", "DISCORD_ID", "MATRIX_MXID", "THREEMA_ID",
           "SIGNAL_ACI", "ICQ", "EMAIL", "PHONE", "PGP_FPR", "FORUM_UID", "BTC_ADDR", "ETH_ADDR", "XMR_ADDR",
           "TRON_ADDR", "DOMAIN", "ONION", "IPV4", "IPV6", "URL", "SOCIAL_URL", "SSH_KEY", "WIRE_HANDLE", "SKYPE_ID")
#: Handles too common to say anything about who uses them.
COMMON_HANDLES = frozenset("""admin administrator support shop market store seller vendor bot test root user guest info
help service official channel manager moderator mod staff team unknown anonymous anon deleted account escrow garant
guarantor owner dev developer news the me you it x""".split())


@dataclass(frozen=True)
class Found:
    type: str
    value: str
    norm: str
    strong: bool

    def as_dict(self) -> dict:
        return {"type": self.type, "value": self.value, "norm": self.norm, "strong": self.strong,
                "label": TYPES[self.type].display_name}


_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
#: What a compared form must look like. The normalisers only reduce a value: they never say it is not one, and a typing
#: slip kept as a strong identifier would match two strangers.
_VALID = {k: re.compile(p) for k, p in {
    "TOX_PK": r"[0-9A-F]{64}", "SESSION_ID": r"05[0-9a-f]{64}", "DISCORD_ID": r"\d{15,20}", "ICQ": r"\d{5,10}",
    "TELEGRAM_ID": r"[\w:-]*\d{4,}", "TELEGRAM_USER": r"[a-z]\w{3,31}", "THREEMA_ID": r"[*A-Z0-9][A-Z0-9]{7}",
    "JABBER": r"[^\s@]+@[^\s@]+", "EMAIL": r"[^\s@]+@[^\s@]+\.[^\s@]+", "MATRIX_MXID": r"@[^\s:]+:\S+",
    "SIGNAL_ACI": r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", "PHONE": r"\+?\d{7,15}", "PGP_FPR": r"[0-9A-F]{40}|[0-9A-F]{64}",
    "BTC_ADDR": rf"bc1[ac-hj-np-z02-9]{{25,87}}|[13][{_B58}]{{25,34}}", "ETH_ADDR": r"0x[0-9a-fA-F]{40}",
    "XMR_ADDR": rf"[48][{_B58}]{{94}}(?:[{_B58}]{{11}})?", "TRON_ADDR": rf"T[{_B58}]{{33}}",
    "ONION": r"(?:[a-z2-7]{56}|[a-z2-7]{16})\.onion", "DOMAIN": r"[^\s./]+(?:\.[^\s./]+)+", "HASH_MD5": r"[0-9a-f]{32}",
    "HASH_SHA1": r"[0-9a-f]{40}", "HASH_SHA256": r"[0-9a-f]{64}"}.items()}


def _valid(type_: str, norm: str) -> bool:
    if type_ in ("IPV4", "IPV6"):
        try:
            return ipaddress.ip_address(norm).version == int(type_[-1])
        except ValueError:
            return False
    return type_ not in _VALID or _VALID[type_].fullmatch(norm) is not None


def make(type_: str, value: str) -> Found | None:
    """One identifier in its compared form, or None when the value cannot be one."""
    t = TYPES.get(type_)
    if t is None:
        return None
    try:
        norm = normalise(type_, value)
    except (ValueError, TypeError):
        return None
    return Found(type_, value.strip(), norm, t.is_strong) if norm and _valid(type_, norm) else None


def handle(value: str) -> str:
    """A handle as compared: case, width and spacing folded."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip().lstrip("@").lower()


_LABELS = {"jabber": "JABBER", "xmpp": "JABBER", "jid": "JABBER", "icq": "ICQ", "threema": "THREEMA_ID", "tox": "TOX",
           "session": "SESSION_ID", "matrix": "MATRIX_MXID", "element": "MATRIX_MXID", "signal": "SIGNAL_ACI",
           "discord": "DISCORD_ID", "telegram id": "TELEGRAM_ID", "tg id": "TELEGRAM_ID", "telegram": "TELEGRAM_USER",
           "tg": "TELEGRAM_USER", "wire": "WIRE_HANDLE", "skype": "SKYPE_ID", "phone": "PHONE", "email": "EMAIL",
           "mail": "EMAIL", "btc": "BTC_ADDR", "xmr": "XMR_ADDR", "monero": "XMR_ADDR", "eth": "ETH_ADDR", "uid": "FORUM_UID"}
#: Possessive, so that a label with a page of spaces after it is read once and not once for every way to share them out.
_LABELLED = re.compile(rf"(?im)^[^\w\n]{{0,20}}({'|'.join(sorted(_LABELS, key=len, reverse=True))})\s*+(?:id\s*+)?[:=\-–]\s*+(\S+)")
#: In this order: a longer or more specific shape claims its text before a shorter one can.
_SHAPES = [(t, re.compile(p)) for t, p in (
    ("PGP_FPR", r"\b(?:[0-9A-Fa-f]{4}[ \u00a0]{1,2}){9}[0-9A-Fa-f]{4}\b"),
    ("TOX", r"\b[0-9A-Fa-f]{76}\b"),
    ("SESSION_ID", r"\b05[0-9a-fA-F]{64}\b"),
    ("URL", r"\bhttps?://[^\s<>\"'\)\]]+"),
    ("ONION", r"\b[a-z2-7]{56}\.onion\b"),
    ("MATRIX_MXID", r"(?<!\S)@[a-z0-9._=/-]{1,64}:[a-z0-9.-]+\.[a-z]{2,24}\b"),
    ("EMAIL", r"\b[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,4}\b"),
    ("ETH_ADDR", r"\b0x[0-9a-fA-F]{40}\b"),
    ("XMR_ADDR", rf"\b[48][{_B58}]{{94}}\b"),
    ("BTC_ADDR", rf"\bbc1[ac-hj-np-z02-9]{{25,59}}\b|\b[13][{_B58}]{{25,34}}\b"),
    ("TRON_ADDR", rf"\bT[{_B58}]{{33}}\b"),
    ("HASH_SHA256", r"\b[0-9a-fA-F]{64}\b"),
    ("PGP_FPR", r"\b[0-9A-F]{40}\b"),
    ("IPV4", r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
    ("TELEGRAM_USER", r"(?<![\w@/.])@[A-Za-z]\w{4,31}\b"))]
#: "Tox" just before a bare key says what it is. Without that word 64 digits are as likely a file hash.
_TOX_INLINE = re.compile(r"(?i)\btox(?:\s?(?:id|key|chat))?\W{1,4}([0-9a-f]{76}|[0-9a-f]{64})\b")
_XMPP_HOSTS = re.compile(r"(?i)(jabber|xmpp|exploit\.im|thesecure\.biz|omemo|conversations\.im|jabb)")
_DIGESTS = {"HASH_SHA256"}
LONGEST = 2000          # nothing longer identifies anybody, and the normal forms are slow on a page of text


def _tox(value: str) -> Found | None:
    """A 76-character Tox ID holds a changeable part. Only the 64-character key identifies its owner."""
    return make("TOX_PK", value[:64]) if re.fullmatch(r"[0-9A-Fa-f]{76}|[0-9A-Fa-f]{64}", value) else None


def extract(text: str, limit: int = 2000) -> list[Found]:
    """Every identifier in a text, first seen first. A labelled value ("Jabber: ...") is taken at its word."""
    text = text[:2_000_000]
    found: dict[tuple[str, str], Found] = {}
    taken = bytearray(len(text))          # 1 where a character already belongs to an identifier

    def add(item: Found | None, span) -> None:
        if item:
            found.setdefault((item.type, item.norm), item)
            taken[span[0]:span[1]] = b"\1" * (span[1] - span[0])

    for m in _LABELLED.finditer(text):
        if len(m[2]) > LONGEST:
            continue
        kind, value = _LABELS[m[1].lower()], m[2].strip(".,;)")
        add(_tox(value) if kind == "TOX" else make(kind, value), m.span(2))
    for m in _TOX_INLINE.finditer(text):
        add(_tox(m[1]), m.span(1))
    for kind, pattern in _SHAPES:
        for m in pattern.finditer(text):
            if len(found) >= limit:
                break
            if m.end() - m.start() > LONGEST or 1 in taken[m.start():m.end()]:
                continue
            value = m[0].rstrip(".,;:!?")
            if kind == "TOX":
                item = _tox(value)
            elif kind == "EMAIL" and _XMPP_HOSTS.search(value.split("@", 1)[1]):
                item = make("JABBER", value)
            elif kind == "BTC_ADDR" and not (value.startswith("bc1") or any(c.isdigit() for c in value[1:])):
                item = None
            else:
                item = make(kind, value)
            if item or kind in _DIGESTS:
                add(item, m.span())
    return list(found.values())


def guess(line: str) -> list[Found]:
    """What a single pasted value could be. A bare 64-character key may be Tox."""
    found = extract(line)
    if re.fullmatch(r"\s*[0-9A-Fa-f]{64}\s*", line) and (tox := make("TOX_PK", line)):
        found.insert(0, tox)
    return found
