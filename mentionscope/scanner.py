"""GEO readiness checks. Standard library only.

Each check inspects already-fetched content and returns a Finding. `analyze`
is pure (no network), so every check is unit-testable offline. `scan` does the
three HTTP requests (homepage, /llms.txt, /robots.txt) and calls `analyze`.
"""

from __future__ import annotations

import re
import ssl
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from urllib.parse import quote, urlsplit

from . import __version__, netguard
from .safety import strip_controls

UA = f"mentionscope/{__version__} (+https://github.com/Esspry-LLC/mentionscope)"
TIMEOUT = 15
MAX_BYTES = 5_000_000  # larger documents are cut off; `pages` then marks the page truncated

# One list for everything: `scan` checks these and `fix` writes an Allow rule for each.
AI_BOTS = [
    "GPTBot",
    "OAI-SearchBot",
    "ChatGPT-User",
    "PerplexityBot",
    "ClaudeBot",
    "Claude-Web",
    "Google-Extended",
    "CCBot",
    "anthropic-ai",
    "Applebot-Extended",
    "Bytespider",
]
# Classic search crawlers: Google AI Overviews come from Googlebot's index, and
# ChatGPT search leans on Bing's, so blocking these hides a site from AI answers too.
SEARCH_BOTS = ["Googlebot", "Bingbot"]
GENERIC_SCHEMA = {"WebSite", "Organization", "WebPage", "BreadcrumbList", "SearchAction", "ImageObject", "ListItem"}
# Organization, Person, and the common LocalBusiness / Organization subtypes
ENTITY_SCHEMA = {
    "Organization",
    "Corporation",
    "Person",
    "LocalBusiness",
    "ProfessionalService",
    "NGO",
    "EducationalOrganization",
    "MedicalOrganization",
    "Plumber",
    "Electrician",
    "HVACBusiness",
    "RoofingContractor",
    "GeneralContractor",
    "HomeAndConstructionBusiness",
    "MovingCompany",
    "Dentist",
    "Physician",
    "MedicalClinic",
    "VeterinaryCare",
    "Restaurant",
    "Hotel",
    "LodgingBusiness",
    "LegalService",
    "Attorney",
    "AccountingService",
    "FinancialService",
    "InsuranceAgency",
    "RealEstateAgent",
    "AutoRepair",
    "AutoDealer",
    "Store",
    "HealthAndBeautyBusiness",
    "TravelAgency",
    "EmploymentAgency",
    "Manufacturer",
}
ANSWER_SCHEMA = {"FAQPage", "HowTo", "Article", "BlogPosting", "NewsArticle", "Product", "Service", "QAPage"}

WALL_CODES = {401, 403, 429, 503}
JS_APP = re.compile(r'<div[^>]+id=["\'](?:root|app|__next|__nuxt|svelte)["\']|data-reactroot|ng-version=', re.I)

_ctx = ssl.create_default_context()


@dataclass
class Finding:
    id: str
    weight: int  # points added to the gap score when failed
    passed: bool
    detail: str = ""

    @property
    def points(self) -> int:
        return 0 if self.passed else self.weight


@dataclass
class Report:
    domain: str
    url: str
    http: object = ""
    findings: list = field(default_factory=list)
    unreachable: bool = False
    truncated: bool = False  # the homepage was larger than MAX_BYTES; on-page checks were not scored

    @property
    def score(self) -> int:
        """Gap score 0-100. Higher = more gaps. Readiness = 100 - score."""
        if self.unreachable:
            return 100
        return min(100, sum(f.points for f in self.findings))

    @property
    def readiness(self) -> int:
        return 100 - self.score

    def to_dict(self) -> dict:
        d = asdict(self)
        d["score"] = self.score
        d["readiness"] = self.readiness
        return d


# ---------- fetching ----------


def ascii_host(host: str) -> str:
    """Punycode form of a host name ('bücher.de' -> 'xn--bcher-kva.de'). Left alone if it cannot be converted."""
    try:
        host.encode("ascii")
        return host
    except UnicodeEncodeError:
        pass
    try:
        return host.encode("idna").decode("ascii")
    except UnicodeError:
        return host


def display_host(host: str) -> str:
    """Readable form of a host name ('xn--bcher-kva.de' -> 'bücher.de')."""
    if "xn--" not in host.lower():
        return host
    try:
        shown = host.encode("ascii").decode("idna")
    except (UnicodeError, ValueError):
        return host
    return shown if strip_controls(shown) == shown else host  # a name with hidden characters stays in punycode


def ascii_url(url: str) -> str:
    """The URL as it goes on the wire: punycode host, percent-encoded path and query, no fragment.

    Safe to call on a URL that is already encoded. Anything that cannot be split is returned unchanged.
    """
    try:
        p = urlsplit(url)
        host, port = p.hostname, p.port
    except ValueError:
        return url
    if not host or p.scheme.lower() not in ("http", "https"):
        return url
    netloc = _bracket(ascii_host(host)) + (f":{port}" if port else "")
    return (
        f"{p.scheme.lower()}://{netloc}"
        + quote(p.path or "/", safe="/%:@!$&'()*+,;=-._~")
        + (("?" + quote(p.query, safe="=&%+/?:@!$'()*,;-._~")) if p.query else "")
    )


def _bracket(host: str) -> str:
    """An IPv6 address needs its brackets back when it goes into a URL: urlsplit().hostname drops them."""
    return f"[{host}]" if ":" in host else host


_PCT_RUN = re.compile(r"(?:%[0-9A-Fa-f]{2})+")


def readable_url(url: str) -> str:
    """The URL for people: readable host and non-ASCII letters instead of punycode and %XX.
    Requests and JSON keep the encoded form; this is only for text a person reads. Hidden characters, spaces and
    ASCII signs such as | or < stay encoded, so decoding cannot bring back what clean() would have removed."""
    try:
        p = urlsplit(url)
        host = _bracket(display_host(p.hostname or ""))
        port = f":{p.port}" if p.port else ""
    except ValueError:
        return url
    if not host or not p.scheme:
        return url

    def one(m):
        try:
            t = bytes.fromhex(m.group(0).replace("%", "")).decode("utf-8")
        except ValueError:
            return m.group(0)
        if t.isascii():
            return m.group(0)
        whole = strip_controls(t) == t  # judged as a whole first: a Persian joiner is fine between its letters
        return "".join(
            c if not c.isascii() and not c.isspace() and (whole or strip_controls(c) == c) else quote(c, safe="")
            for c in t
        )

    return (
        f"{p.scheme}://{host}{port}" + _PCT_RUN.sub(one, p.path) + ("?" + _PCT_RUN.sub(one, p.query) if p.query else "")
    )


class Text(str):
    """Decoded page text that remembers whether the read was cut off at MAX_BYTES."""

    truncated = False


def normalize(target: str):
    """'Acme.com/about?x=1' -> ('acme.com', 'https://acme.com', 'https://acme.com/about?x=1').

    llms.txt and robots.txt always live at the origin, whatever page was given.
    Returns (None, None, None) for input that has no host.
    The first value is the readable name ('bücher.de'); origin and page are ready to request
    (punycode host, percent-encoded path and query).
    """
    t = (target or "").strip()
    if not t:
        return None, None, None
    if not re.match(r"(?i)^https?://", t):
        t = "https://" + t
    try:
        p = urlsplit(t)
        host = (p.hostname or "").lower()
        port = p.port
    except ValueError:
        return None, None, None
    if not host or ":" in host or "." not in host and host != "localhost":
        return None, None, None
    netloc = display_host(host) + (f":{port}" if port else "")
    page = ascii_url(
        f"{p.scheme.lower()}://{host}"
        + (f":{port}" if port else "")
        + (p.path or "/")
        + (f"?{p.query}" if p.query else "")
    )
    origin = f"{p.scheme.lower()}://{ascii_host(host)}" + (f":{port}" if port else "")
    return netloc, origin, page


def origin_of(url: str) -> str:
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc}".lower()


def _open(req, guard):
    """urlopen, or (with a guard) the same but the guard sees the address first and again at every redirect."""
    if guard is None:
        try:
            return urllib.request.urlopen(req, timeout=TIMEOUT, context=_ctx)
        except urllib.error.HTTPError as e:
            if e.code != 308 or sys.version_info >= (3, 11):
                raise
            e.close()  # Python 3.10 does not follow 308: ask again with an opener that does
            return netguard.opener(None, _ctx).open(req, timeout=TIMEOUT)
    guard(req.full_url)
    return netguard.opener(guard, _ctx).open(req, timeout=TIMEOUT)


def fetch(url: str, guard=None):
    """(status, final_url, text). status is int, or 'ERR:<Type>' on failure.

    guard, if given, is called with every URL before it is fetched (redirects included) and may raise to refuse it.
    """
    req = urllib.request.Request(ascii_url(url), headers={"User-Agent": UA, "Accept": "text/html,*/*"})
    try:
        with _open(req, guard) as r:
            raw = r.read(MAX_BYTES)
            enc = r.headers.get_content_charset() or "utf-8"
            text = Text(raw.decode(enc, "replace"))
            text.truncated = len(raw) >= MAX_BYTES
            return r.status, r.geturl(), text
    except urllib.error.HTTPError as e:
        with e:
            return e.code, url, ""
    except Exception as e:  # noqa: BLE001 - one bad host must never crash a batch
        return f"ERR:{type(e).__name__}", None, ""


def fetch_raw(url: str, max_bytes: int | None = None, guard=None):
    """(status, final_url, body_bytes, content_type): like fetch() but undecoded, for sitemaps and pages.

    Reads at most max_bytes (default MAX_BYTES); a body of exactly that length was cut off.
    status is int, or 'ERR:<Type>' on failure.
    """
    max_bytes = max_bytes or MAX_BYTES
    req = urllib.request.Request(ascii_url(url), headers={"User-Agent": UA, "Accept": "text/html,application/xml,*/*"})
    try:
        with _open(req, guard) as r:
            return r.status, r.geturl(), r.read(max_bytes), r.headers.get("Content-Type", "") or ""
    except urllib.error.HTTPError as e:
        with e:
            return e.code, url, b"", ""
    except Exception as e:  # noqa: BLE001
        return f"ERR:{type(e).__name__}", None, b"", ""


# ---------- html helpers ----------


def jsonld(html: str):
    blocks = re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.I | re.S)
    types = set()
    for b in blocks:
        types.update(re.findall(r'"@type"\s*:\s*"([^"]+)"', b))
        for arr in re.findall(r'"@type"\s*:\s*\[([^\]]+)\]', b):
            types.update(re.findall(r'"([^"]+)"', arr))
    return blocks, types


def tag_text(html: str, tag: str) -> str:
    m = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", html, re.I | re.S)
    if not m:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m.group(1))).strip()


def meta(html: str, name: str) -> str:
    for pat in (
        rf'<meta[^>]+(?:name|property)=["\']{re.escape(name)}["\'][^>]+content=["\']([^"\']*)',
        rf'<meta[^>]+content=["\']([^"\']*)["\'][^>]+(?:name|property)=["\']{re.escape(name)}["\']',
    ):
        m = re.search(pat, html, re.I)
        if m:
            return m.group(1).strip()
    return ""


def visible_text_len(html: str) -> int:
    t = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", html, flags=re.I | re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    return len(re.sub(r"\s+", " ", t).strip())


def looks_like_html(text: str) -> bool:
    head = (text or "")[:400].lower()
    return "<html" in head or "<!doctype" in head or "<head" in head


def parse_robots(text: str):
    """Groups per RFC 9309: consecutive User-agent lines share the rules that follow."""
    groups: list[dict] = []
    cur: dict | None = None
    in_agents = False
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, val = (x.strip() for x in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if cur is None or not in_agents:
                cur = {"agents": [], "rules": []}
                groups.append(cur)
            cur["agents"].append(val.lower())
            in_agents = True
        elif key in ("allow", "disallow"):
            if cur is not None:
                cur["rules"].append((key, val))
            in_agents = False
        elif key != "sitemap":
            in_agents = False
    return groups


def _rule_matches(pattern: str, path: str) -> bool:
    rx = re.escape(pattern).replace(r"\*", ".*")
    if rx.endswith(r"\$"):
        rx = rx[:-2] + "$"
    return re.match(rx, path) is not None


def path_allowed(groups, bot: str, path: str = "/"):
    """(allowed, via) for one crawler. via is the user-agent the rules came from, or None."""
    b = bot.lower()
    mine = [g for g in groups if any(a.split("/")[0] == b for a in g["agents"])]
    via: str | None = bot
    if not mine:
        mine = [g for g in groups if "*" in g["agents"]]
        via = "*" if mine else None
    best = None  # longest matching rule wins; Allow wins a tie
    for g in mine:
        for kind, pat in g["rules"]:
            if pat and _rule_matches(pat, path):
                key = (len(pat), kind == "allow")
                if best is None or key > best:
                    best = key
    return (True if best is None else best[1]), via


def blocked_bots(robots: str):
    """AI crawlers that robots.txt keeps off the homepage, directly or through 'User-agent: *'."""
    groups = parse_robots(robots)
    return [b for b in AI_BOTS if not path_allowed(groups, b)[0]]


# ---------- checks ----------


def analyze(
    domain: str,
    url: str,
    home_status,
    html: str,
    llms_status,
    llms_text: str,
    robots_status,
    robots: str,
    truncated: bool = False,
) -> Report:
    rep = Report(domain=domain, url=url, http=home_status, truncated=truncated)
    F = rep.findings.append
    walled = home_status in WALL_CODES
    if not walled and (not isinstance(home_status, int) or home_status >= 400):
        rep.unreachable = True
        F(Finding("reachable", 100, False, f"homepage could not be fetched ({home_status})"))
        return rep
    if walled:
        # A wall for our client says nothing certain about GPTBot & co. robots.txt still does.
        F(
            Finding(
                "homepage_readable",
                40,
                False,
                f"HTTP {home_status} for mentionscope's client, so on-page checks were skipped. "
                "Bot walls often turn AI crawlers away too; check your firewall/CDN bot settings",
            )
        )

    # llms.txt
    real = llms_status == 200 and llms_text.strip() and "<html" not in llms_text[:300].lower()
    F(Finding("llms_txt", 20, bool(real), "present" if real else f"missing or not a real map (HTTP {llms_status})"))

    # structured data (skipped for a cut-off homepage, whose JSON-LD may sit after the cut, and for a bot wall)
    if not (truncated or walled):
        blocks, types = jsonld(html)
        F(Finding("schema_present", 25, len(blocks) > 0, f"{len(blocks)} JSON-LD block(s)" if blocks else "no JSON-LD"))
        if blocks:
            F(
                Finding(
                    "schema_specific", 12, bool(types - GENERIC_SCHEMA), ", ".join(sorted(types)) or "no @type found"
                )
            )
            F(
                Finding(
                    "schema_entity",
                    8,
                    bool(types & ENTITY_SCHEMA),
                    "no Organization/LocalBusiness/Person entity" if not types & ENTITY_SCHEMA else "entity declared",
                )
            )
            F(
                Finding(
                    "schema_answerable",
                    6,
                    bool(types & ANSWER_SCHEMA),
                    "no FAQ/Article/Product/Service markup"
                    if not types & ANSWER_SCHEMA
                    else "answer-type markup found",
                )
            )
            F(
                Finding(
                    "entity_sameas",
                    5,
                    '"sameAs"' in " ".join(blocks),
                    "no sameAs links tying the entity to its profiles"
                    if '"sameAs"' not in " ".join(blocks)
                    else "sameAs present",
                )
            )

    # robots / AI crawler access
    if robots_status == 200 and robots.strip() and not looks_like_html(robots):
        groups = parse_robots(robots)
        bots = [b for b in AI_BOTS if not path_allowed(groups, b)[0]]
        via_star = [b for b in bots if path_allowed(groups, b)[1] == "*"]
        detail = "open" if not bots else "disallowed: " + ", ".join(bots)
        if via_star:
            detail += (
                " (via 'User-agent: *')" if len(via_star) == len(bots) else f" ({len(via_star)} via 'User-agent: *')"
            )
        F(Finding("ai_bots_allowed", 15, not bots, detail))
        sbots = [b for b in SEARCH_BOTS if not path_allowed(groups, b)[0]]
        F(
            Finding(
                "search_bots_allowed",
                15,
                not sbots,
                "open"
                if not sbots
                else "disallowed: "
                + ", ".join(sbots)
                + " (Google AI Overviews and ChatGPT search rely on these indexes)",
            )
        )
        F(
            Finding(
                "sitemap_declared",
                4,
                bool(re.search(r"(?im)^\s*sitemap:", robots)),
                "Sitemap line present" if re.search(r"(?im)^\s*sitemap:", robots) else "no Sitemap line in robots.txt",
            )
        )
    else:
        why = "returns an HTML page" if robots_status == 200 and looks_like_html(robots) else f"HTTP {robots_status}"
        F(Finding("robots_txt", 4, False, f"no real robots.txt ({why})"))
    if walled or truncated:
        return rep

    # on-page basics
    title = tag_text(html, "title")
    weak = title.lower() in {"home", "index", "untitled", "welcome", "homepage", "default"}
    F(Finding("title", 8, len(title) >= 4 and not weak, f"{len(title)} chars" + (" (generic)" if weak else "")))
    desc = meta(html, "description")
    F(Finding("meta_description", 6, len(desc) >= 50, f"{len(desc)} chars"))
    h1 = tag_text(html, "h1")
    F(Finding("h1", 6, bool(h1), h1[:80] or "no H1"))
    F(
        Finding(
            "canonical",
            3,
            bool(re.search(r'<link[^>]+rel=["\']canonical["\']', html, re.I)),
            "canonical link present"
            if re.search(r'<link[^>]+rel=["\']canonical["\']', html, re.I)
            else "no canonical link",
        )
    )
    F(
        Finding(
            "html_lang",
            2,
            bool(re.search(r"<html[^>]+lang=", html, re.I)),
            "lang attribute set" if re.search(r"<html[^>]+lang=", html, re.I) else "no lang attribute",
        )
    )
    F(
        Finding(
            "open_graph",
            2,
            bool(meta(html, "og:title")),
            "og:title present" if meta(html, "og:title") else "no Open Graph tags",
        )
    )

    # a visible or machine-readable "last updated" date
    dated = (
        bool(re.search(r'"dateModified"\s*:', html))
        or bool(meta(html, "article:modified_time"))
        or bool(meta(html, "og:updated_time"))
        or bool(re.search(r"<time[^>]+datetime=", html, re.I))
        or bool(re.search(r"(?i)(last updated|updated on|son güncelleme|güncellenme tarihi)", html))
    )
    F(
        Finding(
            "freshness_signal",
            2,
            dated,
            "a last-updated date is present"
            if dated
            else "no last-updated date (dateModified, <time> or a visible 'Updated' line)",
        )
    )

    # what a non-JS crawler sees
    tl = visible_text_len(html)
    if tl >= 600:
        F(Finding("server_rendered", 15, True, f"{tl} chars of text in raw HTML"))
    elif JS_APP.search(html) or len(re.findall(r"<script\b", html, re.I)) >= 4:
        F(
            Finding(
                "server_rendered",
                15,
                False,
                f"{tl} chars of text in raw HTML and an app shell; likely JS-rendered, so crawlers may see an empty page",
            )
        )
    else:
        F(Finding("content_depth", 6, False, f"only {tl} chars of text on the homepage; little for an AI to quote"))
    return rep


def scan(target: str, guard=None) -> Report:
    host, origin, page = normalize(target)
    if not host:
        rep = Report(domain=str(target).strip() or "(empty)", url="", http="invalid input", unreachable=True)
        rep.findings.append(Finding("reachable", 100, False, "not a domain or URL"))
        return rep
    status, final, html = fetch(page, guard)
    cut = bool(getattr(html, "truncated", False))
    if final:
        origin = origin_of(final)  # follow redirects such as acme.com -> www.acme.com
    if status not in WALL_CODES and (not isinstance(status, int) or status >= 400 or final is None):
        return analyze(host, page, status, "", None, "", None, "")
    ls, _, lt = fetch(origin + "/llms.txt", guard)
    rs, _, rt = fetch(origin + "/robots.txt", guard)
    return analyze(host, page, status, html, ls, lt, rs, rt, truncated=cut)


CHECKS = [
    "reachable",
    "homepage_readable",
    "llms_txt",
    "schema_present",
    "schema_specific",
    "schema_entity",
    "schema_answerable",
    "entity_sameas",
    "ai_bots_allowed",
    "sitemap_declared",
    "robots_txt",
    "search_bots_allowed",
    "freshness_signal",
    "title",
    "meta_description",
    "h1",
    "canonical",
    "html_lang",
    "open_graph",
    "server_rendered",
    "content_depth",
]
