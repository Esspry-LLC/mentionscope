"""Multi-page content citability audit: `mentionscope pages example.com`.

`scan` asks whether AI crawlers can reach a site. This asks whether the pages
themselves are worth quoting: does each one open with a direct answer, carry
numbers, sources and quotations, say who wrote it and when, and mark itself up
so a machine can tell what it is.

Everything is measured from the raw HTML (what a non-JavaScript crawler sees).
`analyze_page` is pure, so the checks are unit-testable offline. Standard library only.
"""

from __future__ import annotations

import collections
import html as htmllib
import json
import re
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from . import scanner
from .safety import clean, clean_tree, strip_lines
from .scanner import display_host, fetch_raw, jsonld, looks_like_html, meta, normalize, readable_url

# Points per check, summing to 100. These are heuristics, not measured ranking factors, and the
# evidence behind them is mixed. A lab study (Aggarwal et al., "GEO: Generative Engine Optimization",
# KDD 2024, arXiv:2311.09735) found that adding quotations, statistics and cited sources raised a
# page's visibility in generative-engine answers by up to 40% on its benchmark. A 2026 field study of
# 440 real ChatGPT / AI Overviews / Gemini answers (Cognova) found statistics had no effect and
# quotations a slightly negative one, while freshness and question-style headings helped. So the
# weights lean on the signals both kinds of evidence agree on (a direct answer, a date, headings that
# match questions) and keep the contested ones small. A high score means "well built to be quoted",
# not "will be quoted": check the effect with `visibility` before and after.
WEIGHTS = {
    "answer_first": 15,  # opening paragraph of 20-80 words
    "date_signal": 15,  # published / updated date a machine or reader can find
    "question_headings": 12,  # headings phrased as the questions buyers ask
    "depth": 10,  # at least 300 words of real content
    "outbound_citations": 10,  # links out to other sites as sources
    "author_signal": 8,  # who wrote it
    "schema_type": 8,  # JSON-LD that says what the page is
    "heading_structure": 6,  # exactly one h1 and at least one h2
    "lists_tables": 6,  # lists or tables an answer engine can lift
    "statistics": 6,  # concrete numbers: %, money, units, years (contested in field data)
    "quotations": 4,  # quoted, attributed statements (contested in field data)
}
assert sum(WEIGHTS.values()) == 100

THIN_WORDS = 150
DEEP_WORDS = 300
ANSWER_MIN, ANSWER_MAX = 20, 80
MAX_CHILD_SITEMAPS = 5
MAX_URLS = 5000
SITEMAP_BYTES = 2_000_000
SITEMAP_INFLATED = 10_000_000

CONTENT_SCHEMA = {"FAQPage", "Article", "BlogPosting", "NewsArticle", "HowTo", "Product", "Service", "QAPage"}
TRACKED_SCHEMA = ["FAQPage", "Article", "BlogPosting", "HowTo", "Product", "Organization", "LocalBusiness"]
SOCIAL = (
    "facebook.com",
    "fb.com",
    "twitter.com",
    "x.com",
    "linkedin.com",
    "instagram.com",
    "pinterest.com",
    "tiktok.com",
    "youtube.com",
    "youtu.be",
    "t.me",
    "telegram.me",
    "wa.me",
    "whatsapp.com",
    "reddit.com",
    "threads.net",
    "bsky.app",
    "tumblr.com",
    "snapchat.com",
)
SKIP_EXT = (
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
    ".svg",
    ".ico",
    ".pdf",
    ".zip",
    ".xml",
    ".css",
    ".js",
    ".json",
    ".mp4",
    ".mp3",
    ".webm",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".rss",
    ".txt",
    ".gz",
)

CHECK_TEXT = {  # fix-list wording, one plain sentence each
    "answer_first": "Open with a direct 20-80 word paragraph that answers the page's main question, "
    "so an AI can lift the answer without reading further.",
    "statistics": "Add concrete numbers (percentages, prices, counts, years) with their source. "
    "Pages with figures are easier to quote than pages with adjectives.",
    "outbound_citations": "Link out to the sources behind your claims (studies, standards, official data) "
    "in the body text, not just the footer.",
    "schema_type": "Add JSON-LD that says what the page is: Article or BlogPosting for posts, "
    "FAQPage for question lists, HowTo for guides, Product or Service for offers.",
    "date_signal": "Show when the page was published or last updated, both visibly and as "
    "datePublished/dateModified in JSON-LD.",
    "question_headings": "Phrase some H2/H3 headings as the questions buyers type "
    "(How much does...? Which...? Is it worth...?) and answer each right below.",
    "quotations": "Add a quoted statement from a named expert, customer or document, with attribution.",
    "depth": "Expand the page to at least 300 words of real content.",
    "author_signal": "Name the author (byline, rel=author or JSON-LD author) so the content has an accountable source.",
    "heading_structure": "Use exactly one H1 and break the page into H2 sections.",
    "lists_tables": "Add a list or table where the content is a set of steps, options or figures.",
}
CHECK_LABEL = {
    "answer_first": "no answer-first opening",
    "statistics": "no statistics",
    "outbound_citations": "no outbound citations",
    "schema_type": "no content schema",
    "date_signal": "no date",
    "question_headings": "no question headings",
    "quotations": "no quotations",
    "depth": "under 300 words",
    "author_signal": "no author",
    "heading_structure": "heading structure",
    "lists_tables": "no lists or tables",
}


# ---------- HTML parsing ----------

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
SKIP_TEXT = {"script", "style", "noscript", "template", "svg", "head", "title"}
BOILER_TAGS = {"nav", "footer", "aside"}
# whole class/id tokens only, so a layout wrapper such as "has-sidebar" does not hide the page
BOILER_ATTR = re.compile(
    r"(?i)cookie|consent|gdpr|(?:^|\s)(?:(?:nav|menu|navbar|sidebar|footer|widget|social|share|"
    r"breadcrumbs?|popup|modal|newsletter)s?(?:[-_]\S*)?|\S*[-_](?:nav|menu))(?=\s|$)"
)
BOILER_ROLE = {"navigation", "banner", "contentinfo", "complementary"}
COOKIE_TEXT = re.compile(r"(?i)cookie|çerez|consent|gdpr|accept (all|cookies)|tracking technolog")
BYLINE = re.compile(r"(?i)byline|\bauthor\b|author-|posted-by|written-by|\bvcard\b")


class _Doc(HTMLParser):
    """Collects what the checks need, tagging each piece as main content or page furniture
    (nav, footer, sidebar, cookie banner...). A <header> counts as furniture only outside <article>/<main>."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []  # (tag, boiler, main)
        self.chunks = []  # (text, in_main, boiler)
        self.paras = []  # (text, in_main, boiler)
        self.heads = []  # (level, text, in_main, boiler)
        self.links = []  # (href, boiler, rel)
        self.quote_tags = 0
        self.lists = 0
        self.tables = 0
        self.byline = False
        self.time_tag = False
        self._p = self._h = None
        self._skip = 0

    def _flags(self):
        return (any(t[1] for t in self.stack), any(t[2] for t in self.stack))

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        ident = f"{a.get('class', '')} {a.get('id', '')}"
        if BYLINE.search(ident) or a.get("itemprop", "").lower() == "author":
            self.byline = True
        if tag == "time" and a.get("datetime"):
            self.time_tag = True
        if tag == "a" and a.get("href"):
            b, _ = self._flags()
            self.links.append((a["href"].strip(), b, a.get("rel", "").lower()))
        if tag in VOID:
            return
        in_article = any(t[0] in ("article", "main") for t in self.stack)
        boiler = (
            tag in BOILER_TAGS
            or (tag == "header" and not in_article)
            or bool(BOILER_ATTR.search(ident))
            or a.get("role", "").lower() in BOILER_ROLE
        )
        if tag in ("main", "article", "body", "html"):
            boiler = False
        main = tag in ("main", "article") or a.get("role", "").lower() == "main"
        self.stack.append((tag, boiler, main))
        b, m = self._flags()
        if tag in SKIP_TEXT:
            self._skip += 1
        elif tag == "p":
            self._p = []
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._h = (int(tag[1]), [])
        if not b:
            if tag in ("blockquote", "q"):
                self.quote_tags += 1
            elif tag in ("ul", "ol"):
                self.lists += 1
            elif tag == "table":
                self.tables += 1

    def handle_endtag(self, tag):
        idx = next((i for i in range(len(self.stack) - 1, -1, -1) if self.stack[i][0] == tag), None)
        if idx is None:
            return
        b, m = self._flags()
        if tag == "p" and self._p is not None:
            self.paras.append((" ".join("".join(self._p).split()), m, b))
            self._p = None
        elif self._h is not None and tag == f"h{self._h[0]}":
            self.heads.append((self._h[0], " ".join("".join(self._h[1]).split()), m, b))
            self._h = None
        for t in self.stack[idx:]:
            if t[0] in SKIP_TEXT:
                self._skip -= 1
        del self.stack[idx:]
        self._skip = max(self._skip, 0)

    def handle_data(self, data):
        if self._skip or not data.strip():
            return
        b, m = self._flags()
        self.chunks.append((data, m, b))
        if self._p is not None:
            self._p.append(data)
        if self._h is not None:
            self._h[1].append(data)


def _lower(s):
    return s.replace("İ", "i").lower()


Q_START = {
    "how",
    "what",
    "why",
    "which",
    "when",
    "who",
    "can",
    "does",
    "is",
    "are",
    "nasıl",
    "ne",
    "neden",
    "hangi",
    "kim",
    "nedir",
}
Q_END_TR = {"mi", "mı", "mu", "mü"}


def is_question_heading(text: str) -> bool:
    """A heading phrased as a question: ends in '?', starts with how/what/why/which/when/who/can/does/is/are
    (or Turkish nasıl/ne/neden/hangi/kim), or ends with the Turkish question particle mi/mı/mu/mü."""
    t = _lower(text.strip())
    if not t:
        return False
    if t.rstrip().endswith("?"):
        return True
    words = re.findall(r"\w+", t)
    return bool(words) and (words[0] in Q_START or words[-1] in Q_END_TR)


_NUM = r"\d[\d.,]*"
STAT_RE = re.compile(
    rf"{_NUM}\s?%|%\s?{_NUM}"  # percentages
    rf"|[$€£₺]\s?{_NUM}|{_NUM}\s?(?:usd|eur|gbp|tl|try|dollars?|euros?|lira)\b"  # money
    rf"|\b(?:19|20)\d{{2}}\b"  # years
    rf"|{_NUM}\s?(?:km|kg|mg|cm|mm|ml|kwh|kw|gb|mb|tb|ms|mins?|minutes?|hours?|days?|weeks?|months?|years?|"
    rf"million|billion|percent|saat|gün|dakika|yıl|milyon|milyar)\b",
    re.I,
)
QUOTE_RE = re.compile(r"[“\"]([^“”\"]{20,400})[”\"]\s*[—–\-]{1,2}\s*\w")
DATE_TEXT = re.compile(r"(?i)last updated|updated on|son güncelleme|güncellenme tarihi|güncelleme tarihi")


def _words(text):
    return len(text.split())


def _host(url):
    """Lower-case host without 'www.', in readable form ('bücher.de' and 'xn--bcher-kva.de' are the same host)."""
    try:
        h = display_host((urlsplit(url).hostname or "").lower())
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


def _is_social(h):
    return any(h == d or h.endswith("." + d) for d in SOCIAL)


def analyze_page(url: str, html: str, truncated: bool = False) -> dict:
    """Measure one page from its raw HTML. Pure function; returns the raw measurements, the check
    results (id -> bool), the 0-100 score and the failing checks, heaviest first.

    - words: words of main content (inside <main>/<article>, else the body minus nav/header/footer/sidebar/cookie text).
    - opening paragraph: first real <p> (4+ words, not cookie text) in main content; answer_first passes at 20-80 words.
    - question_headings: h2/h3 phrased as a question (see is_question_heading).
    - stats_per_1000: numbers with %, currency, units or years per 1000 words (passes at 3+ and 5+ per 1000).
    - quotes: blockquote/q elements plus quoted sentences followed by an attribution dash.
    - outbound: unique links in the content to other sites, social networks excluded.
    - lists/tables: ul/ol and table elements in content.
    - jsonld_types: @type values in JSON-LD; schema_type passes for FAQPage/Article/BlogPosting/HowTo/Product/Service.
    - author: JSON-LD author, rel=author, itemprop=author, meta author, or a byline/author class.
    - date: dateModified/datePublished, article:modified_time, <time datetime>, or 'last updated' text.
    - heading structure: exactly one h1 and at least one h2.
    - thin: under 150 words.
    - truncated: the page was cut off at the read limit (the caller normally does not score such a page).
    """
    d = _Doc()
    try:
        d.feed(html)
        d.close()
    except Exception:  # noqa: BLE001 - broken markup must not stop the audit
        pass
    has_main = any(m and not b for _, m, b in d.chunks)
    body = [t for t, m, b in d.chunks if not b and (m or not has_main)]
    text = " ".join(" ".join(body).split())
    words = _words(text)

    paras = [(t, m, b) for t, m, b in d.paras if not b and _words(t) >= 4 and not COOKIE_TEXT.search(t)]
    pool = [t for t, m, b in paras if m] if has_main and any(m for _, m, _ in paras) else [t for t, _, _ in paras]
    opening = pool[0] if pool else ""
    ow = _words(opening)

    heads = [(lv, t) for lv, t, m, b in d.heads if not b and (m or not has_main)]
    h1 = sum(1 for lv, _ in heads if lv == 1)
    h2 = sum(1 for lv, _ in heads if lv == 2)
    qh = [t for lv, t in heads if lv in (2, 3) and is_question_heading(t)]

    stats = len(STAT_RE.findall(text))
    per1000 = round(stats * 1000 / words, 1) if words else 0.0
    quotes = d.quote_tags + len(QUOTE_RE.findall(text))

    site = _host(url)
    out, seen = [], set()
    for href, boiler, _rel in d.links:
        if boiler or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        full = urljoin(url, href).split("#")[0]
        if urlsplit(full).scheme not in ("http", "https"):
            continue
        h = _host(full)
        if h and h != site and not _is_social(h) and full not in seen:
            seen.add(full)
            out.append(full)

    blocks, types = jsonld(html)
    ld = " ".join(blocks)
    author = (
        bool(re.search(r'"author"\s*:', ld))
        or any("author" in rel for _, _, rel in d.links)
        or d.byline
        or bool(meta(html, "author"))
        or bool(re.search(r'<link[^>]+rel=["\']author["\']', html, re.I))
    )
    dated = (
        bool(re.search(r'"(?:dateModified|datePublished)"\s*:', ld))
        or d.time_tag
        or any(meta(html, m) for m in ("article:modified_time", "article:published_time", "og:updated_time"))
        or bool(DATE_TEXT.search(text))
    )

    checks = {
        "answer_first": ANSWER_MIN <= ow <= ANSWER_MAX,
        "statistics": stats >= 3 and per1000 >= 5,
        "outbound_citations": len(out) >= 1,
        "schema_type": bool(types & CONTENT_SCHEMA),
        "date_signal": dated,
        "question_headings": len(qh) >= 1,
        "quotations": quotes >= 1,
        "depth": words >= DEEP_WORDS,
        "author_signal": author,
        "heading_structure": h1 == 1 and h2 >= 1,
        "lists_tables": d.lists + d.tables >= 1,
    }
    score = sum(w for k, w in WEIGHTS.items() if checks[k])
    failing = sorted((k for k, ok in checks.items() if not ok), key=lambda k: -WEIGHTS[k])
    return {
        "url": url,
        "truncated": truncated,
        "words": words,
        "thin": words < THIN_WORDS,
        "opening_paragraph": opening[:300],
        "opening_words": ow,
        "answer_first": checks["answer_first"],
        "question_headings": len(qh),
        "stat_count": stats,
        "stats_per_1000": per1000,
        "quotes": quotes,
        "outbound": len(out),
        "outbound_links": out[:20],
        "lists": d.lists,
        "tables": d.tables,
        "jsonld_types": sorted(types),
        "has_faq_schema": "FAQPage" in types,
        "schema_found": [t for t in TRACKED_SCHEMA if t in types],
        "author": author,
        "date": dated,
        "h1": h1,
        "h2": h2,
        "checks": checks,
        "score": score,
        "failing": failing,
    }


# ---------- URL discovery ----------


def _canon(url: str):
    """Comparable, fragment-free form; None for anything that is not an http(s) page URL."""
    try:
        p = urlsplit(url.strip())
        host = (p.hostname or "").lower()
    except ValueError:
        return None
    if p.scheme.lower() not in ("http", "https") or not host:
        return None
    path = p.path or "/"
    if path.lower().endswith(SKIP_EXT):
        return None
    if path != "/":
        path = path.rstrip("/") or "/"
    return f"{p.scheme.lower()}://{p.netloc.lower()}{path}" + (f"?{p.query}" if p.query else "")


def _loc_urls(xml: str):
    out = []
    for m in re.findall(r"<loc>\s*(.*?)\s*</loc>", xml, re.I | re.S):
        m = re.sub(r"^<!\[CDATA\[|\]\]>$", "", m.strip())
        out.append(htmllib.unescape(m).strip())
    return out


def _decode(body: bytes, ctype: str = "") -> str:
    m = re.search(r"charset=([\w-]+)", ctype or "", re.I)
    for enc in ([m.group(1)] if m else []) + ["utf-8"]:
        try:
            return body.decode(enc, "replace")
        except LookupError:
            continue
    return body.decode("utf-8", "replace")


def _sitemap_text(fetcher, url):
    """Sitemap body as text, '' on failure. Handles .gz files (by magic bytes) with a size cap."""
    st, _, body, ctype = fetcher(url)
    if st != 200 or not body:
        return ""
    if body[:2] == b"\x1f\x8b":
        try:
            body = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(body, SITEMAP_INFLATED)
        except zlib.error:
            return ""
    return _decode(body, ctype)


def sitemap_urls(origin: str, fetcher, robots_text: str | None = None):
    """URLs listed in the site's sitemap(s): robots.txt 'Sitemap:' lines, else /sitemap.xml.
    A sitemap index is followed one level deep (at most MAX_CHILD_SITEMAPS children)."""
    if robots_text is None:
        st, _, body, ctype = fetcher(origin + "/robots.txt")
        robots_text = _decode(body, ctype) if st == 200 and not looks_like_html(_decode(body[:400], ctype)) else ""
    found = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots_text)
    tops = list(dict.fromkeys(found)) or [origin + "/sitemap.xml"]
    urls, budget = [], MAX_CHILD_SITEMAPS
    for top in tops[:MAX_CHILD_SITEMAPS]:
        xml = _sitemap_text(fetcher, top)
        if re.search(r"<sitemapindex", xml, re.I):
            for child in _loc_urls(xml)[:budget]:
                urls += _loc_urls(_sitemap_text(fetcher, child))
            budget = max(0, budget - len(_loc_urls(xml)[:budget]))
        else:
            urls += _loc_urls(xml)
        if len(urls) >= MAX_URLS:
            break
    return urls[:MAX_URLS]


def _section(url: str) -> str:
    segs = [s for s in urlsplit(url).path.split("/") if s]
    if len(segs) > 1 and re.fullmatch(r"[a-z]{2}(-[a-z]{2})?", segs[0].lower()):
        return "/".join(segs[:2]).lower()  # /en/blog and /tr/blog are different sections
    return segs[0].lower() if len(segs) > 1 else ("" if not segs else "~" + segs[0].lower())


def pick_urls(candidates, homepage: str, limit: int, first: str | None = None):
    """First `limit` same-host URLs, spread across site sections
    (round-robin over the first path segment) so ten /blog/ posts don't crowd out /services.
    The homepage comes first, except that a page URL the user gave (`first`) always comes before it."""
    host = _host(homepage)

    def key(u):
        p = urlsplit(u)
        return (_host(u), p.path.rstrip("/") or "/", p.query)  # http/https and www/non-www are the same page

    seen = {key(homepage)}
    groups: collections.OrderedDict[str, list[str]] = collections.OrderedDict()
    for u in candidates:
        c = _canon(u)
        if not c or key(c) in seen or _host(c) != host:
            continue
        seen.add(key(c))
        groups.setdefault(_section(c), []).append(c)
    out = []
    fc = _canon(first) if first else None
    if fc and key(fc) not in seen and _host(fc) == host:
        seen.add(key(fc))
        out.append(fc)
        for k in list(groups):  # it may also be in the candidate list
            groups[k] = [u for u in groups[k] if key(u) != key(fc)]
            if not groups[k]:
                del groups[k]
    out.append(homepage)
    while groups and len(out) < limit:
        for k in list(groups):
            out.append(groups[k].pop(0))
            if not groups[k]:
                del groups[k]
            if len(out) >= limit:
                break
    return out[:limit]


def homepage_links(html: str, base: str):
    d = _Doc()
    try:
        d.feed(html)
    except Exception:  # noqa: BLE001
        pass
    return [urljoin(base, h) for h, _, _ in d.links if not h.startswith(("#", "mailto:", "tel:", "javascript:"))]


def discover(target: str, limit: int, fetcher=fetch_raw):
    """-> (homepage_url, [urls to audit], note). Raises ValueError for input with no host."""
    host, origin, page = normalize(target)
    if not host:
        raise ValueError(f"not a domain or URL: {target!r}")
    ext = next((e for e in SKIP_EXT if urlsplit(page).path.lower().endswith(e)), None)
    if ext:
        raise ValueError(
            f"{target} is not an HTML page ({ext} file), so there is nothing to audit there. "
            "Give a page URL, or just the domain to audit the whole site."
        )
    st, final, body, ctype = fetcher(origin + "/")
    home_html = _decode(body, ctype) if st == 200 else ""
    if final and st == 200:
        parts = urlsplit(final)
        origin = f"{parts.scheme}://{parts.netloc}".lower()
    homepage = origin + "/"
    pp = urlsplit(page)
    seeds = [origin + pp.path + (f"?{pp.query}" if pp.query else "")] if pp.path not in ("", "/") else []
    cands = sitemap_urls(origin, fetcher)
    note = "sitemap"
    if not [u for u in cands if _host(u) == _host(homepage)]:
        cands = homepage_links(home_html, homepage)
        note = "homepage links (no usable sitemap)"
    return homepage, pick_urls(cands, homepage, limit, first=seeds[0] if seeds else None), note


# ---------- the audit ----------


def audit_one(url: str, fetcher) -> dict:
    st, final, body, ctype = fetcher(url)
    if not isinstance(st, int):
        return {"url": url, "skipped": f"fetch failed ({st})"}
    if st != 200:
        return {"url": url, "skipped": f"HTTP {st}"}
    text = _decode(body, ctype)
    if (ctype and "html" not in ctype.lower()) or (not ctype and not looks_like_html(text)):
        return {"url": url, "skipped": f"not HTML ({ctype or 'unknown type'})"}
    if len(body) >= scanner.MAX_BYTES:
        # Cut off mid-document: the checks would run on part of the page and wrongly fail. Say so, do not score.
        return {
            "url": url,
            "truncated": True,
            "skipped": f"larger than {scanner.MAX_BYTES // 1_000_000} MB, read only the first part; not scored",
        }
    return analyze_page(final or url, text)


def summarize_pages(pages):
    n = len(pages)

    def share(f):
        return round(100 * sum(1 for p in pages if f(p)) / n) if n else 0

    return {
        "pages": n,
        "average_score": round(sum(p["score"] for p in pages) / n, 1) if n else 0,
        "answer_first_pct": share(lambda p: p["answer_first"]),
        "dates_pct": share(lambda p: p["date"]),
        "stats_pct": share(lambda p: p["checks"]["statistics"]),
        "outbound_citations_pct": share(lambda p: p["checks"]["outbound_citations"]),
        "faq_schema_pct": share(lambda p: p["has_faq_schema"]),
        "thin_pages": sum(1 for p in pages if p["thin"]),
    }


def fix_list(pages):
    """Plain-language fixes, biggest payoff first: weight x number of pages failing the check."""
    out: list[dict] = []
    for check, w in WEIGHTS.items():
        bad = [p for p in pages if not p["checks"][check]]
        if bad:
            out.append(
                {"check": check, "points": w * len(bad), "pages": [p["url"] for p in bad], "advice": CHECK_TEXT[check]}
            )
    thin = [p["url"] for p in pages if p["thin"]]
    if thin:
        out.append(
            {
                "check": "thin",
                "points": 6 * len(thin),
                "pages": thin,
                "advice": f"These pages have under {THIN_WORDS} words. Expand them with real answers, "
                "or merge them into a stronger page.",
            }
        )
    out.sort(key=lambda f: -f["points"])
    return out


def audit(target: str, limit: int = 10, workers: int = 4, fetcher=fetch_raw) -> dict:
    cache = {}

    def once(url):  # the homepage is read for discovery and again for the audit: fetch it once
        if url not in cache:
            cache[url] = fetcher(url)
        return cache[url]

    homepage, urls, how = discover(target, limit, once)
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(urls)))) as ex:
        results = list(ex.map(lambda u: audit_one(u, once), urls))
    pages = [r for r in results if "skipped" not in r]
    return {
        "site": _host(homepage),
        "homepage": homepage,
        "discovery": how,
        "limit": limit,
        "summary": summarize_pages(pages),
        "pages": pages,
        "skipped": [r for r in results if "skipped" in r],
        "fixes": fix_list(pages),
    }


# ---------- output ----------


def _n_pages(n):
    return f"{n} page" if n == 1 else f"{n} pages"


def _top_fail(p, n=2):
    return ", ".join(CHECK_LABEL[k] for k in p["failing"][:n]) or "none"


def _names(urls, n=3):
    shown = ", ".join(readable_url(u) for u in urls[:n])
    return shown + (f" and {len(urls) - n} more" if len(urls) > n else "")


def _summary_lines(s):
    return [
        f"Average score {s['average_score']}/100 across {_n_pages(s['pages'])}",
        f"Answer-first opening: {s['answer_first_pct']}% of pages",
        f"Visible or machine-readable date: {s['dates_pct']}%",
        f"Statistics: {s['stats_pct']}%",
        f"Outbound citations: {s['outbound_citations_pct']}%",
        f"FAQ schema: {s['faq_schema_pct']}%",
    ]


def render_table(r):
    r = clean_tree(r, cap=False)  # page text and URLs are untrusted: no escapes or control characters
    L = [f"Citability audit: {r['site']} ({_n_pages(r['summary']['pages'])} read, found via {r['discovery']})", ""]
    if not r["pages"]:
        L.append("No readable HTML pages.")
    for p in sorted(r["pages"], key=lambda p: p["score"]):
        L.append(f"{p['score']:>3}/100  {readable_url(p['url'])}")
        L.append(f"         words {p['words']}{' (THIN)' if p['thin'] else ''}; weakest: {_top_fail(p)}")
    if r["skipped"]:
        L += ["", "Skipped: " + "; ".join(f"{readable_url(x['url'])} ({x['skipped']})" for x in r["skipped"])]
    if any(x.get("truncated") for x in r["skipped"]):
        L += [
            "",
            "A page marked truncated was cut off at the read limit. Scoring it would punish checks "
            "that could not be evaluated, so it has no score.",
        ]
    if r["pages"]:
        L += ["", "Site summary"] + ["  " + x for x in _summary_lines(r["summary"])]
        L += ["", "Fix list, most impactful first"]
        for i, f in enumerate(r["fixes"], 1):
            L.append(f"  {i}. {f['advice']}")
            L.append(f"     Pages: {_names(f['pages'])}")
    return strip_lines("\n".join(L))


def render_md(r):
    r = clean_tree(r, cap=False)
    s = r["summary"]
    L = [
        f"# Content citability audit: {r['site']}",
        "",
        f"We read {_n_pages(s['pages'])} of {readable_url(r['homepage'])} (found via {r['discovery']}) and checked how easy each is "
        "for an AI answer engine to quote.",
        "",
    ]
    if not r["pages"]:
        L.append("No readable HTML pages were found.")
        if r["skipped"]:
            L += [
                "",
                "Not scored: " + "; ".join(f"{readable_url(x['url'])} ({x['skipped']})" for x in r["skipped"]) + ".",
            ]
        if any(x.get("truncated") for x in r["skipped"]):
            L += ["", "Pages marked truncated were cut off at the read limit, so they have no score."]
        return strip_lines("\n".join(L))
    L += ["## Summary", ""] + [f"- {x}" for x in _summary_lines(s)]
    if s["thin_pages"]:
        L.append(f"- Thin pages (under {THIN_WORDS} words): {s['thin_pages']}")
    L += ["", "## Pages", "", "| Page | Score | Words | Weakest points |", "|---|---|---|---|"]
    for p in sorted(r["pages"], key=lambda p: p["score"]):
        L.append(
            f"| {readable_url(p['url'])} | {p['score']}/100 | {p['words']}{' (thin)' if p['thin'] else ''} | {_top_fail(p)} |"
        )
    L += ["", "## What to fix, most impactful first", ""]
    for i, f in enumerate(r["fixes"], 1):
        L.append(f"{i}. {f['advice']} Pages: {_names(f['pages'])}.")
    if r["skipped"]:
        L += ["", "Not scored: " + "; ".join(f"{readable_url(x['url'])} ({x['skipped']})" for x in r["skipped"]) + "."]
    if any(x.get("truncated") for x in r["skipped"]):
        L += [
            "",
            "Pages marked truncated were cut off at the read limit. Scoring them would punish checks "
            "that could not be evaluated, so they have no score.",
        ]
    L += [
        "",
        "## How to read this",
        "",
        "The score is a checklist of habits that make a page easy to quote: a direct opening answer, figures, "
        "sources, quotations, dates, authorship and clear structure. The weights are heuristics and the evidence is "
        'mixed: a lab study (Aggarwal et al., "GEO: Generative Engine Optimization", KDD 2024, arXiv:2311.09735) '
        "found quotations, statistics and cited sources raised visibility, while a 2026 field study of 440 real AI "
        "answers (Cognova) found statistics neutral and quotations slightly negative, with freshness and "
        "question-style headings helping. A high score means a page is easy to quote, not that it will be quoted. "
        "Measure the effect of any change with the visibility command, before and after. "
        "Measured from the raw HTML only, so content added by JavaScript is not counted.",
    ]
    return strip_lines("\n".join(L))


def _limit_type(v):
    import argparse

    n = int(v)
    if not 1 <= n <= 50:
        raise argparse.ArgumentTypeError("must be between 1 and 50")
    return n


def build_parser():
    import argparse

    from .textio import positive_int, score_threshold

    ap = argparse.ArgumentParser(
        prog="mentionscope pages",
        description="Audit how citable a site's pages are for AI answer engines (answer-first openings, "
        "statistics, sources, quotations, dates, authors, schema).",
    )
    ap.add_argument("target", help="domain or URL, e.g. acme.com")
    ap.add_argument("--limit", type=_limit_type, default=10, help="pages to audit, 1-50 (default 10)")
    ap.add_argument(
        "--format",
        choices=["table", "json", "md"],
        default="table",
        help="output format; json has every raw measurement, md is a report you can send as is",
    )
    ap.add_argument("--workers", type=positive_int, default=4, help="parallel fetches (default 4; be polite)")
    ap.add_argument(
        "--fail-under",
        type=score_threshold,
        metavar="N",
        help="exit 1 when any scored page is below N (0-100). Default: no threshold. Output is still printed in full",
    )
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        r = audit(a.target, a.limit, a.workers)
    except ValueError as e:
        print(f"mentionscope: {e}", file=sys.stderr)
        return 2
    print(
        json.dumps(clean_tree(r, cap=False), indent=2, ensure_ascii=False)
        if a.format == "json"
        else render_md(r)
        if a.format == "md"
        else render_table(r)
    )
    code = 0 if r["pages"] else 1
    # --fail-under: any scored page below the threshold fails the run
    if a.fail_under is not None:
        low = [p for p in r["pages"] if p["score"] < a.fail_under]
        for p in sorted(low, key=lambda p: p["score"]):
            print(
                f"mentionscope: {clean(readable_url(p['url']), None)} scored {p['score']}/100, below --fail-under {a.fail_under}",
                file=sys.stderr,
            )
        code = 1 if low else code
    return code


if __name__ == "__main__":
    sys.exit(main())
