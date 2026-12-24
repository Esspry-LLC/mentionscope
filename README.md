# mentionscope

[![CI](https://github.com/Esspry-LLC/mentionscope/actions/workflows/ci.yml/badge.svg)](https://github.com/Esspry-LLC/mentionscope/actions/workflows/ci.yml) ![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue) ![License: MIT](https://img.shields.io/badge/license-MIT-green)

**mentionscope is an open-source GEO tool and AI visibility tracker.** It measures whether ChatGPT, Claude, Gemini and Perplexity recommend your brand when buyers ask them, shows who they name instead, fixes what is in your control (crawler access, llms.txt, JSON-LD, page content) and measures again. Every rate comes with a 95% confidence interval, every before/after with a significance test, and every paid run with a budget cap.

It is a zero-dependency Python CLI (3.10+), a GEO skill, and an MCP server for Claude Code, Claude Desktop, Codex, Gemini CLI, Cursor, VS Code, Windsurf and Cline. AI calls go through [OpenRouter](https://openrouter.ai) with your own key by default, or straight to a vendor or a local model (see [Providers](#providers)). Scanning, page audits, question sets, fix files and cost estimates need no key.

```
pip install git+https://github.com/Esspry-LLC/mentionscope
mentionscope                       # shows the five steps below
```

## Use with any agent

mentionscope reaches your agent two ways. The **skill** ([skills/mentionscope/SKILL.md](skills/mentionscope/SKILL.md)) teaches it the whole loop and its rules: measure before claiming, keep branded questions out of the headline, estimate and ask before spending, never invent facts. The **MCP server** (`mentionscope mcp`) gives it the tools: `scan`, `pages`, `questions`, `fix`, `estimate`, `visibility_start`, `visibility_status`, `visibility_report` and `compare`. Use both: skill for judgement, tools for doing.

The MCP server runs on your machine over stdio, reads API keys only from environment variables, and `visibility_start` refuses to run without `confirm_spend=true` and a `budget_usd`; the agent is told to show you `estimate` first. Every server entry below uses [uv](https://docs.astral.sh/uv/) (`uvx`), which fetches Python 3.10+ if you lack it. Without uv, run `pip install git+https://github.com/Esspry-LLC/mentionscope` and use `mentionscope mcp` as the command instead.

<!-- mcp-name: io.github.Esspry-LLC/mentionscope -->

| Agent | Skill | MCP server (tools) |
|---|---|---|
| Claude Code | `/plugin marketplace add Esspry-LLC/mentionscope`, then `/plugin install mentionscope@esspry` (installs both) | included in the plugin; or only the server: `claude mcp add mentionscope -- uvx --from git+https://github.com/Esspry-LLC/mentionscope mentionscope mcp` |
| Claude Desktop | n/a | add to `claude_desktop_config.json` (snippet below), restart |
| Codex | `codex plugin marketplace add Esspry-LLC/mentionscope` | `codex mcp add mentionscope -- uvx --from git+https://github.com/Esspry-LLC/mentionscope mentionscope mcp`, then raise `tool_timeout_sec` (below) |
| Gemini CLI | included in the extension | `gemini extensions install https://github.com/Esspry-LLC/mentionscope` (installs skill context and server) |
| Cursor | `npx skills add Esspry-LLC/mentionscope` | paste the link below into your browser address bar or the JSON below into `~/.cursor/mcp.json` |
| VS Code Copilot | `npx skills add Esspry-LLC/mentionscope` | [Install in VS Code](https://vscode.dev/redirect?url=vscode%3Amcp%2Finstall%3F%257B%2522name%2522%253A%2522mentionscope%2522%252C%2522type%2522%253A%2522stdio%2522%252C%2522command%2522%253A%2522uvx%2522%252C%2522args%2522%253A%255B%2522--from%2522%252C%2522git%252Bhttps%253A%252F%252Fgithub.com%252FEsspry-LLC%252Fmentionscope%2522%252C%2522mentionscope%2522%252C%2522mcp%2522%255D%257D), or `code --add-mcp '{"name":"mentionscope","type":"stdio","command":"uvx","args":["--from","git+https://github.com/Esspry-LLC/mentionscope","mentionscope","mcp"]}'` |
| Windsurf | `npx skills add Esspry-LLC/mentionscope` | add the JSON below to `~/.codeium/windsurf/mcp_config.json` and refresh |
| Cline | `npx skills add Esspry-LLC/mentionscope` | add the JSON below under Cline's MCP servers settings |
| Any other agent that reads Agent Skills | `npx skills add Esspry-LLC/mentionscope`, or copy `skills/mentionscope/` into its skills folder | any client that can start a stdio MCP server |

The server entry for every JSON-configured client (Claude Desktop, Cursor, Windsurf, Cline) is the same:

```json
{
  "mcpServers": {
    "mentionscope": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/Esspry-LLC/mentionscope", "mentionscope", "mcp"]
    }
  }
}
```

Cursor one-click link (not clickable on GitHub; copy it into a browser or Cursor):

```
cursor://anysphere.cursor-deeplink/mcp/install?name=mentionscope&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyItLWZyb20iLCJnaXQraHR0cHM6Ly9naXRodWIuY29tL0Vzc3ByeS1MTEMvbWVudGlvbnNjb3BlIiwibWVudGlvbnNjb3BlIiwibWNwIl19
```

Claude Desktop reads it from `%APPDATA%\Claude\claude_desktop_config.json` on Windows and `~/Library/Application Support/Claude/claude_desktop_config.json` on macOS. Add keys for measuring with an `"env": {"OPENROUTER_API_KEY": "..."}` block, or better, set them in your system environment. For VS Code, the same server in `.vscode/mcp.json` uses a top-level `servers` key and `"type": "stdio"`.

**Codex** waits 60 seconds per tool call by default and `pages` on a big site can take longer, so raise it in `~/.codex/config.toml`:

```toml
[mcp_servers.mentionscope]
command = "uvx"
args = ["--from", "git+https://github.com/Esspry-LLC/mentionscope", "mentionscope", "mcp"]
startup_timeout_sec = 30
tool_timeout_sec = 300
```

`visibility_start` returns a job id at once and runs in the background, so a long measurement never hits a timeout; poll `visibility_status`, then call `visibility_report`.

The MCP tools only read and write inside the folder the server was started in (or `MENTIONSCOPE_MCP_ROOT`, which only you set): result files must end in `.jsonl`, and an existing file is appended to only if it is already a mentionscope results file. The first start through `uvx` builds the package, which can take a few seconds; check `/mcp` (Claude Code) if the tools are not there yet.

Then ask it something like "Does ChatGPT recommend acme-plumbing.com for emergency plumbers in Boston? Estimate the cost first."

## How it compares

There are good GEO tools already. Pick by what you need:

| You want | Look at |
|---|---|
| A dashboard your team checks every day, many engines, sentiment | [elmo](https://github.com/elmohq/elmo) (web app, Docker and Postgres) |
| A broad static audit with many content checks, an MCP server and a GitHub Action | [geo-optimizer-skill](https://github.com/Auriti-Labs/geo-optimizer-skill) |
| A full SEO suite for Claude Code with a GEO sub-skill | [claude-seo](https://github.com/AgriciDaniel/claude-seo) |
| Measured AI visibility from one command, with honest statistics and a spending cap | mentionscope |

What mentionscope is built around:
- **Statistics you can defend.** Wilson 95% intervals on every rate, a small-sample warning, repeat runs, and a two-proportion test on before/after so a lucky run is not sold as progress.
- **Cost control.** `--estimate` prices the exact run from OpenRouter's public list before anything is spent, `--budget` is a cap (see below), and a rerun resumes without paying twice.
- **The buyer's questions, not yours.** A question builder (services, places, intents, problems, narrow audiences, competitors; English and Turkish), and a headline that leaves out questions naming the brand.
- **Any script.** Brand matching works for Arabic, Chinese, Cyrillic and accented Latin names.
- **Nothing to run but Python.** No database, no Docker, no Node.

## The loop

**1. Scan: can AI crawlers read the site at all?**

```
mentionscope scan acme.com
mentionscope scan --file domains.txt --format csv > results.csv
```

Three HTTP requests per site, free, no key. It checks:

- llms.txt at the site root (an HTML page served at that address doesn't count)
- JSON-LD schema: present, more than generic WebSite/WebPage, a business entity, answer-type markup (FAQ, Service, Product, Article), sameAs links
- robots.txt for 11 AI crawlers (GPTBot, OAI-SearchBot, ChatGPT-User, PerplexityBot, ClaudeBot, Google-Extended and others), parsed by the RFC 9309 rules, including `User-agent: *`
- robots.txt for Googlebot and Bingbot too: Google's AI Overviews come from Google's index and ChatGPT search leans on Bing's, so blocking either hides you from AI answers as well
- a last-updated date (dateModified, `<time>`, or a visible "Updated" line)
- whether the raw HTML has real text or is an empty JavaScript shell
- the basics: title, description, H1, canonical, lang, Open Graph

Output is a readiness score from 0 to 100 and the list of failed checks. A homepage that answers 403 or 429 is reported as a bot wall, and robots.txt is still checked. Exit code: 0 when at least one site could be read, 1 when every site was unreachable (so scripts can tell), 2 for bad usage. Internationalised domains such as `bücher.de` work; they are shown in readable form and requested in punycode.

**Pages: are the pages worth quoting?** `scan` checks the doorway. `pages` reads the rooms.

```
mentionscope pages acme.com --limit 10
mentionscope pages acme.com --limit 20 --format md > audit.md
```

It finds pages from the sitemap (or the homepage links if there is none), spreads the pick across sections of the site, and scores each page from 0 to 100 on habits that make a page easy for an AI answer to quote: a direct 20-80 word opening answer, question-style headings, numbers, quotations, links out to sources, lists and tables, JSON-LD type, author, date and clean headings. You get one line per page, a site summary, and a fix list with the biggest wins first, naming the pages. `--format md` is a report you can send as is; `--format json` has every raw measurement. Pages are read up to 5 MB; a larger page is marked `truncated: true` and listed as not scored, because a cut-off page would fail checks that could not be evaluated. Give `pages` a domain or an HTML page URL: a robots.txt, sitemap or PDF URL is refused with exit code 2 instead of silently auditing the site root. The weights are heuristics, and the evidence behind them is mixed: a lab study (Aggarwal et al., KDD 2024) found quotations and statistics raised visibility, while a 2026 field study of 440 real AI answers found them neutral or slightly negative, with freshness and question-style headings helping. So the score leans on direct answers, dates and headings, and you should measure the effect of any change with `visibility`. See [Evidence](#evidence).

**2. Questions: what do buyers actually ask?**

```
mentionscope questions --service "emergency plumber" --place Boston --place Cambridge --out q.txt
```

Buyers don't type your brand name. They type "who is the best emergency plumber in Boston". This expands services × places × intents (best, trust, need, price, compare) into plain questions, in English or Turkish. Add the other kinds of question buyers ask:

```
mentionscope questions --service "accounting app" --brand Ledgerly --competitor QuickBooks \
    --problem "track cafe expenses" --audience cafes --out q.txt
```

`--brand` adds "Ledgerly reviews" and "is Ledgerly reliable?", `--competitor` adds "QuickBooks or Ledgerly?", `--problem` adds "how do I track cafe expenses?", and `--audience` adds narrow questions such as "best accounting app for cafes". Narrow questions have fewer competing answers, so they are the easiest place to start winning.

Edit the file by hand afterwards: delete anything a buyer would never ask, and add the questions your sales team hears every week.

**3. Measure: do AI models recommend you?**

```
mentionscope visibility --brand "Acme Plumbing" --domain acme.com --questions q.txt --estimate
export OPENROUTER_API_KEY=...          # Windows PowerShell: $env:OPENROUTER_API_KEY="..."
mentionscope visibility --brand "Acme Plumbing" --alias "Acme Plumbers" --domain acme.com \
    --questions q.txt --budget 3 --out before.jsonl
```

The key comes from the `OPENROUTER_API_KEY` environment variable (other providers use their own, see [Providers](#providers)); on Windows, a key saved with `setx` is also found in the user environment (registry), so a new terminal is not needed. mentionscope never writes or prints it.

Each question goes to each model and is recorded: are you named, at what rank, who is named instead, and (in live mode) which websites the model read. The report keeps questions that contain your brand name apart from the rest, because those are easy to win and would make the headline number look better than it is. Use `--estimate` first: it prices the run from OpenRouter's public price list without needing a key.

| `--models` | What it does | Rough cost, 100 questions |
|---|---|---|
| `default` | 7 models from different vendors answer from what they know (`list` mode) | about 0.10 USD |
| `live` | 4 models search the web like a real user, and a small model extracts the names (`live` mode) | about 5 USD |
| `free` | every free model on OpenRouter right now | 0 USD, subject to OpenRouter's daily free limits |
| `a/x,b/y` | any OpenRouter model ids | see `--estimate` |

One answer is one coin flip. Ask each question several times and mentionscope can tell you how often you are named, with a margin of error:

```
mentionscope visibility --brand "Acme Plumbing" --domain acme.com --questions q.txt --runs 5 --json summary.json
```

`--runs 5` asks every model every question 5 times (cost scales with it, and `--estimate` includes it). The report then shows rates like "34% (95% CI 22-48%, n=50)", your share of all names listed, the competitors named most often with their average position, and the questions where you appear in some runs but not all. Fewer than 30 samples gets a warning that the interval is wide, and a per-model rate on fewer than 30 samples is marked with `*`. `--json summary.json` writes the same numbers for other tools to read. Older results files without repeat numbers still work.

Budget cap: before each call mentionscope checks that money spent plus the price ceilings of every call in flight plus this one still fits `--budget`. Each call is reserved at its model's price ceiling (twice the price-list estimate, raised to the highest cost seen for that model), and the run stops before the next call could cross the budget; the only possible overshoot is a call that costs more than its model's ceiling, which includes the first call of a model when no price list is available. The price list is OpenRouter's public one (the same data `--estimate` uses); without it, each model's first call runs alone. A call that reports no cost is assumed to cost its ceiling, and a model that never reports a cost is stopped after its first call, because no budget can cap it. Runs resume where they left off when you run the same command again, so you never pay twice for the same answer. Answers don't depend on the brand, so `--report` on the same file works for any brand, including your competitors.

### Providers

OpenRouter stays the default: one key reaches every vendor. You can also use your own vendor keys, or a model running on your machine, with no OpenRouter account. Give `--models` ids as `provider:model`; a bare id or `openrouter:<id>` goes to OpenRouter as before.

| Prefix | Key (environment variable) | Notes |
|---|---|---|
| none, `openrouter:` | `OPENROUTER_API_KEY` | default; live (web-search) mode works here |
| `openai:` | `OPENAI_API_KEY` | `openai:gpt-x` |
| `anthropic:` | `ANTHROPIC_API_KEY` | native Messages API |
| `gemini:` | `GEMINI_API_KEY` or `GOOGLE_API_KEY` | Google's OpenAI-compatible endpoint |
| `perplexity:` | `PERPLEXITY_API_KEY` | Sonar searches the web itself: works in live mode, cited sites are recorded |
| `xai:` `deepseek:` `groq:` `mistral:` | `XAI_API_KEY` `DEEPSEEK_API_KEY` `GROQ_API_KEY` `MISTRAL_API_KEY` | OpenAI-compatible endpoints |
| `local:` | none | OpenAI-compatible server at `MENTIONSCOPE_LOCAL_URL`, default `http://localhost:11434/v1` (Ollama; LM Studio is `http://localhost:1234/v1`). Always 0 USD |

```
mentionscope visibility --brand "Acme Plumbing" --questions q.txt --models local:llama3.2:3b
mentionscope visibility --brand "Acme Plumbing" --questions q.txt --models openai:gpt-x,anthropic:claude-x --budget 2
mentionscope visibility --brand "Acme Plumbing" --questions q.txt --models groq:llama-x --price groq:llama-x=0.05,0.08
```

Direct providers work in `list` mode. Live mode (web search) works with OpenRouter models and `perplexity:`; any other direct model in live mode stops with a plain message. In live mode a direct model also extracts the names from its own answer, so answer text goes only to the providers you named. To use another model for that step, pass `--extract-model` (for example `--extract-model openrouter:deepseek/deepseek-v4.1-flash-1214`); answer text then goes to that provider and its key is read. If a model is too expensive for what is left of `--budget`, the run says so by name instead of skipping it silently. A local server that is not running is reported with its URL (`MENTIONSCOPE_LOCAL_URL`), and the run exits with code 2 if nothing could be reached.

Cost and `--budget` work the same way: cost is the token usage the API returns times the price per token. Prices come from OpenRouter's public price list (`openai:gpt-x` is looked up as `openai/gpt-x`, no key needed), and `--price MODEL=IN,OUT` (USD per 1 million input and output tokens, repeatable) overrides it or fills a gap. A direct model with no known price is refused, with exit code 2, rather than run without a cap; `--estimate` shows it as "no price known". Local models are free and need no price.

API answers can differ from what a logged-in user sees in the ChatGPT app, Claude app or Gemini app.

**4. Fix: the files you can change today**

```
mentionscope fix facts.json --out geo-fixes
```

From a facts file you fill in (run `mentionscope fix --example > facts.json` for a filled-in one, also in [mentionscope/data/facts.example.json](mentionscope/data/facts.example.json)), this writes `llms.txt`, a JSON-LD graph (your business entity, its services, an FAQPage) and a robots.txt block that explicitly allows the same 11 AI crawlers `scan` checks. Nothing is invented: a field you leave out is left out of the output.

**5. Re-measure and compare**

```
mentionscope visibility --brand "Acme Plumbing" --domain acme.com --questions q.txt --out after.jsonl
mentionscope visibility --brand "Acme Plumbing" --out after.jsonl --compare before.jsonl
```

The comparison only counts model + question pairs that appear in both runs, so the numbers compare like with like. For the headline and for each model it shows both rates with their intervals, the change in points, and a significance test. A change is labeled "real change (p<0.05)" or "within noise", so a lucky run is not reported as progress.

## What this does not do

Site files are the part you control, but they are not the whole job. Models name the businesses that other sites talk about, so review platforms, directories, press, comparison articles and your own answer-ready pages count for more than any schema tag. mentionscope shows you where you stand and which sites the models read. It cannot earn you those mentions.

A mention is counted as a mention. mentionscope doesn't judge tone, so "avoid Acme" and "try Acme" both count. Read the stored answers before quoting a number to anyone.

AI answers change from run to run and from day to day. One run is a sample. Track the same question set over several runs before reading anything into a trend.

## Evidence

- Aggarwal et al., "GEO: Generative Engine Optimization", KDD 2024, [arXiv:2311.09735](https://arxiv.org/abs/2311.09735). In a lab benchmark, adding quotations, statistics and cited sources raised visibility in generative answers by up to 40%.
- Cognova, [a study of 440 AI answers](https://cognovaai.com/insights/what-makes-ai-cite-a-page-a-study-of-440-ai-answers) (2026). In live ChatGPT, AI Overviews and Gemini answers, statistics had no effect and quotations a slightly negative one. Freshness and question-style headings helped.

The two disagree. That is the reason mentionscope measures before and after instead of trusting a checklist.

## Develop

```
python -m unittest discover -s tests
```

All checks and the measurement loop run offline in the tests against fake answers, so no key or network is needed. See [PRIVACY.md](PRIVACY.md) for what leaves your machine, and [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

## Want it done for you?

ESSPRY runs GEO as a monthly service with mentionscope, for businesses and for agencies (reports under the agency's name): the measurement, the fixes, the content and the outside mentions, with a before/after report each month. https://esspryllc.com

MIT licensed.
