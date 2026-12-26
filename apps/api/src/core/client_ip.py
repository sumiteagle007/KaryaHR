"""Resolve the client IP without trusting spoofable forwarded headers."""

from __future__ import annotations

import ipaddress

from fastapi import Request

from src.core.config import settings


def _parse_ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _is_trusted_proxy(host: str) -> bool:
    parsed = _parse_ip(host)
    if parsed is None:
        return False
    for raw in settings.trusted_proxy_cidrs:
        try:
            network = ipaddress.ip_network(raw, strict=False)
        except ValueError:
            continue
        if parsed in network:
            return True
    return False


def extract_client_ip(request: Request) -> str:
    """Return the caller IP. Forwarded headers are used only from a trusted proxy."""
    peer = request.client.host if request.client and request.client.host else "unknown"
    if peer == "unknown" or not _is_trusted_proxy(peer):
        return peer

    real_ip = (request.headers.get("x-real-ip") or "").strip()
    if real_ip and _parse_ip(real_ip) is not None:
        return real_ip

    forwarded = request.headers.get("x-forwarded-for") or ""
    hops = [part.strip() for part in forwarded.split(",") if part.strip()]
    for hop in reversed(hops):
        if _parse_ip(hop) is None:
            continue
        if not _is_trusted_proxy(hop):
            return hop
    return peer
