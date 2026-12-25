"""`mentionscope doctor`: a short environment check to paste into a bug report.

Prints names and yes/no answers only. It never prints a key, a key's length or any part of one.
The only network request is to the local model server address, with a short timeout.
"""

from __future__ import annotations

import platform
import shutil
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from . import __version__
from . import providers as P

LOCAL_TIMEOUT = 2.0


def _opener_without_proxy():
    # A local server is reached directly, whatever HTTP(S)_PROXY says.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check_local(base: str, timeout: float = LOCAL_TIMEOUT) -> tuple[bool, str]:
    """(reachable, note). Any HTTP answer counts as reachable: the server is there, whatever it says."""
    url = _without_userinfo(base).rstrip("/") + "/models"
    req = urllib.request.Request(url, headers={"User-Agent": P.UA})
    try:
        with _opener_without_proxy().open(req, timeout=timeout) as r:
            return True, f"HTTP {r.status}"
    except urllib.error.HTTPError as e:
        e.close()
        return True, f"HTTP {e.code}"
    except Exception as e:  # noqa: BLE001 - any failure to connect is the answer
        reason = getattr(e, "reason", e)
        return False, type(reason).__name__


def _without_userinfo(base: str) -> str:
    """The URL without user:pass@ and without a query or fragment (urllib would read the userinfo as part of the host)."""
    p = urlsplit(base)
    host = p.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    return f"{p.scheme}://{host}{':' + str(p.port) if p.port else ''}{p.path}"


def _shown_url(base: str) -> str:
    """The server address without credentials or query, so a pasted report leaks nothing.
    Raises ValueError for a URL that cannot be parsed (bad IPv6 literal, port out of range)."""
    p = urlsplit(base)
    p.port  # noqa: B018 - raises ValueError for a port out of range
    return _without_userinfo(base) if p.hostname else "?"


def report(check=None) -> list[str]:
    check = check or check_local
    lines = [
        f"mentionscope {__version__}",
        f"Python        {platform.python_version()} ({platform.python_implementation()}) on {platform.system()}",
        "",
        "Provider keys (environment variable names only; values are never shown)",
    ]
    for prov in P.PROVIDERS.values():
        if not prov.envs:
            continue
        for env in prov.envs:
            state = "set" if P.env_value(env) else "not set"
            lines.append(f"  {env:<22} {state:<8} {prov.name}:")
    lines.append("")
    lines.append(f"Local model server ({P.LOCAL_ENV})")
    try:
        base = P.local_base()
    except ValueError as e:
        lines.append(f"  {e}")
    else:
        origin = "from " + P.LOCAL_ENV if P.env_value(P.LOCAL_ENV) else "default"
        try:
            shown = _shown_url(base)
            ok, note = check(base)
        except ValueError:
            lines.append(f"  invalid URL (from {P.LOCAL_ENV}); fix it and run doctor again")
        else:
            lines.append(f"  {shown} ({origin}): {'reachable, ' + note if ok else 'not reachable (' + note + ')'}")
    lines.append("")
    lines.append("uv (needed for the uvx install of the MCP server)")
    for tool in ("uv", "uvx"):
        found = shutil.which(tool)
        lines.append(f"  {tool:<4} {'on PATH' if found else 'not on PATH'}")
    return lines


def build_parser():
    import argparse

    return argparse.ArgumentParser(
        prog="mentionscope doctor",
        description="Print the version, the Python version, which provider key variables are set (names only), "
        "whether the local model server answers and whether uv is on PATH. Always exits 0.",
    )


def main(argv=None):
    build_parser().parse_args(argv)
    print("\n".join(report()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
