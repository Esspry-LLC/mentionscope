# Using it in CI

`scan` and `pages` need no API key and spend nothing, so they can run on every deploy. Two things make that practical: a score threshold that turns a regression into a failed job, and a GitHub Action that wraps both commands.

## --fail-under

```
mentionscope scan acme.com --fail-under 70
mentionscope pages acme.com --limit 10 --fail-under 40
```

`--fail-under N` takes a whole number from 0 to 100. The command prints its full output as usual, writes one line per offender to stderr, and exits 1 when:

- `scan`: any site's readiness is below N. A site that could not be reached has readiness 0, so it fails every N above 0.
- `pages`: any scored page is below N. Pages that could not be scored (not HTML, too large, fetch error) are listed as skipped and do not count against N.

With `--fail-under 0` nothing fails on score. Without the flag the exit codes are the ones they always were.

| Code | Meaning |
|---|---|
| 0 | Done, and every score met the threshold if one was given. |
| 1 | A score was below the threshold, or nothing could be read: `scan` found every site unreachable, `pages` scored no page. |
| 2 | Usage or input error (a bad value, an unreadable file, a URL `pages` refuses). Nothing was judged. |

The full table, including the other commands, is in the [command reference](cli.md#exit-codes). In any other CI system the commands work the same: install with `pip install git+https://github.com/Esspry-LLC/mentionscope@v0.5.1`, then run them as a step and let the exit code decide.

## The GitHub Action

```yaml
- uses: Esspry-LLC/mentionscope@v0.5.1
  with:
    domains: example.com
    fail-under-scan: "70"
    fail-under-pages: "40"
```

A complete workflow with a monthly schedule and a run on every push is in [`examples/github-action.yml`](../examples/github-action.yml).

### Inputs

| Input | Default | Meaning |
|---|---|---|
| `domains` | required | Domains or URLs, separated by spaces, commas or new lines. |
| `run` | `both` | `scan`, `pages` or `both`. |
| `pages-limit` | `10` | Pages to audit per domain, 1 to 50. |
| `fail-under-scan` | `0` | Fail when any domain's readiness is below this. 0 never fails on score. |
| `fail-under-pages` | `0` | Fail when any audited page scores below this. 0 never fails on score. |
| `python-version` | `3.12` | Python used to run mentionscope (3.10 or newer). |
| `fail-job` | `true` | With `false` the action never fails the job on a result: it reports, sets the outputs and exits 0, so a later step can decide. Bad input still fails the job. |

### Outputs

| Output | Meaning |
|---|---|
| `scan-score` | The lowest readiness across the scanned domains. Empty when `scan` did not run. |
| `pages-score` | The lowest page score across all audited pages. Empty when `pages` did not run. |
| `pages-average` | The mean of the per-domain average page scores. Empty when `pages` did not run. |
| `passed` | `true` only when the commands ended without a failure exit code (a site that could not be read counts) and every threshold was met. Otherwise `false`. |

The report goes to the job summary: a table of readiness per domain with the failed checks, the full page audit with its fix list, and a final "passed" or "failed" section that names each offender. Failures are also raised as error annotations. The check step always ends successfully and writes the outputs. A last step fails the job when `passed` is `false`, unless `fail-job` is `false`.

### What the action does

It sets up Python, installs mentionscope from the action's own checkout (`pip install` of the action path, so the code that runs is the code at the tag you pinned), and runs `scan` and `pages` with `--format json`. A small script then applies the thresholds to that JSON, writes the summary and sets the outputs. It never calls an AI provider and needs no secret. The workflow needs only `contents: read`, and the action's inputs reach the shell through environment variables, not through the script text.

For a frozen supply chain, pin to a full commit SHA instead of a tag: `uses: Esspry-LLC/mentionscope@<sha> # v0.5.1`. Dependabot can keep that pin current.

### Things to know

- GitHub-hosted runners use shared IP ranges that some CDNs and bot filters block. A site behind such a filter may answer the runner with 403 or 429, and `scan` reports a bot wall (`homepage_readable`), which carries no verdict on your robots.txt rules or markup. If that happens in CI and not on your laptop, allow the runner or run the check from a self-hosted runner.
- The checks read the page as served, without running JavaScript, as crawlers that do not run scripts would.
- `pages` sends up to `pages-limit` requests per domain, four at a time. Keep the limit modest on small sites.
- This repository runs the action against example.com on every push and pull request (`.github/workflows/action-self-test.yml`). That workflow only runs on GitHub.
