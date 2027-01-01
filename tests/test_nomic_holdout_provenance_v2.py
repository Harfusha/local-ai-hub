from __future__ import annotations

import hashlib
import json

import pytest

from tools.model_training.nomic_holdout_provenance_v2 import verify_nomic_holdout_provenance_v2


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _sha(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _row(row_id, *, kind="document", suffix=None, group=None, family=None, text=None):
    suffix = suffix or row_id
    return {"id": row_id, "kind": kind, "group_id": group or f"group-{suffix}",
            "source_family": family or f"source-{suffix}",
            "source_sha256": hashlib.sha256(f"source-bytes-{suffix}".encode()).hexdigest(),
            "query_family": f"query-{suffix}" if kind == "query" else None,
            "text": text or f"Distinct inert provenance text for {suffix} with enough unique words."}


def _setup(candidate=None, prior=None):
    candidate = candidate or [_row("candidate-doc"), _row("candidate-query", kind="query")]
    prior = prior or {scope: [_row(f"{scope}-doc")] for scope in ("train", "prior_eval", "tuning")}
    roster = [{key: row[key] for key in (
        "id", "kind", "group_id", "source_family", "source_sha256", "query_family")}
        | {"text_sha256": hashlib.sha256(row["text"].encode()).hexdigest()}
        for row in sorted(candidate, key=lambda value: value["id"])]
    prior_inventory = {}
    normalized_prior = {}
    for scope, rows in prior.items():
        metadata = [{key: row[key] for key in (
            "id", "kind", "group_id", "source_family", "source_sha256", "query_family")}
            | {"text_sha256": hashlib.sha256(row["text"].encode()).hexdigest()}
            for row in sorted(rows, key=lambda value: value["id"])]
        prior_inventory[scope] = {"count": len(metadata), "sha256": _sha(metadata)}
        normalized_prior[scope] = rows
    dataset_sha = hashlib.sha256(b"frozen dataset bytes").hexdigest()
    manifest_sha = hashlib.sha256(b"frozen manifest bytes").hexdigest()
    receipt = {"schema": "nomic_holdout_split_provenance.v2", "dataset_sha256": dataset_sha,
               "manifest_sha256": manifest_sha, "candidate_roster": {"count": len(roster), "sha256": _sha(roster)},
               "prior_inventory": prior_inventory}
    freeze_time, exposure_time = "2026-12-30T10:00:00Z", "2026-12-30T10:03:00Z"
    freeze_statement = {"kind": "freeze", "timestamp": freeze_time,
                        "statement": {"schema": receipt["schema"], "dataset_sha256": dataset_sha,
                                      "manifest_sha256": manifest_sha,
                                      "candidate_roster": receipt["candidate_roster"],
                                      "prior_inventory": prior_inventory}}
    freeze_sha = _sha(freeze_statement)
    exposure_statement = {"kind": "first_candidate_score_exposure", "timestamp": exposure_time,
                          "dataset_sha256": dataset_sha, "freeze_statement_sha256": freeze_sha}
    receipt["freeze"] = {"signer": "reviewer-a", "timestamp": freeze_time,
                         "statement_sha256": freeze_sha, "evidence": "inert://freeze"}
    receipt["exposure"] = {"signer": "reviewer-b", "timestamp": exposure_time,
                           "statement_sha256": _sha(exposure_statement), "evidence": "inert://exposure"}
    expected = {"dataset_sha256": dataset_sha, "manifest_sha256": manifest_sha,
                "prior_inventory": prior_inventory, "freeze_signer": "reviewer-a",
                "exposure_signer": "reviewer-b"}
    measurement = {"dataset_sha256": dataset_sha, "manifest_sha256": manifest_sha,
                   "candidate_roster_sha256": receipt["candidate_roster"]["sha256"],
                   "freeze_statement_sha256": freeze_sha, "measured_at": "2026-12-30T10:01:00Z"}
    return receipt, candidate, normalized_prior, expected, measurement


def _verify(parts, callback=lambda *_: True):
    receipt, candidate, prior, expected, measurement = parts
    return verify_nomic_holdout_provenance_v2(
        receipt=receipt, candidate_rows=candidate, prior_rosters=prior,
        expected=expected, measurement=measurement, verify_external=callback,
    )


def _timed_setup(freeze_time, exposure_time, measured_time):
    parts = _setup()
    receipt, _, _, _, measurement = parts
    freeze_statement = {
        "kind": "freeze", "timestamp": freeze_time,
        "statement": {key: receipt[key] for key in (
            "schema", "dataset_sha256", "manifest_sha256", "candidate_roster", "prior_inventory")},
    }
    freeze_sha = _sha(freeze_statement)
    exposure_statement = {
        "kind": "first_candidate_score_exposure", "timestamp": exposure_time,
        "dataset_sha256": receipt["dataset_sha256"], "freeze_statement_sha256": freeze_sha,
    }
    receipt["freeze"].update(timestamp=freeze_time, statement_sha256=freeze_sha)
    receipt["exposure"].update(timestamp=exposure_time, statement_sha256=_sha(exposure_statement))
    measurement.update(measured_at=measured_time, freeze_statement_sha256=freeze_sha)
    return parts


@pytest.mark.parametrize("measured", ["2026-12-30T10:00:00Z", "2026-12-30T10:00:00.1Z"])
def test_fractional_utc_measurement_inclusive_bounds(measured):
    parts = _timed_setup("2026-12-30T10:00:00Z", "2026-12-30T10:00:00.1Z", measured)
    assert _verify(parts)["status"] == "STRUCTURAL_CHECK_ONLY"


def test_fractional_utc_freeze_must_precede_exposure():
    parts = _timed_setup("2026-12-30T10:00:00.1Z", "2026-12-30T10:00:00Z",
                         "2026-12-30T10:00:00Z")
    with pytest.raises(ValueError, match="freeze must precede"):
        _verify(parts)


@pytest.mark.parametrize("measured", ["2026-12-30T09:59:59.999999Z", "2026-12-30T10:00:00.100001Z"])
def test_fractional_utc_measurement_outside_bounds(measured):
    parts = _timed_setup("2026-12-30T10:00:00Z", "2026-12-30T10:00:00.1Z", measured)
    with pytest.raises(ValueError, match="measurement timestamp outside"):
        _verify(parts)


def test_structural_success_never_authenticates_or_promotes():
    result = _verify(_setup())
    assert result["status"] == "STRUCTURAL_CHECK_ONLY"
    assert result["provenance_authenticated"] is False
    assert result["held_out"] is False
    assert result["promotion_eligible"] is False
    assert result["candidate_count"] == 2


@pytest.mark.parametrize("mutation", ["missing_scope", "changed_pin", "exact_overlap", "bad_measurement", "bad_statement"])
def test_structural_checker_fails_closed(mutation):
    parts = list(_setup())
    receipt, candidate, prior, expected, measurement = parts
    if mutation == "missing_scope":
        prior.pop("tuning")
    elif mutation == "changed_pin":
        expected["manifest_sha256"] = "0" * 64
    elif mutation == "exact_overlap":
        prior["train"][0]["text"] = candidate[0]["text"]
    elif mutation == "bad_measurement":
        measurement["candidate_roster_sha256"] = "0" * 64
    else:
        receipt["freeze"]["statement_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        _verify(tuple(parts))


def test_external_verifier_is_required_but_does_not_change_structural_status():
    parts = _setup()
    with pytest.raises(ValueError, match="external verifier"):
        _verify(parts, callback=None)
    with pytest.raises(ValueError, match="handshake"):
        _verify(_setup(), callback=lambda *_: False)
    result = _verify(parts, callback=lambda *_: True)
    assert result["provenance_authenticated"] is False
    assert result["held_out"] is False
    assert result["promotion_eligible"] is False


def test_invalid_measurement_does_not_call_external_verifier():
    receipt, candidate, prior, expected, measurement = _setup()
    measurement["candidate_roster_sha256"] = "0" * 64
    calls = []
    with pytest.raises(ValueError, match="measurement identity"):
        verify_nomic_holdout_provenance_v2(
            receipt=receipt, candidate_rows=candidate, prior_rosters=prior,
            expected=expected, measurement=measurement,
            verify_external=lambda *args: calls.append(args) or True,
        )
    assert calls == []


def test_cross_scope_duplicate_prior_identity_requires_exact_metadata():
    candidate = [_row("candidate-only")]
    duplicate = _row("shared-prior")
    prior = {"train": [duplicate], "prior_eval": [dict(duplicate)], "tuning": [_row("tune-only")]}
    assert _verify(_setup(candidate, prior))["held_out"] is False
    prior["prior_eval"][0]["text"] = "conflicting content under same identity"
    with pytest.raises(ValueError, match="identity conflicts"):
        _verify(_setup(candidate, prior))


@pytest.mark.parametrize("field", ["source_family", "query_family", "source_sha256", "text"])
def test_distinct_prior_ids_cannot_contradict_lineage_across_scopes(field):
    first = _row("training", kind="query")
    second = _row("previous", kind="query")
    second[field] = first[field]
    if field == "text":
        second[field] = "search_query: " + first[field].upper()
    prior = {"train": [first], "prior_eval": [_row("evaluation")], "tuning": [second]}
    calls = []
    with pytest.raises(ValueError, match="lineage"):
        _verify(_setup(prior=prior), callback=lambda *args: calls.append(args) or True)
    assert not calls


@pytest.mark.parametrize("count", [True, 1.0])
def test_independent_inventory_count_must_be_an_integer(count):
    parts = _setup()
    expected = parts[3]
    inventory = expected["prior_inventory"]
    # Independent records must not alias the receipt under test.
    expected["prior_inventory"] = {**inventory, "train": {**inventory["train"], "count": count}}
    with pytest.raises(ValueError, match="independent"):
        _verify(parts)


def test_normalized_query_role_prefix_cannot_mask_prior_exposure():
    prior = {"train": [_row("training", text="  SEARCH_QUERY:\tShort phrase")],
             "prior_eval": [_row("evaluation")], "tuning": [_row("tune")]}
    with pytest.raises(ValueError, match="overlap"):
        _verify(_setup([_row("candidate", kind="query", text="short phrase")], prior))


def test_identical_duplicate_id_within_one_roster_is_rejected():
    candidate = [_row("candidate-only")]
    shared = _row("shared-prior")
    prior = {"train": [shared, dict(shared)], "prior_eval": [_row("eval-only")],
             "tuning": [_row("tune-only")]}
    with pytest.raises(ValueError, match="duplicate row identity"):
        _verify(_setup(candidate, prior))


@pytest.mark.parametrize("scope", ["candidate", "train"])
def test_boolean_roster_counts_are_rejected(scope):
    parts = _setup([_row("candidate-only")])
    receipt = parts[0]
    roster = receipt["candidate_roster"] if scope == "candidate" else receipt["prior_inventory"][scope]
    assert roster["count"] == 1
    roster["count"] = True
    with pytest.raises(ValueError, match="roster digest|inventory entry"):
        _verify(parts)
