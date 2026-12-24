# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [0.4.0] - 2026-12-24

OpenRouter is no longer required for `visibility`.

### Added
- **Direct providers and local models.** `--models` takes `provider:model` ids: `openai:`, `anthropic:` (native Messages API), `gemini:`, `perplexity:`, `xai:`, `deepseek:`, `groq:`, `mistral:` and `local:` (any OpenAI-compatible server at `MENTIONSCOPE_LOCAL_URL`, default Ollama's `http://localhost:11434/v1`; cost always 0). A bare id or `openrouter:<id>` goes to OpenRouter exactly as before, and it stays the default.
- Keys come only from each provider's environment variable (plus the Windows user-environment fallback). A missing key stops the run with a plain message naming the variable and exit code 2.
- Cost and `--budget` work for direct providers: token usage from the response times the price per token. Prices come from OpenRouter's public list (`openai:gpt-x` is looked up as `openai/gpt-x`). New `--price MODEL=IN,OUT` (USD per 1M tokens, repeatable) overrides it or fills gaps; a direct model with no known price is refused (exit 2). `--estimate` covers direct models.
- Live mode works with `perplexity:` (its citations are recorded as cited sites) and OpenRouter models; other direct models in live mode stop with a plain message.
- Results records carry a `provider` field; files without it count as OpenRouter. `--json` summaries add `by_provider`. The resume key is unchanged.
- 401/403 stop only that provider and the rest go on; 402 or an insufficient-quota answer (also sent as 429 or 400 by some vendors) stops the run and keeps what was paid for.

- **MCP server.** `mentionscope mcp` is a stdio MCP server with no dependencies, speaking protocol 2025-11-25 (initialize) and 2026-07-28 (stateless, `_meta`, `server/discover`). Tools: `scan`, `pages`, `questions`, `fix`, `estimate`, `visibility_start`, `visibility_status`, `visibility_report`, `compare`, each with a JSON Schema and read-only, open-world and destructive hints. `visibility_start` needs `confirm_spend=true` and `budget_usd`, runs in the background and returns a job id so no client timeout is hit; `fix` refuses to overwrite files unless `overwrite=true`. Keys come from the environment only.
- **Packages for every major agent.** The Claude Code plugin now bundles the MCP server; a Codex plugin manifest (`plugin.json`, `.agents/plugins/marketplace.json`) that installs the skill (add the tools with `codex mcp add`, see the README); a Gemini CLI extension (`gemini-extension.json`, `GEMINI.md`); install snippets and deeplinks for Claude Desktop, Cursor, VS Code, Windsurf and Cline in the README; `server.json` and a manual GitHub Actions workflow for the official MCP Registry (publishing also needs the package on PyPI). README, SKILL.md and SECURITY.md describe it.

- `--extract-model MODEL` (MCP: `extract_model`) for live mode. Without it a direct provider extracts names with its own model, so answer text and keys stay with the providers you named.
- MCP file access is limited to the server's working folder (or `MENTIONSCOPE_MCP_ROOT`): no `..`, no paths outside it; results files must end in `.jsonl`, and an existing file is appended to only if it is already a mentionscope results file.
- A model that is too expensive for the remaining budget is named in a warning instead of being skipped silently. A local server that is down is reported with its URL, and the run exits 2 if nothing was reachable.

### Changed
- Build backend is hatchling (runtime stays dependency-free). `uvx --from <folder>` no longer writes `build/` or `*.egg-info` into the folder; the wheel and sdist still carry `mentionscope/data/facts.example.json`.
- On a 400, OpenAI models keep `max_completion_tokens` and the retry drops only `temperature`; Anthropic models that refuse `temperature` get one retry without it. JSON-RPC requests with a null or boolean id are rejected as invalid.
- The price-list download uses a 20-second timeout, so a stalled network no longer holds up `estimate` for two minutes.
- Python 3.10 or newer (3.9 reached end of life). CI runs 3.10 to 3.14 on Linux and 3.12 and 3.14 on Windows.
- A missing key, an unknown model prefix or a bad `--price` now exits with code 2 (was 1 for the missing key).

## [0.3.1] - 2026-12-24

Fixes from an independent QA pass.

### Fixed
- **Budget is now a real cap.** Every model gets a price ceiling: twice its estimate from OpenRouter's public price list (the data `--estimate` uses), raised to the highest cost seen for it. A call only starts when money spent plus the ceilings of the calls in flight plus its own ceiling fits `--budget`; without a price list each model's first call runs alone. Before, up to `--workers` calls could pass the budget, and mixed cheap and dear models could spend several times the budget. The guarantee: each call is reserved at its model's price ceiling (twice the price-list estimate, raised to the highest cost seen for that model), and the run stops before the next call could cross the budget; the only possible overshoot is a call that costs more than its model's ceiling, which includes the first call of a model when no price list is available. A call that reports no cost is assumed to cost its ceiling; a model that never reports a cost is stopped after its first call. README, SKILL.md and SECURITY.md say exactly this instead of "hard budget cap".
- Questions that name the brand no longer leak into the per-model Answers / Top 3 / Mentioned / Absent columns or the before/after tier table and Newly named / No longer named lists. Everything outside the labeled branded block is unbranded only.
- `pages` reads up to 5 MB per page (was 600 KB, which scored big pages such as theguardian.com/europe as empty). A page still larger than that is marked `truncated: true`, reported as not scored in table, md and json output, and left out of the fix list, instead of failing checks that could not be evaluated. `scan` reads the homepage up to 5 MB too.
- Internationalised domain names (bücher.de, президент.рф) work in `scan` and `pages`: hosts are sent as punycode, paths and queries are percent-encoded, output shows the readable name.
- Client name removed from a docstring and a test; the accent test now uses "Café Média, Inc.".
- No more `ResourceWarning` on Python 3.14: HTTP error responses are closed.

### Changed
- `fix` writes an Allow rule for the same 11 AI crawlers `scan` checks (it wrote 7); one shared list.
- `scan` exits 1 when every target was unreachable (0 when at least one was read).
- A rate on fewer than 30 samples is marked `*` per model too, with one explanation under the table.
- `pages` given a robots.txt, sitemap, PDF or other non-HTML URL stops with a plain message and exit code 2 instead of silently auditing the site root.
- A page URL given to `pages` is always audited first, so `--limit 1` audits it and not the homepage.
- Human output shows readable URLs (bücher.de, ä) instead of punycode and %XX; JSON and requests keep the encoded form.
- The User-Agent carries the real version. A missing results file is reported once, not twice.
- "from 1 models" reads "from 1 model".

### Added
- `scan` marks a homepage over 5 MB as truncated (field in json, a column in csv, a note in table and md) and skips the page-content checks, as `pages` does.
- `mentionscope fix --example` prints an example facts file; the file now ships inside the package (`mentionscope/data/facts.example.json`).
- SKILL.md `compatibility` field. SECURITY.md covers every command, API key handling (including the Windows registry fallback) and the budget. README notes the Windows registry fallback.

## [0.3.0] - 2026-12-24

### Changed
- Renamed from `geoscan` to `mentionscope`. The old name is taken on PyPI and on GitHub by unrelated geospatial projects. The command, the package and the repository are now `mentionscope`.
- `pages` weights lean on the signals that lab and field studies agree on (a direct answer, a date, question-style headings). Statistics and quotations, which a 2026 field study found neutral or slightly negative, count for less.


### Added (measurement rigor and page audit)
- `mentionscope pages <domain-or-url> [--limit 1-50] [--format table|json|md] [--workers N]`: multi-page citability audit. Finds pages through robots.txt and sitemaps (index files and gzip handled, same host only, spread across site sections), measures answer-first openings, question headings, statistics, quotations, outbound citations, lists/tables, JSON-LD types, author and date signals and heading structure, and prints per-page scores, a site summary and a ranked fix list.
- `visibility --runs N`: ask every model every question N times. Results carry a `run` number; resume and `--estimate` account for it.
- Visibility reports show mention rates with Wilson 95% intervals (headline, branded questions, per model), mean position, share of voice, top competitors with average position, unstable questions across runs, and in live mode the citation share of your own domain. A short note appears when the headline sample is under 30.
- `visibility --compare` shows before/after rates with intervals, the change in points and a two-proportion z-test, labeled "real change (p<0.05)" or "within noise".
- `visibility --json PATH` writes the summary (or the comparison) as JSON.
- Old results files without `run` still load, summarize and compare (their records count as run 0).

### Fixed
- robots.txt is parsed by RFC 9309 groups: stacked `User-agent` lines, `User-agent: *` fallback, comments, `/*` patterns and Allow/Disallow precedence. Sites such as cnn.com and theguardian.com were wrongly reported as open to AI crawlers.
- Brand names in any script (Arabic, Chinese, Cyrillic, Polish, German ß) now match; before, non-Latin names silently matched nothing.
- A results file shared by two brands no longer reports one brand's ranks for the other. Ranks are recomputed from the stored answers for the brand being reported.
- `scan` on a URL with a path or query now reads llms.txt and robots.txt from the site root, follows redirects to the final host, and handles upper-case schemes.
- A 401/403/429/503 homepage is reported as a bot wall, not a verdict, and robots.txt is still checked. An HTML page served at /robots.txt is no longer taken as a robots file.
- Small static pages are no longer called "JS-rendered"; short real titles such as "Wikipedia" pass.
- Budget is checked after every call, so a run overshoots by at most the calls already in flight. On HTTP 402 every answer already paid for is saved.
- In live mode a failed name-extraction step no longer repeats the paid web search.
- Text files written by PowerShell (UTF-16 or BOM) and non-UTF-8 code pages are read correctly; output is UTF-8 everywhere, so Arabic or Chinese results never crash a Windows console.
- JSON-LD output escapes `<`, `>` and `&`, so no facts value can close or confuse the script block. llms.txt escapes markdown and drops non-http links.
- Plain error messages instead of tracebacks for missing files, bad JSON, wrong facts shapes and unknown commands. A typo such as `mentionscope vizibility` is no longer scanned as a domain.

### Added
- `scan` checks Googlebot and Bingbot access (AI Overviews and ChatGPT search rely on those indexes) and looks for a last-updated date.
- `questions --brand / --competitor / --problem / --audience`: review, "X or you?", problem and narrow-audience questions, English and Turkish (Turkish question particle follows vowel harmony).
- The visibility report keeps questions that name the brand apart from the headline number.
- `fix` writes `dateModified` when the facts file has `updated`.
- `mentionscope --version`, `questions --out`, a warning for very short brand names, a `cost_unknown` flag when OpenRouter does not report a price.
- Question templates without a place read naturally ("which plumber has the best reviews?"), with "a"/"an" handled.

## [0.2.0] - 2026-12-24

### Added
- `visibility`: ask OpenRouter models buyer questions and record rank, competitors named instead, and sites the web-search models read. List and live modes, budget cap, resume.
- `questions`: services x places x intents, English and Turkish.
- `fix`: llms.txt, JSON-LD graph and an AI-crawler robots.txt block from a facts file.
- `visibility --compare` for before/after.

## [0.1.0] - 2026-12-24

### Added
- `scan`: AI-crawler readiness checks and a 0-100 readiness score.
