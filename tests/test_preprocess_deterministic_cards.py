import hashlib
import json
from pathlib import Path
from contextlib import closing
from unittest.mock import MagicMock
from local_ai_hub.preprocess import PREPROCESS_ANALYZER_VERSION, ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_barrel_export_and_types_synthesize_deterministic_card_without_llm(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    source_path = root / "index.ts"
    source_path.write_text("export * from './module_a';\nexport * from './module_b';\n", encoding="utf-8")
    content_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()

    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": True, "disable_llm_card_synthesis": True},
    }
    services = MagicMock()
    runtime = MagicMock()

    prep = ProjectPreprocessor(
        cfg,
        services=services,
        rag=MagicMock(),
        scheduler=MagicMock(),
        runtime=runtime,
        repo_tools=RepositoryTools(cfg),
        code_index=MagicMock(),
    )
    prep._init_db()

    with prep._db_lock, closing(prep._connect()) as con:
        con.execute(
            "INSERT INTO file_refs(root, path, content_hash, size, needs_hash, generation, updated_at) "
            "VALUES(?, ?, ?, ?, 0, 1, 0.0)",
            (str(root), "index.ts", content_hash, 50),
        )
        con.commit()

    row = {"root": str(root), "generation": 1, "phase": "files"}
    stepped = prep._step_file_card(row)
    assert stepped is True

    # Check that the file reference points at the deterministic provisional barrel card.
    with prep._db_lock, closing(prep._connect()) as con:
        card = con.execute(
            "SELECT c.* FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key "
            "WHERE f.root=? AND f.path='index.ts'",
            (str(root),),
        ).fetchone()
        assert card is not None
        assert card["model"] == "deterministic-barrel"

    # Runtime LLM should NEVER have been called for this barrel file!
    assert runtime.generate.call_count == 0


def test_deterministic_stub_cache_rederives_path_sensitive_keywords_after_rename(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    source = b"const value = 1;\n"
    path = root / "alpha.ts"
    path.write_bytes(source)
    content_hash = hashlib.sha256(source).hexdigest()
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": True, "disable_llm_card_synthesis": True},
    }
    prep = ProjectPreprocessor(
        cfg,
        services=MagicMock(),
        rag=MagicMock(),
        scheduler=MagicMock(),
        runtime=MagicMock(),
        repo_tools=RepositoryTools(cfg),
        code_index=MagicMock(),
    )
    try:
        prep._init_db()
        with prep._db_lock, closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,updated_at) "
                "VALUES(?,?,?,?,0,1,0.0)",
                (str(root), "alpha.ts", content_hash, len(source)),
            )
            con.commit()

        assert prep._step_file_card({"root": str(root), "generation": 1, "phase": "files"}) is True
        with prep._db_lock, closing(prep._connect()) as con:
            card = con.execute(
                "SELECT c.card_json FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key "
                "WHERE f.root=? AND f.path='alpha.ts'",
                (str(root),),
            ).fetchone()
        assert json.loads(card[0])["keywords"] == ["alpha"]

        renamed_path = root / "exports.ts"
        path.rename(renamed_path)
        with prep._db_lock, closing(prep._connect()) as con:
            con.execute(
                "UPDATE file_refs SET path='exports.ts',card_key=NULL WHERE root=? AND path='alpha.ts'",
                (str(root),),
            )
            con.commit()

        assert prep._step_file_card({"root": str(root), "generation": 1, "phase": "files"}) is True
        with prep._db_lock, closing(prep._connect()) as con:
            card = con.execute(
                "SELECT c.card_json FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key "
                "WHERE f.root=? AND f.path='exports.ts'",
                (str(root),),
            ).fetchone()
        assert json.loads(card[0])["keywords"] == ["exports"]
    finally:
        prep.close()


def test_identical_source_paths_keep_independent_card_cache_entries(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    source = b"const value = 1;\n"
    content_hash = hashlib.sha256(source).hexdigest()
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": True, "disable_llm_card_synthesis": True},
    }
    prep = ProjectPreprocessor(
        cfg,
        services=MagicMock(),
        rag=MagicMock(),
        scheduler=MagicMock(),
        runtime=MagicMock(),
        repo_tools=RepositoryTools(cfg),
        code_index=MagicMock(),
    )
    stored_cards = []
    store_card = prep._store_file_card
    prep._store_file_card = lambda *args, **kwargs: stored_cards.append(args[2]) or store_card(*args, **kwargs)
    try:
        prep._init_db()
        with prep._db_lock, closing(prep._connect()) as con:
            for name in ("alpha", "beta"):
                (root / f"{name}.ts").write_bytes(source)
                con.execute(
                    "INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,updated_at) "
                    "VALUES(?,?,?,?,0,1,0.0)",
                    (str(root), f"{name}.ts", content_hash, len(source)),
                )
            con.commit()

        assert prep._step_file_card({"root": str(root), "generation": 1, "phase": "files"}) is True
        with prep._db_lock, closing(prep._connect()) as con:
            rows = con.execute(
                "SELECT f.path,f.card_key,c.card_json FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key "
                "WHERE f.root=? ORDER BY f.path",
                (str(root),),
            ).fetchall()
        assert [row["path"] for row in rows] == ["alpha.ts", "beta.ts"]
        assert [json.loads(row["card_json"])["keywords"] for row in rows] == [["alpha"], ["beta"]]
        assert rows[0]["card_key"] != rows[1]["card_key"]
        assert len(stored_cards) == 2

        other_root = tmp_path / "other"
        other_root.mkdir()
        (other_root / "alpha.ts").write_bytes(source)
        with prep._db_lock, closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,updated_at) "
                "VALUES(?,?,?,?,0,1,0.0)",
                (str(other_root), "alpha.ts", content_hash, len(source)),
            )
            con.commit()
        assert prep._step_file_card({"root": str(other_root), "generation": 1, "phase": "files"}) is True
        with prep._db_lock, closing(prep._connect()) as con:
            other_key = con.execute(
                "SELECT card_key FROM file_refs WHERE root=? AND path='alpha.ts'", (str(other_root),),
            ).fetchone()[0]
        assert other_key != rows[0]["card_key"]
        assert len(stored_cards) == 3

        with prep._db_lock, closing(prep._connect()) as con:
            con.execute("UPDATE file_refs SET card_key=NULL WHERE root=?", (str(root),))
            con.commit()
        assert prep._step_file_card({"root": str(root), "generation": 1, "phase": "files"}) is True
        assert len(stored_cards) == 3

        with prep._db_lock, closing(prep._connect()) as con:
            con.execute("UPDATE file_refs SET card_key=NULL WHERE root=?", (str(root),))
            prep._link_cached_file_cards(con, str(root))
            con.commit()
        with prep._db_lock, closing(prep._connect()) as con:
            keys_after_cache_hit = [row[0] for row in con.execute(
                "SELECT card_key FROM file_refs WHERE root=? ORDER BY path", (str(root),),
            ).fetchall()]
        assert keys_after_cache_hit == [rows[0]["card_key"], rows[1]["card_key"]]
        assert len(stored_cards) == 3

        legacy_key = "legacy-content-only-key"
        with prep._db_lock, closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) "
                "VALUES(?,?,'complete','complete',0,0)",
                (str(root), str(root)),
            )
            con.execute(
                "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) "
                "VALUES(?,?,?,?,?,0,0,0)",
                (legacy_key, content_hash, "deterministic-stub", PREPROCESS_ANALYZER_VERSION,
                 '{"purpose":"source file (.ts)","symbols":[],"dependencies":[],"side_effects":[],"risks":[],"tests":[],"keywords":["wrong"]}'),
            )
            con.execute("UPDATE file_refs SET card_key=? WHERE root=? AND path='alpha.ts'", (legacy_key, str(root)))
            con.execute("UPDATE projects SET status='paused',paused=1 WHERE root=?", (str(root),))
            con.commit()
        assert "alpha.ts" not in {card["path"] for card in prep.lookup(str(root), "")["files"]}
        assert all(
            card["path"] != "alpha.ts"
            for _module, _revision, cards in prep._modules_needing_card(str(root))
            for card in cards
        )

        with prep._db_lock, closing(prep._connect()) as con:
            con.execute("UPDATE projects SET status='complete',paused=0 WHERE root=?", (str(root),))
            con.commit()
            prep._repair_attached_file_cards(con, 1.0)
            con.commit()
            assert con.execute(
                "SELECT card_key FROM file_refs WHERE root=? AND path='alpha.ts'", (str(root),),
            ).fetchone()[0] is None

        assert prep._step_file_card({"root": str(root), "generation": 1, "phase": "files"}) is True
        with prep._db_lock, closing(prep._connect()) as con:
            rebuilt = con.execute(
                "SELECT c.card_key,c.card_json FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key "
                "WHERE f.root=? AND f.path='alpha.ts'", (str(root),),
            ).fetchone()
        assert rebuilt["card_key"] == rows[0]["card_key"]
        assert json.loads(rebuilt["card_json"])["keywords"] == ["alpha"]
    finally:
        prep.close()
