import gzip
import json
import os
import subprocess
import sys
import unittest

from mentionscope import pages as P

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = "text/html; charset=utf-8"


def make_fetcher(site):
    """site: {url: str | bytes | (status, body, content_type)}. Unknown URLs are 404."""
    calls = []

    def fetcher(url):
        calls.append(url)
        v = site.get(url)
        if v is None:
            return 404, url, b"", ""
        if not isinstance(v, tuple):
            v = (200, v, "application/xml" if url.endswith((".xml", ".gz")) else HTML)
        st, body, ct = v
        return st, url, body.encode("utf-8") if isinstance(body, str) else body, ct

    fetcher.calls = calls
    return fetcher


def urlset(*urls):
    return "<?xml version='1.0'?><urlset>" + "".join(f"<url><loc>{u}</loc></url>" for u in urls) + "</urlset>"


def words(n, w="word"):
    return " ".join([w] * n)


def page(body, head="", title="T"):
    return f"<!doctype html><html lang=en><head><title>{title}</title>{head}</head><body>{body}</body></html>"


GOOD = page(
    "<nav><a href='/'>Home</a><a href='https://partner.example/x'>Partner</a></nav>"
    "<main><article><h1>Emergency plumbing in Boston</h1><span class='byline'>By Jane Doe</span>"
    "<p>An emergency plumber in Boston usually arrives within 60 minutes and charges between $150 and $400 "
    "for a standard call-out, depending on the time of day and the repair involved.</p>"
    "<h2>How much does a plumber cost?</h2>"
    f"<p>{words(60)} Prices rose 12% in 2024, and 3 of 4 jobs cost under $300. Typical jobs take 2 hours.</p>"
    "<h2>Which repairs are urgent?</h2><ul><li>Burst pipe</li><li>Gas smell</li></ul>"
    "<blockquote>Water damage spreads fast.</blockquote>"
    "<p>\u201cAlways shut the main valve first, then call us right away\u201d \u2014 Mike Ross, master plumber</p>"
    f"<p>{words(200)} See the <a href='https://www.epa.gov/watersense'>EPA guide</a> and "
    "<a href='https://twitter.com/share?u=1'>tweet</a>.</p></article></main>"
    "<footer><a href='https://other.example/'>ad</a> Updated 2020</footer>",
    head="<meta property='article:modified_time' content='2024-05-01'>"
    '<script type=\'application/ld+json\'>{"@type": "FAQPage", "author": {"name": "J"}, '
    '"dateModified": "2024-05-01"}</script>',
)

BARE = page("<h1>Welcome</h1><h1>Again</h1><p>Hello there friend.</p>")


class Fixtures(unittest.TestCase):
    def test_good_page_passes_everything(self):
        r = P.analyze_page("https://acme.com/a", GOOD)
        self.assertEqual(r["failing"], [], r)
        self.assertEqual(r["score"], 100)
        self.assertTrue(r["answer_first"])
        self.assertEqual(r["outbound"], 1)  # epa.gov only: nav/footer partner links and twitter excluded
        self.assertIn("FAQPage", r["schema_found"])
        self.assertTrue(r["has_faq_schema"])

    def test_bare_page_fails_and_is_thin(self):
        r = P.analyze_page("https://acme.com/", BARE)
        self.assertTrue(r["thin"])
        self.assertFalse(r["answer_first"])
        self.assertFalse(r["checks"]["heading_structure"])  # two h1, no h2
        self.assertLess(r["score"], 20)
        self.assertGreaterEqual(r["score"], 0)
        self.assertEqual(r["failing"][0], "answer_first")  # heaviest failing check first

    def test_score_bounds_on_junk(self):
        for h in ("", "<", "<<<>>>", "<p>" * 50, "<div><p>unclosed", "plain text"):
            r = P.analyze_page("https://acme.com/", h)
            self.assertTrue(0 <= r["score"] <= 100)

    def test_weights_sum_to_100(self):
        self.assertEqual(sum(P.WEIGHTS.values()), 100)

    def test_answer_first_boundaries(self):
        def op(n, extra=""):
            return P.analyze_page("https://a.com/", page(f"<main>{extra}<p>{words(n)}</p></main>"))

        self.assertFalse(op(19)["answer_first"])
        self.assertTrue(op(20)["answer_first"])
        self.assertTrue(op(80)["answer_first"])
        self.assertFalse(op(81)["answer_first"])
        # cookie text and tiny labels are not the opening paragraph
        r = op(40, "<p>We use cookies to improve your experience on this site, accept all.</p><p>Posted today</p>")
        self.assertTrue(r["answer_first"])
        self.assertEqual(r["opening_words"], 40)

    def test_boilerplate_skipped_for_opening(self):
        h = page(
            f"<header><p>{words(30, 'menu')}</p></header><div class='cookie-banner'><p>{words(25, 'cookie')}</p></div>"
            f"<p>{words(10)}</p>"
        )
        self.assertEqual(P.analyze_page("https://a.com/", h)["opening_words"], 10)

    def test_layout_wrapper_class_does_not_hide_content(self):
        h = page(f"<div class='has-sidebar'><main><p>{words(30)}</p></main></div>")
        self.assertEqual(P.analyze_page("https://a.com/", h)["opening_words"], 30)

    def test_question_headings_en_tr(self):
        for t in (
            "How does it work",
            "What is GEO?",
            "Why bother",
            "Which plan fits",
            "When to call",
            "Who needs it",
            "Can I do it myself",
            "Does it work",
            "Is it worth it",
            "Are there fees",
            "Plain statement?",
            "Nasıl çalışır",
            "Neden önemli",
            "Hangi paket",
            "Kim kullanır",
            "Ne zaman aranır",
            "Fiyatlar uygun mu",
            "Garanti var mı",
            "Bu iş yapılır mı",
        ):
            self.assertTrue(P.is_question_heading(t), t)
        for t in ("Our services", "Pricing", "Contact us", "İletişim", "Hakkımızda", ""):
            self.assertFalse(P.is_question_heading(t), t)
        h = page("<main><h1>x</h1><h2>Nasıl çalışır?</h2><h3>Pricing</h3><h2>Is it safe</h2></main>")
        self.assertEqual(P.analyze_page("https://a.com/", h)["question_headings"], 2)

    def test_statistics_density(self):
        txt = "Costs fell 20% to $500 in 2023 after 3 years and 40 km of pipe. " + words(100)
        r = P.analyze_page("https://a.com/", page(f"<main><p>{txt}</p></main>"))
        self.assertEqual(r["stat_count"], 5)
        self.assertGreater(r["stats_per_1000"], 30)
        self.assertTrue(r["checks"]["statistics"])
        none = P.analyze_page("https://a.com/", page(f"<main><p>{words(300)}</p></main>"))
        self.assertEqual(none["stat_count"], 0)
        self.assertFalse(none["checks"]["statistics"])

    def test_quotes(self):
        q = P.analyze_page("https://a.com/", page("<main><blockquote>x</blockquote><q>y</q></main>"))
        self.assertEqual(q["quotes"], 2)
        attributed = "<main><p>\u201cThis is exactly what we needed for the job\u201d \u2014 A. Customer</p></main>"
        self.assertEqual(P.analyze_page("https://a.com/", page(attributed))["quotes"], 1)
        unattributed = "<main><p>\u201cThis is exactly what we needed for the job\u201d and more.</p></main>"
        self.assertEqual(P.analyze_page("https://a.com/", page(unattributed))["quotes"], 0)

    def test_outbound_internal_social(self):
        body = (
            "<main><p>words here for padding the paragraph out. "
            "<a href='/pricing'>in</a> <a href='https://www.acme.com/x'>www</a> "
            "<a href='https://facebook.com/acme'>fb</a> <a href='https://x.com/a'>x</a> "
            "<a href='https://linkedin.com/in/a'>li</a> <a href='mailto:a@b.co'>m</a> "
            "<a href='https://nih.gov/a'>one</a> <a href='https://nih.gov/a'>dup</a> "
            "<a href='https://who.int/b'>two</a></p></main>"
        )
        r = P.analyze_page("https://acme.com/blog", page(body))
        self.assertEqual(r["outbound_links"], ["https://nih.gov/a", "https://who.int/b"])

    def test_date_and_author_signals(self):
        none = P.analyze_page("https://a.com/", page("<main><p>nothing</p></main>"))
        self.assertFalse(none["date"] or none["author"])
        for body, head in (
            ("<main><time datetime='2024-01-01'>Jan</time></main>", ""),
            ("<main><p>Last updated 3 May</p></main>", ""),
            ("<main><p>Son güncelleme 3 Mayıs</p></main>", ""),
            ("<main></main>", "<meta property='article:modified_time' content='2024'>"),
            ("<main></main>", '<script type=\'application/ld+json\'>{"datePublished": "2024"}</script>'),
        ):
            self.assertTrue(P.analyze_page("https://a.com/", page(body, head))["date"], body + head)
        for body, head in (
            ("<main><a rel='author' href='/j'>J</a></main>", ""),
            ("<main><div class='post-byline'>x</div></main>", ""),
            ("<main></main>", '<script type=\'application/ld+json\'>{"author": "J"}</script>'),
        ):
            self.assertTrue(P.analyze_page("https://a.com/", page(body, head))["author"], body + head)

    def test_schema_types_detected(self):
        ld = (
            '<script type=\'application/ld+json\'>{"@graph": [{"@type": "Article"}, '
            '{"@type": ["Organization", "HowTo"]}]}</script>'
        )
        r = P.analyze_page("https://a.com/", page("<main></main>", ld))
        self.assertEqual(r["schema_found"], ["Article", "HowTo", "Organization"])
        self.assertTrue(r["checks"]["schema_type"])
        self.assertFalse(r["has_faq_schema"])


class Discovery(unittest.TestCase):
    def test_robots_sitemap_line_and_same_host_filter(self):
        f = make_fetcher(
            {
                "https://acme.com/": GOOD,
                "https://acme.com/robots.txt": "User-agent: *\nAllow: /\nSitemap: https://acme.com/maps/main.xml\n",
                "https://acme.com/maps/main.xml": urlset(
                    "https://acme.com/a",
                    "https://evil.com/b",
                    "https://acme.com/c",
                    "http://acme.com/a#frag",
                    "https://acme.com/logo.png",
                    "https://www.acme.com/d",
                ),
            }
        )
        home, urls, how = P.discover("acme.com", 10, f)
        self.assertEqual(home, "https://acme.com/")
        # evil.com dropped, image dropped, http/#frag duplicate of /a dropped, www counts as the same host
        self.assertEqual(
            urls, ["https://acme.com/", "https://acme.com/a", "https://acme.com/c", "https://www.acme.com/d"]
        )
        self.assertEqual(how, "sitemap")
        self.assertNotIn("https://acme.com/sitemap.xml", f.calls)

    def test_default_sitemap_index_and_cap(self):
        kids = {f"https://acme.com/s{i}.xml": urlset(f"https://acme.com/p{i}") for i in range(8)}
        idx = "<sitemapindex>" + "".join(f"<sitemap><loc>{k}</loc></sitemap>" for k in kids) + "</sitemapindex>"
        f = make_fetcher({"https://acme.com/": GOOD, "https://acme.com/sitemap.xml": idx, **kids})
        _, urls, _ = P.discover("acme.com", 50, f)
        self.assertEqual(len(urls), 1 + P.MAX_CHILD_SITEMAPS)
        self.assertEqual(
            sum(1 for c in f.calls if c.endswith(tuple(f"s{i}.xml" for i in range(8)))), P.MAX_CHILD_SITEMAPS
        )

    def test_gzip_sitemap(self):
        gz = gzip.compress(urlset("https://acme.com/zipped").encode())
        f = make_fetcher({"https://acme.com/": GOOD, "https://acme.com/sitemap.xml": (200, gz, "application/gzip")})
        self.assertIn("https://acme.com/zipped", P.discover("acme.com", 5, f)[1])

    def test_path_diversity(self):
        blog = [f"https://acme.com/blog/post-{i}" for i in range(20)]
        other = ["https://acme.com/services/drain", "https://acme.com/about", "https://acme.com/en/pricing"]
        f = make_fetcher({"https://acme.com/": GOOD, "https://acme.com/sitemap.xml": urlset(*blog, *other)})
        _, urls, _ = P.discover("acme.com", 5, f)
        self.assertEqual(urls[0], "https://acme.com/")
        self.assertEqual(len(urls), 5)
        self.assertLessEqual(sum(1 for u in urls if "/blog/" in u), 2)
        self.assertIn("https://acme.com/services/drain", urls)
        self.assertIn("https://acme.com/about", urls)

    def test_no_sitemap_falls_back_to_homepage_links(self):
        home = page(
            "<main><a href='/about'>a</a><a href='https://acme.com/contact'>c</a>"
            "<a href='https://other.com/x'>o</a><a href='/img.jpg'>i</a><a href='#top'>t</a></main>"
        )
        f = make_fetcher({"https://acme.com/": home})
        _, urls, how = P.discover("acme.com", 10, f)
        self.assertEqual(urls, ["https://acme.com/", "https://acme.com/about", "https://acme.com/contact"])
        self.assertIn("homepage links", how)

    def test_url_with_path_is_kept(self):
        f = make_fetcher({"https://acme.com/": GOOD})
        _, urls, _ = P.discover("https://acme.com/blog/post-1", 10, f)
        self.assertEqual(urls, ["https://acme.com/blog/post-1", "https://acme.com/"])  # the given page comes first

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            P.discover("not a domain", 5, make_fetcher({}))


def site_fixture():
    return make_fetcher(
        {
            "https://acme.com/": GOOD,
            "https://acme.com/robots.txt": "Sitemap: https://acme.com/sitemap.xml",
            "https://acme.com/sitemap.xml": urlset(
                "https://acme.com/bare", "https://acme.com/file", "https://acme.com/gone", "https://acme.com/json"
            ),
            "https://acme.com/bare": BARE,
            "https://acme.com/file": (200, b"%PDF-1.4", "application/pdf"),
            "https://acme.com/gone": (404, "", HTML),
            "https://acme.com/json": (200, '{"a": 1}', "application/json"),
        }
    )


class Audit(unittest.TestCase):
    def test_audit_skips_non_html_and_errors(self):
        r = P.audit("acme.com", 10, 2, site_fixture())
        self.assertEqual([p["url"] for p in r["pages"]], ["https://acme.com/", "https://acme.com/bare"])
        self.assertEqual(
            sorted(x["url"] for x in r["skipped"]),
            ["https://acme.com/file", "https://acme.com/gone", "https://acme.com/json"],
        )
        s = r["summary"]
        self.assertEqual(s["pages"], 2)
        self.assertEqual(s["average_score"], (100 + r["pages"][1]["score"]) / 2)
        self.assertEqual((s["answer_first_pct"], s["faq_schema_pct"], s["dates_pct"]), (50, 50, 50))
        self.assertEqual(s["thin_pages"], 1)

    def test_homepage_fetched_once(self):
        f = site_fixture()
        P.audit("acme.com", 10, 1, f)
        self.assertEqual(f.calls.count("https://acme.com/"), 1)

    def test_fix_list_ranked_and_names_pages(self):
        r = P.audit("acme.com", 10, 2, site_fixture())
        pts = [x["points"] for x in r["fixes"]]
        self.assertEqual(pts, sorted(pts, reverse=True))
        self.assertEqual(r["fixes"][0]["check"], "answer_first")
        self.assertEqual(r["fixes"][0]["pages"], ["https://acme.com/bare"])
        self.assertTrue(any(x["check"] == "thin" for x in r["fixes"]))

    def test_outputs(self):
        r = P.audit("acme.com", 10, 2, site_fixture())
        md = P.render_md(r)
        self.assertIn("# Content citability audit: acme.com", md)
        self.assertIn("arXiv:2311.09735", md)
        self.assertIn("| https://acme.com/bare |", md)
        self.assertIn("What to fix, most impactful first", md)
        table = P.render_table(r)
        self.assertIn("100/100  https://acme.com/", table)
        self.assertIn("(THIN)", table)
        j = json.loads(json.dumps(r))
        for k in ("summary", "pages", "skipped", "fixes", "site", "discovery"):
            self.assertIn(k, j)
        self.assertIn("checks", j["pages"][0])
        self.assertIn("stats_per_1000", j["pages"][0])

    def test_nothing_readable(self):
        r = P.audit("acme.com", 5, 1, make_fetcher({}))
        self.assertEqual(r["pages"], [])
        self.assertIn("No readable", P.render_table(r))
        self.assertIn("No readable", P.render_md(r))


class Cli(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-m", "mentionscope", *args], capture_output=True, cwd=ROOT, timeout=60)

    def test_limit_range_and_bad_input(self):
        for args in (
            ["pages", "acme.com", "--limit", "0"],
            ["pages", "acme.com", "--limit", "51"],
            ["pages", "acme.com", "--limit", "x"],
            ["pages", "acme.com", "--workers", "0"],
            ["pages", "not a domain"],
        ):
            p = self.run_cli(*args)
            self.assertEqual(p.returncode, 2, args)
            self.assertNotIn(b"Traceback", p.stderr)

    def test_listed_in_usage_and_scan_still_default(self):
        out = self.run_cli("--help").stdout.decode("utf-8")
        self.assertIn("mentionscope pages", out)
        from mentionscope import cli

        self.assertIn("pages", cli.COMMANDS)
        p = self.run_cli("bad command")
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
