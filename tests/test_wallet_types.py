"""Every kind of wallet, transaction and file hash: recognised, checked, and reduced to one form."""
from __future__ import annotations

import time

import pytest
import wallets

from correl8 import checksums
from correl8 import identifiers as ids

#: Each as somebody would paste it, with its type.
GOOD = {"BTC_ADDR": [wallets.btc(), wallets.btc_taproot(), wallets.btc_old(), wallets.btc_old(script=True), wallets.btc().upper()],
        "ETH_ADDR": [wallets.eth(), wallets.eth().lower()], "TRON_ADDR": [wallets.tron()], "SOL_ADDR": [wallets.sol()],
        "XMR_ADDR": [wallets.xmr(), wallets.xmr(prefix=42), wallets.xmr(prefix=19)],
        "LTC_ADDR": [wallets.ltc(), wallets.ltc_old(), wallets.ltc_old(version=0x32)],
        "BCH_ADDR": [wallets.bch(), wallets.bch(script=True), wallets.bch().removeprefix("bitcoincash:")],
        "LN_INVOICE": [wallets.invoice(), wallets.invoice(amount="").upper()], "TXID": ["0x" + wallets.txid(), wallets.sol_signature()]}


def kinds(text: str) -> list[str]:
    return [f.type for f in ids.extract(text)]


# -- the formats, against the vectors in their specifications --------------------------------------------------

def test_keccak_is_the_one_ethereum_uses():
    assert checksums.keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    assert checksums.keccak256(b"x" * 135) != checksums.keccak256(b"x" * 136) != checksums.keccak256(b"x" * 137)


def test_capitals_in_an_ethereum_address_are_its_checksum():
    """Compared once with the examples in ERC-55, which are addresses somebody holds and so are not kept here."""
    address = wallets.eth()
    at = next(i for i, c in enumerate(address) if i > 1 and c.isalpha())
    assert checksums.ethereum(address) and checksums.ethereum(address.lower()) and checksums.ethereum("0x" + address[2:].upper())
    assert not checksums.ethereum(address[:at] + address[at].swapcase() + address[at + 1:])


@pytest.mark.parametrize("address, fits", [
    ("tb1qrp33g0q5c5txsp9arysrx4k6zdkfs4nce4xj0gdcccefvpysxf3q0sl5k7", True), ("tb1pqqqqp399et2xygdj5xreqhjjvcmzhxw4aywxecjdzew6hylgvsesf3hn0c", True),
    ("TB1QQQQQP399ET2XYGDJ5XREQHJJVCMZHXW4AYWXECJDZEW6HYLGVSESRXH6HY", True),
    ("tc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vq5zuyut", False), ("tb1z0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqglt7rf", False),
    ("tb1q0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vq24jc47", False), ("tb1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vq47Zagq", False),
    ("tb1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vpggkg4j", False)])
def test_the_test_network_vectors_of_bip_350(address, fits):
    assert checksums.segwit(address, "tb") is fits


@pytest.mark.parametrize("address", ["bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqh2y7hd", "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kemeawh",
                                     "BC130XLXVLHEMJA6C4DQV22UAPCTQUPFHLXM9H8Z3K2E72Q4K9HCZ7VQ7ZWS8R", "bc1pw5dgrnzv", "bc1gmk9yu",
                                     "BC1QR508D6QEJXTDG4Y5R3ZARVARYV98GJ9P", "bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7v07qwwzcrf",
                                     "bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7v8n0nx0muaewav253zgeav"])
def test_what_bip_350_calls_invalid_is_refused(address):
    assert not checksums.segwit(address, "bc") and ids.make("BTC_ADDR", address) is None


@pytest.mark.parametrize("text, constant", [("A1LQFN3A", checksums.BECH32M), ("abcdef1l7aum6echk45nj3s0wdvt2fg8x9yrzpqzd3ryx", checksums.BECH32M),
                                            ("split1checkupstagehandshakeupstreamerranterredcaperredlc445v", checksums.BECH32M), ("A12UEL5L", checksums.BECH32)])
def test_the_checksum_vectors_of_bech32(text, constant):
    assert checksums.bech32(text)[2] == constant and checksums.bech32(text[:-1] + ("q" if text.islower() else "Q")) is None


def test_the_vectors_of_cashaddr():
    held = bytes.fromhex("F5BF48B397DAE70BE82B3CCA4793F8EB2B6CDAC9")
    assert checksums.cashaddr_encode(1, held, "bchtest") == "bchtest:pr6m7j9njldwwzlg9v7v53unlr4jkmx6eyvwc0uz5t"
    assert checksums.cashaddr_encode(1, held, "pref") == "pref:pr6m7j9njldwwzlg9v7v53unlr4jkmx6ey65nvtks5"
    assert checksums.cashaddr("bitcoincash:qpzry9x8gf2tvdw0s3jn54khce6mua7lcw20ayyn") is None, "it adds up and holds no hash"


# -- making one ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind, address", [(k, a) for k, rows in GOOD.items() for a in rows])
def test_each_is_recognised_and_a_slip_is_refused(kind, address):
    assert kinds(f"He said to use {address}, please.") == [kind]
    assert ids.make(kind, f" {address} ").type == kind
    if kind != "TXID" and address != wallets.eth().lower():
        bad = wallets.slip(address) if kind != "SOL_ADDR" else address[:-4]
        assert ids.make(kind, bad) is None and kind not in kinds(f"He said to use {bad}, please.")


def test_one_wallet_has_one_form():
    script, key = wallets.ltc_old(version=0x05), wallets.bch()
    same = [("LTC_ADDR", script, wallets.ltc_old(version=0x32)), ("BCH_ADDR", key, key.removeprefix("bitcoincash:").upper()),
            ("BCH_ADDR", key, wallets.btc_old()), ("BTC_ADDR", wallets.btc(), "bitcoin:" + wallets.btc().upper() + "?amount=0.1"),
            ("ETH_ADDR", wallets.eth(), wallets.eth().lower()), ("TXID", wallets.txid(), "0x" + wallets.txid().upper()),
            ("LN_ADDR", "some__body@pay.example.test", "Some__Body+tips@pay.example.test"), ("ENS_NAME", "quiet__harbour.eth", "Quiet__Harbour.ETH"),
            ("LN_INVOICE", wallets.invoice(), "lightning:" + wallets.invoice().upper()), ("WALLET", "Cardano: addr1invented0000", "cardano:addr1invented0000")]
    for kind, a, b in same:
        assert ids.make(kind, a).norm == ids.make(kind, b).norm, kind
    assert ids.make("WALLET", "Cardano:addr1invented0000").norm != ids.make("WALLET", "Polkadot:addr1invented0000").norm
    assert ids.make("WALLET", "cardano:addr1Invented").norm != ids.make("WALLET", "cardano:addr1invented").norm, "case may matter on that chain"


def test_another_wallet_needs_its_chain_and_a_known_one_is_kept_as_what_it_is():
    for bad in ("addr1invented0000", ": addr1invented0000", "https://example.test/x", "Cardano:", "Cardano: a b c d e f"):
        assert ids.make("WALLET", bad) is None
    found = ids.make("WALLET", f"Bitcoin: {wallets.btc()}")
    assert (found.type, found.strong) == ("BTC_ADDR", True)
    assert ids.make("WALLET", f"btc:{wallets.slip(wallets.btc())}") is None, "so a slip is caught after all"


def test_only_what_points_at_one_holder_is_strong():
    strong = {k for k in (*ids.WALLETS, "TXID", *ids.HASHES) if ids.TYPES[k].is_strong}
    assert strong == {"BTC_ADDR", "ETH_ADDR", "TRON_ADDR", "SOL_ADDR", "XMR_ADDR", "LTC_ADDR", "BCH_ADDR", "LN_ADDR"}
    assert not ids.make("HASH_SHA256", wallets.sha256()).strong and not ids.make("TXID", wallets.txid()).strong
    assert set(ids.WALLETS) | set(ids.HASHES) | {"TXID"} <= set(ids.OFFERED)


@pytest.mark.parametrize("name", ["ab.eth", ".eth", "quiet harbour.eth", "quiet.test", "a@b.eth", "x\u200by__z.eth"])
def test_what_is_not_an_ens_name(name):
    assert ids.make("ENS_NAME", name) is None


# -- in text ---------------------------------------------------------------------------------------------------

def test_a_paragraph_of_money():
    """What a tester pasted, with every address invented: nothing in it was recognised but Bitcoin, Ethereum, Monero and Tron."""
    text = f"""On 3 Nov 2026 at 14:22 UTC ledger__moth sent 0.4821 BTC from {wallets.btc('moth')} to {wallets.btc_old('crew')} in txid {wallets.txid('first')}.
    Then USDT went from {wallets.tron('moth')} to an Example Exchange deposit address {wallets.tron('exchange')}, and 12 SOL to {wallets.sol('crew')}.
    Small change: {wallets.ltc('crew')} and {wallets.ltc_old('crew')}, {wallets.bch('crew')}, {wallets.eth('crew')} (also quiet__harbour.eth),
    {wallets.xmr('crew')}, the invoice {wallets.invoice('crew')} and the Lightning address some__body@pay.example.test."""
    assert sorted(kinds(text)) == sorted(["BTC_ADDR", "BTC_ADDR", "TXID", "TRON_ADDR", "TRON_ADDR", "SOL_ADDR", "LTC_ADDR", "LTC_ADDR", "BCH_ADDR",
                                          "ETH_ADDR", "ENS_NAME", "XMR_ADDR", "LN_INVOICE", "LN_ADDR"])
    assert all(f.sure for f in ids.extract(text))


def test_hashes_in_a_report_are_read():
    sha1, md5 = "a1" * 20, "b2" * 16
    assert kinds(f"SHA-256: {wallets.sha256()}\nSHA1 {sha1}\nMD5: {md5}") == ["HASH_SHA256", "HASH_MD5", "HASH_SHA1"]
    assert kinds("FACE" * 10) == ["PGP_FPR"] and kinds(f"v{md5}") == [] and kinds(f"id-{md5}") == []


def test_64_digits_that_nothing_names_are_not_decided():
    paid, file = (ids.extract(t.format(wallets.txid()))[0] for t in ("He paid in {} that day", "The loader was {}"))
    assert (paid.type, file.type) == ("TXID", "HASH_SHA256") and not paid.sure and not file.sure
    assert [f.type for f in ids.readings(paid)] == ["TXID", "HASH_SHA256"] and not any(f.sure for f in ids.readings(paid))
    for said in ("sha256 {}", "txid {}", "tx: 0x{}", "Transaction hash is: {}"):
        assert ids.extract(said.format(wallets.txid()))[0].sure, said
    assert {f.type for f in ids.guess(wallets.txid())} == {"TOX_PK", "TXID", "HASH_SHA256"}


@pytest.mark.parametrize("text", ["a" * 44, "QmYwAPJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWWErr", "AbCdEf1234567890AbCdEf1234567890AbCdEf123456=", "lnbc1short",
                                  "the method of eth", "name.eth.example.test", "Ltd1234567890"])
def test_what_only_looks_like_money(text):
    assert kinds(text) in ([], ["DOMAIN"])


def test_a_page_of_addresses_that_do_not_add_up_does_not_hold_anybody_up():
    start = time.perf_counter()
    for bad in ("0x" + "aB" * 20 + " ", "4" + "A" * 94 + " ", "lnbc1" + "q" * 1500 + " ", "AbC1" * 11 + " ", "L" + "z" * 33 + " ", "q" * 42 + " "):
        ids.extract(bad * (1_500_000 // len(bad)))
    assert time.perf_counter() - start < 25
