<!--
Thanks for the PR. Please fill in the sections that apply and delete the rest.
For first-time contributors, see CONTRIBUTING.md for setup and conventions.
Undisclosed security vulnerabilities: do not describe them in a public PR. Use [SECURITY.md](https://github.com/tanukansalgit/specaudit/blob/HEAD/SECURITY.md) and [GitHub Security Advisories](https://github.com/tanukansalgit/specaudit/security/advisories/new) instead.
-->

## What changed

<!-- One sentence. The diff explains the how. -->

## Why

<!-- The motivation. What problem does this solve? Link an issue if there is one. -->

## How it was tested

- [ ] `pytest` passes locally
- [ ] Manual run on a sample doc: `specaudit examples/...` (paste the verdict line)
- [ ] N/A - prompt or doc-only change

## Checklist

- [ ] If you changed user-facing behavior, `README.md` is updated
- [ ] If you changed the prompt or output format, an `examples/` artifact is regenerated
- [ ] If you added a new document type, all three layers (specaudit.py, prompts/, SKILL.md) are updated
- [ ] No em-dashes in user-facing text
