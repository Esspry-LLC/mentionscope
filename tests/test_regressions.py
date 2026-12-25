"""One test per bug found in the 2026-12-24 QA pass, so none of them comes back."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error

from mentionscope import fixgen, questions
from mentionscope import visibility as v
from mentionscope.scanner import analyze, blocked_bots, normalize
from mentionscope.textio import read_text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def cli(*args, stdin=None):
    env = dict(os.environ, PYTHONPATH=ROOT, PYTHONIOENCODING="cp1254")  # a Windows-like console
    p = subprocess.run([sys.executable, "-m", "mentionscope", *args], capture_output=True, env=env, input=stdin)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


class UnicodeBrands(unittest.TestCase):
    def test_non_latin_names_match(self):
        self.assertTrue(v.Brand("شركة النور").matches("أنصح بـ شركة النور للتجارة"))
        self.assertTrue(v.Brand("北京烤鸭").matches("我推荐北京烤鸭店"))
        self.assertTrue(v.Brand("Яндекс").matches("Лучше всего Яндекс"))

    def test_mixed_script_needs_both_words(self):
        self.assertFalse(v.Brand("Яндекс Taxi").matches("Uber Taxi"))

    def test_letters_nfkd_misses(self):
        self.assertEqual(v.fold("Łódź Café"), "lodz cafe")
        self.assertEqual(v.fold("Søren"), "soren")
        self.assertTrue(v.Brand("Straße").matches("Strasse"))

    def test_unmatchable_brand_is_an_error(self):
        with self.assertRaises(ValueError):
            v.Brand("!!!")


class BrandIndependentResults(unittest.TestCase):
    def test_second_brand_does_not_inherit_first_brands_ranks(self):
        out = os.path.join(tempfile.mkdtemp(), "r.jsonl")
        chat = lambda *a, **k: ('{"recommendations": ["Acme", "Foo"]}', [], 0.001)
        v.run(["q1", "q2"], ["m/a"], v.Brand("Acme"), out, chat_fn=chat, log=lambda *_: None)
        res = v.load_results(out)
        self.assertEqual(v.summarize(res, v.Brand("Nobody Inc"))["by_model"], {"m/a": {"absent": 2}})
        self.assertEqual(v.summarize(res, v.Brand("Foo"))["by_model"], {"m/a": {"top3": 2}})


class Robots(unittest.TestCase):
    def test_stacked_user_agents_share_rules(self):
        self.assertEqual(
            blocked_bots("User-agent: GPTBot\nUser-agent: ClaudeBot\nDisallow: /\n"), ["GPTBot", "ClaudeBot"]
        )

    def test_wildcard_comment_and_star_pattern(self):
        self.assertEqual(len(blocked_bots("User-agent: *\nDisallow: /\n")), 11)
        self.assertEqual(blocked_bots("User-agent: GPTBot\nDisallow: / # bye\n"), ["GPTBot"])
        self.assertEqual(blocked_bots("User-agent: GPTBot\nDisallow: /*\n"), ["GPTBot"])

    def test_allow_and_specific_groups(self):
        self.assertEqual(blocked_bots("User-agent: GPTBot\nDisallow: /\nAllow: /\n"), [])
        self.assertEqual(blocked_bots("User-agent: GPTBot\nDisallow: /private\n"), [])
        self.assertEqual(blocked_bots("User-agent: GPTBot\nDisallow:\n"), [])
        self.assertNotIn("GPTBot", blocked_bots("User-agent: *\nDisallow: /\n\nUser-agent: GPTBot\nAllow: /\n"))

    def test_html_soft_404_is_not_a_robots_file(self):
        rep = analyze(
            "a.test",
            "https://a.test/",
            200,
            "<html><title>Some title</title></html>",
            404,
            "",
            200,
            "<!DOCTYPE html><html><body>Not found</body></html>",
        )
        ids = {f.id for f in rep.findings}
        self.assertIn("robots_txt", ids)
        self.assertNotIn("ai_bots_allowed", ids)


class Urls(unittest.TestCase):
    def test_paths_queries_and_scheme(self):
        self.assertEqual(normalize("esspryllc.com/apps/")[1], "https://esspryllc.com")
        self.assertEqual(normalize("esspryllc.com?x=1")[1], "https://esspryllc.com")
        self.assertEqual(normalize("HTTPS://X.com")[:2], ("x.com", "https://x.com"))
        self.assertEqual(normalize("http://esspryllc.com/")[0], "esspryllc.com")
        self.assertEqual(normalize("  "), (None, None, None))

    def test_wall_is_not_a_verdict(self):
        rep = analyze("n.test", "https://n.test/", 403, "", 404, "", 200, "User-agent: GPTBot\nDisallow: /\n")
        ids = {f.id: f for f in rep.findings}
        self.assertFalse(rep.unreachable)
        self.assertIn("homepage_readable", ids)
        self.assertFalse(ids["ai_bots_allowed"].passed)  # robots.txt still checked

    def test_wall_skips_every_on_page_check(self):
        # the wall's own page says nothing about the site: no schema, title, h1 or depth verdicts
        for status in (401, 403, 429, 503):
            rep = analyze("n.test", "https://n.test/", status, "", 404, "", 200, "User-agent: *\nAllow: /\n")
            ids = {f.id for f in rep.findings}
            self.assertEqual(ids & {"schema_present", "title", "h1", "server_rendered", "content_depth"}, set(), status)
            self.assertIn("homepage_readable", ids)
            self.assertIn("llms_txt", ids)
            self.assertIn("ai_bots_allowed", ids)

    def test_small_static_page_is_not_called_js_rendered(self):
        rep = analyze(
            "e.test", "https://e.test/", 200, "<html><title>Example Domain</title><h1>Hi</h1></html>", 404, "", 404, ""
        )
        ids = {f.id for f in rep.findings if not f.passed}
        self.assertIn("content_depth", ids)
        self.assertNotIn("server_rendered", ids)

    def test_short_real_title_passes(self):
        rep = analyze("w.test", "https://w.test/", 200, "<html><title>Wikipedia</title></html>", 404, "", 404, "")
        self.assertTrue(next(f for f in rep.findings if f.id == "title").passed)


class Encoding(unittest.TestCase):
    def test_bom_and_utf16_files(self):
        d = tempfile.mkdtemp()
        for name, data in (
            ("bom.txt", "\ufeffbest plumber\n".encode("utf-8")),
            ("u16.txt", "best plumber\n".encode("utf-16")),
            ("cp.txt", "İstanbul çilingir\n".encode("cp1254")),
        ):
            p = os.path.join(d, name)
            with open(p, "wb") as f:
                f.write(data)
            self.assertFalse(read_text(p).startswith("\ufeff"), name)
        self.assertEqual(v.read_questions(os.path.join(d, "u16.txt")), ["best plumber"])

    def test_questions_dedup(self):
        p = os.path.join(tempfile.mkdtemp(), "q.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write("best plumber\nBest  plumber\n# comment\n\nother\n")
        self.assertEqual(v.read_questions(p), ["best plumber", "other"])

    def test_cli_prints_arabic_on_a_cp1254_console(self):
        d = tempfile.mkdtemp()
        facts = os.path.join(d, "f.json")
        with open(facts, "w", encoding="utf-8-sig") as f:  # BOM on purpose
            json.dump({"name": "شركة النور", "url": "https://alnoor.example"}, f, ensure_ascii=False)
        code, out, err = cli("fix", facts, "--out", os.path.join(d, "o"))
        self.assertEqual(code, 0, err)
        with open(os.path.join(d, "o", "llms.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "# شركة النور\n")

    def test_questions_out_file_is_utf8(self):
        p = os.path.join(tempfile.mkdtemp(), "q.txt")
        code, out, err = cli("questions", "--service", "çilingir", "--place", "İstanbul", "--lang", "tr", "--out", p)
        self.assertEqual(code, 0, err)
        with open(p, encoding="utf-8") as f:
            self.assertIn("İstanbul en iyi çilingir", f.read())


class CliErrors(unittest.TestCase):
    def test_no_tracebacks_on_misuse(self):
        d = tempfile.mkdtemp()
        bad = os.path.join(d, "bad.json")
        with open(bad, "w") as f:
            f.write("[1, 2]")
        for args in (
            ["scan", "--file", "nope.txt"],
            ["visibility", "--brand", "A", "--questions", "nope.txt"],
            ["fix", "nope.json"],
            ["fix", bad],
            ["vizibility"],
            ["scan", "--workers", "0", "a.com"],
            ["visibility", "--brand", "A", "--out", "nope.jsonl", "--report"],
        ):
            code, out, err = cli(*args)
            self.assertNotEqual(code, 0, args)
            self.assertNotIn("Traceback", err, args)

    def test_typo_is_not_scanned_over_the_network(self):
        code, out, err = cli("vizibility")
        self.assertIn("unknown command", err)

    def test_empty_target_does_not_crash(self):
        code, out, err = cli("scan", "  ")
        self.assertEqual(code, 0, err)
        self.assertIn("not a domain or URL", out)


class FixFiles(unittest.TestCase):
    def test_script_block_cannot_be_broken(self):
        f = {"name": "X", "url": "https://x.example", "faqs": [{"q": "q", "a": "<!--<script> </script> & </SCRIPT >"}]}
        html = fixgen.schema_html(f)
        inner = html[len('<script type="application/ld+json">\n') : -len("\n</script>\n")]
        self.assertNotIn("<", inner)
        self.assertEqual(
            json.loads(inner)["@graph"][1]["mainEntity"][0]["acceptedAnswer"]["text"],
            "<!--<script> </script> & </SCRIPT >",
        )

    def test_markdown_cannot_be_broken(self):
        t = fixgen.llms_txt(
            {
                "name": "A\n# injected",
                "url": "https://a.example",
                "services": [{"name": "x](javascript:alert(1)", "url": "javascript:alert(1)"}],
            }
        )
        self.assertTrue(t.startswith("# A # injected\n"))
        self.assertNotRegex(t, r"(?<!\\)\]\(javascript")  # no live link: the bracket is escaped
        self.assertNotIn("(javascript:alert(1))", t)

    def test_bad_shapes_give_plain_errors_and_no_folder(self):
        for facts in (
            {"name": "X"},
            {"name": "X", "url": "x.example"},
            {"name": "X", "url": "https://x.example", "address": "Boston"},
            {"name": "X", "url": "https://x.example", "services": [{"url": "https://x.example/a"}]},
            {"name": "X", "url": "https://x.example", "faqs": [{"q": "no answer"}]},
        ):
            with self.assertRaises(ValueError):
                fixgen.schema(facts)
        d = tempfile.mkdtemp()
        p = os.path.join(d, "f.json")
        with open(p, "w") as fh:
            json.dump({"name": "X"}, fh)
        with self.assertRaises(ValueError):
            fixgen.write_all(p, os.path.join(d, "out"))
        self.assertFalse(os.path.exists(os.path.join(d, "out")))

    def test_areas_as_text(self):
        self.assertIn("Serves: Boston", fixgen.llms_txt({"name": "X", "url": "https://x.example", "areas": "Boston"}))


class Matching(unittest.TestCase):
    def test_domain_boundaries(self):
        b = v.Brand("Acme", domain="https://www.acme.com/about")
        self.assertEqual(b.domain, "acme.com")
        self.assertFalse(b.matches("visit notacme.com"))
        self.assertTrue(b.matches("visit acme.com/x"))
        self.assertTrue(b.owns_url("https://shop.acme.com/a"))
        self.assertFalse(b.owns_url("https://notacme.com/a"))

    def test_short_brand_warning(self):
        self.assertIsNotNone(v.Brand("Ace").short_warning())
        self.assertIsNone(v.Brand("Acme Plumbing").short_warning())

    def test_parse_names_edge_cases(self):
        self.assertEqual(v.parse_names('{note} {"recommendations": ["A", null, {"x": 1}, "B"]}'), ["A", "B"])


class Money(unittest.TestCase):
    def setUp(self):
        self.out = os.path.join(tempfile.mkdtemp(), "r.jsonl")
        self.quiet = lambda *_: None

    def test_budget_overshoot_is_bounded_by_workers(self):
        chat = lambda *a, **k: ('{"recommendations": []}', [], 0.05)
        v.run(
            [f"q{i}" for i in range(200)],
            ["m"],
            v.Brand("A1"),
            self.out,
            budget=1.0,
            workers=6,
            chat_fn=chat,
            log=self.quiet,
        )
        spent = sum(r["cost"] for r in v.load_results(self.out))
        self.assertLessEqual(spent, 1.0 + 6 * 0.05 + 1e-9)

    def test_402_keeps_every_paid_answer(self):
        calls = {"n": 0}

        def chat(*a, **k):
            calls["n"] += 1
            if calls["n"] == 5:
                raise urllib.error.HTTPError("u", 402, "no credit", {}, None)
            return '{"recommendations": []}', [], 0.01

        with self.assertRaises(SystemExit):
            v.run(
                [f"q{i}" for i in range(50)],
                ["m"],
                v.Brand("A1"),
                self.out,
                budget=10,
                workers=3,
                chat_fn=chat,
                log=self.quiet,
            )
        self.assertEqual(len(v.load_results(self.out)), calls["n"])  # every call made is written

    def test_live_extract_failure_does_not_repeat_the_search(self):
        searches = {"n": 0}

        def chat(key, model, messages, web=False, max_tokens=300):
            if web:
                searches["n"] += 1
                return "Acme is great.", ["https://acme.com/a"], 0.02
            raise urllib.error.HTTPError("u", 500, "boom", {}, None)

        import mentionscope.visibility as mod

        sleep, mod.time.sleep = mod.time.sleep, lambda *_: None
        try:
            r = v.ask("k", "m", "q", v.Brand("Acme", domain="acme.com"), "live", chat)
        finally:
            mod.time.sleep = sleep
        self.assertEqual(searches["n"], 1)
        self.assertNotIn("error", r)
        self.assertEqual(r["rank"], 1)
        self.assertTrue(r["domain_cited"])

    def test_unknown_cost_is_flagged(self):
        r = v.ask("k", "m", "q", v.Brand("Acme1"), "list", lambda *a, **k: ('{"recommendations": []}', [], None))
        self.assertTrue(r.get("cost_unknown"))


class QuestionGrammar(unittest.TestCase):
    def test_no_place_reads_naturally(self):
        qs = questions.build(["plumber"], [""], "en")
        for q in qs:
            self.assertNotRegex(q, r"\bin (has|and|compared)\b|\bin\?$|\bin$", q)
        self.assertIn("which plumber has the best reviews?", qs)

    def test_a_an(self):
        self.assertIn("recommend an emergency plumber", questions.build(["emergency plumber"], [""], "en", ["need"]))
        self.assertIn("recommend a plumber near Boston", questions.build(["plumber"], ["Boston"], "en", ["need"]))


class CompareModes(unittest.TestCase):
    def test_list_and_live_runs_are_not_compared(self):
        b = [{"model": "m", "mode": "list", "question": "q", "names": []}]
        a = [{"model": "m", "mode": "live", "question": "q", "names": ["A1"]}]
        self.assertIn("cannot be compared", v.compare_md(b, a, v.Brand("A1")))


if __name__ == "__main__":
    unittest.main()
