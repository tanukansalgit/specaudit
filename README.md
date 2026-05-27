# SpecAudit


**Adversarial AI debate for specification gap analysis.** Give it a PRD, RFC, design doc, runbook, or API spec (markdown file, Confluence, Notion, Google Doc, or URL) and it surfaces **what is missing or ambiguous** before implementation hits the same walls.

**The core idea:** one model, one pass, often **fills in** what the author meant. That feels helpful but hides real gaps. SpecAudit runs **several rounds** of **back-and-forth** between two **roles**: a **Skeptic** that pushes with concrete questions, and an **Advocate** that may answer **only** from text it can **quote** from the document. When the Advocate cannot cite a passage, that shows up as a gap instead of being smoothed over.

[![CI](https://github.com/tanukansalgit/specaudit/actions/workflows/ci.yml/badge.svg)](https://github.com/tanukansalgit/specaudit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)

---

## Three ways to use SpecAudit

| | Best when | What you do |
|---|-----------|-------------|
| **1. Claude Code skill** | You already use [Claude Code](https://claude.ai/code) | Copy [`.claude/skills/specaudit/`](.claude/skills/specaudit/) into your project's `.claude/skills/`, then run **`/specaudit`** with a path or URL (same intent as the CLI). No `pip install` in the repo; the debate runs in your Claude Code session (same access as your other Claude Code work). See [`SKILL.md`](.claude/skills/specaudit/SKILL.md) for the full procedure. |
| **2. Portable prompts** | You want LangChain, an internal bot, or your own orchestration | Use the markdown in [`prompts/`](prompts/) (Skeptic + Advocate, per document type). Wire them to any model API you already run. |
| **3. Python CLI (+ optional GitHub Action)** | You want a terminal tool, CI, or `results.json` for automation | `pip install -e .` (see below), then `specaudit ...`. Add [`.github/workflows/specaudit.yml`](.github/workflows/specaudit.yml) to post gap reports on spec PRs. |

Details for each path follow in the sections **Try it in 60 seconds** (CLI), **How it works**, and **Supported document types**.

---

## The `specaudit` command (CLI)

Installing the project registers a **console script** named `specaudit` (see `[project.scripts]` in [`pyproject.toml`](pyproject.toml)). After `pip install -e .` inside a virtualenv, that name is on your PATH for that environment, same idea as `pip install` adding `pytest` or `black`.

```text
$ specaudit examples/sample-design-doc.md --provider mock

SpecAudit 0.3.0
  document : sample-design-doc.md (design-doc)
  provider : mock / mock
  rounds   : up to 3
  output   : .../sample-design-doc-specaudit/
  (canned output - no API calls, useful for trying the pipeline)

Round 1 - Skeptic asking...  done
Round 1 - Advocate answering...  done
Round 2 - Skeptic asking...  done
Round 2 - Advocate answering...  done
Convergence after round 2 - Skeptic reports no remaining unexplored areas

Complete!
  NOT READY - 100% gap rate
  Unanswered blockers : 2
  Cannot answer       : 8
  Partial             : 2
  Answered            : 0

Output: .../sample-design-doc-specaudit/
  gaps.md       - verdict, what to fix, full debate (read this)
  results.json  - machine-readable, use with --union or CI gates
```

The `output :` and `Output:` lines show the **resolved absolute directory** on your machine (`...` shortened above). With `--provider anthropic` or `openai`, the `provider` line names your real model and the counts reflect your document instead of fixtures.

- **First argument:** path to a file, or a URL (Confluence, Notion, Google Doc, generic HTML).
- **Optional second argument:** document type override, e.g. `specaudit my-doc.md rfc`.
- **Outputs (Python CLI only):** a folder named `<input-stem>-specaudit/` in your **shell's current working directory** (not automatically next to the input file). It contains **`gaps.md`** and **`results.json`** after each successful run. The banner prints the **absolute** path as `output : .../`. Use `--output /path/to/dir` to choose the folder instead.
- **Claude Code skill:** follows [`.claude/skills/specaudit/SKILL.md`](.claude/skills/specaudit/SKILL.md) and does **not** write `results.json` to disk. Use the Python CLI when you need JSON or `--union`.

Full narrative output example: [`examples/single-agent-vs-specaudit.md`](examples/single-agent-vs-specaudit.md).

### Try it in 60 seconds (CLI)

```bash
git clone https://github.com/tanukansalgit/specaudit && cd specaudit
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e . anthropic
export ANTHROPIC_API_KEY=sk-ant-...
specaudit examples/sample-design-doc.md
```

Open `sample-design-doc-specaudit/gaps.md` for the narrative report. **`results.json`** is in that **same** folder **if you used the Python CLI** and the run finished (look at the `output :` line in the banner for the absolute path). If you only used the **Claude `/specaudit` skill**, there is no `results.json` unless you export one yourself.

### No API key: `--provider mock`

`--provider mock` runs the **same** CLI pipeline (load document, rounds, reports) but **does not call** Anthropic or OpenAI. Instead it uses **built-in fixed sample responses** (fixtures) so Skeptic and Advocate turns behave predictably. Use it to learn the tool, run quick local checks, or develop new document-type behavior **without** spend or keys.

```bash
specaudit examples/sample-design-doc.md --provider mock
```

---

## How it works

Ask a single model once to "find gaps" and you often get **soft** feedback: polite, plausible, and **partly invented** from what "usually" happens in systems like yours.

Ask an implementer what is blocking them and you get **hard** questions tied to **exact** behaviors the doc never pinned down.

| One-shot "review" style | What you need before coding |
|----------------------|------------------------------|
| Rollout could use more detail; consider monitoring. | When `CheckRateLimit` sees an unknown `client_id`, is that the default bucket, a reject, or something else? The YAML shows named clients and `default` but not unknowns. |
| Failure handling could be expanded. | After Redis fail-open recovers, are allowed requests **retroactively** debited from the bucket? |

Same document. The first pattern **extends** the spec in the reviewer's head. The second **refuses** to pretend the spec said something it did not. SpecAudit encodes that second stance in **structure**: two roles, multiple rounds, and an Advocate that must cite or mark **cannot answer**.

```
Round 1..N (default N=3):
  Skeptic  -> asks several implementation questions (BLOCKER / HIGH / MEDIUM / CONTEXT)
  Advocate -> answers using ONLY quoted material from the document
             each answer: ANSWERED / PARTIALLY ANSWERED / CANNOT ANSWER

Stops when the Skeptic reports no remaining areas, when no new gaps appear
for two rounds in a row, or at the round cap.
```

Prompts live in [`prompts/skeptic.md`](prompts/skeptic.md) and [`prompts/advocate.md`](prompts/advocate.md). The Advocate rules are the load-bearing part:

> You may ONLY use information that is explicitly written in the document. This constraint is non-negotiable.
> 1. Quote specific sections, pages, or line references in every answer
> 2. If information is missing: status `CANNOT_ANSWER` - do not infer, assume, or fill the gap
> 3. Never use knowledge from outside the document to answer

Both roles return **structured JSON** (tool / function calling), so answers are not scraped from free-form prose and the Advocate includes an **`evidence`** field. Role split, cite-or-quit rule, and multi-round drill-down are what turn vague suggestions into **traceable** gaps.

The two-role shape is inspired by [Irving, Christiano & Amodei (2018)](https://arxiv.org/abs/1805.00899). SpecAudit is **asymmetric**: no judge, no "debate for its own sake"; one side probes, the other defends **only** from quoted text.

---

## Why this repo exists

Specs often **read** complete yet **fail** the moment someone builds against them: the author carried context in their head. A single helpful model can amplify that by **closing** holes with defaults. SpecAudit is a small, inspectable reference for the opposite habit: **make missing text visible**. The implementation is intentionally short ([`specaudit.py`](specaudit.py)) and the prompts are explicit so you can audit behavior, not marketing copy.

---

## Before / After: same design doc

Single-agent style review:

```
- The rollout plan could be more detailed
- Consider adding monitoring and alerting
- The configuration system might benefit from dynamic reload
- More detail on failure handling would be helpful
```

Suggestions, not blockers. SpecAudit on the same doc (three rounds):

```
VERDICT: NOT READY - 100% gap rate
3 blockers | 11 cannot answer | 1 partial | 0 answered

[BLOCKER] What happens when CheckRateLimit is called with a client_id
   that has no entry in the config? Document defines limits for 'client_abc'
   and a 'default' but does not specify whether 'default' applies to unknown
   clients or whether unknown clients are rejected.
   (Evidence: Section 'Configuration', YAML example)

[BLOCKER] When Redis recovers after a fail-open period, are requests
   that were allowed retroactively counted against the bucket?
   (Evidence: Section 'Failure Handling')

   ... 9 more, each with the section the Advocate could not quote.
```

Full `gaps.md` and comparison write-up: [`examples/single-agent-vs-specaudit.md`](examples/single-agent-vs-specaudit.md).

---

## Supported document types

| Type | Skeptic lens | Example |
|---|---|---|
| `design-doc` | Failure modes, rollback, consistency under failure, scalability limits | [`sample-design-doc.md`](examples/sample-design-doc.md) |
| `prd` | User flows, validation rules, error states, business rules, success criteria | [`sample-prd.md`](examples/sample-prd.md) |
| `runbook` | Step failures, missing rollbacks, unavailable dependencies, human error | [`sample-runbook.md`](examples/sample-runbook.md) |
| `rfc` | Backward compat, migration paths, security surface, edge cases in proposal | - |
| `api-spec` | Error codes per failure mode, auth edge cases, rate limit semantics, versioning | - |
| `migration` | Partial failure recovery, in-flight ops, rollback completeness, data integrity | - |
| `general` | Anything implicit, ambiguous, or missing that blocks implementation | - |

Document type is auto-detected from filename and content. Override with a second positional argument: `specaudit my-doc.md rfc`.

---

## CLI: install, URLs, providers, union

**Install**

```bash
git clone https://github.com/tanukansalgit/specaudit
cd specaudit
pip install -e .             # installs the `specaudit` command for this environment
pip install anthropic        # default provider
export ANTHROPIC_API_KEY=sk-ant-...
```

**File or URL** (markdown, PDF, Confluence, Notion, Google Docs, webpage)

```bash
# Local markdown / txt
specaudit design-doc.md

# Local PDF (requires: pip install -e .[pdf])
specaudit design-doc.pdf

# Confluence (set CONFLUENCE_USER + CONFLUENCE_API_TOKEN)
specaudit https://company.atlassian.net/wiki/spaces/ENG/pages/123/My+Design

# Notion (set NOTION_API_KEY)
specaudit https://www.notion.so/workspace/My-RFC-abc123

# Google Doc ("Anyone with link can view")
specaudit https://docs.google.com/document/d/DOC_ID/edit

# Any HTML page (no auth)
specaudit https://example.com/published-rfc
```

Word `.docx` is not directly supported: open in Google Docs and share the link, or export to PDF.

**Switch provider**

```bash
pip install openai && export OPENAI_API_KEY=sk-...

specaudit spec.md --provider openai --model gpt-4o-mini

specaudit spec.md --provider mock    # built-in fixtures, no API calls
```

**Run twice and merge** (overlap varies by run; union catches more)

```bash
specaudit spec.md --output run1/
specaudit spec.md --output run2/
specaudit --union run1/results.json run2/results.json
```

Use `--output` so runs do not overwrite the same default output folder.

---

## Output files

**Python CLI:** every **completed** `specaudit <doc>` run writes **both** `gaps.md` and `results.json` into the same directory. That directory is **`<doc-stem>-specaudit/` resolved from your current working directory** (where you ran the command), unless you passed **`--output`**. The startup banner shows the absolute path as `output : .../`. If you do not see the files, check that directory, not necessarily beside `examples/your-doc.md`.

**Claude Code skill:** does **not** emit `results.json`; use the CLI for machine-readable output.

If a run errors before `write_outputs`, neither file is updated for that attempt.

| File | When | For | Content |
|---|---|---|---|
| `gaps.md` | Every successful run | Humans | Executive summary + verdict + "What to Fix" + debate appendix |
| `results.json` | Every successful run | Tooling | Machine-readable: stats, gaps, full rounds. Input to `--union`, CI, dashboards |
| `union.md` | Only after `specaudit --union ...` | Humans | Merged gap list; written under a **new** folder (default `specaudit-union-YYYYMMDD-HHMMSS/`, or `--output` if you pass it) |

`--union` reads existing `results.json` files, deduplicates similar questions (fuzzy match, 85% threshold), and writes **`union.md`** only in that union output folder.

`results.json` works well for CI: e.g. gate on `.stats.verdict == "READY"` with `jq`.

---

## Known limitations

**The Advocate constraint is soft, not hard.** The model can still leak general knowledge, especially for common patterns. Treat suspicious `PARTIALLY_ANSWERED` like `CANNOT_ANSWER` and have the author confirm.

**Coverage is not guaranteed.** The Skeptic draws questions from the document, not an exhaustive checklist. Deep domain risks may need a dedicated lens.

**Reproducibility varies.** Overlapping but not identical gaps across runs are normal; for high-stakes docs, run a few times and use `--union`.

---

## Requirements

- **Claude Code skill:** [Claude Code](https://claude.ai/code) (CLI, desktop, or IDE extension)
- **Portable prompts:** any stack with LLM API access
- **Python CLI:** Python 3.10+, plus either:
  - `pip install anthropic` + `ANTHROPIC_API_KEY` (default), or
  - `pip install openai` + `OPENAI_API_KEY` + `--provider openai`, or
  - `--provider mock` (no API key; no live LLM calls, only built-in fixture responses)

URL-related environment variables:

| Source | Env vars required |
|---|---|
| Confluence | `CONFLUENCE_USER` (email) + `CONFLUENCE_API_TOKEN` |
| Notion | `NOTION_API_KEY` |
| Google Docs | None (document must be shared "Anyone with link can view") |
| Any webpage | None |

---

## Contributing

The easiest contribution is a new document-type Skeptic lens. Evaluation examples on real docs with known gaps are especially valuable. See [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`docs/GOOD_FIRST_ISSUES.md`](docs/GOOD_FIRST_ISSUES.md).

Use the repository **issue forms** when you [open an issue](https://github.com/tanukansalgit/specaudit/issues/new/choose).

This project expects participants to follow [GitHub's Community Code of Conduct](https://docs.github.com/site-policy/github-terms/github-community-code-of-conduct). Report security issues per [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE). If SpecAudit surfaces a gap you cared about, or misses one you expected, [open an issue](https://github.com/tanukansalgit/specaudit/issues). Real examples improve the lenses.
