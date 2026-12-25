"""Tests for the 0.3.1 fixes: budget reservation, unbranded-only tables, truncated pages, IDN hosts, CLI details."""

import contextlib
import io
import json
import os
import random
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from mentionscope import cli, fixgen, scanner
from mentionscope import pages as P
from mentionscope import visibility as v
from mentionscope.scanner import Report, ascii_url, normalize

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from test_regressions import cli as run_cli  # noqa: E402

BRAND = v.Brand("Acme", domain="acme.com")
QUIET = lambda *_: None
EMPTY = '{"recommendations": []}'


def counting_chat(costs, delay=0.01, wait_for=0):
    """Fake chat_fn. costs: number (constant), list (cycled by call number) or None (no cost reported).
    Records how many calls were running together, and how many started before the first one finished."""
    st = {"n": 0, "active": 0, "max_active": 0, "done": 0, "started_before_first_done": 0}
    lock = threading.Lock()

    def chat_fn(key, model, messages, web=False, max_tokens=300):
        with lock:
            i = st["n"]
            st["n"] += 1
            st["active"] += 1
            st["max_active"] = max(st["max_active"], st["active"])
            if st["done"] == 0:
                st["started_before_first_done"] += 1
        if delay:
            time.sleep(delay)
        end = time.time() + 5
        while st["n"] < wait_for and time.time() < end:  # hold the first call until others have started
            time.sleep(0.001)
        with lock:
            st["active"] -= 1
            st["done"] += 1
        c = costs[model] if isinstance(costs, dict) else costs[i % len(costs)] if isinstance(costs, list) else costs
        return EMPTY, [], c

    chat_fn.st = st
    return chat_fn


class BudgetIsACap(unittest.TestCase):
    def setUp(self):
        self.out = os.path.join(tempfile.mkdtemp(), "r.jsonl")
        self.qs = [f"question {i}" for i in range(30)]

    def go(self, chat, budget, workers=6, models=("m1", "m2"), catalog=None, qs=None):
        v.run(
            qs or self.qs,
            list(models),
            BRAND,
            self.out,
            "list",
            budget=budget,
            workers=workers,
            chat_fn=chat,
            log=QUIET,
            catalog=catalog,
        )
        return v.load_results(self.out)

    def test_constant_cost_never_passes_the_budget(self):
        for budget in (3.0, 3.5, 7.0):
            if os.path.exists(self.out):
                os.remove(self.out)
            chat = counting_chat(1.0)
            recs = self.go(chat, budget)
            spent = sum(r["cost"] for r in recs)
            self.assertLessEqual(spent, budget + 1e-9, budget)
            self.assertEqual(len(recs), int(budget), budget)  # and it uses the budget it has

    def test_cheap_calls_still_run_in_parallel(self):
        chat = counting_chat(0.001)
        recs = self.go(chat, 5.0)
        self.assertEqual(len(recs), 60)
        self.assertGreater(chat.st["max_active"], 1)

    def test_first_call_runs_alone(self):
        chat = counting_chat(0.5)
        self.go(chat, 100.0)
        self.assertEqual(chat.st["started_before_first_done"], 1)

    def test_varying_costs_with_the_dearest_first_stay_under(self):
        chat = counting_chat([1.0, 0.2, 0.5, 0.1, 0.9, 0.3])
        recs = self.go(chat, 6.0, models=("m1",))
        self.assertLessEqual(sum(r["cost"] for r in recs), 6.0 + 1e-9)
        self.assertGreater(len(recs), 6)

    def test_pricier_call_than_any_before_is_the_only_overshoot(self):
        costs = [0.1] * 4 + [1.0] + [0.1] * 100
        chat = counting_chat(costs)
        recs = self.go(chat, 2.0, workers=1)
        spent = sum(r["cost"] for r in recs)
        self.assertLessEqual(spent, 2.0 + 1.0)  # overshoot is at most the surprise call itself

    def test_a_model_that_never_reports_cost_stops_after_its_first_call(self):
        logs = []
        chat = counting_chat(None)
        v.run(self.qs[:8], ["m1"], BRAND, self.out, "list", budget=1.0, workers=6, chat_fn=chat, log=logs.append)
        self.assertEqual(chat.st["n"], 1)
        self.assertTrue(any("reports no cost" in str(x) for x in logs))

    def test_other_models_keep_going_when_one_reports_no_cost(self):
        def chat(key, model, messages, web=False, max_tokens=300):
            return EMPTY, [], (None if model == "silent" else 0.01)

        v.run(self.qs[:10], ["silent", "m2"], BRAND, self.out, "list", budget=1.0, workers=4, chat_fn=chat, log=QUIET)
        by = {}
        for r in v.load_results(self.out):
            by[r["model"]] = by.get(r["model"], 0) + 1
        self.assertEqual(by, {"silent": 1, "m2": 10})

    def test_free_models_are_not_throttled(self):
        chat = counting_chat(0.0)
        recs = self.go(chat, 1.0)
        self.assertEqual(len(recs), 60)

    def test_resume_after_the_cap_continues_without_repeats(self):
        chat = counting_chat(1.0)
        first = self.go(chat, 3.0)
        self.assertEqual(len(first), 3)
        calls_before = chat.st["n"]
        second = self.go(chat, 10.0)
        self.assertEqual(len(second), 10)
        keys = [(r["model"], r["question"]) for r in second]
        self.assertEqual(len(keys), len(set(keys)), "no answer is paid for twice")
        self.assertEqual(chat.st["n"] - calls_before, 7)

    def test_resume_knows_the_ceiling_from_the_file(self):
        self.go(counting_chat(1.0), 2.0)
        # delay=0 and wait_for=2: the first call is held until a second one has started, so the check does not
        # depend on timing. A lone first call would time out waiting and leave started_before_first_done at 1.
        chat = counting_chat(1.0, delay=0, wait_for=2)
        self.go(chat, 6.0)
        self.assertGreater(chat.st["started_before_first_done"], 1)  # prices known from the file: no lone first call
        self.assertLessEqual(sum(r["cost"] for r in v.load_results(self.out)), 6.0 + 1e-9)

    def test_mixed_prices_without_a_price_list(self):
        chat = counting_chat({"cheap": 0.01, "dear": 1.0})
        recs = self.go(chat, 3.0, models=("cheap", "dear"))
        spent = sum(r["cost"] for r in recs)
        self.assertLessEqual(spent, 3.0 + 1.0)  # only a first call can cross the budget
        self.assertEqual(chat.st["started_before_first_done"], 1)

    def test_price_list_seeds_the_ceiling(self):
        cat = {"cheap": {"pricing": {"request": "0.005"}}, "dear": {"pricing": {"request": "0.5"}}}
        chat = counting_chat({"cheap": 0.01, "dear": 1.0}, wait_for=2)
        recs = self.go(chat, 0.5, models=("cheap", "dear"), catalog=cat)  # QA's case: budget 0.5, dear call 1.0
        self.assertLessEqual(sum(r["cost"] for r in recs), 0.5 + 1e-9)
        self.assertEqual({r["model"] for r in recs}, {"cheap"})
        self.assertEqual(len(recs), 30)  # the dear model not fitting must not stall the cheap one
        os.remove(self.out)
        chat = counting_chat({"cheap": 0.01, "dear": 1.0}, wait_for=2)
        recs = self.go(chat, 3.0, models=("cheap", "dear"), catalog=cat)
        self.assertLessEqual(sum(r["cost"] for r in recs), 3.0 + 1e-9)
        self.assertGreater(chat.st["started_before_first_done"], 1)  # priced: first calls need not run alone
        self.assertIn("dear", {r["model"] for r in recs})

    def test_estimate_uses_the_same_per_call_price(self):
        cat = {"m": {"pricing": {"prompt": "0.000001", "completion": "0.000002", "request": "0.01"}}}
        per = v.per_call_estimate("m", "list", cat)
        rows, _ = v.estimate(["a", "b"], ["m"], "list", cat, 3)
        self.assertAlmostEqual(rows[0][1], per * 6)
        self.assertIsNone(v.per_call_estimate("zz", "list", cat))

    def test_randomized_mixed_price_cases(self):
        rng = random.Random(20261224)
        for case in range(60):
            if os.path.exists(self.out):
                os.remove(self.out)
            names = [f"m{i}" for i in range(rng.choice((2, 3)))]
            prices = {m: rng.choice((0.01, 0.2, 1.0)) for m in names}
            budget = rng.choice((0.5, 3.0, 7.3))
            workers = rng.choice((1, 2, 6, 12))
            seeded = case % 2 == 0
            cat = {m: {"pricing": {"request": str(prices[m] / 2)}} for m in names} if seeded else None
            recs = self.go(
                counting_chat(prices, delay=0.0), budget, workers=workers, models=names, catalog=cat, qs=self.qs[:15]
            )
            spent = sum(r["cost"] for r in recs)
            limit = budget if seeded else budget + max(prices.values())  # unseeded: a model's first call
            self.assertLessEqual(spent, limit + 1e-9, (case, seeded, prices, budget, workers))


def rec(model, q, names, run=0):
    return {"model": model, "mode": "list", "question": q, "names": names, "cost": 0.0, "run": run}


class UnbrandedOnly(unittest.TestCase):
    def data(self):
        res = []
        for run in range(5):
            for i in range(10):
                res.append(rec("m1", f"best plumber {i}?", ["X"], run))  # never named
            res.append(rec("m1", "Acme reviews", ["Acme"], run))  # branded: always named
            res.append(rec("m2", "best plumber 0?", ["Acme"] if run < 3 else ["X"], run))
            res.append(rec("m2", "Is Acme good?", ["Acme"], run))
        return res

    def test_per_model_tiers_ignore_branded_answers(self):
        s = v.summarize(self.data(), BRAND)
        self.assertEqual(s["by_model"]["m1"], {"absent": 50})
        self.assertEqual(sum(s["by_model"]["m2"].values()), 5)
        md = v.report_md(s, BRAND)
        self.assertIn("| m1 | 50 | 0% | 0% | 100% |", md)
        self.assertNotIn("| m1 | 55 |", md)

    def test_model_with_only_branded_answers_still_has_a_row(self):
        s = v.summarize([rec("m1", "Acme reviews", ["Acme"])], BRAND)
        self.assertEqual(s["by_model"], {"m1": {}})
        self.assertIn("| m1 | 0 |", v.report_md(s, BRAND))

    def test_compare_tiers_and_lists_ignore_branded_pairs(self):
        before = [rec("m", f"q{i}", ["X"]) for i in range(10)] + [rec("m", "Acme reviews", ["Acme"])]
        after = [rec("m", f"q{i}", ["Acme"] if i < 4 else ["X"]) for i in range(10)] + [
            rec("m", "Acme reviews", ["X"])
        ]  # a branded pair that got worse
        d = v.compare_data(before, after, BRAND)
        self.assertEqual((d["pairs"], d["unbranded_pairs"]), (11, 10))
        self.assertEqual(sum(d["tiers"]["before"].values()), 10)
        self.assertEqual(d["tiers"]["before"].get("top3", 0), 0)
        self.assertEqual(d["tiers"]["after"], {"top3": 4, "absent": 6})
        self.assertEqual(d["lost"], [])
        self.assertEqual(len(d["gained"]), 4)
        md = v.compare_md(before, after, BRAND)
        self.assertIn("the 10 whose question doesn't name you", md)


class SmallSampleMarker(unittest.TestCase):
    def test_per_model_rates_under_30_are_marked_once(self):
        res = [rec("m1", f"q{i}", ["X"], 0) for i in range(5)] + [
            rec("m2", f"q{i}", ["X"], r) for i in range(10) for r in range(4)
        ]
        md = v.report_md(v.summarize(res, BRAND), BRAND)
        self.assertIn("n=5) *", md)
        self.assertIn("n=40)", md)
        self.assertNotIn("n=40) *", md)
        self.assertEqual(md.count("Fewer than 30 samples"), 1)

    def test_no_note_when_every_model_is_big(self):
        res = [rec("m1", f"q{i}", ["X"], 0) for i in range(40)]
        self.assertNotIn("Fewer than 30 samples", v.report_md(v.summarize(res, BRAND), BRAND))


class FakeResp:
    def __init__(self, body=b"<html></html>"):
        self.body, self.status = body, 200
        self.headers = mock.Mock()
        self.headers.get_content_charset.return_value = "utf-8"
        self.headers.get.return_value = "text/html"

    def read(self, n=-1):
        return self.body if n < 0 else self.body[:n]

    def geturl(self):
        return "https://x/"

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def big_page(n_bytes):
    filler = "<p>" + "word " * 2000 + "</p>"
    html = "<!doctype html><html lang=en><head><title>Big</title></head><body><main><h1>Big</h1>"
    while len(html) < n_bytes:
        html += filler
    return (html + "</main></body></html>").encode()


class TruncatedPages(unittest.TestCase):
    def fetcher(self, body):
        def f(url):
            if url.endswith(("/robots.txt", "/sitemap.xml")):
                return 404, url, b"", ""
            return 200, url, body, "text/html"

        return f

    def test_oversized_page_is_marked_and_not_scored(self):
        with mock.patch.object(scanner, "MAX_BYTES", 50_000):
            body = big_page(80_000)[:50_000]  # what a capped read returns
            r = P.audit("big.test", limit=1, fetcher=self.fetcher(body))
        self.assertEqual(r["pages"], [])
        self.assertEqual(len(r["skipped"]), 1)
        sk = r["skipped"][0]
        self.assertTrue(sk["truncated"])
        self.assertIn("not scored", sk["skipped"])
        self.assertNotIn("depth", [f["check"] for f in r["fixes"]])  # no fix advice from a cut-off page
        self.assertTrue(json.loads(json.dumps(r))["skipped"][0]["truncated"])
        for text in (P.render_table(r), P.render_md(r)):
            self.assertIn("truncated", text)
            self.assertIn("cut off", text)

    def test_page_that_fits_is_scored_and_not_truncated(self):
        with mock.patch.object(scanner, "MAX_BYTES", 50_000):
            r = P.audit("big.test", limit=1, fetcher=self.fetcher(big_page(30_000)))
        self.assertEqual(len(r["pages"]), 1)
        self.assertIs(r["pages"][0]["truncated"], False)
        self.assertGreater(r["pages"][0]["words"], 300)

    def test_fetch_cap_is_5_mb(self):
        self.assertEqual(scanner.MAX_BYTES, 5_000_000)
        seen = {}

        def urlopen(req, timeout=0, context=None):
            seen["url"] = req.full_url
            return FakeResp(b"x" * 10)

        with mock.patch.object(scanner.urllib.request, "urlopen", urlopen):
            scanner.fetch_raw("https://x.test/")
        self.assertEqual(seen["url"], "https://x.test/")


class Idn(unittest.TestCase):
    def test_normalize_gives_readable_name_and_wire_urls(self):
        self.assertEqual(normalize("bücher.de"), ("bücher.de", "https://xn--bcher-kva.de", "https://xn--bcher-kva.de/"))
        self.assertEqual(
            normalize("Bücher.DE/über uns?q=ä b"),
            ("bücher.de", "https://xn--bcher-kva.de", "https://xn--bcher-kva.de/%C3%BCber%20uns?q=%C3%A4%20b"),
        )
        h, o, p = normalize("https://президент.рф:8443/о-нас")
        self.assertEqual(h, "президент.рф:8443")
        self.assertEqual(o, "https://xn--d1abbgf6aiiy.xn--p1ai:8443")
        self.assertTrue(p.startswith(o + "/%D0%BE-"))
        self.assertEqual(normalize("xn--bcher-kva.de")[0], "bücher.de")
        self.assertEqual(normalize("acme.com/a/b?x=1"), ("acme.com", "https://acme.com", "https://acme.com/a/b?x=1"))

    def test_ascii_url_is_idempotent(self):
        u = "https://xn--bcher-kva.de/%C3%BCber?q=%C3%A4"
        self.assertEqual(ascii_url(u), u)
        self.assertEqual(ascii_url("https://bücher.de/über?q=ä"), u)

    def test_requests_use_punycode_and_percent_encoding(self):
        seen = []

        def urlopen(req, timeout=0, context=None):
            seen.append(req.full_url)
            return FakeResp()

        with mock.patch.object(scanner.urllib.request, "urlopen", urlopen):
            scanner.fetch("https://bücher.de/über?q=ä")
            scanner.fetch_raw("https://президент.рф/")
        self.assertEqual(seen, ["https://xn--bcher-kva.de/%C3%BCber?q=%C3%A4", "https://xn--d1abbgf6aiiy.xn--p1ai/"])

    def test_scan_shows_the_readable_name_and_asks_for_punycode(self):
        asked = []

        def fake_fetch(url, guard=None):
            asked.append(url)
            return 200, url, "<html lang=en><head><title>Bücher Shop</title></head><body><h1>x</h1></body></html>"

        with mock.patch.object(scanner, "fetch", fake_fetch):
            rep = scanner.scan("bücher.de")
        self.assertEqual(rep.domain, "bücher.de")
        self.assertEqual(asked[0], "https://xn--bcher-kva.de/")
        self.assertTrue(all("xn--bcher-kva.de" in u for u in asked))

    def test_pages_site_is_readable_and_same_host_check_works(self):
        site = {"https://xn--bcher-kva.de/": "<html><body><h1>Hi</h1><p>x</p></body></html>"}

        def f(url):
            body = site.get(url)
            return (200, url, body.encode(), "text/html") if body else (404, url, b"", "")

        r = P.audit("bücher.de", limit=3, fetcher=f)
        self.assertEqual(r["site"], "bücher.de")
        self.assertEqual(len(r["pages"]), 1)
        self.assertEqual(P._host("https://xn--bcher-kva.de/a"), P._host("https://bücher.de/b"))


class CliBits(unittest.TestCase):
    def run_scan(self, reports):
        with mock.patch.object(cli, "scan", side_effect=reports), contextlib.redirect_stdout(io.StringIO()):
            return cli.scan_main(["a.test"] * len(reports))

    def dead(self, name="dead.test"):
        r = Report(domain=name, url="", http="ERR:URLError", unreachable=True)
        r.findings.append(scanner.Finding("reachable", 100, False, "homepage could not be fetched"))
        return r

    def test_scan_exits_1_when_nothing_was_reachable(self):
        self.assertEqual(self.run_scan([self.dead()]), 1)
        self.assertEqual(self.run_scan([self.dead(), self.dead("b.test")]), 1)

    def test_scan_exits_0_when_one_was_read(self):
        ok = Report(domain="ok.test", url="https://ok.test", http=200)
        self.assertEqual(self.run_scan([self.dead(), ok]), 0)

    def test_robots_block_and_scan_share_one_bot_list(self):
        self.assertIs(fixgen.AI_BOTS, scanner.AI_BOTS)
        text = fixgen.robots_snippet({"name": "A", "url": "https://a.test"})
        for b in scanner.AI_BOTS:
            self.assertIn(f"User-agent: {b}\n", text)
        self.assertEqual(scanner.blocked_bots(text), [])

    def test_fix_example_prints_a_valid_facts_file(self):
        code, out, err = run_cli("fix", "--example")
        self.assertEqual(code, 0, err)
        facts = json.loads(out)
        self.assertEqual(facts["name"], "Acme Plumbing")
        d = tempfile.mkdtemp()
        p = os.path.join(d, "facts.json")
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(out)
        self.assertEqual(
            sorted(fixgen.write_all(p, os.path.join(d, "o"))), ["llms.txt", "robots-ai.txt", "schema.html"]
        )

    def test_fix_without_arguments_is_a_plain_error(self):
        code, out, err = run_cli("fix")
        self.assertEqual(code, 2)
        self.assertIn("--example", err)
        self.assertNotIn("Traceback", err)
        code, out, err = run_cli("fix", "-h")
        self.assertNotIn("fixgen.py", out)

    def test_example_is_packaged(self):
        with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as f:
            toml = f.read()
        self.assertIn("hatchling.build", toml)
        self.assertIn('packages = ["mentionscope"]', toml)  # the wheel takes the whole package, data folder included
        self.assertTrue(os.path.exists(os.path.join(ROOT, "mentionscope", "data", "facts.example.json")))
        self.assertTrue(os.path.exists(os.path.join(ROOT, "mentionscope", "data", "__init__.py")))

    def test_pages_rejects_a_non_html_url(self):
        for u in ("https://x.test/robots.txt", "https://x.test/files/a.pdf", "https://x.test/sitemap.xml"):
            code, out, err = run_cli("pages", u)
            self.assertEqual(code, 2, u)
            self.assertIn("not an HTML page", err)
            self.assertNotIn("Traceback", err)
        with self.assertRaises(ValueError):
            P.discover("https://x.test/a.pdf", 3, fetcher=lambda u: (404, u, b"", ""))


class NoClientNames(unittest.TestCase):
    """Names are kept in a file outside the repository (a public repo must not list them).
    A maintainer points MENTIONSCOPE_PRIVATE_NAMES at it, one lowercase name per line."""

    @unittest.skipUnless(os.environ.get("MENTIONSCOPE_PRIVATE_NAMES"), "MENTIONSCOPE_PRIVATE_NAMES not set")
    def test_tree_has_no_client_names(self):
        from mentionscope.textio import read_text

        names = [
            n.strip().lower()
            for n in read_text(os.environ["MENTIONSCOPE_PRIVATE_NAMES"]).splitlines()
            if n.strip() and not n.startswith("#")
        ]
        self.assertTrue(names)
        for base in (
            "mentionscope",
            "tests",
            "skills",
            "examples",
            ".claude-plugin",
            ".github",
            "docs",
            "schemas",
            "scripts",
        ):
            for dp, _, fs in os.walk(os.path.join(ROOT, base)):
                for fn in fs:
                    if fn.endswith((".py", ".md", ".json", ".txt", ".toml", ".yml")):
                        with open(os.path.join(dp, fn), encoding="utf-8") as f:
                            low = f.read().lower()
                        for n in names:
                            self.assertNotIn(n, low, f"a private name appears in {fn}")
        for fn in (
            "README.md",
            "CHANGELOG.md",
            "CONTRIBUTING.md",
            "SECURITY.md",
            "pyproject.toml",
            "ROADMAP.md",
            "SUPPORT.md",
            "PRIVACY.md",
            "CITATION.cff",
            "action.yml",
            "GEMINI.md",
            "CODE_OF_CONDUCT.md",
            "plugin.json",
            "gemini-extension.json",
            "server.json",
            "requirements-dev.txt",
            "requirements-release.txt",
        ):
            with open(os.path.join(ROOT, fn), encoding="utf-8") as f:
                low = f.read().lower()
            for n in names:
                self.assertNotIn(n, low, f"a private name appears in {fn}")


class SmallFixes(unittest.TestCase):
    def test_user_agent_follows_the_version(self):
        from mentionscope import __version__

        self.assertIn(f"mentionscope/{__version__} ", scanner.UA)
        self.assertIn(f"mentionscope/{__version__} ", v.UA)

    def test_readable_url(self):
        self.assertEqual(
            scanner.readable_url("https://xn--bcher-kva.de/%C3%BCber?q=%C3%A4"), "https://bücher.de/über?q=ä"
        )
        self.assertEqual(scanner.readable_url("https://acme.com/a%20b?x=1"), "https://acme.com/a%20b?x=1")
        self.assertEqual(scanner.readable_url("https://acme.com:8443/"), "https://acme.com:8443/")

    def test_pages_output_is_readable_and_json_is_encoded(self):
        site = {"https://xn--bcher-kva.de/": "<html><body><h1>Hi</h1><p>x</p></body></html>"}

        def f(url):
            body = site.get(url)
            return (200, url, body.encode(), "text/html") if body else (404, url, b"", "")

        r = P.audit("bücher.de", limit=2, fetcher=f)
        self.assertIn("https://bücher.de/", P.render_table(r))
        self.assertNotIn("xn--", P.render_table(r))
        self.assertNotIn("xn--", P.render_md(r))
        self.assertIn("xn--bcher-kva.de", json.dumps(r))

    def test_a_given_page_url_comes_first_even_with_limit_1(self):
        f = lambda u: (
            (200, u, GOOD_PAGE.encode(), "text/html")
            if not u.endswith(("robots.txt", "sitemap.xml"))
            else (404, u, b"", "")
        )
        _, urls, _ = P.discover("https://acme.test/blog/post-1", 1, f)
        self.assertEqual(urls, ["https://acme.test/blog/post-1"])
        _, urls, _ = P.discover("https://acme.test/blog/post-1", 2, f)
        self.assertEqual(urls, ["https://acme.test/blog/post-1", "https://acme.test/"])

    def test_scan_marks_a_homepage_over_the_limit(self):
        body = big_page(30_000)

        def urlopen(req, timeout=0, context=None):
            return FakeResp(
                body[:20_000]
                if req.full_url.endswith("/") and "llms" not in req.full_url and "robots" not in req.full_url
                else b""
            )

        with (
            mock.patch.object(scanner, "MAX_BYTES", 20_000),
            mock.patch.object(scanner.urllib.request, "urlopen", urlopen),
        ):
            rep = scanner.scan("big.test")
        self.assertTrue(rep.truncated)
        self.assertTrue(rep.to_dict()["truncated"])
        ids = {f.id for f in rep.findings}
        self.assertNotIn("title", ids)
        self.assertNotIn("schema_present", ids)
        self.assertIn("llms_txt", ids)
        out = io.StringIO()
        with mock.patch.object(cli, "scan", return_value=rep), contextlib.redirect_stdout(out):
            cli.scan_main(["big.test"])
        self.assertIn("truncated", out.getvalue())

    def test_small_homepage_is_not_truncated(self):
        with mock.patch.object(scanner.urllib.request, "urlopen", lambda *a, **k: FakeResp(b"<html></html>")):
            self.assertFalse(scanner.scan("small.test").truncated)

    def test_file_not_found_is_said_once(self):
        code, out, err = run_cli("visibility", "--brand", "A", "--out", "nope-qa.jsonl", "--report")
        self.assertEqual(code, 2)
        self.assertEqual(err.lower().count("not found"), 1, err)


GOOD_PAGE = (
    "<!doctype html><html lang=en><head><title>T</title></head><body><main><h1>Hi</h1><p>text</p></main></body></html>"
)


if __name__ == "__main__":
    unittest.main()
