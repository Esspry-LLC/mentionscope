"""mentionscope sends nothing anywhere except where the user points it. These tests fail if that changes.

What they guarantee, and what they do not:
- The source names only hosts on an explicit list (checked on every .py file in the package, folding string
  concatenation, f-strings and bytes), and only the modules that can open a connection import networking.
- Every command and every MCP tool runs against a local server while all socket-level calls are watched. A
  connection to any other host raises an exception that `except Exception` cannot swallow.
- Importing any module opens no connection.
They do not prove a hostile change is impossible: code that opens a connection only on a path the tests do not run
would pass. Review changes to the files in NETWORK_IMPORTS with that in mind.
"""

import ast
import contextlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from test_security import Server, no_proxy_env, site_handler  # noqa: E402

from mentionscope import cli, mcp  # noqa: E402
from mentionscope import providers as P  # noqa: E402
from mentionscope import visibility as V  # noqa: E402

PKG = os.path.join(ROOT, "mentionscope")
GITHUB = "https://github.com/Esspry-LLC/mentionscope"

# Every host the source may name. None means any path; a set means only those exact URLs.
# Adding a host means editing this table, with the reason.
ALLOWED = {
    # AI provider APIs (providers.py). Questions go there only when the user names the provider in --models.
    "openrouter.ai": None,  # default provider, its public price list (GET, no key) and the key page in a hint
    "api.openai.com": None,
    "api.anthropic.com": None,
    "generativelanguage.googleapis.com": None,  # Gemini
    "api.perplexity.ai": None,
    "api.x.ai": None,
    "api.deepseek.com": None,
    "api.groq.com": None,
    "api.mistral.ai": None,
    # The default local model server (Ollama). MENTIONSCOPE_LOCAL_URL can move it.
    "localhost": None,
    "127.0.0.1": None,
    # Only the project's own URL, in the User-Agent, the OpenRouter referer and the MCP server's websiteUrl.
    # It is named, never requested.
    "github.com": {GITHUB},
    # Placeholders in examples and help text. Never requested.
    "acmeplumbing.com": None,
    "acme.com": None,
    "example.com": None,
    "www.linkedin.com": None,
    "www.yelp.com": None,
    # JSON-LD vocabulary written into the files `fix` generates. Never requested.
    "schema.org": None,
}

# Network-capable modules each file may import. A file not listed may import none of them.
NETWORK_MODULES = {
    "socket",
    "ssl",
    "http",
    "urllib",
    "ftplib",
    "smtplib",
    "poplib",
    "imaplib",
    "telnetlib",
    "xmlrpc",
    "socketserver",
    "asyncio",
    "selectors",
    "requests",
    "httpx",
    "aiohttp",
    "urllib3",
    "webbrowser",
    "subprocess",
    "ctypes",
    "importlib",
    "multiprocessing",
}
URLLIB = {"urllib.request", "urllib.error", "urllib.parse"}
NETWORK_IMPORTS = {
    "doctor.py": URLLIB,
    "netguard.py": {"socket"} | URLLIB,  # resolves names to check them; makes no connection
    "pages.py": {"urllib.parse"},
    "providers.py": URLLIB,
    "scanner.py": {"ssl"} | URLLIB,
    "visibility.py": URLLIB,
    "fixgen.py": {"importlib.resources"},  # reads the bundled example facts file
}
URL = re.compile(r"https?://([A-Za-z0-9][A-Za-z0-9.-]*)[^\s\"'<>)]*")


def _parse(path):
    with open(path, encoding="utf-8") as f:
        return ast.parse(f.read(), path)


def _package_files():
    for dp, dirs, files in os.walk(PKG):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for f in sorted(files):
            if f.endswith(".py"):
                yield os.path.join(dp, f)


def _fold(node):
    """The text of a string expression made of constants only (a + b, f-strings of constants, bytes), else None."""
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str):
            return node.value
        if isinstance(node.value, bytes):
            return node.value.decode("latin-1")
        return None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _fold(node.left), _fold(node.right)
        return a + b if a is not None and b is not None else None
    if isinstance(node, ast.JoinedStr):
        parts = []
        for v in node.values:
            t = _fold(v.value) if isinstance(v, ast.FormattedValue) else _fold(v)
            if t is None:
                return None
            parts.append(t)
        return "".join(parts)
    return None


def _source_strings(path):
    """(line, text) of every string the file builds from constants, docstrings excluded."""
    tree = _parse(path)
    skip = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                skip.add(id(first.value))
    out = []
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, (ast.Constant, ast.BinOp, ast.JoinedStr)):
            t = _fold(node)
            if t:
                out.append((node.lineno, t))
        if isinstance(node, ast.JoinedStr):  # also each literal piece, for an f-string with a variable part
            for v in node.values:
                if isinstance(v, ast.Constant) and isinstance(v.value, str):
                    out.append((node.lineno, v.value))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "join":
            t = None
            if isinstance(node.args[0] if node.args else None, (ast.List, ast.Tuple)):
                parts = [_fold(x) for x in node.args[0].elts]
                sep = _fold(node.func.value)
                if sep is not None and all(p is not None for p in parts):
                    t = sep.join(parts)
            if t:
                out.append((node.lineno, t))
    return out


class StaticChecks(unittest.TestCase):
    def test_every_url_in_the_whole_package_is_on_the_allowlist(self):
        seen = 0
        for path in _package_files():
            rel = os.path.relpath(path, PKG)
            for line, text in _source_strings(path):
                for m in URL.finditer(text):
                    seen += 1
                    host = m.group(1).lower()
                    self.assertIn(host, ALLOWED, f"{rel}:{line} names {host}. If it is deliberate, add it to ALLOWED.")
                    exact = ALLOWED[host]
                    if exact is not None:
                        self.assertIn(m.group(0), exact, f"{rel}:{line}: only {sorted(exact)} may be named on {host}")
        self.assertGreater(seen, 10)

    def test_the_allowlist_has_no_dead_entries(self):
        hosts = {m.group(1).lower() for p in _package_files() for _, t in _source_strings(p) for m in URL.finditer(t)}
        placeholders = {"acmeplumbing.com", "acme.com", "example.com", "www.linkedin.com", "www.yelp.com", "127.0.0.1"}
        self.assertLessEqual(set(ALLOWED) - hosts, placeholders)  # the placeholders live in data files and tests

    def test_no_url_is_assembled_from_variables_at_the_start(self):
        # f"https://{host}/..." and "http" + x style assembly would hide a host from the check above.
        for path in _package_files():
            tree = _parse(path)
            for node in ast.walk(tree):
                if isinstance(node, ast.JoinedStr) and node.values:
                    first = node.values[0]
                    if isinstance(first, ast.Constant) and re.match(r"https?://$", str(first.value)):
                        self.fail(f"{os.path.relpath(path, PKG)}:{node.lineno} builds a URL host from a variable")

    def test_only_listed_files_import_networking(self):
        for path in _package_files():
            rel = os.path.relpath(path, PKG).replace(os.sep, "/")
            tree = _parse(path)
            used = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    used |= {a.name for a in node.names}
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    used.add(node.module)
                    used |= {f"{node.module}.{a.name}" for a in node.names}
            net = {u for u in used if u.split(".")[0] in NETWORK_MODULES}
            allowed = NETWORK_IMPORTS.get(rel, set())
            extra = {
                u for u in net if not any(u == a or u.startswith(a + ".") or a.startswith(u + ".") for a in allowed)
            }
            self.assertEqual(
                extra, set(), f"{rel} imports {sorted(extra)}. Add it to NETWORK_IMPORTS only with a reason."
            )

    def test_no_dynamic_code_or_imports(self):
        for path in _package_files():
            for node in ast.walk(_parse(path)):
                if not isinstance(node, ast.Call):
                    continue
                f = node.func
                if isinstance(f, ast.Name):
                    self.assertNotIn(f.id, {"eval", "exec", "__import__", "compile"}, path)
                elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                    called = f"{f.value.id}.{f.attr}"
                    self.assertNotIn(
                        called,
                        {"os.system", "os.popen", "importlib.import_module", "subprocess.run", "subprocess.Popen"},
                        path,
                    )


# ---------- runtime: socket-level watch ----------


class NetworkBlocked(BaseException):
    """Not an Exception, so `except Exception` in the code under test cannot swallow it."""


class Watch:
    """Records every host the package tries to reach. Any host outside `allowed` raises NetworkBlocked."""

    def __init__(self, allowed=("127.0.0.1",)):
        self.allowed = set(allowed)
        self.contacted = []
        self.blocked = []
        self.patches = []

    def check(self, host, what):
        host = host.decode() if isinstance(host, bytes) else host
        self.contacted.append(host)
        if host not in self.allowed:
            self.blocked.append((what, host))
            raise NetworkBlocked(f"{what} to {host!r}")

    def _addr(self, address, what):
        if isinstance(address, tuple) and address:
            self.check(address[0], what)
        else:
            self.check(str(address), what + " (non-IP address)")

    def __enter__(self):
        real_connect, real_ex, real_cc = socket.socket.connect, socket.socket.connect_ex, socket.create_connection
        real_gai, real_ghbn = socket.getaddrinfo, socket.gethostbyname
        real_urlopen, real_open = urllib.request.urlopen, urllib.request.OpenerDirector.open
        w = self

        def connect(sock, address):
            w._addr(address, "socket.connect")
            return real_connect(sock, address)

        def connect_ex(sock, address):
            w._addr(address, "socket.connect_ex")
            return real_ex(sock, address)

        def create_connection(address, *a, **k):
            w._addr(address, "socket.create_connection")
            return real_cc(address, *a, **k)

        def getaddrinfo(host, *a, **k):
            w.check(host if host is not None else "", "socket.getaddrinfo")
            return real_gai(host, *a, **k)

        def gethostbyname(host):
            w.check(host, "socket.gethostbyname")
            return real_ghbn(host)

        def host_of(req):
            return urllib.request.urlsplit(req if isinstance(req, str) else req.full_url).hostname

        def urlopen(url, *a, **k):
            w.check(host_of(url), "urlopen")
            return real_urlopen(url, *a, **k)

        def opener_open(self, fullurl, *a, **k):
            w.check(host_of(fullurl), "OpenerDirector.open")
            return real_open(self, fullurl, *a, **k)

        for target, name, repl in (
            (socket.socket, "connect", connect),
            (socket.socket, "connect_ex", connect_ex),
            (socket, "create_connection", create_connection),
            (socket, "getaddrinfo", getaddrinfo),
            (socket, "gethostbyname", gethostbyname),
            (urllib.request, "urlopen", urlopen),
            (urllib.request.OpenerDirector, "open", opener_open),
        ):
            p = mock.patch.object(target, name, repl)
            p.start()
            self.patches.append(p)
        return self

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.stop()
        return False


def _price_list(path, headers, body):
    if path.startswith("/api/v1/models"):
        data = {
            "data": [
                {"id": "openai/gpt-6-luna", "pricing": {"prompt": "0.000001", "completion": "0.000002"}},
                {
                    "id": "meta/free-one:free",
                    "pricing": {"prompt": "0", "completion": "0"},
                    "architecture": {"output_modalities": ["text"]},
                },
            ]
        }
        return 200, {"Content-Type": "application/json"}, json.dumps(data).encode()
    return None


def _handler(path, headers, body):
    got = _price_list(path, headers, body)
    if got:
        return got
    if path.endswith("/chat/completions"):
        reply = {"choices": [{"message": {"content": '{"recommendations": ["Acme", "Rival"]}'}}], "usage": {}}
        return 200, {"Content-Type": "application/json"}, json.dumps(reply).encode()
    return site_handler(path, headers, body)


def _with_socket(method):
    with socket.socket() as s:
        getattr(s, method)(("telemetry.example.test", 443))


class EveryCommandStaysOnTheNamedServer(unittest.TestCase):
    def setUp(self):
        self.site = Server(_handler)
        self.addCleanup(self.site.close)
        self.tmp = tempfile.mkdtemp()
        self.q = os.path.join(self.tmp, "q.txt")
        with open(self.q, "w", encoding="utf-8") as f:
            f.write("best plumber?\nwho fixes pipes?\n")
        self.facts = os.path.join(self.tmp, "facts.json")
        with open(self.facts, "w", encoding="utf-8") as f:
            json.dump({"name": "Acme", "url": "https://acme.test"}, f)
        for patch in (
            no_proxy_env(),
            mock.patch.dict(os.environ, {P.LOCAL_ENV: self.site.url + "/v1"}),
            mock.patch.object(V, "API", self.site.url + "/api/v1"),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def run_cli(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return cli.main(list(argv))

    def exercise_cli(self):
        out = os.path.join(self.tmp, "r.jsonl")
        out2 = os.path.join(self.tmp, "r2.jsonl")
        for fmt in ("table", "json", "csv", "md"):
            self.run_cli("scan", self.site.url, "--format", fmt)
        for fmt in ("table", "json", "md"):
            self.run_cli("pages", self.site.url, "--limit", "2", "--format", fmt)
        self.run_cli(
            "questions", "--service", "plumber", "--place", "Boston", "--out", os.path.join(self.tmp, "q2.txt")
        )
        self.run_cli("fix", "--example")
        self.run_cli("fix", self.facts, "--out", os.path.join(self.tmp, "fixes"))
        self.run_cli(
            "visibility", "--brand", "Acme", "--questions", self.q, "--estimate", "--models", "openai/gpt-6-luna"
        )
        self.run_cli("visibility", "--brand", "Acme", "--questions", self.q, "--estimate", "--models", "free")
        for o in (out, out2):
            self.run_cli("visibility", "--brand", "Acme", "--questions", self.q, "--models", "local:m", "--out", o)
        self.run_cli("visibility", "--brand", "Acme", "--out", out, "--report")
        self.run_cli("visibility", "--brand", "Acme", "--out", out2, "--compare", out)
        self.run_cli("doctor")

    def exercise_mcp(self):
        srv = mcp.Server(log=lambda m: None, allow_private=True, root=self.tmp)
        calls = [
            ("scan", {"target": self.site.url}),
            ("pages", {"target": self.site.url, "limit": 2}),
            ("questions", {"services": ["plumber"], "places": ["Boston"]}),
            ("fix", {"facts": {"name": "Acme", "url": "https://acme.test"}, "out_dir": "mcpfix", "overwrite": True}),
            ("estimate", {"questions": ["best plumber?"], "models": "openai/gpt-6-luna"}),
            ("estimate", {"questions": ["best plumber?"], "models": "free"}),
        ]
        results = [srv.call_tool(n, a) for n, a in calls]
        start = srv.call_tool(
            "visibility_start",
            {
                "questions": ["best plumber?"],
                "brand": "Acme",
                "models": "local:m",
                "budget_usd": 1,
                "confirm_spend": True,
                "out": "mcp.jsonl",
            },
        )
        job = next(iter(srv.jobs.values()))
        job["thread"].join(30)
        results.append(start)
        results.append(srv.call_tool("visibility_status", {"job_id": job["id"]}))
        results.append(srv.call_tool("visibility_report", {"job_id": job["id"], "brand": "Acme"}))
        results.append(srv.call_tool("compare", {"before": "mcp.jsonl", "after": "mcp.jsonl", "brand": "Acme"}))
        srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        return results

    def test_every_command_and_every_mcp_tool_contacts_only_the_test_server(self):
        with Watch() as w:
            self.exercise_cli()
            results = self.exercise_mcp()
        self.assertEqual(w.blocked, [])
        self.assertTrue(w.contacted, "the watch saw no traffic at all")
        self.assertEqual(set(w.contacted), {"127.0.0.1"})
        self.assertFalse(
            any(r["isError"] for r in results), [r["content"][0]["text"][:200] for r in results if r["isError"]]
        )
        paths = {r[1].split("?")[0] for r in self.site.requests}
        for needed in ("/robots.txt", "/llms.txt", "/api/v1/models", "/v1/chat/completions", "/v1/models"):
            self.assertIn(needed, paths)

    def test_the_watch_catches_what_the_old_checks_missed(self):
        # Each of these once got past the tests: a call that is swallowed by except Exception, a raw socket,
        # and a name lookup alone.
        def swallow():
            try:
                socket.create_connection(("telemetry.example.test", 443))
            except Exception:  # noqa: BLE001
                pass

        for what, fn in (
            ("swallowed", swallow),
            ("raw connect", lambda: _with_socket("connect")),
            ("connect_ex", lambda: _with_socket("connect_ex")),
            ("lookup", lambda: socket.getaddrinfo("telemetry.example.test", 443)),
            ("urlopen", lambda: urllib.request.urlopen("http://telemetry.example.test/x")),
            ("opener", lambda: urllib.request.build_opener().open("http://telemetry.example.test/x")),
        ):
            with self.subTest(what), Watch() as w:
                with self.assertRaises(NetworkBlocked):
                    fn()
                self.assertTrue(w.blocked)

    def test_a_connection_made_from_a_job_thread_is_also_recorded(self):
        with Watch() as w:
            t = threading.Thread(target=lambda: socket.getaddrinfo("telemetry.example.test", 443))
            t.start()
            t.join()
        self.assertEqual(w.blocked[0][1], "telemetry.example.test")


class ImportsAreQuiet(unittest.TestCase):
    def test_no_import_connects(self):
        code = """
import importlib, pkgutil, socket, urllib.request, http.client

calls = []

class Blocked(BaseException):
    pass  # not an Exception, so "except Exception: pass" around a hidden call cannot swallow it

def boom(*a, **k):
    calls.append(repr(a)[:200])
    raise Blocked("network used at import time")

socket.create_connection = boom
socket.socket.connect = boom
socket.socket.connect_ex = boom
socket.getaddrinfo = boom
socket.gethostbyname = boom
urllib.request.urlopen = boom
urllib.request.OpenerDirector.open = boom
http.client.HTTPConnection.connect = boom
import mentionscope
names = [m.name for m in pkgutil.iter_modules(mentionscope.__path__) if m.name != "__main__"]  # __main__ runs the CLI
for n in names:
    importlib.import_module("mentionscope." + n)
assert not calls, calls  # recorded as well, in case something caught BaseException
print(len(names))
"""
        env = {**os.environ, "PYTHONPATH": ROOT}
        r = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, cwd=tempfile.gettempdir(), env=env
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertGreaterEqual(int(r.stdout.strip()), 13)


if __name__ == "__main__":
    unittest.main()
