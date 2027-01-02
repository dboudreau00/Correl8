"""Finding identifiers in text, and the one form each is compared in.

The types and normal forms are NocTORnal's (`noctornal_ontology`), so a Tox key or a wallet reduces to the same value
in both. Beside them are Correl8's own, for chains and things NocTORnal does not know. A strong identifier points at one
holder. A weak one can be reused, recycled or shared, or is no account at all: a transaction or a file.
"""
from __future__ import annotations

import ipaddress
import re
import unicodedata
from dataclasses import dataclass, replace

from correl8 import checksums
from noctornal_ontology import SELECTOR_TYPES, SelectorType, normalise

TYPES = {t.key: t for t in SELECTOR_TYPES}
#: Everybody who has a file has its hash, so sharing one ties nobody to anybody.
HASHES = {"HASH_SHA256": "SHA-256", "HASH_SHA1": "SHA-1", "HASH_MD5": "MD5"}
TYPES |= {k: replace(TYPES[k], is_strong=False) for k in HASHES}
TYPES |= {key: SelectorType(key, label, strong, False, "correl8") for key, label, strong in (
    ("SOL_ADDR", "Solana address", True), ("LTC_ADDR", "Litecoin address", True), ("BCH_ADDR", "Bitcoin Cash address", True),
    ("LN_ADDR", "Lightning address", True),         # one account at one service, as an email address is
    ("LN_INVOICE", "Lightning invoice", False),     # a bill for one payment, often signed by a service for many customers
    ("ENS_NAME", "ENS name", False),                # expires, and is then anybody's
    ("TXID", "Transaction ID", False),              # something that happened between wallets
    ("WALLET", "Other wallet", False))}             # on a chain nothing is known of, where a slip cannot be caught
#: Where money can be, each with the chain it is on and, where there is no other, what is paid in.
WALLETS = {"BTC_ADDR": ("Bitcoin", "BTC"), "ETH_ADDR": ("Ethereum", ""), "TRON_ADDR": ("Tron", ""), "SOL_ADDR": ("Solana", ""),
           "XMR_ADDR": ("Monero", "XMR"), "LTC_ADDR": ("Litecoin", "LTC"), "BCH_ADDR": ("Bitcoin Cash", "BCH"),
           "LN_ADDR": ("Lightning", "BTC"), "LN_INVOICE": ("Lightning", "BTC"), "ENS_NAME": ("Ethereum", ""), "WALLET": ("", "")}
#: Types a person can add by hand, most used first.
OFFERED = ("TELEGRAM_ID", "TELEGRAM_USER", "TOX_PK", "JABBER", "SESSION_ID", "DISCORD_ID", "MATRIX_MXID", "THREEMA_ID",
           "SIGNAL_ACI", "ICQ", "EMAIL", "PHONE", "PGP_FPR", "FORUM_UID", "BTC_ADDR", "ETH_ADDR", "TRON_ADDR", "SOL_ADDR",
           "XMR_ADDR", "LTC_ADDR", "BCH_ADDR", "LN_ADDR", "LN_INVOICE", "ENS_NAME", "WALLET", "TXID", "DOMAIN", "ONION", "IPV4",
           "IPV6", "URL", "SOCIAL_URL", "HASH_SHA256", "HASH_SHA1", "HASH_MD5", "SSH_KEY", "WIRE_HANDLE", "SKYPE_ID")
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
    sure: bool = True           # False: 64 digits that nothing says what they are

    def as_dict(self) -> dict:
        return {"type": self.type, "value": self.value, "norm": self.norm, "strong": self.strong,
                "label": TYPES[self.type].display_name}


_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
#: What a compared form must look like. The normalisers only reduce a value: they never say it is not one, and a typing
#: slip kept as a strong identifier would match two strangers.
_VALID = {k: re.compile(p) for k, p in {
    "TOX_PK": r"[0-9A-F]{64}", "SESSION_ID": r"05[0-9a-f]{64}", "DISCORD_ID": r"\d{15,20}", "ICQ": r"\d{5,10}",
    "TELEGRAM_ID": r"[\w:-]*\d{4,}", "TELEGRAM_USER": r"[a-z]\w{3,31}", "THREEMA_ID": r"[*A-Z0-9][A-Z0-9]{7}",
    "JABBER": r"[^\s@]+@[^\s@]+", "EMAIL": r"(?=.{3,320}\Z)[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+", "MATRIX_MXID": r"@[^\s:]+:\S+",
    "SIGNAL_ACI": r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", "PHONE": r"\+?\d{7,15}", "PGP_FPR": r"[0-9A-F]{40}|[0-9A-F]{64}",
    "BTC_ADDR": rf"bc1[ac-hj-np-z02-9]{{25,87}}|[13][{_B58}]{{25,34}}", "ETH_ADDR": r"0x[0-9a-fA-F]{40}",
    "XMR_ADDR": rf"[48][{_B58}]{{94}}(?:[{_B58}]{{11}})?", "TRON_ADDR": rf"T[{_B58}]{{33}}",
    "ONION": r"(?:[a-z2-7]{56}|[a-z2-7]{16})\.onion", "DOMAIN": r"[^\s./]+(?:\.[^\s./]+)+", "HASH_MD5": r"[0-9a-f]{32}",
    "HASH_SHA1": r"[0-9a-f]{40}", "HASH_SHA256": r"[0-9a-f]{64}", "SKYPE_ID": r"(?:live:)?[\w.,:@+-]{5,}", "WIRE_HANDLE": r"@?[\w.-]{2,}"}.items()}
#: What people write where they have none. As a name it would be the same one on every contact block.
_NO_NAME = frozenset("""none null nil no nope nothing unknown empty deleted private hidden removed closed disabled unavailable n/a na - -- --- skype wire telegram jabber icq same ask soon
    request нет отсутствует удален скрыт""".split())
_BY_NAME = ("SKYPE_ID", "WIRE_HANDLE", "TELEGRAM_USER")
_DATED = re.compile(r"(?:19|20)\d\d[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}[-./]\d{1,2}[-./](?:19|20)\d\d")


def _valid(type_: str, norm: str) -> bool:
    if type_ in ("IPV4", "IPV6"):
        try:
            return ipaddress.ip_address(norm).version == int(type_[-1])
        except ValueError:
            return False
    return type_ not in _VALID or _VALID[type_].fullmatch(norm) is not None


# -- Correl8's own, and the sums that NocTORnal leaves to the application ----------------------------------------

#: What a wallet is written with in a link or a QR code. `bitcoincash:` is part of the address and stays.
_SCHEME = re.compile(r"(?i)^(?:bitcoin|ethereum|litecoin|monero|solana|tron|lightning):(?://)?")
_HEX64 = re.compile(r"(?:0[xX])?([0-9a-fA-F]{64})")
_LN_ADDR = re.compile(r"([a-z0-9._-]{1,64})(?:\+[a-z0-9._+-]{1,64})?@((?:[a-z0-9-]{1,63}\.){1,5}[a-z0-9-]{2,63})")
_OTHER = re.compile(r"([^\W\d_][\w .-]{1,30}?)\s*:\s*((?!//)[A-Za-z0-9][\w.:/+-]{5,199})")
#: Chains with a type of their own, which a wallet given as "other" is kept under after all.
_CHAINS = {"bitcoin": "BTC_ADDR", "btc": "BTC_ADDR", "ethereum": "ETH_ADDR", "eth": "ETH_ADDR", "tron": "TRON_ADDR", "trx": "TRON_ADDR",
           "solana": "SOL_ADDR", "sol": "SOL_ADDR", "monero": "XMR_ADDR", "xmr": "XMR_ADDR", "litecoin": "LTC_ADDR", "ltc": "LTC_ADDR",
           "bitcoin cash": "BCH_ADDR", "bitcoincash": "BCH_ADDR", "bch": "BCH_ADDR", "lightning": "LN_ADDR"}


def _txid(v: str) -> str | None:
    """The same transaction whether it was copied with its 0x or without. A Solana signature keeps its case."""
    m = _HEX64.fullmatch(v)
    return m[1].lower() if m else v if checksums.solana_signature(v) else None


def _ln_address(v: str) -> str | None:
    """Without the tag after a plus, which the service takes off as well (LUD-16)."""
    m = _LN_ADDR.fullmatch(v.lower())
    return m and f"{m[1]}@{m[2]}"


def _ens(v: str) -> str | None:
    name = unicodedata.normalize("NFKC", v).casefold()
    labels = name.split(".")
    fits = all(x and len(x) <= 63 and not any(c.isspace() or unicodedata.category(c) in ("Cc", "Cf", "Cn", "Co", "Cs") or c in "/@:,;\"'<>()" for c in x)
               for x in labels)
    return name if 2 <= len(labels) <= 6 and labels[-1] == "eth" and len(labels[-2]) >= 3 and fits else None


def _other(v: str) -> str | None:
    """A chain and an address on it, the chain folded, so that the same letters on two chains stay two wallets."""
    m = _OTHER.fullmatch(unicodedata.normalize("NFKC", v))
    return m and f"{' '.join(m[1].casefold().split())}:{m[2]}"


#: The compared form of Correl8's own types, or None when the value is not one.
_OWN = {"SOL_ADDR": lambda v: v if checksums.solana(v) else None, "LTC_ADDR": checksums.litecoin, "BCH_ADDR": checksums.cashaddr,
        "LN_ADDR": _ln_address, "LN_INVOICE": lambda v: v.lower() if checksums.invoice(v) else None, "ENS_NAME": _ens, "TXID": _txid,
        "WALLET": _other}
#: Whether a value of NocTORnal's types adds up.
_SUMS = {"BTC_ADDR": checksums.bitcoin, "TRON_ADDR": checksums.tron, "XMR_ADDR": checksums.monero,
         "ETH_ADDR": lambda v: checksums.ethereum(v if v[:2].lower() == "0x" else "0x" + v)}


def make(type_: str, value: str) -> Found | None:
    """One identifier in its compared form, or None when the value cannot be one: a slip in an address with a checksum, for one."""
    t = TYPES.get(type_)
    if t is None:
        return None
    if type_ == "WALLET" and (m := _OTHER.fullmatch(value.strip())) and (known := _CHAINS.get(" ".join(m[1].casefold().split()))):
        return make(known, m[2])
    if type_ in WALLETS and type_ != "WALLET":
        value = _SCHEME.sub("", value.strip(), count=1).partition("?")[0]        # a payment link's amount and label are not the address
    if type_ in _OWN:
        norm = _OWN[type_](value.strip())
        return Found(type_, value.strip(), norm, t.is_strong) if norm else None
    if type_ in _BY_NAME and value.strip().lstrip("@").removeprefix("live:").casefold().rstrip(".:,;") in _NO_NAME \
            or type_ == "PHONE" and _DATED.fullmatch(value.strip()):
        return None
    if type_ in _SUMS and not _SUMS[type_](value.strip()):
        return None
    try:
        norm = normalise(type_, value)
    except (ValueError, TypeError):
        return None
    return Found(type_, value.strip(), norm, t.is_strong) if norm and _valid(type_, norm) else None


_ADDRESS = re.compile(r"(?:([a-z][a-z0-9+.-]*)://)?(?:[^/@\s]*@)?(?:www\.)?((?:[\w-]+\.)*[\w-]+)\.?(?::(\d{1,5}))?(?:[/?#]\S*)?")


def forum_key(name: str) -> str:
    """A forum's name as compared: case, width and spacing folded. Of an address it is the host, with its port unless that is the usual one. The rest of the address is
    passed over, since people paste a page of the forum: two boards under one host need names. `forum_key` in the database (0030) does the same."""
    text = " ".join(unicodedata.normalize("NFKC", name or "").split()).lower()
    m = _ADDRESS.fullmatch(text)
    if m is None or not (m[1] or "." in m[2]):
        return text
    return m[2] + (f":{m[3]}" if m[3] not in (None, "80", "443") else "")


def on_forum(found: Found, forum: str) -> Found:
    """A forum's user ID as compared. 4242 on one forum is not 4242 on another, so the forum is part of it (0029 and 0030 do the same)."""
    name = forum_key(forum)
    return replace(found, norm=f"{name} {found.norm}") if found.type == "FORUM_UID" and name else found


def handle(value: str) -> str:
    """A handle as compared: case, width and spacing folded."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip().lstrip("@").lower()


_LABELS = {"jabber": "JABBER", "xmpp": "JABBER", "jid": "JABBER", "icq": "ICQ", "threema": "THREEMA_ID", "tox": "TOX",
           "session": "SESSION_ID", "matrix": "MATRIX_MXID", "element": "MATRIX_MXID", "signal": "SIGNAL_ACI",
           "discord": "DISCORD_ID", "telegram id": "TELEGRAM_ID", "tg id": "TELEGRAM_ID", "telegram": "TELEGRAM_USER",
           "tg": "TELEGRAM_USER", "wire": "WIRE_HANDLE", "skype": "SKYPE_ID", "phone": "PHONE", "email": "EMAIL",
           "mail": "EMAIL", "btc": "BTC_ADDR", "xmr": "XMR_ADDR", "monero": "XMR_ADDR", "eth": "ETH_ADDR", "uid": "FORUM_UID",
           "trx": "TRON_ADDR", "tron": "TRON_ADDR", "sol": "SOL_ADDR", "solana": "SOL_ADDR", "ltc": "LTC_ADDR", "litecoin": "LTC_ADDR",
           "bch": "BCH_ADDR", "bitcoin cash": "BCH_ADDR", "ens": "ENS_NAME", "lightning": "LN_ADDR", "ln": "LN_ADDR", "tx": "TXID",
           "txid": "TXID", "tx hash": "TXID", "transaction": "TXID", "transaction hash": "TXID", "sha256": "HASH_SHA256",
           "sha-256": "HASH_SHA256", "sha1": "HASH_SHA1", "sha-1": "HASH_SHA1", "md5": "HASH_MD5"}
#: Possessive, so that a label with a page of spaces after it is read once and not once for every way to share them out.
#: Never across the end of a line: an empty field is empty, and the next line is its own.
_LABELLED = re.compile(rf"(?im)^[^\w\n]{{0,20}}({'|'.join(sorted(_LABELS, key=len, reverse=True))})[^\S\n]*+(?:id[^\S\n]*+)?[:=\-–][^\S\n]*+(\S+)")
#: In this order: a longer or more specific shape claims its text before a shorter one can.
_SHAPES = [(t, re.compile(p)) for t, p in (
    ("PGP_FPR", r"\b(?:[0-9A-Fa-f]{4}[ \u00a0]{1,2}){9}[0-9A-Fa-f]{4}\b"),
    ("TOX", r"\b[0-9A-Fa-f]{76}\b"),
    ("SESSION_ID", r"\b05[0-9a-fA-F]{64}\b"),
    ("TXID", r"\b0x[0-9a-fA-F]{64}\b"),
    ("LN_INVOICE", r"\b(?:ln(?:bcrt|bc|tbs|tb)[0-9a-z]{110,1990}|LN(?:BCRT|BC|TBS|TB)[0-9A-Z]{110,1990})\b"),
    ("URL", r"\bhttps?://[^\s<>\"'\)\]]+"),
    ("ONION", r"\b[a-z2-7]{56}\.onion\b"),
    ("MATRIX_MXID", r"(?<!\S)@[a-z0-9._=/-]{1,64}:[a-z0-9.-]+\.[a-z]{2,24}\b"),
    ("EMAIL", r"\b[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,4}\b"),
    ("ENS_NAME", r"(?i)(?<![\w@.-])(?:[a-z0-9_-]{1,63}\.){1,4}eth(?![\w-]|\.\w)"),
    ("ETH_ADDR", r"\b0x[0-9a-fA-F]{40}\b"),
    ("XMR_ADDR", rf"\b(?:4[{_B58}]{{105}}|[48][{_B58}]{{94}})\b"),
    ("TXID", rf"\b[{_B58}]{{80,88}}\b"),           # a Solana signature
    ("BCH_ADDR", r"\b(?:bitcoincash:)?[qp][ac-hj-np-z02-9]{41}\b"),
    ("LTC_ADDR", rf"\bltc1[ac-hj-np-z02-9]{{25,59}}\b|\b[LM][{_B58}]{{25,34}}\b"),
    ("BTC_ADDR", rf"\bbc1[ac-hj-np-z02-9]{{25,59}}\b|\bBC1[AC-HJ-NP-Z02-9]{{25,59}}\b|\b[13][{_B58}]{{25,34}}\b"),
    ("TRON_ADDR", rf"\bT[{_B58}]{{33}}\b"),
    # Any 32 bytes are a Solana key, so it has to stand alone and look like one: part of a longer token is none.
    ("SOL_ADDR", rf"(?<![\w+/=.-])(?=\S{{0,43}}[a-z])(?=\S{{0,43}}[A-Z])(?=\S{{0,43}}\d)[{_B58}]{{32,44}}(?![\w+/=-])"),
    ("HASH_SHA256", r"\b[0-9a-fA-F]{64}\b"),
    ("PGP_FPR", r"\b[0-9A-F]{40}\b"),
    ("HASH_SHA1", r"(?<![\w-])(?=\d{0,39}[a-f])(?=[a-f]{0,39}\d)[0-9a-f]{40}(?![\w-])"),
    ("HASH_MD5", r"(?<![\w-])(?=\d{0,31}[a-fA-F])(?=[a-fA-F]{0,31}\d)(?:[0-9a-f]{32}|[0-9A-F]{32})(?![\w-])"),
    ("IPV4", r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
    ("TELEGRAM_USER", r"(?<![\w@/.])@[A-Za-z]\w{4,31}\b"))]
#: "Tox" just before a bare key says what it is. Without that word 64 digits are as likely a file hash.
_TOX_INLINE = re.compile(r"(?i)\btox(?:\s?(?:id|key|chat))?\W{1,4}([0-9a-f]{76}|[0-9a-f]{64})\b")
#: The same for a transaction and for a Lightning address.
_TX_INLINE = re.compile(r"(?i)\b(?:tx|txn|txid|tx[\s_-]?(?:id|hash)|transaction(?:[\s_-]?(?:id|hash))?)(?:\sis)?\W{1,4}((?:0x)?[0-9a-f]{64})\b")
_LN_INLINE = re.compile(r"(?i)\b(?:lightning|ln)(?:\s?(?:address|wallet))?(?:\sis)?\W{1,4}([a-z0-9._+-]{1,64}@(?:[a-z0-9-]{1,63}\.){1,5}[a-z]{2,24})\b")
#: Services whose names at a host are Lightning addresses, and not mailboxes.
_LN_HOSTS = re.compile(r"(?i)(?:^|\.)(?:walletofsatoshi\.com|getalby\.com|strike\.me|zbd\.gg|blink\.sv|coinos\.io|ln\.tips|lnaddress\.\w+)$")
#: Words near 64 digits that say they are a payment, or a file.
_PAID = re.compile(r"(?i)\b(?:tx|txn|paid|pays|pay|payment|sent|send|transfer\w*|deposit\w*|withdr\w+|block|btc|eth|usdt|usdc|trx|ltc|bch|xmr|confirmations?)\b")
_FILE = re.compile(r"(?i)\b(?:sha\W?\d*|hash(?:es)?|files?|samples?|malware|payload|loader|dropper|binary|build|checksum|\w+\.(?:exe|dll|zip|js|ps1|bin|elf|apk|docm?|xlsm?))\b")
_NAMED = re.compile(r"(?i)\bsha\W?256\W*$")
_XMPP_HOSTS = re.compile(r"(?i)(jabber|xmpp|exploit\.im|thesecure\.biz|omemo|conversations\.im|jabb)")
_DIGESTS = set(HASHES)
_COSTLY = 2000          # sums that take a while to check, in one text. A page of them would hold up everybody else
LONGEST = 2000          # nothing longer identifies anybody, and the normal forms are slow on a page of text


def _tox(value: str) -> Found | None:
    """A 76-character Tox ID holds a changeable part. Only the 64-character key identifies its owner."""
    return make("TOX_PK", value[:64]) if re.fullmatch(r"[0-9A-Fa-f]{76}|[0-9A-Fa-f]{64}", value) else None


def readings(found: Found) -> list[Found]:
    """What 64 digits may be when nothing says: the likeliest first. Anything else is what it is."""
    if found.sure:
        return [found]
    return [found, *(replace(x, sure=False) for t in ("TXID", "HASH_SHA256") if t != found.type and (x := make(t, found.value)))]


def _digits(text: str, m) -> Found | None:
    """64 digits nothing names. Money talk before or after them makes a transaction likelier than a file."""
    near = text[max(0, m.start() - 120):m.start()] + " " + text[m.end():m.end() + 60]
    found = make("TXID" if _PAID.search(near) and not _FILE.search(near) else "HASH_SHA256", m[0])
    return found if found is None or _NAMED.search(text[max(0, m.start() - 12):m.start()]) else replace(found, sure=False)


def extract(text: str, limit: int = 2000) -> list[Found]:
    """Every identifier in a text, first seen first. A labelled value ("Jabber: ...") is taken at its word."""
    return extract_all(text, limit)[0]


def extract_all(text: str, limit: int = 2000) -> tuple[list[Found], list[str]]:
    """(the identifiers, the kinds of which there were more than are kept). The limit is for each kind: a page of links must not hide a wallet."""
    text = text[:2_000_000]
    costly, more, count = 0, {}, {}
    found: dict[tuple[str, str], Found] = {}
    taken = bytearray(len(text))          # 1 where a character already belongs to an identifier

    def add(item: Found | None, span) -> None:
        if item:
            if (item.type, item.norm) not in found:
                if count.get(item.type, 0) >= limit:
                    more[item.type] = True
                    return
                count[item.type] = count.get(item.type, 0) + 1
                found[item.type, item.norm] = item
            taken[span[0]:span[1]] = b"\1" * (span[1] - span[0])

    for m in _LABELLED.finditer(text):
        if len(m[2]) > LONGEST:
            continue
        kind, value = _LABELS[m[1].lower()], m[2].strip(".,;)")
        add(_tox(value) if kind == "TOX" else make("LN_INVOICE", value) or make(kind, value) if kind == "LN_ADDR" else make(kind, value), m.span(2))
    for m in _TOX_INLINE.finditer(text):
        add(_tox(m[1]), m.span(1))
    for inline, kind in ((_TX_INLINE, "TXID"), (_LN_INLINE, "LN_ADDR")):
        for m in inline.finditer(text):
            if 1 not in taken[m.start(1):m.end(1)]:
                add(make(kind, m[1]), m.span(1))
    for kind, pattern in _SHAPES:
        for m in pattern.finditer(text):
            if kind in more:
                break
            if m.end() - m.start() > LONGEST or 1 in taken[m.start():m.end()]:
                continue
            value = m[0].rstrip(".,;:!?")
            if kind == "TOX":
                item = _tox(value)
            elif kind == "EMAIL" and _XMPP_HOSTS.search(value.split("@", 1)[1]):
                item = make("JABBER", value)
            elif kind == "EMAIL" and _LN_HOSTS.search(value.split("@", 1)[1]):
                item = make("LN_ADDR", value)
            elif kind == "HASH_SHA256":
                item = _digits(text, m)
            elif kind == "XMR_ADDR" or kind == "ETH_ADDR" and value[2:] not in (value[2:].lower(), value[2:].upper()):
                costly += 1
                if costly > _COSTLY:
                    more[kind] = True
                    break
                item = make(kind, value)
            elif kind == "BTC_ADDR" and not (value[:3].lower() == "bc1" or any(c.isdigit() for c in value[1:])):
                item = None
            else:
                item = make(kind, value)
            if item or kind in _DIGESTS:
                add(item, m.span())
    return list(found.values()), [TYPES[k].display_name for k in more]


def guess(line: str) -> list[Found]:
    """What a single pasted value could be. A bare 64-character key may be Tox."""
    found = [x for f in extract(line) for x in readings(f)]
    if re.fullmatch(r"\s*[0-9A-Fa-f]{64}\s*", line) and (tox := make("TOX_PK", line)):
        found.insert(0, tox)
    return found
