"""Hostname validation for domains customers ask us to source.

(There is no bring-your-own-domain feature: customers use the shared pool or a
private domain we rent them. This is only the syntax check.)
"""
import re


def valid_host(host: str) -> bool:
    """A conservative hostname check: labels of letters/digits/hyphens, a dot,
    no scheme or path."""
    host = (host or "").strip().lower()
    if not host or "/" in host or " " in host or ".." in host:
        return False
    if host.startswith(".") or host.endswith(".") or "." not in host:
        return False
    return bool(re.match(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$", host))
