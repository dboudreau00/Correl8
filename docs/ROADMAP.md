# Roadmap

## 0.6.2

Faults that are known and not yet fixed. Each is in 0.6.0 and 0.6.1. Where there is a way around one, it is given.

### First: what can lose or misstate something

- **Backups.** When you lower how many backups are kept, a run that then fails can still have removed older ones. Until it is fixed, do not lower the number on an
  installation you depend on, or copy the backup folder first.
- **Updating.** `./install.sh --update` goes on after a backup that says it is incomplete. Run `correl8 backup run` yourself first and read what it says.
- **Temporary files.** The cleanup of temporary storage removes folders whose name begins with `c8-`, whoever made them. This matters only where Correl8 shares that
  storage with other programs, outside its containers.
- **Payments typed by hand.** A comma is dropped, so `0,75` is saved as 75. Type a point, or paste the payment as text.
- **More than 2,000 payments on a profile.** The page, the CSV, reports and the network chart can each leave out different ones, without saying so.
- **Pasting a second payment over a first** can keep the first one's transaction id. Clear the form, or check every field before saving.

### Then: lists and queues

- "Going soon" and "See all" do not reach every item that is about to be deleted.
- The trash shows 200 items and offers no next page.
- Judging the last item of a later page can show an empty queue although earlier pages still hold items. Reload the page.
- Restore on the notice after deleting says nothing when it is refused. Use the trash to see what happened.

### Then: smaller

- The network chart rounds an amount with more than 28 digits.
- With more than 200 shares held back for one firm, later ones can wait behind them.

### In the portal

- Tabs are not yet moved between with the arrow keys.
- Possibles are judged together on the Evidence page, not in the side tray.
- The alert that a version waits for review opens the profile, not the version.
- The list of all evidence is not paged.
- Home does not say why a profile was reopened.
- On a phone a strip of empty page can show under the header of a profile while scrolling back up.

## Later

Nothing is promised. Ideas and what was left out on purpose are in `docs/STATUS.md` and the notes in `docs/design/`.
