import hashlib
import json
import struct
from pathlib import Path

import pytest

from tools import nomic_vocab_preflight as preflight


def fixture_roster(monkeypatch):
    role = {"documents": [], "cases": []}
    rows = []
    wires = []
    for kind, key, idkey in (("document", "documents", "document_id"), ("query", "cases", "case_id")):
        for i in range(40):
            ident = f"{kind}-{i:02}"
            language = "cs" if i < 20 else "en"
            text = f"synthetic {kind} {i}"
            role[key].append({idkey: ident, "language": language, "text": text})
            raw = text.encode()
            wire = f"search_{kind}: {text}".encode()
            h = lambda value: hashlib.sha256(value).hexdigest()
            rows.append({"row": f"{kind}:{i + 1}", "role": kind, "language": language,
                         "id_sha256": h(ident.encode()), "raw_sha256": h(raw), "raw_utf8_bytes": len(raw),
                         "wire_sha256": h(wire), "wire_utf8_bytes": len(wire),
                         "parser_duplicate_of": None, "wire_duplicate_of": None,
                         "token_count": None, "token_fit_status": "UNKNOWN_NOT_RUN"})
            wires.append(wire)
    frame = struct.pack("<I", 80) + b"".join(struct.pack("<I", len(w)) + w for w in wires)
    monkeypatch.setattr(preflight, "ROLE_CANONICAL", preflight.digest(preflight.canonical(role)))
    monkeypatch.setattr(preflight, "ORDERED_ROWS_SHA", preflight.digest(preflight.canonical(rows)))
    manifest = {"schema": "nomic_frozen_blind_wire_manifest.v3", "model_sha256": preflight.MODEL_SHA,
                "runtime_expected_tag": "b13584", "context_limit_tokens": 512,
                "flags": {"add_special": True, "parse_special": True, "with_pieces": False},
                "role_only_projection_raw_sha256": preflight.ROLE_SHA,
                "role_only_projection_canonical_sha256": preflight.ROLE_CANONICAL,
                "native_measured_token_count": 0, "native_token_fit": "UNKNOWN_NOT_RUN",
                "rows": rows, "frame_bytes": len(frame), "frame_sha256": h(frame)}
    return role, manifest


def test_synthetic_ordered_roster(monkeypatch):
    role, manifest = fixture_roster(monkeypatch)
    rows = preflight.role_plan(role, manifest)
    assert len(rows) == 80
    assert all(row["token_count"] is None for row in rows)
    assert all("text" not in row for row in rows)
    manifest["rows"][0], manifest["rows"][1] = manifest["rows"][1], manifest["rows"][0]
    with pytest.raises(ValueError, match="ordered row"):
        preflight.role_plan(role, manifest)


def test_changed_role_or_flags_are_denied(monkeypatch):
    role, manifest = fixture_roster(monkeypatch)
    manifest["flags"]["parse_special"] = False
    with pytest.raises(ValueError, match="manifest contract"):
        preflight.role_plan(role, manifest)
    manifest["flags"]["parse_special"] = True
    role["cases"][0]["text"] += " changed"
    with pytest.raises(ValueError, match="role canonical"):
        preflight.role_plan(role, manifest)


def test_duplicate_json_and_nonfinite_denied():
    for raw in (b'{"x":1,"x":2}', b'{"x":NaN}'):
        with pytest.raises(ValueError):
            preflight.strict_json(raw)


def test_unpinned_inputs_hold(tmp_path: Path):
    recipe = tmp_path / "recipe.json"
    recipe.write_text(json.dumps({}), encoding="utf-8")
    with pytest.raises(ValueError, match="recipe digest"):
        preflight.plan(recipe, tmp_path / "missing.zip")


def test_private_frame_matches_ordered_validated_rows(monkeypatch):
    role, manifest = fixture_roster(monkeypatch)
    rows, frame = preflight._validated_role_frame(role, manifest)
    assert rows == preflight.role_plan(role, manifest)
    assert struct.unpack_from("<I", frame)[0] == 80
    offset = 4
    for row in rows:
        size = struct.unpack_from("<I", frame, offset)[0]
        offset += 4
        wire = frame[offset:offset + size]
        offset += size
        assert size == row["wire_utf8_bytes"]
        assert preflight.digest(wire) == row["wire_sha256"]
    assert offset == len(frame)
    assert preflight.digest(frame) == manifest["frame_sha256"]


def test_count_projection_is_bounded_and_not_qualification(monkeypatch):
    role, manifest = fixture_roster(monkeypatch)
    rows = preflight.role_plan(role, manifest)
    counts = [512] * 79 + [513]
    for sep in (b"\n", b"\r\n"):
        raw = sep.join(str(n).encode() for n in counts) + sep
        result = preflight.project_count_output(raw, rows)
        assert result["max_tokens"] == 513 and result["over512_count"] == 1
        assert result["status"] == "UNAUTHENTICATED_COUNTS"
        assert not result["qualification"] and not result["activation_allowed"]
        assert all("text" not in row for row in result["rows"])
    for bad in (b"0", b"01", b"-1", b"65537", b"1 ", b"1\r2"):
        with pytest.raises(ValueError):
            preflight.project_count_output((bad + b"\n") * 80, rows)
    with pytest.raises(ValueError):
        preflight.project_count_output(b"1\n" * 79, rows)


@pytest.mark.parametrize("change", ["swap", "duplicate", "id", "wire", "role", "language"])
def test_positional_counts_reject_identity_drift_after_frame_validation(monkeypatch, change):
    role, manifest = fixture_roster(monkeypatch)
    rows, _ = preflight._validated_role_frame(role, manifest)
    if change == "swap":
        rows[0], rows[1] = rows[1], rows[0]
    elif change == "duplicate":
        rows[1] = dict(rows[0])
    elif change == "id":
        rows[0]["id_sha256"] = "x" * 64
    elif change == "wire":
        rows[0]["wire_sha256"] = "0" * 64
    elif change == "role":
        rows[0]["role"] = "query"
    else:
        rows[0]["language"] = "en"
    with pytest.raises(ValueError, match="ordered count identity"):
        preflight.project_count_output(b"513\n" + b"512\n" * 79, rows)


def test_pinned_helper_is_not_dispatch_authority(tmp_path, monkeypatch):
    recipe = {"identity": {"sha256": preflight.MODEL_SHA, "engineSha256": preflight.ENGINE_SHA,
              "runtime": "b13584", "coreDlls": preflight.CORE,
              "cudaHistoricalSource": {"currentProductionRawManifestPin": preflight.CUDA_MANIFEST_SHA}},
              "carrier": {"abi": "Windows AMD64 MS ABI"}}
    raw = json.dumps(recipe).encode()
    path = tmp_path / "recipe.json"
    path.write_bytes(raw)
    monkeypatch.setattr(preflight, "RECIPE_SHA", preflight.digest(raw))
    monkeypatch.setattr(preflight, "validate_archive", lambda _: [])
    result = preflight.plan(path, tmp_path / "unused.zip")
    assert result["status"] == "HOLD"
    assert result["pinned_helper_execution_allowed"] is False
    assert set(result["pinned_helper_blockers"]) == {
        "runtime_identity_not_bound_to_helper_launch",
        "windows_loader_resolution_unverified",
        "fresh_resource_admission_not_observed"}
    assert result["native_executed"] is False
