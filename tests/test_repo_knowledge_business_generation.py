import hashlib
import json

import pytest

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_discovery import (
    business_rule_candidate_from_file_card,
    publish_business_rule_card_candidate,
)


def _project(tmp_path):
    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    return root


def test_source_guard_candidates_are_source_bound_and_require_authorization(tmp_path):
    from local_ai_hub.repo_knowledge_discovery import publish_source_guard_candidates
    from local_ai_hub.source_business_guards import python_guard_evidence

    root = _project(tmp_path)
    source = root / "export.py"
    source.write_text("def export(member):\n    if not member.active:\n        raise PermissionError()\n    return member.data\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert python_guard_evidence(source, "0" * 64) == []
    denied = {"security": {"allowed_roots": [str(tmp_path / "other")]}}
    assert publish_source_guard_candidates(denied, str(root), "export.py", digest) == "not_authorized"
    config = {"security": {"allowed_roots": [str(root)]}}
    assert publish_source_guard_candidates(config, str(root), "export.py", digest) == "published"
    store = RepoKnowledgeStore(root)
    rules = [item["record"] for item in store.catalog()["records"] if item["record"]["kind"] == "business_rule"]
    assert len(rules) == 1
    assert rules[0]["provenance"]["origin_kind"] == "deterministic"
    assert rules[0]["payload"]["layer"] == "interpretation"
    assert "Verify its domain meaning" in rules[0]["payload"]["statement"]
    assert publish_source_guard_candidates(config, str(root), "export.py", digest) == "unchanged"


def test_return_decision_publishes_reviewable_source_bound_rule(tmp_path):
    from local_ai_hub.repo_knowledge_discovery import publish_source_guard_candidates

    root = _project(tmp_path)
    source = root / "refund.py"
    source.write_text("def can_refund(total, days):\n    return total > 0 and days <= 30\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}
    assert publish_source_guard_candidates(config, str(root), "refund.py", digest) == "published"
    rules = [item["record"] for item in RepoKnowledgeStore(root).catalog()["records"]
             if item["record"]["kind"] == "business_rule"]
    assert len(rules) == 1
    assert rules[0]["payload"]["layer"] == "interpretation"
    assert "total > 0 and days <= 30" in rules[0]["payload"]["statement"]
    assert rules[0]["evidence"][0]["path"] == "refund.py"
    assert rules[0]["evidence"][0]["content_digest"] == digest


def test_source_publication_reports_analysis_limit_when_parser_unavailable(tmp_path, monkeypatch):
    import local_ai_hub.source_business_guards as observations
    from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates

    root = _project(tmp_path)
    source = root / "refund.js"
    source.write_text("function canRefund(total) { return total > 0; }", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    def unavailable(*args):
        raise observations._BusinessParserUnavailable

    monkeypatch.setattr(observations, "_cached_full_business_observations", unavailable)
    monkeypatch.setattr(observations, "_cached_parsed_business_observations", unavailable)
    config = {"security": {"allowed_roots": [str(root)]}}
    assert publish_source_business_candidates(config, str(root), "refund.js", "0" * 64) == "source_changed"
    assert publish_source_business_candidates(config, str(root), "refund.js", digest) == "analysis_limited"
    assert observations.source_business_rule_evidence(source, digest) == []


def test_source_publication_distinguishes_source_and_writer_failures(tmp_path, monkeypatch):
    from local_ai_hub import repo_knowledge_discovery as discovery

    root = _project(tmp_path)
    source = root / "orders.py"
    source.write_text("def can_ship(paid):\n    if not paid:\n        raise ValueError()\n    return True\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}

    assert discovery.publish_source_business_candidates(config, str(root), "missing.py", digest) == "source_unavailable"
    monkeypatch.setattr(discovery, "publish_business_rule_card_candidate", lambda *_args: "unavailable")
    assert discovery.publish_source_business_candidates(config, str(root), "orders.py", digest) == "writer_unavailable"


def test_source_publication_batches_all_python_rules_beyond_preview_limit(tmp_path):
    from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates

    root = _project(tmp_path)
    source = root / "rules.py"
    source.write_text("\n".join(
        f"def rule_{index}(value):\n    if value < {index}:\n        raise ValueError()\n    return value > {index}\n"
        for index in range(20)), encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}
    assert publish_source_business_candidates(config, str(root), "rules.py", digest) == "published"
    rules = [item for item in RepoKnowledgeStore(root).catalog()["records"]
             if item["record"]["kind"] == "business_rule"]
    assert len(rules) == 40


def test_source_quote_hints_resolve_repeated_text_only_at_verified_lines(tmp_path):
    from local_ai_hub.source_slice import locate_source_quotes

    source = tmp_path / "rules.py"
    source.write_text("def first():\n    return value > 0\ndef second():\n    return value > 0\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    quote = "return value > 0"
    assert locate_source_quotes(str(tmp_path), "rules.py", [quote], expected_file_sha256=digest)["matches"] == [None]
    result = locate_source_quotes(str(tmp_path), "rules.py", [quote, quote, quote],
                                  expected_file_sha256=digest, line_starts=[2, 4, 3])
    assert result["matches"] == [{"start_line": 2, "end_line": 2}, {"start_line": 4, "end_line": 4}, None]
    assert not locate_source_quotes(str(tmp_path), "rules.py", [quote], expected_file_sha256="0" * 64,
                                    line_starts=[2])["success"]


def test_existing_project_source_scan_resumes_and_publishes_without_a_model(tmp_path):
    from contextlib import closing
    from types import SimpleNamespace

    from local_ai_hub.preprocess import ProjectPreprocessor
    from local_ai_hub.preprocess_cards import BUSINESS_SOURCE_SCAN_VERSION, PROJECT_PROMPT_VERSION
    from local_ai_hub.repo_tools import RepositoryTools

    root = _project(tmp_path)
    for index in range(17):
        (root / f"a{index:02}.txt").write_text("fixture", encoding="utf-8")
    (root / "z_refund.py").write_text("def can_refund(total):\n    return total > 0\n", encoding="utf-8")
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "security": {"allowed_roots": [str(root)]},
           "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    noop = SimpleNamespace(
        index_reset=False, workspace_id=lambda _: "workspace",
        repo_profile=lambda _: {}, repo_map=lambda *_: [],
    )
    prep = ProjectPreprocessor(cfg, SimpleNamespace(), noop,
                               SimpleNamespace(foreground_busy=lambda: False, background_allowed=lambda: True),
                               None, RepositoryTools(cfg))
    try:
        prep.enabled = True
        prep._yield = lambda: False
        assert prep.register(str(root))["success"]
        assert prep._step_inventory(dict(prep._project_row(str(root))))
        assert prep._step_hash(dict(prep._project_row(str(root))))
        initial = {"project_prompt_version": PROJECT_PROMPT_VERSION, "business_logic": {"status": "source_candidates"}}
        with closing(prep._connect()) as con, con:
            con.execute("INSERT OR REPLACE INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,?)",
                        (str(root), "existing", json.dumps(initial), 0))
        row = {"root": str(root), "phase": "project"}
        assert prep._step_project(row)
        with closing(prep._connect()) as con:
            partial = json.loads(con.execute("SELECT card_json FROM project_cards WHERE root=?", (str(root),)).fetchone()[0])
        assert partial["business_source_scan"]["status"] == "pending"
        assert partial["business_source_scan"]["version"] == BUSINESS_SOURCE_SCAN_VERSION
        assert partial["business_source_scan"]["scanned_files"] == 16
        assert partial["business_logic"]["source_scan"] == {
            "status": "pending", "scanned_files": 16, "skipped_files": 0, "limited_files": 0}
        cfg["security"]["allowed_roots"] = [str(tmp_path / "other")]
        assert prep._step_project(row)
        with closing(prep._connect()) as con:
            paused = json.loads(con.execute("SELECT card_json FROM project_cards WHERE root=?", (str(root),)).fetchone()[0])
        assert paused["business_source_scan"]["status"] == "authorization_unavailable"
        assert paused["business_logic"]["source_scan"]["status"] == "authorization_unavailable"
        cfg["security"]["allowed_roots"] = [str(root)]
        for _ in range(4):
            assert prep._step_project(row)
            with closing(prep._connect()) as con:
                card = json.loads(con.execute("SELECT card_json FROM project_cards WHERE root=?", (str(root),)).fetchone()[0])
            if card["business_source_scan"]["status"] == "complete":
                break
        assert card["business_source_scan"]["status"] == "complete"
        records = RepoKnowledgeStore(root).catalog()["records"]
        assert any(item["record"]["kind"] == "business_rule" and "total > 0" in item["record"]["payload"]["statement"]
                   for item in records)
        source = root / "z_refund.py"
        source.write_text("def can_refund(total):\n    return total > 10\n", encoding="utf-8")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE file_refs SET content_hash=? WHERE root=? AND path=?", (digest, str(root), "z_refund.py"))
        row["inventory_hash"] = "new-index-revision"
        for _ in range(4):
            assert prep._step_project(row)
            with closing(prep._connect()) as con:
                card = json.loads(con.execute("SELECT card_json FROM project_cards WHERE root=?", (str(root),)).fetchone()[0])
            if card["business_source_scan"]["status"] == "complete":
                break
        assert card["business_source_scan"]["inventory_hash"] == "new-index-revision"
        assert any(item["record"]["kind"] == "business_rule" and "total > 10" in item["record"]["payload"]["statement"]
                   for item in RepoKnowledgeStore(root).catalog()["records"])
        source.write_bytes(
            b"# filler\n" * 120_000
            + b"def can_refund(total):\n    return total > 10\n"
        )
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE file_refs SET content_hash=? WHERE root=? AND path=?", (digest, str(root), "z_refund.py"))
        row["inventory_hash"] = "source-over-1mib-revision"
        for _ in range(4):
            assert prep._step_project(row)
            with closing(prep._connect()) as con:
                card = json.loads(con.execute("SELECT card_json FROM project_cards WHERE root=?", (str(root),)).fetchone()[0])
            if card["business_source_scan"]["status"] == "complete":
                break
        assert card["business_source_scan"]["status"] == "complete"
        assert card["business_logic"]["source_scan"]["skipped_files"] == 0
        assert any(item["record"]["kind"] == "business_rule" and "total > 10" in item["record"]["payload"]["statement"]
                   for item in RepoKnowledgeStore(root).catalog()["records"])
    finally:
        prep.close()


def test_old_project_card_refresh_starts_source_publication_without_gpu(tmp_path):
    from contextlib import closing
    from types import SimpleNamespace

    from local_ai_hub.preprocess import ProjectPreprocessor
    from local_ai_hub.preprocess_cards import PROJECT_PROMPT_VERSION
    from local_ai_hub.repo_tools import RepositoryTools

    root = _project(tmp_path)
    (root / "refund.py").write_text("def can_refund(total):\n    return total > 0\n", encoding="utf-8")
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "security": {"allowed_roots": [str(root)]},
           "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    services = SimpleNamespace(repo_profile=lambda _: {}, repo_map=lambda *_: {})
    noop = SimpleNamespace(index_reset=False, workspace_id=lambda _: "workspace")
    scheduler = SimpleNamespace(foreground_busy=lambda: False, background_allowed=lambda: True)
    prep = ProjectPreprocessor(cfg, services, noop, scheduler, None, RepositoryTools(cfg))
    try:
        prep.enabled = True
        prep._yield = lambda: False
        prep._gpu_yield = lambda: True
        assert prep.register(str(root))["success"]
        assert prep._step_inventory(dict(prep._project_row(str(root))))
        assert prep._step_hash(dict(prep._project_row(str(root))))
        with closing(prep._connect()) as con, con:
            con.execute("INSERT OR REPLACE INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,?)",
                        (str(root), "old", json.dumps({"project_prompt_version": PROJECT_PROMPT_VERSION - 1}), 0))
        row = {**dict(prep._project_row(str(root))), "phase": "project"}
        assert prep._step_project(row)
        with closing(prep._connect()) as con:
            refreshed = json.loads(con.execute("SELECT card_json FROM project_cards WHERE root=?", (str(root),)).fetchone()[0])
        assert refreshed["project_prompt_version"] == PROJECT_PROMPT_VERSION
        assert refreshed["business_source_scan"]["status"] == "pending"
        assert refreshed["business_logic"]["rules"]
        assert prep._step_project(row)
        records = RepoKnowledgeStore(root).catalog()["records"]
        assert any(item["record"]["kind"] == "business_rule" for item in records)
    finally:
        prep.close()


def test_source_publication_failure_keeps_cursor_until_explicit_refresh(tmp_path, monkeypatch):
    from contextlib import closing
    from types import SimpleNamespace

    import local_ai_hub.repo_knowledge_discovery as discovery
    from local_ai_hub.preprocess import ProjectPreprocessor
    from local_ai_hub.preprocess_cards import BUSINESS_SOURCE_SCAN_VERSION, PROJECT_PROMPT_VERSION
    from local_ai_hub.repo_tools import RepositoryTools

    root = _project(tmp_path)
    (root / "a.py").write_text("def can_refund(total):\n    return total > 0\n", encoding="utf-8")
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "security": {"allowed_roots": [str(root)]},
           "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    noop = SimpleNamespace(index_reset=False, workspace_id=lambda _: "workspace")
    prep = ProjectPreprocessor(cfg, SimpleNamespace(), noop,
                               SimpleNamespace(foreground_busy=lambda: False, background_allowed=lambda: True),
                               None, RepositoryTools(cfg))
    try:
        prep.enabled = True
        prep._yield = lambda: False
        assert prep.register(str(root))["success"]
        assert prep._step_inventory(dict(prep._project_row(str(root))))
        assert prep._step_hash(dict(prep._project_row(str(root))))
        initial = {"project_prompt_version": PROJECT_PROMPT_VERSION, "business_logic": {},
                   "business_source_scan": {"version": BUSINESS_SOURCE_SCAN_VERSION, "status": "pending",
                                            "after_path": "", "scanned_files": 0}}
        with closing(prep._connect()) as con, con:
            con.execute("INSERT OR REPLACE INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,?)",
                        (str(root), "existing", json.dumps(initial), 0))

        def read_card():
            with closing(prep._connect()) as con:
                return json.loads(con.execute("SELECT card_json FROM project_cards WHERE root=?", (str(root),)).fetchone()[0])

        original = discovery.publish_source_business_page
        monkeypatch.setattr(discovery, "publish_source_business_page",
                            lambda *args, **kwargs: {"status": "writer_unavailable", "next_offset": None})
        row = {"root": str(root), "phase": "project"}
        assert prep._step_project(row)
        for attempt in (1, 2):
            pending = read_card()
            scan = pending["business_source_scan"]
            assert scan["status"] == "pending" and scan["publication_attempts"] == attempt
            assert scan["after_path"] == ""
            scan["retry_after"] = 0
            with closing(prep._connect()) as con, con:
                con.execute("UPDATE project_cards SET card_json=? WHERE root=?",
                            (json.dumps(pending), str(root)))
            assert prep._step_project(row)
        failed = read_card()
        assert failed["business_source_scan"]["status"] == "publication_unavailable"
        assert failed["business_source_scan"]["after_path"] == ""
        assert failed["business_logic"]["source_scan"]["status"] == "publication_unavailable"
        prep._set_project(str(root), phase="complete", status="complete")
        assert prep.refresh_business_logic(str(root))["queued"]
        assert read_card()["business_source_scan"]["status"] == "pending"
        monkeypatch.setattr(discovery, "publish_source_business_page", original)
        assert prep._step_project(row)
        assert prep._step_project(row)
        assert read_card()["business_source_scan"]["status"] == "complete"
        assert any(item["record"]["kind"] == "business_rule" for item in RepoKnowledgeStore(root).catalog()["records"])
    finally:
        prep.close()


def test_state_transition_only_is_published_as_reviewable_source_evidence(tmp_path):
    from local_ai_hub.repo_knowledge_discovery import (
        process_candidate_from_file_card, publish_source_business_candidates,
        publish_source_guard_candidates, publish_source_transition_process_candidate,
    )
    from local_ai_hub.source_business_guards import source_state_transition_process

    root = _project(tmp_path)
    source = root / "orders.py"
    source.write_text(
        'def pay(order):\n    if order.status == "pending":\n        order.status = "paid"\n',
        encoding="utf-8",
    )
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}
    assert publish_source_guard_candidates(config, str(root), "orders.py", "0" * 64) == "no_candidate"
    assert publish_source_guard_candidates(config, str(root), "orders.py", digest) == "published"
    records = RepoKnowledgeStore(root).catalog()["records"]
    rules = [item["record"] for item in records if item["record"]["kind"] == "business_rule"]
    assert len(rules) == 1
    assert "pending" in rules[0]["payload"]["statement"]
    assert "paid" in rules[0]["payload"]["statement"]
    assert rules[0]["payload"]["layer"] == "interpretation"
    assert publish_source_guard_candidates(config, str(root), "orders.py", digest) == "unchanged"
    publish_source_business_candidates(config, str(root), "orders.py", digest)
    store = RepoKnowledgeStore(root)
    processes = [item["record"] for item in store.catalog()["records"] if item["record"]["kind"] == "process"]
    assert len(processes) == 1
    assert processes[0]["provenance"]["origin_kind"] == "deterministic"
    flow = processes[0]["payload"]["flow"]
    assert flow["transitions"][0]["condition"] == "order.status == 'pending'"
    assert "paid" in flow["steps"][1]["title"]
    assert publish_source_transition_process_candidate(config, str(root), "orders.py", digest) == "unchanged"
    card = source_state_transition_process(source, digest)
    card["process_flow"]["steps"][1]["title"] = "Invented action"
    assert process_candidate_from_file_card(store, "orders.py", digest, card, "source-ast-transition") is None


def test_each_observed_transition_gets_a_distinct_process_record(tmp_path):
    from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates

    root = _project(tmp_path)
    source = root / "orders.py"
    source.write_text(
        'def pay(order):\n    if order.status == "pending":\n        order.status = "paid"\n'
        'def cancel(order):\n    if order.status == "paid":\n        order.status = "cancelled"\n',
        encoding="utf-8",
    )
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}
    publish_source_business_candidates(config, str(root), "orders.py", digest)
    store = RepoKnowledgeStore(root)
    def processes():
        return [item["record"] for item in store.catalog()["records"] if item["record"]["kind"] == "process"]
    first = processes()
    assert len(first) == 2
    assert len({record["id"] for record in first}) == 2
    assert {record["payload"]["flow"]["steps"][1]["title"].split("=")[-1].strip() for record in first} == {"'paid'", "'cancelled'"}
    publish_source_business_candidates(config, str(root), "orders.py", digest)
    assert processes() == first


@pytest.mark.parametrize(("filename", "source", "language"), [
    ("orders.py", 'def pay(order):\n    if order.status == "pending":\n        order.status = "paid"\n', None),
    ("orders.ts", 'function pay(order: Order) { if (order.status === "pending") { order.status = "paid"; } }', "typescript"),
    ("orders.go", 'package orders\nfunc pay(order *Order) { if order.status == "pending" { order.status = "paid" } }', "go"),
    ("orders.rs", 'fn pay(order: &mut Order) { if order.status == "pending" { order.status = "paid"; } }', "rust"),
    ("orders.cpp", 'void pay(Order& order) { if (order.status == "pending") { order.status = "paid"; } }', "cpp"),
])
def test_preprocessing_publishes_source_process_without_a_deterministic_card(tmp_path, filename, source, language):
    from contextlib import closing
    from types import SimpleNamespace
    from local_ai_hub.preprocess import ProjectPreprocessor
    from local_ai_hub.preprocess_cards import _project_business_logic_evidence, _source_business_logic_candidates
    from local_ai_hub.preprocess_cards import BUSINESS_SOURCE_SCAN_VERSION, PROJECT_PROMPT_VERSION
    from local_ai_hub.repo_tools import RepositoryTools

    if language:
        from local_ai_hub.treesitter_parser import is_treesitter_available

        if not is_treesitter_available(language):
            pytest.skip("optional tree-sitter grammar unavailable")
    root = _project(tmp_path)
    (root / filename).write_text(source, encoding="utf-8")
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "security": {"allowed_roots": [str(root)]},
           "preprocessing": {"enabled": False, "reject_temp_projects": False,
                             "prefer_deterministic_cards": False, "disable_llm_card_synthesis": True}}
    noop = SimpleNamespace(index_reset=False, workspace_id=lambda _: "workspace")
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(cfg, SimpleNamespace(), noop, scheduler, SimpleNamespace(), RepositoryTools(cfg))
    try:
        prep.enabled = True
        prep._background_work_allowed = lambda: True
        assert prep.register(str(root))["success"]
        assert prep._step_inventory(dict(prep._project_row(str(root))))
        assert prep._step_hash(dict(prep._project_row(str(root))))
        prep._step_file_card(dict(prep._project_row(str(root))))
        inventory_hash = str(dict(prep._project_row(str(root))).get("inventory_hash") or "")
        initial = {"project_prompt_version": PROJECT_PROMPT_VERSION, "business_logic": {},
                   "business_source_scan": {"version": BUSINESS_SOURCE_SCAN_VERSION, "status": "pending",
                                            "inventory_hash": inventory_hash, "after_path": "", "scanned_files": 0}}
        with closing(prep._connect()) as con, con:
            con.execute("INSERT OR REPLACE INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,?)",
                        (str(root), "test", json.dumps(initial), 0))
        scan_row = {"root": str(root), "phase": "project", "inventory_hash": inventory_hash}
        assert prep._step_project(scan_row)
        assert prep._step_project(scan_row)
        records = RepoKnowledgeStore(root).catalog()["records"]
        assert {item["record"]["kind"] for item in records} >= {"business_rule", "process"}
        with closing(prep._connect()) as con:
            # A hashed file can exist before its optional file card is available.
            con.execute("UPDATE file_refs SET card_key=NULL WHERE root=? AND path=?", (str(root), filename))
            con.commit()
            rows = con.execute(
                "SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model "
                "FROM file_refs f LEFT JOIN content_cards c ON c.card_key=f.card_key "
                "WHERE f.root=? AND f.path=?", (str(root), filename),
            ).fetchall()
        assert rows and not rows[0]["card_key"]
        projection = _project_business_logic_evidence(str(root), rows, total_files=1)
        assert projection["coverage"]["files_with_current_cards"] == 0
        assert any("paid" in item["statement"] for item in projection["evidence"])
        draft = _source_business_logic_candidates(projection)
        assert draft["rules"] and draft["processes"]
        assert any(item["kind"] == "process" and item["flow"] for item in draft["evidence"])
    finally:
        prep.close()


def test_python_guard_observes_explicit_false_and_none_returns(tmp_path):
    from local_ai_hub.source_business_guards import python_guard_evidence

    source = tmp_path / "rules.py"
    source.write_text(
        "def allowed(active, account):\n"
        "    if not active:\n        return False\n"
        "    if account is None:\n        return None\n"
        "    return account.enabled\n"
        "def ordinary(value):\n    if value:\n        return 0\n    return True\n",
        encoding="utf-8",
    )
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    evidence = python_guard_evidence(source, digest)
    assert len(evidence) == 2
    assert "condition not active returns False" in evidence[0]["value"]
    assert "condition account is None returns None" in evidence[1]["value"]
    assert "return False" in evidence[0]["quote"]
    assert python_guard_evidence(source, "0" * 64) == []


def test_business_rule_candidate_is_domain_neutral_and_source_bound(tmp_path):
    root = _project(tmp_path)
    source = root / "export.py"
    source.write_text(
        "def export_data(membership):\n"
        "    if not membership.is_active:\n"
        "        raise PermissionError()\n",
        encoding="utf-8",
    )
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    card = {"evidence": [{
        "field": "business_rules",
        "value": "Only active members may export data.",
        "quote": "if not membership.is_active:",
    }]}

    candidates = business_rule_candidate_from_file_card(
        RepoKnowledgeStore(root), "export.py", digest, card, "qualified-model",
    )

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate["kind"] == "business_rule"
    assert candidate["payload"]["layer"] == "interpretation"
    assert "Unreviewed" in candidate["payload"]["statement"]
    assert candidate["evidence"] == [{
        "schema_version": 1,
        "path": "export.py",
        "content_digest": digest,
        "start_line": 2,
        "end_line": 2,
    }]


def test_business_rule_candidates_accept_non_commerce_domains_and_source_languages(tmp_path):
    cases = (
        (
            "authorization.rs",
            "if !operator.verified { return Err(Unauthorized); }\n",
            "Destructive actions require a verified operator.",
            "if !operator.verified",
        ),
        (
            "equipment.cs",
            "if (item.requiredLevel > player.level) return EquipResult.LevelTooLow;\n",
            "A player cannot equip an item above their level.",
            "item.requiredLevel > player.level",
        ),
        (
            "schedule.ts",
            "if (slot.occupied || slot.blocked) throw new SlotUnavailable();\n",
            "An occupied or blocked interval cannot be allocated.",
            "slot.occupied || slot.blocked",
        ),
    )
    for index, (name, source_text, statement, quote) in enumerate(cases):
        root = _project(tmp_path / str(index))
        source = root / name
        source.write_text(source_text, encoding="utf-8")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        candidates = business_rule_candidate_from_file_card(
            RepoKnowledgeStore(root), name, digest,
            {"evidence": [{"field": "business_rules", "value": statement, "quote": quote}]},
            "qualified-model",
        )
        assert len(candidates) == 1, name
        assert candidates[0]["evidence"][0]["path"] == name


def test_business_rule_publication_rejects_unmatched_quote_and_saves_exact_candidate(tmp_path):
    root = _project(tmp_path)
    source = root / "export.py"
    source.write_text("if not membership.is_active:\n    raise PermissionError()\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    card = {"evidence": [{
        "field": "business_rules",
        "value": "Only active members may export data.",
        "quote": "if not membership.is_active:",
    }, {
        "field": "business_rules",
        "value": "Only verified members may export data.",
        "quote": "if membership.email_verified:",
    }]}
    config = {"security": {"allowed_roots": [str(root)]}}

    assert publish_business_rule_card_candidate(
        config, str(root), "export.py", digest,
        {"evidence": [{**card["evidence"][0], "quote": "invented condition"}]}, "qualified-model",
    ) == "no_candidate"
    source.write_text(source.read_text(encoding="utf-8") + "if membership.email_verified:\n    allow_export()\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert publish_business_rule_card_candidate(
        config, str(root), "export.py", digest, card, "qualified-model",
    ) == "published"

    catalog = RepoKnowledgeStore(root).catalog()
    rules = [item["record"] for item in catalog["records"] if item["record"]["kind"] == "business_rule"]
    assert len(rules) == 2
    assert {rule["payload"]["layer"] for rule in rules} == {"interpretation"}
    assert {rule["evidence"][0]["content_digest"] for rule in rules} == {digest}
    source.write_text(source.read_text(encoding="utf-8") + "# changed\n", encoding="utf-8")
    store = RepoKnowledgeStore(root)
    assert all(store.get("business_rule", rule["id"])["freshness"] == "stale" for rule in rules)


def test_business_rule_candidate_ignores_blank_claims_and_bounds_statement_size(tmp_path):
    root = _project(tmp_path)
    source = root / "rules.py"
    lines = [f"if allow_rule_{index}:" for index in range(12)]
    source.write_text("\n".join(lines) + "\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    evidence = [{
        "field": "business_rules",
        "value": f"Rule {index} " + "x" * 490,
        "quote": line,
    } for index, line in enumerate(lines)]
    evidence.insert(0, {
        "field": "business_rules", "value": "   ", "quote": lines[0],
    })

    candidates = business_rule_candidate_from_file_card(
        RepoKnowledgeStore(root), "rules.py", digest, {"evidence": evidence}, "qualified-model",
    )

    assert len(candidates) == 12
    assert all(len(candidate["payload"]["statement"]) <= 2000 for candidate in candidates)
    assert all(len(candidate["evidence"]) == 1 for candidate in candidates)
