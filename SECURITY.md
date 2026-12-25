# Security policy

## Supported versions

Only the latest release gets security fixes.

## Reporting a vulnerability

Email **info@esspryllc.com** with the subject "mentionscope security". Please include steps to reproduce. Don't open a public issue for security problems.

We aim to reply within 5 working days and to ship a fix or a clear plan within 30 days.

## What mentionscope does with your data

**Network requests, by command**

- `scan` makes plain GET requests to the site you name: the homepage, `/llms.txt` and `/robots.txt`.
- `pages` makes plain GET requests to the site you name: `/robots.txt`, its sitemap files (an index and up to 5 child sitemaps), the homepage and up to `--limit` (at most 50) of its pages, with 4 parallel fetches by default. Pages are read up to 5 MB each. Pages are only audited on the host you named; sitemap files that its robots.txt lists are fetched from wherever they point.
- `questions` and `fix` make no network requests; they only read and write local files.
- `visibility` downloads OpenRouter's public model price list (a plain GET, no key sent) to price a run: for `--estimate`, for `--models free`, and for any measuring run that includes an OpenRouter model or a direct model without a `--price`. A run of local models only, or with a `--price` for every direct model, downloads nothing.
- `visibility` (measuring) sends your questions to OpenRouter by default, or to the provider you name in `--models` (OpenAI, Anthropic, Google, Perplexity, xAI, DeepSeek, Groq, Mistral), or to the local server at `MENTIONSCOPE_LOCAL_URL` (default `http://localhost:11434/v1`), under their terms. Results are written only to the local file you name with `--out` (and `--json`).

Fetched web pages are only parsed as text. mentionscope never runs scripts from them.

**API key**

- Each key is read from its own environment variable: `OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` (or `GOOGLE_API_KEY`), `PERPLEXITY_API_KEY`, `XAI_API_KEY`, `DEEPSEEK_API_KEY`, `GROQ_API_KEY`, `MISTRAL_API_KEY`. Only the keys of providers named in `--models` (and in `--extract-model`, if you pass one) are read: a live run with `perplexity:` models never reads `OPENROUTER_API_KEY` unless you opt in. On Windows, if a variable is not set in the session, mentionscope also looks in the current user's environment in the registry (`HKCU\Environment`), where `setx` stores it. Nothing else is read.
- A key is sent only to its own provider's host, in an Authorization header (`x-api-key` for Anthropic). It is never put in a URL, written to disk, printed, or stored in a results file or a log line, and error messages carry only the HTTP status. Don't pass keys on a command line.
- In live mode the answer text is sent to a model that extracts the recommended names. For a direct provider that is the answering model itself, so the text stays with the provider you named. With `--extract-model openrouter:<id>` (or any `provider:model`) you choose another provider, and the text goes there.
- Local models (`local:`) need no key and only talk to the URL you set in `MENTIONSCOPE_LOCAL_URL`.
- No command needs a key except measuring with `visibility`.

**MCP server (`mentionscope mcp`)**

- It is a local process that talks to the AI agent that started it over stdin and stdout (JSON-RPC, one message per line). It opens no network port and nothing on stdout but protocol messages; logs go to stderr.
- Trust boundary: the agent can call its tools with whatever arguments it chooses, and the tools act with your user's rights. `scan` and `pages` fetch the sites you name; `fix` writes three files into the folder given and refuses to overwrite existing ones unless `overwrite=true`; `visibility_report` and `compare` read results files you point them at; `visibility_start` writes a results file and calls model APIs.
- File access is limited to the server's working folder (or `MENTIONSCOPE_MCP_ROOT`, set only by whoever starts the server): paths with `..`, paths outside it and symlinks that leave it are refused for every tool that reads or writes a file. A results file (`out`) must end in `.jsonl`, and an existing file is appended to only if its first line is a mentionscope record.
- `scan` and `pages` only fetch public sites. Every address the host name resolves to is checked, and again at every redirect: loopback (127.0.0.0/8, ::1), private (10/8, 172.16/12, 192.168/16, fc00::/7), link-local (169.254/16, which holds the cloud metadata address 169.254.169.254, and fe80::/10), shared 100.64/10, multicast, reserved and unspecified addresses are refused, and so are non-http(s) schemes. The check cannot stop DNS rebinding (a name that resolves to a public address when checked and to a private one when connected). Whoever starts the server can turn the check off with `MENTIONSCOPE_MCP_ALLOW_PRIVATE=1`, for example to audit a staging site; an agent cannot. The command line (`mentionscope scan`, `pages`) is not restricted, because you type the address yourself.
- Spending needs both `confirm_spend=true` and a `budget_usd`, and the run is capped by the same budget guarantee as the CLI. The tool description tells the agent to show the `estimate` and get your yes first; the server cannot check that you said it, so treat approval of the tool call in your agent as that yes.
- Keys are read only from environment variables (the same list as above). There is no tool argument for a key, so a key never passes through the conversation, and error results never contain request headers or tracebacks.
- Run it only from an agent you trust, and keep API keys scoped to the spend you accept (a provider-side budget limit is the strongest cap).

**Budget**

- `--budget` is a spending cap in USD. Each call is reserved at its model's price ceiling (twice the price-list estimate, raised to the highest cost seen for that model), and the run stops before the next call could cross the budget; the only possible overshoot is a call that costs more than its model's ceiling, which includes the first call of a model when no price list is available. Run `--estimate` first. A model that never reports a cost is stopped after its first call, because no budget can cap it; if only some calls report no cost, they are assumed to cost their ceiling and the run says the budget may be undercounted.
