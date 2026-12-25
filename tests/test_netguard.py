"""The MCP server refuses private and local targets by default; the CLI fetch path is unchanged. All offline."""

import http.server
import os
import socket
import threading
import unittest
from unittest import mock

from mentionscope import mcp, netguard, scanner
from tests.test_mcp import call, text  # noqa: F401  (shared helpers)

HOME = b"<html lang=en><head><title>Local box</title></head><body><h1>Local</h1><p>Hello there.</p></body></html>"


class Handler(http.server.BaseHTTPRequestHandler):
    hits = []

    def do_GET(self):
        type(self).hits.append(self.path)
        if self.path == "/bounce":
            self.send_response(302)
            self.send_header("Location", "http://blocked.test/secret")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(HOME)

    def log_message(self, *a):
        pass


class LocalSite:
    def __enter__(self):
        Handler.hits = []
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.t = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.t.start()
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.t.join(5)


def resolver_for(mapping):
    def resolve(host, port, type=0):
        if host not in mapping:
            raise socket.gaierror("no such host")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in mapping[host]]

    return resolve


class CheckUrl(unittest.TestCase):
    def blocked(self, url, **m):
        with self.assertRaises(netguard.BlockedTarget):
            netguard.check_url(url, resolver_for(m))

    def test_literal_addresses_that_must_be_refused(self):
        for ip in (
            "127.0.0.1",
            "[::1]",
            "10.1.2.3",
            "172.16.0.9",
            "192.168.1.1",
            "169.254.169.254",
            "[fd00:ec2::254]",
            "[fd12::1]",
            "[fe80::1]",
            "100.64.0.1",
            "0.0.0.0",
            "224.0.0.1",
            "240.0.0.1",
            "[::ffff:127.0.0.1]",
            "[::ffff:10.0.0.1]",
        ):
            with self.subTest(ip):
                self.blocked(f"http://{ip}/")

    def test_ipv6_forms_that_carry_a_private_ipv4_are_refused(self):
        for ip in (
            "[::127.0.0.1]",  # IPv4-compatible
            "[::7f00:1]",
            "[::10.0.0.5]",
            "[::169.254.169.254]",
            "[::ffff:7f00:1]",  # IPv4-mapped, hex form
            "[::ffff:a9fe:a9fe]",
            "[64:ff9b::7f00:1]",  # NAT64
            "[64:ff9b::a9fe:a9fe]",
            "[64:ff9b::10.0.0.1]",
            "[2002:7f00:1::]",  # 6to4
            "[2002:a9fe:a9fe::1]",
        ):
            with self.subTest(ip):
                self.blocked(f"http://{ip}/")

    def test_ipv6_with_a_public_ipv4_inside_is_not_refused_for_that_reason(self):
        netguard.check_url("http://[64:ff9b::808:808]/", resolver_for({}))  # NAT64 for 8.8.8.8

    def test_a_name_is_refused_if_any_address_is_private(self):
        self.blocked("https://mixed.test/", **{"mixed.test": ["93.184.216.34", "10.0.0.5"]})
        self.blocked("https://localhost/", localhost=["127.0.0.1"])

    def test_public_names_and_addresses_pass(self):
        netguard.check_url("https://example.test/", resolver_for({"example.test": ["93.184.216.34"]}))
        netguard.check_url("http://93.184.216.34:8080/x", resolver_for({}))

    def test_unresolvable_names_pass_so_the_fetch_reports_a_normal_error(self):
        netguard.check_url("https://nope.test/", resolver_for({}))

    def test_other_schemes_and_hostless_urls_are_refused(self):
        for u in ("file:///etc/passwd", "ftp://example.test/", "http:///x", "gopher://x.test/"):
            with self.subTest(u):
                self.blocked(u, **{"x.test": ["93.184.216.34"], "example.test": ["93.184.216.34"]})

    def test_message_names_the_opt_in(self):
        with self.assertRaises(netguard.BlockedTarget) as cm:
            netguard.check_url("http://10.0.0.1/", resolver_for({}))
        self.assertIn("MENTIONSCOPE_MCP_ALLOW_PRIVATE=1", str(cm.exception))


class Redirects(unittest.TestCase):
    def guard(self, url):
        if "blocked.test" in url:
            raise netguard.BlockedTarget("blocked")

    def test_fetch_stops_at_a_redirect_to_a_refused_address(self):
        with LocalSite() as s:
            st, final, _ = scanner.fetch(f"http://127.0.0.1:{s.port}/bounce", self.guard)
            self.assertEqual((st, final), ("ERR:BlockedTarget", None))
            st, final, body, _ = scanner.fetch_raw(f"http://127.0.0.1:{s.port}/bounce", None, self.guard)
            self.assertEqual(st, "ERR:BlockedTarget")
            self.assertEqual(Handler.hits, ["/bounce", "/bounce"])  # nothing was requested from blocked.test

    def test_fetch_without_a_guard_is_unchanged(self):
        with LocalSite() as s:
            st, final, html = scanner.fetch(f"http://127.0.0.1:{s.port}/")
            self.assertEqual(st, 200)
            self.assertIn("Local box", html)
            st, _, body, ctype = scanner.fetch_raw(f"http://127.0.0.1:{s.port}/")
            self.assertEqual((st, ctype), (200, "text/html"))

    def test_guard_sees_every_url_including_the_first(self):
        seen = []
        with LocalSite() as s:
            scanner.fetch(f"http://127.0.0.1:{s.port}/", seen.append)
        self.assertEqual(seen, [f"http://127.0.0.1:{s.port}/"])


class McpDefaults(unittest.TestCase):
    def srv(self, **kw):
        return mcp.Server(root=os.getcwd(), log=lambda m: None, **kw)

    def test_scan_and_pages_refuse_local_and_private_targets_without_a_request(self):
        targets = (
            "localhost",
            "127.0.0.1",
            "http://10.0.0.8/",
            "192.168.0.1",
            "http://169.254.169.254/latest/meta-data/",
        )
        with LocalSite() as s:
            srv = self.srv()
            for t in targets + (f"http://127.0.0.1:{s.port}/",):
                for tool in ("scan", "pages"):
                    with self.subTest(tool=tool, target=t):
                        r = call(srv, tool, {"target": t})
                        self.assertTrue(r["isError"], text(r))
                        self.assertIn("MENTIONSCOPE_MCP_ALLOW_PRIVATE=1", text(r))
            self.assertEqual(Handler.hits, [])

    def test_ipv6_literals_are_not_accepted_as_targets_at_all(self):
        # scanner.normalize does not take bracketed IPv6 hosts, so nothing is fetched for them even with the guard off.
        for t in ("http://[::1]:8080/", "http://[fd00:ec2::254]/"):
            r = call(self.srv(allow_private=True), "scan", {"target": t})
            self.assertIn("invalid input", text(r))

    def test_opt_in_by_argument_and_by_environment(self):
        with LocalSite() as s:
            target = f"http://127.0.0.1:{s.port}/"
            r = call(self.srv(allow_private=True), "scan", {"target": target})
            self.assertFalse(r["isError"], text(r))
            self.assertIn("/", Handler.hits)
            with mock.patch.dict(os.environ, {"MENTIONSCOPE_MCP_ALLOW_PRIVATE": "1"}):
                r = call(self.srv(), "scan", {"target": target})
            self.assertFalse(r["isError"], text(r))
            with mock.patch.dict(os.environ, {"MENTIONSCOPE_MCP_ALLOW_PRIVATE": "yes"}):
                r = call(self.srv(), "scan", {"target": target})
            self.assertTrue(r["isError"])  # only the exact value 1 turns it on

    def test_a_redirect_to_a_private_address_becomes_a_clear_error(self):
        def public_then_bounce(url):  # lets the local test site through, refuses what it redirects to
            if "blocked.test" in url:
                raise netguard.BlockedTarget("private")

        with LocalSite() as s:
            srv = self.srv()
            srv.scan_fn = lambda t: scanner.scan(t, guard=public_then_bounce)
            srv._guard_scan = None
            r = call(srv, "scan", {"target": f"http://127.0.0.1:{s.port}/bounce"})
            self.assertTrue(r["isError"], text(r))
            self.assertIn("redirected to a private or local address", text(r))

    def test_injected_fakes_are_not_pre_checked(self):
        srv = mcp.Server(scan_fn=lambda t: scanner.Report(t, "u", 200, []), log=lambda m: None)
        self.assertFalse(call(srv, "scan", {"target": "127.0.0.1"})["isError"])

    def test_cli_scan_still_reaches_local_sites(self):
        with LocalSite() as s:
            rep = scanner.scan(f"http://127.0.0.1:{s.port}/")
            self.assertEqual(rep.http, 200)


if __name__ == "__main__":
    unittest.main()
