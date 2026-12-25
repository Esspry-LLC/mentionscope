"""Refuse fetches that would reach the machine's own network (used by the MCP server by default).

An MCP client, and any web page an agent has read, can ask the server to scan or audit an address. Without a guard
that request could reach localhost, a router, a cloud metadata service (169.254.169.254) or another host on the
private network, and the report would show what is there. The check below looks at every address a name resolves
to, and again at every redirect.

Limit: the name is resolved once here and again by the HTTP client when it connects. A DNS server that answers
differently the second time (DNS rebinding) is not stopped by this check alone.
"""

from __future__ import annotations

import ipaddress
import socket
import urllib.request
from urllib.parse import urljoin, urlsplit


class BlockedTarget(ValueError):
    """The address is on a private, loopback, link-local or otherwise non-public network."""


def _blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    # is_global is False for private, loopback, link-local (incl. 169.254.169.254), shared 100.64/10, unspecified,
    # reserved and documentation ranges. Multicast is listed on its own because some are "global" by flag.
    return ip.is_multicast or not ip.is_global


def check_url(url: str, resolver=socket.getaddrinfo) -> None:
    """Raise BlockedTarget if the URL's host is, or resolves to, a non-public address. Unresolvable names pass."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as e:
        raise BlockedTarget(f"not a valid URL: {e}") from None
    if parts.scheme not in ("http", "https"):
        raise BlockedTarget(f"only http and https addresses are allowed, not {parts.scheme or 'none'}")
    if not host:
        raise BlockedTarget("the address has no host")
    try:
        literal = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        literal = None
    if literal is not None:
        found = [literal]
    else:
        try:
            infos = resolver(host, port, type=socket.SOCK_STREAM)
        except OSError:
            return  # cannot resolve: the fetch itself will fail with a normal error
        found = []
        for info in infos:
            try:
                found.append(ipaddress.ip_address(info[4][0].split("%")[0]))
            except ValueError:
                continue
    for ip in found:
        if _blocked(ip):
            raise BlockedTarget(
                f"{host} resolves to {ip}, an address on a private or local network. "
                "The MCP server only fetches public sites. Set MENTIONSCOPE_MCP_ALLOW_PRIVATE=1 in the server's "
                "environment to allow this."
            )


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, guard):
        self._guard = guard

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self._guard(urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def opener(guard, context=None):
    """A urllib opener that calls guard(url) before following each redirect."""
    handlers: list[urllib.request.BaseHandler] = [_CheckedRedirects(guard)]
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers)
