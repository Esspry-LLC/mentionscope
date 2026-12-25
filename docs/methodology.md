# Methodology

This page describes what `mentionscope visibility` measures and how it turns answers into numbers. It ends with the limits of those numbers, which matter as much as the method.

## What is measured

A question goes to a model, the model answers, and mentionscope records whether the brand is named and at what rank. One recorded answer is one sample. A sample is identified by the model, the mode, the question and the repeat number, and that identity is what lets a run resume without paying twice.

The tool adds nothing about the brand to the prompt: the system prompt and the question are all that is sent. A question you wrote or generated is sent word for word, so a question that names the brand (for example the review and comparison questions that `questions --brand` writes) does carry the name to the provider. Apart from that, answers do not depend on the brand, so the same results file can be reported for your brand and for each competitor.

### List mode and live mode

In list mode the model answers from what it already knows. The system prompt asks for a JSON object with a `recommendations` list of at most 10 company names, best first, and nothing else. It is cheap and repeatable, so it suits trend lines.

In live mode the question is sent as a user would type it, with web search turned on, and the answer is free text. A second, small model then extracts the recommended names from that text (the extraction prompt skips directories and sources such as Google, Yelp or Wikipedia). Live mode is closer to what a person sees and costs more, mostly because of search fees. The sites the model read are recorded as `sources`, which lets the report show how often your own domain was cited.

Which model does the extraction is a privacy choice, described in [Providers](providers.md).

### Answer extraction and matching

In list mode the reply is parsed for the first JSON object that has a `recommendations` list. A reply that does not parse is stored with `unparsed: true` and left out of every rate. Failed calls are stored with an `error` and also left out, and a rerun asks them again.

A brand matches a name when the folded form of the brand, one of its aliases, or its domain appears in it. Folding lowercases, removes accents, maps letters such as `ß` and `ł` to plain forms and collapses punctuation, so "Café Média, Inc." matches "cafe media inc". Arabic, Cyrillic and Chinese names match too, and scripts written without spaces skip the word-boundary check. The rank is the 1-based position in the extracted list. If the brand appears in the answer text but not in the list, it counts as named, one position below the last listed name.

Matching is text matching. The tool does not judge tone, so "avoid Acme" and "try Acme" both count as a mention. Names of fewer than four letters produce a warning, because they match unrelated text.

## Repeats

One answer is a coin flip. Models vary from call to call, so a single answer to a single question says little. `--runs N` asks every model every question N times, and the report works on all the samples.

Tiers (top 3, mentioned, absent) are assigned per question using the best result across models and repeats. Rates are computed over samples.

The report lists "unstable questions": those where the brand appears in some repeats of the same model and question but not all. They are the clearest sign that one answer would have misled you.

## Branded and unbranded questions

A question that contains the brand name, an alias or the domain ("is Acme Plumbing reliable?") is easy to "win" because the question already names you. The report keeps those apart. The headline rate, the per-model table, the competitor list and the before/after tier table use unbranded questions only. The branded rate is shown on its own, labelled as easier.

## Confidence interval

Every rate is shown with a 95% Wilson score interval, for example "34% (95% CI 22-48%, n=50)". With k samples naming the brand out of n, the interval is

```
centre = (p + z²/2n) / (1 + z²/n)
half   = z · sqrt(p(1−p)/n + z²/4n²) / (1 + z²/n)
```

with p = k/n and z = 1.96. The Wilson interval behaves better than the plain "p plus or minus error" at small n and near 0% or 100%, which is where most GEO numbers sit. With n = 0 nothing is known and the interval is 0 to 100%.

A rate on fewer than 30 samples gets a note, and a per-model rate on fewer than 30 samples is marked with `*`. Those intervals are wide: read them as a rough sign.

## Before and after

`--compare` takes two results files for the same brand and counts only the model, mode and question pairs present in both, so the two sides cover the same ground. For the headline and for each model it shows both rates with their intervals, the change in percentage points and a two-sided pooled two-proportion z-test:

```
p = (k1 + k2) / (n1 + n2)
z = (k2/n2 − k1/n1) / sqrt(p(1−p)(1/n1 + 1/n2))
```

The verdict is "real change (p<0.05)" when the p-value is below 0.05 and "within noise" otherwise. Rates pool every repeat of the shared pairs on each side, so a side with more repeats is simply measured better.

The test treats every sample as independent. Repeats of one question are not fully independent, so a p-value close to 0.05 deserves care. Treat the verdict as a guard against reporting luck. It does not show what caused the change.

### Share of voice

Share of voice is the number of unbranded answers that name the brand divided by all names listed across unbranded answers. It shows how much of the recommendation space you hold, which the mention rate alone does not.

## Budget ceilings

`--budget` is a cap in USD. Before each call mentionscope checks that money spent, plus the price ceilings of every call already in flight, plus the ceiling of this call, still fits the budget.

A model's price ceiling is twice its estimate from OpenRouter's public price list, raised to the highest cost seen for that model (earlier runs of the same file count). The run stops before the next call could cross the budget. The only way to pass the cap is a single call that costs more than its model's ceiling, and that includes the first call of a model when no price list could be fetched. In that case each model's first call runs alone.

A call that reports no cost is assumed to cost its ceiling, and a model that never reports a cost is stopped after its first call, because no budget can cap it. A direct-provider model with no known price is refused before anything runs. `--estimate` shows the expected cost first; it uses assumed token counts (about 170 in and 120 out per list call, 8,000 in and 800 out per live call), so reasoning models can cost several times more.

Cost itself is the token usage the API returns times the price per token, or the cost OpenRouter reports.

## Limitations

These apply to any tool that asks AI models questions, this one included.

- Answers change. The same question gets different answers from run to run, day to day and after model updates. A result is a sample from one period. Repeat the same question set over several weeks before reading anything into a trend.
- API answers are not app answers. A model called through its API can differ from what a logged-in person sees in the ChatGPT, Claude or Gemini app, which add memory, personalization, location and their own search layers. Region and account matter too.
- The models are a sample. The default preset uses 7 models and the live preset 4, out of many AI assistants. Your customers may use others.
- The questions are your choice. The rate describes the questions you asked. A set that does not look like real buyer wording gives a number that does not describe real buyers.
- A high rate is not traffic. Being named in an answer does not mean anyone clicked, called or bought. mentionscope does not see your analytics.
- Mentions are not endorsements. Tone is not judged. Read stored answers before quoting a number.
- Extraction can be wrong. In live mode a model extracts the names from free text and can miss or invent one. The full answer is stored, so you can check.
- Small samples are noisy. Under 30 samples per rate the interval is wide. Per-model rates have fewer samples than the headline.
- Page scores are heuristics. The `scan` and `pages` scores say how well a site is built for being read and quoted. They do not predict being quoted. Measure the effect of any change with `visibility` before and after. See [Scoring](scoring.md) for the evidence behind the weights.
- Repeats are correlated. Repeats of one question are not independent samples, and the significance test does not model that.

The rest of what moves AI answers, such as review sites, directories, press and comparison articles, is outside what these files and pages can change. mentionscope shows where you stand and which sites the models read. It cannot earn the mentions.
