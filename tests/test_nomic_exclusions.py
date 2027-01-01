import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unicodedata

import pytest

from tools.check_nomic_exclusions import main, screen


def _normalized_digest(value):
    normalized = " ".join(unicodedata.normalize("NFKC", value).split()).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def test_v2_projection_screen_reports_missing_groups_as_inconclusive():
    dataset = {"documents": [{"document_id": "doc", "text": "source"}],
               "cases": [{"case_id": "query", "text": "question"}]}
    dataset_raw = json.dumps(dataset, separators=(",", ":")).encode()
    projection = {
        "schema": "nomic_disjoint_identity_projection.v1",
        "input_sha256": hashlib.sha256(dataset_raw).hexdigest(),
        "counts": {"document": 1, "query": 1},
        "identity_sets": {"source_sha256": ["1" * 64], "query_group_id_sha256": [],
                          "group_id_sha256": [], "repo_id_sha256": [],
                          "normalized_text_sha256": ["2" * 64]},
        "missing_metadata_counts": {"authored_group": 2, "authored_query_group": 1},
    }
    roster = {"query_group_encoding": "SHA256(UTF8(exact query_group_id))",
              "splits": {name: {"projects": {"sample": {
                  "sources": [digit * 64], "query_groups": [group * 64]}}}
                         for name, digit, group in (("train", "3", "4"),
                                                    ("validation", "5", "6"),
                                                    ("holdout", "7", "8"))}}
    history = json.dumps(roster).encode()
    result = screen(dataset_raw, json.dumps(projection).encode(), history,
                    hashlib.sha256(history).hexdigest())
    assert result["status"] == "inconclusive"
    assert result["projection_historical_overlaps"] == {
        "source_sha256": 0, "query_group_id_sha256": None, "group_id_sha256": None,
        "repo_id_sha256": None}
    assert result["missing_metadata_counts"] == {"authored_group": 2, "authored_query_group": 1}
    assert result["independence_verified"] is result["activation_allowed"] is False
    projection["identity_sets"]["source_sha256"] = ["3" * 64]
    result = screen(dataset_raw, json.dumps(projection).encode(), history,
                    hashlib.sha256(history).hexdigest())
    assert result["status"] == "overlap"
    assert result["projection_historical_overlaps"]["source_sha256"] == 1
    assert result["projection_historical_overlap_digests"]["source_sha256"] == ["3" * 64]
    with pytest.raises(ValueError, match="lacks row identities"):
        screen(dataset_raw, json.dumps(projection).encode(), history,
               hashlib.sha256(history).hexdigest(), training_manifest=b"{}",
               expected_training_manifest_sha256="9" * 64, training_triplets=b"[]")


def test_v2_projection_screen_includes_text_history_hits():
    dataset = {"documents": [{"document_id": "doc", "text": "Ｆoo   Straße"}],
               "cases": [{"case_id": "query", "text": "Ｂar   Straße"}]}
    dataset_raw = json.dumps(dataset, separators=(",", ":")).encode()
    projection = {"schema": "nomic_disjoint_identity_projection.v1",
                  "input_sha256": hashlib.sha256(dataset_raw).hexdigest(),
                  "counts": {"document": 1, "query": 1},
                  "identity_sets": {key: [] for key in (
                      "source_sha256", "query_group_id_sha256", "group_id_sha256",
                      "repo_id_sha256", "normalized_text_sha256")},
                  "missing_metadata_counts": {"authored_group": 2}}
    roster = {"query_group_encoding": "SHA256(UTF8(exact query_group_id))",
              "splits": {name: {"original": "6" * 64, "derived": "7" * 64,
                  "projects": {"sample": {"sources": [digit * 64], "query_groups": [group * 64]}}}
                  for name, digit, group in (("train", "1", "b"),
                                             ("validation", "2", "c"),
                                             ("holdout", "3", "d"))}}
    history = json.dumps(roster).encode()
    role = lambda source, wire: {"rows": 1, "source": [_normalized_digest(source)],
                                 "wire": [_normalized_digest(wire)]}
    text_history = {"schema": "nomic-exclusion-text-identities.v1",
                    "normalization": "SHA256(UTF8(' '.join(NFKC(value).split()).casefold()))",
                    "unicode": unicodedata.unidata_version,
                    "prior_sha256": hashlib.sha256(history).hexdigest(),
                    "qualification": False,
                    "sets": {name: {"original_sha256": "6" * 64, "derived_sha256": "7" * 64,
                        "documents": role("foo strasse" if name == "train" else "other", "other wire"),
                        "cases": role("other query", "other wire")} for name in roster["splits"]}}
    text_history["sets"]["challenge512"] = {
        "manifest_sha256": "4" * 64, "holdout_sha256": "5" * 64,
        "documents": role("other", "other wire"), "cases": role("other", "other wire")}
    result = screen(dataset_raw, json.dumps(projection).encode(), history,
                    hashlib.sha256(history).hexdigest(),
                    text_history=json.dumps(text_history).encode(),
                    expected_text_history_sha256=hashlib.sha256(json.dumps(text_history).encode()).hexdigest())
    assert result["status"] == "overlap"
    assert result["document_text_hits"] == 1 and result["query_text_hits"] == 0
    assert result["independence_verified"] is result["activation_allowed"] is False


def _text_history_fixture(tmp_path, kind):
    def digest(raw):
        return hashlib.sha256(raw).hexdigest()

    def role(source, wire):
        return {"rows": 1, "source": [_normalized_digest(source)], "wire": [_normalized_digest(wire)]}

    history = {
        "query_group_encoding": "SHA256(UTF8(exact query_group_id))",
        "challenge512": {"sources": ["a" * 64]},
        "splits": {
            name: {"original": "6" * 64, "derived": "7" * 64,
                   "projects": {"sample": {"sources": [digit * 64], "query_groups": [letter * 64]}}}
            for name, digit, letter in [("train", "1", "b"), ("validation", "2", "c"), ("holdout", "3", "d")]
        },
    }
    dataset = {
        "documents": [{"document_id": "doc-private", "text": "Ｆoo   Straße"}],
        "cases": [{"case_id": "case-private", "text": "Ｂar   Straße"}],
    }
    identities = {
        "schema": "nomic_exclusion_inputs.v1",
        "dataset_sha256": digest(json.dumps(dataset).encode()),
        "source_sha256_by_document": {"doc-private": "0" * 64},
        "query_group_sha256_by_case": {"case-private": "f" * 64},
    }
    history_raw = json.dumps(history).encode()
    sets = {}
    for name in ("train", "validation", "holdout", "challenge512"):
        sets[name] = {
            "documents": role("other document", "search_document: other document"),
            "cases": role("other query", "search_query: other query"),
        }
        if name == "challenge512":
            sets[name].update(manifest_sha256="4" * 64, holdout_sha256="5" * 64)
        else:
            sets[name].update(original_sha256="6" * 64, derived_sha256="7" * 64)
    if kind == "source":
        sets["train"]["documents"] = role("foo strasse", "unrelated wire")
    if kind == "wire":
        sets["challenge512"]["cases"] = role("unrelated source", "search_query: bar strasse")
    if kind == "wire_as_source":
        sets["holdout"]["documents"] = role("search_query: bar strasse", "unrelated wire")
    if kind == "cross_role":
        sets["validation"]["cases"] = role("foo strasse", "unrelated wire")
    text_history = {
        "schema": "nomic-exclusion-text-identities.v1",
        "normalization": "SHA256(UTF8(' '.join(NFKC(value).split()).casefold()))",
        "purpose": "Overlap screening only",
        "qualification": False,
        "unicode": unicodedata.unidata_version,
        "prior_sha256": digest(history_raw),
        "sets": sets,
    }
    if kind == "origin":
        sets["train"]["original_sha256"] = "8" * 64
    elif kind == "rows":
        sets["train"]["documents"]["rows"] = 0
    elif kind == "duplicate":
        sets["train"]["documents"]["rows"] = 2
        sets["train"]["documents"]["source"] *= 2
    elif kind == "unicode":
        text_history["unicode"] = "0.0.0"
    elif kind == "prior":
        text_history["prior_sha256"] = "0" * 64
    elif kind == "challenge":
        del sets["challenge512"]["holdout_sha256"]
    elif kind == "malformed":
        sets["train"]["cases"]["wire"] = ["broken"]
    text_raw = json.dumps(text_history).encode()
    args = []
    for name, raw in (("dataset", json.dumps(dataset).encode()),
                      ("identities", json.dumps(identities).encode()),
                      ("history", history_raw), ("text-history", text_raw)):
        path = tmp_path / name
        path.write_bytes(raw)
        args.extend(["--" + name, str(path)])
    args.extend(["--history-sha256", digest(history_raw)])
    if kind != "missing_pin":
        args.extend(["--text-history-sha256", "0" * 64 if kind == "pin" else digest(text_raw)])
    return args


@pytest.mark.parametrize("kind,code,hit", [
    ("clean", 3, None), ("source", 1, "document_sources"), ("group", 1, "query_groups"),
    ("repo", 1, "document_repositories"), ("case_repo", 1, "query_repositories"),
    ("query_as_doc", 1, "document_texts"), ("negative_as_query", 1, "query_texts"),
    ("wire", 1, "document_texts"), ("wrong_prefix", 2, None),
    ("bad_repo", 2, None), ("bad_source", 2, None),
    ("bad_pin", 2, None), ("broken_seal", 2, None), ("bad_data", 2, None),
    ("missing_map", 2, None), ("no_triplets", 2, None), ("bad_group", 2, None),
])
def test_screen_pinned_training_export(tmp_path, capsys, kind, code, hit):
    from tests.test_pipeline_nomic_export import fixture_manifest
    from tools.model_training.pipeline_nomic_export import write_nomic_run

    args = _text_history_fixture(tmp_path, "none")
    directory = tmp_path / "run"
    write_nomic_run(fixture_manifest(tmp_path), directory, base_model_revision="a" * 40, synthetic_fixture=True)
    manifest = directory / "run-manifest.json"
    data = directory / "triplets.jsonl"
    rows = {r["split"]: r for r in map(json.loads, data.read_bytes().splitlines())}
    train, dev, held = (rows[name] for name in ("train", "validation", "holdout"))
    draft = json.loads((tmp_path / "dataset").read_bytes())
    index = json.loads((tmp_path / "identities").read_bytes())
    index["repository_sha256_by_document"] = {"doc-private": "8" * 64}
    index["repository_sha256_by_case"] = {"case-private": "9" * 64}
    if kind == "repo":
        index["repository_sha256_by_document"]["doc-private"] = train["group_id"]
    elif kind == "case_repo":
        index["repository_sha256_by_case"]["case-private"] = held["group_id"]
    elif kind == "group":
        index["query_group_sha256_by_case"]["case-private"] = hashlib.sha256(dev["query_group_id"].encode()).hexdigest()
    elif kind == "source":
        index["source_sha256_by_document"]["doc-private"] = held["negative_source_sha256"]
    elif kind == "query_as_doc":
        draft["documents"][0]["text"] = "  " + train["query"].upper() + "  "
    elif kind == "negative_as_query":
        draft["cases"][0]["text"] = dev["negative"]
    elif kind == "wire":
        draft["documents"][0]["text"] = "search_document: " + held["positive"]
    elif kind == "wrong_prefix":
        draft["documents"][0]["text"] = "search_query: " + held["query"]
    elif kind == "bad_data":
        data.write_bytes(data.read_bytes() + b"\n")
    elif kind == "broken_seal":
        obj = json.loads(manifest.read_bytes())
        obj["base_model_revision"] = "b" * 40
        manifest.write_bytes(json.dumps(obj).encode())
    elif kind == "missing_map":
        del index["repository_sha256_by_case"]
    elif kind == "bad_group":
        draft["cases"][0]["query_group_id"] = "inconsistent"
    elif kind == "bad_repo":
        draft["documents"][0]["repository_sha256"] = train["group_id"]
    elif kind == "bad_source":
        draft["documents"][0]["source_sha256"] = held["positive_source_sha256"]
    raw = json.dumps(draft).encode()
    (tmp_path / "dataset").write_bytes(raw)
    index["dataset_sha256"] = hashlib.sha256(raw).hexdigest()
    (tmp_path / "identities").write_bytes(json.dumps(index).encode())
    pin = hashlib.sha256(manifest.read_bytes()).hexdigest()
    args.extend(["--training-manifest", str(manifest), "--training-manifest-sha256",
                 "0" * 64 if kind == "bad_pin" else pin])
    if kind != "no_triplets":
        args.extend(["--training-triplets", str(data)])
    capsys.readouterr()
    assert main(args) == code
    output = capsys.readouterr().out
    assert "private" not in output and train["query"] not in output and dev["negative"] not in output
    report = json.loads(output)
    assert report["independence_verified"] is report["activation_allowed"] is False
    if code == 2:
        assert report["status"] == "invalid_input"
    else:
        assert report["training_synthetic"] is True
        assert report["training_counts"] == {"train": 1, "validation": 1, "holdout": 1}
        assert report["training_manifest_sha256"] == pin
        assert {k for k, count in report["training_hits"].items() if count} == ({hit} if hit else set())


def test_text_history_never_silently_downgrades(tmp_path, capsys):
    args = _text_history_fixture(tmp_path, "none")
    script = Path(__file__).resolve().parents[1] / "tools" / "check_nomic_exclusions.py"
    result = subprocess.run(
        [sys.executable, "-I", "-S", str(script), *args],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 2 and not result.stderr
    assert json.loads(result.stdout) == {
        "status": "hub_unavailable", "independence_verified": False, "activation_allowed": False,
    }
    start = args.index("--text-history")
    del args[start:start + 2]
    assert main(args) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "invalid_input"


@pytest.mark.parametrize("kind,code,document_hits,query_hits", [
    ("source", 1, 1, 0), ("wire", 1, 0, 1), ("wire_as_source", 1, 0, 1), ("cross_role", 1, 1, 0), ("none", 3, 0, 0),
    ("missing_pin", 2, None, None), ("pin", 2, None, None),
    ("origin", 2, None, None), ("prior", 2, None, None),
    ("rows", 2, None, None), ("duplicate", 2, None, None),
    ("unicode", 2, None, None), ("challenge", 2, None, None),
    ("malformed", 2, None, None),
])
def test_text_history_screen_is_bound_and_never_qualifies(
    kind, code, document_hits, query_hits, tmp_path, capsys,
):
    assert main(_text_history_fixture(tmp_path, kind)) == code
    output = capsys.readouterr().out
    assert "private" not in output and "Straße" not in output
    report = json.loads(output)
    assert report["independence_verified"] is report["activation_allowed"] is False
    if code != 2:
        assert report["normalized_text_checked"] is True
        assert report["document_text_hits"] == document_hits
        assert report["query_text_hits"] == query_hits
        assert report["status"] == ("overlap" if code == 1 else "inconclusive")


@pytest.mark.parametrize("kind,exit_code", [
    ("train", 1), ("validation", 1), ("holdout", 1), ("challenge", 1),
    ("unknown", 3), ("wrong_pin", 2), ("wrong_dataset", 2), ("missing_id", 2),
    ("extra_id", 2), ("duplicate", 2), ("missing_split", 2), ("malformed", 2),
])
def test_offline_screen_never_claims_independence(kind, exit_code, tmp_path, capsys):
    history = {
        "query_group_encoding": "SHA256(UTF8(exact query_group_id))",
        "challenge512": {"sources": ["a" * 64]},
        "splits": {name: {"projects": {"sample": {
            "sources": [digit * 64], "query_groups": [letter * 64],
        }}} for name, digit, letter in [("train", "1", "b"), ("validation", "2", "c"), ("holdout", "3", "d")]},
    }
    dataset = {"documents": [{"document_id": "doc-private", "text": "private text"}],
               "cases": [{"case_id": "case-private"}]}
    index = {
        "schema": "nomic_exclusion_inputs.v1",
        "dataset_sha256": hashlib.sha256(json.dumps(dataset).encode()).hexdigest(),
        "source_sha256_by_document": {"doc-private": {"challenge": "a", "train": "1"}.get(kind, "0") * 64},
        "query_group_sha256_by_case": {"case-private": {"validation": "c", "holdout": "d"}.get(kind, "f") * 64},
    }
    if kind == "wrong_dataset":
        dataset["cases"][0]["text"] = "changed"
    if kind == "missing_id":
        index["source_sha256_by_document"].clear()
    if kind == "extra_id":
        index["query_group_sha256_by_case"]["extra"] = "0" * 64
    if kind == "missing_split":
        del history["splits"]["validation"]
    if kind == "malformed":
        history["challenge512"]["sources"] = ["broken"]
    args = []
    for key, obj in (("dataset", dataset), ("identities", index), ("history", history)):
        raw = json.dumps(obj).encode()
        if kind == "duplicate" and key == "identities":
            raw = b'{"schema":"ignored",' + raw[1:]
        path = tmp_path / key
        path.write_bytes(raw)
        args.extend(["--" + key, str(path)])
    pin = "0" * 64 if kind == "wrong_pin" else hashlib.sha256(raw).hexdigest()
    assert main(args + ["--history-sha256", pin]) == exit_code
    output = capsys.readouterr().out
    assert "private" not in output
    report = json.loads(output)
    assert report["independence_verified"] is report["activation_allowed"] is False
    if exit_code == 1:
        assert report["document_hits"] + report["query_hits"] == 1
    if exit_code == 3:
        assert report["status"] == "inconclusive"
        assert report["historical_sources"] == 4 and report["historical_query_groups"] == 3
