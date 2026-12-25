# mentionscope

[![CI](https://github.com/Esspry-LLC/mentionscope/actions/workflows/ci.yml/badge.svg)](https://github.com/Esspry-LLC/mentionscope/actions/workflows/ci.yml) [![CodeQL](https://github.com/Esspry-LLC/mentionscope/actions/workflows/codeql.yml/badge.svg)](https://github.com/Esspry-LLC/mentionscope/actions/workflows/codeql.yml) ![Python 3.10 to 3.14](https://img.shields.io/badge/python-3.10%20to%203.14-blue) [![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/Esspry-LLC/mentionscope/badge)](https://scorecard.dev/viewer/?uri=github.com/Esspry-LLC/mentionscope) [![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**mentionscope is an open-source GEO tool and AI visibility tracker.** It measures whether ChatGPT, Claude, Gemini and Perplexity recommend your brand when buyers ask them, shows who they name instead, fixes what is in your control (crawler access, llms.txt, JSON-LD, page content) and measures again. Every rate comes with a 95% confidence interval, every before/after with a significance test, and every paid run with a budget cap.

It is a zero-dependency Python CLI (3.10+), a GEO skill, and an MCP server for Claude Code, Claude Desktop, Codex, Gemini CLI, Cursor, VS Code, Windsurf and Cline. AI calls go through [OpenRouter](https://openrouter.ai) with your own key by default, or straight to a vendor or a local model (see [Providers](docs/providers.md)). Scanning, page audits, question sets, fix files and cost estimates need no key.

```
pip install git+https://github.com/Esspry-LLC/mentionscope@v0.5.1
mentionscope                       # shows the five steps
mentionscope doctor                # version, Python, which key variables are set
```

Status: alpha. The tests run offline against fake answers; the live AI providers have not been tested end to end yet. See the [roadmap](ROADMAP.md).

## What you get

Real output, captured on 2026-12-25 with mentionscope 0.5.0 against example.com. Lines marked `...` were cut for length.

`mentionscope scan example.com` reads the homepage, `/llms.txt` and `/robots.txt`, and gives a readiness score with the checks that failed:

```
 26/100  example.com
         - llms_txt: missing or not a real map (HTTP 404)
         - schema_present: no JSON-LD
         - robots_txt: no real robots.txt (HTTP 404)
         - meta_description: 0 chars
         - h1: no H1
         - canonical: no canonical link
         - open_graph: no Open Graph tags
         - freshness_signal: no last-updated date (dateModified, <time> or a visible 'Updated' line)
         - content_depth: only 171 chars of text on the homepage; little for an AI to quote
```

`mentionscope pages example.com --limit 1` scores each page on habits that make it easy to quote, then lists what to fix, biggest win first:

```
Citability audit: example.com (1 page read, found via homepage links (no usable sitemap))

 15/100  https://example.com/
         words 25 (THIN); weakest: no date, no question headings

Site summary
  Average score 15.0/100 across 1 page
  Answer-first opening: 100% of pages
  Visible or machine-readable date: 0%
  Statistics: 0%
  Outbound citations: 0%
  FAQ schema: 0%

Fix list, most impactful first
  1. Show when the page was published or last updated, both visibly and as datePublished/dateModified in JSON-LD.
     Pages: https://example.com/
  2. Phrase some H2/H3 headings as the questions buyers type (How much does...? Which...? Is it worth...?) and answer each right below.
     Pages: https://example.com/
  3. Expand the page to at least 300 words of real content.
     Pages: https://example.com/
...
  11. Add a quoted statement from a named expert, customer or document, with attribution.
     Pages: https://example.com/
```

`mentionscope fix facts.json --out geo-fixes` writes `llms.txt`, `schema.html` (JSON-LD) and `robots-ai.txt` from a facts file you fill in. Nothing is invented: a field you leave out is left out of the output. This is the start of the `llms.txt` it writes from the bundled example facts (`mentionscope fix --example` prints them):

```
# Acme Plumbing

> 24/7 plumbing repair and installation in Greater Boston since 1998.

- Serves: Boston, Cambridge, Somerville
- Founded: 1998
- Phone: +1-617-555-0100
- Address: 1 Main St, Boston, MA, 02108, US

## Services

- [Emergency plumbing](https://acmeplumbing.example/emergency): Burst pipes, leaks and blocked drains, 24/7.
- [Water heater installation](https://acmeplumbing.example/water-heaters)
...
```

The `visibility` command needs a key, so no output is shown here. Its report format, with rates, intervals and the before/after table, is described in [Methodology](docs/methodology.md) and [Output format](docs/output-format.md).

## The loop

```mermaid
flowchart LR
    A["Measure<br/>visibility"] --> B["Fix<br/>llms.txt, JSON-LD, robots.txt, pages"]
    B --> C["Measure again<br/>same questions"]
    C --> D{"Compare<br/>real change or noise?"}
    D --> A
```

1. Check the site. `mentionscope scan acme.com` and `mentionscope pages acme.com --limit 10` are free and need no key.
2. Write the questions buyers ask. `mentionscope questions --service "emergency plumber" --place Boston --out q.txt`
3. Measure. `mentionscope visibility --brand "Acme Plumbing" --domain acme.com --questions q.txt --estimate` prices the run without a key. Then run it with `--runs 3 --budget 3 --out before.jsonl`.
4. Fix what you control with `mentionscope fix`.
5. Measure again and compare. `mentionscope visibility --brand "Acme Plumbing" --out after.jsonl --compare before.jsonl` labels each change "real change (p<0.05)" or "within noise".

[Getting started](docs/getting-started.md) walks through all five steps with the options that matter.

## Use in CI

`scan` and `pages` need no key, so they can gate a deploy. `--fail-under N` makes them exit 1 when a score is below N:

```
mentionscope scan acme.com --fail-under 70
mentionscope pages acme.com --limit 10 --fail-under 40
```

The GitHub Action wraps both, writes the report to the job summary and sets the scores as outputs:

```yaml
- uses: Esspry-LLC/mentionscope@v0.5.1
  with:
    domains: acme.com
    fail-under-scan: "70"
    fail-under-pages: "40"
```

[`examples/github-action.yml`](examples/github-action.yml) is a ready workflow with a monthly schedule and a run on every push. Inputs, outputs and the exit codes are in [Using it in CI](docs/ci.md).

## Use with any agent

mentionscope reaches your agent two ways. The **skill** ([skills/mentionscope/SKILL.md](skills/mentionscope/SKILL.md)) teaches it the whole loop and its rules: measure before claiming, keep branded questions out of the headline, estimate and ask before spending, never invent facts. The **MCP server** (`mentionscope mcp`) gives it the tools: `scan`, `pages`, `questions`, `fix`, `estimate`, `visibility_start`, `visibility_status`, `visibility_report` and `compare`. Use both: skill for judgement, tools for doing.

The MCP server runs on your machine over stdio, reads API keys only from environment variables, and `visibility_start` refuses to run without `confirm_spend=true` and a `budget_usd`; the agent is told to show you `estimate` first. Text from web pages and AI answers is cleaned and marked as data before an agent sees it. The [threat model](docs/threat-model.md) covers the rest. Every server entry below uses [uv](https://docs.astral.sh/uv/) (`uvx`), which fetches Python 3.10+ if you lack it. Without uv, run `pip install git+https://github.com/Esspry-LLC/mentionscope@v0.5.1` and use `mentionscope mcp` as the command instead.

<!-- mcp-name: io.github.Esspry-LLC/mentionscope -->

| Agent | Skill | MCP server (tools) |
|---|---|---|
| Claude Code | `/plugin marketplace add Esspry-LLC/mentionscope`, then `/plugin install mentionscope@esspry` (installs both) | included in the plugin; or only the server: `claude mcp add mentionscope -- uvx --from git+https://github.com/Esspry-LLC/mentionscope@v0.5.1 mentionscope mcp` |
| Claude Desktop | n/a | add to `claude_desktop_config.json` (snippet below), restart |
| Codex | `codex plugin marketplace add Esspry-LLC/mentionscope` | `codex mcp add mentionscope -- uvx --from git+https://github.com/Esspry-LLC/mentionscope@v0.5.1 mentionscope mcp`, then raise `tool_timeout_sec` (below) |
| Gemini CLI | included in the extension | `gemini extensions install https://github.com/Esspry-LLC/mentionscope` (installs skill context and server) |
| Cursor | `npx skills add Esspry-LLC/mentionscope` | the one-click link in [Connecting an agent](docs/agents.md), or the JSON below in `~/.cursor/mcp.json` |
| VS Code Copilot | `npx skills add Esspry-LLC/mentionscope` | [Install in VS Code](https://vscode.dev/redirect?url=vscode%3Amcp%2Finstall%3F%257B%2522name%2522%253A%2522mentionscope%2522%252C%2522type%2522%253A%2522stdio%2522%252C%2522command%2522%253A%2522uvx%2522%252C%2522args%2522%253A%255B%2522--from%2522%252C%2522git%252Bhttps%253A%252F%252Fgithub.com%252FEsspry-LLC%252Fmentionscope%2540v0.5.1%2522%252C%2522mentionscope%2522%252C%2522mcp%2522%255D%257D), or `code --add-mcp '{"name":"mentionscope","type":"stdio","command":"uvx","args":["--from","git+https://github.com/Esspry-LLC/mentionscope@v0.5.1","mentionscope","mcp"]}'` |
| Windsurf | `npx skills add Esspry-LLC/mentionscope` | add the JSON below to `~/.codeium/windsurf/mcp_config.json` and refresh |
| Cline | `npx skills add Esspry-LLC/mentionscope` | add the JSON below under Cline's MCP servers settings |
| Any other agent that reads Agent Skills | `npx skills add Esspry-LLC/mentionscope`, or copy `skills/mentionscope/` into its skills folder | any client that can start a stdio MCP server |

The `uvx` and `pip` commands above name the release tag. The plugin, extension and skills commands in the table install from the default branch; see [what is pinned](docs/agents.md#what-is-pinned-and-what-is-not).

The server entry for every JSON-configured client (Claude Desktop, Cursor, Windsurf, Cline) is the same:

```json
{
  "mcpServers": {
    "mentionscope": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/Esspry-LLC/mentionscope@v0.5.1", "mentionscope", "mcp"]
    }
  }
}
```

Setup details that do not fit in a table (Claude Desktop config paths, the Codex timeout, the Cursor one-click link, how the MCP file limits work) are in [Connecting an agent](docs/agents.md).

Then ask it something like "Does ChatGPT recommend acme-plumbing.com for emergency plumbers in Boston? Estimate the cost first."

## How it compares

There are good GEO tools already. Pick by what you need:

| You want | Look at |
|---|---|
| A dashboard your team checks every day, many engines, sentiment | [elmo](https://github.com/elmohq/elmo) (web app, Docker and Postgres) |
| A large audit (many content and structured-data checks, 20 commands) plus `geo citations`, which samples AI answers with your own provider key, with an MCP server and a GitHub Action | [geo-optimizer-skill](https://github.com/Auriti-Labs/geo-optimizer-skill) |
| A full SEO suite for Claude Code with a GEO sub-skill | [claude-seo](https://github.com/AgriciDaniel/claude-seo) |
| Measured AI visibility from one command, with Wilson intervals, a significance test for before/after and a spending cap | mentionscope |

What mentionscope is built around:

- Statistics you can defend: Wilson 95% intervals on every rate, a small-sample warning, repeat runs, and a two-proportion test on before/after so a lucky run is not sold as progress.
- Cost control: `--estimate` prices the exact run from OpenRouter's public list before anything is spent, `--budget` is a cap ([how it works](docs/methodology.md#budget-ceilings)), and a rerun resumes without paying twice.
- The buyer's questions, not yours: a question builder (services, places, intents, problems, narrow audiences, competitors; English and Turkish), and a headline that leaves out questions naming the brand.
- Any script: brand matching works for Arabic, Chinese, Cyrillic and accented Latin names.
- Nothing to run but Python: no database, no Docker, no Node.

## Documentation

| | |
|---|---|
| [Getting started](docs/getting-started.md) | Install and the five-step loop. |
| [Methodology](docs/methodology.md) | Sampling, repeats, the interval, the before/after test, limitations. |
| [Scoring](docs/scoring.md) | Every check and its weight. |
| [Connecting an agent](docs/agents.md) | Setup details for each agent. |
| [Providers](docs/providers.md) | OpenRouter, vendor keys, local models, prices and the budget. |
| [Using it in CI](docs/ci.md) | `--fail-under` and the GitHub Action. |
| [Output format](docs/output-format.md) | Every field of the results and summary JSON, with [JSON Schemas](schemas). |
| [Command reference](docs/cli.md) and [MCP reference](docs/mcp.md) | Generated from the code. |
| [Troubleshooting](docs/troubleshooting.md) and [FAQ](docs/faq.md) | |

## What this does not do

Site files are the part you control, but they are not the whole job. Models name the businesses that other sites talk about, so review platforms, directories, press, comparison articles and your own answer-ready pages count for more than any schema tag. mentionscope shows you where you stand and which sites the models read. It cannot earn you those mentions.

A mention is counted as a mention. mentionscope does not judge tone, so "avoid Acme" and "try Acme" both count. AI answers change from run to run and from day to day, and API answers can differ from what a logged-in user sees in an app. One run is a sample: track the same question set over several runs before reading anything into a trend. The page scores are heuristics and the studies behind them disagree; see [Scoring](docs/scoring.md#evidence).

## Develop

```
python -m unittest discover -s tests
```

All checks and the measurement loop run offline in the tests against fake answers, so no key or network is needed. [CONTRIBUTING.md](CONTRIBUTING.md) covers the dev setup (ruff, mypy, coverage, pre-commit, regenerating the docs). See also [PRIVACY.md](PRIVACY.md) for what leaves your machine, [SECURITY.md](SECURITY.md) and the [threat model](docs/threat-model.md), [SUPPORT.md](SUPPORT.md), [ROADMAP.md](ROADMAP.md) and [CHANGELOG.md](CHANGELOG.md).

## Want it done for you?

ESSPRY runs GEO as a monthly service with mentionscope, for businesses and for agencies (reports under the agency's name): the measurement, the fixes, the content and the outside mentions, with a before/after report each month. https://esspryllc.com

MIT licensed.
