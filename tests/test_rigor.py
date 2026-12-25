import json
import os
import subprocess
import sys
import tempfile
import unittest

from mentionscope import visibility as v

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRAND = v.Brand("Acme", domain="acme.com")
QUIET = lambda *_: None


def rec(model, q, names, run=None, mode="list", sources=None):
    r = {"model": model, "mode": mode, "question": q, "names": names, "cost": 0.0}
    if run is not None:
        r["run"] = run
    if sources is not None:
        r["sources"] = sources
    return r


class Stats(unittest.TestCase):
    # Expected values worked out by hand from the Wilson formula, z = 1.96, z^2 = 3.8416:
    #   centre = (p + z^2/2n) / (1 + z^2/n); half = z*sqrt(p(1-p)/n + z^2/4n^2) / (1 + z^2/n)
    #   k=0,  n=10 : centre 0.13877, half 0.13877           -> (0.0000, 0.2775)
    #   k=5,  n=10 : centre 0.5,     half 1.96*0.18602/1.38416 = 0.2634 -> (0.2366, 0.7634)
    #   k=50, n=100: centre 0.5,     half 1.96*0.05095/1.03842 = 0.0962 -> (0.4038, 0.5962)
    def test_wilson_known_values(self):
        for (k, n), (lo, hi) in {
            (0, 10): (0.0, 0.2775),
            (5, 10): (0.2366, 0.7634),
            (50, 100): (0.4038, 0.5962),
            (10, 10): (0.7225, 1.0),
        }.items():
            got = v.wilson(k, n)
            self.assertAlmostEqual(got[0], lo, places=3, msg=(k, n))
            self.assertAlmostEqual(got[1], hi, places=3, msg=(k, n))

    def test_wilson_empty_is_uninformative(self):
        self.assertEqual(v.wilson(0, 0), (0.0, 1.0))

    def test_z_test(self):
        # 50/100 vs 50/100: identical -> p = 1
        self.assertAlmostEqual(v.two_prop_p(50, 100, 50, 100), 1.0)
        # 30/100 vs 50/100: pooled p .4, se = sqrt(.24*.02)=.0693, z=2.887, two-sided p = 0.0039
        self.assertAlmostEqual(v.two_prop_p(30, 100, 50, 100), 0.0039, places=3)
        # 5/10 vs 6/10: nowhere near significant
        self.assertGreater(v.two_prop_p(5, 10, 6, 10), 0.5)
        self.assertEqual(v.two_prop_p(0, 10, 0, 10), 1.0)
        self.assertEqual(v.two_prop_p(0, 0, 1, 10), 1.0)

    def test_fmt_rate(self):
        st = v.rate_stats([1] * 17 + [None] * 33)
        self.assertEqual(v.fmt_rate(st), "34% (95% CI 22-48%, n=50)")
        self.assertEqual(v.fmt_rate(v.rate_stats([])), "-")


class Runs(unittest.TestCase):
    def setUp(self):
        self.out = os.path.join(tempfile.mkdtemp(), "r.jsonl")
        self.calls = 0

        def chat(key, model, messages, web=False, max_tokens=300):
            self.calls += 1
            return '{"recommendations": ["Acme", "Other Co"]}', [], 0.001

        self.chat = chat

    def go(self, runs):
        v.run(
            ["q1", "q2"], ["m1"], BRAND, self.out, "list", budget=5, workers=2, chat_fn=self.chat, log=QUIET, runs=runs
        )

    def test_runs_recorded_and_resume_makes_no_extra_calls(self):
        self.go(2)
        res = v.load_results(self.out)
        self.assertEqual(self.calls, 4)
        self.assertEqual(sorted(r["run"] for r in res), [0, 0, 1, 1])
        self.go(2)
        self.assertEqual(self.calls, 4)
        self.go(3)  # only the third repeat is new
        self.assertEqual(self.calls, 6)

    def test_old_records_without_run_count_as_run_zero(self):
        with open(self.out, "w", encoding="utf-8", newline="\n") as f:
            for q in ("q1", "q2"):
                f.write(json.dumps({"model": "m1", "mode": "list", "question": q, "names": [], "cost": 0}) + "\n")
        self.go(1)
        self.assertEqual(self.calls, 0)
        self.go(2)
        self.assertEqual(self.calls, 2)  # runs 1 of both questions

    def test_estimate_multiplies_by_runs(self):
        cat = {"a/x": {"pricing": {"prompt": "0.000001", "completion": "0.000002"}}}
        one = v.estimate(["q"] * 10, ["a/x"], "list", cat)[0][0][1]
        three = v.estimate(["q"] * 10, ["a/x"], "list", cat, runs=3)[0][0][1]
        self.assertAlmostEqual(three, 3 * one)

    def test_runs_must_be_positive(self):
        p = subprocess.run(
            [sys.executable, "-m", "mentionscope", "visibility", "--brand", "A", "--runs", "0"],
            capture_output=True,
            cwd=ROOT,
        )
        self.assertEqual(p.returncode, 2)
        self.assertNotIn(b"Traceback", p.stderr)


class Summary(unittest.TestCase):
    def data(self):
        res = []
        for run in range(4):  # q1: named in 2 of 4 runs; q2 never; branded question always
            res.append(rec("m1", "best plumber?", ["X", "Acme"] if run < 2 else ["X", "Y"], run))
            res.append(rec("m1", "emergency plumber?", ["X", "Y", "Z"], run))
            res.append(
                rec("m2", "best plumber?", ["Acme", "X"], run, "live", ["https://acme.com/a", "https://yelp.com"])
            )
            res.append(rec("m1", "Acme reviews", ["Acme"], run))
        return res

    def test_headline_branded_and_models(self):
        s = v.summarize(self.data(), BRAND)
        self.assertEqual((s["headline"]["k"], s["headline"]["n"]), (6, 12))
        self.assertEqual((s["branded_rate"]["k"], s["branded_rate"]["n"]), (4, 4))
        self.assertEqual((s["model_rates"]["m1"]["k"], s["model_rates"]["m1"]["n"]), (2, 8))
        self.assertEqual((s["model_rates"]["m2"]["k"], s["model_rates"]["m2"]["n"]), (4, 4))
        # position: m1 q1 two times at rank 2, m2 four times at rank 1 -> (2*2+4*1)/6
        self.assertAlmostEqual(s["headline"]["mean_position"], 8 / 6, places=2)
        self.assertEqual(s["runs"], 4)

    def test_share_of_voice_and_competitors(self):
        s = v.summarize(self.data(), BRAND)
        # unbranded: 4 + 4 + 4 + 12 names... count: q1/m1 4x2=8, q2/m1 4x3=12, q1/m2 4x2=8 -> 28 names; Acme in 6 samples
        self.assertEqual(s["share_of_voice"]["names_listed"], 28)
        self.assertEqual(s["share_of_voice"]["brand_samples"], 6)
        top = s["top_competitors"][0]
        self.assertEqual(top["name"], "X")
        self.assertEqual(top["samples"], 12)
        self.assertAlmostEqual(top["share"], 1.0)

    def test_unstable_questions(self):
        s = v.summarize(self.data(), BRAND)
        self.assertEqual(
            [(u["question"], u["model"], u["k"], u["n"]) for u in s["unstable"]], [("best plumber?", "m1", 2, 4)]
        )
        single = v.summarize([rec("m1", "q", ["Acme"])], BRAND)
        self.assertEqual(single["unstable"], [])
        self.assertEqual(single["runs"], 1)

    def test_citation_share_live_only(self):
        s = v.summarize(self.data(), BRAND)
        self.assertEqual((s["citation"]["k"], s["citation"]["n"]), (4, 4))
        self.assertIsNone(v.summarize([rec("m1", "q", [])], BRAND)["citation"])

    def test_old_records_without_new_fields(self):
        old = [{"model": "m", "question": "q1", "names": ["Acme"], "cost": 0.01}]
        s = v.summarize(old, BRAND)
        self.assertEqual(s["headline"]["n"], 1)
        self.assertIn("AI visibility", v.report_md(s, BRAND))

    def test_json_shape(self):
        s = v.summarize(self.data(), BRAND)
        out = os.path.join(tempfile.mkdtemp(), "sub", "s.json")
        v.write_json(out, s)
        with open(out, "rb") as f:
            raw = f.read()
        self.assertNotIn(b"\r\n", raw)
        j = json.loads(raw.decode("utf-8"))
        for key in (
            "headline",
            "branded_rate",
            "model_rates",
            "share_of_voice",
            "top_competitors",
            "unstable",
            "citation",
            "runs",
            "sources",
        ):
            self.assertIn(key, j)
        for key in ("k", "n", "rate", "ci_low", "ci_high", "mean_position"):
            self.assertIn(key, j["headline"])

    def test_report_shows_ci_and_small_sample_note(self):
        md = v.report_md(v.summarize(self.data(), BRAND), BRAND)
        self.assertIn("50% (95% CI", md)
        self.assertIn("n=12)", md)
        self.assertIn("sample is small", md)
        self.assertIn("Unstable questions", md)
        self.assertIn("Share of voice", md)
        big = [rec("m", f"q{i}", ["Acme"] if i % 2 else ["X"]) for i in range(40)]
        self.assertNotIn("sample is small", v.report_md(v.summarize(big, BRAND), BRAND))
        self.assertLess(md.index("don't name you"), md.index("Questions that name you"))


class Compare(unittest.TestCase):
    def test_real_change_vs_noise(self):
        before = [rec("m", f"q{i}", ["X"]) for i in range(100)]
        after = [rec("m", f"q{i}", ["Acme"] if i < 60 else ["X"]) for i in range(100)]
        d = v.compare_data(before, after, BRAND)
        self.assertEqual(d["headline"]["verdict"], "real change (p<0.05)")
        self.assertEqual(d["headline"]["change_points"], 60.0)
        md = v.compare_md(before, after, BRAND)
        self.assertIn("real change (p<0.05)", md)
        small_a = [rec("m", f"q{i}", ["Acme"] if i < 1 else ["X"]) for i in range(5)]
        small_b = [rec("m", f"q{i}", ["X"]) for i in range(5)]
        self.assertEqual(v.compare_data(small_b, small_a, BRAND)["headline"]["verdict"], "within noise")

    def test_pooled_runs_and_old_files(self):
        before = [rec("m", "q", ["X"])]  # old file, no run
        after = [rec("m", "q", ["Acme"], 0), rec("m", "q", ["X"], 1), rec("m", "q", ["X"], 2)]
        d = v.compare_data(before, after, BRAND)
        self.assertEqual(d["pairs"], 1)
        self.assertEqual((d["headline"]["after"]["k"], d["headline"]["after"]["n"]), (1, 3))
        self.assertEqual(d["runs"], {"before": 1, "after": 3})


if __name__ == "__main__":
    unittest.main()
