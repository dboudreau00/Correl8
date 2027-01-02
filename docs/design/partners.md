# Sharing between firms

Several firms run Correl8, each its own. They want to put what they know about one actor side by side, take what is useful from each other, say what
they think is wrong, and never lose their own judgement. This note says how that works and what it must never do.

## For whom, and the words

An **administrator** connects firms in the API access console. An **analyst** shares a profile, compares, takes, denies and answers. A **partner** is
another firm with its own Correl8. A **thread** is one subject as two firms see it. A **state** is everything one side says on a thread at one moment:
numbered, signed, and never changed afterwards.

## The one rule

**What a partner says never changes a profile.** It is kept beside the profiles until a person here takes it, entry by entry. If firm B says that firm A's
profile is not adequate, A reads the reason, keeps its own copy, and B is told that it did. There is no message that overwrites, merges or deletes anything.

The database holds this, not only the code. Every transaction that serves a partner runs with `correl8.partner` set, and triggers on the tables of a
profile (`profile`, `alias`, `account`, `item`, `claim`, `event`, `relationship`, `payment` and what hangs on them) refuse every change while it is set.

## Off until the firm allows it

Sharing is off on every installation, new or upgraded. Nothing starts it but a person who answers for the firm, in two steps that are both off by default:

1. **The firm.** Only the **master administrator** turns sharing on, with a fresh code. Until then nobody can invite or join, no call is made, and the address a
   partner would call answers that there is nothing there. Turning it off stops every connection at once. What was shared stays, and turning it on again goes on.
2. **Each partner.** When an administrator makes the key for a firm, or joins with one, they choose **which actors and groups** it may carry and **up to which
   label**. Both start empty. Without a label Correl8 can receive from the firm and sends it nothing, not even an answer. Without a profile it can answer, and sends
   nothing of ours.

A group can be chosen alone, or **with its members**: the actors with an accepted tie to it that has not ended, as the product counts members everywhere, also those
who join later. **Every profile** has to be chosen expressly. The choice can be changed in the console at any time. Taking a profile off holds back what was released
and not yet fetched, and a withdrawal still goes out.

After that each profile is still released by hand. The database holds both steps: a state cannot be written while either says no. Whether a state holds anything of
ours it reads from the signed bytes, and takes nobody's word for it.

## Connecting

There is no server in the middle. Each pair of firms connects, and each firm sees only its own connections.

1. A's administrator presses **Connect a firm**. Correl8 makes an **invitation** (A's address, A's key fingerprint and an access token) and, apart from it, a
   **shared secret** of 160 bits. Both are shown once. They go to B by two different channels, and lapse after seven days.
2. B's administrator pastes both. B's Correl8 calls A. The answer can only come from somebody who holds the secret, so a false invitation fails here. In the same
   exchange both sides make a one-time key (X25519). Each signs its own signing key, the other's, both one-time keys and the address, so nobody can stand in between
   with an invitation that was passed on.
3. **Both** administrators compare the other's fingerprint by another channel, and each presses **Confirm**. Until both have, nothing flows.

The token says which connection a call belongs to. The secret is never sent, and after joining it opens nothing: what the two sides keep is made from it and from the
one-time keys, which are thrown away. From that come two keys, one for each direction, and every call and every answer is sealed with AES-256-GCM over the path, the time and a number used once. That is on top of HTTPS, which is required: a proxy that opens
TLS on the way still reads nothing. A call more than five minutes off, or seen before, is refused.

States are also signed with the installation's signing key, the one on its reports, and the other side pins that key when it connects. If it changes, nothing is
accepted until an administrator has compared the new fingerprint. That holds for a renewal too: a key that was compared is never replaced by one that was not. Every
call proves that the caller holds the key it signs with.

A firm that lost its key and connects anew looks like any other. Nobody can read off the keys that it is the one from before, since somebody who only says so looks the same. So an administrator
says it, with **Was here before**: what was shared goes on, and the two keys count as one source.

**Renew** makes a new token and secret for the same connection. **Pause** stops both directions. **End** destroys the token and the secret here; what was shared stays.

### Only one side has to be reachable

One call carries both directions: the caller sends what it has to say and gets what the other has to say. A firm that nobody can call from outside
connects by joining and calls every five minutes. Two firms that are both closed from outside cannot connect.

## What leaves

Nothing leaves by itself. An analyst who may change the profile chooses the entries and the partners, sees exactly what will be sent, and releases it with a
fresh code. A change made here later is not sent: the thread says that ours has moved on.

| Never leaves | Why |
|---|---|
| TLP:RED and TLP:AMBER+STRICT | Their labels say so |
| Behaviour, ideology and motivation, attribution, real identity | They say who somebody is or what they believe, and are for named people in this firm |
| A profile that was not chosen for this connection | Chosen by an administrator when the key is made, and changed in the console |
| Anything above the most this connection may carry | Set by an administrator for each partner: nothing at first, TLP:AMBER at most |
| The evidence itself, notes, tasks, reasons for a grade, names of our people, case references | A claim goes with its grade and with how many sources it has, in numbers |
| A tie to a profile that only named people may open | Its name would give the case away |
| What another partner told us under TLP:AMBER | It was told to us, not to them. Under TLP:GREEN or CLEAR it may be passed on, with where it began |

Only the owner of a restricted profile can share it. Branding pictures are sent as the copy Correl8 made without hidden data, never as the original.

## What arrives

A state is checked before it is kept: signature, number, label, sizes, and every entry against its own shape. Identifiers are read again here, so a partner
cannot make two things look alike by what it calls them. Text is shown as hostile text, like all text from outside.

What one partner can store here in a day is limited, in new threads, in statements and in bytes, because what is kept is never deleted. Pictures go through the confined reader, and
only the copy it makes is ever shown. Declining a share deletes its pictures.

It then waits on the **Sharing** page. What looks like a profile here (a strong identifier, a name, an alias in common) is **flagged**, and only to people who
may open that profile. The partner never learns whether there was a match. The owner of a matching profile gets an alert.

## The workspace

One row for each entry, one column for each firm. An entry that only they have can be **added to ours** or **denied** with a reason. One that only we have can be **offered**.
Where the two say different things, both stand side by side, and adding theirs never removes ours. Statements on the profile as a whole are **Adequate** or **Not
adequate**, with a reason.

Every decision carries the number of the statement that was on the screen. If the partner has sent something since, nothing happens and the page says so: nobody
accepts words they have not read.

What we answer is sent when somebody presses Send, never before. Until then the share stays on the list, marked **Not sent**. The other side sees which of its entries were added and which were denied, and why. An
objection to ours asks for an answer: change it yourself, or **Keep ours**. That is remembered, sent, and not asked again unless the objection changes.

The preview marks what is new to them and lists what they will no longer have from us. A share we closed stays closed, whatever they send, until somebody here opens it again.

## Taking something in

An entry that is taken becomes ours, and rests on a text that says who told us what and when. That text is a possible, like any other material, until somebody
judges it, and it cannot be deleted while the entry that rests on it is there. Nothing of ours is replaced unless somebody chooses **Use theirs** for that one entry. A claim comes in **without a grade**: the partner's grade is written in the text, and ours has to be earned here.

**One origin counts once.** Each entry carries the firm it began with. Everything that began with one firm shares one source group here, whoever passed it on. So if A tells B,
and B tells C, and A tells C as well, C has one source and not two. Something that began with us comes back marked as ours and cannot be taken as support.

Where an entry began is believed only when the firm it names told us the same itself. Told of another profile it does not count either. Otherwise it counts as the word of whoever sent it. A firm stays one source after it changes its
key, and only keys it was seen to use are written down for that. What was ever taken from a partner is written down for good (`share_told`), so rewording it, merging the profile or denying a later version does not make it ours to pass on.

## What could go wrong

| Risk | Answer |
|---|---|
| A stolen token | Opens nothing without the secret |
| A partner is broken into | It can send states, which change nothing here. Pause or End stops it. What it was sent is what it has |
| A stranger sends large or many requests | The token is looked up before the body is read, bodies have a limit, refusals are rows with a limit |
| The address of a partner is used to reach inside our network | Only `https`, no redirects, only public addresses, the address that was checked is the one connected to. Private networks are allowed only by `CORREL8_PARTNER_NETWORKS` in `.env`, which no account can change |
| A false partner | The secret, then the fingerprint compared by people, then the pinned key |
| They change what they say while somebody here is deciding | A decision names the statement it was made on, and is refused when there is a newer one |
| A message is repeated, lost or late | States are numbered and whole. The newest counts, and an old one changes nothing |
| We restore an older backup | Sharing is off afterwards until the master administrator allows it. Each side says which number it has and its hash, and what was lost is sent again. Without the hash nothing counts as delivered |
| Something was released, and its label was raised before it was fetched | Label, choice and withdrawal are checked again at the moment of delivery. Nothing goes out under a looser label than it has now, and the share goes back on the list |
| A partner answers slowly, or without end | Each call has one time limit in all, a partner gets about a minute of the worker, and nothing large is read before the caller is known |
| Somebody here shares what they should not | The label limit, the sections that never leave, the list of what is sent, the fresh code, a row in the ledger for each state, and the alert for many exports |
| Withdrawing what was shared | The other side is told and shows it. We cannot make another firm delete anything, and the screen says so before the first release |

## Rows in the ledger

Connecting, confirming, changing, pausing, renewing and ending a connection; each profile chosen for a firm or taken off, in the history of that profile; every state released, delivered and received, with its hash; opening a shared
profile; every entry taken or denied, and every objection answered. The master administrator has them all under the ready-made view Partners.

## Who sees the choice

The console shows an administrator the chosen profiles they may open themselves. One they may not open is absent, and saving the choice leaves it as it was: what you
may not open does not exist, and is not changed by accident. A profile's own history says which firm it was opened for, to those who may open it. An analyst sees on
the profile whether it was chosen for a firm.

## Decided against

- **A hub, or a shared database.** One more party to trust, and one place to lose everything.
- **Automatic sharing or automatic taking.** Both would move a decision from a person to a setting.
- **Asking partners "do you have this?"** It tells them what we look at. It may come later, with blinded values.
- **Sharing evidence files.** They carry other people's data and a chain of custody. The evidence pack is for that.
- **Payments.** A payment counts only with evidence on the same page, which does not travel. They are left out of the first version.
