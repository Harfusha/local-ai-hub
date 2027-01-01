import hashlib
import json

import pytest

from tools.check_nomic_exclusions import main, screen


def _inputs(*, challenge=True):
    dataset = json.dumps({
        "documents": [{"document_id": "doc", "text": "private candidate text"}],
        "cases": [{"case_id": "query", "text": "private query text"}],
    }).encode()
    projection = {
        "schema": "nomic_disjoint_identity_projection.v1",
        "input_sha256": hashlib.sha256(dataset).hexdigest(),
        "counts": {"document": 1, "query": 1},
        "identity_sets": {
            "source_sha256": ["1" * 64],
            "query_group_id_sha256": [],
            "group_id_sha256": [],
            "repo_id_sha256": [],
            "normalized_text_sha256": ["2" * 64],
        },
        "missing_metadata_counts": {},
    }
    roster = {
        "query_group_encoding": "SHA256(UTF8(exact query_group_id))",
        "splits": {
            name: {"projects": {"sample": {
                "sources": [digit * 64], "query_groups": [group * 64],
            }}}
            for name, digit, group in (
                ("train", "3", "4"), ("validation", "5", "6"), ("holdout", "7", "8")
            )
        },
    }
    if challenge:
        roster["challenge512"] = {"sources": ["1" * 64]}
    return dataset, projection, roster


def _screen(dataset, projection, roster):
    history = json.dumps(roster).encode()
    return screen(dataset, json.dumps(projection).encode(), history,
                  hashlib.sha256(history).hexdigest())


def test_authored_group_or_repository_identical_to_query_group_is_not_a_query_hit():
    dataset, projection, roster = _inputs(challenge=False)
    sets = projection["identity_sets"]
    sets["group_id_sha256"] = ["4" * 64]
    sets["repo_id_sha256"] = ["6" * 64]
    sets["query_group_id_sha256"] = ["9" * 64]
    report = _screen(dataset, projection, roster)
    assert report["status"] == "inconclusive"
    assert report["projection_historical_overlaps"] == {
        "source_sha256": 0, "query_group_id_sha256": 0, "group_id_sha256": None,
        "repo_id_sha256": None,
    }
    for key in ("group_id_sha256", "repo_id_sha256"):
        assert report["projection_historical_overlap_digests"][key] is None
    sets["query_group_id_sha256"].append("4" * 64)
    report = _screen(dataset, projection, roster)
    assert report["status"] == "overlap"
    assert report["projection_historical_overlaps"]["query_group_id_sha256"] == 1
    assert report["projection_historical_overlap_digests"]["query_group_id_sha256"] == ["4" * 64]
    assert report["independence_verified"] is report["activation_allowed"] is False


def test_empty_projection_domains_are_unavailable():
    dataset, projection, roster = _inputs()
    projection["identity_sets"]["source_sha256"] = []
    report = _screen(dataset, projection, roster)
    assert report["status"] == "inconclusive"
    for field in ("projection_historical_overlaps", "projection_historical_overlap_digests"):
        for key in ("source_sha256", "query_group_id_sha256"):
            assert report[field][key] is None
    assert report["independence_verified"] is report["activation_allowed"] is False


def test_challenge_only_overlap_is_reported_without_text(tmp_path, capsys):
    dataset, projection, roster = _inputs()
    report = _screen(dataset, projection, roster)
    assert report["status"] == "overlap"
    assert report["challenge512_checked"] is True
    assert report["projection_historical_overlaps"]["source_sha256"] == 1
    assert report["projection_historical_overlap_digests"]["source_sha256"] == ["1" * 64]
    assert report["independence_verified"] is False
    assert report["activation_allowed"] is False
    paths = [tmp_path / name for name in ("dataset.json", "identities.json", "history.json")]
    for path, raw in zip(paths, (dataset, json.dumps(projection).encode(), json.dumps(roster).encode())):
        path.write_bytes(raw)
    assert main([
        "--dataset", str(paths[0]), "--identities", str(paths[1]), "--history", str(paths[2]),
        "--history-sha256", hashlib.sha256(paths[2].read_bytes()).hexdigest(),
    ]) == 1
    output = capsys.readouterr().out
    assert json.loads(output)["status"] == "overlap"
    assert "private candidate text" not in output
    assert "private query text" not in output
    assert "private candidate text" not in json.dumps(report)


@pytest.mark.parametrize("scope", ["train", "validation", "holdout", "challenge512"])
def test_shared_revision_is_visible_even_when_no_source_matches(scope):
    dataset, projection, roster = _inputs()
    projection["source_revisions"] = ["a" * 40]
    roster["challenge512"] = {"projects": {"hidden": "b" * 40}, "sources": ["9" * 64]}
    for split in roster["splits"].values():
        split["projects"]["sample"]["revision"] = "b" * 40
    if scope == "challenge512":
        roster[scope]["projects"]["hidden"] = "a" * 40
    else:
        roster["splits"][scope]["projects"]["sample"]["revision"] = "a" * 40
    report = _screen(dataset, projection, roster)
    assert report["status"] == "overlap"
    assert report["projection_historical_overlaps"]["source_sha256"] == 0
    assert report["revision_screen"] == {
        "candidate_count": 1, "historical_count": 2, "missing_scopes": [],
        "matching_revisions": ["a" * 40],
    }
    assert "hidden" not in json.dumps(report)
    assert report["independence_verified"] is report["activation_allowed"] is False


def test_partial_history_cannot_report_complete_revision_screen():
    dataset, projection, roster = _inputs(challenge=False)
    projection["source_revisions"] = ["a" * 40]
    roster["splits"]["train"]["projects"]["sample"]["revision"] = "b" * 40
    result = _screen(dataset, projection, roster)["revision_screen"]
    assert result["missing_scopes"] == ["challenge512", "holdout", "validation"]
    assert result["historical_count"] == 1
    assert result["matching_revisions"] == []


@pytest.mark.parametrize("bad", [None, "bad", "x" * 40, 4])
def test_bad_present_history_revision_is_rejected(bad):
    dataset, projection, roster = _inputs()
    projection["source_revisions"] = ["a" * 40]
    roster["splits"]["validation"]["projects"]["sample"]["revision"] = bad
    with pytest.raises(ValueError):
        _screen(dataset, projection, roster)


def test_same_source_in_challenge_and_split_counts_once():
    dataset, projection, roster = _inputs()
    roster["splits"]["train"]["projects"]["sample"]["sources"].append("1" * 64)
    report = _screen(dataset, projection, roster)
    assert report["challenge512_checked"] is True
    assert report["projection_historical_overlaps"]["source_sha256"] == 1
    assert report["projection_historical_overlap_digests"]["source_sha256"] == ["1" * 64]


@pytest.mark.parametrize("challenge", [None, {}, {"sources": []}, {"sources": ["bad"]},
                                       {"sources": "1" * 64}])
def test_present_invalid_challenge_is_rejected(challenge):
    dataset, projection, roster = _inputs()
    roster["challenge512"] = challenge
    with pytest.raises(ValueError):
        _screen(dataset, projection, roster)


def test_empty_split_projects_rejected():
    dataset, projection, roster = _inputs()
    roster["splits"]["train"]["projects"] = {}
    with pytest.raises(ValueError):
        _screen(dataset, projection, roster)


@pytest.mark.parametrize("field", ["counts", "missing_metadata_counts"])
def test_boolean_counts_rejected(field):
    dataset, projection, roster = _inputs()
    if field == "counts":
        projection[field]["document"] = True
    else:
        projection[field]["authored_group"] = False
    with pytest.raises(ValueError):
        _screen(dataset, projection, roster)


def test_historical_partial_without_challenge_is_inconclusive():
    dataset, projection, roster = _inputs(challenge=False)
    report = _screen(dataset, projection, roster)
    assert report["status"] == "inconclusive"
    assert report["challenge512_checked"] is False
    assert report["independence_verified"] is False
    assert report["activation_allowed"] is False
    assert report["historical_sources"] == 3 and report["historical_query_groups"] == 3
    assert report["normalized_text_checked"] is False
