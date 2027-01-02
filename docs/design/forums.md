# Forums: what was shown, and not who it is

Migrations `0029_forums.sql` and `0030_review.sql`, modules `forums.py` and `links.py`, routes in `api/forums.py`.

## For whom, and why

An analyst follows one person over years on forums whose staff can be paid. An administrator can give an account another user ID or name, give the old ID to somebody
else, change a join date, and edit or delete a post. So none of these identify anybody. They are still worth writing down, as what they are: **what a forum showed, on one
day, in one piece of evidence.**

Before 0.5.0 a user ID was a weak identifier with the forum as loose text beside it. The same number on two forums was kept once, and the second was lost without a word.
Strangers with the same number on two forums were shown as sharing it. Both are fixed, also for what was recorded before.

## What is stored

- **`forum_account`**: one account on one forum, as far as a person here thinks that it is one.
- **`forum_sighting`**: what the page showed at one moment: user ID, name, address, status, rank, posts, join date, PGP key. It rests on one item of evidence.
- **`forum_link`**: why two sightings that differ are still one account: which fields that was said of (`what`), on what basis, on which evidence, how sure, and who says so.
- **`forum_remark`**: what is known of a forum's own staff. It stands beside every account on that forum, for everybody cleared for its label.
- **`link_check`**: whether the page behind a saved link was still there, on which day, and who looked.

Sightings, links and checks are **never changed**. A slip is taken back with a reason, and the record keeps it. The database refuses anything else.

## What counts for what

| Outside the forum's control | Within it |
|---|---|
| A message signed with the same key | Independent captures that agree |
| Control of a wallet that is theirs | The same join date |
| Contact through an account outside the forum | The same posts or links |
| Records from a provider | The same key shown on the page |
| A seized device or server | The same way of writing, or the word of its staff |

**A link that rests only on the right-hand column carries a low grade at most.** The database holds that (`only_what_a_forum_cannot_forge_lifts_a_grade`), whoever writes the row.
A key shown on a profile page is on the right, because whoever runs the forum can put another one there. A message signed with it is on the left, because they cannot.

**Above low it also rests on accepted evidence** of the same profile. When that item is ruled out or moved, the reason counts as low from then on, and for what it was given once the item is
accepted again. Nothing is rewritten for it.

**A reason covers the fields, and the values, that its author was shown, and nothing else.** What changed is worked out each time from the sightings that are there. So a sighting that is taken
back, has no evidence or is labelled higher neither stretches a reason over a change nobody was asked about, nor loses it.

Two sightings on one day have an order only when both have a time. Otherwise the page and the report say that it is not known.

A sighting counts when its evidence is accepted. Otherwise it is marked so on the page, and stays out of versions, reports and STIX.

## What it never does

- **It ties nobody.** Another profile seen on the same forum with the same ID or name is shown as a *possible*, with the day. It raises no alert, makes no tie, and lifts no
  grade. A strong identifier is needed for naming a person, as before, and a user ID is not one.
- **It does not visit a forum by itself.** A person looks and says what they saw. Where link capture is set up, they can also have the address asked once. Correl8 then says
  that it answers or does not, and never that the post is there: a forum answers "no such post" and "sign in first" just as readily.

## Said before the other side says it

Each account lists its weak points in words, and the report prints them: a change that nobody explained, a key that changed (the account may have been sold or taken over),
staff on record for selling changes, and that everything rests on what the forum showed. The report says "the forum showed", and never "the subject is".

What makes the evidence hold is elsewhere: the capture is hashed, sealed, and has a custody log. That shows what was captured and that it was not altered since. It cannot show
that the forum told the truth. Whether any of it is admitted is for counsel and the court.

## Which forum

Two names are one forum when they are the same but for case, width and spacing. Of an address only the host counts, and its port where that is not the usual one: people paste the address of a
page. Two boards under one host have to be given names. `identifiers.forum_key` and `forum_key` in the database do the same, for user IDs that are kept as identifiers too.

## Who may see it

An account is read by whoever may open the profile, and each sighting by whoever is cleared for its label, which is never below its evidence or the profile. An account with no
sighting a reader may see is absent. A note on the account is as closed as the first sighting, which it was written with. A remark cannot be made from a profile that only named people may open, because more people read it than that.

## Between firms

A sighting can be shared like any entry, and arrives as the other firm's word: it rests on the text that says who told you, and does not count until somebody judges that text.
It is added to the account you have on that forum with the same user ID, or begins one of its own. A firm on 0.4.x counts such an entry as one it could not read.

## Left out, on purpose

- **No automatic matching between forums.** The same name on two forums is a lead for a person.
- **No scheduled checks of links.** Regular visits from one address tell a forum's staff that somebody is watching.
- **No verification of PGP signatures yet.** The analyst says that it was checked, and how. Doing it here needs the key and the message, and a tool that is safe to run on both.
- **No score for a forum.** What is known of its staff is a sentence with a name under it.
