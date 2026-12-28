"""Distinct exact source process locations must not overwrite one legacy ID."""
from copy import deepcopy
import hashlib
import json

import pytest
from local_ai_hub import treesitter_parser as parser
from local_ai_hub import repo_knowledge_discovery as discovery
from local_ai_hub.repo_knowledge import RepoKnowledgeStore, _digest_value
from local_ai_hub.source_business_sequences import source_call_sequence_processes
from local_ai_hub.source_business_guards import source_state_transition_processes

PHP_ONE = '<?php function fee($paid) { if ($paid) return "approved"; return "pending"; }'
PHP_TWO = PHP_ONE + '\nfunction cancel($paid) { if ($paid) return "approved"; return "pending"; }'
CS_TWO = ('class C { void A(Order order) { if (order.Status == "pending") { order.Status = "paid"; } }\n'
          'void B(Order order) { if (order.Status == "pending") { order.Status = "paid"; } } }')


def require_parser(language):
    if not parser.is_treesitter_available(language):
        pytest.skip(f"actual {language} parser unavailable")


def project(tmp_path, suffix, source):
    root = tmp_path / "project"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    path = root / ("Policy" + suffix)
    digest = write_source(path, source)
    return root, path, digest


def write_source(path, source):
    path.write_text(source, encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def current_processes(root, digest=None):
    records = [row["record"] for row in RepoKnowledgeStore(root).catalog()["records"] if row["record"]["kind"] == "process"]
    return records if digest is None else [record for record in records if record["evidence"][0]["content_digest"] == digest]


def legacy_id(path, model, card):
    return "auto-proc-" + _digest_value([
        "preprocess-process-v1", path.name, model, card["process_flow"],
        [{key: value for key, value in item.items() if key != "line_start"} for item in card["evidence"]],
    ])[:24]


def config(root):
    return {"security": {"allowed_roots": [str(root)]}}


@pytest.mark.parametrize(("language", "suffix", "source", "model", "extract"), [
 ("php", ".php", PHP_TWO, "source-ast-sequence", source_call_sequence_processes),
 ("csharp", ".cs", CS_TWO, "source-ast-transition", source_state_transition_processes),
])
def test_current_duplicate_locations_keep_two_distinct_citations_and_replay(tmp_path, language, suffix, source, model, extract):
    require_parser(language)
    root, path, digest = project(tmp_path, suffix, source)
    cards = extract(path, digest)
    assert [card["evidence"][0]["line_start"] for card in cards] == [1, 2]
    assert cards[0]["process_flow"] == cards[1]["process_flow"]
    legacy = legacy_id(path, model, cards[0])
    direct = [discovery.process_candidate_from_file_card(RepoKnowledgeStore(root), path.name, digest, card, model) for card in cards]
    assert all(record is not None for record in direct)
    assert direct[0]["id"] == legacy and direct[1]["id"] != legacy
    assert discovery.publish_source_business_candidates(config(root), str(root), path.name, digest) == "published"
    records = current_processes(root, digest)
    assert {record["id"] for record in records} == {record["id"] for record in direct}
    assert {record["evidence"][0]["start_line"] for record in records} == {1, 2}
    assert next(record for record in records if record["id"] == legacy)["evidence"][0]["start_line"] == 1
    assert discovery.publish_source_business_candidates(config(root), str(root), path.name, digest) == "unchanged"
    assert current_processes(root, digest) == records


def seed_legacy_last(root, path, digest, *, reviewed=False):
    # Exactly simulate the prior writer's last-location overwrite using the
    # actual source card and prior legacy digest, not a fictional process record.
    card = source_call_sequence_processes(path, digest)[1]
    store = RepoKnowledgeStore(root)
    record = discovery.process_candidate_from_file_card(store, path.name, digest, card, "source-ast-sequence")
    assert record is not None and record["evidence"][0]["start_line"] == 2
    record["id"] = legacy_id(path, "source-ast-sequence", card)
    record["provenance"]["generated_digest"] = discovery._generation_digest(record)
    if reviewed:
        record["payload"]["title"] = "Human-reviewed second source fragment"
        record["provenance"]["review_ref"] = "review-1"
    result = store.save(record, expected_revision="", owner="test-owner",
                        idempotency_key="seed-legacy", authorize_write=lambda: True)
    assert result["success"] is True
    return record


@pytest.mark.parametrize("reviewed", [False, True])
def test_existing_last_location_legacy_owner_is_preserved(tmp_path, reviewed):
    require_parser("php")
    root, path, digest = project(tmp_path, ".php", PHP_TWO)
    legacy = seed_legacy_last(root, path, digest, reviewed=reviewed)
    assert discovery.publish_source_business_candidates(config(root), str(root), path.name, digest) == "published"
    records = current_processes(root, digest)
    assert len(records) == 2
    assert next(record for record in records if record["id"] == legacy["id"]) == legacy
    other = next(record for record in records if record["id"] != legacy["id"])
    assert other["evidence"][0]["start_line"] == 1
    assert not other["provenance"].get("review_ref")
    assert discovery.publish_source_business_candidates(config(root), str(root), path.name, digest) in {"unchanged", "human_preserved"}
    assert current_processes(root, digest) == records


def test_stale_review_owner_is_unmodified_and_both_current_locations_have_ids(tmp_path):
    require_parser("php")
    root, path, digest = project(tmp_path, ".php", PHP_TWO)
    legacy = seed_legacy_last(root, path, digest, reviewed=True)
    updated = write_source(path, PHP_TWO + '\n// source changed\n')
    assert updated != digest
    assert discovery.publish_source_business_candidates(config(root), str(root), path.name, updated) == "published"
    records = current_processes(root)
    assert len(records) == 3 and next(row for row in records if row["id"] == legacy["id"]) == legacy
    current = current_processes(root, updated)
    assert {row["evidence"][0]["start_line"] for row in current} == {1, 2}
    assert all(row["id"] != legacy["id"] and not row["provenance"].get("review_ref") for row in current)
    assert discovery.publish_source_business_candidates(config(root), str(root), path.name, updated) == "unchanged"
    assert current_processes(root) == records


def test_insert_remove_duplicate_preserves_ordinary_single_identity_and_stale_history(tmp_path):
    require_parser("php")
    root, path, digest = project(tmp_path, ".php", PHP_ONE)
    single_card = source_call_sequence_processes(path, digest)[0]
    legacy = legacy_id(path, "source-ast-sequence", single_card)
    assert discovery.publish_source_business_candidates(config(root), str(root), path.name, digest) == "published"
    assert [record["id"] for record in current_processes(root, digest)] == [legacy]
    inserted = write_source(path, PHP_TWO)
    assert discovery.publish_source_business_candidates(config(root), str(root), path.name, inserted) == "published"
    assert len(current_processes(root, inserted)) == 2
    assert next(row for row in current_processes(root, inserted) if row["id"] == legacy)["evidence"][0]["start_line"] == 1
    removed = write_source(path, PHP_ONE + '\n// duplicate removed\n')
    assert discovery.publish_source_business_candidates(config(root), str(root), path.name, removed) == "published"
    assert [row["id"] for row in current_processes(root, removed)] == [legacy]
    assert len(current_processes(root)) == 2  # stale generated evidence retained, not deleted
    assert discovery.publish_source_business_candidates(config(root), str(root), path.name, removed) == "unchanged"
    assert [row["id"] for row in current_processes(root, removed)] == [legacy]


def test_same_line_repeated_quote_remains_ambiguous_and_new_decision_id_unchanged(tmp_path):
    require_parser("php")
    root, path, digest = project(tmp_path, ".php", PHP_TWO.replace("\n", " "))
    discovery.publish_source_business_candidates(config(root), str(root), path.name, digest)
    assert current_processes(root, digest) == []
    updated = write_source(path, '<?php function f($x) { switch($x) { case 1:return 0; default:return 1; } }')
    from local_ai_hub.source_business_guards import source_attached_decision_processes
    card = source_attached_decision_processes(path, updated)[0]
    prior_new_kind_id = "auto-proc-" + _digest_value([
        "preprocess-process-v1", path.name, "source-ast-decision", card["process_flow"], card["evidence"],
    ])[:24]
    assert discovery.publish_source_business_candidates(config(root), str(root), path.name, updated) == "published"
    assert [record["id"] for record in current_processes(root, updated)] == [prior_new_kind_id]


def test_paged_duplicate_locations_reuse_same_extraction_without_extra_parse(tmp_path, monkeypatch):
    require_parser("php")
    from local_ai_hub import source_business_sequences as sequences
    source = '<?php\n' + '\n'.join(f'function fee{i}($paid) {{ if ($paid) return "approved"; return "pending"; }}' for i in range(18))
    root, path, digest = project(tmp_path, ".php", source)
    discovery._source_publication_items.cache_clear()
    original = sequences.source_call_sequence_processes
    calls = []
    def counted(*args, **kwargs):
        calls.append(kwargs.get("limit", "preview"))
        return original(*args, **kwargs)
    monkeypatch.setattr(sequences, "source_call_sequence_processes", counted)
    assert discovery.publish_source_business_candidates(config(root), str(root), path.name, digest) == "published"
    assert len(current_processes(root, digest)) == 18
    assert calls == [None]  # once per exact cached source, across both pages


@pytest.mark.parametrize("ambiguous_review", [False, True])
def test_legacy_current_owner_conflict_fails_closed_without_guessing(tmp_path, ambiguous_review):
    require_parser("php")
    root, path, digest = project(tmp_path, ".php", PHP_TWO + '\n// unrelated source\n')
    legacy = seed_legacy_last(root, path, digest, reviewed=ambiguous_review)
    store = RepoKnowledgeStore(root)
    old = store.get("process", legacy["id"], verify_sources=False)
    record = deepcopy(old["record"])
    if ambiguous_review:
        record["evidence"].append({**record["evidence"][0], "start_line": 1, "end_line": 1})
    else:
        record["evidence"][0].update(start_line=3, end_line=3)
        record["provenance"]["generated_digest"] = discovery._generation_digest(record)
    result = store.save(record, expected_revision=old["revision"], owner="test-owner",
                        idempotency_key="ambiguous-legacy", authorize_write=lambda: True)
    assert result["success"] is True
    cards = source_call_sequence_processes(path, digest)
    assert all(discovery.process_candidate_from_file_card(store, path.name, digest, card, "source-ast-sequence") is None for card in cards)
    assert discovery.publish_source_business_candidates(config(root), str(root), path.name, digest) == "no_candidate"
    assert current_processes(root) == [record]


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_duplicate_multiline_physical_line_ranges_match_existing_locator(tmp_path, newline):
    source = newline.join(["def a(order):", "    order.validate()", "    order.capture()",
                           "def b(order):", "    order.validate()", "    order.capture()", ""])
    root, path, digest = project(tmp_path, ".py", source)
    cards = source_call_sequence_processes(path, digest)
    assert [card["evidence"][0]["line_start"] for card in cards] == [2, 5]
    assert discovery.publish_source_business_candidates(config(root), str(root), path.name, digest) == "published"
    records = current_processes(root, digest)
    assert {(row["evidence"][0]["start_line"], row["evidence"][0]["end_line"]) for row in records} == {(2, 3), (5, 6)}


def test_unicode_separator_inside_php_literal_is_not_physical_source_line(tmp_path):
    require_parser("php")
    source = PHP_TWO.replace('"approved"', '"approved\u2028literal"')
    root, path, digest = project(tmp_path, ".php", source)
    cards = source_call_sequence_processes(path, digest)
    assert [card["evidence"][0]["line_start"] for card in cards] == [1, 2]
    assert [discovery._legacy_process_identity(card)[1] for card in cards] == [(1, 1), (2, 2)]
    # The existing process text validator separately refuses this separator in
    # the action title; the identity correction must not relax that authority.
    assert discovery.publish_source_business_candidates(config(root), str(root), path.name, digest) == "no_candidate"
    assert current_processes(root, digest) == []
