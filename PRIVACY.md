# Privacy

mentionscope runs on your own computer. ESSPRY does not run a server for it and collects nothing: no telemetry, no analytics, no accounts.

What leaves your machine, and only when you run a command that needs it:

- **Sites you scan or audit.** `scan` and `pages` fetch public pages, robots.txt, llms.txt and sitemaps from the sites you name, like a browser would.
- **Questions you measure.** `visibility` sends your questions to the AI providers you choose (OpenRouter, OpenAI, Anthropic, Google, Perplexity and others, or a model on your own machine), using your own keys. Those providers' terms and privacy policies apply to what you send them.
- **Public price list.** Cost estimates and budget ceilings use OpenRouter's public model list (https://openrouter.ai/api/v1/models). No key is sent with that request.

Keys are read from environment variables (and, on Windows, the user environment in the registry). They are sent only to the provider they belong to and are never written to results files or logs.

Everything mentionscope produces (results, reports, generated files) stays in the folder you choose. A results file holds your questions and the models' answers, and it stays wherever you write it. mentionscope never uploads or syncs it.

mentionscope has no telemetry, no update checks and no crash reports. Tests guard this: they fail if the source names a host that is not on an explicit list, if any command or MCP tool contacts a host other than the one you pointed it at (in the paths the tests run), or if importing a module opens a connection. They are a safety net for reviewers, not a proof against a deliberately hidden change; the details are in the [threat model](docs/threat-model.md).

If you set `MENTIONSCOPE_LOCAL_URL` to an address that is not on your machine, your questions go to that host. mentionscope prints one line on stderr naming it.

The [threat model](docs/threat-model.md) describes what is protected and how.
Questions: open an issue at https://github.com/Esspry-LLC/mentionscope/issues or write to info@esspryllc.com.
