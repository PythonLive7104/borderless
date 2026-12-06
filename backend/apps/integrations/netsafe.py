"""Safe handling of URLs that customers (or visitors) give us.

Two different risks, two different checks:

1. SSRF: a URL WE fetch from our servers (webhooks, the Bot Check scanner,
   the snippet check). The danger is reaching things only our network can reach:
   the cloud metadata service, Redis, the decision engine, an admin panel. The
   response code a customer can see in a delivery log is enough to map them.
   -> `check_fetch_url` (resolves DNS, every address must be public) and
      `open_guarded` (re-checks the address we actually connected to, which
      defeats DNS rebinding: a host that resolves to a public IP when validated
      and to 127.0.0.1 a moment later when fetched).

2. Unsafe redirect targets: a URL we send a VISITOR'S BROWSER to. We are not
   fetching it, so there is no SSRF, but a destination can still be used to
   attack the visitor (a router login on 192.168.x.x, `javascript:` or `data:`
   URLs, `https://bank.com@evil.com/` credential-trick links).
   -> `check_destination_url` (syntax only; no DNS, so saving a link never
      blocks on a slow resolver).

Both return an error string, or None when the URL is fine.
"""
import http.client
import ipaddress
import socket
import urllib.error
import urllib.request
from urllib.parse import urlparse

MAX_URL_LEN = 2000
#: Ports a webhook or scan may use. Web ports only: an HTTP request aimed at
#: Redis (6379), Postgres (5432) or memcached still reaches that service.
FETCH_PORTS = (80, 443, 8080, 8443)
_LOCAL_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home", ".corp", ".intranet")


def is_public_ip(addr) -> bool:
    """True only for an address that is routable on the public internet."""
    if isinstance(addr, str):
        try:
            addr = ipaddress.ip_address(addr)
        except ValueError:
            return False
    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:                  # ::ffff:127.0.0.1 is still loopback
        addr = mapped
    return bool(addr.is_global) and not addr.is_multicast


def _basic(url, *, ports=None):
    if not isinstance(url, str) or not url.strip():
        return None, "Enter a URL."
    if len(url) > MAX_URL_LEN:
        return None, "That URL is too long."
    if any(c in url for c in "\r\n\t\x00") or url != url.strip():
        return None, "That URL contains invalid characters."
    p = urlparse(url)
    if p.scheme.lower() not in ("http", "https"):
        return None, "Use a full http:// or https:// URL."
    if p.username is not None or p.password is not None:
        return None, "URLs with a username or password in them are not allowed."
    host = (p.hostname or "").lower().rstrip(".")
    if not host:
        return None, "That doesn't look like a valid URL."
    try:
        port = p.port
    except ValueError:
        return None, "That URL has an invalid port."
    if ports is not None and (port or (443 if p.scheme.lower() == "https" else 80)) not in ports:
        return None, f"Only these ports are allowed: {', '.join(map(str, ports))}."
    return (p, host), None


def check_destination_url(url):
    """Is this safe to send a visitor's browser to? No DNS lookup."""
    parsed, err = _basic(url)
    if err:
        return err
    _, host = parsed
    if host == "localhost" or host.endswith(_LOCAL_SUFFIXES) or "." not in host and ":" not in host:
        return "That address points to a private or local network."
    bare = host.strip("[]")
    try:
        literal = ipaddress.ip_address(bare)
    except ValueError:
        try:
            # Browsers read 2130706433, 0x7f.1 and 127.1 as 127.0.0.1.
            literal = ipaddress.ip_address(socket.inet_aton(bare))
        except OSError:
            return None                      # an ordinary hostname
    return None if is_public_ip(literal) else "That address points to a private or local network."


def check_fetch_url(url, *, ports=FETCH_PORTS):
    """Is it safe for OUR SERVER to request this? Resolves DNS: every address
    the name resolves to must be public."""
    parsed, err = _basic(url, ports=ports)
    if err:
        return err
    p, host = parsed
    err = check_destination_url(url)
    if err:
        return err
    port = p.port or (443 if p.scheme.lower() == "https" else 80)
    try:
        infos = socket.getaddrinfo(host.strip("[]"), port, proto=socket.IPPROTO_TCP)
    except OSError:
        return "We couldn't resolve that domain."
    if not infos or not all(is_public_ip(i[4][0]) for i in infos):
        return "That address points to a private or local network."
    return None


# ---- connect-time guard (defeats DNS rebinding) ---------------------------

def _assert_public_peer(sock):
    ip = sock.getpeername()[0]
    if not is_public_ip(ip):
        try:
            sock.close()
        finally:
            raise OSError("Refusing to connect to a non-public address.")


class _GuardedHTTPConnection(http.client.HTTPConnection):
    def connect(self):
        super().connect()
        _assert_public_peer(self.sock)


class _GuardedHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        super().connect()
        _assert_public_peer(self.sock)


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_GuardedHTTPConnection, req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_GuardedHTTPSConnection, req, context=self._context)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def guarded_handlers():
    """Handlers that refuse to talk to a non-public peer. Add to any opener."""
    return (_HTTPHandler, _HTTPSHandler)


def open_guarded(req, timeout=5):
    """urlopen that (a) never follows redirects and (b) refuses non-public peers.
    Redirect responses are returned as HTTPError, like any non-2xx."""
    opener = urllib.request.build_opener(_NoRedirect, *guarded_handlers())
    return opener.open(req, timeout=timeout)
