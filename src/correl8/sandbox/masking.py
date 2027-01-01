"""What may be shown of a row out of a dump.

Leaks have no fixed format, so nothing is shown because it failed to look like a secret. A part of a row stays when its
shape or its label says that it is harmless, or when it is the identifier that was searched for. All else is masked.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

MASK = "••••••"


# -- labels ---------------------------------------------------------------------------------------------------

def _fold(text: str) -> str:
    """Lower case without accents, and with "accessKey" taken apart as "access key"."""
    text = re.sub(r"(?<=[a-z\u0430-\u044f])(?=[A-Z\u0410-\u042f])", " ", text)
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


#: Anywhere in a label these make it a secret.
_STEMS = tuple(_fold(w).replace(" ", "") for w in """pass pwd token secret cookie session credential mnemonic phrase hash crypt digest
    apikey privatekey authoriz contraseña senha clave kennwort parola şifre hasło heslo jelszó wachtwoord lösenord salasana adgangskode
    kodeord katasandi matkhau парол пасс пасв секрет токен куки сесси ключ хеш хэш фраз гасло 密码 密碼 口令 パスワード 비밀번호 암호 סיסמ كلمة
    رمز""".split())
#: These do as a word of their own, with or without a number after them.
_SHORT = frozenset(_fold(w) for w in """pw psw pswd pas pin pins key keys auth otp totp fa cvv cvc cc card seed salt md sha ntlm lm nt code codes
    mdp pk sk priv wif ssn answer hint iban пин код соль сид пас""".split())
#: What a value under these says is not a secret. The last word of the label decides.
_PLAIN = frozenset(_fold(w) for w in """url uri link site website web host hostname domain server origin referer user username usr login account
    acc nick nickname handle name fullname firstname lastname first last email mail mails address jabber xmpp jid icq skype telegram tg discord
    matrix tox wickr threema wallet btc eth xmr bitcoin monero phone tel mobile id uid userid member ip country city region state location os
    system machine computer application app soft software browser profile program client date time datetime created registered joined regdate
    updated modified visit seen since posts reputation role group rank title subject topic forum thread language lang timezone source file path
    version gender age логин почта мыло ник никнейм имя фамилия пользователь пользователя юзер сайт ссылка адрес домен хост дата время страна
    город телефон телеграм браузер программа система usuario usuária correo nombre apellido sitio fecha pais usuário utilizador nome
    utilisateur identifiant courriel nom prenom pays ville benutzer benutzername nutzer konto anmeldename land stadt datum użytkownik
    użytkownika nazwa kullanıcı adı eposta utente 用户名 用户 账号 帳號 邮箱 邮件 网址 网站 姓名 昵称 ユーザー名 メール 사용자 이메일""".split())
#: Of those, the ones whose value is one word. What follows it on the line has no label, and may be the password.
_ONE_WORD = frozenset(_fold(w) for w in """url uri link website host hostname domain server username usr user login account acc nick nickname handle email mail mails jabber xmpp jid icq
    skype telegram tg discord matrix tox wickr threema wallet btc eth xmr id uid userid ip site логин почта мыло ник пользователь юзер сайт ссылка домен хост usuario usuária usuário
    utilizador utilisateur benutzer benutzername nutzer użytkownik 用户名 用户 账号 帳號 邮箱 网址 网站""".split())
#: Sentences are written under these.
_WORDS = frozenset(_fold(w) for w in """message msg text body comment comments note notes about bio signature description post content
    сообщение текст комментарий""".split())

#: Secret labels as they are written. "password1:name" looks like one and is a password in front of a name.
_WRITTEN = _SHORT | _PLAIN | _WORDS | frozenset(_STEMS) | frozenset(_fold(w) for w in """password passwd passwort passcode passwords passphrase
    tokens secrets cookies sessionid hashes hashed phpsessid userpass passe de mot my old new пароль пароли паролю пассворд пасс""".split())


@lru_cache(4096)
def label(text: str) -> str | None:
    """"secret", "plain" or "words" for a label Correl8 knows, and None for any other."""
    parts = [p for p in re.split(r"[\W_]+", _fold(text[-60:])) if p]
    if not parts:
        return None
    joined = "".join(parts)
    if any(stem in joined for stem in _STEMS) or any(p.rstrip("0123456789") in _SHORT or p.lstrip("0123456789") in _SHORT for p in parts):
        return "secret"
    return "plain" if parts[-1] in _PLAIN else "words" if parts[-1] in _WORDS else None


def _one_word(text: str) -> bool:
    parts = [p for p in re.split(r"[\W_]+", _fold(text[-60:])) if p]
    return bool(parts) and parts[-1] in _ONE_WORD


_SIGN = re.compile(r"=>|[:=](?!//)")
_QUOTED_KEY = re.compile(r"""(["'`])([^"'`\n]{1,60})\1\s{0,3}$""")
_KEY = re.compile(r"[^\W\d][\w.\-/]{0,40}(?: [^\W\d][\w.\-/]{0,40})?\s{0,3}$")


def _as_written(text: str) -> bool:
    return all(p in _WRITTEN for p in re.split(r"[\W_]+", _fold(text)) if p)


def _labels(line: str, pattern) -> list[tuple[int, int, str, bool]]:
    """Every label as (start, end with its sign, kind, whether it was quoted). A quoted key is a label even when nobody knows
    it, as "unknown". A bare word before a colon is not: it may be a name, and a password may follow. Nor is the name that was
    searched for, whatever words it is made of."""
    out, after = [], 0
    inside = bytearray(len(line) + 1)
    for m in _ATOM.finditer(line):
        if m.lastgroup == "url":
            inside[m.start():m.end()] = b"\1" * (m.end() - m.start())
    for sign in _SIGN.finditer(line):
        if inside[sign.start()]:
            continue
        begin = max(after, sign.start() - 90)
        before = line[begin:sign.start()]
        if m := _QUOTED_KEY.search(before):
            kind = label(m[2]) or ("unknown" if re.fullmatch(r"[^\W\d][^\W\d .\-]*(?:[ .\-][^\W\d]+){0,3}", m[2]) else None)
        elif m := _KEY.search(before):
            kind, last = label(m[0]), m[0].rstrip().rsplit(" ", 1)[-1]
            if kind and label(last) == kind and last != m[0].rstrip():        # "bit_forge password:" names one thing, not two
                out.append((begin + m.start() + m[0].rindex(last), sign.end(), kind, False))
                after = sign.end()
                continue
        else:
            kind = None
        if kind and not pattern.search(m[0]):
            out.append((begin + m.start(), sign.end(), kind, bool(m.re is _QUOTED_KEY)))
            after = sign.end()
    return out


# -- shapes ---------------------------------------------------------------------------------------------------

_BREAKS = r"\s|;,:\"'`()\[\]{}<>=&…"
_FROM, _TO = rf"(?<![^{_BREAKS}])", rf"(?![^{_BREAKS}])"
_B58 = "1-9A-HJ-NP-Za-km-z"
_ATOM = re.compile(rf"""
    (?P<url>(?<![a-zA-Z0-9+.-])[a-zA-Z][a-zA-Z0-9+.-]{{1,20}}://
        (?:[^\s/"'<>|;,:@]{{0,200}}(?::[^\s/"'<>|;,:]{{0,200}})?@)?
        [^\s"'`|;,<>()\[\]{{}}:@/]*(?::\d{{1,5}}(?=[/\s:|;,]|$))?(?:/[^\s"'`|;,<>:]*)?)
  | (?P<mail>{_FROM}[\w.+-]{{1,64}}+@(?:[\w-]{{1,63}}\.){{1,5}}[^\W\d_]{{2,24}}{_TO})
  | (?P<date>{_FROM}(?:\d{{4}}[-/.]\d{{1,2}}[-/.]\d{{1,2}}(?:[T ]\d{{1,2}}:\d{{2}}(?::\d{{2}}(?:\.\d{{1,9}})?)?(?:Z|[+-]\d\d:?\d\d)?)?
        |\d{{1,2}}[./]\d{{1,2}}[./]\d{{4}}(?:\ \d{{1,2}}:\d{{2}}(?::\d{{2}})?)?){_TO})
  | (?P<ip>{_FROM}(?:\d{{1,3}}\.){{3}}\d{{1,3}}{_TO})
  | (?P<coin>{_FROM}(?:0x[0-9a-fA-F]{{40}}|bc1[a-z0-9]{{25,87}}|[48][{_B58}]{{94}}){_TO})
  | (?P<run>[^{_BREAKS}]+)""", re.X)
_HOST = re.compile(r"(?:[\w-]{1,63}\.){1,6}[a-z]{2,24}", re.I)
_NOTHING = frozenset({"null", "none", "nan", "true", "false", "n/a", "\\n", "-"})
_INSERT = re.compile(r"""\s*(?:INSERT|REPLACE)\s+(?:IGNORE\s+)?INTO\s+[\w.`"\[\]]{1,130}\s*(?:\([\w.`"\[\],\s]{0,4000}\)\s*)?VALUES\s*""", re.I)


def _atoms(text: str, pattern) -> list[tuple[int, int, str]]:
    """The parts of a row in order, as (start, end, kind). An identifier that matched is a part of its own, unless it stands
    inside an address, which is kept whole."""
    found = [(m.start(), m.end(), m.lastgroup) for m in _ATOM.finditer(text)]
    home = [None] * (len(text) + 1)
    for a in found:
        if a[2] in ("url", "mail"):
            home[a[0]:a[1]] = [a] * (a[1] - a[0])
    hits = []
    for m in pattern.finditer(text):
        around = home[m.start()]
        if around is None or m.end() > around[1] or m.span() == around[:2]:
            hits.append((m.start(), m.end(), "hit"))
    out, h = [], 0
    for start, end, kind in found:
        while h < len(hits) and hits[h][1] <= start:
            h += 1
        k, at = h, start
        while k < len(hits) and hits[k][0] < end:
            if hits[k][0] > at:
                out.append((at, hits[k][0], "run"))
            at = max(at, hits[k][1])
            k += 1
        if at == start:
            out.append((start, end, kind))
        elif at < end:
            out.append((at, end, "run"))
    return sorted(out + hits)


_BLANK = re.compile(r"\S(?:.*\S)?", re.S)


def _hide(text: str, pattern, keep: bool) -> str:
    """Nothing of it, or nothing but the identifier that matched."""
    out, at = [], 0
    for start, end in [m.span() for m in pattern.finditer(text)] if keep else []:
        out += [_BLANK.sub(MASK, text[at:start]), text[start:end]]
        at = end
    return "".join(out) + _BLANK.sub(MASK, text[at:])


def _address(url: str, pattern) -> str:
    """A web address without the name and password in front of the host, what was asked for, or anything like a token."""
    scheme, rest = url.split("://", 1)
    main, mark, asked = re.match(r"([^?#]*)([?#]?)(.*)", rest, re.S).groups()
    host, slash, path = main.partition("/")
    if "@" in host:
        name, colon, _ = host.rsplit("@", 1)[0].partition(":")
        host = f"{name if pattern.fullmatch(name) else MASK}{colon and ':' + MASK}@{host.rsplit('@', 1)[1]}"
    kept = [s if pattern.search(s) or not (len(s) >= 20 and re.search(r"\d", s)) else MASK for s in path.split("/")]
    asked = re.sub(r"(?<==)[^&]+", lambda m: _hide(m[0], pattern, True), asked) if "=" in asked else _hide(asked, pattern, True)
    return f"{scheme}://{host}{slash}{'/'.join(kept)}{mark}{asked}"


# -- rows -----------------------------------------------------------------------------------------------------

def _row(text: str, pattern, leading: bool) -> str:
    """Cells by shape and by place. What stands right after the name or address somebody signs in with is the password."""
    atoms = _atoms(text, pattern)
    who = next((i for i, a in enumerate(atoms) if a[2] == "hit"), None)
    if who is None:
        who = next((i for i, a in enumerate(atoms) if a[2] == "mail"), len(atoms))
    # A row that starts with its number, as tables do. A list of passwords and names has no number and no third cell.
    numbered = leading and who > 0 and len(atoms) >= 3 and re.match(r"""[\s(\["'`]*\d{1,10}["'`\s]*[,|\t;]""", text) is not None
    out, at = [], 0
    for i, (start, end, kind) in enumerate(atoms):
        part, next_, last = text[start:end], i == who + 1, i == len(atoms) - 1
        if kind == "url":
            shown = _address(part, pattern)
        elif kind in ("ip", "coin"):
            shown = part
        elif kind == "hit":
            shown = MASK if next_ else part
        elif kind == "mail":
            shown = MASK if next_ and last and not numbered else part
        elif kind == "date":
            shown = MASK if next_ else part
        elif i == 0 and numbered:
            shown = part
        elif i == 0 and who == 1 and not last and len(atoms) > 2 and (host := _HOST.match(part)) and part[host.end():][:1] in ("", "/"):
            shown = host[0] + (f"/{MASK}" if part[host.end():].strip("/") else part[host.end():])        # "site.test/login:name:password"
        else:
            shown = part if part.lower() in _NOTHING and not next_ else MASK
        out += [text[at:start], shown]
        at = end
    return "".join(out) + text[at:]


_SMALL_WORDS = frozenset("""the is are was were to of in on at for and or not with you your my me he she they we it this that have has will
    from by be but if so не на что по это как за от для он она мы вы мне но из de la el que en un una los por con para es no se der die das und
    ist nicht ich du wir mit ein eine zu von auf le les et est pas je tu il des du sur pour dans um uma com nie jest""".split())
_EDGE = ".!?,;:()\"'«»“”’…"


def _plain_word(word: str) -> bool:
    return re.fullmatch(r"[^\W\d_]{1,20}(?:['’-][^\W\d_]{1,20})*", word.strip(_EDGE)) is not None


def _reads_as_words(text: str, pattern) -> bool:
    """A sentence somebody wrote, and not cells that happen to hold words."""
    words = text.split()
    if len(words) < 4 or re.search(r"[\t|]", text) or any(re.match(r"[:;|=,]\S", text[m.end():m.end() + 2]) for m in pattern.finditer(text)):
        return False
    return sum(map(_plain_word, words)) >= 0.6 * len(words) and any(w.strip(_EDGE).lower() in _SMALL_WORDS for w in words)


def _prose(text: str, pattern, keep: bool) -> str:
    """Words stay. What mixes letters with digits or signs does not, nor anything after a word such as "password"."""
    out, at = [], 0
    for start, end, kind in _atoms(text, pattern):
        part = text[start:end]
        if kind == "run" and label(part) == "secret":
            return "".join([*out, text[at:end], _hide(text[end:], pattern, keep)])
        known = kind in ("hit", "mail", "ip", "date", "coin") or _plain_word(part) or re.fullmatch(r"\d{1,5}", part.strip(_EDGE)) or not part.strip(_EDGE)
        out += [text[at:start], _address(part, pattern) if kind == "url" else part if known else MASK]
        at = end
    return "".join(out) + text[at:]


def _value_end(line: str, start: int, quoted_key: bool) -> tuple[int, int]:
    """Where the value of a label begins and ends. To its own closing quote, to the next part of a query string, or to the
    end of the line: a password may hold any sign, so none of those ends it."""
    start += len(line[start:]) - len(line[start:].lstrip())
    opening = line[start:start + 1]
    if opening and opening in "\"'`":
        closing = re.compile(rf"(?:[^{opening}\\]|\\.)*+{opening}(?=\s*(?:[,}}\]);&]|$))").match(line, start + 1)
        return (start + 1, closing.end() - 1) if closing else (start + 1, len(line))
    if quoted_key:
        return start, start if opening in ("{", "[") else re.compile(r"[^,}\]]*").match(line, start).end()
    if re.match(r"[^&\s]*&[\w.\[\]%-]{1,60}=", line[start:start + 5000]):
        return start, re.compile(r"&[\w.\[\]%-]{1,60}=").search(line, start).start()
    return start, len(line)


def _line(line: str, pattern, keep: bool) -> str:
    out, at, front, labels = [], 0, 0, _labels(line, pattern)
    if m := _INSERT.match(line):
        out, at, front = [m[0]], m.end(), m.end()
    free = lambda text, first: _prose(text, pattern, keep) if _reads_as_words(text, pattern) else _row(text, pattern, first)  # noqa: E731
    for n, (start, sign, kind, quoted) in enumerate(labels):
        if start < at:
            continue
        begin, end = _value_end(line, sign, quoted)
        if quoted and pattern.match(line, begin) and not _as_written(line[start:sign]):
            continue                             # {"hunter1": "name"}, the wrong way round
        if kind != "secret" and not quoted and n + 1 < len(labels):
            end = min(end, max(begin, labels[n + 1][0]))
        if line[start:sign].strip() and line[at:start].strip():
            out.append(free(line[at:start], at == front))
        else:
            out.append(line[at:start])
        value = line[begin:end]
        out.append(line[start:begin] if quoted or kind != "secret" or _as_written(line[start:sign])
                   else MASK + re.search(r"\W*$", line[start:begin])[0])
        if kind == "secret":
            out.append(_hide(value, pattern, keep))
        elif kind == "words":
            out.append(_prose(value, pattern, keep))
        elif kind == "plain" and not re.search(r"[:;|,\t=]", value) and not pattern.search(value) and "@" not in value:
            words = re.match(r"(\s*\S+)(\s+\S.*)$", value, re.S) if _one_word(line[start:sign]) else None
            out.append(words[1] + _hide(words[2], pattern, keep) if words else value)
        else:
            out.append(free(value, False))
        at = end
    if at == 0 and not pattern.search(line) and (m := re.match(r"\s*[^\W\d_]+(?: [^\W\d_]+){0,3}\s*:\s", line)):
        out.append(m[0])                         # a label nobody knows, in an entry that matched on another line
        at = m.end()
    out.append(free(line[at:], at == front))
    return re.sub(rf"{MASK}(?:\s+{MASK})+", MASK, "".join(out))


def mask(text: str, pattern) -> str:
    """A row, or the lines of one entry, without what may be a secret. The real values never leave this process."""
    for keep in (False, True):                  # a name that is also the password is only shown when it stands nowhere else
        shown = "\n".join(_line(line, pattern, keep) for line in text.split("\n"))
        if pattern.search(shown):
            return shown
    found = pattern.search(text)
    return found[0] if found else MASK
