# Getting started

mentionscope needs Python 3.10 or newer and nothing else. It has no runtime dependencies.

## Install

```
pip install git+https://github.com/Esspry-LLC/mentionscope@v0.5.1
mentionscope --version
mentionscope doctor
```

`doctor` prints the Python version, which provider key variables are set (names only, never values), whether a local model server answers, and whether `uv` is on your PATH. Paste its output into a bug report.

To run the MCP server for an AI agent without installing anything permanently, use [uv](https://docs.astral.sh/uv/): `uvx --from git+https://github.com/Esspry-LLC/mentionscope@v0.5.1 mentionscope mcp`. The README has the setup for each agent.

## The loop

The tool follows one loop: measure, fix what you control, measure again. The first two steps and the last-but-one cost nothing.

### 1. Can AI crawlers read the site?

```
mentionscope scan acme.com
```

Three HTTP requests per site: the homepage, `/llms.txt` and `/robots.txt`. You get a readiness score from 0 to 100 and the list of failed checks. See [Scoring](scoring.md) for what each check means. Several sites at once: `mentionscope scan --file domains.txt`.

```
mentionscope pages acme.com --limit 10
```

Reads up to 10 pages (from the sitemap, or from homepage links when there is none) and scores how easy each is for an AI answer to quote. The output ends with a fix list, biggest win first.

### 2. Write the questions buyers ask

```
mentionscope questions --service "emergency plumber" --place Boston --out q.txt
```

Buyers do not type your brand name. They ask "who is the best emergency plumber in Boston". The command expands services, places and intents into plain questions. Open `q.txt` and delete what nobody would ask. Add the questions your sales team hears every week.

### 3. Measure

First see what it would cost. This needs no key:

```
mentionscope visibility --brand "Acme Plumbing" --domain acme.com --questions q.txt --estimate
```

Then run it with a cap. The default models go through [OpenRouter](https://openrouter.ai), which needs `OPENROUTER_API_KEY` (other providers are in [Providers](providers.md)):

```
export OPENROUTER_API_KEY=...          # PowerShell: $env:OPENROUTER_API_KEY="..."
mentionscope visibility --brand "Acme Plumbing" --alias "Acme Plumbers" --domain acme.com \
    --questions q.txt --runs 3 --budget 3 --out before.jsonl
```

`--runs 3` asks every model every question three times, which is what lets the report give a margin of error. `--budget 3` stops the run before a call could take it past 3 USD. Run the same command again and it resumes without paying twice for an answer it already has.

The report separates questions that name your brand from the rest. Only the rest count in the headline rate. [Methodology](methodology.md) explains why and what the interval means.

### 4. Fix what you control

```
mentionscope fix --example > facts.json
mentionscope fix facts.json --out geo-fixes
```

Edit `facts.json` to describe the business. The command writes `llms.txt`, a JSON-LD graph and a robots.txt block that allows the same 11 AI crawlers `scan` checks. A field you leave out of the facts is left out of the files. Put the files on the site as the command's closing message says, then run `scan` again.

### 5. Measure again and compare

```
mentionscope visibility --brand "Acme Plumbing" --domain acme.com --questions q.txt --runs 3 --out after.jsonl
mentionscope visibility --brand "Acme Plumbing" --out after.jsonl --compare before.jsonl
```

The comparison counts only the model and question pairs present in both files. Each change is labelled "real change (p<0.05)" or "within noise".

## What costs money

| Command | Cost |
|---|---|
| `scan`, `pages`, `questions`, `fix`, `doctor`, `visibility --estimate`, `visibility --report`, `visibility --compare` | Nothing. `--estimate` downloads OpenRouter's public price list, which needs no account. |
| `visibility` (a real run) | Model API usage, billed by your provider and capped by `--budget`. The one way a run can pass the cap is described under [budget ceilings](methodology.md#budget-ceilings). |

## Next

- Run the checks on every deploy: [Using it in CI](ci.md).
- Let an AI agent drive it: the README's "Use with any agent" section and the [MCP reference](mcp.md).
- Something failed: [Troubleshooting](troubleshooting.md).
