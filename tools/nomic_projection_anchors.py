"""Verify V3 handoff references in memory. Never resolve a recorded host path."""
from __future__ import annotations

import hashlib
import io
import re
import zipfile

from tools.nomic_vocab_preflight import ZIP_SHA, digest, require, strict_json

_ANCHORS_SHA = "6f537f6a99450ac184c40fcbdce390fe2a29ec36d8895977ff30e30c5924b210"
_SOURCE = ("repository", "commit", "relative_path", "git_blob_oid", "source_blob_sha256")


def _text_hash(value):
    require(type(value) is str and value.strip(), "missing text")
    return digest(value.encode("utf-8"))


def _sha(value):
    require(type(value) is str and re.fullmatch("[0-9a-f]{64}", value), "invalid SHA-256")
    return value


def _source_key(row):
    require(type(row) is dict and set(_SOURCE) <= row.keys(), "missing source identity")
    for field in _SOURCE:
        require(type(row[field]) is str and row[field].strip(), "invalid source field")
    for field in ("commit", "git_blob_oid"):
        require(re.fullmatch("[0-9a-f]{40}", row[field]), "invalid Git identity")
    _sha(row["source_blob_sha256"])
    return tuple(row[k] for k in _SOURCE)


def _rows(rows, field, anchors):
    require(type(rows) is list and 1 <= len(rows) <= 80 and type(anchors) is dict, "invalid roster")
    seen = set()
    for row in rows:
        key = row.get(field) if type(row) is dict else None
        require(type(key) is str and key.strip() and key not in seen and key in anchors, "unbound ID")
        seen.add(key)
        anchor = anchors[key]
        require(type(anchor) is dict and row.get("language") in ("cs", "en")
                and anchor.get("language") == row["language"], "language mismatch")
        yield anchor, _text_hash(row.get("text"))
    require(seen == anchors.keys(), "extra source anchor")


def validate_projection_anchors(corpus, projection, anchors_raw, expected_sha256):
    """Check exact per-row bindings, preserving genuinely missing query groups."""
    require(digest(anchors_raw) == _sha(expected_sha256), "anchor pin mismatch")
    data = strict_json(anchors_raw)
    require(type(data) is dict and set(data) == {
        "schema", "candidate_sha256", "source_snapshot_sha256", "independence_claim",
        "document_anchors", "query_anchors",
    } and data["schema"] == "nomic_candidate_v3_source_anchors_metadata.v1"
        and data["independence_claim"] is False
        and data["candidate_sha256"] == _sha(projection.get("input_sha256")), "anchor binding mismatch")
    _sha(data["source_snapshot_sha256"])
    docs, queries = data["document_anchors"], data["query_anchors"]
    sources, excerpts, groups, texts = set(), set(), set(), set()
    for row, sha in _rows(corpus.get("documents"), "document_id", docs):
        _source_key(row)
        require(row.get("excerpt_sha256") == sha and type(row.get("retrieval_kind")) is str
                and row["retrieval_kind"].strip(), "invalid document anchor")
        sources.add(row["source_blob_sha256"])
        excerpts.add(sha)
        texts.add(sha)
    missing = 0
    for row, sha in _rows(corpus.get("cases"), "case_id", queries):
        refs = row.get("source_document_ids")
        require(row.get("query_text_sha256") == sha and type(refs) is list and refs
                and all(type(ref) is str and ref in docs for ref in refs)
                and len(set(refs)) == len(refs), "invalid query anchor")
        texts.add(sha)
        if "query_group" in row:
            groups.add(_text_hash(row["query_group"]))
        else:
            missing += 1
    counts = projection.get("missing_metadata_counts")
    require(type(counts) is dict and type(counts.get("authored_query_group")) is int
            and counts["authored_query_group"] == missing, "missing query group count differs")
    sets = projection.get("identity_sets")
    require(type(sets) is dict, "projection sets missing")
    for name, actual in (("source_sha256", sources), ("anchor_raw_sha256", excerpts),
                         ("query_group_id_sha256", groups), ("raw_text_sha256", texts)):
        values = sets.get(name)
        require(type(values) is list and len(values) == len(actual)
                and all(type(v) is str for v in values) and set(values) == actual, "projection set differs")
    revisions = projection.get("source_revisions")
    require(type(revisions) is list and all(type(value) is str for value in revisions)
            and sorted(revisions) == sorted({row["commit"] for row in docs.values()}),
            "source revision roster differs")
    return docs, queries


def validate_source_snapshot(docs, snapshot_raw, expected_sha256, blobs):
    """Check whole blobs and inclusive line ranges, preserving line endings."""
    require(digest(snapshot_raw) == _sha(expected_sha256), "snapshot pin mismatch")
    data = strict_json(snapshot_raw)
    require(type(data) is dict and data.get("schema") == "nomic_candidate_source_snapshot.v1"
            and type(data.get("sources")) is list and 1 <= len(data["sources"]) <= 80
            and type(docs) is dict and 1 <= len(docs) <= 80, "invalid snapshot")
    roster = {_source_key(s) for s in data["sources"]}
    require(len(roster) == len(data["sources"]) and roster == {_source_key(d) for d in docs.values()}
            and type(blobs) is dict and blobs.keys() == {key[-1] for key in roster}, "source roster mismatch")
    lines = {}
    for _, _, _, oid, sha in roster:
        raw = blobs[sha]
        require(type(raw) is bytes and digest(raw) == sha, "source digest mismatch")
        git_blob = b"blob " + str(len(raw)).encode() + b"\0" + raw
        require(hashlib.sha1(git_blob, usedforsecurity=False).hexdigest() == oid, "Git blob mismatch")
        lines[sha] = raw.splitlines(keepends=True)
    for row in docs.values():
        start, end = row.get("line_start"), row.get("line_end")
        source = lines[row["source_blob_sha256"]]
        require(type(start) is int and type(end) is int and 1 <= start <= end <= len(source),
                "invalid excerpt range")
        require(digest(b"".join(source[start - 1:end])) == row.get("excerpt_sha256"), "excerpt mismatch")


def screen_v3_archive(raw, screen, *args, **kwargs):
    """Use only the pinned archive, never its scripts or external source paths."""
    require(digest(raw) == ZIP_SHA, "V3 archive identity mismatch")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        dataset = z.read("candidate/assembled-candidate-v3.json")
        projection = z.read("split/v3-candidate-identities.json")
        metadata = z.read("source-anchors-metadata.json")
        snapshot = z.read("source-snapshot.json")
        blobs = {}
        for name in z.namelist():
            if name.startswith("sources/"):
                blob = z.read(name)
                blobs[digest(blob)] = blob
    corpus, index = strict_json(dataset), strict_json(projection)
    require(corpus["held_out"] is False and index["input_sha256"] == digest(dataset),
            "candidate binding mismatch")
    docs, queries = validate_projection_anchors(corpus, index, metadata, _ANCHORS_SHA)
    validate_source_snapshot(docs, snapshot, strict_json(metadata)["source_snapshot_sha256"], blobs)

    report = screen(dataset, projection, *args, **kwargs)
    hits = report["projection_historical_overlap_digests"]
    affected = {key for key, row in docs.items() if row["source_blob_sha256"] in hits["source_sha256"]}
    shared = set(report["revision_screen"]["matching_revisions"])
    shared_docs = {key for key, row in docs.items() if row["commit"] in shared}
    report["archived_anchors"] = {
        "revision_overlap_document_ids": sorted(shared_docs),
        "revision_overlap_query_ids": sorted(key for key, row in queries.items()
                                             if shared_docs.intersection(row["source_document_ids"])),
        "archive_sha256": ZIP_SHA, "snapshot_sha256": digest(snapshot),
        "whole_source_count": len(blobs), "excerpt_count": len(docs), "query_count": len(queries),
        "source_overlap_document_ids": sorted(affected),
        "source_overlap_query_ids": sorted(key for key, row in queries.items()
                                           if affected.intersection(row["source_document_ids"])),
        "group_overlap_query_ids": sorted(key for key, row in queries.items() if "query_group" in row
                                          and _text_hash(row["query_group"]) in hits["query_group_id_sha256"]),
        "missing_query_group_ids": sorted(key for key, row in queries.items() if "query_group" not in row),
        "held_out": False, "provenance_authenticated": False,
    }
    return report
