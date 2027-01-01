import struct

import pytest

from local_ai_hub.nomic_managed_preset import NomicHoldoutInputs, nomic_wire_content
from tests.test_nomic_vocab_preflight import fixture_roster
from tools import nomic_vocab_preflight as preflight


def _roster(monkeypatch, case):
    role, manifest = fixture_roster(monkeypatch)
    role["documents"][0]["text"] = "search_document: Alpha\r\nBeta"
    role["cases"][0]["text"] = "search_query: Alpha\r\nBeta"
    if case == "duplicate_document":
        role["documents"][20]["text"] = "ＡLPHA  beta"
    elif case == "duplicate_query":
        role["cases"][20]["text"] = "ＡLPHA  beta"
    elif case == "double_document_prefix":
        role["documents"][0]["text"] = "search_document: search_document: body"
    elif case == "double_query_prefix":
        role["cases"][0]["text"] = "search_query: search_query: body"

    rows, wires = [], []
    for kind, key, idkey in (("document", "documents", "document_id"), ("query", "cases", "case_id")):
        for i, item in enumerate(role[key], 1):
            raw = item["text"].encode()
            wire = nomic_wire_content(item["text"], query=kind == "query").encode()
            rows.append({
                "row": f"{kind}:{i}", "role": kind, "language": item["language"],
                "id_sha256": preflight.digest(item[idkey].encode()),
                "raw_sha256": preflight.digest(raw), "raw_utf8_bytes": len(raw),
                "wire_sha256": preflight.digest(wire), "wire_utf8_bytes": len(wire),
                "parser_duplicate_of": None, "wire_duplicate_of": None,
                "token_count": None, "token_fit_status": "UNKNOWN_NOT_RUN",
            })
            wires.append(wire)
    frame = struct.pack("<I", len(wires)) + b"".join(struct.pack("<I", len(w)) + w for w in wires)
    monkeypatch.setattr(preflight, "ROLE_CANONICAL", preflight.digest(preflight.canonical(role)))
    monkeypatch.setattr(preflight, "ORDERED_ROWS_SHA", preflight.digest(preflight.canonical(rows)))
    manifest.update(
        rows=rows, frame_bytes=len(frame), frame_sha256=preflight.digest(frame),
        role_only_projection_canonical_sha256=preflight.ROLE_CANONICAL,
    )
    return role, manifest, wires


@pytest.mark.parametrize("case", [
    "duplicate_document", "duplicate_query", "double_document_prefix", "double_query_prefix",
])
def test_preflight_rejects_inputs_rejected_by_managed_holdout(monkeypatch, case):
    role, manifest, _ = _roster(monkeypatch, case)
    managed = NomicHoldoutInputs()
    with pytest.raises(ValueError):
        for kind, key in (("document", "documents"), ("query", "cases")):
            for item in role[key]:
                managed.add(item["text"], query=kind == "query", language=item["language"])
    with pytest.raises(ValueError):
        preflight.role_plan(role, manifest)


def test_preflight_preserves_managed_role_prefix_and_crlf(monkeypatch):
    role, manifest, wires = _roster(monkeypatch, "valid")
    managed = NomicHoldoutInputs()
    expected = []
    for kind, key in (("document", "documents"), ("query", "cases")):
        for item in role[key]:
            expected.append(managed.add(item["text"], query=kind == "query", language=item["language"]).encode())
    assert expected == wires
    assert wires[0] == b"search_document: Alpha\nBeta"
    assert wires[40] == b"search_query: Alpha\nBeta"
    rows = preflight.role_plan(role, manifest)
    assert [row["wire_sha256"] for row in rows] == [preflight.digest(w) for w in expected]
