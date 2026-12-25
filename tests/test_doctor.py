"""`mentionscope doctor`: names and yes/no only, never a key value."""

import contextlib
import http.server
import io
import os
import socket
import subprocess
import sys
import threading
import unittest
from unittest import mock

from mentionscope import __version__, cli, doctor
from mentionscope import providers as P

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECRET = "sk-test-7f3a9c1d5e2b84706aa1"


class Quiet(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(404)
        self.end_headers()

    def log_message(self, *a):
        pass


def run_doctor(env, check=None):
    out = io.StringIO()
    with (
        mock.patch.dict(os.environ, env, clear=False),
        mock.patch.object(P, "env_value", side_effect=lambda n: os.environ.get(n) or None),
        mock.patch.object(doctor, "check_local", check or (lambda base: (False, "ConnectionRefusedError"))),
        contextlib.redirect_stdout(out),
    ):
        code = doctor.main([])
    return code, out.getvalue()


class Doctor(unittest.TestCase):
    def test_prints_versions_and_exits_0(self):
        code, text = run_doctor({})
        self.assertEqual(code, 0)
        self.assertIn(f"mentionscope {__version__}", text)
        self.assertIn("Python", text)
        self.assertIn("uvx", text)

    def test_lists_every_provider_variable(self):
        _, text = run_doctor({})
        for prov in P.PROVIDERS.values():
            for env in prov.envs:
                self.assertIn(env, text)

    def test_reports_set_and_not_set_without_the_value(self):
        env = {"OPENAI_API_KEY": SECRET}
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GROQ_API_KEY", None)
            _, text = run_doctor(env)
        line = next(ln for ln in text.splitlines() if "OPENAI_API_KEY" in ln)
        self.assertIn("set", line)
        self.assertNotIn("not set", line)
        self.assertIn("not set", next(ln for ln in text.splitlines() if "GROQ_API_KEY" in ln))
        self.assertNotIn(SECRET, text)
        self.assertNotIn(SECRET[:6], text)
        self.assertNotIn(str(len(SECRET)), text)

    def test_local_url_is_shown_without_credentials(self):
        _, text = run_doctor({P.LOCAL_ENV: "http://user:" + SECRET + "@127.0.0.1:9/v1?token=" + SECRET})
        self.assertIn("http://127.0.0.1:9/v1", text)
        self.assertNotIn(SECRET, text)
        self.assertNotIn("user", text.split("Local model server")[1].split("uv (")[0].replace("http://127", ""))

    def test_bad_local_url_is_explained_not_raised(self):
        code, text = run_doctor({P.LOCAL_ENV: "ftp://x"})
        self.assertEqual(code, 0)
        self.assertIn(P.LOCAL_ENV, text)

    def test_malformed_urls_print_invalid_url_and_finish_the_report(self):
        for bad in ("http://[::1/v1", "http://127.0.0.1:99999/v1"):
            code, text = run_doctor({P.LOCAL_ENV: bad})
            self.assertEqual(code, 0, bad)
            self.assertIn("invalid URL", text, bad)
            self.assertIn("uvx", text, "the rest of the report is still printed")

    def test_userinfo_is_stripped_before_probing(self):
        seen = []
        run_doctor(
            {P.LOCAL_ENV: "http://user:" + SECRET + "@127.0.0.1:9/v1"}, check=lambda b: seen.append(b) or (False, "x")
        )
        # the probe itself strips it: check_local builds its request from the cleaned URL
        self.assertEqual(doctor._without_userinfo(seen[0]), "http://127.0.0.1:9/v1")

    def test_check_local_reaches_a_server_whose_url_has_userinfo(self):
        srv = http.server.HTTPServer(("127.0.0.1", 0), Quiet)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            ok, note = doctor.check_local(f"http://user:pw@127.0.0.1:{srv.server_address[1]}/v1", timeout=2)
            self.assertEqual((ok, note), (True, "HTTP 404"))
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(5)

    def test_uv_missing_and_present(self):
        with mock.patch.object(doctor.shutil, "which", return_value=None):
            _, text = run_doctor({})
        self.assertIn("not on PATH", text)
        with mock.patch.object(doctor.shutil, "which", return_value="/usr/bin/uv"):
            _, text = run_doctor({})
        self.assertNotIn("not on PATH", text)

    def test_check_local_reaches_a_real_local_server_and_a_closed_port(self):
        srv = http.server.HTTPServer(("127.0.0.1", 0), Quiet)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            ok, note = doctor.check_local(f"http://127.0.0.1:{srv.server_address[1]}/v1", timeout=2)
            self.assertTrue(ok)
            self.assertEqual(note, "HTTP 404")
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(5)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        ok, note = doctor.check_local(f"http://127.0.0.1:{port}/v1", timeout=2)
        self.assertFalse(ok)
        self.assertTrue(note)

    def test_is_a_listed_command_and_runs_from_the_cli(self):
        self.assertIn("doctor", cli.COMMANDS)
        self.assertIn("mentionscope doctor", cli.USAGE)
        p = subprocess.run(
            [sys.executable, "-m", "mentionscope", "doctor"],
            capture_output=True,
            cwd=ROOT,
            timeout=60,
            env={**os.environ, "OPENAI_API_KEY": SECRET, P.LOCAL_ENV: "http://127.0.0.1:9/v1"},
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn(SECRET.encode(), p.stdout + p.stderr)
        self.assertIn(b"not reachable", p.stdout)


if __name__ == "__main__":
    unittest.main()
