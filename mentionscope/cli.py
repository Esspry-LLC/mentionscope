import argparse
import csv
import json
import os
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor

from .safety import clean, clean_tree, redact
from .scanner import MAX_BYTES, scan
from .textio import positive_int, read_text, score_threshold, utf8_stdio

COMMANDS = ("scan", "pages", "questions", "visibility", "fix", "mcp", "doctor")

USAGE = """mentionscope: AI-search (GEO) toolkit

  1. scan        mentionscope scan acme.com                    can AI crawlers read the site?
     pages       mentionscope pages acme.com --limit 10        are the pages worth quoting? (answers, stats, sources)
  2. questions   mentionscope questions --service plumber --place Boston --out q.txt
  3. measure     mentionscope visibility --brand "Acme" --domain acme.com --questions q.txt --estimate
                 mentionscope visibility --brand "Acme" --domain acme.com --questions q.txt --budget 3
  4. fix         mentionscope fix facts.json --out geo-fixes   llms.txt, JSON-LD, robots.txt block
                 mentionscope fix --example > facts.json       a filled-in facts file to start from
  5. re-measure  mentionscope visibility ... --out after.jsonl
                 mentionscope visibility --brand "Acme" --out after.jsonl --compare before.jsonl

  *  mcp         mentionscope mcp                              MCP server (stdio) so any AI agent can use all of the above
  *  doctor      mentionscope doctor                           version, Python, which key variables are set, local server, uv

CI: add --fail-under N to scan or pages to exit 1 when a score is below N (see docs/ci.md).

Run 'mentionscope <command> -h' for every option.
"""


TRUNC_NOTE = (
    f"Truncated: the homepage is larger than {MAX_BYTES // 1_000_000} MB, so only the first part was read. "
    "The page-content checks (schema, title, headings, text) were not scored; crawler access was."
)


def _md(r):
    lines = [
        f"# GEO readiness: {clean(r.domain, None)}",
        "",
        f"Readiness **{r.readiness}/100** (gap score {r.score}). HTTP {r.http}.",
        "",
    ]
    if r.truncated:
        lines += [TRUNC_NOTE, ""]
    lines += ["| Check | Result | Detail |", "|---|---|---|"]
    for f in r.findings:
        lines.append(f"| {f.id} | {'pass' if f.passed else f'FAIL (+{f.weight})'} | {clean(f.detail, None)} |")
    return "\n".join(lines)


FAIL_UNDER_HELP = "exit 1 when {what} is below N (0-100). Default: no threshold. Output is still printed in full"


def build_scan_parser():
    ap = argparse.ArgumentParser(
        prog="mentionscope scan",
        description="Check how ready a site is for AI search crawlers (ChatGPT, Perplexity, AI Overviews).",
    )
    ap.add_argument("target", nargs="+", help="domain(s), or with --file a text file of domains")
    ap.add_argument("--file", action="store_true", help="treat the first argument as a file, one domain per line")
    ap.add_argument(
        "--format",
        choices=["table", "json", "csv", "md"],
        default="table",
        help="output format; json carries every check, csv one line per site, md a report to share",
    )
    ap.add_argument("--workers", type=positive_int, default=8, help="sites scanned in parallel")
    ap.add_argument(
        "--fail-under",
        type=score_threshold,
        metavar="N",
        help=FAIL_UNDER_HELP.format(what="any site's readiness score"),
    )
    return ap


def scan_main(argv):
    ap = build_scan_parser()
    a = ap.parse_args(argv)

    if a.file:
        domains = [
            x.strip() for x in read_text(a.target[0]).splitlines() if x.strip() and not x.lstrip().startswith("#")
        ]
        if not domains:
            ap.error(f"no domains found in {a.target[0]}")
    else:
        domains = a.target
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        reps = list(ex.map(scan, domains))
    reps.sort(key=lambda r: r.score, reverse=True)

    if a.format == "json":
        print(json.dumps(clean_tree([r.to_dict() for r in reps], cap=False), indent=2))
    elif a.format == "csv":
        w = csv.writer(sys.stdout)
        w.writerow(["domain", "readiness", "failed_checks", "truncated"])
        for r in reps:
            w.writerow(
                [
                    clean(r.domain, None),
                    r.readiness,
                    "; ".join(f.id for f in r.findings if not f.passed),
                    "true" if r.truncated else "false",
                ]
            )
    elif a.format == "md":
        print("\n\n".join(_md(r) for r in reps))
    else:
        for r in reps:
            print(f"{r.readiness:>3}/100  {clean(r.domain, None)}")
            if r.truncated:
                print("         - truncated: " + TRUNC_NOTE.split(": ", 1)[1])
            for f in r.findings:
                if not f.passed:
                    print(f"         - {f.id}: {clean(f.detail, None)}")
    # 1 when no target could be read at all, so scripts can tell; 0 when at least one was read
    tried = [r for r in reps if r.http != "invalid input"]
    code = 1 if tried and all(r.unreachable for r in tried) else 0
    # --fail-under: any site below the threshold fails the run (an unreachable site has readiness 0)
    if a.fail_under is not None:
        low = [r for r in reps if r.readiness < a.fail_under]
        for r in sorted(reps, key=lambda r: r.readiness):
            if r.unreachable:  # said once per site, whatever the threshold, so a failed run is never silent
                why = next((f.detail for f in r.findings if f.id == "reachable"), "unreachable")
                print(
                    f"mentionscope: {clean(r.domain, None)} could not be reached ({clean(why, None)}); readiness 0/100",
                    file=sys.stderr,
                )
            elif r in low:
                print(
                    f"mentionscope: {clean(r.domain, None)} scored {r.readiness}/100, below --fail-under {a.fail_under}",
                    file=sys.stderr,
                )
        code = 1 if low else code
    return code


def _dispatch(argv):
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    if argv[0] in ("-V", "--version"):
        from . import __version__

        print("mentionscope " + __version__)
        return 0
    cmd = argv[0]
    if cmd == "visibility":
        from .visibility import main as run_cmd
    elif cmd == "fix":
        from .fixgen import main as run_cmd
    elif cmd == "doctor":
        from .doctor import main as run_cmd
    elif cmd == "mcp":
        from .mcp import main as run_cmd
    elif cmd == "pages":
        from .pages import main as run_cmd
    elif cmd == "questions":
        from .questions import main as run_cmd
    elif cmd == "scan":
        return scan_main(argv[1:])
    elif "." in cmd or "://" in cmd or cmd.startswith("-"):
        return scan_main(argv)  # 'mentionscope example.com' still works
    else:
        print(
            f"mentionscope: unknown command '{cmd}'. Commands: {', '.join(COMMANDS)}. "
            "To scan a site, give its domain (example.com).",
            file=sys.stderr,
        )
        return 2
    return run_cmd(argv[1:])


def main(argv=None):
    utf8_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        return _dispatch(argv)
    except FileNotFoundError as e:
        msg = f"file not found: {e.filename}" if e.filename else str(e)
        print(redact(f"mentionscope: {msg}"), file=sys.stderr)
    except (ValueError, OSError) as e:
        print(redact(f"mentionscope: {e}"), file=sys.stderr)
    except KeyboardInterrupt:
        print("\nmentionscope: stopped. Results written so far are kept.", file=sys.stderr)
        return 130
    except Exception as e:  # noqa: BLE001 - one redacted line instead of a traceback, which could show a key
        if os.environ.get("MENTIONSCOPE_DEBUG") == "1":
            print(redact(traceback.format_exc()), file=sys.stderr)
            return 1
        print(
            redact(f"mentionscope: unexpected {type(e).__name__}: {e}. Set MENTIONSCOPE_DEBUG=1 for a traceback."),
            file=sys.stderr,
        )
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
