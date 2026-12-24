from contextlib import closing
from unittest.mock import MagicMock

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_old_qualification_denials_reenter_indexing_without_restart(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": True, "model": "local-test-model"}}
    prep = ProjectPreprocessor(cfg, services=MagicMock(), rag=MagicMock(),
                               scheduler=MagicMock(), runtime=MagicMock(),
                               repo_tools=RepositoryTools(cfg), code_index=MagicMock())
    prep._init_db()
    model = prep._configured_preprocessing_model()
    version = prep._file_card_pipeline_version()
    rows = [
        ("old", "terminal_failure", "model_task_not_qualified"),
        ("route", "terminal_failure", "no_qualified_route_within_envelope"),
        ("failed", "terminal_failure", "invalid_model_output"),
        ("unknown", "outcome_unknown", "model_task_not_qualified"),
        ("active", "running", None),
    ]
    try:
        with prep._db_lock, closing(prep._connect()) as con:
            for name, status, error in rows:
                con.execute(
                    "INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,updated_at) "
                    "VALUES(?,?,?,10,0,1,0)", (str(root), name + ".py", name),
                )
                con.execute(
                    "INSERT INTO file_card_enrichment(content_hash,model,pipeline_version,status,attempts,"
                    "retry_after,lease_until,claim_id,last_error,updated_at) VALUES(?,?,?,?,3,9999999999,9999999999,?,?,0)",
                    (name, model, version, status, "claim" if status == "running" else None, error),
                )
            con.commit()
        selected = {row["path"] for row in prep._find_next_files(str(root), 10, enrich_cards=True)}
        assert selected == {"old.py", "route.py"}
        assert prep._claim_file_card_enrichment("old", model) is not None
        assert prep._claim_file_card_enrichment("route", model) is not None
        assert prep._claim_file_card_enrichment("failed", model) is None
        assert prep._claim_file_card_enrichment("unknown", model) is None
        assert prep._claim_file_card_enrichment("active", model) is None
        with prep._db_lock, closing(prep._connect()) as con:
            attempts = dict(con.execute("SELECT content_hash,attempts FROM file_card_enrichment"))
        assert attempts["old"] == attempts["route"] == 1
    finally:
        prep.close()


def test_first_historical_presend_context_failure_reclaims_only_once(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": True, "model": "local-test-model"}}
    prep = ProjectPreprocessor(cfg, services=MagicMock(), rag=MagicMock(),
                               scheduler=MagicMock(), runtime=MagicMock(),
                               repo_tools=RepositoryTools(cfg), code_index=MagicMock())
    model = prep._configured_preprocessing_model()
    version = prep._file_card_pipeline_version()
    exact = "The complete input does not fit the active context; narrow the evidence."
    cases = [("eligible", "terminal_failure", 1, exact), ("spent", "terminal_failure", 2, exact),
             ("unknown", "outcome_unknown", 1, exact), ("schema", "terminal_failure", 1, "compact card failed source line or schema validation"),
             ("new_code", "terminal_failure", 1, "context_budget_exceeded_pre_dispatch"),
             ("missing", "terminal_failure", 1, None)]
    try:
        with prep._db_lock, closing(prep._connect()) as con, con:
            for name, status, attempts, error in cases:
                con.execute("INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,updated_at) VALUES(?,?,?,10,0,1,0)",
                            (str(root), name + ".py", name))
                con.execute("INSERT INTO file_card_enrichment(content_hash,model,pipeline_version,status,attempts,retry_after,lease_until,last_error,updated_at) VALUES(?,?,?,?,?,0,0,?,0)",
                            (name, model, version, status, attempts, error))
        assert {row["path"] for row in prep._find_next_files(str(root), 10, enrich_cards=True)} == {"eligible.py"}
        claim = prep._claim_file_card_enrichment("eligible", model)
        assert claim is not None
        assert prep._claim_file_card_enrichment("eligible", model) is None
        for name, *_ in cases[1:]:
            assert prep._claim_file_card_enrichment(name, model) is None
        assert prep._finish_file_card_enrichment(claim, success=False, terminal_failure=True, error=exact)
        with prep._db_lock, closing(prep._connect()) as con, con:
            assert con.execute("SELECT attempts FROM file_card_enrichment WHERE content_hash='eligible'").fetchone()[0] == 2
            # Only synthetic test data: remove cooldown to ensure the spent claim
            # is durable and eligibility cannot accidentally recur.
            con.execute("UPDATE file_card_enrichment SET retry_after=0 WHERE content_hash='eligible'")
        assert prep._claim_file_card_enrichment("eligible", model) is None
        assert not prep._find_next_files(str(root), 10, enrich_cards=True)
    finally:
        prep.close()
