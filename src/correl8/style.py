"""Typing signature: how an actor writes, and whether another profile writes the same way.

Only words the actor typed are read: messages by speakers an analyst assigned to them, and texts marked as written by them,
in items accepted as evidence. Languages are never mixed. Two writers are compared by the impostors method: over many random
halves of the features, how often are they closer to each other than to any of a set of unrelated writers? What that share
means is not assumed. It comes from a calibration on accounts whose owner is known, and without one the answer is
"inconclusive". Too little text, or too few other writers, is an answer as well.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import cached_property

import numpy as np

from correl8 import access, identifiers, ledger, policy, views
from correl8.accounts import User
from correl8.db import Conn, Jsonb, all_rows, one
from correl8.errors import conflict, invalid, not_found
from correl8.jsonutil import digest
from correl8.sandbox.common import own_words

METHOD = "impostors-1"
ROUNDS, GRAMS = 100, 500
BACKGROUND = 30                         # unrelated writers used, at most
KEPT, SAMPLE = 200_000, 120_000         # characters read per account, and measured per writer
ACCOUNTS, PAIRS = 60, 400               # in one calibration
#: Two different people may reach a band this often at most, when it is calibrated.
MAY_BE_WRONG = {"CONSISTENT": 0.05, "STRONGLY_CONSISTENT": 0.01}
FLOOR = {"CONSISTENT": 0.5, "STRONGLY_CONSISTENT": 0.7}
#: Pairs of known accounts a calibration needs. The strongest band needs more of them before it is offered at all.
NEED_SAME, NEED_DIFFERENT, NEED_FOR_STRONG = 3, 20, 50
NEVER = 1.01                            # a threshold no score reaches


# -- language -------------------------------------------------------------------------------------------------

def _w(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(text.split()))


#: Words that carry grammar and not subject matter. They tell languages apart, and writers.
FUNCTION_WORDS = {
    "en": _w("""the a an and or but if so because as of to in on at by for with from about into over after before between without up down out
        off again then there here when where why how what which who this that these those i me my you your he him his she her it its we us our
        they them their am is are was were be been have has had do does did will would can could should must may might not no yes all any some
        each more most other only own same than too very just also still already now never always even much many really well get got one"""),
    "ru": _w("""и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по только ее мне было вот от меня еще нет о из ему
        теперь когда даже ну ли если уже или ни быть был него до вас нибудь опять уж вам ведь там потом себя ничего ей может они тут где есть надо
        ней для мы тебя их чем была сам чтоб без будто чего раз тоже себе под будет ж тогда кто этот того потому этого какой совсем ним здесь этом
        один почти мой тем чтобы нее сейчас были куда зачем всех никогда можно при наконец два об другой хоть после над больше через эти нас про
        всего какая много разве эту моя свою этой перед иногда лучше чуть том нельзя такой им более всегда это очень просто"""),
    "uk": _w("і й в у не що він на я з як а то все вона так його але та ти до же ви за би по тільки мені було від мене ще немає є із йому коли "
             "навіть якщо вже або ні бути був вас знову вам там потім себе нічого може вони тут де треба для ми тебе їх чим сам без буде хто цей"),
    "de": _w("der die das und oder aber wenn weil als von zu in im an auf bei für mit aus über nach vor ohne ich mich mir du dich dir er sie es wir "
             "uns ihr ihnen mein dein sein bin ist sind war waren haben hat hatte wird werden kann nicht kein ja nein auch noch schon nur sehr wie was wo"),
    "es": _w("el la los las un una y o pero si porque como de del a en por para con sin sobre yo me mi tú te tu él ella lo nos su sus es son era "
             "ser está están hay ha han no sí más muy ya también todo todos qué quien cuando donde este esta esto eso"),
    "fr": _w("le la les un une et ou mais si parce que comme de du des à au en dans par pour avec sans sur je me moi tu te toi il elle nous vous "
             "ils lui leur mon ton son est sont était être ai as avons ont pas ne non oui plus très déjà aussi tout qui quoi quand où ce cette"),
    "pt": _w("o a os as um uma e ou mas se porque como de do da dos das em no na por para com sem sobre eu me mim você te ele ela nós nos seu sua "
             "é são era ser está estão há não sim mais muito já também tudo que quem quando onde este esta isso"),
    # Russian typed in Latin letters is common in these communities and is its own way of writing.
    "ru-Latn": _w("privet kak chto eto ne na ya ty on my vy da net nado mne tebe tebya menya dlya esli tolko seychas mozhno budet est spasibo brat "
                  "tak uzhe ochen kogda gde kto pochemu pishi davai ili tozhe nety vse bez")}
LANGUAGES = tuple(FUNCTION_WORDS)
_LATIN = tuple(x for x in LANGUAGES if x not in ("ru", "uk"))
_SETS = {k: frozenset(v) for k, v in FUNCTION_WORDS.items()}
_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")
_CYRILLIC = re.compile("[\u0400-\u04ff]")

_KEYS = dict(zip("qwertyuiop[]asdfghjkl;'zxcvbnm,.", "йцукенгшщзхъфывапролджэячсмитьбю", strict=True))
_BACK = {v: k for k, v in _KEYS.items()}


def _slips(words, keys: dict, real: frozenset) -> frozenset:
    """Common words as they come out when the keyboard is set to the other alphabet: "привет" typed as "ghbdtn"."""
    out = ("".join(keys.get(c, c) for c in w) for w in words if len(w) >= 3)
    return frozenset(w for w in out if w.isalpha() and w not in real)


_MORE_RU, _MORE_EN = _w("привет спасибо пиши дела норм ответ цена"), _w("hello thanks please price deal send")
SLIPPED_LATIN = _slips(FUNCTION_WORDS["ru"] + _MORE_RU, _BACK, _SETS["en"])
SLIPPED_CYRILLIC = _slips(FUNCTION_WORDS["en"] + _MORE_EN, _KEYS, _SETS["ru"])


def guess(text: str) -> str | None:
    """The language of one message. None: too short to say, "und": long enough, and none this module knows."""
    words = _WORD.findall(text.lower())
    if not words:
        return None
    slipped = sum(w in SLIPPED_LATIN for w in words)
    if slipped * 3 >= len(words) and slipped:
        return "ru"
    if sum(w in SLIPPED_CYRILLIC for w in words) * 3 >= len(words):
        return "en"
    if sum(len(_CYRILLIC.findall(w)) for w in words) * 2 > sum(map(len, words)):
        low = text.lower()
        return "uk" if sum(low.count(c) for c in "іїєґ") > sum(low.count(c) for c in "ыэъё") else "ru"
    hits = {k: sum(w in _SETS[k] for w in words) for k in _LATIN}
    best = max(_LATIN, key=hits.get)
    if len(words) < 6:
        return best if hits[best] >= 2 and sum(v == hits[best] for v in hits.values()) == 1 else None
    return best if hits[best] * 8 >= len(words) else "und"


# -- what an actor wrote --------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Text:
    item_id: object
    source: str              # the account it came from, "" for a text nobody posted under a name
    at: object
    body: str


_ADDRESS = re.compile(r"\S*@\S+")          # handles and addresses say who is talked about, not how
_CHAT = """SELECT * FROM (
    SELECT s.profile_id AS who, m.item_id, s.speaker, m.speaker_key, m.sent_at, m.clean,
           sum(length(m.clean)) OVER (PARTITION BY s.profile_id, m.speaker_key ORDER BY m.sent_at DESC NULLS LAST, m.item_id, m.seq) AS so_far
      FROM chat_speaker s JOIN profile o ON o.id = s.profile_id JOIN item i ON i.id = s.item_id JOIN profile p ON p.id = i.profile_id
           JOIN chat_message m ON m.item_id = s.item_id AND m.speaker_key = s.speaker_key
     WHERE s.profile_id = ANY(%(ids)s) AND NOT s.incidental AND m.clean <> '' AND {usable}) x WHERE so_far <= %(kept)s"""
_WRITTEN = """SELECT p.id AS who, i.id AS item_id, i.occurred_at, left(i.text_body, %(kept)s) AS body FROM item i JOIN profile p ON p.id = i.profile_id
     WHERE p.id = ANY(%(ids)s) AND i.written_by_subject AND i.kind IN ('TEXT', 'FILE', 'LINK', 'DUMP_MATCH') AND i.origin = 'EXTERNAL' AND {usable}"""
#: Accepted, still held, and open to this reader, on a page this reader may open.
_USABLE = f"i.state IN ('LINKED', 'SEALED') AND i.purged_at IS NULL AND i.classification <= %(clearance)s::tlp AND {access.VISIBLE}"


def _load(conn: Conn, user: User, ids, kept: int = KEPT) -> dict[object, list[Text]]:
    """{profile id: what it wrote}, oldest first. The same long text twice is a template or an advert and counts once."""
    ids = list(ids)
    out: dict = {i: [] for i in ids}
    if not ids:
        return out
    p = access.params(user, ids=ids, kept=kept)
    for r in all_rows(conn, _CHAT.format(usable=_USABLE), p):
        out[r["who"]].append(Text(r["item_id"], r["speaker_key"], r["sent_at"], r["clean"]))
    for r in all_rows(conn, _WRITTEN.format(usable=_USABLE), p):
        out[r["who"]] += [Text(r["item_id"], "", r["occurred_at"], part) for part in re.split(r"\n\s*\n", own_words(r["body"])) if part.strip()]
    return {who: _once(texts) for who, texts in out.items()}


def _print(body: str) -> str | None:
    """What a repeated text is recognised by. Short ones are repeated in any conversation."""
    words = _WORD.findall(body.lower())
    return " ".join(words) if len(words) >= 8 else None


def _once(texts: list[Text]) -> list[Text]:
    texts.sort(key=lambda t: (t.at is None, t.at.timestamp() if t.at else 0, str(t.item_id)))
    seen, out = set(), []
    for t in texts:
        mark = _print(t.body)
        if mark is None or mark not in seen:
            out.append(t)
        seen.add(mark)
    return out


def _by_language(texts: list[Text]) -> dict[str, list[Text]]:
    out, unsure = defaultdict(list), []
    for t in texts:
        language = guess(t.body)
        if language is None:
            unsure.append(t)
        elif language != "und":
            out[language].append(t)
    for t in unsure:            # "ok bro" belongs with whatever they usually write in that alphabet
        cyrillic = bool(_CYRILLIC.search(t.body))
        same = [k for k in out if (k in ("ru", "uk")) == cyrillic]
        if same and _WORD.search(t.body):
            out[max(same, key=lambda k: len(out[k]))].append(t)
    return dict(out)


# -- features -------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Habit:
    key: str
    label: str
    pattern: re.Pattern | None = None
    words: frozenset | None = None
    languages: tuple | None = None
    per: str = "per 1,000 words"


def _h(key, label, pattern=None, words=None, languages=None):
    return Habit(key, label, re.compile(pattern) if pattern else None, frozenset(words.split()) if isinstance(words, str) else words, languages)


HABITS = (
    _h("dots", "Three dots", r"\.{3,}|…"), _h("two_dots", "Two dots", r"(?<!\.)\.\.(?!\.)"), _h("exclaim", "Several exclamation marks", r"!{2,}"),
    _h("ask", "Several question marks", r"\?{2,}"), _h("ask_exclaim", "Question and exclamation mark together", r"\?!|!\?"),
    _h("space_before", "A space before punctuation", r"(?<=\w) [,.!?](?=\s|$)"), _h("tight_comma", "No space after a comma", r"[^\W\d_],(?=[^\W\d_])"),
    _h("brackets", "Stacked brackets as a smile", r"\){2,}"), _h("smiley", "Typed smileys", r"[:;=]-?[()DP](?!\w)"),
    _h("emoji", "Emoji", "[\u2600-\u27bf\U0001f300-\U0001faff]"), _h("dash", "A dash between words", r"(?<=\w) [-–—] (?=\w)"),
    _h("semicolon", "Semicolons", r";(?![()DP-])"), _h("capitals", "Words in capitals", r"\b[A-ZА-ЯЁ]{3,}\b"),
    _h("guillemets", "Angled quotation marks", r"«"), _h("stretched", "Stretched letters", r"([^\W\d_])\1{2,}"),
    _h("double_space", "Double spaces", r"(?<=\S) {2,}(?=\S)"), _h("slash", "Words joined with a slash", r"(?<=[^\W\d_])/(?=[^\W\d_])"),
    _h("layout", "Words typed with the keyboard set to the other alphabet", words=SLIPPED_LATIN | SLIPPED_CYRILLIC),
    _h("small_i", "“i” as a small letter", r"\bi\b(?!')", languages=("en",)),
    _h("apostrophe", "Apostrophes left out", words="dont cant im ive didnt doesnt wont isnt thats youre wasnt havent couldnt", languages=("en",)),
    _h("short_forms", "Short forms", words="u ur pls plz thx ty r n bcz coz cuz gonna wanna gotta idk btw asap msg ppl smth tmrw lol bro", languages=("en",)),
    _h("misspelt", "Recurring misspellings", words="""recieve alot definately teh seperate wich untill occured adress becouse garantee guarentee garanty
        beleive tommorow realy allways becasue thier freind buisness payed writen diffrent intrested""", languages=("en",)),
    _h("short_forms_ru", "Short forms", words="спс пож плиз плз щас ща чё чо норм кст хз мб скок тож эт ваще нзч сорян лс тс", languages=("ru",)),
    _h("yo", "The letter “ё”", r"ё", languages=("ru",)),
    _h("misspelt_ru", "Recurring misspellings", words="вообщем зделать извените незнаю немогу тоесть както будующий придти ихний прийдется",
       languages=("ru",)))
#: Measured over messages and not words.
SHARES = {"small_start": "Messages that start with a small letter", "no_stop": "Messages that end without punctuation", "lines": "Messages of several lines"}


@dataclass
class Sample:
    """One writer in one language."""
    texts: list[Text]
    language: str
    who: object = None
    read: list[str] = field(default_factory=list)        # what is measured, evenly spread when there is a lot

    def __post_init__(self):
        bodies = [_ADDRESS.sub(" ", t.body) for t in self.texts]
        total = sum(map(len, bodies))
        step = total / SAMPLE
        if step <= 1:
            self.read = bodies
        else:
            at = taken = 0
            for b in bodies:
                if at >= taken * step:
                    self.read.append(b)
                    taken += len(b)
                at += len(b)

    @cached_property
    def words(self) -> int:
        return sum(len(_WORD.findall(t.body)) for t in self.texts)

    @cached_property
    def joined(self) -> str:
        return "\n".join(" ".join(b.split("\n")) for b in self.read)

    @cached_property
    def tokens(self) -> Counter:
        return Counter(w.replace("’", "'") for w in _WORD.findall(self.joined.lower()))

    @cached_property
    def size(self) -> int:
        return max(1, sum(self.tokens.values()))

    @cached_property
    def habits(self) -> dict[str, float]:
        out = {}
        for h in _habits(self.language):
            n = sum(self.tokens[w] for w in h.words) if h.words else sum(1 for _ in h.pattern.finditer(self.joined))
            out[h.key] = 1000 * n / self.size
        said = [b.strip() for b in self.read if b.strip()]
        for key, test in _SHARE_TESTS.items():
            out[key] = 100 * sum(map(test, said)) / max(1, len(said))
        return out

    @cached_property
    def function_words(self) -> dict[str, float]:
        return {w: 1000 * self.tokens[w] / self.size for w in FUNCTION_WORDS[self.language]}

    @cached_property
    def grams(self) -> tuple[np.ndarray, np.ndarray]:
        """Three-character patterns as numbers, and how often each comes up. None crosses from one message to the next."""
        text = "\n".join(re.sub(r"\s+", " ", re.sub(r"\d", "0", f" {line} ")) for line in self.joined.lower().split("\n"))
        c = np.frombuffer(text.encode("utf-32-le", "replace"), dtype=np.uint32).astype(np.uint64)
        if len(c) < 3:
            return np.empty(0, np.uint64), np.empty(0)
        keys = (c[:-2] << np.uint64(42)) | (c[1:-1] << np.uint64(21)) | c[2:]
        keys, n = np.unique(keys[(c[:-2] != 10) & (c[1:-1] != 10) & (c[2:] != 10)], return_counts=True)
        return keys, n / max(1, n.sum())

    @cached_property
    def digest(self) -> bytes:
        h = hashlib.sha256(self.language.encode())
        for t in self.texts:
            h.update(f"\0{t.item_id}\0{t.source}\0{t.body}".encode())
        return h.digest()

    def example(self, key: str) -> str | None:
        """The habit in the actor's own words."""
        h = next((h for h in HABITS if h.key == key), None)
        for b in self.read:
            if h is None:
                if not _SHARE_TESTS[key](b.strip()):
                    continue
                start = 0
            elif h.words:
                m = next((m for m in _WORD.finditer(b) if m[0].lower().replace("’", "'") in h.words), None)
                if m is None:
                    continue
                start = m.start()
            elif m := h.pattern.search(b):
                start = m.start()
            else:
                continue
            cut = b.rfind(" ", 0, max(0, start - 24)) + 1 if start > 24 else 0
            line = " ".join(b[cut:cut + 70].split())
            return ("… " if cut else "") + line + (" …" if len(b) > cut + 70 else "")
        return None


_SHARE_TESTS = {"small_start": lambda b: b[:1].isalpha() and b[:1].islower(), "no_stop": lambda b: b[-1:].isalnum(), "lines": lambda b: "\n" in b}


def _habits(language: str) -> list[Habit]:
    return [h for h in HABITS if h.languages is None or language in h.languages]


def _matrix(samples: list[Sample]) -> np.ndarray:
    """One row per writer: three families of features, standardised over these writers and given equal weight."""
    language = samples[0].language
    every = np.concatenate([s.grams[0] for s in samples])
    share = np.concatenate([s.grams[1] for s in samples])
    keys, place = np.unique(every, return_inverse=True)
    top = np.sort(keys[np.argsort(-np.bincount(place, share), kind="stable")[:GRAMS]])
    grams = np.zeros((len(samples), len(top)))
    for row, s in zip(grams, samples, strict=True):
        at = np.searchsorted(top, s.grams[0])
        hit = (at < len(top)) & (top[np.minimum(at, len(top) - 1)] == s.grams[0])
        row[at[hit]] = s.grams[1][hit]
    words = np.array([[s.function_words[w] for w in FUNCTION_WORDS[language]] for s in samples])
    habits = np.log1p(np.array([[s.habits[k] for k in _habit_keys(language)] for s in samples]))
    out = []
    for family in (grams, np.sqrt(words), habits):
        spread = family.std(axis=0)
        usual = np.median(spread[spread > 0]) if (spread > 0).any() else 1.0
        z = (family - family.mean(axis=0)) / np.sqrt(spread ** 2 + (usual / 4) ** 2)
        out.append(np.clip(z, -3, 3) / np.sqrt(family.shape[1]))
    return np.hstack(out)


def _habit_keys(language: str) -> list[str]:
    return [h.key for h in _habits(language)] + list(SHARES)


def score(a: Sample, b: Sample, background: list[Sample]) -> float:
    """The share of rounds in which the two are nearest to each other, from 0 to 1. The same inputs give the same answer,
    whichever is named first."""
    a, b = sorted((a, b), key=lambda s: s.digest)
    background = sorted(background, key=lambda s: s.digest)
    seed = hashlib.sha256(METHOD.encode() + b"".join(s.digest for s in (a, b, *background))).digest()
    rng = np.random.default_rng(int.from_bytes(seed[:8], "big"))
    x = _matrix([a, b, *background])
    mask = (rng.random((ROUNDS, x.shape[1])) < 0.5).astype(float)
    norms = np.sqrt(mask @ (x ** 2).T) + 1e-12
    some = max(5, len(background) // 2)
    present = np.ones((ROUNDS, len(background)), bool) if len(background) <= some else \
        np.argsort(rng.random((ROUNDS, len(background))), axis=1) < some
    wins = 0
    for me, other in ((0, 1), (1, 0)):
        near = (mask @ (x[me] * x).T) / (norms * norms[:, [me]])
        wins += int((near[:, other] > np.where(present, near[:, 2:], -2).max(axis=1)).sum())
    return round(wins / (2 * ROUNDS), 3)


# -- what a person reads --------------------------------------------------------------------------------------

def _number(value: float) -> str:
    return f"{value:.0f}" if value >= 20 else f"{value:.1f}"


def _measure(key: str, value: float) -> str:
    return f"{value:.0f}% of messages" if key in SHARES else f"{_number(value)} per 1,000 words"


def _label(key: str) -> str:
    return SHARES.get(key) or next(h.label for h in HABITS if h.key == key)


def _notable(s: Sample) -> list[dict]:
    found = [(k, v) for k, v in s.habits.items() if v >= (5 if k in SHARES else 0.5)]
    out = [{"label": _label(k), "value": _measure(k, v), "example": s.example(k)} for k, v in sorted(found, key=lambda x: (x[0] in SHARES, -x[1]))]
    most = sorted(s.function_words.items(), key=lambda x: -x[1])[:6]
    return out + [{"label": "Small words used most", "value": ", ".join(f"{w} ({_number(v)})" for w, v in most) + " per 1,000 words", "example": None}]


def _reasons(a: Sample, b: Sample, background: list[Sample], band: str) -> list[dict]:
    """The readable features that drew the two together or apart. Character patterns count in the score and say little
    to a person, so they are left out here."""
    everyone = [a, b, *background]
    rows = []
    for key in _habit_keys(a.language):
        values = np.array([s.habits[key] for s in everyone])
        rows.append((key, _label(key), values, np.log1p(values)))
    for w in FUNCTION_WORDS[a.language]:
        values = np.array([s.function_words[w] for s in everyone])
        rows.append((None, f"The word “{w}”", values, np.sqrt(values)))
    alike, apart = [], []
    for key, label, values, scale in rows:
        spread = scale.std()
        if not spread or max(values[0], values[1]) < (5 if key in SHARES else 0.5):
            continue
        za, zb = (scale[:2] - scale[2:].mean()) / spread
        weight = za * zb * (1.5 if key else 1) if key or abs(za) > 0.5 < abs(zb) else 0      # a habit says more than a common word
        if weight > 0.25 and abs(za - zb) < 1.5:
            alike.append((weight, key, label, values))
        elif abs(za - zb) > 1:
            apart.append((abs(za - zb), key, label, values))
    alike.sort(key=lambda r: -r[0])
    apart.sort(key=lambda r: -r[0])
    chosen = apart[:6] + alike[:2] if band == "INCONSISTENT" else alike[:6] + apart[:3]
    out = []
    for _, key, label, values in chosen:
        said = []
        for s, v in ((a, values[0]), (b, values[1])):
            example = s.example(key) if key and v else None
            said.append(_measure(key, v) + (f", as in “{example}”" if example else ""))
        out.append({"label": label, "this_profile": said[0], "other_profile": said[1], "typical": _measure(key, float(np.median(values[2:])))})
    return out


def _rhythm(texts: list[Text]) -> dict:
    timed = [t for t in texts if t.at is not None and t.source]
    hours = [0] * 24
    for t in timed:
        hours[t.at.hour] += 1
    last, near = {}, 0
    for t in timed:         # oldest first
        before = last.get((t.item_id, t.source))
        near += before is not None and (t.at - before).total_seconds() <= 60
        last[(t.item_id, t.source)] = t.at
    lengths = [len(_WORD.findall(t.body)) for t in texts if t.source] or [0]
    return {"timed": len(timed), "hours_utc": hours, "median_words": float(np.median(lengths)),
            "burst_share": round(near / len(timed), 3) if len(timed) >= 20 else None, "quiet_hours": _quiet(hours)}


def _quiet(hours: list[int]) -> str | None:
    """The longest stretch of the day with next to nothing in it. Sleep, perhaps, and a hint at a time zone at most."""
    total = sum(hours)
    if total < 100:
        return None
    still, best = [n <= total / 100 for n in hours], (0, 0)
    for start in range(24):
        length = 0
        while length < 24 and still[(start + length) % 24]:
            length += 1
        best = max(best, (length, -start))
    return f"{-best[1]:02d}:00 to {(-best[1] + best[0]) % 24:02d}:00 UTC" if 4 <= best[0] < 24 else None


# -- fingerprints ---------------------------------------------------------------------------------------------

def _rules(conn: Conn) -> dict:
    return policy.current(conn)["content"]["style"]


def _sufficiency(words: int, rules: dict) -> str:
    return "INSUFFICIENT" if words < rules["minimum_words"] else "PROVISIONAL" if words < rules["sufficient_words"] else "SUFFICIENT"


def fingerprint(conn: Conn, user: User, profile_id) -> dict:
    """A fingerprint for each language with enough text. Refused when none has."""
    p = access.open_profile(conn, user, profile_id)
    access.need_writer(user)
    rules = _rules(conn)
    by = {k: Sample(texts, k) for k, texts in _by_language(_load(conn, user, [p["id"]])[p["id"]]).items()}
    if not any(s.words >= rules["minimum_words"] for s in by.values()):
        raise conflict(f"There is not enough text to describe how this actor writes. {rules['minimum_words']:,} words in one language are needed.",
                       [f"{s.words:,} words in {k}." for k, s in sorted(by.items(), key=lambda x: -x[1].words)] or
                       ["No text by this actor was found."] +
                       ["Assign their name in a chat to this profile, or mark a text as written by them, and accept the item as evidence."])
    access.open_profile(conn, user, p["id"], write=True)
    for language, s in sorted(by.items()):
        enough = _sufficiency(s.words, rules)
        inputs = [{"item_id": str(i), "account": account, "texts": n}
                  for (i, account), n in sorted(Counter((t.item_id, t.source) for t in s.texts).items(), key=str)]
        few = enough == "INSUFFICIENT"
        features = {} if few else {"habits": s.habits, "function_words": s.function_words, "trigrams": _top_grams(s)}
        conn.execute("""INSERT INTO style_fingerprint (profile_id, method, language, words, messages, sufficiency, inputs, inputs_sha256, features,
                                                       habits, rhythm, created_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                     (p["id"], METHOD, language, s.words, len(s.texts), enough, Jsonb(inputs), digest([inputs, s.digest]), Jsonb(features),
                      Jsonb([] if few else _notable(s)), Jsonb(_rhythm(s.texts)), user.id))
    ledger.record(conn, user, "STYLE_FINGERPRINTED", "profile", p["id"], p["id"], method=METHOD, words={k: s.words for k, s in by.items()},
                  items=sorted({str(t.item_id) for s in by.values() for t in s.texts}))
    access.touched(conn, p["id"])
    return report(conn, user, p["id"])


def _top_grams(s: Sample, most: int = 300) -> dict[str, float]:
    keys, n = s.grams
    low = (1 << 21) - 1
    return {"".join(chr(k >> shift & low) for shift in (42, 21, 0)): round(float(v), 6)
            for k, v in ((int(keys[i]), n[i]) for i in np.argsort(-n, kind="stable")[:most])}


# -- comparing ------------------------------------------------------------------------------------------------

def _band(value: float, calibration: dict | None) -> str:
    """Without a calibration nobody knows what a score is worth, so it decides nothing."""
    if calibration is None:
        return "INCONCLUSIVE"
    t = calibration["thresholds"]
    for band in ("STRONGLY_CONSISTENT", "CONSISTENT"):
        if value >= t[band]:
            return band
    return "INCONSISTENT" if value <= t["INCONSISTENT"] else "INCONCLUSIVE"


def _background(conn: Conn, user: User, language: str, rules: dict, without) -> list[Sample]:
    """Unrelated writers this reader may read: not the two, and nobody who shares a strong identifier with either."""
    without = list(without)
    p = access.params(user, x=without, least=rules["minimum_words"] * 3)
    ids = [r["who"] for r in all_rows(conn, f"""
        WITH related AS (SELECT b.profile_id FROM account a JOIN account b ON b.type = a.type AND b.norm = a.norm AND b.strong
                          WHERE a.profile_id = ANY(%(x)s)),
             wrote AS (SELECT s.profile_id AS who, sum(length(m.clean)) AS n FROM chat_speaker s JOIN item i ON i.id = s.item_id
                              JOIN profile p ON p.id = i.profile_id
                              JOIN chat_message m ON m.item_id = s.item_id AND m.speaker_key = s.speaker_key
                        WHERE s.profile_id IS NOT NULL AND NOT s.incidental AND {_USABLE} GROUP BY 1
                       UNION ALL
                       SELECT p.id, sum(length(i.text_body)) FROM item i JOIN profile p ON p.id = i.profile_id
                        WHERE i.written_by_subject AND i.kind <> 'CHAT' AND {_USABLE} GROUP BY 1)
        SELECT w.who FROM wrote w JOIN profile o ON o.id = w.who
         WHERE o.merged_into_id IS NULL AND o.kind = 'INDIVIDUAL' AND w.who <> ALL(%(x)s) AND w.who NOT IN (SELECT profile_id FROM related)
         GROUP BY w.who HAVING sum(w.n) >= %(least)s ORDER BY sum(w.n) DESC, w.who LIMIT {2 * BACKGROUND}""", p)]
    out = []
    for who, texts in _load(conn, user, ids, max(60_000, rules["minimum_words"] * 9)).items():
        s = Sample(_by_language(texts).get(language, []), language, who)
        if s.words >= rules["minimum_words"]:
            out.append(s)
    return out[:BACKGROUND]


def compare(conn: Conn, user: User, profile_id, other_id) -> dict:
    p, other = access.open_profile(conn, user, profile_id), access.open_profile(conn, user, other_id)
    access.need_writer(user)
    if p["id"] == other["id"]:
        raise invalid("Choose another profile to compare with.")
    if other["merged_into_id"]:
        raise conflict("That profile was merged into another one. Compare with the one it became.")
    rules, texts = _rules(conn), _load(conn, user, [p["id"], other["id"]])
    # The same advert on both pages shows copying, or one account on two profiles. It says nothing about how either writes.
    marks = [{m for t in texts[i] if (m := _print(t.body))} for i in (p["id"], other["id"])]
    both = marks[0] & marks[1]
    mine, theirs = ({k: Sample(v, k, i) for k, v in _by_language([t for t in texts[i] if _print(t.body) not in both]).items()}
                    for i in (p["id"], other["id"]))
    nothing = Sample([], "und")
    language = max({**mine, **theirs}, key=lambda k: (min(mine.get(k, nothing).words, theirs.get(k, nothing).words), mine.get(k, nothing).words, k),
                   default="und")
    a, b = mine.get(language, nothing), theirs.get(language, nothing)
    known, value, reasons, background = _latest(conn, language), None, [], []
    if min(a.words, b.words) < rules["minimum_words"]:
        band = "INSUFFICIENT_TEXT"
    else:
        background = _background(conn, user, language, rules, [p["id"], other["id"]])
        if len(background) < rules["minimum_background"]:
            band = "NO_BACKGROUND"
        else:
            value = score(a, b, background)
            band = _band(value, known)
            reasons = _reasons(a, b, background, band)
    items = sorted({str(t.item_id) for s in (a, b) for t in s.texts})
    sides = [{"who": str(i), "item_id": item, "account": account} for i, s in ((p["id"], a), (other["id"], b))
             for item, account in sorted({(str(t.item_id), t.source) for t in s.texts})]
    access.open_profile(conn, user, p["id"], write=True)
    row = one(conn, """INSERT INTO style_comparison (profile_id, other_id, language, words, other_words, background, score, band, reasons,
                                                     calibration_id, inputs, sides, created_by)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
              (p["id"], other["id"], language, a.words, b.words, len(background), value, band, Jsonb(reasons),
               known["id"] if known and value is not None else None, Jsonb(items), Jsonb(sides), user.id))
    for page, against in ((p, other), (other, p)):
        ledger.record(conn, user, "STYLE_COMPARED", "style_comparison", row["id"], page["id"], language=language, band=band, method=METHOD,
                      items=sorted({str(t.item_id) for t in (a if page is p else b).texts}), with_kind=against["kind"])
    access.touched(conn, p["id"])
    return _comparisons(conn, user, [row], p["id"])[0]


def _comparisons(conn: Conn, user: User, rows: list[dict], profile_id) -> list[dict]:
    """StyleComparison read from `profile_id`'s side, without those that name a profile or rest on an item this reader may not
    open, on one that was since ruled out or deleted, or on words that are no longer taken for those of the actor they were read for."""
    if not rows:
        return []
    far = {r["id"]: r["profile_id"] if str(r["other_id"]) == str(profile_id) else r["other_id"] for r in rows}
    known = views.refs(conn, user, far.values())
    usable = _theirs(conn, [side for r in rows for side in _sides(r)], user)
    rules = _rules(conn)
    ids = [r["id"] for r in rows]
    saved = {r["comparison_id"]: r["item_id"] for r in all_rows(conn, "SELECT * FROM style_saved WHERE comparison_id = ANY(%s)", (ids,))}
    used = {c["id"]: c for c in all_rows(conn, "SELECT * FROM style_calibration WHERE id = ANY(%s)", ([r["calibration_id"] for r in rows],))}
    out = []
    for r in rows:
        if far[r["id"]] not in known or not _stands(r, usable):
            continue
        flip = far[r["id"]] == r["profile_id"]
        words, other_words = (r["other_words"], r["words"]) if flip else (r["words"], r["other_words"])
        reasons = [x | {"this_profile": x["other_profile"], "other_profile": x["this_profile"]} for x in r["reasons"]] if flip else r["reasons"]
        out.append({"id": r["id"], "other": known[far[r["id"]]], "language": r["language"], "words": words, "other_words": other_words,
                    "background": r["background"], "band": r["band"], "reasons": reasons,
                    "provisional": r["score"] is not None and min(words, other_words) < rules["sufficient_words"],
                    "calibration": _calibration(used.get(r["calibration_id"])), "saved_item_id": saved.get(r["id"]), "created_at": r["created_at"]})
    return out


def _sides(row: dict) -> list[tuple]:
    """(profile, item, speaker) for all that a comparison read. The speaker is None where it was not written down."""
    return [(s["who"], s["item_id"], s["account"]) for s in row["sides"]]


def _stands(row: dict, usable: set[tuple]) -> bool:
    """Whether all that a comparison read is among `usable`. What it read for nobody in particular never is."""
    sides = _sides(row)
    return set(row["inputs"]) <= {item for _, item, _ in sides} and set(sides) <= usable


def _theirs(conn: Conn, wanted, user: User | None = None) -> set[tuple]:
    """Those of `wanted`, (profile, item, speaker), that are still that actor's words: a text on their page and marked as written
    by them, or a speaker who is taken for them. Words on a profile that was merged are those of the one it became. With a `user`,
    only what is accepted as evidence and open to them."""
    wanted = list(set(wanted))
    if not wanted:
        return set()
    who, items, accounts = (list(x) for x in zip(*wanted, strict=True))
    p = {"who": who, "items": items, "accounts": accounts}
    return {(str(r["who"]), str(r["item_id"]), r["account"]) for r in all_rows(conn, f"""
        WITH RECURSIVE w AS (SELECT * FROM unnest(%(who)s::uuid[], %(items)s::uuid[], %(accounts)s::text[]) AS w(who, item_id, account)),
             became AS (SELECT who, who AS now FROM w
                        UNION SELECT b.who, o.merged_into_id FROM became b JOIN profile o ON o.id = b.now WHERE o.merged_into_id IS NOT NULL)
        SELECT w.* FROM w JOIN item i ON i.id = w.item_id JOIN profile p ON p.id = i.profile_id
         WHERE {_USABLE if user else "true"} AND (
               coalesce(w.account, '') = '' AND i.written_by_subject AND i.kind <> 'CHAT'
               AND i.profile_id IN (SELECT now FROM became b WHERE b.who = w.who)
            OR EXISTS (SELECT 1 FROM chat_speaker s WHERE s.item_id = i.id AND s.speaker_key = coalesce(w.account, s.speaker_key) AND NOT s.incidental
                          AND s.profile_id IN (SELECT now FROM became b WHERE b.who = w.who)))""",
        access.params(user, **p) if user else p)}


def signed(conn: Conn, profile_ids) -> set:
    """Those of these profiles with a typing signature that still rests on their own accepted words, whoever may read them."""
    prints = all_rows(conn, """SELECT DISTINCT ON (profile_id, language) profile_id, inputs FROM style_fingerprint WHERE profile_id = ANY(%s)
                                ORDER BY profile_id, language, created_at DESC""", (list(profile_ids),))
    drawn = [(f["profile_id"], {(str(f["profile_id"]), i["item_id"], i.get("account")) for i in f["inputs"]}) for f in prints]
    accepted = {str(r["id"]) for r in all_rows(conn, "SELECT id FROM item WHERE id = ANY(%s::uuid[]) AND state IN ('LINKED', 'SEALED')",
                                                ([item for _, sides in drawn for _, item, _ in sides],))}
    usable = {side for side in _theirs(conn, [s for _, sides in drawn for s in sides]) if side[1] in accepted}
    return {who for who, sides in drawn if sides <= usable}


def parted(conn: Conn, item_ids) -> list[dict]:
    """{id, profile_id, state} of the saved comparisons, still accepted, that read one of these items for somebody whose words it no
    longer holds."""
    rows = all_rows(conn, """SELECT c.inputs, c.sides, i.id, i.profile_id, i.state FROM style_comparison c JOIN style_saved s ON s.comparison_id = c.id
                               JOIN item i ON i.id = s.item_id WHERE c.inputs ?| %s::text[] AND i.state IN ('LINKED', 'SEALED') ORDER BY i.id""",
                    ([str(i) for i in item_ids],))
    usable = _theirs(conn, [side for r in rows for side in _sides(r)])
    return [r for r in rows if not _stands(r, usable)]


def report(conn: Conn, user: User, profile_id) -> dict:
    p = access.open_profile(conn, user, profile_id)
    prints = all_rows(conn, """SELECT DISTINCT ON (language) * FROM style_fingerprint WHERE profile_id = %s
                                ORDER BY language, created_at DESC""", (p["id"],))
    drawn = {f["id"]: {(str(p["id"]), i["item_id"], i.get("account")) for i in f["inputs"]} for f in prints}
    usable = _theirs(conn, set().union(*drawn.values()), user)
    compared = all_rows(conn, """SELECT * FROM (SELECT DISTINCT ON (least(profile_id, other_id), greatest(profile_id, other_id), language) *
                                   FROM style_comparison WHERE profile_id = %(id)s OR other_id = %(id)s
                                  ORDER BY least(profile_id, other_id), greatest(profile_id, other_id), language, created_at DESC) x
                                 ORDER BY created_at DESC LIMIT 50""", {"id": p["id"]})
    texts = _load(conn, user, [p["id"]])[p["id"]]
    by = {k: sum(len(_WORD.findall(t.body)) for t in v) for k, v in _by_language(texts).items()}
    return {"fingerprints": [{k: f[k] for k in ("id", "language", "words", "messages", "sufficiency", "habits", "rhythm", "created_at")}
                             for f in sorted(prints, key=lambda f: -f["words"]) if drawn[f["id"]] <= usable],
            "comparisons": _comparisons(conn, user, compared, p["id"]),
            "sources": {"items": len({t.item_id for t in texts}), "words": sum(by.values())},
            "calibration": _calibration(_latest(conn, max(by, key=by.get))) if by else None}


def comparison_between(conn: Conn, user: User, a, b) -> dict | None:
    """The latest comparison of the two, read from `a`'s side."""
    rows = all_rows(conn, """SELECT * FROM style_comparison WHERE (profile_id, other_id) IN ((%(a)s::uuid, %(b)s::uuid), (%(b)s::uuid, %(a)s::uuid))
                              ORDER BY created_at DESC LIMIT 1""", {"a": a, "b": b})
    return next(iter(_comparisons(conn, user, rows, a)), None)


def _sources(conn: Conn, item_ids) -> list[dict]:
    return all_rows(conn, """SELECT i.id, i.classification, p.id AS profile_id, p.classification AS profile_classification, p.visibility FROM item i
                               JOIN profile p ON p.id = i.profile_id WHERE i.id = ANY(%s::uuid[]) ORDER BY i.id""", (list(item_ids),))


def _mark(sources: list[dict]) -> str:
    """The label of something drawn from these items: as strict as each of them, and as the page each is on."""
    return access.strictest("CLEAR", *(r[k] for r in sources for k in ("classification", "profile_classification")))


def frozen(conn: Conn, user: User, profile_id) -> dict:
    """Fingerprints and comparisons for a version: only what this reader may open, each with the strictest label of what it was
    drawn from, and with those sources, so that a label raised later still counts. A habit's example is a quote, so it stays
    out when the words come from a page kept to a chosen few. Comparisons keep their numbers and not the quotes."""
    found = report(conn, user, profile_id)
    drawn = {r["id"]: set(r["items"]) for r in all_rows(conn, """
        SELECT id, ARRAY(SELECT i->>'item_id' FROM jsonb_array_elements(inputs) i) AS items FROM style_fingerprint WHERE id = ANY(%(p)s)
        UNION ALL SELECT id, ARRAY(SELECT jsonb_array_elements_text(inputs)) FROM style_comparison WHERE id = ANY(%(c)s)""",
        {"p": [f["id"] for f in found["fingerprints"]], "c": [c["id"] for c in found["comparisons"]]})}
    sources = {str(r["id"]): r for r in _sources(conn, set().union(*drawn.values()))}

    def drawn_from(id_) -> dict:
        rows = [sources[i] for i in sorted(drawn[id_])]
        pages = {r["profile_id"]: r["profile_classification"] for r in rows}
        return {"classification": _mark(rows), "drawn_from": [{"id": r["id"], "classification": r["classification"]} for r in rows] +
                [{"id": i, "classification": label} for i, label in pages.items()]}

    def closed(id_) -> bool:
        return any(sources[i]["visibility"] != "TEAM" and str(sources[i]["profile_id"]) != str(profile_id) for i in drawn[id_])

    return {"fingerprints": [f | drawn_from(f["id"]) | ({"habits": [h | {"example": None} for h in f["habits"]]} if closed(f["id"]) else {})
                             for f in found["fingerprints"]],
            "comparisons": [c | {k: (c["calibration"] or {}).get(k) for k in ("accounts", "false_match", "synthetic")} |
                            (d := drawn_from(c["id"])) | {"classification": access.strictest(d["classification"], c["other"]["classification"]),
                             "reasons": [x | {k: _unquoted(x[k]) for k in ("this_profile", "other_profile")} for x in c["reasons"]]}
                            for c in found["comparisons"]]}


def _unquoted(said: str) -> str:
    return said.split(", as in “", 1)[0]


def save(conn: Conn, user: User, comparison_id) -> dict:
    """The result as an ANALYSIS item on the profile it was made from. On its own it supports a claim at LOW and no more."""
    from correl8 import exports, items
    row = one(conn, "SELECT * FROM style_comparison WHERE id = %s", (comparison_id,))
    if row is None:
        raise not_found("That comparison")
    p = access.open_profile(conn, user, row["profile_id"], write=True)
    c = next(iter(_comparisons(conn, user, [row], p["id"])), None)
    if c is None:
        raise not_found("That comparison")
    if row["band"] in ("INSUFFICIENT_TEXT", "NO_BACKGROUND", "INCONCLUSIVE"):
        raise conflict("This comparison did not reach a result, so there is nothing to use as evidence.",
                       ["Add more text by either actor, or ask an administrator to calibrate this language, then compare again."])
    if c["saved_item_id"] is None:
        other = access.open_profile(conn, user, row["other_id"])
        # The item is read by everybody who may open this page, now or later, and some of them may not open the other one.
        name = "another actor"
        body = _body(c, name)
        exports.remember(conn, {"analysis.txt": body.encode("utf-8", "replace")})       # known again on any other profile
        made = items.add_generated(conn, user, p["id"], title=f"Typing signature compared with {name}"[:300], body=body,
                                   origin="ANALYSIS_STYLE", derived={"comparison_id": str(row["id"]), "band": row["band"], "method": METHOD})
        conn.execute("UPDATE item SET classification = greatest(classification, %s::tlp, %s::tlp) WHERE id = %s",
                     (_mark(_sources(conn, row["inputs"])), other["classification"], made["id"]))
        conn.execute("INSERT INTO style_saved (comparison_id, item_id) VALUES (%s, %s)", (row["id"], made["id"]))
        ledger.record(conn, user, "STYLE_SAVED", "style_comparison", row["id"], p["id"], item=str(made["id"]), band=row["band"])
        item_id = made["id"]
    else:
        item_id = c["saved_item_id"]
    found = all_rows(conn, views.ITEM + " WHERE i.id = %s", (item_id,))
    return views.item_cards(conn, found, user)[0]


def _body(c: dict, name: str) -> str:
    from correl8.vocab import LABELS
    k = c["calibration"]
    wrong = "" if k is None else (
        f"On {k['accounts']} accounts whose owner is known, two different people reached “consistent” in {k['false_match']['CONSISTENT']:.1%} of "
        f"{k['different_pairs']} pairs, and the same person missed it in {k['missed_match']['CONSISTENT']:.1%} of {k['same_pairs']} pairs."
        + (" Those accounts are invented, so this shows that the code works and not that the method does." if k["synthetic"] else ""))
    lines = [f"Result: {LABELS['style_band'][c['band']]}{' (provisional: little text)' if c['provisional'] else ''}.",
             f"Compared with {name}, in {c['language']}: {c['words']:,} and {c['other_words']:,} words, against {c['background']} unrelated writers.",
             wrong, "", "What drove it:"]
    # Without the quotes: those stay in the items they came from.
    lines += [f"- {r['label']}: {_unquoted(r['this_profile'])}; the other {_unquoted(r['other_profile'])}; typical {r['typical']}." for r in c["reasons"]]
    return "\n".join([*lines, "", "A similar style is a lead. It is not proof of who wrote something."])


# -- calibration ----------------------------------------------------------------------------------------------

def _calibration(row: dict | None) -> dict | None:
    return row and {k: row[k] for k in ("id", "language", "accounts", "different_pairs", "same_pairs", "false_match", "missed_match", "synthetic", "created_at")}


def _latest(conn: Conn, language: str) -> dict | None:
    return one(conn, "SELECT * FROM style_calibration WHERE language = %s AND method = %s ORDER BY created_at DESC LIMIT 1", (language, METHOD))


def calibrations(conn: Conn) -> list[dict]:
    return [_calibration(r) for r in all_rows(conn, """SELECT DISTINCT ON (language) * FROM style_calibration WHERE method = %s
                                                        ORDER BY language, created_at DESC""", (METHOD,))]


def _known_accounts(conn: Conn, user: User) -> tuple[dict, bool]:
    """{(profile, account id): its speaker names}: accounts somebody confirmed belong to that profile, and whether any is demo data."""
    rows = all_rows(conn, f"""SELECT a.id, a.type, a.norm, a.value, p.id AS who, 'demo' = ANY(p.tags) AS demo FROM account a JOIN profile p ON p.id = a.profile_id
                               WHERE a.control = 'CONFIRMED' AND a.held_by = 'ACTOR' AND p.merged_into_id IS NULL AND p.kind = 'INDIVIDUAL' AND {access.VISIBLE}""", access.params(user))
    held: dict = defaultdict(list)
    for s in all_rows(conn, "SELECT DISTINCT profile_id, speaker_key, speaker FROM chat_speaker WHERE profile_id = ANY(%s) AND NOT incidental",
                      (list({r["who"] for r in rows}),)):
        held[s["profile_id"]].append(s)
    out, demo = {}, False
    for r in rows:
        names = {r["norm"].lower(), identifiers.handle(r["value"])}
        if r["type"] == "TELEGRAM_ID":
            names.add(r["norm"].replace("u:", "user", 1).replace("c:", "channel", 1))
        keys = {s["speaker_key"] for s in held[r["who"]] if names & {s["speaker_key"].lower(), identifiers.handle(s["speaker"])}}
        if keys:
            out[(r["who"], r["id"])], demo = keys, demo or r["demo"]
    return out, demo


def calibrate(conn: Conn, user: User, language: str, *, synthetic: bool = False) -> dict:
    """Measure the method on accounts whose owner is known, and set the bands so that it is seldom wrong there."""
    access.need_admin(user)
    if language not in LANGUAGES:
        raise invalid(f"Correl8 can tell these languages apart: {', '.join(LANGUAGES)}.")
    rules = _rules(conn)
    known, demo = _known_accounts(conn, user)
    wrote = _load(conn, user, {who for who, _ in known})
    split = {who: _by_language(texts).get(language, []) for who, texts in wrote.items()}
    units, used = [], set()
    for (who, _), keys in sorted(known.items(), key=str):
        mine = {(who, k) for k in keys}
        s = Sample([t for t in split[who] if t.source in keys], language, who)
        if s.words >= rules["minimum_words"] and not mine & used:      # a handle and an id of one account are one writer
            units.append(s)
            used |= mine
    units = sorted(units, key=lambda s: s.digest)[:ACCOUNTS]
    shared = {frozenset((r["a"], r["b"])) for r in all_rows(conn, """
        SELECT DISTINCT a.profile_id AS a, b.profile_id AS b FROM account a JOIN account b ON b.type = a.type AND b.norm = a.norm
         WHERE a.strong AND b.strong AND a.profile_id < b.profile_id AND a.profile_id = ANY(%(w)s) AND b.profile_id = ANY(%(w)s)""", {"w": list({s.who for s in units})})}
    pairs = [(a, b) for n, a in enumerate(units) for b in units[n + 1:] if frozenset((a.who, b.who)) not in shared]
    same, different = [p for p in pairs if p[0].who == p[1].who], [p for p in pairs if p[0].who != p[1].who]
    missing = []
    if len(same) < NEED_SAME:
        missing.append(f"{len(same)} pairs of confirmed accounts belong to one actor. {NEED_SAME} are needed.")
    if len(different) < NEED_DIFFERENT:
        missing.append(f"{len(different)} pairs belong to different actors. {NEED_DIFFERENT} are needed.")
    if len({s.who for s in units}) < rules["minimum_background"] + 2:
        missing.append(f"{len({s.who for s in units})} actors have enough text. {rules['minimum_background'] + 2} are needed.")
    if missing:
        raise conflict("There are not enough accounts with a known owner to measure how often the method is wrong.", [
            *missing, f"An account counts when its control is confirmed, its name in a chat is assigned to the profile, and it wrote at least "
                      f"{rules['minimum_words']:,} words in {language}."])
    rng = np.random.default_rng(int.from_bytes(hashlib.sha256(b"".join(s.digest for s in units)).digest()[:8], "big"))
    same, different = ([p[i] for i in sorted(rng.permutation(len(p))[:PAIRS])] for p in (same, different))
    one_each: dict = {}
    for s in units:
        one_each.setdefault(s.who, s)
    hits, strangers = (np.array([score(a, b, [s for who, s in one_each.items() if who not in (a.who, b.who)][:BACKGROUND]) for a, b in p])
                       for p in (same, different))
    thresholds = _thresholds(hits, strangers)
    bands = tuple(MAY_BE_WRONG)
    row = one(conn, """INSERT INTO style_calibration (method, language, accounts, same_pairs, different_pairs, thresholds, false_match, missed_match,
                                                      synthetic, created_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
              (METHOD, language, len(units), len(same), len(different), Jsonb(thresholds),
               Jsonb({b: round(float((strangers >= thresholds[b]).mean()), 4) for b in bands}),
               Jsonb({b: round(float((hits < thresholds[b]).mean()), 4) for b in bands}), synthetic or demo, user.id))
    ledger.record(conn, user, "STYLE_CALIBRATED", "style_calibration", row["id"], language=language, method=METHOD, accounts=len(units),
                  items=sorted({str(t.item_id) for s in units for t in s.texts}), synthetic=row["synthetic"])
    return _calibration(row)


def _thresholds(hits: np.ndarray, strangers: np.ndarray) -> dict:
    """The lowest score at which two different people seldom meet. A few pairs cannot show a rate this small, so there the
    threshold also keeps a distance from the highest score any two strangers reached."""
    out = {}
    for band, rate in MAY_BE_WRONG.items():
        allowed = int(rate * len(strangers))
        worst = float(np.sort(strangers)[::-1][allowed])
        least = max(FLOOR[band], worst + (0.05 if allowed == 0 else 0.001))
        out[band] = NEVER if least > 1 or band == "STRONGLY_CONSISTENT" and len(strangers) < NEED_FOR_STRONG else round(least, 3)
    out["STRONGLY_CONSISTENT"] = max(out["STRONGLY_CONSISTENT"], out["CONSISTENT"])
    low = float(np.sort(hits)[int(0.05 * len(hits))])
    out["INCONSISTENT"] = round(min(max(0.0, low - 0.05), out["CONSISTENT"] - 0.1, 0.5), 3)
    return out
