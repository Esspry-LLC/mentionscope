"""--fail-under: the CI gate for `scan` and `pages`. Offline: fake reports and a fake fetcher."""

import contextlib
import io
import subprocess
import sys
import unittest
from unittest import mock

from mentionscope import cli, scanner
from mentionscope import pages as P
from mentionscope.scanner import Finding, Report

try:
    from test_pages import GOOD, make_fetcher, page  # python -m unittest discover -s tests
except ImportError:
    from tests.test_pages import GOOD, make_fetcher, page  # python -m unittest tests.test_fail_under


def report(name, readiness):
    """A reachable report whose readiness is exactly `readiness` (one failing check of the right weight)."""
    r = Report(domain=name, url="https://" + name, http=200)
    r.findings.append(Finding("title", 100 - readiness, readiness == 100, ""))
    return r


def dead(name="dead.test"):
    r = Report(domain=name, url="", http="ERR:URLError", unreachable=True)
    r.findings.append(Finding("reachable", 100, False, "homepage could not be fetched"))
    return r


class ScanGate(unittest.TestCase):
    def run_scan(self, reports, *flags):
        err = io.StringIO()
        with (
            mock.patch.object(cli, "scan", side_effect=reports),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(err),
        ):
            code = cli.scan_main([*(f"{i}.test" for i in range(len(reports))), *flags])
        return code, err.getvalue()

    def test_no_flag_keeps_the_old_exit_codes(self):
        self.assertEqual(self.run_scan([report("a.test", 10)])[0], 0)
        self.assertEqual(self.run_scan([dead()])[0], 1)
        self.assertEqual(self.run_scan([dead(), report("b.test", 50)])[0], 0)

    def test_passes_at_and_above_the_threshold(self):
        self.assertEqual(self.run_scan([report("a.test", 70)], "--fail-under", "70")[0], 0)
        self.assertEqual(self.run_scan([report("a.test", 90)], "--fail-under", "70")[0], 0)

    def test_fails_below_the_threshold_and_names_the_site(self):
        code, err = self.run_scan([report("a.test", 69)], "--fail-under", "70")
        self.assertEqual(code, 1)
        self.assertIn("a.test scored 69/100, below --fail-under 70", err)

    def test_one_weak_site_among_many_fails_the_run(self):
        code, err = self.run_scan([report("a.test", 95), report("b.test", 40)], "--fail-under", "70")
        self.assertEqual(code, 1)
        self.assertIn("b.test", err)
        self.assertNotIn("a.test scored", err)

    def test_unreachable_site_fails_any_positive_threshold_but_not_zero(self):
        self.assertEqual(self.run_scan([dead(), report("b.test", 99)], "--fail-under", "1")[0], 1)
        self.assertEqual(self.run_scan([report("b.test", 0)], "--fail-under", "0")[0], 0)

    def test_unreachable_site_gets_one_stderr_line_at_any_threshold(self):
        for n in ("0", "50"):
            code, err = self.run_scan([dead("gone.test")], "--fail-under", n)
            self.assertEqual(code, 1)
            self.assertEqual(err.count("gone.test"), 1, err)
            self.assertIn("could not be reached", err)

    def test_zero_never_fails_a_site_that_was_read(self):
        self.assertEqual(self.run_scan([report("a.test", 0)], "--fail-under", "0")[0], 0)

    def test_output_is_still_printed(self):
        out = io.StringIO()
        with mock.patch.object(cli, "scan", return_value=report("a.test", 30)), contextlib.redirect_stdout(out):
            with contextlib.redirect_stderr(io.StringIO()):
                cli.scan_main(["a.test", "--fail-under", "50", "--format", "json"])
        self.assertIn('"readiness": 30', out.getvalue())

    def test_bad_values_are_usage_errors(self):
        for bad in ("-1", "101", "x", "7.5"):
            p = subprocess.run(
                [sys.executable, "-m", "mentionscope", "scan", "a.test", "--fail-under", bad],
                capture_output=True,
                timeout=60,
            )
            self.assertEqual(p.returncode, 2, bad)
            self.assertNotIn(b"Traceback", p.stderr)


def site(body_by_path):
    pages = {"https://acme.com/" + k: v for k, v in body_by_path.items()}
    pages["https://acme.com/sitemap.xml"] = (
        "<urlset>" + "".join(f"<url><loc>{u}</loc></url>" for u in pages) + "</urlset>"
    )
    return make_fetcher(pages)


class PagesGate(unittest.TestCase):
    def run_pages(self, fetcher, *flags):
        err = io.StringIO()
        real = P.audit
        with (
            mock.patch.object(P, "audit", side_effect=lambda t, n, w: real(t, n, w, fetcher)),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(err),
        ):
            code = P.main(["acme.com", *flags])
        return code, err.getvalue()

    def fetcher(self):
        return site({"": GOOD, "bare": page("<p>hi</p>")})

    def test_no_flag_exits_0_when_pages_were_read(self):
        self.assertEqual(self.run_pages(self.fetcher())[0], 0)

    def test_weak_page_fails_the_gate(self):
        code, err = self.run_pages(self.fetcher(), "--fail-under", "50")
        self.assertEqual(code, 1)
        self.assertIn("acme.com/bare scored", err)
        self.assertNotIn("acme.com/ scored", err)

    def test_zero_passes_and_100_fails_the_weak_page(self):
        self.assertEqual(self.run_pages(self.fetcher(), "--fail-under", "0")[0], 0)
        self.assertEqual(self.run_pages(self.fetcher(), "--fail-under", "100")[0], 1)

    def test_no_readable_pages_still_exits_1(self):
        self.assertEqual(self.run_pages(make_fetcher({}), "--fail-under", "0")[0], 1)

    def test_bad_values_are_usage_errors(self):
        for bad in ("-1", "101", "x"):
            p = subprocess.run(
                [sys.executable, "-m", "mentionscope", "pages", "acme.com", "--fail-under", bad],
                capture_output=True,
                timeout=60,
            )
            self.assertEqual(p.returncode, 2, bad)


class Documented(unittest.TestCase):
    def test_both_commands_list_the_flag(self):
        self.assertIn("--fail-under", cli.build_scan_parser().format_help())
        self.assertIn("--fail-under", P.build_parser().format_help())
        self.assertTrue(hasattr(scanner, "Report"))


if __name__ == "__main__":
    unittest.main()
