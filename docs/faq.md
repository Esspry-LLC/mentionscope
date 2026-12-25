# FAQ

## Does it cost anything?

The tool is free (MIT). `scan`, `pages`, `questions`, `fix`, `doctor` and `visibility --estimate` spend nothing and need no key. A real `visibility` run uses model APIs that your provider bills you for, capped by `--budget`. The rough figures for 100 questions are about 0.10 USD for the `default` preset and about 5 USD for `live`. `--estimate` prices your exact run first. Local models cost nothing.

## Does it send my brand name to the AI models?

Only inside a question that contains it. mentionscope never adds the brand to the prompt, and the brand name, aliases and domain are matched against the answers afterwards on your machine. But a question is sent word for word, so a question that names your brand sends the name to the provider. `questions --brand` generates such questions on purpose (review and comparison questions such as "Acme reviews" or "Rival or Acme?"). Leave `--brand` out, or delete those lines, if you do not want the name sent. See [Methodology](methodology.md).

## What leaves my machine?

Public pages from the sites you scan, your questions to the providers you pick, and a request for OpenRouter's public price list. Nothing goes to ESSPRY. See [PRIVACY.md](../PRIVACY.md).

## Why are questions that name my brand reported separately?

They are easy to win, because the question already says who you are. Mixed into the headline they would make the number look better than it is.

## How many repeats do I need?

`--runs 3` is a sensible start. Below 30 samples behind a rate, the interval is wide and the report says so. More questions help as much as more repeats, since samples come from both.

## What does "within noise" mean?

The before/after difference is the size that repeated runs of the same thing could produce by chance, at the 0.05 level. It is not evidence that nothing changed. With few samples only large changes show up as real. See [Methodology](methodology.md#before-and-after).

## Is the ChatGPT app answer the same as the API answer?

Not always. Apps add memory, personalization, location and their own search layers. The tool measures API answers. Treat the result as a sample, and see the limitations in [Methodology](methodology.md#limitations).

## Why is my scan score low on a fine-looking site?

The score counts machine-readable things a browser hides: `llms.txt`, JSON-LD, `robots.txt` rules for AI crawlers, a last-updated date and whether the raw HTML has text. A site can look excellent and lack all of them. [Scoring](scoring.md) lists each check.

## Does adding llms.txt or schema make AI recommend me?

mentionscope does not claim that. It checks for these files because they are cheap and often recommended, and `fix` writes them from your facts. Whether a change moves the answers is something to measure with `visibility` before and after.

## Does a high pages score mean I will be quoted?

No. It means the pages have the properties that make quoting easy. The evidence for individual checks is mixed, which [Scoring](scoring.md#evidence) explains.

## Can I use it in CI?

Yes. `--fail-under` and the GitHub Action are described in [Using it in CI](ci.md).

## Does it work with my AI agent?

It ships a skill and an MCP server for Claude Code, Claude Desktop, Codex, Gemini CLI, Cursor, VS Code, Windsurf and Cline. The README has the setup for each. The tools are listed in the [MCP reference](mcp.md).

## Can it spend money by accident through an agent?

The MCP tool `visibility_start` refuses to run without `confirm_spend=true` and a `budget_usd`, and its description tells the agent to call `estimate` first and get your yes. Keys are never accepted as arguments. The MCP annotations mark the tool as not read-only and open world, so clients that honour them ask before running it.

## Which languages are supported?

Brand matching works for any script, including Arabic, Chinese, Cyrillic and accented Latin. The question builder writes English and Turkish. More languages are on the [roadmap](../ROADMAP.md).

## Are the numbers peer reviewed?

The statistics are standard (Wilson score interval, pooled two-proportion z-test) and the formulas are on the [methodology page](methodology.md). The page-check weights are heuristics, and [Scoring](scoring.md#evidence) says where the evidence is mixed.

## Can agencies use it for clients?

Yes. It is MIT licensed. ESSPRY also runs it as a monthly service for businesses and for agencies, with reports under the agency's name: https://esspryllc.com.

## Where do I ask something else?

[GitHub Discussions](https://github.com/Esspry-LLC/mentionscope/discussions) for questions, [issues](https://github.com/Esspry-LLC/mentionscope/issues) for bugs. See [SUPPORT.md](../SUPPORT.md).
