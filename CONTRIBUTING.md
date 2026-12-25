# Contributing to mentionscope

Thanks for taking the time. Small, focused changes are the easiest to review.

## Ground rules

- mentionscope uses the Python standard library only at runtime. Please don't add dependencies. Dev tools are fine, in the `dev` dependency group.
- Every check and every bug fix comes with a test. Tests must run offline: pass fake content to `analyze()` or a fake `chat_fn` to `visibility.ask()` / `run()`, as the existing tests do. Nothing in the test suite may call a real API or spend money.
- Never invent facts. `fix` only writes what the facts file contains; keep it that way.
- Prose in the docs is plain and specific. Do not claim anything that was not run.

## Dev setup

```
git clone <your fork>
cd mentionscope
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
python -m pip install --upgrade pip   # the dependency group needs pip 25.1 or newer
python -m pip install -e . --group dev
pre-commit install                    # optional: runs the checks below on every commit
```

`--group dev` installs ruff, mypy, coverage, pre-commit and build from `[dependency-groups]` in `pyproject.toml`. A plain `pip install .` leaves nothing in the folder; `-e` is for editing.

## Checks

Run these before you open a pull request. CI runs the same.

```
python -m unittest discover -s tests         # all tests, offline
ruff check .                                  # lint (E, F, W, I, B, UP)
ruff format --check .                         # formatting; `ruff format .` fixes it
mypy                                          # type check, check_untyped_defs on
coverage run -m unittest discover -s tests && coverage report
python scripts/gen_docs.py --check            # generated docs are current
pre-commit run --all-files                    # all of the above hooks at once
```

Coverage has a floor in `pyproject.toml` (`fail_under`). Raise it when coverage rises; a pull request must not lower it. A `# type: ignore[code]` needs a reason in a comment next to it.

## Regenerating the docs

`docs/cli.md` and `docs/mcp.md` are generated from the real argparse parsers and the MCP tool list. When you add an option, a command or a tool, run:

```
python scripts/gen_docs.py
```

and commit the result. A unit test fails when the files are stale. The other pages in `docs/` are written by hand. Keep them in step with the code, and keep their numbers (weights, thresholds, exit codes) the same as the code's. Changing the shape of the results file or the summary JSON also means updating `schemas/` and [docs/output-format.md](docs/output-format.md).

## Keeping client names out of the repository

A test checks that no private name (client or customer) appears in the tree. The names live in a text file outside the repository, one per line. A maintainer runs it with:

```
MENTIONSCOPE_PRIVATE_NAMES=/path/to/names.txt python -m unittest discover -s tests          # bash
$env:MENTIONSCOPE_PRIVATE_NAMES="C:\path\to\names.txt"; python -m unittest discover -s tests   # PowerShell
```

Without the variable the test is skipped. Never put the list itself in the repository.

## Pull requests

1. Open an issue first for anything larger than a small fix, so we can agree on the approach.
2. Keep the PR to one change. Add a line under "Unreleased" in CHANGELOG.md.
3. Make sure the checks above pass on your machine.

## Adding a check to `scan`

Add it in `mentionscope/scanner.py` inside `analyze()` as a `Finding(id, weight, passed, detail)`, add the id to `CHECKS`, document it in [docs/scoring.md](docs/scoring.md), and add a passing and a failing test.

## Testing the GitHub Action

The composite action in `action.yml` runs on GitHub, so its full run is only visible there. `.github/workflows/action-self-test.yml` runs it against example.com (`uses: ./`) on every push and pull request. Locally you can check what is checkable:

```
python -m unittest tests.test_action       # structure, pinning, permissions and the report script
```

To try the action's shell step by hand, install the package in a venv, put the venv first on PATH and run the `Check` step's script with the same environment variables the step sets (`INPUT_DOMAINS`, `INPUT_RUN`, `INPUT_PAGES_LIMIT`, `INPUT_FAIL_SCAN`, `INPUT_FAIL_PAGES`, `ACTION_PATH`, `RUNNER_TEMP`, `GITHUB_STEP_SUMMARY`, `GITHUB_OUTPUT`). Validate workflow files with [actionlint](https://github.com/rhysd/actionlint) (`pip install actionlint-py`). It lints workflows, not `action.yml`.

Every action in a workflow is pinned to a full commit SHA with a `# vX.Y.Z` comment, and tests enforce it. Look a SHA up with `gh api repos/OWNER/REPO/commits/TAG --jq .sha`. Dependabot proposes updates weekly.

## Release steps

For maintainers.

1. Move the "Unreleased" lines in CHANGELOG.md under a new `## [X.Y.Z] - date` heading.
2. Set the version everywhere it lives: `mentionscope/__init__.py`, `pyproject.toml`, `plugin.json`, `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, `gemini-extension.json`, `server.json` (twice) and `CITATION.cff` (also `date-released`). A test fails when they disagree.
3. Run `python scripts/gen_docs.py`, then all the checks above. Update the version in `examples/github-action.yml` and `docs/ci.md`.
4. Commit, tag `vX.Y.Z` and push the tag.
5. Run the "Release to PyPI" workflow from the Actions tab with that tag. It checks that the tag matches the package version, tests, builds once, attests the build provenance, attaches the wheel and sdist to the GitHub Release (creating it from the changelog section if needed) and publishes to PyPI through trusted publishing. PyPI must list this repository as a trusted publisher first. Until it does, run the workflow with `publish-pypi` unticked to make only the GitHub Release.
6. After the package is on PyPI, run "Publish to MCP Registry".

## Reporting a security issue

Please don't open a public issue. See [SECURITY.md](SECURITY.md).

By contributing you agree that your contribution is licensed under the MIT License, and you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
