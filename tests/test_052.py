"""Regressions fixed in 0.5.2: HTTP 308 on Python 3.10, invalid ports and IPv6 addresses."""

import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from mentionscope import netguard, scanner


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        target = {"/old": "/new", "/loop": "/loop"}.get(self.path)
        if target:
            self.send_response(308)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"<h1>moved here</h1>")


class PermanentRedirect(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.site = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_fetch_follows_308(self):
        status, final, text = scanner.fetch(self.site + "/old")
        self.assertEqual((status, final, str(text)), (200, self.site + "/new", "<h1>moved here</h1>"))

    def test_fetch_raw_follows_308(self):
        status, final, body, _ = scanner.fetch_raw(self.site + "/old")
        self.assertEqual((status, final, body), (200, self.site + "/new", b"<h1>moved here</h1>"))

    def test_a_loop_of_308_ends(self):
        self.assertEqual(scanner.fetch(self.site + "/loop")[0], 308)

    def test_guard_sees_the_target(self):
        seen = []
        self.assertEqual(scanner.fetch(self.site + "/old", guard=seen.append)[0], 200)
        self.assertEqual(seen, [self.site + "/old", self.site + "/new"])

    def test_guard_can_refuse_the_target(self):
        def guard(url):
            if url.endswith("/new"):
                raise netguard.BlockedTarget("no")

        self.assertEqual(scanner.fetch(self.site + "/old", guard=guard)[0], "ERR:BlockedTarget")


class Addresses(unittest.TestCase):
    def test_readable_url_with_an_invalid_port_is_returned_unchanged(self):
        for url in ("https://acme.com:99999/a", "https://acme.com:abc/a"):
            self.assertEqual(scanner.readable_url(url), url)

    def test_readable_url_keeps_ipv6_brackets(self):
        for url in ("http://[2001:db8::1]:8080/a", "http://[2001:db8::1]/a"):
            self.assertEqual(scanner.readable_url(url), url)

    def test_no_ipv6_literal_is_a_target(self):
        for host in ("[2001:db8::1]", "[::ffff:192.0.2.1]"):
            self.assertEqual(scanner.normalize(f"http://{host}:8080/a"), (None, None, None))


if __name__ == "__main__":
    unittest.main()
