"""The GitHub Action and the workflows: structure checks, plus the report script on real report shapes.

The workflows themselves only run on GitHub; these tests catch the mistakes that can be seen in the files
(an unpinned action, a missing permissions block, an input that was renamed) and exercise scripts/action_report.py.
"""

import contextlib
import importlib.util
import io
import json
import os
import re
import tempfile
import unittest

from mentionscope import pages as P
from mentionscope.scanner import Finding, Report

try:
    from test_pages import GOOD, make_fetcher, page  # python -m unittest discover -s tests
except ImportError:
    from tests.test_pages import GOOD, make_fetcher, page  # python -m unittest tests.test_action

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOWS = os.path.join(ROOT, ".github", "workflows")


def text(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


def load_report_module():
    spec = importlib.util.spec_from_file_location("action_report", os.path.join(ROOT, "scripts", "action_report.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = load_report_module()


def workflow_files():
    return sorted(f for f in os.listdir(WORKFLOWS) if f.endswith((".yml", ".yaml")))


class ActionMetadata(unittest.TestCase):
    def setUp(self):
        self.y = text("action.yml")

    def test_inputs_and_outputs_are_the_documented_ones(self):
        head = self.y.split("\nruns:")[0]
        inputs = head.split("\ninputs:")[1].split("\noutputs:")[0]
        outputs = head.split("\noutputs:")[1]
        self.assertEqual(
            re.findall(r"^  ([a-z-]+):$", inputs, re.M),
            ["domains", "run", "pages-limit", "fail-under-scan", "fail-under-pages", "python-version", "fail-job"],
        )
        self.assertEqual(
            re.findall(r"^  ([a-z-]+):$", outputs, re.M), ["scan-score", "pages-score", "pages-average", "passed"]
        )
        self.assertRegex(inputs, r"domains:\n    description:.*\n    required: true")
        self.assertRegex(inputs, r"run:[\s\S]*?default: both")

    def test_is_a_composite_action_with_branding(self):
        self.assertIn("using: composite", self.y)
        self.assertRegex(self.y, r"branding:\n  icon: \w+\n  color: \w+")

    def test_installs_from_its_own_path_and_never_interpolates_inputs_into_the_shell(self):
        self.assertIn("ACTION_PATH: ${{ github.action_path }}", self.y)
        self.assertIn('pip install --disable-pip-version-check --quiet "$ACTION_PATH"', self.y)
        for step in re.findall(r"\n        run: \|\n((?:          .*\n|\n)+)", self.y):
            self.assertNotIn("${{", step, "inputs must reach the shell through env, not through ${{ }}")

    def test_domains_cannot_become_options(self):
        # a domain that starts with '-' is refused, and the CLI is called with '--' before the domains
        self.assertIn('[[ "$d" == -* ]]', self.y)
        self.assertIn('-- "${DOMAINS[@]}"', self.y)
        self.assertIn('-- "$d"', self.y)

    def test_example_workflow_uses_the_documented_inputs(self):
        ex = text("examples", "github-action.yml")
        self.assertIn("uses: Esspry-LLC/mentionscope@v", ex)
        self.assertIn("schedule:", ex)
        self.assertIn("push:", ex)
        for name in ("domains", "run", "pages-limit", "fail-under-scan", "fail-under-pages"):
            self.assertIn(f"{name}:", ex)

    def test_the_check_step_always_ends_ok_and_a_last_step_fails_the_job(self):
        check = self.y.split("- name: Check\n")[1].split("- name: Fail the job")[0]
        self.assertTrue(check.rstrip().endswith("exit 0"))
        tail = self.y.split("- name: Fail the job when a check failed")[1]
        self.assertIn("steps.check.outputs.passed != 'true'", tail)
        self.assertIn("inputs.fail-job != 'false'", tail)
        self.assertIn("exit 1", tail)

    def test_self_test_asserts_the_failing_outputs(self):
        w = text(".github", "workflows", "action-self-test.yml")
        self.assertIn('fail-job: "false"', w)
        self.assertIn('[[ "$STRICT_PASSED" == false ]]', w)
        self.assertIn('[[ "$STRICT_SCORE" =~ ^[0-9]+$ ]]', w)
        self.assertIn("http://127.0.0.1:1", w)
        self.assertIn("continue-on-error: true", w)

    def test_self_test_runs_the_local_action_on_push_and_pr(self):
        w = text(".github", "workflows", "action-self-test.yml")
        self.assertIn("uses: ./", w)
        self.assertRegex(w, r"on:\n  push:[\s\S]*pull_request:")


class SupplyChain(unittest.TestCase):
    PIN = re.compile(r"^\s*(?:- )?uses:\s*(?P<ref>\S+)\s*(?:#\s*(?P<comment>.*))?$")

    def uses_lines(self):
        files = [os.path.join(".github", "workflows", f) for f in workflow_files()] + ["action.yml"]
        for f in files:
            for n, line in enumerate(text(f).splitlines(), 1):
                m = self.PIN.match(line)
                if m:
                    yield f, n, m.group("ref"), (m.group("comment") or "").strip()

    def test_every_action_is_pinned_to_a_full_sha_with_a_version_comment(self):
        seen = 0
        for f, n, ref, comment in self.uses_lines():
            if ref.startswith("./"):
                continue
            seen += 1
            self.assertRegex(ref, r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$", f"{f}:{n} is not pinned to a commit SHA")
            self.assertRegex(comment, r"^v\d+\.\d+\.\d+$", f"{f}:{n} needs a '# vX.Y.Z' comment")
            seen += 0
        self.assertGreater(seen, 10)

    def test_same_action_uses_the_same_sha_everywhere(self):
        shas = {}
        for _f, _n, ref, comment in self.uses_lines():
            if ref.startswith("./"):
                continue
            name, sha = ref.split("@")
            self.assertEqual(shas.setdefault((name, comment), sha), sha)

    def test_every_workflow_declares_least_privilege_permissions(self):
        for f in workflow_files():
            w = text(".github", "workflows", f)
            self.assertRegex(w, r"(?m)^permissions:", f"{f} has no top-level permissions")
            self.assertNotIn("write-all", w)
            self.assertNotIn("pull_request_target", w, f)
        for f, writes in (
            ("ci.yml", []),
            ("action-self-test.yml", []),
            ("codeql.yml", ["security-events: write"]),
            ("release.yml", ["id-token: write", "attestations: write", "contents: write"]),
            ("publish-mcp-registry.yml", ["id-token: write"]),
        ):
            w = text(".github", "workflows", f)
            self.assertEqual(sorted(set(re.findall(r"\b[\w-]+: write\b", w))), sorted(set(writes)), f)

    def test_checkouts_do_not_keep_the_token(self):
        for f in workflow_files():
            w = text(".github", "workflows", f)
            self.assertEqual(w.count("actions/checkout@"), w.count("persist-credentials: false"), f)

    def test_dependabot_updates_actions_weekly_in_one_group(self):
        d = text(".github", "dependabot.yml")
        self.assertIn("package-ecosystem: github-actions", d)
        self.assertIn("interval: weekly", d)
        self.assertIn("groups:", d)

    def test_codeql_covers_python_and_actions_on_push_pr_and_weekly(self):
        w = text(".github", "workflows", "codeql.yml")
        self.assertIn("language: [python, actions]", w)
        for trigger in ("push:", "pull_request:", "schedule:"):
            self.assertIn(trigger, w)

    def test_release_builds_once_attests_and_attaches(self):
        w = text(".github", "workflows", "release.yml")
        self.assertEqual(w.count("python -m build"), 1)
        self.assertIn("actions/attest-build-provenance@", w)
        self.assertIn("gh release upload", w)
        self.assertIn("pypa/gh-action-pypi-publish@", w)
        self.assertIn("environment: pypi", w)
        on = w.split("\non:\n")[1].split("\npermissions:")[0]
        self.assertIn("workflow_dispatch:", on)
        for trigger in ("push:", "pull_request", "schedule:", "release:"):
            self.assertNotIn(trigger, on)

    def test_ci_keeps_seven_test_jobs_and_adds_lint_and_coverage(self):
        w = text(".github", "workflows", "ci.yml")
        self.assertIn('python: ["3.10", "3.11", "3.12", "3.13", "3.14"]', w)
        self.assertEqual(w.count("- os: windows-latest"), 2)
        self.assertRegex(w, r"\n  lint:")
        self.assertRegex(w, r"\n  coverage:")
        self.assertIn("ruff check .", w)
        self.assertIn("ruff format --check .", w)
        self.assertIn("mypy", w)
        self.assertIn("GITHUB_STEP_SUMMARY", w)


def scan_json(*pairs):
    out = []
    for name, ok in pairs:
        r = Report(domain=name, url="https://" + name, http=200)
        r.findings.append(Finding("llms_txt", 20, ok, "present" if ok else "missing"))
        r.findings.append(Finding("title", 5, True, "9 chars"))
        out.append(r.to_dict())
    return out


class ReportScript(unittest.TestCase):
    def run_report(self, scan=None, audits=None, fail_scan=0, fail_pages=0):
        with tempfile.TemporaryDirectory() as d:
            argv = ["--summary", os.path.join(d, "s.md"), "--output", os.path.join(d, "o.txt")]
            argv += ["--fail-under-scan", str(fail_scan), "--fail-under-pages", str(fail_pages)]
            if scan is not None:
                with open(os.path.join(d, "scan.json"), "w", encoding="utf-8") as f:
                    json.dump(scan, f)
                argv += ["--scan", os.path.join(d, "scan.json")]
            if audits is not None:
                paths = []
                for i, a in enumerate(audits):
                    p = os.path.join(d, f"pages-{i}.json")
                    if a is not None:
                        with open(p, "w", encoding="utf-8") as f:
                            json.dump(a, f)
                    paths.append(p)
                argv += ["--pages", *paths, "--page-domains", *[f"site{i}.test" for i in range(len(audits))]]
            with contextlib.redirect_stdout(io.StringIO()):  # the ::error lines are for the runner, not the test log
                code = R.main(argv)
            with open(os.path.join(d, "s.md"), encoding="utf-8") as f:
                summary = f.read()
            with open(os.path.join(d, "o.txt"), encoding="utf-8") as f:
                outputs = dict(line.rstrip("\n").split("=", 1) for line in f)
        return code, summary, outputs

    def audit(self, **pages):
        site = {"https://acme.com/" + k: v for k, v in pages.items()}
        site["https://acme.com/sitemap.xml"] = (
            "<urlset>" + "".join(f"<url><loc>{u}</loc></url>" for u in site) + "</urlset>"
        )
        return P.audit("acme.com", 10, 1, make_fetcher(site))

    def test_scan_outputs_the_lowest_score_and_the_summary_lists_failures(self):
        code, md, out = self.run_report(scan=scan_json(("a.test", True), ("b.test", False)), fail_scan=50)
        self.assertEqual(code, 0)
        self.assertEqual(out["scan-score"], "80")
        self.assertEqual(out["passed"], "true")
        self.assertEqual(out["pages-score"], "")
        self.assertIn("| b.test | 80/100 | llms_txt |", md)
        self.assertIn("| a.test | 100/100 | none |", md)
        self.assertIn("## Result: passed", md)

    def test_threshold_fails_and_names_the_site(self):
        code, md, out = self.run_report(scan=scan_json(("a.test", True), ("b.test", False)), fail_scan=90)
        self.assertEqual(code, 1)
        self.assertEqual(out["passed"], "false")
        self.assertIn("b.test scored 80/100 on the scan, below 90", md)
        self.assertNotIn("a.test scored", md)

    def test_pages_outputs_and_threshold(self):
        audit = self.audit(**{"": GOOD, "bare": page("<p>hi</p>")})
        low = min(p["score"] for p in audit["pages"])
        code, md, out = self.run_report(audits=[audit], fail_pages=0)
        self.assertEqual((code, out["passed"], out["pages-score"]), (0, "true", str(low)))
        self.assertEqual(out["pages-average"], str(audit["summary"]["average_score"]))
        self.assertIn("### Content citability audit: acme.com", md)
        code, md, out = self.run_report(audits=[audit], fail_pages=low + 1)
        self.assertEqual((code, out["passed"]), (1, "false"))
        self.assertIn("below " + str(low + 1), md)

    def test_a_missing_result_file_is_a_failure_not_a_silent_skip(self):
        code, md, out = self.run_report(audits=[None])
        self.assertEqual((code, out["passed"]), (1, "false"))
        self.assertIn("site0.test produced no result", md)
        code, md, out = self.run_report(scan=None, audits=None)
        self.assertEqual((code, out["passed"]), (0, "true"))

    def test_site_page_without_readable_pages_fails(self):
        empty = P.audit("acme.com", 3, 1, make_fetcher({}))
        code, md, out = self.run_report(audits=[empty])
        self.assertEqual(code, 1)
        self.assertEqual(out["pages-score"], "")

    def test_a_failing_cli_status_makes_passed_false_even_without_a_threshold(self):
        with tempfile.TemporaryDirectory() as d:
            sc = os.path.join(d, "scan.json")
            with open(sc, "w", encoding="utf-8") as f:
                json.dump(scan_json(("a.test", True)), f)
            out = os.path.join(d, "o.txt")
            argv = ["--scan", sc, "--output", out, "--summary", os.path.join(d, "s.md")]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(R.main(argv + ["--cli-status", "0"]), 0)
                self.assertEqual(R.main(argv + ["--cli-status", "1"]), 1)
            with open(out, encoding="utf-8") as f:
                lines = f.read().splitlines()
            self.assertIn("passed=true", lines)
            self.assertIn("passed=false", lines)
            with open(os.path.join(d, "s.md"), encoding="utf-8") as f:
                self.assertIn("exited with code 1", f.read())

    def test_control_characters_never_reach_workflow_commands(self):
        self.assertEqual(R.clean("a\nb\r::set-output x\x1b"), "a b ::set-output x ")


if __name__ == "__main__":
    unittest.main()
