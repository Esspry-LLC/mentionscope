"""Generate the fix files a site needs for AI search, from a facts file.

Nothing is invented: every line in the output comes from a field you filled
in. Leave a field out and the matching part is left out.

facts.json example (`mentionscope fix --example` prints a full one; only "name" and "url" are required):
{
  "name": "Acme Plumbing",
  "url": "https://acmeplumbing.com",
  "type": "Plumber",                       # any schema.org type, default Organization
  "description": "24/7 plumbing repair and installation in Greater Boston since 1998.",
  "logo": "https://acmeplumbing.com/logo.png",
  "phone": "+1-617-555-0100",
  "email": "office@acmeplumbing.com",
  "address": {"street": "1 Main St", "city": "Boston", "region": "MA", "postal": "02108", "country": "US"},
  "areas": ["Boston", "Cambridge", "Somerville"],
  "founded": "1998",
  "updated": "2026-12-24",                 # last time the facts were checked
  "same_as": ["https://www.linkedin.com/company/acme", "https://www.yelp.com/biz/acme"],
  "services": [{"name": "Emergency plumbing", "url": "https://acmeplumbing.com/emergency",
                "description": "Burst pipes, leaks and blocked drains, 24/7."}],
  "pages": [{"title": "Pricing", "url": "https://acmeplumbing.com/pricing", "note": "flat call-out fee"}],
  "faqs": [{"q": "Do you work weekends?", "a": "Yes, 24/7 including holidays."}]
}
"""

from __future__ import annotations

import json
import os
import re

from .scanner import AI_BOTS  # the same crawlers `scan` checks, so a fix and a re-scan agree


def example_facts() -> str:
    """The shipped example facts file, as text (works from an installed package too)."""
    from importlib import resources

    return resources.files("mentionscope").joinpath("data/facts.example.json").read_text(encoding="utf-8")


def _line(x) -> str:
    """One clean line: no newlines or runs of whitespace that would break markdown structure."""
    return " ".join(str(x).split())


def _is_url(u) -> bool:
    return isinstance(u, str) and re.match(r"(?i)^https?://[^\s<>\"]+$", u.strip()) is not None


def _link(text, url) -> str:
    t = _line(text).replace("[", "\\[").replace("]", "\\]")
    if _is_url(url):
        return f"[{t}]({url.strip().replace('(', '%28').replace(')', '%29')})"
    return t


def validate(f) -> dict:
    """Check the facts file shape and return a cleaned copy. Raises ValueError with a plain message."""
    if not isinstance(f, dict):
        raise ValueError("facts file must be a JSON object { ... }")
    f = dict(f)
    for k in ("name", "url"):
        if not isinstance(f.get(k), str) or not f[k].strip():
            raise ValueError(f'facts file needs "{k}" (text)')
    if not _is_url(f["url"]):
        raise ValueError('"url" must start with http:// or https://')
    if isinstance(f.get("areas"), str):
        f["areas"] = [f["areas"]]
    for k in ("areas", "same_as"):
        if k in f and (not isinstance(f[k], list) or not all(isinstance(x, str) for x in f[k])):
            raise ValueError(f'"{k}" must be a list of text values')
    if "same_as" in f:
        bad = [u for u in f["same_as"] if not _is_url(u)]
        if bad:
            raise ValueError(f'"same_as" entries must be full URLs: {bad[0]}')
    if "address" in f and not isinstance(f["address"], dict):
        raise ValueError('"address" must be an object like {"city": "Boston", "country": "US"}')
    for k, need in (("services", ("name",)), ("pages", ("title", "url")), ("faqs", ("q", "a"))):
        if k in f:
            if not isinstance(f[k], list):
                raise ValueError(f'"{k}" must be a list')
            for n, item in enumerate(f[k], 1):
                if not isinstance(item, dict) or any(not str(item.get(x, "")).strip() for x in need):
                    raise ValueError(f"{k} item {n} needs: " + ", ".join(need))
    return f


def llms_txt(f) -> str:
    f = validate(f)
    L = [f"# {_line(f['name'])}", ""]
    if f.get("description"):
        L += [f"> {_line(f['description'])}", ""]
    facts = []
    if f.get("areas"):
        facts.append("Serves: " + ", ".join(_line(x) for x in f["areas"]))
    if f.get("founded"):
        facts.append("Founded: " + _line(f["founded"]))
    if f.get("phone"):
        facts.append("Phone: " + _line(f["phone"]))
    if f.get("email"):
        facts.append("Email: " + _line(f["email"]))
    a = f.get("address") or {}
    if a:
        facts.append(
            "Address: " + ", ".join(_line(a[k]) for k in ("street", "city", "region", "postal", "country") if a.get(k))
        )
    if facts:
        L += [f"- {x}" for x in facts] + [""]
    if f.get("services"):
        L += ["## Services", ""]
        for s in f["services"]:
            L.append(
                "- " + _link(s["name"], s.get("url")) + (f": {_line(s['description'])}" if s.get("description") else "")
            )
        L.append("")
    if f.get("pages"):
        L += ["## Key pages", ""]
        for p in f["pages"]:
            L.append("- " + _link(p["title"], p["url"]) + (f": {_line(p['note'])}" if p.get("note") else ""))
        L.append("")
    if f.get("faqs"):
        L += ["## Common questions", ""]
        for q in f["faqs"]:
            L += [f"### {_line(q['q'])}", "", str(q["a"]).strip(), ""]
    if f.get("same_as"):
        L += ["## Elsewhere", ""] + [f"- {u}" for u in f["same_as"]] + [""]
    return "\n".join(L).rstrip() + "\n"


def schema(f) -> list:
    """JSON-LD graph: the business entity, its services, and an FAQPage if FAQs are given."""
    f = validate(f)
    url = f["url"].strip().rstrip("/")
    typ = f.get("type") or "Organization"
    org = {"@type": typ, "@id": url + "/#org", "name": f["name"], "url": url}
    for src, dst in (
        ("description", "description"),
        ("logo", "logo"),
        ("phone", "telephone"),
        ("email", "email"),
        ("founded", "foundingDate"),
    ):
        if f.get(src):
            org[dst] = str(f[src])
    if f.get("same_as"):
        org["sameAs"] = list(f["same_as"])
    a = f.get("address") or {}
    if a:
        pa = {"@type": "PostalAddress"}
        for src, dst in (
            ("street", "streetAddress"),
            ("city", "addressLocality"),
            ("region", "addressRegion"),
            ("postal", "postalCode"),
            ("country", "addressCountry"),
        ):
            if a.get(src):
                pa[dst] = str(a[src])
        org["address"] = pa
    if f.get("areas"):
        org["areaServed"] = [{"@type": "Place", "name": x} for x in f["areas"]]
    graph = [org]
    if f.get("services"):
        offers = []
        for i, s in enumerate(f["services"]):
            svc = {
                "@type": "Service",
                "@id": f"{url}/#service-{i + 1}",
                "name": s["name"],
                "provider": {"@id": org["@id"]},
            }
            if s.get("description"):
                svc["description"] = s["description"]
            if s.get("url"):
                svc["url"] = s["url"]
            if f.get("areas"):
                svc["areaServed"] = org["areaServed"]
            graph.append(svc)
            offers.append({"@type": "Offer", "itemOffered": {"@id": svc["@id"]}})
        org["makesOffer"] = offers
    if f.get("faqs"):
        graph.append(
            {
                "@type": "FAQPage",
                "@id": url + "/#faq",
                "mainEntity": [
                    {"@type": "Question", "name": q["q"], "acceptedAnswer": {"@type": "Answer", "text": q["a"]}}
                    for q in f["faqs"]
                ],
            }
        )
    site = {
        "@type": "WebSite",
        "@id": url + "/#website",
        "url": url,
        "name": f["name"],
        "publisher": {"@id": org["@id"]},
    }
    if f.get("updated"):  # a last-updated date helps AI answers judge freshness
        site["dateModified"] = str(f["updated"])
    graph.append(site)
    return graph


def schema_html(f) -> str:
    body = json.dumps({"@context": "https://schema.org", "@graph": schema(f)}, indent=2, ensure_ascii=False)
    # <, > and & only ever occur inside JSON strings, so escaping them keeps the JSON
    # identical while nothing in it (</script>, <!--) can end or confuse the script block
    body = body.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return '<script type="application/ld+json">\n' + body + "\n</script>\n"


def robots_snippet(f) -> str:
    f = validate(f)
    L = ["# Allow AI search crawlers (add above any broader Disallow rules)"]
    for b in AI_BOTS:
        L += [f"User-agent: {b}", "Allow: /", ""]
    L.append(f"Sitemap: {f['url'].strip().rstrip('/')}/sitemap.xml")
    return "\n".join(L) + "\n"


FIX_FILES = ("llms.txt", "schema.html", "robots-ai.txt")


def write_files(f, out_dir, overwrite=True):
    """Generate the three fix files from a facts dict and write them to out_dir. Returns the paths written.

    With overwrite=False it refuses (ValueError, nothing written) if any of them already exists."""
    files = {"llms.txt": llms_txt(f), "schema.html": schema_html(f), "robots-ai.txt": robots_snippet(f)}
    if not overwrite:
        clash = [n for n in FIX_FILES if os.path.exists(os.path.join(out_dir, n))]
        if clash:
            raise ValueError(
                f"{', '.join(clash)} already exist in {out_dir}. Pass overwrite=true to replace them, "
                "or choose another folder."
            )
    linked = [n for n in FIX_FILES if os.path.islink(os.path.join(out_dir, n))]
    if linked:  # writing through a link could change a file somewhere else
        raise ValueError(f"{', '.join(linked)} in {out_dir} is a symbolic link. Remove it, or choose another folder.")
    os.makedirs(out_dir, exist_ok=True)  # only after everything generated without error
    paths = []
    for name, text in files.items():
        path = os.path.join(out_dir, name)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        paths.append(path)
    return paths


def write_all(facts_path, out_dir):
    from .textio import read_text

    try:
        f = json.loads(read_text(facts_path))
    except json.JSONDecodeError as e:
        raise ValueError(f"{facts_path} is not valid JSON (line {e.lineno}: {e.msg})") from None
    write_files(f, out_dir)
    return sorted(FIX_FILES)


def build_parser():
    import argparse

    ap = argparse.ArgumentParser(
        prog="mentionscope fix",
        description="Write llms.txt, JSON-LD schema and an AI-crawler robots.txt block from a facts file.",
    )
    ap.add_argument("facts", nargs="?", help="facts.json; run 'mentionscope fix --example' to print a filled-in one")
    ap.add_argument("--example", action="store_true", help="print an example facts file and exit")
    ap.add_argument("--out", default="geo-fixes", help="output folder (default geo-fixes)")
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if a.example:
        print(example_facts(), end="")
        return 0
    if not a.facts:
        ap.error("give a facts file, or run 'mentionscope fix --example > facts.json' to start from an example")
    for name in write_all(a.facts, a.out):
        print(os.path.join(a.out, name))
    print(
        "\nPut llms.txt at the site root, schema.html inside <head> of the homepage, "
        "and merge robots-ai.txt into robots.txt. Then run 'mentionscope scan' again."
    )
    return 0
