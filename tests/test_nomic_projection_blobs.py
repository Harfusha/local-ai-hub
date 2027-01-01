import copy
import hashlib
import json

import pytest

from tools.nomic_projection_anchors import validate_source_snapshot


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _oid(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data,
                        usedforsecurity=False).hexdigest()


def _fixture():
    data = b"first\r\nsecond\nthird"
    source = {
        "commit": "a" * 40,
        "git_blob_oid": _oid(data),
        "relative_path": "src/example.txt",
        "repository": "example/repository",
        "source_blob_sha256": _sha(data),
    }
    docs = {}
    for doc_id, start, end in (("one", 1, 2), ("two", 2, 3)):
        excerpt = b"".join(data.splitlines(keepends=True)[start - 1:end])
        docs[doc_id] = dict(source, line_start=start, line_end=end,
                            excerpt_sha256=_sha(excerpt))
    snapshot = {
        "schema": "nomic_candidate_source_snapshot.v1",
        "sources": [dict(source, local_path="not-a-file/never-read")],
    }
    return docs, snapshot, {_sha(data): data}


def _validate(docs, snapshot, blobs):
    raw = json.dumps(snapshot).encode()
    return validate_source_snapshot(docs, raw, _sha(raw), blobs)


def test_multiple_exact_excerpts_from_one_source():
    docs, snapshot, blobs = _fixture()
    assert _validate(docs, snapshot, blobs) is None
    snapshot["sources"][0]["local_path"] = "another/nonexistent/path"
    assert _validate(docs, snapshot, blobs) is None


@pytest.mark.parametrize("field,value", [
    ("commit", "b" * 40),
    ("git_blob_oid", "b" * 40),
    ("relative_path", "src/other.txt"),
    ("repository", "other/repository"),
    ("source_blob_sha256", "b" * 64),
])
def test_snapshot_identity_must_match_document_anchors(field, value):
    docs, snapshot, blobs = _fixture()
    snapshot["sources"][0][field] = value
    with pytest.raises(ValueError):
        _validate(docs, snapshot, blobs)


@pytest.mark.parametrize("field,value", [
    ("line_start", 0), ("line_start", True), ("line_start", 3),
    ("line_end", 0), ("line_end", 4), ("line_end", "2"),
    ("excerpt_sha256", "0" * 64),
])
def test_excerpt_bounds_and_exact_digest_are_checked(field, value):
    docs, snapshot, blobs = _fixture()
    docs["one"][field] = value
    with pytest.raises(ValueError):
        _validate(docs, snapshot, blobs)


def test_newline_bytes_are_part_of_excerpt_digest():
    docs, snapshot, blobs = _fixture()
    docs["one"]["excerpt_sha256"] = _sha(b"first\nsecond\n")
    with pytest.raises(ValueError):
        _validate(docs, snapshot, blobs)


def test_whole_blob_bytes_and_git_oid_are_independently_verified():
    docs, snapshot, blobs = _fixture()
    key = next(iter(blobs))
    with pytest.raises(ValueError):
        _validate(docs, snapshot, {key: blobs[key] + b"!"})

    docs, snapshot, blobs = _fixture()
    for doc in docs.values():
        doc["git_blob_oid"] = "b" * 40
    snapshot["sources"][0]["git_blob_oid"] = "b" * 40
    with pytest.raises(ValueError):
        _validate(docs, snapshot, blobs)


@pytest.mark.parametrize("change", ["missing_source", "extra_source", "duplicate_source",
                                     "missing_blob", "extra_blob"])
def test_complete_source_and_blob_rosters_required(change):
    docs, snapshot, blobs = _fixture()
    if change == "missing_source":
        snapshot["sources"].clear()
    elif change == "extra_source":
        extra = copy.deepcopy(snapshot["sources"][0])
        extra["relative_path"] = "src/other.txt"
        snapshot["sources"].append(extra)
    elif change == "duplicate_source":
        snapshot["sources"].append(copy.deepcopy(snapshot["sources"][0]))
    elif change == "missing_blob":
        blobs.clear()
    else:
        blobs[_sha(b"extra")] = b"extra"
    with pytest.raises(ValueError):
        _validate(docs, snapshot, blobs)


def test_snapshot_pin_and_schema_required():
    docs, snapshot, blobs = _fixture()
    raw = json.dumps(snapshot).encode()
    with pytest.raises(ValueError):
        validate_source_snapshot(docs, raw, "0" * 64, blobs)
    snapshot["schema"] = "other"
    with pytest.raises(ValueError):
        _validate(docs, snapshot, blobs)
