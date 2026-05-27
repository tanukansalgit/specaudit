# Contributing to SpecAudit

Thanks for considering a contribution. This project is small on purpose - one `specaudit.py`, one test file, three layers of prompts. The contribution surface is correspondingly small. Here's how to make it count.

## Setup

```bash
git clone https://github.com/tanukansalgit/specaudit && cd specaudit
```

Use your real GitHub username or organization in place of `tanuka` (see [`docs/PUBLISHING.md`](docs/PUBLISHING.md) for a full replace checklist before you push).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[openai,pdf]"
pip install pytest
```

You'll need at least one provider key for end-to-end runs:

```bash
export ANTHROPIC_API_KEY=sk-ant-...   # or
export OPENAI_API_KEY=sk-...
```

## Running the tests

```bash
pytest                  # full suite, no network, ~1s on a fast machine
pytest -k url           # subset by name
pytest -x -vv           # stop on first failure with detail
```

The full suite must pass on PRs. CI also runs it on Python 3.10, 3.11, and 3.13.

## Good first issues

Looking for a small starter PR? See [`docs/GOOD_FIRST_ISSUES.md`](docs/GOOD_FIRST_ISSUES.md) for maintainer-curated ideas (copy the title and body into a new GitHub issue if you want to claim one, or open a PR directly if the scope is clear).

## High-value contributions

In rough order of impact:

1. **New document-type lenses.** If you have domain expertise (security threat models, legal/contract review, ADRs, ML model cards), add a Skeptic lens. This requires changes in all three layers so the user experience is consistent:
   - `specaudit.py` - add an entry to `SKEPTIC_SYSTEM` and a hint to `detect_doc_type`
   - `prompts/skeptic.md` - the portable variant
   - `.claude/skills/specaudit/SKILL.md` - the Layer 1 lens entry
   - `tests/test_specaudit.py` - one test that confirms the new type is auto-detected
   - `examples/` - a sample doc with deliberate gaps in that domain

2. **New document sources.** Confluence, Notion, Google Docs, and generic HTML are supported today. PRs that add SharePoint, Dropbox Paper, Coda, etc. follow the same pattern - look at `_fetch_confluence`, `_fetch_notion`, `_fetch_google_doc` in `specaudit.py`.

3. **Evaluation evidence.** Run SpecAudit on a real document with known gaps (one where you have ground truth from a human engineering review) and document the recall in `examples/`. This is the single most valuable kind of contribution because it tells us where the tool is actually missing things.

4. **Bug fixes.** Open an issue first with a minimal repro. Most reported issues are fixable in fewer than 20 lines.

## Conventions

- Avoid em-dashes in user-facing text. Hyphens or short sentences instead.
- Functions stay short - 30 lines is a soft ceiling. If a function gets longer, split it.
- Every new code path needs a test. Every new prompt change needs an `examples/` artifact showing the before/after.
- Don't add comments that narrate what the code does. Comments are for non-obvious intent, not running commentary.

## What gets rejected

- "Bigger prompts." The prompts are tight on purpose. If you want to add 200 words of "remember to also consider X" instructions, the right move is usually a new document-type lens, not bloat in the general one.
- Provider-specific quirks leaking into shared code. Provider-specific behavior belongs inside the `Provider` class.
- Unrelated dependencies. The runtime should stay close to its current footprint (Anthropic OR OpenAI, optional pdfplumber).

## PR checklist

- [ ] `pytest` passes locally
- [ ] If user-facing behavior changed: `README.md` and `.claude/skills/specaudit/SKILL.md` updated
- [ ] If output format changed: an `examples/` artifact regenerated
- [ ] PR description explains *why*, not just *what* (the *what* is in the diff)

[Dependabot](https://docs.github.com/code-security/dependabot/dependabot-version-updates) may open weekly PRs for pip and GitHub Actions. Run `pytest` after merging dependency bumps.

That's it. Open the PR.

## Community

Participation is expected to follow [GitHub's Community Code of Conduct](https://docs.github.com/site-policy/github-terms/github-community-code-of-conduct). For security-sensitive reports, see [SECURITY.md](SECURITY.md).
