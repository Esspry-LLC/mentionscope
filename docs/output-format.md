# Output format

This page lists every field of the files mentionscope writes for other programs to read. Machine-readable versions of the visibility files are in [`schemas/`](../schemas) (JSON Schema 2020-12), and the test suite checks real outputs against them.

| File | Written by | Schema |
|---|---|---|
| Results file, one JSON object per line (`.jsonl`) | `visibility --out` | [`visibility-record.schema.json`](../schemas/visibility-record.schema.json) |
| Summary JSON | `visibility --json PATH`, MCP `visibility_report` | [`visibility-summary.schema.json`](../schemas/visibility-summary.schema.json) |
| Comparison JSON | `visibility --compare ... --json PATH`, MCP `compare` | [`visibility-compare.schema.json`](../schemas/visibility-compare.schema.json) |
| Scan JSON | `scan --format json` | described below |
| Pages JSON | `pages --format json` | described below |

All files are UTF-8 with LF line endings. Rates and interval bounds are fractions from 0 to 1 in the JSON (the human reports print percentages).

## Stability

mentionscope is at 0.x and marked alpha, so nothing here is frozen forever. What we commit to:

- Fields are added without notice in patch and minor releases. Readers should ignore fields they do not know. The schemas allow extra fields for that reason.
- A field is renamed, removed or given a different meaning only in a minor release while we are below 1.0 (and only in a major release after), and the [CHANGELOG](../CHANGELOG.md) lists it under "Changed" or "Removed" in the same release.
- Results files written by older versions keep loading, summarising and comparing. This held for the fields that appeared later: a record without `run` counts as run 0, and one without `provider` counts as OpenRouter.
- The resume key of a results file (model, mode, question, run) does not change, so a rerun never pays twice for an answer already stored.
- A change to how a number is computed (for example a new matching rule) is a changelog entry, because it can move a trend line.

Pin the mentionscope version in anything that parses these files and read the changelog when you upgrade.

## Results record

One line per answer, appended as the run goes. Fields marked optional appear only in the case described.

| Field | Type | Meaning |
|---|---|---|
| `model` | string | Model id as stored: a bare OpenRouter id, or `provider:model` for a direct provider. |
| `provider` | string, optional | `openrouter`, `openai`, `anthropic`, `gemini`, `perplexity`, `xai`, `deepseek`, `groq`, `mistral` or `local`. Absent in files from before 0.4.0: read as `openrouter`. |
| `mode` | `list` or `live` | How the question was asked. |
| `question` | string | The question text. |
| `brand` | string | The brand the run was started for. Reports recompute everything for the brand being reported. |
| `run` | integer | 0-based repeat number from `--runs`. Absent in files from before 0.3.0: read as 0. |
| `t` | integer | Unix time in seconds when the call started. |
| `cost` | number | USD for this record. |
| `cost_unknown` | boolean, optional | `true` when the API reported no cost; `cost` then undercounts. |
| `answer` | string | The model's full answer. Absent when `error` is set. |
| `names` | array of strings | Names the answer recommends, best first, at most 10. May be empty. Absent when `error` is set. |
| `sources` | array of strings | URLs the model read or cited (live mode). Empty in list mode. |
| `unparsed` | boolean | `true` when a list-mode reply was not the requested JSON. Such a record is kept but left out of every rate. |
| `rank` | integer or null | Rank of the run's brand, 1 for first. `null` when not named. |
| `domain_cited` | boolean | A source URL belongs to the brand's domain. |
| `error` | string, optional | Why the call failed, for example `HTTP 429`, `unreachable` or `empty answer`. Records with an error are not counted and are asked again on resume. |
| `error_detail` | string, optional | With `unreachable`: which local server could not be reached. |
| `extract_error` | string, optional | Live mode: the name-extraction step failed. The answer is kept and the brand is found by text matching. |

## Summary JSON

| Field | Type | Meaning |
|---|---|---|
| `brand` | string | Brand name. |
| `domain` | string | Normalised domain, or empty. |
| `answers` | integer | Usable answers (no error, parsed). |
| `failed` | integer | Records that failed or could not be read. |
| `cost` | number | Total USD in the file. |
| `runs` | integer | Most repeats any model and question pair has. |
| `by_provider` | object | Per provider: `answers` and `cost`. |
| `by_model` | object | Per model: counts of `top3`, `mentioned` and `absent` over unbranded questions. A tier with count 0 may be missing. |
| `questions` | object | Per-question best tier across all models and repeats: counts of `top3`, `mentioned`, `absent`. |
| `question_count` | integer | Distinct questions with at least one usable answer. |
| `unbranded`, `unbranded_count` | object, integer | Same as `questions` and `question_count`, for questions that do not name the brand. |
| `branded`, `branded_count` | object, integer | Same, for questions that name the brand. |
| `headline` | rate object | Mention rate over answers to unbranded questions. The number to quote. |
| `branded_rate` | rate object | Mention rate over answers to branded questions. |
| `model_rates` | object | A rate object per model, unbranded questions only. |
| `share_of_voice` | object | `brand_samples` (unbranded answers naming the brand), `names_listed` (all names listed in unbranded answers) and `share` (their quotient, `null` when no names were listed). |
| `top_competitors` | array | Up to 10 objects: `name`, `samples`, `share` (samples over unbranded answers) and `mean_position`. |
| `unstable` | array | Objects `question`, `model`, `mode`, `k`, `n`: the brand appears in `k` of `n` repeats, with 0 < k < n. |
| `citation` | rate object or null | Live mode with a domain: how often the answers cite the brand's own site. |
| `competitors` | array | Up to 20 `[name, count]` pairs, spellings merged. |
| `sources` | array | Up to 20 `[host, answers]` pairs for the sites the web-search models read. |

A **rate object** has `k` (samples naming the brand), `n` (samples), `rate` (`k/n`), `ci_low` and `ci_high` (the 95% Wilson interval) and `mean_position` (average rank when named). With `n` of 0, `rate`, `ci_low`, `ci_high` and `mean_position` are `null`. `mean_position` is `null` when the brand was never named.

## Comparison JSON

| Field | Type | Meaning |
|---|---|---|
| `brand` | string | Brand name. |
| `pairs` | integer | Model, mode and question pairs present in both runs. |
| `unbranded_pairs` | integer | Of those, pairs whose question does not name the brand. |
| `tiers` | object | `before` and `after`, each with counts of `top3`, `mentioned`, `absent` over unbranded pairs (each pair at its best result across repeats). |
| `gained` | array | Pairs not named before and named after: `model`, `mode`, `question`, `rank`. |
| `lost` | array | Pairs named before and not named after: `model`, `mode`, `question`. |
| `headline` | delta object | All models pooled, unbranded questions. |
| `models` | object | A delta object per model. |
| `runs` | object | `before` and `after`: the most repeats per pair on each side. |

A **delta object** has `before` and `after` (rate objects), `change_points` (after minus before, in percentage points, `null` without data), `p_value` (two-sided pooled two-proportion z-test, `null` without data) and `verdict`: `real change (p<0.05)`, `within noise` or `no data`.

When the two runs share no pair, only `brand`, `pairs` and `unbranded_pairs` are present.

## Scan JSON

`scan --format json` prints an array with one object per site, sorted by gap score, worst first.

| Field | Type | Meaning |
|---|---|---|
| `domain` | string | The site, in readable form (internationalised names are not shown as punycode). |
| `url` | string | The page that was read. |
| `http` | integer or string | The homepage status, `ERR:<ExceptionName>` when it could not be fetched, `invalid input` for something that is not a domain. |
| `findings` | array | Objects `id`, `weight`, `passed` (boolean) and `detail`. Only the checks that applied are listed. The ids and weights are in [Scoring](scoring.md). |
| `unreachable` | boolean | The homepage could not be fetched. |
| `truncated` | boolean | The homepage was larger than 5 MB; the page-content checks were not scored. |
| `score` | integer | Gap score, 0 to 100. Higher means more gaps. |
| `readiness` | integer | `100 - score`. The number the human output and `--fail-under` use. |

## Pages JSON

`pages --format json` prints one object.

| Field | Type | Meaning |
|---|---|---|
| `site` | string | The site in readable form. |
| `homepage` | string | Its homepage URL. |
| `discovery` | string | How pages were found: the sitemap, or homepage links when there was no usable sitemap. |
| `limit` | integer | The `--limit` that was asked for. |
| `summary` | object | `pages`, `average_score`, `answer_first_pct`, `dates_pct`, `stats_pct`, `outbound_citations_pct`, `faq_schema_pct`, `thin_pages`. |
| `pages` | array | One object per scored page, see below. |
| `skipped` | array | Pages that were not scored: `url`, `skipped` (the reason) and `truncated` when the page was cut off at the read limit. |
| `fixes` | array | The fix list, biggest first: `check`, `points`, `pages` (URLs) and `advice`. |

A page object has `url`, `truncated`, `words`, `thin`, `opening_paragraph` (first 300 characters), `opening_words`, `answer_first`, `question_headings`, `stat_count`, `stats_per_1000`, `quotes`, `outbound`, `outbound_links` (first 20), `lists`, `tables`, `jsonld_types`, `has_faq_schema`, `schema_found`, `author`, `date`, `h1`, `h2`, `checks` (the 11 checks as booleans), `score` (0 to 100) and `failing` (failed checks, heaviest first).
