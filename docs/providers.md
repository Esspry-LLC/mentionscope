# Providers

`mentionscope visibility` can send questions to [OpenRouter](https://openrouter.ai) (the default, one key reaches many vendors), straight to a vendor with your own key, or to a model running on your own machine. `scan`, `pages`, `questions`, `fix`, `doctor` and cost estimates need no provider at all.

> Status: the provider adapters follow each vendor's published API documentation and the test suite runs them against recorded fake responses. They have not yet been run end to end against the live services, which is one reason the package is marked alpha. Start with `--estimate` and a small `--budget`, and tell us what you find in an issue.

## Choosing a model

Give `--models` ids as `provider:model`. A bare id, or `openrouter:<id>`, goes to OpenRouter.

| Prefix | Key (environment variable) | Notes |
|---|---|---|
| none, `openrouter:` | `OPENROUTER_API_KEY` | The default. Live (web-search) mode works here. |
| `openai:` | `OPENAI_API_KEY` | `openai:gpt-x` |
| `anthropic:` | `ANTHROPIC_API_KEY` | Native Messages API. |
| `gemini:` | `GEMINI_API_KEY` or `GOOGLE_API_KEY` | Google's OpenAI-compatible endpoint. |
| `perplexity:` | `PERPLEXITY_API_KEY` | Sonar searches the web itself: works in live mode, and the cited sites are recorded. |
| `xai:` `deepseek:` `groq:` `mistral:` | `XAI_API_KEY` `DEEPSEEK_API_KEY` `GROQ_API_KEY` `MISTRAL_API_KEY` | OpenAI-compatible endpoints. |
| `local:` | none | An OpenAI-compatible server at `MENTIONSCOPE_LOCAL_URL`, default `http://localhost:11434/v1` (Ollama). LM Studio is `http://localhost:1234/v1`. Always 0 USD. |

```
mentionscope visibility --brand "Acme Plumbing" --questions q.txt --models local:llama3.2:3b
mentionscope visibility --brand "Acme Plumbing" --questions q.txt --models openai:gpt-x,anthropic:claude-x --budget 2
mentionscope visibility --brand "Acme Plumbing" --questions q.txt --models groq:llama-x --price groq:llama-x=0.05,0.08
```

The model ids above are placeholders. Use the ids your provider lists.

The preset names also work: `default` (7 models from different vendors, list mode, about 0.10 USD for 100 questions), `live` (4 web-search models, about 5 USD for 100 questions) and `free` (every free model on OpenRouter at that moment, 0 USD but subject to OpenRouter's daily free limits). The costs are rough; `--estimate` prices your exact run.

`mentionscope doctor` shows which key variables the tool can see.

## Keys

Keys come from each provider's environment variable and from nowhere else. They are never accepted as an argument, never written to a results file or a log, and sent only to the provider they belong to. On Windows a key saved with `setx` is also found in the user environment (registry), so a new terminal is not needed.

A missing key stops the run with a message that names the variable, and exit code 2. A 401 or 403 stops only that provider and the others go on. A 402, or an insufficient-quota answer (some vendors send it as 429 or 400), stops the run and keeps what was already paid for.

## List mode and live mode

Direct providers work in list mode, where the model answers from what it knows. Live mode needs web search. It works with OpenRouter models and with `perplexity:`; any other direct model in live mode stops with a plain message. [Methodology](methodology.md) describes both modes.

In live mode a second model extracts the recommended names from the answer text. For a direct provider that model is the same one that answered, so answer text goes only to the providers you named. To use another model for that step, pass `--extract-model` (for example `--extract-model openrouter:deepseek/deepseek-v4.1-flash-1214`). The answer text then goes to that provider and its key is read.

## Prices and the budget

Cost is the token usage the API returns times the price per token. For OpenRouter models it is the cost OpenRouter reports. Prices come from OpenRouter's public price list (`openai:gpt-x` is looked up as `openai/gpt-x`; no key is sent with that request). `--price MODEL=IN,OUT` gives USD per 1 million input and output tokens, may be repeated, and overrides the list or fills a gap.

A direct model with no known price is refused with exit code 2, because the budget could not cap it. `--estimate` shows it as "no price known". Local models need no price.

`--budget` works the same for every provider. The exact rule is in [Methodology](methodology.md#budget-ceilings).

## Local models

Start your server, pull a model, then use `local:<model>`. A server that is not running is reported with its URL, the other providers in the run carry on, and the run exits 2 if nothing at all could be reached. `MENTIONSCOPE_LOCAL_URL` must start with `http://` or `https://`. `doctor` checks whether the server answers.

Replies that are not the requested JSON are stored as `unparsed`, left out of the rates and counted in the "failed or could not be read" figure of the report. Check that figure when you try a new model.

## App answers differ

API answers can differ from what a logged-in person sees in the ChatGPT, Claude or Gemini app. See the limitations in [Methodology](methodology.md#limitations). What leaves your machine is described in [PRIVACY.md](../PRIVACY.md).
