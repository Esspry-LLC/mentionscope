"""Small I/O helpers that behave the same on Windows, macOS and Linux."""

from __future__ import annotations

import argparse
import locale
import sys


def read_text(path: str) -> str:
    """Read a text file whatever wrote it: UTF-8 with or without BOM, UTF-16 (PowerShell 5 '>'),
    or the system code page as a last resort."""
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode(locale.getpreferredencoding(False) or "latin-1", "replace")


def utf8_stdio():
    """Print UTF-8 so Arabic, Chinese or emoji in results never crash a Windows console or redirect."""
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]  # TextIO has no reconfigure; real console streams do
        except (AttributeError, ValueError):
            pass


def score_threshold(v: str) -> int:
    """argparse type for --fail-under: a whole number from 0 to 100."""
    try:
        n = int(v)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a whole number from 0 to 100") from None
    if not 0 <= n <= 100:
        raise argparse.ArgumentTypeError("must be a whole number from 0 to 100")
    return n


def positive_int(v: str) -> int:
    n = int(v)
    if n < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return n
