"""The docs folder: generated pages are current, links resolve, and the numbers in the hand-written pages
match the code."""

import importlib.util
import os
import re
import unittest

from mentionscope import pages as P
from mentionscope import scanner as S

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(ROOT, "docs")


def text(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


def load_gen():
    spec = importlib.util.spec_from_file_location("gen_docs", os.path.join(ROOT, "scripts", "gen_docs.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def doc_pages():
    return sorted(f for f in os.listdir(DOCS) if f.endswith(".md"))


def slug(heading):
    s = re.sub(r"[`*]", "", heading.strip().lower())
    s = re.sub(r"[^\w\- ]", "", s)
    return s.replace(" ", "-")


def anchors(md):
    out, fenced = set(), False
    for line in md.splitlines():
        if line.startswith("```"):
            fenced = not fenced
        m = None if fenced else re.match(r"#{1,6}\s+(.*)", line)
        if m:
            out.add(slug(m.group(1)))
    return out


class Generated(unittest.TestCase):
    def test_cli_and_mcp_pages_are_current(self):
        gen = load_gen()
        for name, render in gen.FILES.items():
            self.assertEqual(
                text("docs", name),
                render(),
                f"docs/{name} is stale. Run: python scripts/gen_docs.py",
            )

    def test_check_flag_agrees(self):
        self.assertEqual(load_gen().main(["--check"]), 0)

    def test_cli_page_lists_every_command_and_option(self):
        gen = load_gen()
        md = text("docs", "cli.md")
        for name, factory, _, _ in gen.COMMANDS:
            self.assertIn(f"## {name}", md)
            for action in factory()._actions:
                for opt in action.option_strings:
                    if opt not in ("-h", "--help"):
                        self.assertIn(f"`{opt}`", md, f"{name} {opt}")
        self.assertIn("--fail-under", md)

    def test_mcp_page_lists_every_tool_and_argument(self):
        from mentionscope import mcp

        md = text("docs", "mcp.md")
        for t in mcp.TOOLS:
            self.assertIn(f"## {t['name']}", md)
            self.assertIn(t["description"], md)
            for arg in t["inputSchema"]["properties"]:
                self.assertIn(f"`{arg}`", md)


class Links(unittest.TestCase):
    FILES = ["README.md", "CONTRIBUTING.md", "SUPPORT.md", "ROADMAP.md", *[f"docs/{f}" for f in doc_pages()]]

    def test_relative_links_and_anchors_resolve(self):
        for rel in self.FILES:
            md = text(*rel.split("/"))
            body = re.sub(r"```.*?```", "", md, flags=re.S)
            for target in re.findall(r"\]\(([^)\s]+)\)", body):
                if re.match(r"[a-z]+:", target):
                    continue
                path, _, frag = target.partition("#")
                base = os.path.dirname(os.path.join(ROOT, *rel.split("/")))
                full = os.path.normpath(os.path.join(base, path)) if path else os.path.join(ROOT, *rel.split("/"))
                self.assertTrue(os.path.exists(full), f"{rel}: broken link {target}")
                if frag and full.endswith(".md"):
                    with open(full, encoding="utf-8") as f:
                        self.assertIn(frag, anchors(f.read()), f"{rel}: no heading for #{frag} in {path or rel}")

    def test_docs_index_lists_every_page(self):
        index = text("docs", "README.md")
        for f in doc_pages():
            if f != "README.md":
                self.assertIn(f"({f})", index, f"docs/README.md does not link {f}")

    def test_readme_links_the_docs_and_keeps_its_required_parts(self):
        r = text("README.md")
        for f in doc_pages():
            if f != "README.md":
                self.assertIn(f"docs/{f}", r, f"README does not link docs/{f}")
        self.assertIn("open-source GEO tool and AI visibility tracker", r)
        self.assertIn("## Want it done for you?", r)
        self.assertIn("monthly service", r)
        self.assertIn("agencies", r)
        self.assertIn("```mermaid", r)
        self.assertIn("## Use in CI", r)
        self.assertIn("## What you get", r)
        self.assertIn("## How it compares", r)
        self.assertNotIn("handed over", r)


class NumbersMatchTheCode(unittest.TestCase):
    def table_weights(self, md, section_start, section_end=None):
        part = md.split(section_start, 1)[1]
        if section_end:
            part = part.split(section_end, 1)[0]
        return {m.group(1): int(m.group(2)) for m in re.finditer(r"^\| `(\w+)` \| (\d+) \|", part, re.M)}

    def test_pages_weights(self):
        md = text("docs", "scoring.md")
        got = self.table_weights(md, "## pages: citability", "## Evidence")
        self.assertEqual(got, P.WEIGHTS)
        self.assertEqual(sum(got.values()), 100)

    def collect_scan_weights(self):
        """Run analyze() on pages that exercise every branch and collect id -> weight."""
        weights = {}

        def grab(rep):
            for f in rep.findings:
                weights[f.id] = f.weight

        robots_open = "User-agent: *\nAllow: /\nSitemap: https://x.test/s.xml\n"
        shell = '<html lang=en><head><title>Hi there</title></head><body><div id="root"></div></body></html>'
        rich = (
            "<html lang=en><head><title>Acme</title>"
            '<script type="application/ld+json">{"@type": "Plumber", "sameAs": ["a"]}</script>'
            '<script type="application/ld+json">{"@type": "FAQPage"}</script></head>'
            "<body><h1>x</h1>" + "<p>" + "word " * 200 + "</p></body></html>"
        )
        thin = "<html><head><title>Hi there</title></head><body><p>short</p></body></html>"
        grab(S.analyze("x.test", "https://x.test/", 500, "", None, "", None, ""))  # unreachable
        grab(S.analyze("x.test", "https://x.test/", 403, "", 404, "", 200, robots_open))  # bot wall
        grab(S.analyze("x.test", "https://x.test/", 200, rich, 200, "# x", 200, robots_open))
        grab(S.analyze("x.test", "https://x.test/", 200, shell, 404, "", 404, ""))
        grab(S.analyze("x.test", "https://x.test/", 200, thin, 404, "", 200, "<html>"))
        grab(S.analyze("x.test", "https://x.test/", 200, rich, 404, "", 200, "User-agent: *\nDisallow: /\n"))
        return weights

    def test_scan_weights(self):
        md = text("docs", "scoring.md")
        got = self.table_weights(md, "## scan: readiness", "## pages: citability")
        self.assertEqual(got, self.collect_scan_weights())
        self.assertEqual(set(got), set(S.CHECKS))

    def test_ai_bot_list_in_the_docs_is_the_code_list(self):
        md = text("docs", "scoring.md")
        for bot in S.AI_BOTS + S.SEARCH_BOTS:
            self.assertIn(bot, md)
        self.assertEqual(len(S.AI_BOTS), 11)

    def test_exit_codes_page_matches_the_gate(self):
        md = text("docs", "cli.md")
        self.assertIn("## Exit codes", md)
        for code in ("| 0 |", "| 1 |", "| 2 |", "| 130 |"):
            self.assertIn(code, md)


class Style(unittest.TestCase):
    def test_no_dashes_used_as_punctuation_in_the_prose(self):
        for rel in ["README.md", "ROADMAP.md", "SUPPORT.md", "CONTRIBUTING.md", *[f"docs/{f}" for f in doc_pages()]]:
            body = re.sub(r"```.*?```", "", text(*rel.split("/")), flags=re.S)
            self.assertNotRegex(body, "[\u2014\u2013]", f"{rel} has an em or en dash")


if __name__ == "__main__":
    unittest.main()
