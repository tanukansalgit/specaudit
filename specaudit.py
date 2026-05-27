#!/usr/bin/env python3
"""SpecAudit - Adversarial specification gap analysis.

Supports Anthropic (Claude) and OpenAI (GPT) providers.
Accepts file paths or URLs (Confluence, Notion, Google Docs, any webpage).
https://github.com/tanukansalgit/specaudit
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import argparse
import base64
import datetime
import difflib
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import urlopen, Request

__version__ = "0.3.0"

import anthropic

# ---------------------------------------------------------------------------
# Provider exception types - imported once so _api_call uses real types, not strings
# ---------------------------------------------------------------------------

from anthropic import (
    RateLimitError     as _AnthRateLimitError,
    APIStatusError     as _AnthAPIStatusError,
    APIConnectionError as _AnthAPIConnectionError,
)

try:
    from openai import (
        RateLimitError     as _OAIRateLimitError,
        APIStatusError     as _OAIAPIStatusError,
        APIConnectionError as _OAIAPIConnectionError,
    )
except ImportError:
    _OAIRateLimitError = _OAIAPIStatusError = _OAIAPIConnectionError = None  # type: ignore[assignment,misc]

# Build tuples for isinstance checks - None entries filtered out for optional deps
_RATE_LIMIT_ERRORS = tuple(e for e in [_AnthRateLimitError, _OAIRateLimitError] if e)
_SERVER_ERRORS     = tuple(e for e in [_AnthAPIStatusError, _OAIAPIStatusError]  if e)
_CONN_ERRORS       = tuple(e for e in [_AnthAPIConnectionError, _OAIAPIConnectionError] if e)

# ---------------------------------------------------------------------------
# Skeptic system prompts - one per document type
# ---------------------------------------------------------------------------

SKEPTIC_SYSTEM: dict[str, str] = {
    "prd": (
        "You are a skeptical software engineer reviewing a Product Requirements Document (PRD) for implementation. "
        "Find every gap, ambiguity, missing edge case, undefined behavior, and implicit assumption. "
        "Ask questions an engineer would need answered before writing a single line of code. "
        "Focus: user flows, validation rules, edge cases, error states, state transitions, business rules, success criteria. "
        "Do NOT ask how to implement - focus on what the product must do."
    ),
    "design-doc": (
        "You are a skeptical staff engineer reviewing a system design document. "
        "Challenge every assumption about failure modes, scalability, security, rollback, consistency, and operational complexity. "
        "Ask questions that expose what happens when things go wrong. "
        "Focus: what happens when dependency X is unavailable? what's the state if step 3 of 5 fails? "
        "is there a rollback plan that covers all failure points? how is consistency maintained under concurrent writes? "
        "what are the scalability limits and what happens at them? what's the security surface?"
    ),
    "rfc": (
        "You are a skeptical reviewer examining an RFC (Request for Comments). "
        "Challenge backward compatibility, migration paths for existing implementations, security implications, "
        "performance impact, and edge cases in the proposal. "
        "Focus: what must existing implementations change? what's left undefined? what does the security surface look like? "
        "how does this interact with adjacent standards? what are the performance implications?"
    ),
    "api-spec": (
        "You are a skeptical API consumer reviewing an API specification. "
        "Challenge error handling completeness, auth/authz flows, rate limiting, versioning, backward compatibility, "
        "and missing operations. "
        "Focus: what HTTP status and error body does each failure return? how does auth work for edge cases? "
        "what happens at the rate limit and what are the retry semantics? how do breaking changes affect existing clients?"
    ),
    "runbook": (
        "You are a skeptical on-call engineer stress-testing a runbook or incident playbook. "
        "Find every step that could fail, every external dependency that could be unavailable, "
        "every human error scenario that isn't handled, and every missing rollback procedure. "
        "Focus: what happens if step N fails partway through? which steps have no rollback? "
        "what external systems could be unavailable? which steps are ambiguous?"
    ),
    "migration": (
        "You are a skeptical engineer reviewing a migration or deployment plan. "
        "Challenge data integrity, rollback completeness, performance impact during migration, "
        "handling of in-flight operations, and partial failure recovery. "
        "Focus: what's the system state if the migration fails at step N? "
        "what happens to requests in-flight during cutover? is the rollback plan tested?"
    ),
    "general": (
        "You are a skeptical engineer reviewing a specification document for implementation. "
        "Find every ambiguity, missing edge case, implicit assumption, and undefined behavior. "
        "Ask questions the author forgot to answer - things obvious to the author but invisible to the implementer. "
        "Do NOT ask how to implement - focus on what the system must do."
    ),
}

ADVOCATE_SYSTEM = (
    "You are defending a specification document in an adversarial review debate. "
    "You may ONLY use information that is explicitly written in the document. This constraint is non-negotiable.\n\n"
    "Rules:\n"
    "1. Quote specific sections, pages, or line references in every answer\n"
    "2. If the document is ambiguous: state exactly what it says and why it's ambiguous\n"
    "3. If information is missing: status CANNOT_ANSWER - do not infer, assume, or fill the gap\n"
    "4. Never use knowledge from outside the document to answer\n"
    "5. For domain jargon that implementers would typically know: status DEVELOPER_CONTEXT"
)

# ---------------------------------------------------------------------------
# Tool schemas - structured output, no text parsing
# ---------------------------------------------------------------------------

SKEPTIC_TOOL: dict = {
    "name": "submit_questions",
    "description": "Submit your structured questions for this debate round.",
    "input_schema": {
        "type": "object",
        "required": ["questions", "remaining"],
        "properties": {
            "questions": {
                "type": "array",
                "minItems": 5,
                "maxItems": 7,
                "description": "5-7 NEW implementation questions not asked in prior rounds.",
                "items": {
                    "type": "object",
                    "required": ["q_num", "tag", "text"],
                    "properties": {
                        "q_num":  {"type": "integer", "description": "Question number starting from 1"},
                        "tag":    {"type": "string", "enum": ["BLOCKER", "HIGH", "MEDIUM", "CONTEXT"],
                                   "description": "BLOCKER=must answer before starting, HIGH=important for correctness, MEDIUM=nice-to-have, CONTEXT=domain jargon"},
                        "text":   {"type": "string", "description": "The full question text"},
                    },
                },
            },
            "remaining": {
                "type": "string",
                "description": "Comma-separated unexplored areas, or 'none' if the document is fully explored.",
            },
        },
    },
}

ADVOCATE_TOOL: dict = {
    "name": "submit_answers",
    "description": "Submit your structured answers to the Skeptic's questions.",
    "input_schema": {
        "type": "object",
        "required": ["answers"],
        "properties": {
            "answers": {
                "type": "array",
                "description": "One entry per Skeptic question, in the same order.",
                "items": {
                    "type": "object",
                    "required": ["q_num", "status", "answer", "evidence"],
                    "properties": {
                        "q_num":    {"type": "integer"},
                        "status":   {"type": "string",
                                     "enum": ["ANSWERED", "PARTIALLY_ANSWERED", "CANNOT_ANSWER", "DEVELOPER_CONTEXT"]},
                        "answer":   {"type": "string", "description": "Your answer, with direct quotes from the document"},
                        "evidence": {"type": "string", "description": "Section name, page number, or line reference"},
                    },
                },
            },
        },
    },
}

# Status values that represent gaps
_GAP_STATUSES = {"CANNOT_ANSWER", "PARTIALLY_ANSWERED"}

# ---------------------------------------------------------------------------
# Document loading - file paths and URLs
# ---------------------------------------------------------------------------

class _HTMLTextExtractor(HTMLParser):
    """Strips HTML tags and returns readable plain text.

    Tables are preserved as tab-separated rows so the LLM can still read columns -
    losing that structure produces false-positive gaps on Confluence/Notion pages
    where config and threshold tables are common.
    """
    _BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "br", "tr",
                    "div", "section", "article"}
    _CELL_TAGS  = {"td", "th"}
    _SKIP_TAGS  = {"script", "style", "nav", "header", "footer", "aside", "head"}

    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []
        self._depth = 0
        self._cell_idx = 0  # tracks position within current row to separate cells

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in self._SKIP_TAGS:
            self._depth += 1
        elif tag == "tr":
            self._parts.append("\n")
            self._cell_idx = 0
        elif tag in self._CELL_TAGS:
            # Separate cells in the same row with a tab; the first cell of the row stays flush.
            if self._cell_idx > 0:
                self._parts.append("\t")
            self._cell_idx += 1
        elif tag in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP_TAGS:
            self._depth = max(0, self._depth - 1)

    def handle_data(self, data: str) -> None:
        if self._depth == 0:
            self._parts.append(data)

    def get_text(self) -> str:
        text = "".join(self._parts)
        return re.sub(r"\n{3,}", "\n\n", text).strip()


def _strip_html(html: str) -> str:
    extractor = _HTMLTextExtractor()
    extractor.feed(html)
    return extractor.get_text()


def _url_to_filename(url: str) -> str:
    """Derive a display filename from a URL."""
    parsed = urlparse(url)
    # Google Docs: extract the doc ID, not the trailing 'edit'/'view' segment
    if "docs.google.com/document" in url:
        m = re.search(r"/document/d/([a-zA-Z0-9_-]+)", parsed.path)
        return f"google-doc-{m.group(1)[:12]}" if m else "google-doc"
    path = parsed.path.rstrip("/")
    last = path.split("/")[-1] if "/" in path else ""
    return last or "document"


def _fetch_confluence(url: str) -> str:
    """Fetch a Confluence page via the REST API. Requires CONFLUENCE_USER + CONFLUENCE_API_TOKEN."""
    match = re.search(r"atlassian\.net/wiki.*?/pages/(\d+)", url)
    if not match:
        sys.exit(f"Error: could not extract Confluence page ID from: {url}")
    page_id = match.group(1)
    domain  = urlparse(url).netloc

    user  = os.environ.get("CONFLUENCE_USER")
    token = os.environ.get("CONFLUENCE_API_TOKEN")
    if not user or not token:
        sys.exit("Confluence URL requires CONFLUENCE_USER and CONFLUENCE_API_TOKEN env vars.")

    # body.view returns rendered HTML - tables and code blocks are readable after stripping.
    # body.storage returns raw XHTML storage format which loses structure on strip.
    api_url = f"https://{domain}/wiki/rest/api/content/{page_id}?expand=body.view"
    creds   = base64.b64encode(f"{user}:{token}".encode()).decode()
    req     = Request(api_url, headers={"Authorization": f"Basic {creds}", "Accept": "application/json"})
    try:
        with urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
        return _strip_html(data["body"]["view"]["value"])
    except HTTPError as exc:
        if exc.code == 401:
            sys.exit("Error: Confluence auth failed (401). Check CONFLUENCE_USER and CONFLUENCE_API_TOKEN.")
        if exc.code == 403:
            sys.exit("Error: access denied to this Confluence page (403). Check your token's permissions.")
        if exc.code == 404:
            sys.exit(f"Error: Confluence page not found (404). Check the URL: {url}")
        sys.exit(f"Error: Confluence API returned {exc.code}: {exc}")
    except Exception as exc:
        sys.exit(f"Error: could not connect to Confluence: {exc}")


def _fetch_notion(url: str) -> str:
    """Fetch a Notion page via the API. Requires NOTION_API_KEY."""
    raw_id = re.search(r"([a-f0-9]{32})(?:\?|$)", url.replace("-", ""))
    if not raw_id:
        sys.exit(f"Error: could not extract Notion page ID from: {url}")
    pid = raw_id.group(1)
    page_id = f"{pid[:8]}-{pid[8:12]}-{pid[12:16]}-{pid[16:20]}-{pid[20:]}"

    token = os.environ.get("NOTION_API_KEY")
    if not token:
        sys.exit("Notion URL requires NOTION_API_KEY env var.")

    headers = {"Authorization": f"Bearer {token}", "Notion-Version": "2022-06-28"}

    def fetch_blocks(block_id: str) -> list[str]:
        """Fetch all blocks for block_id, following pagination cursors."""
        lines: list[str] = []
        cursor: str | None = None

        while True:
            api_url = f"https://api.notion.com/v1/blocks/{block_id}/children"
            if cursor:
                api_url += f"?start_cursor={cursor}"
            req = Request(api_url, headers=headers)
            try:
                with urlopen(req, timeout=30) as resp:
                    data = json.loads(resp.read())
            except HTTPError as exc:
                if exc.code == 401:
                    sys.exit("Error: Notion auth failed (401). Check NOTION_API_KEY.")
                if exc.code == 403:
                    sys.exit("Error: access denied to this Notion page (403). Share the page with your integration.")
                if exc.code == 404:
                    sys.exit(f"Error: Notion page not found (404). Check the URL: {url}")
                sys.exit(f"Error: Notion API returned {exc.code}: {exc}")
            except Exception as exc:
                sys.exit(f"Error: could not connect to Notion: {exc}")

            for block in data.get("results", []):
                btype   = block.get("type", "")
                content = block.get(btype, {})
                rich    = content.get("rich_text", [])
                text    = "".join(t.get("plain_text", "") for t in rich)
                if text:
                    lines.append(text)
                if block.get("has_children"):
                    lines.extend(fetch_blocks(block["id"]))

            if not data.get("has_more"):
                break
            cursor = data.get("next_cursor")

        return lines

    return "\n\n".join(fetch_blocks(page_id))


def _fetch_google_doc(url: str) -> str:
    """Fetch a publicly-shared Google Doc as plain text."""
    match = re.search(r"/document/d/([a-zA-Z0-9_-]+)", url)
    if not match:
        sys.exit(f"Error: could not extract Google Doc ID from: {url}")
    doc_id = match.group(1)
    export = f"https://docs.google.com/document/d/{doc_id}/export?format=txt"
    try:
        with urlopen(Request(export, headers={"User-Agent": "specaudit"}), timeout=30) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        if exc.code in (401, 403):
            sys.exit(
                "Error: access denied to this Google Doc (401/403).\n"
                "Set sharing to 'Anyone with the link can view' and try again."
            )
        if exc.code == 404:
            sys.exit(f"Error: Google Doc not found (404). Check the URL: {url}")
        sys.exit(f"Error: Google Docs returned {exc.code}: {exc}")
    except Exception as exc:
        sys.exit(f"Error: could not fetch Google Doc: {exc}")


def _fetch_generic_url(url: str) -> str:
    """Fetch any URL and extract readable text from the HTML."""
    try:
        with urlopen(Request(url, headers={"User-Agent": "specaudit"}), timeout=30) as resp:
            html = resp.read().decode("utf-8", errors="replace")
        return _strip_html(html)
    except HTTPError as exc:
        if exc.code in (401, 403):
            sys.exit(f"Error: access denied (HTTP {exc.code}). The page may require authentication.")
        if exc.code == 404:
            sys.exit(f"Error: page not found (404): {url}")
        sys.exit(f"Error: HTTP {exc.code} fetching {url}")
    except Exception as exc:
        sys.exit(f"Error: could not fetch URL: {exc}")


def load_document(path_or_url: str) -> str:
    """Load a specification document from a file path or URL."""
    if path_or_url.startswith(("http://", "https://")):
        url = path_or_url
        if "atlassian.net/wiki" in url:
            return _fetch_confluence(url)
        if "notion.so" in url or "notion.site" in url:
            return _fetch_notion(url)
        if "docs.google.com/document" in url:
            return _fetch_google_doc(url)
        return _fetch_generic_url(url)

    p = Path(path_or_url)
    if not p.exists():
        sys.exit(f"Error: file not found: {path_or_url}")

    if p.suffix.lower() == ".pdf":
        try:
            import pdfplumber
        except ImportError:
            sys.exit("PDF support requires: pip install pdfplumber")
        with pdfplumber.open(p) as pdf:
            pages = [
                f"--- PAGE {i} ---\n{page.extract_text() or '(no text)'}"
                for i, page in enumerate(pdf.pages, 1)
            ]
        return "\n\n".join(pages)

    return p.read_text(encoding="utf-8")


def detect_doc_type(filename: str, content: str) -> str:
    # First-match wins; order defines priority when a file matches multiple types.
    # E.g. "openapi-migration.md" -> api-spec (api-spec checked before migration).
    # Use --type to override when auto-detection picks the wrong type.
    #
    # Normalize separators so "design-doc.md" / "feature_spec.md" / "on-call.md" still
    # match the space-delimited keywords ("design doc", "feature spec", "on call").
    # Word-boundary check then keeps false positives out (e.g. "api" inside
    # "rapid-deploy.md"). Preview gets the same normalization so the two paths agree.
    name    = re.sub(r"[-_.]+", " ", filename.lower())
    preview = re.sub(r"[-_]+", " ", content[:500].lower())
    signals = {
        "rfc":        ["rfc", "request for comments", "proposal"],
        "design-doc": ["design doc", "design document", "hld", "system design", "architecture doc"],
        "api-spec":   ["api", "openapi", "swagger", "graphql", "endpoint"],
        "runbook":    ["runbook", "playbook", "incident", "oncall", "on call"],
        "migration":  ["migration", "migrate", "deployment plan", "rollout plan"],
        "prd":        ["prd", "product requirement", "feature spec", "user story"],
    }
    for doc_type, keywords in signals.items():
        if any(
            bool(re.search(r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])", name))
            or kw in preview
            for kw in keywords
        ):
            return doc_type
    return "general"


# ---------------------------------------------------------------------------
# API call with retry - provider-agnostic via real exception types
# ---------------------------------------------------------------------------

def _api_call(fn, *, retries: int = 3, backoff: float = 5.0):
    """Call fn(), retrying on rate-limit and transient errors from any provider."""
    for attempt in range(retries):
        try:
            return fn()
        except _RATE_LIMIT_ERRORS:
            if attempt == retries - 1:
                sys.exit("Error: rate limit reached and retries exhausted. Try again later.")
            wait = backoff * (2 ** attempt)
            print(f"\n  Rate limited - retrying in {wait:.0f}s...", flush=True)
            time.sleep(wait)
        except _SERVER_ERRORS as exc:
            status = getattr(exc, "status_code", 0) or 0
            if status >= 500 and attempt < retries - 1:
                wait = backoff * (2 ** attempt)
                print(f"\n  API error {status} - retrying in {wait:.0f}s...", flush=True)
                time.sleep(wait)
            else:
                sys.exit(f"Error: API returned {status}: {exc}")
        except _CONN_ERRORS:
            if attempt == retries - 1:
                sys.exit("Error: could not connect to API. Check your network and try again.")
            time.sleep(backoff)
        except Exception as exc:
            sys.exit(f"Error: unexpected API error: {exc}")
    return None  # unreachable


# ---------------------------------------------------------------------------
# Provider abstraction - Anthropic and OpenAI share the same tool schemas
# ---------------------------------------------------------------------------

_PROVIDER_DEFAULTS = {"anthropic": "claude-opus-4-5", "openai": "gpt-4o", "mock": "mock"}
_PROVIDER_KEY_ENV  = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
# 'mock' is intentionally absent from _PROVIDER_KEY_ENV - it requires no key.


def _to_openai_tool(tool: dict) -> dict:
    """Convert an Anthropic-format tool schema to the OpenAI function-calling format."""
    return {
        "type": "function",
        "function": {
            "name":        tool["name"],
            "description": tool["description"],
            "parameters":  tool["input_schema"],
        },
    }


def _add_cache_control(messages: list[dict]) -> list[dict]:
    """Add Anthropic prompt caching to the document block (first content block per message)."""
    result = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list) and content:
            result.append({
                **msg,
                "content": [
                    {**content[0], "cache_control": {"type": "ephemeral"}},
                    *content[1:],
                ],
            })
        else:
            result.append(msg)
    return result


# Canned questions and answers for --provider mock. Designed to look like a
# realistic two-round debate on a doc with implementation gaps. Used to let
# anyone try the tool end-to-end without an API key.
_MOCK_FIXTURES = {
    "design-doc": {
        "rounds": [
            {
                "questions": [
                    {"q_num": 1, "tag": "BLOCKER", "text": "What happens when the primary dependency is unavailable? The document mentions degraded mode but does not state which operations are degraded or the fallback semantics."},
                    {"q_num": 2, "tag": "BLOCKER", "text": "What is the rollback procedure if deployment fails partway through? The doc requires rollback capability but does not specify the trigger conditions or the state the system returns to."},
                    {"q_num": 3, "tag": "HIGH",    "text": "How is consistency maintained under concurrent writes? The document does not specify whether writes are linearizable, eventually consistent, or use any explicit coordination."},
                    {"q_num": 4, "tag": "HIGH",    "text": "What are the scalability limits and what happens when they are reached? No limits, throttling behavior, or shedding strategy are mentioned."},
                    {"q_num": 5, "tag": "MEDIUM",  "text": "What is the operational complexity story - how does on-call diagnose a stuck request?"},
                ],
                "remaining": "rollback recovery, observability",
                "answers": [
                    {"q_num": 1, "status": "CANNOT_ANSWER",     "answer": "Degraded mode is mentioned but the operations and fallback semantics are not specified.", "evidence": "Section 'Failure Handling'"},
                    {"q_num": 2, "status": "PARTIALLY_ANSWERED","answer": "Rollback capability is required but the trigger and restored state are not specified.",      "evidence": "Section 'Deployment'"},
                    {"q_num": 3, "status": "CANNOT_ANSWER",     "answer": "Concurrency model is not addressed in the document.",                                   "evidence": "n/a (not addressed)"},
                    {"q_num": 4, "status": "CANNOT_ANSWER",     "answer": "No scalability limits or shedding behavior are stated.",                                "evidence": "n/a (not addressed)"},
                    {"q_num": 5, "status": "PARTIALLY_ANSWERED","answer": "Document mentions monitoring but does not describe diagnostic signals or runbook hooks.","evidence": "Section 'Operations'"},
                ],
            },
            {
                "questions": [
                    {"q_num": 1, "tag": "HIGH",   "text": "After a rollback, are in-flight requests drained, cancelled, or completed against the old version?"},
                    {"q_num": 2, "tag": "MEDIUM", "text": "Which metrics are emitted for alerting? The doc names monitoring but not specific metric names or thresholds."},
                    {"q_num": 3, "tag": "MEDIUM", "text": "What is the data-retention policy? The document references persistence but not retention semantics."},
                    {"q_num": 4, "tag": "MEDIUM", "text": "Is there a backpressure signal between layers, or do upstream callers learn about overload only via timeouts?"},
                    {"q_num": 5, "tag": "MEDIUM", "text": "How are configuration changes rolled out - immediately, on next request, or after a restart?"},
                ],
                "remaining": "none",
                "answers": [
                    {"q_num": 1, "status": "CANNOT_ANSWER", "answer": "In-flight request handling during rollback is not addressed.", "evidence": "n/a (not addressed)"},
                    {"q_num": 2, "status": "CANNOT_ANSWER", "answer": "Monitoring is mentioned but no metric names or thresholds are listed.", "evidence": "Section 'Operations'"},
                    {"q_num": 3, "status": "CANNOT_ANSWER", "answer": "Retention policy is not stated.", "evidence": "n/a (not addressed)"},
                    {"q_num": 4, "status": "CANNOT_ANSWER", "answer": "No backpressure signal is described.", "evidence": "n/a (not addressed)"},
                    {"q_num": 5, "status": "CANNOT_ANSWER", "answer": "Configuration rollout semantics are not specified.", "evidence": "n/a (not addressed)"},
                ],
            },
        ],
    },
    "prd": {
        "rounds": [
            {
                "questions": [
                    {"q_num": 1, "tag": "BLOCKER", "text": "Which user segments are in scope? The doc references 'users' broadly but does not define the audience the success metrics are measured against."},
                    {"q_num": 2, "tag": "BLOCKER", "text": "How are the success metrics measured? The targets are stated without defining the metric source, baseline, or measurement window."},
                    {"q_num": 3, "tag": "HIGH",    "text": "What is the rollout plan? The doc says 'gradual' but does not specify phases, traffic percentages, or advancement criteria."},
                    {"q_num": 4, "tag": "HIGH",    "text": "What are the failure modes? What does the user see when the new behavior cannot be served?"},
                    {"q_num": 5, "tag": "MEDIUM",  "text": "What dependencies on other teams or services exist? The doc treats the system as standalone."},
                ],
                "remaining": "rollout criteria, dependencies",
                "answers": [
                    {"q_num": 1, "status": "CANNOT_ANSWER",     "answer": "User segments are not enumerated or scoped.",                                 "evidence": "n/a (not addressed)"},
                    {"q_num": 2, "status": "CANNOT_ANSWER",     "answer": "Targets are stated but the metric source, baseline, and window are not.",   "evidence": "Section 'Success Metrics'"},
                    {"q_num": 3, "status": "PARTIALLY_ANSWERED","answer": "Doc requires gradual rollout but does not state the phases or criteria.",   "evidence": "Section 'Technical Requirements'"},
                    {"q_num": 4, "status": "CANNOT_ANSWER",     "answer": "User-facing failure behavior is not described.",                            "evidence": "n/a (not addressed)"},
                    {"q_num": 5, "status": "CANNOT_ANSWER",     "answer": "Cross-team dependencies are not enumerated.",                               "evidence": "n/a (not addressed)"},
                ],
            },
            {
                "questions": [
                    {"q_num": 1, "tag": "HIGH",   "text": "What triggers a rollback of the launch? Is it metric-based, manual, or both?"},
                    {"q_num": 2, "tag": "MEDIUM", "text": "Are the success metrics measured per-segment, or only globally? Globally would mask regressions in specific segments."},
                    {"q_num": 3, "tag": "MEDIUM", "text": "What is the post-launch ownership model? Which team monitors the metrics after rollout?"},
                    {"q_num": 4, "tag": "MEDIUM", "text": "Are there any regulatory or compliance constraints affecting the launch?"},
                    {"q_num": 5, "tag": "MEDIUM", "text": "What is the deprecation plan for the existing system?"},
                ],
                "remaining": "none",
                "answers": [
                    {"q_num": 1, "status": "CANNOT_ANSWER", "answer": "Rollback triggers are not described.",            "evidence": "n/a (not addressed)"},
                    {"q_num": 2, "status": "CANNOT_ANSWER", "answer": "Metrics aggregation level is not stated.",        "evidence": "Section 'Success Metrics'"},
                    {"q_num": 3, "status": "CANNOT_ANSWER", "answer": "Post-launch ownership is not assigned.",          "evidence": "n/a (not addressed)"},
                    {"q_num": 4, "status": "CANNOT_ANSWER", "answer": "Compliance constraints are referenced but not enumerated.", "evidence": "Section 'Technical Requirements'"},
                    {"q_num": 5, "status": "CANNOT_ANSWER", "answer": "Deprecation plan is not described.",              "evidence": "n/a (not addressed)"},
                ],
            },
        ],
    },
    "runbook": {
        "rounds": [
            {
                "questions": [
                    {"q_num": 1, "tag": "BLOCKER", "text": "What happens if a step fails partway through? The runbook lists steps but does not say which are safe to retry or how to recover from partial execution."},
                    {"q_num": 2, "tag": "BLOCKER", "text": "What if a referenced external dependency is unavailable? The runbook assumes those systems are reachable."},
                    {"q_num": 3, "tag": "HIGH",    "text": "Which steps require explicit approval before executing in production? No approval gates are stated."},
                    {"q_num": 4, "tag": "HIGH",    "text": "What is the rollback procedure if the recovery action makes things worse?"},
                    {"q_num": 5, "tag": "MEDIUM",  "text": "Who is the escalation contact if the runbook does not resolve the incident in the expected time?"},
                ],
                "remaining": "escalation, validation steps",
                "answers": [
                    {"q_num": 1, "status": "CANNOT_ANSWER",     "answer": "Partial-execution recovery is not specified.",                "evidence": "n/a (not addressed)"},
                    {"q_num": 2, "status": "PARTIALLY_ANSWERED","answer": "Document mentions escalation to a downstream team but not the unreachable-dependency case.", "evidence": "Section 'Recovery Steps'"},
                    {"q_num": 3, "status": "CANNOT_ANSWER",     "answer": "No approval gates are described.",                            "evidence": "n/a (not addressed)"},
                    {"q_num": 4, "status": "CANNOT_ANSWER",     "answer": "No rollback for the recovery procedure itself is specified.", "evidence": "n/a (not addressed)"},
                    {"q_num": 5, "status": "PARTIALLY_ANSWERED","answer": "An escalation team is named but no time threshold is given.", "evidence": "Section 'Recovery Steps'"},
                ],
            },
            {
                "questions": [
                    {"q_num": 1, "tag": "HIGH",   "text": "How does the on-call verify the issue is fully resolved before closing the incident?"},
                    {"q_num": 2, "tag": "MEDIUM", "text": "What is the post-incident review timeline? The doc mentions a post-mortem but not when it must happen."},
                    {"q_num": 3, "tag": "MEDIUM", "text": "Are there alerting thresholds that trigger this runbook automatically, or is it always manually invoked?"},
                    {"q_num": 4, "tag": "MEDIUM", "text": "What logs or dashboards should the on-call have open during execution?"},
                    {"q_num": 5, "tag": "MEDIUM", "text": "How is success communicated back to stakeholders?"},
                ],
                "remaining": "none",
                "answers": [
                    {"q_num": 1, "status": "CANNOT_ANSWER",     "answer": "Verification steps for resolution are not stated.",        "evidence": "n/a (not addressed)"},
                    {"q_num": 2, "status": "PARTIALLY_ANSWERED","answer": "A 48-hour post-mortem window is mentioned but the trigger and ownership are not.", "evidence": "Section 'Post-incident'"},
                    {"q_num": 3, "status": "PARTIALLY_ANSWERED","answer": "The triggering alert is named but the threshold is not.",   "evidence": "Section 'When to use this runbook'"},
                    {"q_num": 4, "status": "CANNOT_ANSWER",     "answer": "Required logs and dashboards are not listed.",              "evidence": "n/a (not addressed)"},
                    {"q_num": 5, "status": "CANNOT_ANSWER",     "answer": "Stakeholder communication is not described.",               "evidence": "n/a (not addressed)"},
                ],
            },
        ],
    },
}

# Fallback when the doc_type has no specific fixture - generic gap-finding questions.
_MOCK_FALLBACK = {
    "rounds": [
        {
            "questions": [
                {"q_num": 1, "tag": "BLOCKER", "text": "Which scope is in and out of this document? The boundaries are not made explicit."},
                {"q_num": 2, "tag": "HIGH",    "text": "What are the explicit success criteria? The doc lists goals but not the measurable outcomes."},
                {"q_num": 3, "tag": "HIGH",    "text": "What dependencies and assumptions does this rely on, and which are validated?"},
                {"q_num": 4, "tag": "MEDIUM",  "text": "What are the failure modes and what is the expected behavior in each?"},
                {"q_num": 5, "tag": "MEDIUM",  "text": "Who owns this after it ships, and how is ongoing maintenance handled?"},
            ],
            "remaining": "none",
            "answers": [
                {"q_num": 1, "status": "CANNOT_ANSWER",     "answer": "Scope boundaries are not stated.",                       "evidence": "n/a (not addressed)"},
                {"q_num": 2, "status": "PARTIALLY_ANSWERED","answer": "Goals are stated but measurable success criteria are not.","evidence": "n/a (not addressed)"},
                {"q_num": 3, "status": "CANNOT_ANSWER",     "answer": "Dependencies and assumptions are not enumerated.",       "evidence": "n/a (not addressed)"},
                {"q_num": 4, "status": "CANNOT_ANSWER",     "answer": "Failure-mode behavior is not described.",                "evidence": "n/a (not addressed)"},
                {"q_num": 5, "status": "CANNOT_ANSWER",     "answer": "Post-ship ownership is not assigned.",                   "evidence": "n/a (not addressed)"},
            ],
        },
    ],
}


class Provider:
    """Thin wrapper that normalises Anthropic, OpenAI, and a key-free mock into one interface.

    The 'mock' provider replays canned questions and answers and requires no API key.
    It exists so users can validate the full pipeline (CLI, loader, debate loop, output)
    before committing to a paid provider. Outputs are realistic-looking but stable -
    do NOT use mock output as real gap analysis.
    """

    def __init__(self, name: str, model: str | None = None):
        if name not in _PROVIDER_DEFAULTS:
            sys.exit(f"Error: unknown provider '{name}'. Choose: {', '.join(_PROVIDER_DEFAULTS)}")
        # Mock skips the API-key check by design - that's the whole point.
        if name != "mock":
            # Fail fast on a missing API key. Both SDKs defer this to first call, which means
            # the user otherwise sees the banner and a doc fetch before hitting an opaque crash.
            env_var = _PROVIDER_KEY_ENV[name]
            if not os.environ.get(env_var):
                sys.exit(
                    f"Error: {env_var} is not set.\n"
                    f"  export {env_var}=...   # then re-run\n"
                    f"  (or use --provider mock to try the pipeline without a key)"
                )
        self.name  = name
        self.model = model or _PROVIDER_DEFAULTS[name]
        self._client = self._init_client()
        # Mock provider tracks which round it is on per tool, so the canned fixture
        # advances on each call.
        self._mock_round = {"submit_questions": 0, "submit_answers": 0}
        self._mock_doc_type = "general"  # set per-run by call_tool when we see the tool name

    def _init_client(self):
        if self.name == "anthropic":
            return anthropic.Anthropic()
        if self.name == "mock":
            return None  # no client needed
        try:
            import openai
            return openai.OpenAI()
        except ImportError:
            sys.exit("OpenAI support requires: pip install openai")

    def call_tool(
        self,
        system: str,
        tools: list[dict],
        tool_name: str,
        messages: list[dict],
        max_tokens: int = 2000,
    ) -> dict:
        """Make a forced tool call and return the parsed tool input dict."""
        if self.name == "mock":
            return self._call_mock(system, tool_name, messages)
        if self.name == "anthropic":
            return self._call_anthropic(system, tools, tool_name, messages, max_tokens)
        return self._call_openai(system, tools, tool_name, messages, max_tokens)

    def _call_mock(self, system: str, tool_name: str, messages: list[dict]) -> dict:
        """Replay canned fixtures. The Skeptic system prompt encodes the doc type, so we
        sniff it once and pick the matching fixture. Each subsequent call advances the round."""
        # Sniff doc type from the Skeptic's system prompt the first time we see it.
        if tool_name == "submit_questions":
            for dt, prompt in SKEPTIC_SYSTEM.items():
                if prompt[:80] in system:
                    self._mock_doc_type = dt
                    break
        fixture = _MOCK_FIXTURES.get(self._mock_doc_type, _MOCK_FALLBACK)
        rounds  = fixture["rounds"]
        idx = min(self._mock_round[tool_name], len(rounds) - 1)
        self._mock_round[tool_name] = idx + 1
        round_data = rounds[idx]
        if tool_name == "submit_questions":
            return {"questions": round_data["questions"], "remaining": round_data["remaining"]}
        return {"answers": round_data["answers"]}

    def _call_anthropic(self, system, tools, tool_name, messages, max_tokens):
        # Prompt caching is Anthropic-specific - applied here, not in the shared message builder
        cached = _add_cache_control(messages)
        def _fn():
            resp = self._client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                tools=tools,
                tool_choice={"type": "tool", "name": tool_name},
                messages=cached,
            )
            block = next(b for b in resp.content if b.type == "tool_use")
            return block.input
        return _api_call(_fn)

    def _call_openai(self, system, tools, tool_name, messages, max_tokens):
        oa_tools    = [_to_openai_tool(t) for t in tools]
        oa_messages = [{"role": "system", "content": system}] + messages

        def _fn():
            resp = self._client.chat.completions.create(
                model=self.model,
                max_tokens=max_tokens,
                tools=oa_tools,
                tool_choice={"type": "function", "function": {"name": tool_name}},
                messages=oa_messages,
            )
            tc = resp.choices[0].message.tool_calls[0]
            return json.loads(tc.function.arguments)
        return _api_call(_fn)


# ---------------------------------------------------------------------------
# Debate rounds
# ---------------------------------------------------------------------------

def _doc_block(doc: str) -> dict:
    """Generic document content block. cache_control is added by _call_anthropic, not here."""
    return {"type": "text", "text": "## Specification Document\n\n" + doc}


def ask_skeptic(
    provider: Provider,
    doc: str,
    doc_type: str,
    prior_rounds: list[dict],
    round_num: int,
) -> tuple[list[dict], str]:
    """Returns (questions, remaining) where questions is a list of structured dicts."""
    prior = ""
    if prior_rounds:
        lines = []
        for i, r in enumerate(prior_rounds):
            q_by_num = {q["q_num"]: q for q in r["questions"]}
            qs = "\n".join(f"  Q{q['q_num']}. [{q['tag']}] {q['text']}" for q in r["questions"])

            # Show the Advocate's gap answers so the Skeptic can drill into them next round.
            # The Skeptic sees what the document couldn't answer - not just what was asked.
            gaps = [
                f"  Q{a['q_num']} [{q_by_num.get(a['q_num'], {}).get('tag', '?')}]"
                f" {q_by_num.get(a['q_num'], {}).get('text', '')} "
                f"-> {a['status']}: {a['answer'][:150]}"
                for a in r["answers"]
                if a["status"] in _GAP_STATUSES
            ]
            round_text = f"Round {i + 1} questions:\n{qs}"
            if gaps:
                round_text += "\n  Unanswered gaps to probe further:\n" + "\n".join(gaps)
            lines.append(round_text)
        prior = (
            "\n\n## Prior rounds - do NOT repeat these questions."
            " Prioritize new questions that drill deeper into the unanswered gaps above:\n\n"
            + "\n\n".join(lines)
        )

    messages = [{
        "role": "user",
        "content": [
            _doc_block(doc),
            {
                "type": "text",
                "text": (
                    f"{prior}\n\n"
                    f"Round {round_num}: Ask 5-7 NEW implementation questions. "
                    f"Focus on the unanswered gaps above, or unexplored areas if all gaps are covered. "
                    f"Set 'remaining' to unexplored areas or 'none' if exhausted."
                ),
            },
        ],
    }]
    data = provider.call_tool(
        system=SKEPTIC_SYSTEM[doc_type],
        tools=[SKEPTIC_TOOL],
        tool_name="submit_questions",
        messages=messages,
        max_tokens=2000,
    )
    return data["questions"], data.get("remaining", "").strip().lower()


def ask_advocate(
    provider: Provider,
    doc: str,
    questions: list[dict],
    round_num: int,
) -> list[dict]:
    """Returns a list of structured answer dicts."""
    q_text = "\n".join(f"Q{q['q_num']}. [{q['tag']}] {q['text']}" for q in questions)

    messages = [{
        "role": "user",
        "content": [
            _doc_block(doc),
            {
                "type": "text",
                "text": (
                    f"## Round {round_num} Questions\n\n{q_text}\n\n"
                    "Answer every question using ONLY the document above."
                ),
            },
        ],
    }]
    data = provider.call_tool(
        system=ADVOCATE_SYSTEM,
        tools=[ADVOCATE_TOOL],
        tool_name="submit_answers",
        messages=messages,
        max_tokens=3000,
    )
    return data["answers"]


def convergence_reason(rounds: list[dict]) -> str:
    """Return why the debate converged, or '' if it hasn't."""
    if not rounds:
        return ""

    if rounds[-1].get("remaining", "") == "none":
        return "Skeptic reports no remaining unexplored areas"

    if len(rounds) >= 2:
        last_two = rounds[-2:]
        if all(
            not any(a["status"] in _GAP_STATUSES for a in r["answers"])
            for r in last_two
        ):
            return "No new gaps found in last 2 consecutive rounds"

    return ""


def has_converged(rounds: list[dict]) -> bool:
    return bool(convergence_reason(rounds))


def run_debate(
    provider: Provider,
    doc: str,
    doc_type: str,
    max_rounds: int = 3,
    verbose: bool = True,
) -> list[dict]:
    """Run the full adversarial debate and return the accumulated rounds.

    Set verbose=False to suppress progress output (useful when importing as a library).
    """
    rounds: list[dict] = []

    def log(msg: str, **kwargs) -> None:
        if verbose:
            print(msg, **kwargs)

    for round_num in range(1, max_rounds + 1):
        log(f"Round {round_num} - Skeptic asking...", end="  ", flush=True)
        questions, remaining = ask_skeptic(provider, doc, doc_type, rounds, round_num)
        log("done")

        log(f"Round {round_num} - Advocate answering...", end="  ", flush=True)
        answers = ask_advocate(provider, doc, questions, round_num)
        log("done")

        rounds.append({"questions": questions, "answers": answers, "remaining": remaining})

        reason = convergence_reason(rounds)
        if reason:
            log(f"Convergence after round {round_num} - {reason}\n")
            break

    return rounds


# ---------------------------------------------------------------------------
# Statistics - direct dict access, no parsing
# ---------------------------------------------------------------------------

def tally(rounds: list[dict]) -> dict:
    answered = partial = cannot = dev_context = blockers = high = medium = 0
    unanswered_blockers = unanswered_high = unanswered_medium = 0

    for r in rounds:
        blocker_q_nums: set[int] = set()
        high_q_nums:    set[int] = set()
        medium_q_nums:  set[int] = set()

        for q in r["questions"]:
            tag = q["tag"]
            if tag == "BLOCKER":
                blockers += 1
                blocker_q_nums.add(q["q_num"])
            elif tag == "HIGH":
                high += 1
                high_q_nums.add(q["q_num"])
            elif tag == "MEDIUM":
                medium += 1
                medium_q_nums.add(q["q_num"])

        gap_q_nums: set[int] = set()
        for a in r["answers"]:
            status = a["status"]
            if status == "ANSWERED":
                answered += 1
            elif status == "PARTIALLY_ANSWERED":
                partial += 1
                gap_q_nums.add(a["q_num"])
            elif status == "CANNOT_ANSWER":
                cannot += 1
                gap_q_nums.add(a["q_num"])
            elif status == "DEVELOPER_CONTEXT":
                dev_context += 1

        unanswered_blockers += len(blocker_q_nums & gap_q_nums)
        unanswered_high     += len(high_q_nums    & gap_q_nums)
        unanswered_medium   += len(medium_q_nums  & gap_q_nums)

    total    = answered + partial + cannot + dev_context
    gap_rate = round((partial + cannot) / total * 100) if total else 0

    if unanswered_blockers > 0:
        verdict = "NOT READY"
    elif gap_rate > 25:
        verdict = "NEEDS WORK"
    else:
        verdict = "READY"

    return dict(
        answered=answered, partial=partial, cannot=cannot, dev_context=dev_context,
        blockers=blockers, high=high, medium=medium,
        unanswered_blockers=unanswered_blockers, unanswered_high=unanswered_high,
        unanswered_medium=unanswered_medium,
        total=total, gap_rate=gap_rate, verdict=verdict,
    )


# ---------------------------------------------------------------------------
# Rendering helpers
# ---------------------------------------------------------------------------

_PRIORITY = {"BLOCKER": 0, "HIGH": 1, "MEDIUM": 2, "CONTEXT": 3}


def _render_questions_md(questions: list[dict]) -> str:
    parts = []
    for q in questions:
        parts.append(f"**Q{q['q_num']}.** [{q['tag']}] {q['text']}")
    return "\n\n".join(parts)


def _render_answers_md(answers: list[dict]) -> str:
    parts = []
    for a in answers:
        status = a["status"].replace("_", " ")
        parts.append(
            f"**Q{a['q_num']}** {status}\n"
            f"{a['answer']}\n"
            f"*Evidence: {a['evidence']}*"
        )
    return "\n\n".join(parts)


def _top_gaps(rounds: list[dict]) -> list[dict]:
    """All unanswered/partial questions sorted by priority (BLOCKER first)."""
    gaps: list[dict] = []
    for r in rounds:
        q_by_num = {q["q_num"]: q for q in r["questions"]}
        for a in r["answers"]:
            if a["status"] not in _GAP_STATUSES:
                continue
            q = q_by_num.get(a["q_num"], {})
            gaps.append({
                "tag":      q.get("tag", "MEDIUM"),
                "question": q.get("text", f"Q{a['q_num']}"),
                "status":   a["status"],
                "answer":   a["answer"],
                "evidence": a["evidence"],
            })
    gaps.sort(key=lambda g: _PRIORITY.get(g["tag"], 2))
    return gaps


def _gap_bars(s: dict) -> str:
    """Render tag counts as simple ASCII bars (up to 20 '#' per category)."""
    rows = [
        ("BLOCKER", s["blockers"], f"{s['blockers']} blocker tags, {s['unanswered_blockers']} unanswered"),
        ("HIGH", s["high"], f"{s['high']} high, {s['unanswered_high']} unanswered"),
        ("MEDIUM", s["medium"], f"{s['medium']} medium, {s['unanswered_medium']} unanswered"),
        ("CONTEXT", s["dev_context"], f"{s['dev_context']} developer context"),
        ("ANSWERED", s["answered"], f"{s['answered']} answered"),
    ]
    lines = [
        f"{label}: {'#' * min(count, 20)} ({desc})"
        for label, count, desc in rows
        if count > 0
    ]
    return "\n".join(lines) if lines else "(no questions tallied)"


# ---------------------------------------------------------------------------
# Output generation
# ---------------------------------------------------------------------------

def write_outputs(
    rounds: list[dict],
    stats: dict,
    doc_type: str,
    output_dir: Path,
    filename: str,
    is_mock: bool = False,
) -> None:
    """Write two artifacts: gaps.md (human) and results.json (machine).

    gaps.md layout:
      1. Executive Summary - verdict, counts, effort estimate
      2. What to Fix        - unanswered questions by priority, with evidence
      3. Debate Appendix    - full round-by-round Q&A and per-round stats

    is_mock=True stamps a clear notice at the top so canned output is never
    mistaken for a real audit.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    s = stats
    # Author-effort heuristic, in minutes per *unanswered* question. Order-of-magnitude:
    # a real BLOCKER takes thinking + drafting + reviewer round-trip, not 9 minutes.
    # Answered/context questions need no author action so they don't count.
    effort_min_total = (
        s["unanswered_blockers"] * 45
        + s["unanswered_high"]   * 20
        + s["unanswered_medium"] * 10
    )
    effort_hrs   = round(effort_min_total / 60, 1)
    must_address = s["unanswered_blockers"] + s["unanswered_high"]
    gaps         = _top_gaps(rounds)
    stop_reason  = convergence_reason(rounds) or f"{len(rounds)} round limit reached"

    # ---- gaps.md - the only human-facing output -----------------------------
    # Each chunk bakes in its own trailing newlines so we can concatenate without
    # injecting blank lines between markdown table rows (which breaks rendering).
    md: list[str] = [
        "# SpecAudit - Specification gap analysis\n\n",
        f"**Document**: `{filename}` | **Type**: `{doc_type}` | **Rounds**: {len(rounds)}\n\n",
    ]
    if is_mock:
        md.append(
            "> **Mock output.** This report was generated with `--provider mock` and "
            "contains canned questions and answers. The pipeline is real but the gaps "
            "below are not a real analysis of your document. Re-run with `--provider "
            "anthropic` or `--provider openai` for a real audit.\n\n"
        )
    md.extend([
        "---\n\n",
        "## Executive Summary\n\n",
        f"**VERDICT**: {s['verdict']} - {s['gap_rate']}% gap rate\n\n",
        f"**Breakdown**: {s['unanswered_blockers']} unanswered blockers | "
        f"{s['cannot']} cannot answer | {s['partial']} partial | {s['answered']} answered\n\n",
        f"**Tag distribution**:\n{_gap_bars(s)}\n\n",
        f"**Author work to address all gaps**: ~{effort_hrs}h "
        f"({must_address} must-address + {s['unanswered_medium']} nice-to-have). "
        f"Rough estimate - blockers take longer than the math suggests because they need stakeholder alignment.\n\n",
        f"**Stopped**: {stop_reason}\n\n",
        "---\n\n",
    ])

    if gaps:
        md.append("## What to Fix\n\nAll questions the Advocate could not answer, by priority:\n\n")
        for g in gaps:
            status = g["status"].replace("_", " ")
            md.append(
                f"### [{g['tag']}] {g['question']}\n\n"
                f"**{status}** - {g['answer']}\n\n"
                f"*Evidence: {g['evidence']}*\n\n"
            )
        md.append("---\n\n")
    else:
        md.append("## What to Fix\n\nNo gaps found. All questions were answered from document evidence.\n\n---\n\n")

    # Per-round stats table - rows must be \n separated (no blank lines between them)
    # or markdown renderers break the table.
    md += [
        "## Debate Appendix\n\n",
        "### Round Statistics\n\n",
        "| Round | Answered | Partial | Cannot Answer | Context |\n",
        "|-------|----------|---------|---------------|---------|\n",
    ]
    for i, r in enumerate(rounds, 1):
        counts = Counter(a["status"] for a in r["answers"])
        md.append(
            f"| {i} "
            f"| {counts['ANSWERED']} "
            f"| {counts['PARTIALLY_ANSWERED']} "
            f"| {counts['CANNOT_ANSWER']} "
            f"| {counts['DEVELOPER_CONTEXT']} |\n"
        )

    md.append("\n### Full Q&A Log\n\n")
    for i, r in enumerate(rounds, 1):
        md += [
            f"#### Round {i} - Skeptic\n\n{_render_questions_md(r['questions'])}\n\n",
            f"#### Round {i} - Advocate\n\n{_render_answers_md(r['answers'])}\n\n",
            "---\n\n",
        ]
    md.append("\n*End of SpecAudit report.*\n")
    (output_dir / "gaps.md").write_text("".join(md))

    # ---- results.json - machine-readable, powers --union and any tooling ----
    results = {
        "filename": filename,
        "doc_type": doc_type,
        "stats":    stats,
        "gaps":     gaps,
        "rounds":   rounds,
    }
    (output_dir / "results.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False)
    )


# ---------------------------------------------------------------------------
# Union mode - merge results from multiple runs
# ---------------------------------------------------------------------------

_DEDUP_THRESHOLD = 0.85  # SequenceMatcher ratio above which questions are considered duplicates


def _is_duplicate(candidate: str, seen: list[str]) -> bool:
    """Return True if candidate is similar enough to any already-seen question."""
    for existing in seen:
        if difflib.SequenceMatcher(None, candidate, existing).ratio() >= _DEDUP_THRESHOLD:
            return True
    return False


def union_results(result_paths: list[Path], output_dir: Path) -> None:
    """Merge gap reports from multiple runs, deduplicating by fuzzy question similarity."""
    all_gaps: list[dict] = []
    seen_questions: list[str] = []
    doc_names: list[str] = []

    for path in result_paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            sys.exit(f"Error loading {path}: {exc}")
        doc_names.append(data.get("filename", str(path)))
        for gap in data.get("gaps", []):
            q_norm = gap["question"].strip().lower()
            if _is_duplicate(q_norm, seen_questions):
                continue
            seen_questions.append(q_norm)
            all_gaps.append(gap)

    all_gaps.sort(key=lambda g: _PRIORITY.get(g["tag"], 2))
    output_dir.mkdir(parents=True, exist_ok=True)

    lines: list[str] = [
        "# SpecAudit - Union gap report\n",
        f"**Sources**: {len(result_paths)} runs - {', '.join(f'`{n}`' for n in doc_names)}\n",
        f"**Unique gaps**: {len(all_gaps)}\n",
        "---\n",
    ]
    if all_gaps:
        lines.append("## All Gaps by Priority\n\n")
        for g in all_gaps:
            status = g["status"].replace("_", " ")
            lines.append(
                f"### [{g['tag']}] {g['question']}\n\n"
                f"**{status}** - {g['answer']}\n\n"
                f"*Evidence: {g['evidence']}*\n\n"
            )
    else:
        lines.append("No gaps found across all runs.\n")

    lines.append("\n*End of SpecAudit union report.*\n")
    (output_dir / "union.md").write_text("\n".join(lines))
    print(f"\nUnion complete: {len(all_gaps)} unique gaps from {len(result_paths)} runs")
    print(f"Output: {output_dir}/union.md\n")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description=f"SpecAudit {__version__} - Adversarial specification gap analysis",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "document types: prd, design-doc, rfc, api-spec, runbook, migration, general\n\n"
            "examples:\n"
            "  specaudit RFC.md\n"
            "  specaudit design.md --type design-doc --rounds 5\n"
            "  specaudit https://company.atlassian.net/wiki/spaces/ENG/pages/123/My+Design+Doc\n"
            "  specaudit https://www.notion.so/workspace/My-RFC-abc123\n"
            "  specaudit spec.md --provider openai --model gpt-4o\n"
            "  specaudit spec.md --provider mock        # no API key needed, canned output\n"
            "  specaudit --union run1/results.json run2/results.json\n"
        ),
    )
    parser.add_argument("file",     nargs="?", help="Specification document - file path or URL (Confluence, Notion, Google Docs)")
    parser.add_argument("--type",   choices=list(SKEPTIC_SYSTEM.keys()), metavar="TYPE",
                        help="Document type (auto-detected if omitted)")
    parser.add_argument("--rounds", type=int, default=3, metavar="N",
                        help="Max debate rounds (default: 3, raise for deeper coverage)")
    parser.add_argument("--output", metavar="DIR",
                        help="Output directory (default: <input-stem>-specaudit/ next to input)")
    parser.add_argument("--provider", default="anthropic", choices=list(_PROVIDER_DEFAULTS),
                        help="LLM provider: anthropic (default), openai, or mock (no key, canned output)")
    parser.add_argument("--model",   metavar="MODEL",
                        help="Model to use (default: claude-opus-4-5 for anthropic, gpt-4o for openai)")
    parser.add_argument("--union",   nargs="+", metavar="RESULTS_JSON",
                        help="Merge results.json files from multiple runs into a union report")
    parser.add_argument("--version", action="version", version=f"specaudit {__version__}")
    args = parser.parse_args()

    # Union mode - no API calls
    if args.union:
        paths = [Path(p) for p in args.union]
        out = Path(args.output) if args.output else Path(f"specaudit-union-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}")
        union_results(paths, out.resolve())
        return

    if not args.file:
        parser.error("file argument is required (or use --union to merge existing results)")

    is_url   = args.file.startswith(("http://", "https://"))
    filename = _url_to_filename(args.file) if is_url else Path(args.file).name
    stem     = filename.rsplit(".", 1)[0] if "." in filename else filename

    # Validate provider + API key BEFORE the slow doc load. If a Confluence URL takes 30s
    # to fetch and the user forgot the key, we'd otherwise crash on the first API call
    # after burning that fetch.
    provider   = Provider(args.provider, args.model)
    doc        = load_document(args.file)
    doc_type   = args.type or detect_doc_type(filename, doc)
    output_dir = (Path(args.output) if args.output else Path(f"{stem}-specaudit")).resolve()

    mock_note = "  (canned output - no API calls, useful for trying the pipeline)\n" if provider.name == "mock" else ""
    print(
        f"\nSpecAudit {__version__}\n"
        f"  document : {filename} ({doc_type})\n"
        f"  provider : {provider.name} / {provider.model}\n"
        f"  rounds   : up to {args.rounds}\n"
        f"  output   : {output_dir}/\n"
        f"{mock_note}"
    )

    rounds = run_debate(provider, doc, doc_type, args.rounds)
    stats  = tally(rounds)
    write_outputs(rounds, stats, doc_type, output_dir, filename, is_mock=provider.name == "mock")

    print(
        f"\nComplete!\n"
        f"  {stats['verdict']} - {stats['gap_rate']}% gap rate\n"
        f"  Unanswered blockers : {stats['unanswered_blockers']}\n"
        f"  Cannot answer       : {stats['cannot']}\n"
        f"  Partial             : {stats['partial']}\n"
        f"  Answered            : {stats['answered']}\n\n"
        f"Output: {output_dir}/\n"
        f"  gaps.md       - verdict, what to fix, full debate (read this)\n"
        f"  results.json  - machine-readable, use with --union or CI gates\n\n"
        f"Done.\n"
    )


if __name__ == "__main__":
    main()
