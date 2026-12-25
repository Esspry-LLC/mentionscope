# mentionscope documentation

Start with [Getting started](getting-started.md) if you have not run the tool yet.

| Page | What is in it |
|---|---|
| [Getting started](getting-started.md) | Install, the five-step loop, what costs money and what does not. |
| [Methodology](methodology.md) | How a measurement works: sampling, repeats, confidence intervals, the before/after test, and what the numbers cannot tell you. |
| [Scoring](scoring.md) | Every `scan` and `pages` check, its weight and the reason for it. |
| [Connecting an agent](agents.md) | Setup details for Claude Desktop, Codex, Cursor and the MCP file limits. |
| [Providers](providers.md) | OpenRouter, direct vendor keys and local models; keys, prices and the budget cap. |
| [Using it in CI](ci.md) | The GitHub Action and `--fail-under`. |
| [Output format](output-format.md) | Every field of the results file and the JSON summaries, and what stays stable. |
| [Threat model](threat-model.md) | What is protected, the trust boundaries, the risks at each one and the test that proves each fix. |
| [Troubleshooting](troubleshooting.md) | Messages you may see and what to do about them. |
| [FAQ](faq.md) | Short answers. |
| [Command reference](cli.md) | Every command and option. Generated from the code. |
| [MCP server reference](mcp.md) | Every tool, with its arguments and annotations. Generated from the code. |

The JSON Schemas for the output files are in [`schemas/`](../schemas). Project files: [README](../README.md), [CHANGELOG](../CHANGELOG.md), [ROADMAP](../ROADMAP.md), [CONTRIBUTING](../CONTRIBUTING.md), [SECURITY](../SECURITY.md), [PRIVACY](../PRIVACY.md), [SUPPORT](../SUPPORT.md).

`cli.md` and `mcp.md` are written by `scripts/gen_docs.py`. Change the code and run the script, not the pages.
