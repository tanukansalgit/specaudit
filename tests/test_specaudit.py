"""Tests for specaudit.py - structured output edition."""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import MagicMock, patch

import pytest

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from specaudit import (
    detect_doc_type,
    convergence_reason,
    has_converged,
    load_document,
    ask_skeptic,
    run_debate,
    tally,
    _top_gaps,
    _is_duplicate,
    _add_cache_control,
    _fetch_confluence,
    _fetch_notion,
    _fetch_google_doc,
    _fetch_generic_url,
    _to_openai_tool,
    _doc_block,
    _url_to_filename,
    _strip_html,
    write_outputs,
    union_results,
    _render_questions_md,
    _render_answers_md,
    Provider,
    SKEPTIC_SYSTEM,
    SKEPTIC_TOOL,
    ADVOCATE_TOOL,
    __version__,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _q(q_num: int, tag: str, text: str) -> dict:
    return {"q_num": q_num, "tag": tag, "text": text}


def _a(q_num: int, status: str, answer: str = "test answer", evidence: str = "section 1") -> dict:
    return {"q_num": q_num, "status": status, "answer": answer, "evidence": evidence}


def _round(questions: list[dict], answers: list[dict], remaining: str = "none") -> dict:
    return {"questions": questions, "answers": answers, "remaining": remaining}


ROUND_ALL_ANSWERED = _round(
    [_q(1, "BLOCKER", "What is X?"), _q(2, "HIGH", "What about Y?")],
    [_a(1, "ANSWERED"), _a(2, "ANSWERED")],
)
ROUND_MIXED = _round(
    [_q(1, "BLOCKER", "What is X?"), _q(2, "HIGH", "What about Y?"), _q(3, "MEDIUM", "Optional?")],
    [_a(1, "CANNOT_ANSWER"), _a(2, "PARTIALLY_ANSWERED"), _a(3, "ANSWERED")],
    remaining="error handling",
)
ROUND_ONE_PARTIAL = _round(
    [_q(1, "MEDIUM", "Nice to have?")],
    [_a(1, "PARTIALLY_ANSWERED")],
    remaining="none",
)


# ---------------------------------------------------------------------------
# detect_doc_type
# ---------------------------------------------------------------------------

def test_detect_prd_from_filename():
    assert detect_doc_type("my-prd.md", "") == "prd"


def test_detect_rfc_from_filename():
    assert detect_doc_type("RFC-0042.md", "") == "rfc"


def test_detect_design_doc_from_content():
    assert detect_doc_type("spec.md", "This is a system design document for the caching layer.") == "design-doc"


def test_detect_api_spec_from_filename():
    assert detect_doc_type("openapi.yaml", "") == "api-spec"


def test_detect_runbook_from_content():
    assert detect_doc_type("playbook.md", "This is an oncall playbook for database incidents.") == "runbook"


def test_detect_migration_from_filename():
    assert detect_doc_type("migration-plan.md", "") == "migration"


def test_detect_general_fallback():
    assert detect_doc_type("notes.txt", "some random text here") == "general"


def test_detect_api_from_content():
    assert detect_doc_type("spec.md", "This documents the graphql API endpoints") == "api-spec"


# ---------------------------------------------------------------------------
# convergence_reason / has_converged
# ---------------------------------------------------------------------------

def test_convergence_empty_rounds():
    assert convergence_reason([]) == ""
    assert not has_converged([])


def test_convergence_remaining_none():
    r = _round([_q(1, "BLOCKER", "?")], [_a(1, "CANNOT_ANSWER")], remaining="none")
    assert convergence_reason([r]) != ""
    assert has_converged([r])


def test_convergence_two_all_answered_rounds():
    r1 = _round([_q(1, "HIGH", "?")], [_a(1, "ANSWERED")], remaining="auth flows")
    r2 = _round([_q(2, "MEDIUM", "?")], [_a(2, "ANSWERED")], remaining="edge cases")
    assert has_converged([r1, r2])


def test_no_convergence_with_gaps():
    assert not has_converged([ROUND_MIXED])


def test_no_convergence_one_all_answered_round():
    r = _round([_q(1, "HIGH", "?")], [_a(1, "ANSWERED")], remaining="more topics")
    assert not has_converged([r])


def test_convergence_remaining_none_overrides_gaps():
    r = _round([_q(1, "BLOCKER", "?")], [_a(1, "CANNOT_ANSWER")], remaining="none")
    assert has_converged([r])


# ---------------------------------------------------------------------------
# tally
# ---------------------------------------------------------------------------

def test_tally_empty_rounds():
    s = tally([])
    assert s["verdict"] == "READY"
    assert s["gap_rate"] == 0
    assert s["total"] == 0


def test_tally_all_answered_is_ready():
    s = tally([ROUND_ALL_ANSWERED])
    assert s["verdict"] == "READY"
    assert s["answered"] == 2
    assert s["cannot"] == 0
    assert s["unanswered_blockers"] == 0
    assert s["unanswered_high"] == 0


def test_tally_unanswered_blocker_triggers_not_ready():
    s = tally([ROUND_MIXED])
    assert s["verdict"] == "NOT READY"
    assert s["unanswered_blockers"] == 1  # Q1 is BLOCKER + CANNOT_ANSWER
    assert s["cannot"] == 1
    assert s["partial"] == 1
    assert s["answered"] == 1


def test_tally_answered_blocker_not_counted():
    r = _round(
        [_q(1, "BLOCKER", "Security question?")],
        [_a(1, "ANSWERED")],
    )
    s = tally([r])
    assert s["verdict"] == "READY"
    assert s["unanswered_blockers"] == 0
    assert s["blockers"] == 1  # tag count unaffected


def test_tally_high_gap_rate_triggers_needs_work():
    r = _round(
        [_q(1, "HIGH", "?"), _q(2, "HIGH", "?"), _q(3, "HIGH", "?"), _q(4, "HIGH", "?")],
        [_a(1, "CANNOT_ANSWER"), _a(2, "CANNOT_ANSWER"), _a(3, "ANSWERED"), _a(4, "ANSWERED")],
    )
    s = tally([r])
    assert s["verdict"] == "NEEDS WORK"
    assert s["gap_rate"] == 50


def test_tally_developer_context_not_a_gap():
    r = _round(
        [_q(1, "CONTEXT", "What is JWT?")],
        [_a(1, "DEVELOPER_CONTEXT")],
    )
    s = tally([r])
    assert s["verdict"] == "READY"
    assert s["dev_context"] == 1
    assert s["unanswered_blockers"] == 0


def test_tally_partial_blocker_counts_as_unanswered():
    r = _round(
        [_q(1, "BLOCKER", "Critical question")],
        [_a(1, "PARTIALLY_ANSWERED")],
    )
    s = tally([r])
    assert s["verdict"] == "NOT READY"
    assert s["unanswered_blockers"] == 1


def test_tally_multi_round():
    r1 = ROUND_MIXED
    r2 = _round(
        [_q(1, "BLOCKER", "Another blocker")],
        [_a(1, "CANNOT_ANSWER")],
    )
    s = tally([r1, r2])
    assert s["unanswered_blockers"] == 2
    assert s["verdict"] == "NOT READY"


def test_tally_gap_rate_calculation():
    r = _round(
        [_q(i, "MEDIUM", f"Q{i}") for i in range(1, 5)],
        [_a(1, "ANSWERED"), _a(2, "ANSWERED"), _a(3, "CANNOT_ANSWER"), _a(4, "PARTIALLY_ANSWERED")],
    )
    s = tally([r])
    assert s["gap_rate"] == 50
    assert s["total"] == 4


def test_tally_tag_counts():
    r = _round(
        [_q(1, "BLOCKER", "?"), _q(2, "HIGH", "?"), _q(3, "MEDIUM", "?"), _q(4, "CONTEXT", "?")],
        [_a(1, "CANNOT_ANSWER"), _a(2, "ANSWERED"), _a(3, "ANSWERED"), _a(4, "DEVELOPER_CONTEXT")],
    )
    s = tally([r])
    assert s["blockers"] == 1
    assert s["high"] == 1
    assert s["medium"] == 1
    assert s["unanswered_high"] == 0  # Q2 HIGH was ANSWERED


def test_tally_unanswered_high():
    r = _round(
        [_q(1, "HIGH", "Important question?"), _q(2, "HIGH", "Another important?")],
        [_a(1, "CANNOT_ANSWER"), _a(2, "ANSWERED")],
    )
    s = tally([r])
    assert s["unanswered_high"] == 1
    assert s["verdict"] == "NEEDS WORK"  # no unanswered blockers, but gap_rate=50%


# ---------------------------------------------------------------------------
# _top_gaps
# ---------------------------------------------------------------------------

def test_top_gaps_empty():
    assert _top_gaps([]) == []


def test_top_gaps_filters_answered():
    s = _top_gaps([ROUND_ALL_ANSWERED])
    assert s == []


def test_top_gaps_sorts_blocker_first():
    r = _round(
        [_q(1, "MEDIUM", "Medium Q"), _q(2, "BLOCKER", "Blocker Q"), _q(3, "HIGH", "High Q")],
        [_a(1, "CANNOT_ANSWER"), _a(2, "CANNOT_ANSWER"), _a(3, "PARTIALLY_ANSWERED")],
    )
    gaps = _top_gaps([r])
    assert len(gaps) == 3
    assert gaps[0]["tag"] == "BLOCKER"
    assert gaps[1]["tag"] == "HIGH"
    assert gaps[2]["tag"] == "MEDIUM"


def test_top_gaps_includes_partial():
    gaps = _top_gaps([ROUND_MIXED])
    statuses = {g["status"] for g in gaps}
    assert "CANNOT_ANSWER" in statuses
    assert "PARTIALLY_ANSWERED" in statuses


def test_top_gaps_question_text_populated():
    r = _round(
        [_q(1, "BLOCKER", "What happens on timeout?")],
        [_a(1, "CANNOT_ANSWER", "Not in doc.", "N/A")],
    )
    gaps = _top_gaps([r])
    assert len(gaps) == 1
    assert gaps[0]["question"] == "What happens on timeout?"
    assert gaps[0]["answer"] == "Not in doc."


def test_top_gaps_multi_round():
    r1 = _round(
        [_q(1, "HIGH", "First round gap")],
        [_a(1, "CANNOT_ANSWER")],
    )
    r2 = _round(
        [_q(1, "MEDIUM", "Second round gap")],
        [_a(1, "PARTIALLY_ANSWERED")],
    )
    gaps = _top_gaps([r1, r2])
    assert len(gaps) == 2


# ---------------------------------------------------------------------------
# Rendering helpers
# ---------------------------------------------------------------------------

def test_render_questions_md_includes_tag():
    qs = [_q(1, "BLOCKER", "What is X?"), _q(2, "HIGH", "And Y?")]
    md = _render_questions_md(qs)
    assert "[BLOCKER]" in md
    assert "[HIGH]" in md
    assert "What is X?" in md


def test_render_answers_md_includes_status():
    answers = [_a(1, "CANNOT_ANSWER", "Missing.", "Sec 2")]
    md = _render_answers_md(answers)
    assert "CANNOT ANSWER" in md
    assert "Missing." in md
    assert "Sec 2" in md


def test_render_answers_md_status_display_format():
    answers = [_a(1, "PARTIALLY_ANSWERED", "Vague.", "N/A")]
    md = _render_answers_md(answers)
    assert "PARTIALLY ANSWERED" in md
    assert "_" not in md


def test_render_answers_md_includes_answered_status():
    answers = [_a(1, "ANSWERED", "Clear.", "Sec 1")]
    md = _render_answers_md(answers)
    assert "ANSWERED" in md
    assert "Clear." in md


# ---------------------------------------------------------------------------
# write_outputs
# ---------------------------------------------------------------------------

def test_write_outputs_creates_two_files(tmp_path):
    rounds = [ROUND_MIXED]
    stats = tally(rounds)
    write_outputs(rounds, stats, "design-doc", tmp_path, "spec.md")
    assert (tmp_path / "gaps.md").exists()
    assert (tmp_path / "results.json").exists()


def test_write_outputs_no_legacy_files(tmp_path):
    """Old multi-file layout removed: only gaps.md + results.json."""
    rounds = [ROUND_MIXED]
    stats = tally(rounds)
    write_outputs(rounds, stats, "design-doc", tmp_path, "spec.md")
    assert not (tmp_path / "debate_transcript.md").exists()
    assert not (tmp_path / "gap_analysis.md").exists()
    assert not (tmp_path / "debate_journey.md").exists()


def test_write_outputs_results_json_valid(tmp_path):
    rounds = [ROUND_ALL_ANSWERED]
    stats = tally(rounds)
    write_outputs(rounds, stats, "prd", tmp_path, "product.md")
    data = json.loads((tmp_path / "results.json").read_text())
    assert data["filename"] == "product.md"
    assert data["doc_type"] == "prd"
    assert "stats" in data
    assert "gaps" in data
    assert "rounds" in data


def test_write_outputs_verdict_in_gaps_md(tmp_path):
    rounds = [ROUND_MIXED]
    stats = tally(rounds)
    write_outputs(rounds, stats, "design-doc", tmp_path, "spec.md")
    text = (tmp_path / "gaps.md").read_text()
    assert "NOT READY" in text


def test_write_outputs_what_to_fix_section(tmp_path):
    rounds = [ROUND_MIXED]
    stats = tally(rounds)
    write_outputs(rounds, stats, "design-doc", tmp_path, "spec.md")
    text = (tmp_path / "gaps.md").read_text()
    assert "What to Fix" in text


def test_write_outputs_no_gaps_message_when_all_answered(tmp_path):
    rounds = [ROUND_ALL_ANSWERED]
    stats = tally(rounds)
    write_outputs(rounds, stats, "design-doc", tmp_path, "spec.md")
    text = (tmp_path / "gaps.md").read_text()
    assert "No gaps found" in text


def test_write_outputs_appendix_includes_round_stats_and_qa(tmp_path):
    rounds = [ROUND_MIXED]
    stats = tally(rounds)
    write_outputs(rounds, stats, "design-doc", tmp_path, "spec.md")
    text = (tmp_path / "gaps.md").read_text()
    assert "Debate Appendix" in text
    assert "Round Statistics" in text
    assert "Full Q&A Log" in text


def test_write_outputs_results_json_roundtrip(tmp_path):
    rounds = [ROUND_MIXED, ROUND_ONE_PARTIAL]
    stats = tally(rounds)
    write_outputs(rounds, stats, "rfc", tmp_path, "rfc.md")
    data = json.loads((tmp_path / "results.json").read_text())
    assert len(data["rounds"]) == 2
    assert data["stats"]["verdict"] == "NOT READY"


# ---------------------------------------------------------------------------
# union_results
# ---------------------------------------------------------------------------

def test_union_results_basic(tmp_path):
    run1 = tmp_path / "run1"
    run2 = tmp_path / "run2"

    rounds1 = [_round(
        [_q(1, "BLOCKER", "What happens on unknown client_id?")],
        [_a(1, "CANNOT_ANSWER", "Not in doc.", "N/A")],
    )]
    rounds2 = [_round(
        [_q(1, "HIGH", "How is Redis recovery handled after fail-open?")],
        [_a(1, "PARTIALLY_ANSWERED", "Vague.", "Sec 2")],
    )]
    write_outputs(rounds1, tally(rounds1), "design-doc", run1, "spec.md")
    write_outputs(rounds2, tally(rounds2), "design-doc", run2, "spec.md")

    out = tmp_path / "union"
    union_results([run1 / "results.json", run2 / "results.json"], out)
    text = (out / "union.md").read_text()
    assert "unknown client_id" in text
    assert "Redis recovery" in text


def test_union_results_deduplication(tmp_path):
    run1 = tmp_path / "run1"
    run2 = tmp_path / "run2"

    same_q = "What happens on client_id mismatch?"
    rounds1 = [_round([_q(1, "BLOCKER", same_q)], [_a(1, "CANNOT_ANSWER")])]
    rounds2 = [_round([_q(1, "BLOCKER", same_q)], [_a(1, "CANNOT_ANSWER")])]
    write_outputs(rounds1, tally(rounds1), "design-doc", run1, "spec.md")
    write_outputs(rounds2, tally(rounds2), "design-doc", run2, "spec.md")

    out = tmp_path / "union"
    union_results([run1 / "results.json", run2 / "results.json"], out)
    text = (out / "union.md").read_text()
    # Should appear exactly once
    assert text.count(same_q) == 1


def test_union_results_missing_file(tmp_path):
    with pytest.raises(SystemExit):
        union_results([tmp_path / "nonexistent.json"], tmp_path / "out")


# ---------------------------------------------------------------------------
# _is_duplicate
# ---------------------------------------------------------------------------

def test_is_duplicate_exact_match():
    assert _is_duplicate("what happens on timeout?", ["what happens on timeout?"])


def test_is_duplicate_minor_wording_variation():
    # "the" insertion - still >85% similar
    assert _is_duplicate(
        "what happens when client_id is unknown?",
        ["what happens when the client_id is unknown?"],
    )


def test_is_duplicate_different_questions():
    assert not _is_duplicate(
        "what is the redis timeout?",
        ["how does rate limiting work?"],
    )


def test_is_duplicate_empty_seen():
    assert not _is_duplicate("anything", [])


# ---------------------------------------------------------------------------
# __version__
# ---------------------------------------------------------------------------

def test_version_is_string():
    assert isinstance(__version__, str)
    assert len(__version__.split(".")) == 3


# ---------------------------------------------------------------------------
# Tool schema sanity checks
# ---------------------------------------------------------------------------

def test_skeptic_tool_schema_required_fields():
    schema = SKEPTIC_TOOL["input_schema"]
    assert "questions" in schema["required"]
    assert "remaining" in schema["required"]
    items = schema["properties"]["questions"]["items"]
    assert "q_num" in items["required"]
    assert "tag" in items["required"]
    assert "text" in items["required"]


def test_advocate_tool_schema_required_fields():
    schema = ADVOCATE_TOOL["input_schema"]
    assert "answers" in schema["required"]
    items = schema["properties"]["answers"]["items"]
    assert "q_num" in items["required"]
    assert "status" in items["required"]
    assert "answer" in items["required"]
    assert "evidence" in items["required"]


def test_advocate_tool_status_enum_values():
    schema = ADVOCATE_TOOL["input_schema"]
    enum_vals = schema["properties"]["answers"]["items"]["properties"]["status"]["enum"]
    assert "ANSWERED" in enum_vals
    assert "CANNOT_ANSWER" in enum_vals
    assert "PARTIALLY_ANSWERED" in enum_vals
    assert "DEVELOPER_CONTEXT" in enum_vals


def test_skeptic_tool_tag_enum_values():
    schema = SKEPTIC_TOOL["input_schema"]
    enum_vals = schema["properties"]["questions"]["items"]["properties"]["tag"]["enum"]
    assert "BLOCKER" in enum_vals
    assert "HIGH" in enum_vals
    assert "MEDIUM" in enum_vals
    assert "CONTEXT" in enum_vals


# ---------------------------------------------------------------------------
# SKEPTIC_SYSTEM coverage
# ---------------------------------------------------------------------------

def test_skeptic_system_has_all_doc_types():
    expected = {"prd", "design-doc", "rfc", "api-spec", "runbook", "migration", "general"}
    assert set(SKEPTIC_SYSTEM.keys()) == expected


def test_skeptic_system_prompts_non_empty():
    for key, prompt in SKEPTIC_SYSTEM.items():
        assert len(prompt) > 50, f"Prompt for {key} is too short"


# ---------------------------------------------------------------------------
# _add_cache_control
# ---------------------------------------------------------------------------

def test_add_cache_control_adds_to_first_block():
    messages = [{
        "role": "user",
        "content": [
            {"type": "text", "text": "document content"},
            {"type": "text", "text": "instructions"},
        ],
    }]
    result = _add_cache_control(messages)
    first = result[0]["content"][0]
    assert first["cache_control"] == {"type": "ephemeral"}


def test_add_cache_control_does_not_touch_second_block():
    messages = [{
        "role": "user",
        "content": [
            {"type": "text", "text": "doc"},
            {"type": "text", "text": "instr"},
        ],
    }]
    result = _add_cache_control(messages)
    second = result[0]["content"][1]
    assert "cache_control" not in second


def test_add_cache_control_passthrough_string_content():
    messages = [{"role": "system", "content": "system prompt"}]
    result = _add_cache_control(messages)
    assert result[0]["content"] == "system prompt"


def test_add_cache_control_does_not_mutate_original():
    messages = [{"role": "user", "content": [{"type": "text", "text": "doc"}]}]
    _add_cache_control(messages)
    assert "cache_control" not in messages[0]["content"][0]


# ---------------------------------------------------------------------------
# _url_to_filename
# ---------------------------------------------------------------------------

def test_url_to_filename_confluence():
    url = "https://company.atlassian.net/wiki/spaces/ENG/pages/123456/My+Design+Doc"
    assert _url_to_filename(url) == "My+Design+Doc"


def test_url_to_filename_notion():
    url = "https://www.notion.so/workspace/My-RFC-abc123def456"
    assert _url_to_filename(url) == "My-RFC-abc123def456"


def test_url_to_filename_trailing_slash():
    url = "https://example.com/docs/spec/"
    assert _url_to_filename(url) == "spec"


def test_url_to_filename_root_url():
    url = "https://example.com/"
    assert _url_to_filename(url) == "document"


def test_url_to_filename_google_doc_edit():
    # Should return doc ID prefix, not "edit"
    url = "https://docs.google.com/document/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms/edit"
    result = _url_to_filename(url)
    assert result.startswith("google-doc-")
    assert "edit" not in result


def test_url_to_filename_google_doc_view():
    url = "https://docs.google.com/document/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms/view"
    result = _url_to_filename(url)
    assert result.startswith("google-doc-")
    assert "view" not in result


# ---------------------------------------------------------------------------
# _strip_html
# ---------------------------------------------------------------------------

def test_strip_html_basic():
    html = "<p>Hello <b>world</b></p>"
    assert "Hello" in _strip_html(html)
    assert "world" in _strip_html(html)
    assert "<" not in _strip_html(html)


def test_strip_html_removes_script():
    html = "<p>Content</p><script>alert('xss')</script>"
    result = _strip_html(html)
    assert "Content" in result
    assert "alert" not in result


def test_strip_html_removes_nav():
    html = "<nav>Menu</nav><p>Article text</p>"
    result = _strip_html(html)
    assert "Article text" in result
    assert "Menu" not in result


def test_strip_html_empty():
    assert _strip_html("") == ""


# ---------------------------------------------------------------------------
# run_debate - tested with mocked provider
# ---------------------------------------------------------------------------

def test_run_debate_returns_list():
    qs  = [{"q_num": 1, "tag": "BLOCKER", "text": "Q?"}]
    as_ = [{"q_num": 1, "status": "CANNOT_ANSWER", "answer": "No.", "evidence": "N/A"}]
    with patch("specaudit.ask_skeptic", return_value=(qs, "none")), \
         patch("specaudit.ask_advocate", return_value=as_):
        rounds = run_debate(MagicMock(), "doc text", "general", max_rounds=3)
    assert isinstance(rounds, list)


def test_run_debate_stops_on_convergence():
    qs = [{"q_num": i, "tag": "MEDIUM", "text": f"Q{i}"} for i in range(1, 6)]
    as_ = [{"q_num": i, "status": "ANSWERED", "answer": "A.", "evidence": "Sec"} for i in range(1, 6)]

    with patch("specaudit.ask_skeptic", return_value=(qs, "none")), \
         patch("specaudit.ask_advocate", return_value=as_):
        rounds = run_debate(MagicMock(), "doc", "general", max_rounds=5)
    # Skeptic says remaining=none after round 1 -> convergence -> stops at 1 round
    assert len(rounds) == 1


def test_run_debate_reaches_max_rounds():
    qs = [{"q_num": i, "tag": "HIGH", "text": f"Q{i}"} for i in range(1, 6)]
    as_ = [{"q_num": i, "status": "CANNOT_ANSWER", "answer": "Missing.", "evidence": "N/A"} for i in range(1, 6)]

    with patch("specaudit.ask_skeptic", return_value=(qs, "more to cover")), \
         patch("specaudit.ask_advocate", return_value=as_):
        rounds = run_debate(MagicMock(), "doc", "general", max_rounds=3)
    assert len(rounds) == 3


def test_run_debate_convergence_two_clean_rounds():
    qs  = [{"q_num": i, "tag": "MEDIUM", "text": f"Q{i}"} for i in range(1, 4)]
    as_ = [{"q_num": i, "status": "ANSWERED", "answer": "A.", "evidence": "Sec"} for i in range(1, 4)]

    with patch("specaudit.ask_skeptic", return_value=(qs, "some areas left")), \
         patch("specaudit.ask_advocate", return_value=as_):
        rounds = run_debate(MagicMock(), "doc", "general", max_rounds=5)
    # Two consecutive all-answered rounds trigger convergence
    assert len(rounds) == 2


def test_run_debate_default_max_rounds_is_3():
    """The library default should match the CLI default. Changing this is a behavior change."""
    import inspect
    from specaudit import run_debate as rd
    sig = inspect.signature(rd)
    assert sig.parameters["max_rounds"].default == 3


def test_run_debate_verbose_false_no_stdout(capsys):
    qs  = [{"q_num": 1, "tag": "MEDIUM", "text": "Q1"}]
    as_ = [{"q_num": 1, "status": "ANSWERED", "answer": "A.", "evidence": "Sec"}]

    with patch("specaudit.ask_skeptic", return_value=(qs, "none")), \
         patch("specaudit.ask_advocate", return_value=as_):
        run_debate(MagicMock(), "doc", "general", max_rounds=2, verbose=False)

    captured = capsys.readouterr()
    assert captured.out == ""


# ---------------------------------------------------------------------------
# load_document - routing and error handling
# ---------------------------------------------------------------------------

def test_load_document_routes_to_confluence():
    with patch("specaudit._fetch_confluence", return_value="confluence content") as m:
        result = load_document("https://company.atlassian.net/wiki/spaces/ENG/pages/123/Doc")
    m.assert_called_once()
    assert result == "confluence content"


def test_load_document_routes_to_notion():
    with patch("specaudit._fetch_notion", return_value="notion content") as m:
        result = load_document("https://www.notion.so/workspace/My-Doc-abc123def456abcd")
    m.assert_called_once()
    assert result == "notion content"


def test_load_document_routes_to_google_doc():
    with patch("specaudit._fetch_google_doc", return_value="gdoc content") as m:
        result = load_document("https://docs.google.com/document/d/1Bxi/edit")
    m.assert_called_once()
    assert result == "gdoc content"


def test_load_document_routes_to_generic_url():
    with patch("specaudit._fetch_generic_url", return_value="web content") as m:
        result = load_document("https://example.com/spec.html")
    m.assert_called_once()
    assert result == "web content"


def test_load_document_reads_local_file(tmp_path):
    f = tmp_path / "spec.md"
    f.write_text("# My Spec\n\nContent here.")
    assert load_document(str(f)) == "# My Spec\n\nContent here."


def test_load_document_missing_file_exits():
    with pytest.raises(SystemExit):
        load_document("/nonexistent/path/to/spec.md")


# ---------------------------------------------------------------------------
# URL fetcher HTTP error paths
# ---------------------------------------------------------------------------

def test_fetch_confluence_401_exits(monkeypatch):
    monkeypatch.setenv("CONFLUENCE_USER", "user@example.com")
    monkeypatch.setenv("CONFLUENCE_API_TOKEN", "token123")
    err = HTTPError("url", 401, "Unauthorized", {}, None)
    with patch("specaudit.urlopen", side_effect=err):
        with pytest.raises(SystemExit, match="401"):
            _fetch_confluence("https://company.atlassian.net/wiki/spaces/ENG/pages/123/Doc")


def test_fetch_confluence_403_exits(monkeypatch):
    monkeypatch.setenv("CONFLUENCE_USER", "user@example.com")
    monkeypatch.setenv("CONFLUENCE_API_TOKEN", "token123")
    err = HTTPError("url", 403, "Forbidden", {}, None)
    with patch("specaudit.urlopen", side_effect=err):
        with pytest.raises(SystemExit, match="403"):
            _fetch_confluence("https://company.atlassian.net/wiki/spaces/ENG/pages/123/Doc")


def test_fetch_confluence_404_exits(monkeypatch):
    monkeypatch.setenv("CONFLUENCE_USER", "user@example.com")
    monkeypatch.setenv("CONFLUENCE_API_TOKEN", "token123")
    err = HTTPError("url", 404, "Not Found", {}, None)
    with patch("specaudit.urlopen", side_effect=err):
        with pytest.raises(SystemExit, match="404"):
            _fetch_confluence("https://company.atlassian.net/wiki/spaces/ENG/pages/123/Doc")


def test_fetch_confluence_missing_env_exits(monkeypatch):
    monkeypatch.delenv("CONFLUENCE_USER", raising=False)
    monkeypatch.delenv("CONFLUENCE_API_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="CONFLUENCE"):
        _fetch_confluence("https://company.atlassian.net/wiki/spaces/ENG/pages/123/Doc")


def test_fetch_google_doc_403_exits():
    err = HTTPError("url", 403, "Forbidden", {}, None)
    with patch("specaudit.urlopen", side_effect=err):
        with pytest.raises(SystemExit, match="401/403"):
            _fetch_google_doc("https://docs.google.com/document/d/1BxiMVs0/edit")


def test_fetch_google_doc_404_exits():
    err = HTTPError("url", 404, "Not Found", {}, None)
    with patch("specaudit.urlopen", side_effect=err):
        with pytest.raises(SystemExit, match="404"):
            _fetch_google_doc("https://docs.google.com/document/d/1BxiMVs0/edit")


def test_fetch_generic_url_401_exits():
    err = HTTPError("url", 401, "Unauthorized", {}, None)
    with patch("specaudit.urlopen", side_effect=err):
        with pytest.raises(SystemExit, match="401"):
            _fetch_generic_url("https://example.com/private")


def test_fetch_generic_url_404_exits():
    err = HTTPError("url", 404, "Not Found", {}, None)
    with patch("specaudit.urlopen", side_effect=err):
        with pytest.raises(SystemExit, match="404"):
            _fetch_generic_url("https://example.com/missing")


# ---------------------------------------------------------------------------
# _strip_html - head tag suppressed
# ---------------------------------------------------------------------------

def test_strip_html_suppresses_head_title():
    html = "<html><head><title>Page Title</title></head><body><p>Body content</p></body></html>"
    result = _strip_html(html)
    assert "Body content" in result
    assert "Page Title" not in result


# ---------------------------------------------------------------------------
# detect_doc_type - word-boundary false positive prevention
# ---------------------------------------------------------------------------

def test_detect_doc_type_rapid_not_api_spec():
    # "api" is a substring of "rapid" - should not match api-spec
    assert detect_doc_type("rapid-deployment.md", "") == "general"


def test_detect_doc_type_capability_not_api_spec():
    # "api" is a substring of "capability"
    assert detect_doc_type("capability-overview.md", "") == "general"


def test_detect_doc_type_api_prefix_matches():
    # "api" at word boundary does match
    assert detect_doc_type("api-design.md", "") == "api-spec"


def test_detect_doc_type_hyphenated_api_matches():
    # "api" separated by a hyphen is a clear word boundary
    assert detect_doc_type("my-api.md", "") == "api-spec"


def test_detect_doc_type_api_in_content_matches():
    # "api" in content preview still matches even when filename is neutral
    assert detect_doc_type("spec.md", "This documents the api endpoints") == "api-spec"


# ---------------------------------------------------------------------------
# tally - unanswered_medium tracking
# ---------------------------------------------------------------------------

def test_tally_unanswered_medium_present_in_result():
    s = tally([ROUND_ALL_ANSWERED])
    assert "unanswered_medium" in s


def test_tally_answered_medium_not_counted():
    r = _round(
        [_q(1, "MEDIUM", "Nice to have?")],
        [_a(1, "ANSWERED")],
    )
    s = tally([r])
    assert s["unanswered_medium"] == 0
    assert s["medium"] == 1  # tag count still records it


def test_tally_unanswered_medium_counted():
    r = _round(
        [_q(1, "MEDIUM", "Optional detail?")],
        [_a(1, "CANNOT_ANSWER")],
    )
    s = tally([r])
    assert s["unanswered_medium"] == 1


def test_tally_partial_medium_counted_as_unanswered():
    r = _round(
        [_q(1, "MEDIUM", "Nice to have?")],
        [_a(1, "PARTIALLY_ANSWERED")],
    )
    s = tally([r])
    assert s["unanswered_medium"] == 1


def test_write_outputs_effort_zero_when_no_gaps(tmp_path):
    rounds = [ROUND_ALL_ANSWERED]
    stats = tally(rounds)
    write_outputs(rounds, stats, "general", tmp_path, "spec.md")
    text = (tmp_path / "gaps.md").read_text()
    # Zero gaps means zero hours of author work
    assert "~0.0h" in text or "~0h" in text


def test_write_outputs_effort_recalibrated_to_realistic_minutes(tmp_path):
    # New heuristic: BLOCKER=45min, HIGH=20min, MEDIUM=10min.
    # 1 unanswered blocker should produce ~0.8h, not ~0.2h (old 9-min math).
    r = _round(
        [_q(1, "BLOCKER", "Big question?")],
        [_a(1, "CANNOT_ANSWER")],
    )
    rounds = [r]
    stats = tally(rounds)
    write_outputs(rounds, stats, "general", tmp_path, "spec.md")
    text = (tmp_path / "gaps.md").read_text()
    # 45 min = 0.75h, rounded to 0.8h. Old code would have shown ~0.2h.
    assert "~0.8h" in text
    assert "~0.2h" not in text


def test_write_outputs_effort_combines_all_tiers(tmp_path):
    # 1 BLOCKER + 1 HIGH + 1 MEDIUM unanswered = 45 + 20 + 10 = 75 min = 1.2h (rounded)
    r = _round(
        [_q(1, "BLOCKER", "?"), _q(2, "HIGH", "?"), _q(3, "MEDIUM", "?")],
        [_a(1, "CANNOT_ANSWER"), _a(2, "CANNOT_ANSWER"), _a(3, "CANNOT_ANSWER")],
    )
    rounds = [r]
    stats = tally(rounds)
    write_outputs(rounds, stats, "general", tmp_path, "spec.md")
    text = (tmp_path / "gaps.md").read_text()
    assert "~1.2h" in text


def test_write_outputs_round_stats_table_has_no_blank_rows(tmp_path):
    """Regression: the round-stats table used to get a blank line between every row
    because list elements ended in \\n and got joined with \\n. That breaks markdown
    table rendering. Rows must be consecutive \\n-separated lines."""
    r1 = _round(
        [_q(1, "BLOCKER", "Q1")],
        [_a(1, "CANNOT_ANSWER")],
    )
    r2 = _round(
        [_q(1, "HIGH", "Q1")],
        [_a(1, "ANSWERED")],
    )
    rounds = [r1, r2]
    stats = tally(rounds)
    write_outputs(rounds, stats, "general", tmp_path, "spec.md")
    text = (tmp_path / "gaps.md").read_text()
    # Find the table block and ensure no blank line appears between data rows
    lines = text.split("\n")
    # The table separator is the |---|---| line; the next two lines must be data rows
    sep_idx = next(i for i, ln in enumerate(lines) if ln.startswith("|-------"))
    row1 = lines[sep_idx + 1]
    row2 = lines[sep_idx + 2]
    assert row1.startswith("| 1 "), f"expected row 1 right after separator, got {row1!r}"
    assert row2.startswith("| 2 "), f"expected row 2 right after row 1, got {row2!r}"


def test_write_outputs_title_and_footer(tmp_path):
    rounds = [ROUND_MIXED]
    stats = tally(rounds)
    write_outputs(rounds, stats, "design-doc", tmp_path, "spec.md")
    text = (tmp_path / "gaps.md").read_text()
    assert text.startswith("# SpecAudit")
    assert "End of SpecAudit report" in text


def test_write_outputs_effort_line_marks_estimate_as_rough(tmp_path):
    # The output must flag the estimate as rough - precision implies false credibility
    r = _round(
        [_q(1, "BLOCKER", "?")],
        [_a(1, "CANNOT_ANSWER")],
    )
    rounds = [r]
    stats = tally(rounds)
    write_outputs(rounds, stats, "general", tmp_path, "spec.md")
    text = (tmp_path / "gaps.md").read_text()
    assert "Rough estimate" in text or "rough estimate" in text


# ---------------------------------------------------------------------------
# _strip_html - table structure preservation
# ---------------------------------------------------------------------------

def test_strip_html_table_cells_tab_separated():
    html = "<table><tr><td>cell1</td><td>cell2</td></tr></table>"
    result = _strip_html(html)
    # Old bug: returned 'cell1cell2'. New behavior: cells separated.
    assert "cell1" in result
    assert "cell2" in result
    assert "cell1cell2" not in result


def test_strip_html_table_rows_newline_separated():
    html = (
        "<table>"
        "<tr><td>r1c1</td><td>r1c2</td></tr>"
        "<tr><td>r2c1</td><td>r2c2</td></tr>"
        "</table>"
    )
    result = _strip_html(html)
    # Each row should end up on its own line
    lines = [ln.strip() for ln in result.split("\n") if ln.strip()]
    assert any("r1c1" in ln and "r1c2" in ln for ln in lines)
    assert any("r2c1" in ln and "r2c2" in ln for ln in lines)
    # And the two rows must NOT collapse into one line
    assert not any("r1c2" in ln and "r2c1" in ln for ln in lines)


def test_strip_html_table_with_headers():
    html = (
        "<table>"
        "<tr><th>Setting</th><th>Default</th></tr>"
        "<tr><td>timeout</td><td>30s</td></tr>"
        "</table>"
    )
    result = _strip_html(html)
    assert "Setting" in result and "Default" in result
    assert "timeout" in result and "30s" in result
    # Headers separated, not mashed
    assert "SettingDefault" not in result


# ---------------------------------------------------------------------------
# Provider - missing API key
# ---------------------------------------------------------------------------

def test_provider_missing_anthropic_key_exits_friendly(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    from specaudit import Provider
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY"):
        Provider("anthropic")


def test_provider_missing_openai_key_exits_friendly(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    from specaudit import Provider
    with pytest.raises(SystemExit, match="OPENAI_API_KEY"):
        Provider("openai")


def test_provider_with_key_set_does_not_exit(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake")
    from specaudit import Provider
    p = Provider("anthropic")
    assert p.name == "anthropic"


# ---------------------------------------------------------------------------
# detect_doc_type - hyphen/underscore normalization
# ---------------------------------------------------------------------------

def test_detect_doc_type_design_doc_hyphenated_filename():
    # 'design-doc.md' must detect as design-doc (was broken: returned general)
    assert detect_doc_type("design-doc.md", "") == "design-doc"


def test_detect_doc_type_feature_spec_underscored_filename():
    # 'feature_spec.md' must detect as prd (was broken: returned general)
    assert detect_doc_type("feature_spec.md", "") == "prd"


def test_detect_doc_type_on_call_hyphenated_filename():
    assert detect_doc_type("on-call.md", "") == "runbook"


def test_detect_doc_type_user_story_hyphenated_filename():
    assert detect_doc_type("user-story.md", "") == "prd"


def test_detect_doc_type_normalization_does_not_break_word_boundary():
    # The normalization must not cause 'rapid-deployment.md' to match 'api'.
    # rapid -> rapid (no api), deployment -> deployment (no api)
    assert detect_doc_type("rapid-deployment.md", "") == "general"
    assert detect_doc_type("capability-overview.md", "") == "general"


# ---------------------------------------------------------------------------
# _to_openai_tool - schema conversion
# ---------------------------------------------------------------------------

def test_to_openai_tool_structure():
    result = _to_openai_tool(SKEPTIC_TOOL)
    assert result["type"] == "function"
    assert "function" in result


def test_to_openai_tool_preserves_name():
    result = _to_openai_tool(SKEPTIC_TOOL)
    assert result["function"]["name"] == SKEPTIC_TOOL["name"]


def test_to_openai_tool_preserves_description():
    result = _to_openai_tool(SKEPTIC_TOOL)
    assert result["function"]["description"] == SKEPTIC_TOOL["description"]


def test_to_openai_tool_renames_input_schema_to_parameters():
    result = _to_openai_tool(SKEPTIC_TOOL)
    assert "parameters" in result["function"]
    assert "input_schema" not in result["function"]
    assert result["function"]["parameters"] == SKEPTIC_TOOL["input_schema"]


def test_to_openai_tool_advocate_roundtrip():
    result = _to_openai_tool(ADVOCATE_TOOL)
    assert result["function"]["name"] == "submit_answers"
    assert result["function"]["parameters"]["properties"]["answers"]["type"] == "array"


# ---------------------------------------------------------------------------
# _doc_block - must not contain cache_control (Anthropic-specific, lives in _call_anthropic)
# ---------------------------------------------------------------------------

def test_doc_block_has_no_cache_control():
    block = _doc_block("some document content")
    assert "cache_control" not in block


def test_doc_block_type_is_text():
    block = _doc_block("content")
    assert block["type"] == "text"


def test_doc_block_includes_document_content():
    block = _doc_block("my spec content")
    assert "my spec content" in block["text"]


# ---------------------------------------------------------------------------
# _fetch_notion - HTTP error paths
# ---------------------------------------------------------------------------

def test_fetch_notion_missing_env_exits(monkeypatch):
    monkeypatch.delenv("NOTION_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="NOTION_API_KEY"):
        _fetch_notion("https://www.notion.so/workspace/My-Page-abc123def456abcd1234567890abcdef")


def test_fetch_notion_401_exits(monkeypatch):
    monkeypatch.setenv("NOTION_API_KEY", "secret")
    err = HTTPError("url", 401, "Unauthorized", {}, None)
    with patch("specaudit.urlopen", side_effect=err):
        with pytest.raises(SystemExit, match="401"):
            _fetch_notion("https://www.notion.so/workspace/My-Page-abc123def456abcd1234567890abcdef")


def test_fetch_notion_403_exits(monkeypatch):
    monkeypatch.setenv("NOTION_API_KEY", "secret")
    err = HTTPError("url", 403, "Forbidden", {}, None)
    with patch("specaudit.urlopen", side_effect=err):
        with pytest.raises(SystemExit, match="403"):
            _fetch_notion("https://www.notion.so/workspace/My-Page-abc123def456abcd1234567890abcdef")


def test_fetch_notion_404_exits(monkeypatch):
    monkeypatch.setenv("NOTION_API_KEY", "secret")
    err = HTTPError("url", 404, "Not Found", {}, None)
    with patch("specaudit.urlopen", side_effect=err):
        with pytest.raises(SystemExit, match="404"):
            _fetch_notion("https://www.notion.so/workspace/My-Page-abc123def456abcd1234567890abcdef")


# ---------------------------------------------------------------------------
# ask_skeptic - gap context passed in later rounds
# ---------------------------------------------------------------------------

def test_ask_skeptic_round1_no_prior_context():
    """Round 1 sends no prior context to the Skeptic."""
    provider = MagicMock()
    provider.call_tool.return_value = {
        "questions": [_q(1, "BLOCKER", "What happens on timeout?")],
        "remaining": "auth flows",
    }
    ask_skeptic(provider, "doc content", "general", prior_rounds=[], round_num=1)
    call_args = provider.call_tool.call_args
    # The user message text should NOT contain prior round info
    messages = call_args.kwargs.get("messages") or call_args[1].get("messages") or call_args[0][3]
    user_text = messages[0]["content"][1]["text"]
    assert "Prior rounds" not in user_text
    assert "Round 1" in user_text


def test_ask_skeptic_round2_includes_gap_answers():
    """Round 2+ Skeptic receives the Advocate's unanswered answers, not just question list."""
    provider = MagicMock()
    provider.call_tool.return_value = {
        "questions": [_q(1, "HIGH", "Follow-up?")],
        "remaining": "none",
    }
    prior = [_round(
        [_q(1, "BLOCKER", "What is the timeout?")],
        [_a(1, "CANNOT_ANSWER", "Not defined in the document.", "N/A")],
        remaining="auth flows",
    )]
    ask_skeptic(provider, "doc content", "general", prior_rounds=prior, round_num=2)
    call_args = provider.call_tool.call_args
    messages = call_args.kwargs.get("messages") or call_args[1].get("messages") or call_args[0][3]
    user_text = messages[0]["content"][1]["text"]
    # Skeptic should see the gap answer, not just "questions already asked"
    assert "CANNOT_ANSWER" in user_text or "Unanswered gaps" in user_text
    assert "What is the timeout?" in user_text


def test_ask_skeptic_round2_answered_questions_not_in_gaps():
    """Answered questions from prior rounds should NOT appear in the gap section."""
    provider = MagicMock()
    provider.call_tool.return_value = {
        "questions": [_q(1, "HIGH", "New question?")],
        "remaining": "none",
    }
    prior = [_round(
        [_q(1, "HIGH", "What is the SLA?")],
        [_a(1, "ANSWERED", "99.9% uptime.", "Sec 3")],
        remaining="error handling",
    )]
    ask_skeptic(provider, "doc content", "general", prior_rounds=prior, round_num=2)
    call_args = provider.call_tool.call_args
    messages = call_args.kwargs.get("messages") or call_args[1].get("messages") or call_args[0][3]
    user_text = messages[0]["content"][1]["text"]
    # The answered question should appear in "questions asked" list but not in gaps
    assert "What is the SLA?" in user_text
    assert "99.9% uptime" not in user_text  # answer text should NOT appear for answered questions


# ---------------------------------------------------------------------------
# Mock provider - lets users try the full pipeline with no API key.
# These tests assert the key-skip path, the fixture replay, and the mock-
# disclaimer plumbing all work end-to-end.
# ---------------------------------------------------------------------------

def test_mock_provider_does_not_require_api_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    # Must not call sys.exit
    p = Provider("mock")
    assert p.name == "mock"


def test_mock_provider_call_tool_returns_questions_and_advances(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    p = Provider("mock")
    skeptic_system = SKEPTIC_SYSTEM["design-doc"]
    r1 = p.call_tool(skeptic_system, [SKEPTIC_TOOL], "submit_questions", messages=[])
    assert "questions" in r1 and len(r1["questions"]) >= 3
    assert all("q_num" in q and "tag" in q and "text" in q for q in r1["questions"])
    # Next call advances to the next round's fixture
    r2 = p.call_tool(skeptic_system, [SKEPTIC_TOOL], "submit_questions", messages=[])
    assert r2["questions"] != r1["questions"]


def test_mock_provider_advocate_answers_match_question_count(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    p = Provider("mock")
    skeptic_system = SKEPTIC_SYSTEM["prd"]
    q = p.call_tool(skeptic_system, [SKEPTIC_TOOL], "submit_questions", messages=[])
    a = p.call_tool("advocate system", [ADVOCATE_TOOL], "submit_answers", messages=[])
    # One answer per question, with the structured fields the rest of the pipeline expects
    assert len(a["answers"]) == len(q["questions"])
    assert all("status" in ans and "evidence" in ans for ans in a["answers"])


def test_mock_provider_fallback_for_unknown_doc_type(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    p = Provider("mock")
    # The 'rfc' lens has no specific fixture, so the mock falls back to _MOCK_FALLBACK
    q = p.call_tool(SKEPTIC_SYSTEM["rfc"], [SKEPTIC_TOOL], "submit_questions", messages=[])
    assert "questions" in q and len(q["questions"]) >= 3


def test_mock_provider_full_debate_runs_without_key(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    p = Provider("mock")
    rounds = run_debate(p, "doc content", "design-doc", max_rounds=3, verbose=False)
    assert len(rounds) >= 1
    stats = tally(rounds)
    write_outputs(rounds, stats, "design-doc", tmp_path, "test.md", is_mock=True)
    assert (tmp_path / "gaps.md").exists()
    assert (tmp_path / "results.json").exists()


def test_write_outputs_mock_flag_adds_disclaimer(tmp_path):
    rounds = [{
        "round": 1,
        "questions":  [{"q_num": 1, "tag": "BLOCKER", "text": "Q1"}],
        "answers":    [{"q_num": 1, "status": "CANNOT_ANSWER", "answer": "n/a", "evidence": "n/a"}],
        "remaining": "none",
    }]
    stats = tally(rounds)
    write_outputs(rounds, stats, "design-doc", tmp_path, "test.md", is_mock=True)
    text = (tmp_path / "gaps.md").read_text()
    assert "Mock output" in text
    assert "canned" in text.lower()
    assert "real audit" in text.lower()


def test_write_outputs_without_mock_flag_has_no_disclaimer(tmp_path):
    rounds = [{
        "round": 1,
        "questions":  [{"q_num": 1, "tag": "BLOCKER", "text": "Q1"}],
        "answers":    [{"q_num": 1, "status": "CANNOT_ANSWER", "answer": "n/a", "evidence": "n/a"}],
        "remaining": "none",
    }]
    stats = tally(rounds)
    write_outputs(rounds, stats, "design-doc", tmp_path, "test.md")  # default is_mock=False
    text = (tmp_path / "gaps.md").read_text()
    assert "Mock output" not in text


def test_anthropic_provider_still_requires_api_key(monkeypatch):
    """Regression: the mock-skip clause must not loosen the real-provider check."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(SystemExit) as excinfo:
        Provider("anthropic")
    assert "ANTHROPIC_API_KEY" in str(excinfo.value)
