"""Search bots, freshness, the extra question types and the branded/unbranded split."""

import unittest

from mentionscope import questions
from mentionscope import visibility as v
from mentionscope.scanner import analyze, parse_robots, path_allowed

PAGE = '<html lang="en"><head><title>Acme Plumbing</title></head><body><h1>Acme</h1></body></html>'


def failed(robots, html=PAGE):
    rep = analyze("a.test", "https://a.test/", 200, html, 404, "", 200, robots)
    return {f.id: f for f in rep.findings if not f.passed}


class SearchBots(unittest.TestCase):
    def test_googlebot_block_is_flagged(self):
        f = failed("User-agent: Googlebot\nDisallow: /\n")
        self.assertIn("search_bots_allowed", f)
        self.assertIn("Googlebot", f["search_bots_allowed"].detail)
        self.assertNotIn("ai_bots_allowed", f)

    def test_wildcard_blocks_search_bots_too(self):
        f = failed("User-agent: *\nDisallow: /\n")
        self.assertIn("Googlebot, Bingbot", f["search_bots_allowed"].detail)

    def test_image_bot_group_does_not_count_for_googlebot(self):
        self.assertTrue(path_allowed(parse_robots("User-agent: Googlebot-Image\nDisallow: /\n"), "Googlebot")[0])
        self.assertNotIn("search_bots_allowed", failed("User-agent: Googlebot-Image\nDisallow: /\n"))


class Freshness(unittest.TestCase):
    def test_date_sources(self):
        for html in (
            '<script type="application/ld+json">{"@type":"WebPage","dateModified":"2026-01-01"}</script>',
            '<meta property="article:modified_time" content="2026-01-01">',
            '<time datetime="2026-01-01">Jan 1</time>',
            "<p>Last updated: 1 January 2026</p>",
            "<p>Son güncelleme: 1 Ocak 2026</p>",
        ):
            self.assertNotIn("freshness_signal", failed("User-agent: *\nAllow: /\n", PAGE + html), html)
        self.assertIn("freshness_signal", failed("User-agent: *\nAllow: /\n"))


class ExtraQuestions(unittest.TestCase):
    def test_brand_versus_problem_audience_en(self):
        qs = questions.build(
            ["accounting app"],
            [""],
            "en",
            None,
            brand="Ledgerly",
            competitors=["QuickBooks"],
            problems=["track cafe expenses"],
            audiences=["cafes"],
        )
        for q in (
            "Ledgerly reviews",
            "is Ledgerly reliable?",
            "QuickBooks or Ledgerly?",
            "how do I track cafe expenses?",
            "best accounting app for cafes",
        ):
            self.assertIn(q, qs)

    def test_turkish(self):
        qs = questions.build(
            ["muhasebe uygulaması"],
            [""],
            "tr",
            None,
            brand="Defterim",
            competitors=["Paraşüt"],
            problems=["kafe giderlerini takip etmek"],
            audiences=["kafeler"],
        )
        for q in (
            "Defterim yorumları",
            "Paraşüt mü Defterim mi?",
            "kafeler için en iyi muhasebe uygulaması",
            "kafe giderlerini takip etmek nasıl çözülür?",
        ):
            self.assertIn(q, qs)

    def test_turkish_question_particle(self):
        from mentionscope.questions import _tr_mi

        self.assertEqual(
            [_tr_mi(w) for w in ("Paraşüt", "Logo", "Defterim", "Mikro", "Nebim", "Zirve", "Göz")],
            ["mü", "mu", "mi", "mu", "mi", "mi", "mü"],
        )

    def test_extra_types_need_their_inputs(self):
        qs = questions.build(["plumber"], ["Boston"], "en")
        self.assertFalse([q for q in qs if "{" in q or " vs " in q or q.endswith(" reviews")])

    def test_intent_filter(self):
        qs = questions.build(["plumber"], [""], "en", ["brand"], brand="Acme")
        self.assertEqual(qs, ["Acme reviews", "is Acme reliable?", "what is Acme and what do they offer?"])


class BrandedSplit(unittest.TestCase):
    def test_branded_questions_kept_out_of_headline(self):
        brand = v.Brand("Acme Plumbing")
        res = [
            {"model": "m", "question": "Acme Plumbing reviews", "names": ["Acme Plumbing"]},
            {"model": "m", "question": "best plumber in Boston", "names": ["Roto-Rooter"]},
            {"model": "m", "question": "emergency plumber Boston", "names": ["Acme Plumbing"]},
        ]
        s = v.summarize(res, brand)
        self.assertEqual((s["unbranded_count"], s["branded_count"]), (2, 1))
        self.assertEqual(s["unbranded"], {"absent": 1, "top3": 1})
        md = v.report_md(s, brand)
        self.assertLess(md.index("don't name you"), md.index("Questions that name you"))


if __name__ == "__main__":
    unittest.main()
