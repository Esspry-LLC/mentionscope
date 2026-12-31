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


_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")  # deprecated ::a.b.c.d form; also holds :: and ::1


def _embedded_v4(ip: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    """IPv4 addresses an IPv6 address carries: mapped (::ffff:a.b.c.d), compatible (::a.b.c.d), NAT64
    (64:ff9b::a.b.c.d) and 6to4 (2002:a.b.c.d::). A connection to one reaches that IPv4 host."""
    found = []
    if ip.ipv4_mapped is not None:
        found.append(ip.ipv4_mapped)
    if ip in _IPV4_COMPATIBLE or ip in _NAT64:
        found.append(ipaddress.IPv4Address(ip.packed[-4:]))
    if ip.sixtofour is not None:
        found.append(ip.sixtofour)
    return found


def _blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip in _IPV4_COMPATIBLE:
            return True  # nothing public lives in ::/96
        if any(_blocked(v4) for v4 in _embedded_v4(ip)):
            return True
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
    http_error_308 = urllib.request.HTTPRedirectHandler.http_error_302  # Python 3.10 has no handler for 308

    def __init__(self, guard=None):
        self._guard = guard

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if self._guard is not None:
            self._guard(urljoin(req.full_url, newurl))
        # Python 3.10 refuses the code 308 here. For the GET requests made here it means the same as 307.
        return super().redirect_request(req, fp, 307 if code == 308 else code, msg, headers, newurl)


def opener(guard=None, context=None):
    """A urllib opener that calls guard(url), if given, before following each redirect. It follows HTTP 308 on every
    Python version."""
    handlers: list[urllib.request.BaseHandler] = [_CheckedRedirects(guard)]
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers)
