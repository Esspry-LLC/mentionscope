# Contributing to mentionscope

Thanks for taking the time. Small, focused changes are the easiest to review.

## Ground rules

- mentionscope uses the Python standard library only. Please don't add dependencies.
- Every check and every bug fix comes with a test. Tests must run offline: pass fake content to `analyze()` or a fake `chat_fn` to `visibility.ask()` / `run()`, as the existing tests do. Nothing in the test suite may call a real API or spend money.
- Never invent facts. `fix` only writes what the facts file contains; keep it that way.

## Setup

```
git clone <your fork>
cd mentionscope
python -m unittest discover -s tests
pip install -e .   # editable install; a plain 'pip install .' leaves build/ and *.egg-info in the folder
```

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
3. Make sure `python -m unittest discover -s tests` passes on your machine.

## Adding a check to `scan`

Add it in `mentionscope/scanner.py` inside `analyze()` as a `Finding(id, weight, passed, detail)`, add the id to `CHECKS`, document it in the README table, and add a passing and a failing test.

## Reporting a security issue

Please don't open a public issue. See [SECURITY.md](SECURITY.md).

By contributing you agree that your contribution is licensed under the MIT License, and you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
