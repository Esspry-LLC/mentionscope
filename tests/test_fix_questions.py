import json
import os
import re
import tempfile
import unittest

from mentionscope import fixgen, questions
from mentionscope import visibility as v
from mentionscope.scanner import analyze

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "..", "mentionscope", "data", "facts.example.json"), encoding="utf-8") as _f:
    FACTS = json.load(_f)


class Fix(unittest.TestCase):
    def test_llms_txt_uses_only_given_facts(self):
        t = fixgen.llms_txt(FACTS)
        self.assertTrue(t.startswith("# Acme Plumbing\n\n> 24/7"))
        self.assertIn("[Emergency plumbing](https://acmeplumbing.example/emergency): Burst pipes", t)
        self.assertIn("### Do you work weekends?", t)
        self.assertNotIn("Email:", t)  # not in facts, so not in output

    def test_minimal_facts(self):
        t = fixgen.llms_txt({"name": "X", "url": "https://x.example"})
        self.assertEqual(t, "# X\n")
        g = fixgen.schema({"name": "X", "url": "https://x.example/"})
        self.assertEqual(
            g[0], {"@type": "Organization", "@id": "https://x.example/#org", "name": "X", "url": "https://x.example"}
        )

    def test_missing_required(self):
        with self.assertRaises(ValueError):
            fixgen.schema({"name": "X"})

    def test_schema_graph(self):
        g = fixgen.schema(FACTS)
        types = [n["@type"] for n in g]
        self.assertEqual(types, ["Plumber", "Service", "Service", "FAQPage", "WebSite"])
        self.assertEqual(g[-1]["dateModified"], "2026-12-24")
        self.assertEqual(g[0]["address"]["addressLocality"], "Boston")
        self.assertEqual(len(g[0]["makesOffer"]), 2)
        self.assertEqual(g[1]["provider"], {"@id": g[0]["@id"]})

    def test_generated_files_pass_the_scanner(self):
        """The fixes must actually clear the checks they target."""
        out = tempfile.mkdtemp()
        fixgen.write_all(os.path.join(HERE, "..", "mentionscope", "data", "facts.example.json"), out)

        def read(n):
            with open(os.path.join(out, n), encoding="utf-8") as fh:
                return fh.read()

        html = (
            '<html lang="en"><head><title>Acme Plumbing Boston</title>'
            + read("schema.html")
            + "</head><body><h1>Acme</h1></body></html>"
        )
        rep = analyze("acme", "https://acme", 200, html, 200, read("llms.txt"), 200, read("robots-ai.txt"))
        failed = {f.id for f in rep.findings if not f.passed}
        for check in (
            "llms_txt",
            "schema_present",
            "schema_specific",
            "schema_entity",
            "schema_answerable",
            "entity_sameas",
            "ai_bots_allowed",
            "search_bots_allowed",
            "sitemap_declared",
            "freshness_signal",
        ):
            self.assertNotIn(check, failed)
        body = re.search(r"<script[^>]*>(.*)</script>", read("schema.html"), re.S).group(1)
        json.loads(body)  # valid JSON


class Questions(unittest.TestCase):
    def test_expand(self):
        qs = questions.build(["plumber"], ["Boston"], "en", ["best"])
        self.assertEqual(
            qs, ["best plumber in Boston", "who is the best plumber in Boston?", "top rated plumber Boston"]
        )

    def test_no_place(self):
        qs = questions.build(["plumber"], [""], "en", ["best", "need"])
        self.assertIn("who is the best plumber?", qs)
        self.assertIn("best plumber", qs)
        for q in qs:
            self.assertNotRegex(q, r" (in|near)\??$")

    def test_turkish(self):
        qs = questions.build(["web ajansı"], ["İstanbul"], "tr", ["best"])
        self.assertEqual(qs[0], "İstanbul en iyi web ajansı")

    def test_dedup(self):
        self.assertEqual(len(questions.build(["a", "a"], ["X"], "en")), len(questions.build(["a"], ["X"], "en")))


class Compare(unittest.TestCase):
    def test_before_after(self):
        brand = v.Brand("Acme")
        before = [
            {"model": "m", "question": "q1", "names": ["X"]},
            {"model": "m", "question": "q2", "names": ["X", "Acme"]},
            {"model": "m", "question": "only-before", "names": ["Acme"]},
        ]
        after = [{"model": "m", "question": "q1", "names": ["Acme"]}, {"model": "m", "question": "q2", "names": ["X"]}]
        md = v.compare_md(before, after, brand)
        self.assertIn("2 identical model + mode + question pairs", md)
        self.assertIn("| Top 3 | 1 (50%) | 1 (50%) | 0 |", md)
        self.assertIn("- q1 (m, rank 1)", md)
        self.assertIn("No longer named (1)", md)

    def test_nothing_shared(self):
        self.assertIn(
            "cannot be compared", v.compare_md([], [{"model": "m", "question": "q", "names": ["A"]}], v.Brand("A"))
        )


if __name__ == "__main__":
    unittest.main()
