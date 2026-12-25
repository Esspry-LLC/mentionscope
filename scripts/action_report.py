"""Turns the JSON that `mentionscope scan` and `mentionscope pages` print into the GitHub Action's job summary
and outputs. Used by action.yml. Standard library plus the installed mentionscope package.

    python scripts/action_report.py --scan scan.json --pages pages-1.json pages-2.json \\
        --fail-under-scan 70 --fail-under-pages 50 --summary "$GITHUB_STEP_SUMMARY" --output "$GITHUB_OUTPUT"

A missing or unreadable input file means that command did not produce a result (a usage or network error);
it is reported as a failure, never skipped silently.
"""

from __future__ import annotations

import argparse
import json
import os
import sys


def clean(text):
    """One line without control characters, so site-controlled text cannot start a workflow command."""
    return "".join(c if c >= " " and c != "\x7f" else " " for c in str(text))


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def scan_section(reports, threshold):
    """(markdown, minimum readiness or None, problems)."""
    if reports is None:
        return (
            "## AI-crawler readiness\n\nThe scan produced no result. See the job log.\n",
            None,
            ["scan produced no result"],
        )
    lines = ["## AI-crawler readiness", ""]
    if threshold:
        lines += [f"Threshold: every site must score at least {threshold}/100.", ""]
    lines += ["| Site | Readiness | Failed checks |", "|---|---|---|"]
    problems = []
    for r in sorted(reports, key=lambda r: r["readiness"]):
        failed = [f["id"] for f in r["findings"] if not f["passed"]]
        lines.append(f"| {r['domain']} | {r['readiness']}/100 | {', '.join(failed) or 'none'} |")
        if r["readiness"] < threshold:
            problems.append(f"{r['domain']} scored {r['readiness']}/100 on the scan, below {threshold}")
    details = [r for r in reports if any(not f["passed"] for f in r["findings"])]
    for r in details:
        lines += ["", f"<details><summary>{r['domain']}: what failed</summary>", ""]
        lines += [f"- {f['id']}: {f['detail']}" for f in r["findings"] if not f["passed"]]
        lines += ["", "</details>"]
    low = min((r["readiness"] for r in reports), default=None)
    return "\n".join(lines) + "\n", low, problems


def pages_section(audits, threshold):
    """(markdown, minimum page score or None, mean of the site averages or None, problems)."""
    from mentionscope import pages as P

    parts, scores, avgs, problems = ["## Page citability"], [], [], []
    for domain, r in audits:
        if r is None:
            parts.append(f"The page audit for {domain} produced no result. See the job log.")
            problems.append(f"page audit for {domain} produced no result")
            continue
        if not r["pages"]:
            problems.append(f"no readable pages on {domain}")
        for p in r["pages"]:
            scores.append(p["score"])
            if p["score"] < threshold:
                problems.append(f"{p['url']} scored {p['score']}/100 on the page audit, below {threshold}")
        if r["pages"]:
            avgs.append(r["summary"]["average_score"])
        # the report's own headings move two levels down so they sit under "Page citability"
        parts.append("\n".join("##" + x if x.startswith("#") else x for x in P.render_md(r).split("\n")))
    if threshold:
        parts.insert(1, f"Threshold: every scored page must reach at least {threshold}/100.")
    mean = round(sum(avgs) / len(avgs), 1) if avgs else None
    return "\n\n".join(parts) + "\n", (min(scores) if scores else None), mean, problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--scan", help="JSON written by `mentionscope scan --format json`")
    ap.add_argument("--pages", nargs="*", default=[], help="JSON files from `mentionscope pages --format json`")
    ap.add_argument("--page-domains", nargs="*", default=[], help="the domain behind each --pages file, same order")
    ap.add_argument("--fail-under-scan", type=int, default=0)
    ap.add_argument("--fail-under-pages", type=int, default=0)
    ap.add_argument("--cli-status", type=int, default=0, help="worst exit status of the mentionscope commands")
    ap.add_argument("--summary", help="file to append the markdown to (GITHUB_STEP_SUMMARY)")
    ap.add_argument("--output", help="file to append name=value lines to (GITHUB_OUTPUT)")
    a = ap.parse_args(argv)

    md, problems = [], []
    out = {"scan-score": "", "pages-score": "", "pages-average": ""}
    if a.scan:
        text, low, probs = scan_section(load(a.scan), a.fail_under_scan)
        md.append(text)
        problems += probs
        out["scan-score"] = "" if low is None else str(low)
    if a.pages:
        names = a.page_domains + [os.path.basename(p) for p in a.pages[len(a.page_domains) :]]
        text, low, mean, probs = pages_section(
            [(n, load(p)) for n, p in zip(names, a.pages, strict=False)], a.fail_under_pages
        )
        md.append(text)
        problems += probs
        out["pages-score"] = "" if low is None else str(low)
        out["pages-average"] = "" if mean is None else str(mean)
    if a.cli_status != 0 and not problems:
        # e.g. every site unreachable: the CLI exits 1 even with a threshold of 0
        problems.append(f"mentionscope exited with code {a.cli_status} (see the log above)")
    out["passed"] = "false" if problems else "true"

    body = "# mentionscope\n\n" + "\n".join(md)
    if problems:
        body += "\n## Result: failed\n\n" + "\n".join(f"- {clean(p)}" for p in problems) + "\n"
    else:
        body += "\n## Result: passed\n"
    if a.summary:
        with open(a.summary, "a", encoding="utf-8", newline="\n") as f:
            f.write(body)
    else:
        print(body)
    if a.output:
        with open(a.output, "a", encoding="utf-8", newline="\n") as f:
            f.writelines(f"{k}={v}\n" for k, v in out.items())
    for p in problems:
        print(f"::error title=mentionscope::{clean(p)}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
