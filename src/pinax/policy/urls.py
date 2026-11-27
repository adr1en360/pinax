from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlparse

from .errors import URLViolation

BLOCKED_NETWORKS = (ipaddress.ip_network("100.64.0.0/10"),)  # carrier-grade NAT


def host_allowed(host: str, allowed_domains: set[str]) -> bool:
    host = host.lower().rstrip(".")
    return any(host == domain or host.endswith(f".{domain}") for domain in allowed_domains)


def _blocked_address(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    ):
        return True
    return any(ip.version == net.version and ip in net for net in BLOCKED_NETWORKS)


async def check_url(
    url: str,
    allowed_domains: set[str],
    *,
    required_host: str | None = None,
) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise URLViolation("only https URLs are allowed")
    if parsed.username or parsed.password:
        raise URLViolation("URL userinfo is not allowed")
    if parsed.port not in (None, 443):
        raise URLViolation("only port 443 is allowed")
    host = (parsed.hostname or "").lower()
    if not host:
        raise URLViolation("URL has no host")
    if required_host and host != required_host:
        raise URLViolation(f"host must be {required_host}")
    if not host_allowed(host, allowed_domains):
        raise URLViolation(f"host is not allowed: {host}")

    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise URLViolation(f"cannot resolve {host}") from exc
    for info in infos:
        address = info[4][0].split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise URLViolation(f"unparseable address for {host}") from exc
        if _blocked_address(ip):
            raise URLViolation(f"{host} resolves to a blocked address")
