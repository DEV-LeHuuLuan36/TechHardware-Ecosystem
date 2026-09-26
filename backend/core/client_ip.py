"""T5.4 — Real client IP helper.

When the request arrives through the Cloudflare Tunnel, the local
``request.client.host`` is always ``127.0.0.1`` (the tunnel daemon is
a local proxy). Using it for the login rate-limit would collapse
every user onto a single bucket and lock out everyone after the first
5 failed logins.

Cloudflare sets ``CF-Connecting-IP`` to the original client IP. We
prefer it whenever present and syntactically valid (IPv4 or IPv6),
falling back to ``request.client.host`` for direct local calls (dev
and pytest). The fallback never triggers in production because the
backend only binds ``127.0.0.1`` — any non-tunnel TCP connect would
fail at the OS level (see ``app.main._enforce_loopback_bind``).
"""
from __future__ import annotations

import ipaddress

from fastapi import Request


def _is_valid_ip(value: str) -> bool:
    """True when ``value`` parses as an IPv4 or IPv6 address.

    We intentionally do NOT accept hostnames or partial octets here:
    ``CF-Connecting-IP`` is documented as a single IP. Anything that
    does not parse as a literal address must be ignored so the
    fallback (``request.client.host``) is used.
    """
    if not value:
        return False
    try:
        ipaddress.ip_address(value)
        return True
    except (ValueError, TypeError):
        return False


def real_client_ip(request: Request) -> str:
    """Return the IP that should drive per-client rate limits.

    Order of preference:

    1. ``CF-Connecting-IP`` header (Cloudflare Tunnel — set by the
       edge for every request that passes through the tunnel).
    2. ``X-Forwarded-For`` first hop, only as a defensive fallback
       for non-CF reverse proxies. Empty if absent or unparseable.
    3. ``request.client.host`` — the direct TCP peer. This is
       ``127.0.0.1`` whenever the request came through cloudflared,
       so callers MUST prefer (1) for any per-IP accounting that
       matters in production.
    """
    cf = request.headers.get("cf-connecting-ip")
    if cf and _is_valid_ip(cf.strip()):
        return cf.strip()

    xff = request.headers.get("x-forwarded-for")
    if xff:
        first = xff.split(",")[0].strip()
        if _is_valid_ip(first):
            return first

    if request.client and request.client.host:
        return request.client.host

    return "unknown"


__all__ = ["_is_valid_ip", "real_client_ip"]
