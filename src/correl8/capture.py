"""Link capture, and calls to partners: the only place Correl8 makes an outbound request.

A link is always kept as a reference. It is fetched only when CORREL8_CAPTURE_PROXY is set and playwright is
installed, and then only through that proxy, over http or https, to a public address, checked again at every
redirect. Scripts on the page do not run. Anything that cannot be shown to be allowed is refused.

Every request is made here, by `ask`, which reads no more than it is allowed and no longer than it is given. The browser
only draws: it is handed each answer, and its own way out leads nowhere, so a page cannot have it call anybody.

The name is looked up here to check where it points, so the resolver this process uses learns of it. The proxy looks
it up again for itself and should refuse internal addresses too: this check cannot see what the proxy is told.

A partner is another firm's Correl8, called only by `post`: never through the capture proxy, which is for looking at other people's pages
unseen, and never to an address that came with a page.
"""
from __future__ import annotations

import base64
import http.client
import importlib.util
import io
import ipaddress
import logging
import os
import re
import socket
import ssl
import tempfile
import threading
import time
from dataclasses import dataclass
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

import idna

from correl8 import jobs, ledger, store
from correl8.accounts import User
from correl8.config import settings
from correl8.db import Conn, Jsonb, one, transaction, value
from correl8.errors import Refused, conflict

log = logging.getLogger("correl8.capture")
REDIRECTS, TIMEOUT, MAX_PAGE = 8, 30, 20 * 1024 * 1024
#: What everything a page pulls in may come to: pictures, styles, frames and their redirects.
MAX_REQUESTS, MAX_PARTS, PARTS_TIMEOUT = 150, 40 * 1024 * 1024, 60
#: Nothing listens there, and nothing is asked of it.
_NOWHERE = "http://127.0.0.1:9"
_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36"

_NAME = re.compile(r"(?!-)[a-z0-9_-]{1,63}(?:\.[a-z0-9_-]{1,63})+")
_INSIDE = (".localhost", ".local", ".internal", ".intranet", ".lan", ".home", ".corp", ".home.arpa")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
#: Public by the registry, and still a door into the platform underneath.
_PLATFORM = {ipaddress.ip_address("168.63.129.16")}
#: Headers that would have the browser call out by itself, or that describe bytes it will not be given.
_DROPPED = {"content-security-policy", "content-security-policy-report-only", "report-to", "reporting-endpoints", "nel",
            "link", "set-cookie", "content-encoding", "content-length", "transfer-encoding", "connection", "keep-alive"}
_KINDS = {"text/html": ".html", "text/plain": ".txt", "application/pdf": ".pdf", "application/json": ".json",
          "image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}


class Blocked(Exception):
    """An address that is not fetched. The message is shown to people."""


@dataclass
class Answer:
    status: int
    headers: dict             # names in lower case
    body: bytes


@dataclass
class Captured:
    url: str                  # where the redirects ended
    status: int
    media_type: str
    page: bytes               # what was served
    picture: bytes | None     # how it looked


def enabled() -> bool:
    return bool(settings().capture_proxy) and importlib.util.find_spec("playwright") is not None


# -- where a link may go --------------------------------------------------------------------------------------

def _public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6:        # judge an address that carries an IPv4 one by the one it carries
        carried = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if carried is None and ip in _NAT64:
            carried = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        ip = carried or ip
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or getattr(ip, "is_site_local", False)) \
        and ip not in _PLATFORM


def check(url: str) -> str:
    """The address in the one form that was checked, or Blocked."""
    if len(url) > 2000 or "\\" in url or any(c <= " " or c == "\x7f" for c in url):
        raise Blocked("That is not a web address that can be fetched.")
    try:
        parts = urlsplit(url)
        port, host = parts.port, (parts.hostname or "").rstrip(".")
    except ValueError:
        raise Blocked("That is not a web address that can be fetched.") from None
    if parts.scheme not in ("http", "https"):
        raise Blocked("Only http and https links are captured.")
    if "@" in parts.netloc:
        raise Blocked("That address carries a user name or password, so it was not fetched.")
    try:
        found = {str(ipaddress.ip_address(host))}
    except ValueError:
        try:
            host = idna.encode(host, uts46=True).decode() if not host.isascii() else host
        except idna.IDNAError:
            raise Blocked("The name in that address is not a valid one.") from None
        if not _NAME.fullmatch(host) or host.endswith(_INSIDE):
            raise Blocked("That name points inside a network, so it was not fetched.") from None
        try:
            found = {a[4][0] for a in socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)}
        except (OSError, UnicodeError):
            raise Blocked("That name could not be looked up, so it was not fetched.") from None
    if not found or not all(map(_public, found)):
        raise Blocked("That address is private, local or a cloud metadata address, so it was not fetched.")
    netloc = (f"[{host}]" if ":" in host else host) + (f":{port}" if port else "")
    return urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))


def follow(url: str, get) -> tuple[str, object]:
    """Follow redirects by hand, checking each one before it is asked for. `get(url)` must not follow any itself."""
    for _ in range(REDIRECTS + 1):
        url = check(url)
        answer = get(url)
        where = answer.headers.get("location") if 300 <= answer.status < 400 else None
        if not where:
            return url, answer
        url = urljoin(url, where)
    raise Blocked("That link redirected too many times.")


def ask(url: str, limit: int, seconds: float = TIMEOUT) -> Answer:
    """One GET through the proxy. It gives up once the answer is larger than `limit` or takes longer than `seconds` in all,
    however slowly the other side sends it."""
    way = settings().capture_proxy
    proxy, parts = urlsplit(way if "://" in way else f"http://{way}"), urlsplit(url)
    if proxy.scheme != "http" or not proxy.hostname:
        raise Blocked("Links are captured through an http proxy. Ask an administrator to change CORREL8_CAPTURE_PROXY.")
    secure = parts.scheme == "https"
    login = {"Proxy-Authorization": "Basic " + base64.b64encode(unquote(f"{proxy.username}:{proxy.password or ''}").encode()).decode()} \
        if proxy.username else {}
    headers = {"User-Agent": _AGENT, "Accept": "*/*", "Accept-Language": "en", "Connection": "close"}
    target = quote(urlunsplit(("", "", parts.path or "/", parts.query, "")), safe="/%?=&:;,+!$'()*@~[]|")
    if secure:
        conn = http.client.HTTPSConnection(proxy.hostname, proxy.port or 3128, timeout=seconds, context=ssl.create_default_context())
        conn.set_tunnel(parts.hostname, parts.port or 443, headers=login)
    else:
        conn = http.client.HTTPConnection(proxy.hostname, proxy.port or 3128, timeout=seconds)
        target, headers = f"http://{parts.netloc}{target}", headers | login
    return _exchange(conn, target, headers, limit, seconds)


def _exchange(conn: http.client.HTTPConnection, target: str, headers: dict, limit: int, seconds: float, body: bytes | None = None, held: list | None = None) -> Answer:
    """Send one request on `conn` and read the answer, no more of it than `limit` and for no longer than `seconds` in all."""
    late, held = threading.Event(), [] if held is None else held

    def cut() -> None:
        late.set()
        for s in list(held) or [conn.sock]:
            try:
                socket.socket.shutdown(s, socket.SHUT_RDWR)
            except (OSError, TypeError):
                pass

    clock = threading.Timer(seconds, cut)
    clock.start()
    try:
        conn.connect()
        held.append(conn.sock)
        if late.is_set():                       # the clock ran out while there was nothing yet to cut
            raise TimeoutError("connecting took too long")
        conn.request("GET" if body is None else "POST", target, body=body, headers=headers)
        response, got = conn.getresponse(), bytearray()
        if int(response.length or 0) > limit:
            raise Blocked("That page is larger than Correl8 captures.")
        while part := response.read1(64 * 1024):
            got += part
            if len(got) > limit:
                raise Blocked("That page is larger than Correl8 captures.")
        if response.length:
            raise ConnectionError("the answer was cut short")
        # Asked for as it is. Unpacking what a stranger packed is not done in this process.
        if response.getheader("content-encoding", "identity").strip().lower() not in ("", "identity"):
            raise Blocked("That page only came compressed, although it was asked for plain, so it was not kept.")
        answer = Answer(response.status, {k.lower(): v for k, v in response.getheaders()}, bytes(got))
    finally:
        clock.cancel()
        for s in held:
            s.close()
        conn.close()
    if late.is_set():
        raise TimeoutError("the answer took too long")
    return answer


# -- partners -------------------------------------------------------------------------------------------------

class _Pinned(http.client.HTTPSConnection):
    """Connects to the address that was checked, whatever the name points at a moment later, and asks for the certificate of the name."""

    def __init__(self, host: str, port: int, address: str, context: ssl.SSLContext, seconds: float, held: list, go=None):
        super().__init__(host, port, timeout=seconds, context=context)
        self._address, self._tls, self._held, self._go = address, context, held, go

    def connect(self) -> None:
        plain = socket.create_connection((self._address, self.port), self.timeout)
        self._held.append(plain)                # so that the clock can cut a handshake that is drawn out
        try:
            self.sock = self._tls.wrap_socket(plain, server_hostname=self.host, do_handshake_on_connect=False)
            self._held.append(self.sock)
            self.sock.do_handshake()
        except BaseException:
            plain.close()
            raise
        if self._go is not None and not self._go():         # something was stopped while the connection was being made
            self.sock.close()
            raise Blocked("It was stopped here before anything was sent.")


def partner_address(url: str) -> tuple[str, int, str]:
    """(host, port, the address to connect to) for a partner's `https://host[:port]`, or Blocked. Public addresses only, and those
    in CORREL8_PARTNER_NETWORKS, which nobody can change from the portal."""
    if len(url) > 300 or "\\" in url or any(c <= " " or c == "\x7f" for c in url):
        raise Blocked("That is not an address Correl8 can call.")
    try:
        parts = urlsplit(url)
        port, host = parts.port or 443, (parts.hostname or "").rstrip(".")
    except ValueError:
        raise Blocked("That is not an address Correl8 can call.") from None
    if parts.scheme != "https" or not host or "@" in parts.netloc or parts.path not in ("", "/") or parts.query or parts.fragment:
        raise Blocked("A partner is reached at an address like https://correl8.example.test, with nothing after the name.")
    allowed = settings().partner_networks
    try:
        found = [str(ipaddress.ip_address(host))]
    except ValueError:
        try:
            host = idna.encode(host, uts46=True).decode() if not host.isascii() else host
            found = list(dict.fromkeys(a[4][0] for a in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
        except (OSError, UnicodeError, idna.IDNAError):
            raise Blocked(f"The name {host[:100]} could not be looked up.") from None

    def fits(address: str) -> bool:
        ip = ipaddress.ip_address(address.split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        return _public(address) or any(ip.version == n.version and ip in n for n in allowed)

    if not found or not all(map(fits, found)):
        raise Blocked(f"{host[:100]} is at a private or local address. If that is right, an operator allows its network with CORREL8_PARTNER_NETWORKS in .env.")
    return host, port, found[0]


def post(url: str, path: str, body: bytes, headers: dict, limit: int, seconds: float = TIMEOUT, go=None) -> Answer:
    """One POST to a partner. Nothing is followed: an answer that points elsewhere is no answer."""
    host, port, address = partner_address(url)
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    more = settings().partner_ca
    if more and os.path.isfile(more) and os.path.getsize(more):
        context.load_verify_locations(more)
    held: list = []
    conn = _Pinned(host, port, address, context, seconds, held, go)
    return _exchange(conn, path, {"User-Agent": "Correl8", "Connection": "close", **headers}, limit, seconds, body, held)


class Ration:
    """What the parts of one page may take together. After that, the picture is made of what there is."""

    def __init__(self):
        self.requests, self.bytes, self.until = MAX_REQUESTS, MAX_PARTS, time.monotonic() + PARTS_TIMEOUT

    def get(self, url: str) -> Answer:
        left = self.until - time.monotonic()
        if self.requests <= 0 or self.bytes <= 0 or left <= 0:
            raise Blocked("That page asks for more than Correl8 fetches.")
        self.requests -= 1
        answer = ask(url, self.bytes, min(left, TIMEOUT))
        self.bytes -= len(answer.body)
        return answer


def guard(get, final: str | None = None, first: Answer | None = None):
    """The browser's only way out: every request it makes is answered here, from an address that passed."""
    def handle(route):
        try:
            if route.request.method != "GET":
                return route.abort()
            answer = first if route.request.url == final else follow(route.request.url, get)[1]
            route.fulfill(status=answer.status, body=answer.body,
                          headers={k: v for k, v in answer.headers.items() if k.lower() not in _DROPPED})
        except Exception:  # noqa: BLE001 - whatever is not clearly allowed is refused
            route.abort()
    return handle


def fetch(url: str) -> Captured:
    final, answer = follow(url, lambda where: ask(where, MAX_PAGE))
    media = answer.headers.get("content-type", "").split(";")[0].strip().lower()
    return Captured(final, answer.status, media or "application/octet-stream", answer.body, _picture(final, answer))


def _picture(final: str, answer: Answer) -> bytes | None:
    """How the page looks. A file that is not a page, or one that never finishes, has no picture: what was served is kept."""
    from playwright.sync_api import Error, sync_playwright
    with tempfile.TemporaryDirectory(prefix="c8-capture-") as home, sync_playwright() as driver:
        # Chromium's own sandbox stays on, and it is given none of this process's environment. A page can have it open a
        # connection that no route sees (`<link rel=preconnect>`), so what it believes to be the way out is a closed door.
        browser = driver.chromium.launch(
            proxy={"server": _NOWHERE}, chromium_sandbox=True,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": home, "LANG": "C.UTF-8"},
            args=["--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--dns-prefetch-disable",
                  "--host-resolver-rules=MAP * ~NOTFOUND"])
        try:
            context = browser.new_context(java_script_enabled=False, service_workers="block", accept_downloads=False,
                                          viewport={"width": 1280, "height": 3000})
            context.route("**/*", guard(Ration().get, final, answer))
            page = context.new_page()
            page.goto(final, timeout=(TIMEOUT + PARTS_TIMEOUT) * 1000)
            return page.screenshot(type="png")
        except Error as exc:
            log.info("no picture of a captured link: %s", type(exc).__name__)
            return None
        finally:
            browser.close()


# -- the job --------------------------------------------------------------------------------------------------

def _note(conn: Conn, item_id, message: str) -> None:
    conn.execute("UPDATE item SET derived = derived || %s WHERE id = %s AND sealed_blob_id IS NULL AND purged_at IS NULL",
                 (Jsonb({"note": message}), item_id))


def _acting_for(conn: Conn, user_id) -> User | None:
    """The person who saved the link, as they are now: the capture may add nothing they could not add themselves."""
    u = one(conn, "SELECT * FROM app_user WHERE id = %s AND is_active", (user_id,))
    if u is None or u["role"] == "VIEWER":
        return None
    return User(u["id"], u["name"], u["email"], u["role"], u["clearance"], frozenset(u["sections"]), None,
                u["created_at"], u["must_change_password"])


def _refuse(item: dict, user: User, message: str) -> None:
    with transaction() as conn:
        _note(conn, item["id"], message)
        ledger.record(conn, user, "LINK_CAPTURE_REFUSED", "item", item["id"], item["profile_id"], reason=message)


def _failed(payload: dict, message: str) -> None:
    with transaction() as conn:
        _note(conn, payload["item_id"], "The page could not be captured. The address is kept.")


def _keep(conn: Conn, user: User, item_id, got: Captured) -> None:
    """The page and its picture as files of their own, through the same intake as an upload. The link is read again under its
    lock: while its page was being fetched, somebody may have given it a stricter label, moved it or let it go."""
    from correl8 import items
    link = items.open_item(conn, user, item_id)
    items.may_add(conn, user, link["profile_id"])
    files = [(got.page, "IMAGE" if got.media_type.startswith("image/") else "FILE", got.media_type,
              "capture" + _KINDS.get(got.media_type, ".bin"), "Page"), (got.picture, "IMAGE", "image/png", "capture.png", "Picture of the page")]
    stored: list = []
    try:
        for data, kind, media_type, filename, what in files:
            if data:
                received = store.receive(io.BytesIO(data))
                stored.append((received, None, kind, media_type, filename, what))
                blob = store.put(conn, received, where=store.POSSIBLES, media_type=media_type, filename=filename, created_by=user.id)
                stored[-1] = (received, blob, kind, media_type, filename, what)
        link, made = items.open_item(conn, user, item_id, write=True), []
        if link["purged_at"] or link["state"] == "RULED_OUT":
            raise conflict("The link was ruled out or deleted in the meantime.")
        if _done(conn, item_id):
            return
        for received, blob, kind, media_type, filename, what in stored:
            try:
                with conn.transaction():
                    row = items.add_file(conn, user, link["profile_id"], received, kind=kind, media_type=media_type, filename=filename,
                                         title=f"{what}: {link['title']}"[:300], source_url=got.url, acquisition="LINK_CAPTURE",
                                         classification=link["classification"], occurred_at=link["occurred_at"], blob=blob,
                                         origin_group=link["origin_group"])    # one page is one source, however it is kept
                made.append(str(row["id"]))
            except Refused as exc:
                if exc.status != 409:          # the profile already holds this very file
                    raise
    finally:
        for received, *_ in stored:
            os.unlink(received.path)
    _note(conn, item_id, "Captured. The page and its picture are in Evidence." if got.status < 400 else
          f"The address answered with an error ({got.status}). What it showed is in Evidence, and may not be the page that was meant.")
    conn.execute("UPDATE item SET derived = derived || %s WHERE id = %s AND sealed_blob_id IS NULL AND purged_at IS NULL", (Jsonb({"page_captured": True}), item_id))
    ledger.record(conn, user, "LINK_CAPTURED", "item", item_id, link["profile_id"], url=link["source_url"],
                  ended_at=got.url, status=got.status, files=made)


def _done(conn: Conn, item_id) -> bool:
    return value(conn, "SELECT 1 FROM ledger WHERE object_id = %s AND action = 'LINK_CAPTURED' LIMIT 1", (item_id,)) is not None


@jobs.handler("capture_link", failed=_failed)
def capture_link(payload: dict) -> None:
    with transaction() as conn:
        item = one(conn, "SELECT * FROM item WHERE id = %s AND kind = 'LINK' AND purged_at IS NULL AND state <> 'RULED_OUT'", (payload["item_id"],))
        if item is None or not item["source_url"] or _done(conn, item["id"]):
            return                          # gone, or done already: a job may run twice
        user = _acting_for(conn, item["created_by"])
    if user is None or not enabled():
        return
    try:
        got = fetch(item["source_url"])
    except Blocked as exc:
        return _refuse(item, user, str(exc))
    try:
        with transaction() as conn:
            user = _acting_for(conn, item["created_by"])
            if user is None:
                return
            _keep(conn, user, item["id"], got)
    except Refused as exc:                  # no declarations yet, or the link or the person's access changed meanwhile
        _refuse(item, user, f"The page was not kept. {exc.message}")
