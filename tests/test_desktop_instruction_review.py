import io
import json
from unittest.mock import Mock

import pytest

from local_ai_hub import caveman_instructions as instructions


def _reply(monkeypatch, content):
    opener = Mock()
    body = {"choices": [{"message": {"content": content}}]}
    opener.open.return_value = io.BytesIO(json.dumps(body).encode())
    monkeypatch.setattr(instructions, "build_opener", lambda *_: opener)
    return opener


def test_title_is_preserved_outside_generated_body(monkeypatch):
    opener = _reply(monkeypatch, "Run tests.")
    candidate = instructions.compress_with_caveman(
        "# Before committing\r\n\r\nPlease run tests.", model="fixture", endpoint="http://127.0.0.1:11434",
    )
    assert candidate == "# Before committing\n\nRun tests."
    payload = json.loads(opener.open.call_args.args[0].data)
    assert payload["messages"][-1]["content"] == "Please run tests."


@pytest.mark.parametrize("extra", [
    {"equivalent": "true"}, {"equivalent": 1}, {"unresolved": ["missing step"]},
    {"changed": [False]}, {"equivalent": None},
])
def test_review_rejects_noncanonical_full_verdict(monkeypatch, extra):
    review = dict(equivalent=True, missing=[], changed=[], weakened=[], uncertain=[])
    _reply(monkeypatch, json.dumps({**review, **extra}))
    with pytest.raises(ValueError, match="invalid verdict"):
        instructions.review_instruction_semantics(
            "Run tests.", "Test.", model="fixture", endpoint="http://127.0.0.1:11434",
        )


def test_review_schema_requires_issue_lists_and_rejects_partial_result(monkeypatch):
    opener = _reply(monkeypatch, '{"equivalent":true}')
    with pytest.raises(ValueError, match="omitted issue lists"):
        instructions.review_instruction_semantics(
            "Run tests.", "Test.", model="fixture", endpoint="http://127.0.0.1:11434",
        )
    payload = json.loads(opener.open.call_args.args[0].data)
    schema = payload["response_format"]["json_schema"]["schema"]
    assert set(schema["required"]) == {"equivalent", "missing", "weakened", "changed", "uncertain"}
    assert set(schema["required"]) == set(schema["properties"])


@pytest.mark.parametrize("candidate", [
    "Always verify before publishing.",
    "Always test.",
    "Never test before publishing.",
])
def test_review_preserves_both_inputs_and_uncertainty(monkeypatch, candidate):
    original = "Please make sure that you always test before publishing."
    verdict = dict(equivalent=False, missing=[], changed=[], weakened=[], uncertain=["scope"])
    opener = _reply(monkeypatch, json.dumps(verdict))
    result = instructions.review_instruction_semantics(
        original, candidate, model="qwen2.5-coder:7b", endpoint="http://127.0.0.1:11434",
    )
    assert not result["equivalent"] and result["uncertain"]
    assert "source line 1" in result["changed"][0]
    prompt = json.loads(opener.open.call_args.args[0].data)["messages"][-1]["content"]
    assert original in prompt and candidate in prompt
    assert "equivalent" in prompt and "uncertain" in prompt


@pytest.mark.parametrize("classification", ["equivalent", "uncertain", "changed", "missing", "weakened"])
def test_exact_lead_in_uses_strict_classification(monkeypatch, classification):
    original = "Please make sure that you always test before publishing."
    candidate = "Always test before publishing."
    opener = _reply(monkeypatch, json.dumps({"verdict": classification}))
    review = instructions.review_instruction_semantics(
        original, candidate, model="qwen2.5-coder:7b", endpoint="http://127.0.0.1:11434",
    )
    payload = json.loads(opener.open.call_args.args[0].data)
    prompt = payload["messages"][-1]["content"]
    assert original in prompt and candidate in prompt
    assert payload["response_format"]["json_schema"]["schema"]["required"] == ["verdict"]
    assert review["equivalent"] == (classification == "equivalent")
    for key in ("missing", "changed", "weakened", "uncertain"):
        assert bool(review[key]) == (classification == key)


@pytest.mark.parametrize("verdict", ["equ", "Equivalent", "", None])
def test_unknown_short_verdict_is_never_an_approval(monkeypatch, verdict):
    _reply(monkeypatch, json.dumps({"verdict": verdict}))
    with pytest.raises(ValueError, match="invalid classification"):
        instructions.review_instruction_semantics(
            "Ensure that you never skip tests.", "Never skip tests.",
            model="qwen2.5-coder:7b", endpoint="http://127.0.0.1:11434",
        )


@pytest.mark.parametrize("missing", ["missing", "changed", "weakened", "uncertain"])
def test_no_category_can_be_omitted_from_full_review(monkeypatch, missing):
    review = dict(equivalent=True, missing=[], changed=[], weakened=[], uncertain=[])
    del review[missing]
    _reply(monkeypatch, json.dumps(review))
    with pytest.raises(ValueError, match="omitted issue lists"):
        instructions.review_instruction_semantics(
            "Run tests.", "Test.", model="qwen2.5-coder:7b", endpoint="http://127.0.0.1:11434",
        )


def test_duplicate_verdict_cannot_hide_a_rejection(monkeypatch):
    _reply(monkeypatch, '{"verdict":"changed","verdict":"equivalent"}')
    with pytest.raises(ValueError):
        instructions.review_instruction_semantics(
            "Ensure that you never skip tests.", "Never skip tests.",
            model="qwen2.5-coder:7b", endpoint="http://127.0.0.1:11434",
        )


def test_ambiguous_classification_cannot_approve(monkeypatch):
    _reply(monkeypatch, '{"verdict":"equivalent","uncertain":["scope"]}')
    with pytest.raises(ValueError, match="invalid classification"):
        instructions.review_instruction_semantics(
            "Ensure that you never skip tests.", "Never skip tests.",
            model="qwen2.5-coder:7b", endpoint="http://127.0.0.1:11434",
        )


@pytest.mark.parametrize("model", ["qwen2.5-coder:3b", "qwen2.5-coder:14b", "other:7b"])
def test_default_review_keeps_issue_lists_for_lead_ins(monkeypatch, model):
    opener = _reply(monkeypatch, '{"verdict":"equivalent"}')
    with pytest.raises(ValueError, match="invalid verdict"):
        instructions.review_instruction_semantics(
            "Ensure that you always test.", "Always test.",
            model=model, endpoint="http://127.0.0.1:11434",
        )
    schema = json.loads(opener.open.call_args.args[0].data)["response_format"]["json_schema"]["schema"]
    assert set(schema["required"]) == {"equivalent", "missing", "changed", "weakened", "uncertain"}


def test_windows_lead_in_uses_the_same_review_as_lf(monkeypatch):
    source = "# Checks\r\n\r\nPlease make sure that you always test.\r\n"
    candidate = "# Checks\n\nAlways test."
    opener = _reply(monkeypatch, '{"verdict":"equivalent"}')
    review = instructions.review_instruction_semantics(
        source, candidate, model="qwen2.5-coder:7b-instruct-q4_K_M", endpoint="http://127.0.0.1:11434",
    )
    assert review["equivalent"]
    prompt = json.loads(opener.open.call_args.args[0].data)["messages"][-1]["content"]
    assert source.replace("\r\n", "\n") in prompt and candidate in prompt


def test_7b_rejection_points_to_original_lines_without_echoing_invented_text(monkeypatch):
    _reply(monkeypatch, json.dumps(dict(equivalent=True, missing=["make make"], changed=[],
                                       weakened=[], uncertain=["   "])))
    result = instructions.review_instruction_semantics(
        "# Checks\r\n\r\nAlways run tests.\r\nAlways format private.txt.",
        "# Checks\n\nAlways run tests.", model="qwen2.5-coder:7b", endpoint="http://127.0.0.1:11434",
    )
    assert result["equivalent"] is False
    assert result["missing"] and result["uncertain"]
    assert "make make" not in str(result) and "private.txt" not in str(result)


def test_missing_steps_are_rejected_before_review(tmp_path):
    source = tmp_path / "project" / "AGENTS.md"
    source.parent.mkdir()
    original = "# Before committing\n\nAlways run tests before committing.\nAlways format code before committing."
    source.write_text(original, encoding="utf-8")
    reviewer = Mock()
    with pytest.raises(ValueError, match="mandatory instruction"):
        instructions.stage_instruction(
            source, tmp_path / "stage",
            lambda _: "# Before committing\n\n- Run ver before commit.\n.. Format format code add.",
            reviewer,
        )
    reviewer.assert_not_called()
    assert source.read_text(encoding="utf-8") == original


@pytest.mark.parametrize(("original", "candidate"), [
    ("If offline, always use the local cache.", "Always use the local cache."),
    ("Pokud testy selžou, nikdy změny nepublikuj.", "Nikdy změny nepublikuj."),
    ("Always test before publishing.", "Always test after publishing."),
])
def test_dropped_condition_blocks_staging(tmp_path, original, candidate):
    source = tmp_path / "project" / "AGENTS.md"
    source.parent.mkdir()
    source.write_text(original, encoding="utf-8")
    reviewer = Mock()
    with pytest.raises(ValueError, match="mandatory instruction"):
        instructions.stage_instruction(source, tmp_path / "stage", lambda _: candidate, reviewer)
    reviewer.assert_not_called()
    assert source.read_text(encoding="utf-8") == original


def test_polite_lead_in_is_shortened_without_rephrasing_mandatory_steps():
    original = "# Checks\n\nPlease make sure that you always verify the build.\nEnsure that you never skip tests."
    result = instructions.compress_with_caveman(original, model="fixture", endpoint="http://127.0.0.1:11434")
    assert result == "# Checks\n\nAlways verify the build.\nNever skip tests."


def test_reviewed_manifest_round_trip_preserves_crlf_and_rejects_stale_digest(tmp_path):
    source = tmp_path / "project" / "AGENTS.md"
    source.parent.mkdir()
    original = b"# Checks\r\n\r\nPlease make sure that you always run tests.\r\n"
    source.write_bytes(original)
    review = {"equivalent": True, "missing": [], "weakened": [], "changed": [], "uncertain": []}
    stage = tmp_path / "stage"
    result = instructions.stage_instruction(
        source, stage,
        lambda text: instructions.compress_with_caveman(text, model="fixture", endpoint="http://127.0.0.1:11434"),
        lambda *_: review,
    )
    manifest = result.backup.parent / "manifest.json"

    def perform(action, digest=""):
        return instructions.reviewed_instruction_manifest(
            manifest, repository_root=source.parent, stage_root=stage, action=action, expected_digest=digest,
        )

    receipt = perform("inspect")
    assert source.read_bytes() == original
    with pytest.raises(ValueError, match="digest changed"):
        perform("apply", "0" * 64)
    assert source.read_bytes() == original
    assert perform("apply", receipt["manifest_sha256"])["status"] == "applied"
    assert source.read_bytes() == b"# Checks\r\n\r\nAlways run tests."
    assert perform("restore", receipt["manifest_sha256"])["status"] == "staged"
    assert source.read_bytes() == original
