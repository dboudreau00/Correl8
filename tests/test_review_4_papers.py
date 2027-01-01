# ruff: noqa: F811
from test_review_4 import _place, _receipts, _todo
from test_sharing import _actor, _claim, _decide, _share, error, pair  # noqa: F401


def test_papers_and_repeats(pair):
    a, b = pair
    pa = _actor(a)
    _claim(a, pa)
    a.good("POST", f"/profiles/{pa}/relationships", json={"type": "MEMBER_OF", "direction": "OUT", "other_name": "example_crew__"})
    tid = _share(a, pa)
    pb = _actor(b, "other_name__")
    _place(b, tid, pb)
    keys = _todo(b, tid)
    _decide(b, tid, "take", {"keys": keys})
    [r] = _receipts(b)
    for path in (f"/items/{r['item_id']}/custody.csv", f"/items/{r['item_id']}/custody.pdf", f"/profiles/{pb}/disclosure.csv"):
        assert b.ask("GET", path).status_code == 200, path
    tie = [k for k in keys if k.startswith("tie")]
    print(error(_decide(b, tid, "take", {"keys": tie}, ask="ask"), 409))
