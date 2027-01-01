from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest


def _write_index(tmp_path: Path) -> tuple[Path, Path, Path]:
    state = tmp_path / "state"
    state.mkdir()
    first_root = tmp_path / "first-project"
    second_root = tmp_path / "second-project"
    first_root.mkdir()
    second_root.mkdir()
    with closing(sqlite3.connect(state / "preprocess.sqlite3")) as connection:
        connection.executescript(
            """
            CREATE TABLE projects(root TEXT PRIMARY KEY);
            CREATE TABLE content_cards(
                card_key TEXT PRIMARY KEY, content_hash TEXT NOT NULL, card_json TEXT,
                model TEXT, analyzer_version TEXT
            );
            CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, needs_hash INTEGER, card_key TEXT);
            CREATE TABLE source_index(root TEXT, path TEXT, text TEXT, content_hash TEXT);
            CREATE TABLE module_cards(root TEXT, module TEXT, revision_hash TEXT, card_json TEXT);
            CREATE TABLE project_cards(root TEXT, revision_hash TEXT, card_json TEXT);
            """
        )
        connection.executemany("INSERT INTO projects(root) VALUES (?)", [
            (str(first_root),), (str(second_root),),
        ])
        valid_source = "first private source marker"
        valid_hash = hashlib.sha256(valid_source.encode("utf-8")).hexdigest()
        second_source = "second private source marker"
        second_hash = hashlib.sha256(second_source.encode("utf-8")).hexdigest()
        stale_source_hash = hashlib.sha256(b"current source, stale card").hexdigest()
        old_card_hash = hashlib.sha256(b"old source, stale card").hexdigest()
        cards = [
            ("first.py", valid_hash, json.dumps({"summary": "first stored card secret"}), "local-teacher", "v1"),
            ("stale.py", old_card_hash, json.dumps({"summary": "stale card secret"}), "local-teacher", "v1"),
            ("second.py", second_hash, json.dumps({"summary": "second stored card secret"}), "local-teacher", "v1"),
        ]
        connection.executemany("INSERT INTO content_cards VALUES (?, ?, ?, ?, ?)", cards)
        connection.executemany("INSERT INTO file_refs VALUES (?, ?, ?, ?, ?)", [
            (str(first_root), "first.py", valid_hash, 0, "first.py"),
            (str(first_root), "stale.py", stale_source_hash, 0, "stale.py"),
            (str(first_root), "missing.py", valid_hash, 0, "missing-card.py"),
            (str(second_root), "second.py", second_hash, 0, "second.py"),
        ])
        connection.executemany("INSERT INTO source_index VALUES (?, ?, ?, ?)", [
            (str(first_root), "first.py", valid_source, valid_hash),
            (str(first_root), "stale.py", "current private source marker", stale_source_hash),
            (str(second_root), "second.py", second_source, second_hash),
        ])
        connection.commit()
    roots_file = tmp_path / "authorized-roots.json"
    roots_file.write_text(
        json.dumps({"roots": [{"id": "first", "path": str(first_root)}]}),
        encoding="utf-8",
    )
    return state, first_root, roots_file


def test_existing_card_listing_is_root_scoped_and_metadata_only(tmp_path: Path) -> None:
    from tools.model_training.existing_cards import list_existing_card_candidates

    state, first_root, roots_file = _write_index(tmp_path)
    candidates = list_existing_card_candidates(
        state_dir=state, format="embedding-corpus", roots_file=roots_file,
    )

    assert candidates["candidate_count"] == 1
    assert candidates["project_count"] == 1
    assert candidates["content_included"] is False
    assert candidates["candidates"][0]["relative_path"] == "first.py"
    encoded = json.dumps(candidates)
    for private_text in (
        "first private source marker", "first stored card secret",
        "second private source marker", "second stored card secret",
    ):
        assert private_text not in encoded

    unauthorized = tmp_path / "unauthorized-roots.json"
    other_root = tmp_path / "unregistered-project"
    other_root.mkdir()
    unauthorized.write_text(
        json.dumps({"roots": [{"id": "unregistered", "path": str(other_root)}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="not registered in the existing preprocessing index"):
        list_existing_card_candidates(
            state_dir=state, format="embedding-corpus", roots_file=unauthorized,
        )


def test_existing_card_export_requires_matching_hash_and_never_synthesizes_missing_cards(
    tmp_path: Path,
) -> None:
    from tools.model_training.existing_cards import export_existing_cards

    state, _first_root, roots_file = _write_index(tmp_path)
    output = state / "existing-cards.jsonl"
    result = export_existing_cards(
        state_dir=state, output_path=output, format="embedding-corpus", roots_file=roots_file,
    )

    rows = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
    assert result["row_count"] == 1
    assert result["counts"]["missing_source_pairs"] == 1
    assert result["model_calls"] == 0
    assert result["preprocessing_started"] is False
    assert len(rows) == 1
    assert rows[0]["provenance"]["relative_path"] == "first.py"
    assert rows[0]["provenance"]["source_sha256"] == hashlib.sha256(
        b"first private source marker"
    ).hexdigest()
    encoded = output.read_text(encoding="utf-8")
    assert "first stored card secret" in encoded
    for rejected_text in (
        "stale card secret", "current private source marker", "missing-card.py",
        "second stored card secret", "second private source marker",
    ):
        assert rejected_text not in encoded


def test_roots_manifest_rejects_junction_before_resolving(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tools.model_training.existing_cards import load_roots

    junction = tmp_path / "junction-root"
    junction.mkdir()
    roots_file = tmp_path / "roots.json"
    roots_file.write_text(json.dumps({"roots": [{"id": "linked", "path": str(junction)}]}), encoding="utf-8")
    monkeypatch.setattr(Path, "is_junction", lambda candidate: candidate == junction, raising=False)

    with pytest.raises(ValueError, match="non-symlink directory with no junction"):
        load_roots(roots_file)


@pytest.mark.skipif(os.name != "nt", reason="Windows reparse-point fallback")
def test_roots_manifest_rejects_reparse_point_without_path_is_junction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import stat
    from types import SimpleNamespace

    from tools.model_training.existing_cards import load_roots

    junction = tmp_path / "junction-root"
    junction.mkdir()
    roots_file = tmp_path / "roots.json"
    roots_file.write_text(json.dumps({"roots": [{"id": "linked", "path": str(junction)}]}), encoding="utf-8")
    monkeypatch.setattr(Path, "is_junction", None, raising=False)
    original_lstat = Path.lstat

    def lstat_with_reparse_flag(candidate: Path):
        info = original_lstat(candidate)
        if candidate == junction:
            return SimpleNamespace(
                st_mode=info.st_mode,
                st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT,
            )
        return info

    monkeypatch.setattr(Path, "lstat", lstat_with_reparse_flag)
    with pytest.raises(ValueError, match="non-symlink directory with no junction"):
        load_roots(roots_file)
