# Publishing SpecAudit to GitHub

All repository URLs in this tree use the placeholder **`YOUR_GITHUB_USER`**. Replace it with your real GitHub **username or organization** before you push or share the repo.

## One-shot replace

From the **repository root** (the directory that contains `pyproject.toml` and `specaudit.py`):

```bash
# macOS / Linux
find . -type f \( -name '*.md' -o -name '*.yml' -o -name '*.yaml' -o -name '*.toml' -o -name '*.py' \) \
  -not -path './.git/*' -not -path './.venv/*' \
  -exec grep -l YOUR_GITHUB_USER {} \;
```

Review matches, then replace (example: account `my-org`):

```bash
# Example: use ripgrep + perl in place (review with git diff before committing)
rg -l YOUR_GITHUB_USER | xargs perl -pi -e 's/YOUR_GITHUB_USER/my-org/g'
```

Adjust if your repo name is not `specaudit` (search `specaudit` in URLs and `pyproject.toml`).

## Checklist

- [ ] `README.md` CI badge loads on GitHub
- [ ] `pyproject.toml` `[project.urls]` matches the live repo
- [ ] `.github/ISSUE_TEMPLATE/*` and `SECURITY.md` advisory links resolve
- [ ] Default branch: CI runs on **`main`** and **`master`**. Pick one as default on GitHub and optionally delete the other from workflow `on:` later
- [ ] `LICENSE` copyright line matches the **legal** rights holder (may differ from the GitHub org name)
- [ ] Release notes: use [GitHub Releases](https://docs.github.com/repositories/releasing-projects-on-github/managing-releases-in-a-repository) (no `CHANGELOG.md` in this repo)

Until you publish, broken badge links in a local-only README are expected.
