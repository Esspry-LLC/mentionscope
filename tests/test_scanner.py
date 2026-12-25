import unittest

from mentionscope.scanner import analyze, blocked_bots

GOOD = """<html lang="en"><head><title>Acme Plumbing - Boston</title>
<meta name="description" content="Acme Plumbing repairs and installs pipes across Greater Boston, 24/7 emergency service since 1998.">
<link rel="canonical" href="https://acme.test/"><meta property="og:title" content="Acme">
<script type="application/ld+json">{"@type":"LocalBusiness","sameAs":["https://x.com/a"]}</script>
<script type="application/ld+json">{"@type":"FAQPage","dateModified":"2026-12-01"}</script></head>
<body><h1>Acme Plumbing</h1><p>%s</p></body></html>""" % ("word " * 200)


def run(html, llms=(200, "# Acme\n> plumbing"), robots=(200, "User-agent: *\nAllow: /\nSitemap: https://a/s.xml")):
    return analyze("acme.test", "https://acme.test", 200, html, llms[0], llms[1], robots[0], robots[1])


class T(unittest.TestCase):
    def test_good_site_scores_clean(self):
        r = run(GOOD)
        self.assertEqual(r.score, 0, [f.id for f in r.findings if not f.passed])

    def test_empty_site_scores_high(self):
        r = run("<html><body></body></html>", llms=(404, ""), robots=(404, ""))
        self.assertGreaterEqual(r.score, 60)

    def test_unreachable_is_100(self):
        r = analyze("x.test", "https://x.test", "ERR:URLError", "", None, "", None, "")
        self.assertEqual(r.score, 100)

    def test_ai_bot_block_detected(self):
        self.assertEqual(blocked_bots("User-agent: GPTBot\nDisallow: /\n"), ["GPTBot"])
        self.assertEqual(blocked_bots("User-agent: GPTBot\nDisallow: /private\n"), [])
        self.assertEqual(len(blocked_bots("User-agent: *\nDisallow: /\n")), 11)

    def test_llms_html_page_is_not_a_map(self):
        r = run(GOOD, llms=(200, "<html><body>404 page</body></html>"))
        self.assertIn("llms_txt", [f.id for f in r.findings if not f.passed])

    def test_generic_schema_only_flagged(self):
        html = GOOD.replace('"LocalBusiness"', '"WebSite"').replace('"FAQPage"', '"WebPage"')
        failed = [f.id for f in run(html).findings if not f.passed]
        self.assertIn("schema_specific", failed)


if __name__ == "__main__":
    unittest.main()
