"""Manifests for every agent stay valid and in step with the package version."""

import json
import os
import re
import unittest

from mentionscope import __version__

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return json.load(f)


def text(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


class Manifests(unittest.TestCase):
    def test_versions_agree(self):
        self.assertIn(f'version = "{__version__}"', text("pyproject.toml"))
        self.assertEqual(load(".claude-plugin", "plugin.json")["version"], __version__)
        self.assertEqual(load(".claude-plugin", "marketplace.json")["plugins"][0]["version"], __version__)
        self.assertEqual(load("plugin.json")["version"], __version__)
        self.assertEqual(load("gemini-extension.json")["version"], __version__)
        sj = load("server.json")
        self.assertEqual(sj["version"], __version__)
        self.assertEqual(sj["packages"][0]["version"], __version__)
        self.assertIn(f"## [{__version__}]", text("CHANGELOG.md"))
        self.assertRegex(text("CITATION.cff"), rf"(?m)^version: {re.escape(__version__)}$")

    def test_citation_names_the_company_as_author_and_the_license(self):
        c = text("CITATION.cff")
        self.assertIn('name: "ESSPRY LLC"', c)
        self.assertIn("license: MIT", c)
        self.assertIn("https://github.com/Esspry-LLC/mentionscope", c)
        self.assertRegex(c, r"(?m)^date-released: \d{4}-\d{2}-\d{2}$")

    def test_package_is_typed_and_metadata_is_complete(self):
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "mentionscope", "py.typed")))
        py = text("pyproject.toml")
        self.assertIn('"Typing :: Typed"', py)
        for v in ("3.10", "3.11", "3.12", "3.13", "3.14"):
            self.assertIn(f'"Programming Language :: Python :: {v}"', py)
        self.assertIn("Development Status :: 3 - Alpha", py)
        self.assertIn("Documentation = ", py)
        self.assertIn("dependencies = []", py)
        self.assertIn("[dependency-groups]", py)

    def test_issue_chooser_points_questions_at_discussions(self):
        cfg = text(".github", "ISSUE_TEMPLATE", "config.yml")
        self.assertIn("https://github.com/Esspry-LLC/mentionscope/discussions", cfg)
        self.assertIn("https://github.com/Esspry-LLC/mentionscope/security/advisories/new", cfg)
        self.assertNotIn("mailto:", cfg)  # the chooser schema only accepts http(s) links

    def test_mcp_servers_start_the_same_command(self):
        claude = load(".claude-plugin", "plugin.json")["mcpServers"]["mentionscope"]
        gemini = load("gemini-extension.json")["mcpServers"]["mentionscope"]
        for c, root in ((claude, "${CLAUDE_PLUGIN_ROOT}"), (gemini, "${extensionPath}")):
            self.assertEqual(c["command"], "uvx")
            self.assertEqual(c["args"], ["--from", root, "mentionscope", "mcp"])
        self.assertEqual(load("gemini-extension.json")["contextFileName"], "GEMINI.md")
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "GEMINI.md")))

    def test_codex_marketplace_points_at_the_plugin(self):
        m = load(".agents", "plugins", "marketplace.json")
        e = m["plugins"][0]
        self.assertEqual(e["name"], load("plugin.json")["name"])
        self.assertEqual(e["source"], {"source": "local", "path": "./"})
        self.assertTrue(e["policy"]["installation"] and e["policy"]["authentication"] and e["category"])
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "skills", "mentionscope", "SKILL.md")))

    def test_registry_name_matches_readme(self):
        sj = load("server.json")
        self.assertEqual(sj["name"], "io.github.Esspry-LLC/mentionscope")
        self.assertRegex(text("README.md"), r"mcp-name: " + re.escape(sj["name"]) + r"(\s|-->)")
        self.assertLessEqual(len(sj["description"]), 100)
        self.assertEqual(sj["packages"][0]["registryType"], "pypi")

    def test_registry_workflow_is_manual_only(self):
        wf = text(".github", "workflows", "publish-mcp-registry.yml")
        on = wf.split("jobs:")[0]
        self.assertIn("workflow_dispatch:", on)
        for trigger in ("push:", "pull_request", "schedule:", "release:", "workflow_run"):
            self.assertNotIn(trigger, on)
        self.assertIn("id-token: write", wf)

    def test_no_editor_folders_in_the_repo_root(self):
        for d in (".vscode", ".cursor"):
            self.assertFalse(os.path.exists(os.path.join(ROOT, d)), d)

    def test_skill_frontmatter_is_plain_yaml(self):
        s = text("skills", "mentionscope", "SKILL.md")
        fm = s.split("---")[1].strip().splitlines()
        for line in fm:
            key, _, val = line.partition(": ")
            val = val.strip()
            if val and val[0] not in "\"'":
                self.assertNotIn(": ", val, f"unquoted ': ' breaks the YAML in {key}")
                self.assertNotIn(" #", val)
        desc = next(ln for ln in fm if ln.startswith("description: "))[len("description: ") :]
        self.assertLess(len(desc), 1024)

    def test_python_floor_is_consistent(self):
        self.assertIn('requires-python = ">=3.10"', text("pyproject.toml"))
        for f in ("README.md", os.path.join("skills", "mentionscope", "SKILL.md"), "CONTRIBUTING.md", "SECURITY.md"):
            self.assertNotRegex(text(f), r"Python 3\.9|3\.9\+")
        ci = text(".github", "workflows", "ci.yml")
        self.assertNotIn('"3.9"', ci)
        self.assertIn('"3.14"', ci)


if __name__ == "__main__":
    unittest.main()
