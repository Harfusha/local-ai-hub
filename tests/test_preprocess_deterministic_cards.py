import hashlib
import json
from pathlib import Path
from contextlib import closing
from unittest.mock import MagicMock
from local_ai_hub.preprocess import PREPROCESS_ANALYZER_VERSION, ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_initial_file_index_defers_model_enrichment(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "example.py"
    source.write_text("def answer():\n    return 42\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": True, "model": "local-test-model"}}
    prep = ProjectPreprocessor(cfg, services=MagicMock(), rag=MagicMock(),
                               scheduler=MagicMock(), runtime=MagicMock(),
                               repo_tools=RepositoryTools(cfg), code_index=MagicMock())
    prep._init_db()
    prep.scheduler.foreground_busy.return_value = False
    prep.background_gpu = MagicMock()
    assert prep._file_card_enrichment_enabled()
    with prep._db_lock, closing(prep._connect()) as con:
        con.execute("INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,updated_at) "
                    "VALUES(?,?,?,?,0,1,0)", (str(root), source.name, digest, source.stat().st_size))
        con.commit()
    assert prep._step_file_card({"root": str(root), "generation": 1, "phase": "files"})
    prep.background_gpu.generate_many.assert_not_called()
    with prep._db_lock, closing(prep._connect()) as con:
        assert con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0]
    assert prep._find_next_files(str(root), 10, enrich_cards=False) == []
    assert prep._find_next_files(str(root), 10, enrich_cards=True)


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
    prep.scheduler.foreground_busy.return_value = False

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
    prep.close()


def test_identical_source_at_different_paths_gets_path_bound_cards(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    source = b"const value = 1;\n"
    content_hash = hashlib.sha256(source).hexdigest()
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": True, "disable_llm_card_synthesis": True},
    }
    prep = ProjectPreprocessor(
        cfg, services=MagicMock(), rag=MagicMock(), scheduler=MagicMock(), runtime=MagicMock(),
        repo_tools=RepositoryTools(cfg), code_index=MagicMock(),
    )
    prep.scheduler.foreground_busy.return_value = False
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
            cards = con.execute(
                "SELECT f.path,f.card_key,c.card_json FROM file_refs f JOIN content_cards c "
                "ON c.card_key=f.card_key WHERE f.root=? ORDER BY f.path",
                (str(root),),
            ).fetchall()
        assert [json.loads(card["card_json"])["keywords"] for card in cards] == [["alpha"], ["beta"]]
        assert cards[0]["card_key"] != cards[1]["card_key"]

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
            con.execute("UPDATE file_refs SET card_key=NULL WHERE root=?", (str(root),))
            prep._link_cached_file_cards(con, str(root))
            con.commit()
            linked_keys = [row[0] for row in con.execute(
                "SELECT card_key FROM file_refs WHERE root=? ORDER BY path", (str(root),),
            ).fetchall()]
        assert other_key != cards[0]["card_key"]
        assert linked_keys == [card["card_key"] for card in cards]

        legacy_key = "legacy-content-only-key"
        with prep._db_lock, closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) "
                "VALUES(?,?,'complete','complete',0,0)", (str(root), str(root)),
            )
            con.execute(
                "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) "
                "VALUES(?,?,?,?,?,0,0,0)",
                (legacy_key, content_hash, "deterministic-stub", PREPROCESS_ANALYZER_VERSION,
                 '{"epistemic_class":"deterministic_fact","keywords":["wrong"]}'),
            )
            con.execute(
                "UPDATE file_refs SET card_key=? WHERE root=? AND path='alpha.ts'", (legacy_key, str(root)),
            )
            con.executemany(
                "INSERT INTO module_cards(root,module,revision_hash,card_json,updated_at) VALUES(?,?,?,?,0)",
                [
                    (str(root), "<root>", "stale", '{"purpose":"stale module claim"}'),
                    (str(root), "src", "unaffected", '{"purpose":"unaffected module"}'),
                    (str(other_root), "<root>", "other-root", '{"purpose":"other root module"}'),
                ],
            )
            con.executemany(
                "INSERT INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,0)",
                [
                    (str(root), "stale", '{"purpose":"stale project claim"}'),
                    (str(other_root), "other-root", '{"purpose":"other root project"}'),
                ],
            )
            con.commit()
        assert "alpha.ts" not in {
            card["path"] for card in prep.lookup(str(root), "")["files"]
        }
        assert all(
            "alpha.ts" not in [card["path"] for card in module_cards]
            for _module, _revision, module_cards in prep._modules_needing_card(str(root))
        )
        cached_context = prep.lookup(str(root), "stale")
        assert "stale module claim" in json.dumps(cached_context["modules"])
        assert "stale project claim" in json.dumps(cached_context["project"])
        with prep._db_lock, closing(prep._connect()) as con:
            prep._repair_attached_file_cards(con, 1.0)
            con.commit()
            assert con.execute(
                "SELECT card_key FROM file_refs WHERE root=? AND path='alpha.ts'", (str(root),),
            ).fetchone()[0] is None
            module_cards = {
                row["module"]: row["card_json"] for row in con.execute(
                    "SELECT module,card_json FROM module_cards WHERE root=?", (str(root),),
                )
            }
            assert module_cards == {"src": '{"purpose":"unaffected module"}'}
            assert con.execute("SELECT COUNT(*) FROM project_cards WHERE root=?", (str(root),)).fetchone()[0] == 0
            assert con.execute(
                "SELECT COUNT(*) FROM module_cards WHERE root=?", (str(other_root),),
            ).fetchone()[0] == 1
            assert con.execute(
                "SELECT COUNT(*) FROM project_cards WHERE root=?", (str(other_root),),
            ).fetchone()[0] == 1
        refreshed_context = prep.lookup(str(root), "stale")
        assert "stale module claim" not in json.dumps(refreshed_context["modules"])
        assert "stale project claim" not in json.dumps(refreshed_context["project"])
        assert prep._step_file_card({"root": str(root), "generation": 1, "phase": "files"}) is True
        with prep._db_lock, closing(prep._connect()) as con:
            rebuilt = con.execute(
                "SELECT card_key FROM file_refs WHERE root=? AND path='alpha.ts'", (str(root),),
            ).fetchone()[0]
        assert rebuilt == cards[0]["card_key"]
    finally:
        prep.close()
