import json
import os
import tempfile
import unittest
import urllib.error

from mentionscope import visibility as v

BRAND = v.Brand("Acme Plumbing", ["Acme Plumbers"], "acmeplumbing.com")


def fake_chat(answers):
    """answers: {model: text}. Extraction calls get a list built from the text."""
    calls = []

    def chat_fn(key, model, messages, web=False, max_tokens=300):
        calls.append((model, web))
        if model == v.EXTRACT_MODEL and messages[0]["content"] == v.EXTRACT_PROMPT:
            text = messages[1]["content"]
            names = [n for n in ("Acme Plumbing", "Roto-Rooter", "Mr. Rooter") if n.lower() in text.lower()]
            return json.dumps({"recommendations": names}), [], 0.0001
        return answers[model], (["https://www.yelp.com/x", "https://acmeplumbing.com/about"] if web else []), 0.001

    chat_fn.calls = calls
    return chat_fn


class Matching(unittest.TestCase):
    def test_fold_strips_accents_and_punctuation(self):
        self.assertEqual(v.fold("Café Média, Inc."), "cafe media inc")
        self.assertEqual(v.fold("İSTANBUL"), "istanbul")

    def test_brand_matches_aliases_and_domain_but_not_substrings(self):
        self.assertTrue(BRAND.matches("we like ACME plumbing!"))
        self.assertTrue(BRAND.matches("Acme Plumbers of Boston"))
        self.assertTrue(BRAND.matches("see acmeplumbing.com"))
        self.assertFalse(BRAND.matches("Acme Plumbingworks"))
        self.assertFalse(BRAND.matches("Roto-Rooter"))

    def test_rank(self):
        self.assertEqual(BRAND.rank_in(["Roto-Rooter", "Acme Plumbing Inc."]), 2)
        self.assertIsNone(BRAND.rank_in(["Roto-Rooter"]))

    def test_parse_names(self):
        self.assertEqual(v.parse_names('ok {"recommendations": ["A", " B ", ""]} done'), ["A", "B"])
        self.assertIsNone(v.parse_names("no json here"))
        self.assertIsNone(v.parse_names('{"recommendations": "A"}'))


class Ask(unittest.TestCase):
    def test_list_mode_rank(self):
        f = fake_chat({"m1": '{"recommendations": ["Roto-Rooter", "Acme Plumbing", "Mr. Rooter"]}'})
        r = v.ask("k", "m1", "best plumber in boston?", BRAND, "list", f)
        self.assertEqual(r["rank"], 2)
        self.assertEqual(r["names"][0], "Roto-Rooter")
        self.assertNotIn("error", r)

    def test_named_in_text_but_not_list(self):
        f = fake_chat({"m1": 'Try Acme Plumbing. {"recommendations": ["Roto-Rooter"]}'})
        r = v.ask("k", "m1", "q", BRAND, "list", f)
        self.assertEqual(r["rank"], 2)

    def test_live_mode_extracts_and_reads_sources(self):
        f = fake_chat({"m2": "For Boston, Roto-Rooter is big, and Acme Plumbing gets great reviews."})
        r = v.ask("k", "m2", "q", BRAND, "live", f)
        self.assertEqual(r["names"], ["Acme Plumbing", "Roto-Rooter"])
        self.assertEqual(r["rank"], 1)
        self.assertTrue(r["domain_cited"])
        self.assertAlmostEqual(r["cost"], 0.0011)
        self.assertEqual(f.calls, [("m2", True), (v.EXTRACT_MODEL, False)])

    def test_bad_model_is_not_retried(self):
        n = {"c": 0}

        def boom(*a, **k):
            n["c"] += 1
            raise urllib.error.HTTPError("u", 404, "nf", {}, None)

        r = v.ask("k", "nope", "q", BRAND, "list", boom)
        self.assertEqual(r["error"], "HTTP 404")
        self.assertEqual(n["c"], 1)

    def test_empty_answer(self):
        r = v.ask("k", "m1", "q", BRAND, "list", fake_chat({"m1": "  "}))
        self.assertEqual(r["error"], "empty answer")


class Run(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.out = os.path.join(self.tmp, "r.jsonl")

    def test_run_resume_and_budget(self):
        f = fake_chat({"m1": '{"recommendations": ["Acme Plumbing"]}', "m2": '{"recommendations": ["Roto-Rooter"]}'})
        qs = [f"q{i}" for i in range(5)]
        v.run(qs, ["m1", "m2"], BRAND, self.out, "list", budget=1, workers=2, chat_fn=f, log=lambda *_: None)
        self.assertEqual(len(v.load_results(self.out)), 10)
        before = len(f.calls)
        v.run(qs, ["m1", "m2"], BRAND, self.out, "list", budget=1, workers=2, chat_fn=f, log=lambda *_: None)
        self.assertEqual(len(f.calls), before, "a rerun must not pay for finished queries again")

    def test_budget_stops_run(self):
        f = fake_chat({"m1": '{"recommendations": []}'})
        qs = [f"q{i}" for i in range(100)]
        v.run(qs, ["m1"], BRAND, self.out, "list", budget=0.005, workers=1, chat_fn=f, log=lambda *_: None)
        self.assertLess(len(v.load_results(self.out)), 100)

    def test_interleave_round_robin(self):
        self.assertEqual(v.interleave([("a", 1), ("a", 2), ("b", 1)]), [("a", 1), ("b", 1), ("a", 2)])

    def test_summary_and_report(self):
        res = [
            {"model": "m1", "question": "q1", "names": ["Acme Plumbing", "Roto-Rooter"], "cost": 0.01},
            {
                "model": "m2",
                "question": "q1",
                "names": ["roto rooter", "Mr. Rooter"],
                "cost": 0.01,
                "sources": ["https://www.yelp.com/a", "https://yelp.com/b"],
            },
            {"model": "m1", "question": "q2", "names": ["W", "X", "Y", "Z", "Acme Plumbing"], "cost": 0.01},
            {"model": "m2", "question": "q3", "error": "HTTP 500", "cost": 0},
        ]
        s = v.summarize(res, BRAND)
        self.assertEqual(s["answers"], 3)
        self.assertEqual(s["failed"], 1)
        self.assertEqual(s["questions"], {"top3": 1, "mentioned": 1})
        self.assertEqual(s["competitors"][0][1], 2)  # Roto-Rooter / roto rooter merged
        self.assertEqual(s["sources"], [("yelp.com", 1)])
        md = v.report_md(s, BRAND)
        self.assertIn("AI visibility: Acme Plumbing", md)
        self.assertIn("| m1 |", md)


class Estimate(unittest.TestCase):
    def test_estimate_and_free_models(self):
        cat = {
            "a/x": {"pricing": {"prompt": "0.000001", "completion": "0.000002"}},
            "a/y:free": {"pricing": {"prompt": "0", "completion": "0"}},
            "a/music:free": {
                "pricing": {"prompt": "0", "completion": "0"},
                "architecture": {"output_modalities": ["audio"]},
            },
        }
        rows, missing = v.estimate(["q"] * 10, ["a/x", "gone/z"], "list", cat)
        self.assertEqual(missing, ["gone/z"])
        self.assertAlmostEqual(rows[0][1], 10 * (170e-6 + 120 * 2e-6))
        self.assertEqual(v.free_models(cat), ["a/y:free"])


if __name__ == "__main__":
    unittest.main()
