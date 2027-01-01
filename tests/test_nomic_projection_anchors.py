"""Synthetic provenance projection checks. No independent holdout claim."""
from copy import deepcopy
import hashlib
import json

import pytest

from tools.nomic_projection_anchors import validate_projection_anchors


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _raw(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _fixture():
    corpus = {
        "documents": [
            {"document_id": "doc-a", "language": "en", "text": "First source excerpt."},
            {"document_id": "doc-b", "language": "cs", "text": "Druhý zdrojový úryvek."},
        ],
        "cases": [
            {"case_id": "query-a", "language": "en", "text": "Where is the first source?"},
            {"case_id": "query-b", "language": "cs", "text": "Kde je druhý zdroj?"},
        ],
    }
    documents = {}
    for i, doc in enumerate(corpus["documents"]):
        documents[doc["document_id"]] = {
            "commit": str(i + 1) * 40, "excerpt_sha256": _sha(doc["text"]),
            "git_blob_oid": str(i + 3) * 40, "language": doc["language"],
            "line_start": 1, "line_end": 2, "relative_path": f"src/file-{i}.py",
            "repository": "example/synthetic", "retrieval_kind": "code",
            "source_blob_sha256": _sha(f"whole synthetic source {i}"),
        }
    queries = {
        "query-a": {"language": "en", "query_text_sha256": _sha(corpus["cases"][0]["text"]),
                    "source_document_ids": ["doc-a"], "query_group": "authored group A"},
        "query-b": {"language": "cs", "query_text_sha256": _sha(corpus["cases"][1]["text"]),
                    "source_document_ids": ["doc-b"]},
    }
    input_sha = hashlib.sha256(_raw(corpus)).hexdigest()
    projection = {
        "input_sha256": input_sha,
        "source_revisions": sorted({row["commit"] for row in documents.values()}),
        "identity_sets": {
            "source_sha256": sorted(row["source_blob_sha256"] for row in documents.values()),
            "anchor_raw_sha256": sorted(row["excerpt_sha256"] for row in documents.values()),
            "query_group_id_sha256": [_sha(queries["query-a"]["query_group"])],
            "raw_text_sha256": sorted(_sha(row["text"]) for row in corpus["documents"] + corpus["cases"]),
        },
        "missing_metadata_counts": {"authored_query_group": 1},
    }
    anchors = {
        "schema": "nomic_candidate_v3_source_anchors_metadata.v1", "independence_claim": False,
        "candidate_sha256": input_sha, "source_snapshot_sha256": _sha("synthetic snapshot"),
        "document_anchors": documents, "query_anchors": queries,
    }
    return corpus, projection, anchors


def test_projection_anchors_bind_exact_text_and_explicit_missing_group():
    corpus, projection, anchors = _fixture()
    raw = _raw(anchors)
    docs, queries = validate_projection_anchors(corpus, projection, raw, hashlib.sha256(raw).hexdigest())
    assert docs == anchors["document_anchors"]
    assert queries == anchors["query_anchors"]
    assert "query_group" not in queries["query-b"]


@pytest.mark.parametrize("fault", [
    "pin", "candidate", "excerpt", "query_text", "language", "missing_doc", "extra_doc",
    "missing_query", "extra_query", "reference", "source_set", "anchor_set", "group_set",
    "raw_set", "duplicate", "missing_count", "independence",
    "revision_missing", "revision_wrong", "revision_duplicate", "revision_extra",
])
def test_projection_anchors_reject_incomplete_or_false_evidence(fault):
    corpus, projection, anchors = _fixture()
    docs, queries = anchors["document_anchors"], anchors["query_anchors"]
    if fault == "candidate":
        anchors["candidate_sha256"] = "0" * 64
    elif fault == "excerpt":
        docs["doc-a"]["excerpt_sha256"] = "0" * 64
    elif fault == "query_text":
        queries["query-a"]["query_text_sha256"] = "0" * 64
    elif fault == "language":
        queries["query-a"]["language"] = "cs"
    elif fault == "missing_doc":
        del docs["doc-a"]
    elif fault == "extra_doc":
        docs["doc-extra"] = deepcopy(docs["doc-a"])
    elif fault == "missing_query":
        del queries["query-a"]
    elif fault == "extra_query":
        queries["query-extra"] = deepcopy(queries["query-a"])
    elif fault == "reference":
        queries["query-a"]["source_document_ids"] = ["missing"]
    elif fault in ("source_set", "anchor_set", "group_set", "raw_set"):
        key = {"source_set": "source_sha256", "anchor_set": "anchor_raw_sha256",
               "group_set": "query_group_id_sha256", "raw_set": "raw_text_sha256"}[fault]
        projection["identity_sets"][key].pop()
    elif fault == "missing_count":
        projection["missing_metadata_counts"]["authored_query_group"] = 0
    elif fault == "independence":
        anchors["independence_claim"] = True
    elif fault == "revision_missing":
        del projection["source_revisions"]
    elif fault == "revision_wrong":
        projection["source_revisions"][0] = "f" * 40
    elif fault == "revision_duplicate":
        projection["source_revisions"].append(projection["source_revisions"][0])
    elif fault == "revision_extra":
        projection["source_revisions"].append("f" * 40)
    raw = _raw(anchors)
    if fault == "duplicate":
        raw = raw.replace(b'"doc-a":', b'"doc-a":null,"doc-a":', 1)
    pin = "0" * 64 if fault == "pin" else hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError):
        validate_projection_anchors(corpus, projection, raw, pin)


def test_archive_cli_links_source_and_group_hits_without_exporting_text(tmp_path, monkeypatch, capsys):
    import zipfile
    from tools import nomic_projection_anchors as binding
    from tools.check_nomic_exclusions import main

    corpus, projection, anchors = _fixture()
    corpus["held_out"] = False
    anchors["candidate_sha256"] = projection["input_sha256"] = _sha(_raw(corpus).decode())
    projection.update(schema="nomic_disjoint_identity_projection.v1", counts={"document": 2, "query": 2})
    sets = projection["identity_sets"]
    sets.update(group_id_sha256=[], repo_id_sha256=[], normalized_text_sha256=[], source_sha256=[])
    snapshot = {"schema": "nomic_candidate_source_snapshot.v1", "sources": []}
    archive = tmp_path / "synthetic.zip"
    with zipfile.ZipFile(archive, "w") as out:
        for i, doc in enumerate(corpus["documents"]):
            body = doc["text"].encode()
            row = anchors["document_anchors"][doc["document_id"]]
            row.update(line_end=1, source_blob_sha256=_sha(doc["text"]), git_blob_oid=hashlib.sha1(
                b"blob " + str(len(body)).encode() + b"\0" + body, usedforsecurity=False).hexdigest())
            sets["source_sha256"].append(row["source_blob_sha256"])
            snapshot["sources"].append({**row, "local_path": "private/synthetic"})
            out.writestr(f"sources/{i}", body)
        anchors["source_snapshot_sha256"] = hashlib.sha256(_raw(snapshot)).hexdigest()
        out.writestr("source-snapshot.json", _raw(snapshot))
        out.writestr("source-anchors-metadata.json", _raw(anchors))
        out.writestr("candidate/assembled-candidate-v3.json", _raw(corpus))
        out.writestr("split/v3-candidate-identities.json", _raw(projection))
    history = tmp_path / "history.json"
    history.write_bytes(_raw({
        "query_group_encoding": "SHA256(UTF8(exact query_group_id))",
        "challenge512": {"projects": {"p": "1" * 40}, "sources": [sets["source_sha256"][1]]},
        "splits": {name: {"projects": {"p": {"sources": ["a" * 64],
                                              "query_groups": sets["query_group_id_sha256"]}}}
                   for name in ("train", "validation", "holdout")},
    }))
    args = ["--v3-archive", str(archive), "--history", str(history),
            "--history-sha256", hashlib.sha256(history.read_bytes()).hexdigest()]
    assert main(args) == 2  # A self-consistent substitute archive is still untrusted.
    assert json.loads(capsys.readouterr().out)["status"] == "invalid_input"
    monkeypatch.setattr(binding, "ZIP_SHA", hashlib.sha256(archive.read_bytes()).hexdigest())
    monkeypatch.setattr(binding, "_ANCHORS_SHA", hashlib.sha256(_raw(anchors)).hexdigest())
    assert main(args) == 1
    output = capsys.readouterr().out
    assert all(value not in output for value in ("private/synthetic", "First source", "authored group A"))
    report = json.loads(output)
    assert report["activation_allowed"] is report["independence_verified"] is False
    info = report["archived_anchors"]
    assert info["revision_overlap_document_ids"] == ["doc-a"]
    assert info["revision_overlap_query_ids"] == ["query-a"]
    assert info["source_overlap_document_ids"] == ["doc-b"]
    assert info["source_overlap_query_ids"] == ["query-b"]
    assert info["group_overlap_query_ids"] == ["query-a"]
    assert info["missing_query_group_ids"] == ["query-b"]
    assert info["held_out"] is info["provenance_authenticated"] is False

    # Remove the independent hash and revision hits. Only a near-duplicate
    # historical query should now flag the candidate document.
    prior = json.loads(history.read_bytes())
    del prior["challenge512"]
    for split in prior["splits"].values():
        split["projects"]["p"]["query_groups"] = ["b" * 64]
    data = _raw({"query": "First source excerpt.!", "positive": "other", "negative": "different"})
    triplets = tmp_path / "historical.jsonl"
    triplets.write_bytes(data)
    prior["splits"]["train"]["retrieval_triplets_sha256"] = hashlib.sha256(data).hexdigest()
    history.write_bytes(_raw(prior))
    args[-1] = hashlib.sha256(history.read_bytes()).hexdigest()
    assert main(args) == 3
    assert "historical_triplets" not in json.loads(capsys.readouterr().out)
    args.extend(["--historical-triplets", str(triplets)])
    assert main(args) == 1
    output = capsys.readouterr().out
    assert "First source" not in output
    report = json.loads(output)
    assert report["historical_triplets"]["char4_jaccard_ids"] == ["doc-a"]
    assert report["historical_triplets"]["normalized_exact_ids"] == []
    assert report["activation_allowed"] is report["independence_verified"] is False
    triplets.write_bytes(data + b"\n")
    assert main(args) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "invalid_input"
