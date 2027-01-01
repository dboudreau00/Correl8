# Money: whose wallet, what was paid, and what a SOC can match on

Closes issues 8 and 9. Migration `0025_money.sql`, modules `checksums.py`, `ownership.py`, `payments.py`, `paste.py`, `indicators.py`, routes in `api/money.py`.

## For whom, and what it does

A blockchain investigator writes down who paid whom, with the transaction, without calling an exchange's address the actor's. A CTI
analyst hands techniques and indicators to another system without typing them again.

- **More kinds of identifier.** Solana, Litecoin, Bitcoin Cash, Lightning invoices and addresses, ENS names, transaction ids, file hashes, and
  "other wallet" with the chain in front (`Cardano:addr1...`). Each is recognised in text, checked, and reduced to one form. Correl8's own types sit
  beside NocTORnal's in `identifiers.py`; the vendored copy is not touched.
- **Whose it is.** An identifier on a profile is the actor's own, or belongs to an exchange, a mixer, a payment service, another person or somebody
  else, with a name where it is known. A label ("cluster") can be given to a set of them, filtered by and printed.
- **Payments.** From an identifier to an identifier, with amount, asset, chain, transaction, time in UTC, a note and the evidence.
- **ATT&CK technique ids** on capability claims, **STIX indicators** and **Export indicators (CSV)**.

## Strong and weak

Strong means "points at one holder", and two actors sharing one are suggested as linked.

| Strong | Weak, and why |
|---|---|
| Solana, Litecoin and Bitcoin Cash addresses: one key or script behind each | ENS name: it expires, and somebody else can register it |
| Lightning address: one account at one service, like an email address | Lightning invoice: a bill for one payment, often signed by a wallet service for many customers |
| | Transaction id: an event between wallets, not anybody's account |
| | File hash: everybody who has the file has the hash |
| | Other wallet: nothing about the chain is known, so a slip cannot be caught, and on some chains one address serves many customers |

Checksums are real: Base58Check, Bech32 and Bech32m (BIP 173, 350), CashAddr, Monero's Keccak checksum, EIP-55 where an Ethereum address has mixed
case, and 32 bytes for a Solana key. A value that fails is not recognised in text and is refused in a form. 64 digits alone on a line can be a Tox
key, a file hash or a transaction. All three are offered, marked `unsure`, and a person says which.

## What is stored

- `account.held_by`, `holder`, `cluster`. **The database refuses a strong identifier that is not the actor's own** (`CHECK`), and every rule that
  counts or links asks for `strong`. So it cannot lift the ceiling on naming a person, raise a shared-identifier alert, or match an import.
- `payment` and `payment_item`. A payment belongs to the profile it was recorded on, and rests on that profile's items.
- `claim.techniques`.

The two ends of a payment are identifiers, not profiles. Who holds them is looked up when it is read, for that reader. So a wallet that gets a
profile later joins its payments by itself, and merging or splitting profiles needs nothing more than moving the identifiers.

## Who may do what

Writing needs write access to the profile it is recorded on. A payment is read by whoever may open that profile and is cleared for the payment's
label, which is never below the profile, the other holders its author could see, and its evidence. Every change is in the ledger.

## What could go wrong, and how it is refused

- **A closed profile is given away.** An end is named only to a reader who may open the profile that holds it; to others it is a bare address,
  exactly as if nobody held it. A payment is never hidden because of who holds an end, or anybody could test addresses by recording one.
  Recording a payment on a page that more people can open than the other holder's page is refused, with the page to use.
- **Something nobody checked counts.** A payment without an accepted item is shown on its page as not counting yet, is marked so in its CSV, and is
  left out of the network, versions, reports and STIX. Nothing Correl8 exported can support one (trigger). Ruling the item out marks the reports superseded.
- **A report goes on saying that a wallet is the actor's.** Saying that it belongs to somebody else, or changing a payment, marks every report whose
  version holds it superseded, and the version can no longer be used.
- **Two people get the same wrong answer twice.** An address already marked as somebody else's on a profile the reader may open is offered with that
  holder when it is pasted again.
- **An export carries more than its reader may see.** CSV is built from what that person's page shows, each row with its TLP label. STIX keeps its
  ceiling of TLP:AMBER.
- **Slow input.** Identifiers over 2,000 characters are not read, and a text gets a fixed number of the costly checks.

## Left out, on purpose

- No lookup on any chain or at any block explorer: that is an outbound request about a case, and an address alone is not proof of a holder.
- No grade on a payment. That the value moved is on the chain; whose the wallets are is said, and graded, on the profiles.
- No exchange rates, no balances, no automatic clustering. A cluster is a label a person gives.
- The ATT&CK catalogue is not bundled, so an id is checked by its shape and printed without its title.
- STIX has no object for a transaction id or an invoice. A payment carries its transaction id; an id that is only an identifier is left out and counted.
- Full ENS normalisation (ENSIP-15) needs large tables. Names are folded by Unicode compatibility and case.
