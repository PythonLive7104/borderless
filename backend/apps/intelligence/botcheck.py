"""Public 'bot exposure' check.

Given a website URL, fetch ONLY what is publicly visible (homepage response
headers + HTML, and robots.txt) and report how exposed the site is to bots and
how well it's protected. No login, no intrusive scanning.

Security: this fetches a user-supplied URL server-side, so it is a classic SSRF
surface. We only allow http/https on standard ports, resolve the host and reject
private/loopback/link-local/reserved IPs, and re-validate every redirect hop.
"""
import ipaddress
import re
import socket
import urllib.error
import urllib.request
from urllib.parse import urljoin, urlparse

from django.conf import settings

UA = "TryNoBotBotCheck/1.0 (+https://trynobot.com/bot-check)"
MAX_BYTES = 600_000
TIMEOUT = 8
MAX_REDIRECTS = 3

SECURITY_HEADERS = [
    ("content-security-policy", "Content-Security-Policy"),
    ("strict-transport-security", "HSTS (Strict-Transport-Security)"),
    ("x-frame-options", "X-Frame-Options"),
    ("x-content-type-options", "X-Content-Type-Options"),
    ("referrer-policy", "Referrer-Policy"),
]
CDN_HINTS = ["cloudflare", "cf-ray", "akamai", "fastly", "sucuri", "incapsula",
            "imperva", "cloudfront", "stackpath", "bunnycdn"]
# Our own tag, so the scanner doesn't grade a site we're already protecting as
# undefended. The site-id attribute is the reliable marker; the script URL
# differs between dev, staging and prod, so it's read from settings.
OWN_HINTS = ["data-site-id=\"st_", "data-site-id='st_"]

BOTMGMT_HINTS = ["datadome", "perimeterx", "px-", "kasada", "cloudflare bot",
                "akamai bot", "botd", "fingerprintjs", "hcaptcha", "recaptcha",
                "challenges.cloudflare", "turnstile"]


def _validate(url):
    """Return (normalized_url, error). Blocks SSRF-unsafe targets."""
    p = urlparse(url)
    if p.scheme not in ("http", "https"):
        return None, "Enter a full http(s) website URL."
    host = p.hostname
    if not host:
        return None, "That doesn't look like a valid URL."
    port = p.port or (443 if p.scheme == "https" else 80)
    if port not in (80, 443):
        return None, "Only standard web ports (80/443) are supported."
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except Exception:
        return None, "Could not resolve that domain."
    for info in infos:
        addr = ipaddress.ip_address(info[4][0])
        if (addr.is_private or addr.is_loopback or addr.is_link_local
                or addr.is_reserved or addr.is_multicast or addr.is_unspecified):
            return None, "That address range is not allowed."
    return url, None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None  # never auto-follow; we handle hops manually


def _read_body(resp, max_bytes, stop_when=None):
    """Read up to max_bytes, stopping early when stop_when says we have enough.

    The whole-body read is what made the snippet check slow on real sites: a
    600KB page over a slow origin costs several seconds of transfer to answer a
    question the first few KB already settled. stop_when is handed the bytes so
    far and returns True once the answer cannot change, so a correct install on
    a heavy page finishes as soon as the tag arrives instead of after the
    footer, the inlined CSS and the analytics bundle.

    Left at None — every existing caller — this reads exactly as before.
    """
    chunks, total = [], 0
    while total < max_bytes:
        chunk = resp.read(min(32_768, max_bytes - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if stop_when is not None and stop_when(b"".join(chunks)):
            break
    return b"".join(chunks).decode("utf-8", "replace")


def _fetch(url, *, timeout=TIMEOUT, max_bytes=MAX_BYTES,
           max_redirects=MAX_REDIRECTS, stop_when=None):
    """Fetch a URL with manual, validated redirects. Returns (status, headers, body, final_url) or raises.

    The keyword arguments default to this module's constants, so the Bot Check
    report is unaffected. They exist for the snippet check, which runs while a
    customer waits on a button and so trades a little patience for latency: a
    shorter timeout, fewer hops, and an early stop once the tag is in hand.
    """
    # The guarded handlers re-check the address actually connected to, because
    # _validate() resolves the name once and urllib resolves it again: a host
    # that flips from a public to a private address between the two (DNS
    # rebinding) would otherwise slip through.
    from apps.integrations.netsafe import guarded_handlers
    opener = urllib.request.build_opener(_NoRedirect, *guarded_handlers())
    seen = 0
    while True:
        ok, err = _validate(url)
        if err:
            raise ValueError(err)
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            resp = opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308) and seen < max_redirects:
                loc = e.headers.get("Location")
                if not loc:
                    raise ValueError("Redirect without a location.")
                url = urljoin(url, loc)
                seen += 1
                continue
            # non-redirect HTTP error still has headers/body worth reading
            body = _read_body(e, max_bytes, stop_when)
            return e.code, {k.lower(): v for k, v in e.headers.items()}, body, url
        body = _read_body(resp, max_bytes, stop_when)
        headers = {k.lower(): v for k, v in resp.headers.items()}
        return resp.status, headers, body, url


def _robots(url):
    p = urlparse(url)
    try:
        _, _, body, _ = _fetch(f"{p.scheme}://{p.netloc}/robots.txt")
        return bool(body.strip())
    except Exception:
        return False


def run_check(url: str) -> dict:
    url = (url or "").strip()
    if not url:
        return {"ok": False, "error": "Enter a website URL."}
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    ok, err = _validate(url)
    if err:
        return {"ok": False, "error": err}

    try:
        status, headers, body, final = _fetch(url)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except Exception:
        return {"ok": False, "error": "We couldn't reach that site. Check the URL and try again."}

    body_l = body.lower()
    hdr_blob = " ".join(f"{k}:{v}" for k, v in headers.items()).lower()
    findings = []
    exposure = 0

    def add(status_, label, detail, pts=0):
        nonlocal exposure
        exposure += pts
        findings.append({"status": status_, "label": label, "detail": detail})

    # HTTPS
    if final.startswith("https://"):
        add("good", "Served over HTTPS", "Traffic to the site is encrypted.")
    else:
        add("bad", "No HTTPS", "The site is served over plain HTTP.", 20)

    # CDN / WAF
    if any(h in hdr_blob for h in CDN_HINTS):
        add("good", "CDN / WAF detected", "A CDN or web-application firewall sits in front of the site.")
    else:
        add("bad", "No CDN or WAF detected", "No Cloudflare/Akamai/Fastly-style edge protection was seen — bots reach your origin directly.", 25)

    # bot management / fingerprinting. Ours is checked first and named, so a
    # customer who has just installed the snippet sees it confirmed here.
    # host+path, not just the filename — "bl.js" alone would credit any site
    # that happens to ship a file by that name.
    tracker = re.sub(r"^https?://", "", settings.TRACKER_URL or "").lower()
    ours = any(h in body_l for h in OWN_HINTS) or (tracker and tracker in body_l)
    if ours:
        add("good", "TryNoBot is installed",
            "Our tag is on this page — visitors are being scored on arrival.")
    elif any(h in body_l or h in hdr_blob for h in BOTMGMT_HINTS):
        add("good", "Bot management present", "A bot-detection or challenge system was detected.")
    else:
        add("bad", "No bot detection detected", "Nothing was found that scores or challenges automated visitors — this is the gap TryNoBot fills.", 25)

    # security headers
    missing = [name for key, name in SECURITY_HEADERS if key not in headers]
    if not missing:
        add("good", "Strong security headers", "All key protective headers are present.")
    else:
        add("warn", f"{len(missing)} security header(s) missing", "Missing: " + ", ".join(missing) + ".", min(30, len(missing) * 6))

    # server disclosure
    server = headers.get("server", "")
    if any(ch.isdigit() for ch in server):
        add("warn", "Server version exposed", f"The Server header reveals '{server}', helping attackers target known flaws.", 10)
    elif server:
        add("good", "Server software masked", "The Server header doesn't leak a version.")

    # robots.txt
    if _robots(final):
        add("good", "robots.txt found", "The site gives crawlers guidance.")
    else:
        add("warn", "No robots.txt", "Crawlers get no guidance about what to index.", 3)

    exposure = min(100, exposure)
    grade = "A" if exposure < 20 else "B" if exposure < 40 else "C" if exposure < 60 else "D" if exposure < 80 else "F"
    return {
        "ok": True,
        "url": final,
        "exposure": exposure,
        "grade": grade,
        "findings": findings,
        "summary": _summary(grade),
    }


def _summary(grade):
    return {
        "A": "Well protected. A few gaps aside, this site already resists most automated abuse.",
        "B": "Reasonably protected, but bots still have room to get through.",
        "C": "Partially exposed. Automated traffic can reach and probe this site fairly easily.",
        "D": "Highly exposed. There's little standing between bots and this site.",
        "F": "Wide open. This site has almost no defence against automated traffic.",
    }[grade]
