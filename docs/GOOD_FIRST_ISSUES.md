# Good first issues (SpecAudit)

Use this list to open GitHub issues with the **`good first issue`** label, or to pick a small first PR without filing an issue first.

Copy **Title** and **Body** into [New issue](https://github.com/tanukansalgit/specaudit/issues/new). Remove sections you do not need.

---

## 1. Align README CI badge with workflow filename

**Title:** `docs: ensure README CI badge matches workflow file`

**Body:**

```markdown
## Summary
The README shows a CI badge for `ci.yml`. Confirm the workflow path and branch in the badge URL match the repo default branch (`main`) and workflow name.

## Acceptance criteria
- [ ] Badge image loads on GitHub README
- [ ] Link targets the correct Actions workflow run list

## Notes
Good for first-time contributors; no Python changes required.
```

---

## 2. Add one `detect_doc_type` test for a hyphenated filename variant

**Title:** `test: detect_doc_type for additional filename pattern`

**Body:**

```markdown
## Summary
Add a focused unit test in `tests/test_specaudit.py` for a realistic filename that should map to an existing document type (e.g. `api_spec.md` -> `api-spec` or similar per current rules).

## Acceptance criteria
- [ ] One new test, clear docstring
- [ ] `pytest` passes

## Notes
Follow existing `detect_doc_type` tests in the same file. No prompt or SKILL changes unless detection logic changes.
```

---

## 3. Document `pytest` marker or naming convention for URL tests

**Title:** `docs: clarify how to run URL-related tests locally`

**Body:**

```markdown
## Summary
CONTRIBUTING mentions `pytest -k url`. Add a short note in CONTRIBUTING (or README Testing section) listing the main test name patterns for URL loaders (`confluence`, `notion`, etc.) so contributors can run a targeted subset.

## Acceptance criteria
- [ ] CONTRIBUTING or README updated
- [ ] Commands verified against actual test names in `tests/test_specaudit.py`

## Notes
Documentation-only unless you discover drift between docs and test names (fix names or docs consistently).
```

---

## 4. Evaluation stub: `examples/` doc with known gaps and human review summary

**Title:** `docs: add evaluation example with ground-truth gap list`

**Body:**

```markdown
## Summary
Add under `examples/` a sanitized spec (or excerpt) plus a short markdown file listing gaps a human review already found. The file should explain how SpecAudit's output compared (even qualitatively). Redact proprietary details.

## Acceptance criteria
- [ ] New files under `examples/`, no secrets
- [ ] README or examples index mentions the new artifact if you add an index

## Notes
High-value contribution per CONTRIBUTING. Scope can be small (one page spec + bullet list).
```

---

## Maintainer checklist

After merging contributor-facing files:

1. On GitHub: **Settings -> General -> Features** ensure Issues are enabled.
2. Create issues from the templates above (optional) and label them **`good first issue`**.
3. Pin one or two issues if you want them visible at the top of the issue list.
