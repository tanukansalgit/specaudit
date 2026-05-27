# Security policy

## Supported versions

Security fixes land on the default branch (`main`) and ship with the next tagged release. Use the latest release or `main` for production review pipelines.

## Reporting a vulnerability

Please report security-sensitive issues **privately** so we can fix them before public disclosure.

- Preferred: [GitHub Security Advisories](https://github.com/tanukansalgit/specaudit/security/advisories/new) for this repository.
- Do not open a public issue for undisclosed vulnerabilities.

## What to include

- Description of the impact (confidentiality, integrity, availability).
- Steps to reproduce, affected versions or commit, and suggested fix if you have one.
- Whether you need coordinated disclosure or an embargo.

## Response

We aim to acknowledge new reports within **7 days** and to work toward a fix and advisory in a reasonable timeframe. Small projects may need more time; we will keep you updated.

## Scope notes

SpecAudit loads user-chosen documents and URLs and sends content to configured LLM providers. Treat API keys and document URLs as secrets. Review [README.md](README.md) for data flow before deploying in regulated environments.
