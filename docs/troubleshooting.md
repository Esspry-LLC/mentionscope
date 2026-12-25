# Troubleshooting

Start with `mentionscope doctor`. It prints the version, the Python version, which provider key variables are set (names only), whether the local model server answers and whether `uv` is on your PATH. Include its output when you open an issue.

Exit codes are in the [command reference](cli.md#exit-codes). Anything that stops a run on bad input exits 2 and prints one line starting with `mentionscope:`.

## scan and pages

### `homepage_readable` fails, or the homepage status is 401, 403, 429 or 503

The site has a bot wall that turned mentionscope's client away. The tool reports it as a bot wall, skips the on-page checks and still reads `robots.txt` and `llms.txt`. Bot walls often turn AI crawlers away too, so check the firewall or CDN bot settings. If it only happens from a CI runner, see [Using it in CI](ci.md#things-to-know).

### `reachable` fails and readiness is 0

The homepage could not be fetched: DNS, a refused connection, a timeout (15 seconds) or an HTTP error of 400 or above. Open the URL in a browser from the same machine. `scan` exits 1 when every site was unreachable.

### "truncated"

The page is larger than 5 MB and only the first part was read. `pages` leaves such a page unscored, because checks that could not be evaluated would count against it. `scan` still scores crawler access.

### `server_rendered` fails but the site looks fine in a browser

The checks read the raw HTML, as a crawler that does not run JavaScript would. If the text appears only after scripts run, those crawlers see an empty page. Server-side rendering or pre-rendering fixes it.

### `pages` says "is not an HTML page"

You gave it a `robots.txt`, a sitemap, a PDF or another non-HTML URL. Give a domain or the URL of an HTML page. It exits 2 instead of auditing the site root.

### `pages` reads fewer pages than `--limit`

The site has fewer pages in its sitemap or homepage links, only same-host pages are read, and pages that are not HTML or that failed are listed as skipped.

### An internationalised domain looks odd

Domains such as `bücher.de` work. They are requested in punycode and shown in readable form.

## visibility

### "set OPENROUTER_API_KEY first"

The run needs a key and the variable is empty. Set it in the shell that runs the command (`export` on macOS and Linux, `$env:NAME="..."` in PowerShell). On Windows, a key saved with `setx` is also found in the user environment, so a new terminal is not needed. `doctor` shows which variables are visible. `--estimate` needs no key.

### "no price known for ..."

A direct-provider model has no price in OpenRouter's public list, so `--budget` could not cap it. Pass `--price MODEL=IN,OUT` (USD per 1 million input and output tokens). Exit code 2.

### "... refused the key (HTTP 401)"

The provider rejected the key. That provider's models are skipped and the others go on. If nothing could be measured the run stops with exit code 2.

### "credit ran out or payment is needed"

A 402, or a quota message that some vendors send as 429 or 400. Answers paid so far are saved. Add credit and run the same command again to resume.

### "stopped before the next call could pass the budget"

The cap did its job. Raise `--budget` and rerun the same command to continue where it stopped.

### "... was not run: one call can cost up to X USD, more than the budget left"

That model's price ceiling alone exceeds what is left. Raise the budget or drop the model.

### "reports no cost, so --budget cannot cap it"

The model's API returned no cost, so that model was stopped after its first call. Use another model, or check its spend with the provider.

### "could not fetch OpenRouter's price list"

The public price list was unreachable. The run goes on, but each model's first call runs alone and may pass `--budget`. Try again with a working network, or give `--price` for each model.

### "could not reach the local model server at ..."

Nothing answers at `MENTIONSCOPE_LOCAL_URL` (default `http://localhost:11434/v1`). Start Ollama or LM Studio's local server, pull the model, and check the port. `mentionscope doctor` tests the address.

### The report shows few answers and a high "failed or could not be read" number

Open the results file and look at `error` and `unparsed` in the records. Common causes are HTTP 429 (rate limits; lower `--workers`), a model that does not return the requested JSON, or an `empty answer`. Failed calls are asked again on the next run; `unparsed` ones are kept and excluded.

### A rerun did not ask everything again

By design. A finished answer for the same model, mode, question and run number is never paid for twice. Use a new `--out` file for a fresh measurement, or raise `--runs` to add repeats.

### Different numbers for a competitor

Answers do not depend on the brand, so `--report` on the same file works for any brand. Run `visibility --brand "Rival" --out same-file.jsonl --report`.

### Text files from PowerShell

Question files written by PowerShell 5 (UTF-16 or with a BOM) and non-UTF-8 code pages are read correctly. Output is always UTF-8.

## MCP server

### The tools do not appear in the agent

Check the server is running: `/mcp` in Claude Code, the MCP settings in other clients. The first start through `uvx` builds the package, which can take a few seconds. Without uv, `pip install git+https://github.com/Esspry-LLC/mentionscope@v0.5.1` and use `mentionscope mcp` as the command.

### A tool call times out

`pages` on a large site can run for 30 seconds or more. Codex waits 60 seconds per call by default; raise `tool_timeout_sec` as the README shows. `visibility_start` returns a job id at once and runs in the background, so measurements never hit a timeout.

### "must be inside the server's working folder"

MCP tools read and write only inside the folder the server was started in, or `MENTIONSCOPE_MCP_ROOT`. Use a relative path such as `results/run1.jsonl`. Result files must end in `.jsonl`, and an existing file is appended to only if it is already a mentionscope results file.

### "resolves to ... an address on a private or local network"

The MCP `scan` and `pages` tools refuse localhost and private addresses unless the server was started with `MENTIONSCOPE_MCP_ALLOW_PRIVATE=1`. The command line has no such limit: `mentionscope scan 192.168.1.20` works.

### "confirm_spend must be true"

`visibility_start` spends money and refuses to run without `confirm_spend=true` and a `budget_usd`. The agent should call `estimate` first and get your agreement to the cost.

### "unknown job_id"

Jobs live only while the server runs. After a restart, read an earlier run with `visibility_report` and its results file.

## Still stuck

Ask in [GitHub Discussions](https://github.com/Esspry-LLC/mentionscope/discussions) or open an [issue](https://github.com/Esspry-LLC/mentionscope/issues) with the `doctor` output and the command you ran. Leave keys out. See [SUPPORT.md](../SUPPORT.md).
