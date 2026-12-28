"""Compact source cards must not read discarded legacy prompt context."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
import difflib
import hashlib
import json
import time
from types import SimpleNamespace

import pytest
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.preprocess import ProjectPreprocessor, PREPROCESS_ANALYZER_VERSION
from local_ai_hub.repo_tools import RepositoryTools


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@pytest.mark.parametrize("compact,history,nfiles", [
    (True, "minor", 24),
    (True, "none", 2),
    (False, "minor", 2),
    (False, "major", 2),
    (False, "none", 2),
])
def test_card_only_reads_context_needed_by_selected_prompt(tmp_path, monkeypatch, compact, history, nfiles):
    root, state = tmp_path / "project", tmp_path / "state"
    root.mkdir()
    set_operational_mode(state, "active")
    model = "qwen3.5:4b-q4_K_M"
    cfg = {"server": {"state_dir": str(state)}, "background_gpu": {"file_batch_size": 64},
           "preprocessing": {"enabled": True, "model": model, "cascade_enabled": False,
                             "compact_semantic": compact, "disable_llm_card_synthesis": False,
                             "prefer_deterministic_cards": True}}
    captured = {}
    purpose = "Determines whether an input value is positive"

    def generate_many(tasks, **_kwargs):
        results = []
        for task in tasks:
            path = task["_file_card_path"]
            captured[path] = {k: task[k] for k in ("prompt", "system", "schema", "max_tokens", "temperature", "model", "source")}
            data = ({"purpose": {"text": purpose, "start_line": 1, "end_line": 2}, "business_rules": []}
                    if compact else {"purpose": purpose, "symbols": [], "dependencies": [], "side_effects": [],
                                     "risks": [], "tests": [], "keywords": [],
                                     "evidence": [{"field": "purpose", "value": purpose,
                                                   "quote": "    return value > 0"}]})
            results.append({"success": True, "model": model, "data": data})
        return results

    gpu = SimpleNamespace(enabled=True, ready=lambda: True, model=model, generate_many=generate_many,
                          cpu_fallback_enabled=False)
    services = SimpleNamespace(_battery_context_budget_factor=lambda: 1.0)
    rag = SimpleNamespace(workspace_id=lambda _root: "workspace")
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    parser_card = {"purpose": "Parser source baseline", "symbols": ["fixture_guard"], "dependencies": [],
                   "side_effects": [], "risks": [], "tests": [], "keywords": ["fixture"]}
    parser = SimpleNamespace(file_card=lambda *_: {"success": True, "card": parser_card})
    prep = ProjectPreprocessor(cfg, services, rag, scheduler, None, RepositoryTools(cfg), background_gpu=gpu)
    try:
        monkeypatch.setattr(prep, "_yield", lambda: False)
        assert prep.register(str(root))["success"]
        prep.deterministic = parser
        resolved = prep._root(str(root))
        sources, old_hashes, old_cards = {}, set(), {}
        with closing(prep._connect()) as con, con:
            # This exact minimal table serves the real existing neighbor reader.
            # No real repository, source or product database is involved.
            con.execute("CREATE TABLE IF NOT EXISTS facts(root TEXT,path TEXT,kind TEXT,value TEXT)")
            for i in range(nfiles):
                path = f"module_{i:02}.py"
                lines = ["def fixture_guard(value):", "    return value > 0"]
                lines.extend(f"fixture_{i:02}_{j:03} = {j}" for j in range(120))
                raw = "\n".join(lines) + "\n"
                (root / path).write_text(raw, encoding="utf-8")
                sources[path] = lines
                con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                            (resolved, path, digest(raw), len(raw.encode()), 1, None, 0))
                con.execute("INSERT INTO facts(root,path,kind,value) VALUES(?,?,?,?)",
                            (resolved, path, "import", "storage"))
                con.execute("INSERT INTO facts(root,path,kind,value) VALUES(?,?,?,?)",
                            (resolved, f"caller_{i:02}.py", "import", f"module_{i:02}"))
                if history == "none":
                    continue
                if history == "minor":
                    old_lines = [*lines[:-1], lines[-1].replace("119", "118", 1)]
                else:
                    old_lines = [f"fixture_retired_{i:02}_{j:03} = {j}" for j in range(len(lines))]
                old_text = "\n".join(old_lines) + "\n"
                old_hash = digest(old_text)
                old_hashes.add(old_hash)
                old_card = json.dumps({"purpose": f"Prior parser card {i}", "epistemic_class": "deterministic_fact"})
                old_cards[path] = old_card
                old_key = prep._path_file_card_key(old_hash, "deterministic-stub", resolved, path)
                con.execute("INSERT INTO source_index(root,path,content_hash,text,updated_at) VALUES(?,?,?,?,?)",
                            (resolved, path, old_hash, old_text, 0))
                con.execute("INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at) VALUES(?,?,?,?,?,?,?)",
                            (old_key, old_hash, "deterministic-stub", PREPROCESS_ANALYZER_VERSION, old_card, 0, 0))

        counts = Counter()
        original_connect = prep._connect
        def traced_connect(*args, **kwargs):
            counts["connections"] += 1
            con = original_connect(*args, **kwargs)
            def on_sql(sql):
                statement = " ".join(sql.split())
                if statement.startswith("SELECT "):
                    counts["selects"] += 1
                if statement.startswith("SELECT content_hash, text FROM source_index WHERE root="):
                    counts["history"] += 1
                if (statement.startswith("SELECT content_hash,card_key,card_json,model,analyzer_version FROM content_cards WHERE content_hash=")
                        and any(old_hash in statement for old_hash in old_hashes)):
                    counts["old_cards"] += 1
                if (statement.startswith("SELECT value FROM facts WHERE root=")
                        or statement.startswith("SELECT path FROM facts WHERE root=")
                        or statement.startswith("SELECT c.card_json,f.path,f.content_hash,c.card_key,c.model FROM content_cards c JOIN file_refs f")):
                    counts["neighbors"] += 1
            con.set_trace_callback(on_sql)
            return con
        monkeypatch.setattr(prep, "_connect", traced_connect)
        original_matcher = difflib.SequenceMatcher
        class TrackingMatcher(original_matcher):
            def __init__(self, isjunk=None, a='', b='', autojunk=True):
                self._fixture_match = bool(isinstance(a, list) and isinstance(b, list) and a and b
                        and (str(a[0]).startswith("def fixture_guard") or str(a[0]).startswith("fixture_retired_")))
                started = time.process_time_ns()
                super().__init__(isjunk, a, b, autojunk)
                if self._fixture_match:
                    counts["diff_matchers"] += 1
                    counts["legacy_diff_cpu_ns"] += time.process_time_ns() - started

            def ratio(self):
                started = time.process_time_ns()
                result = super().ratio()
                if self._fixture_match:
                    counts["legacy_diff_cpu_ns"] += time.process_time_ns() - started
                return result

            def get_opcodes(self):
                started = time.process_time_ns()
                result = super().get_opcodes()
                if self._fixture_match:
                    counts["legacy_diff_cpu_ns"] += time.process_time_ns() - started
                return result

        monkeypatch.setattr(difflib, "SequenceMatcher", TrackingMatcher)
        from local_ai_hub import preprocess_context
        def timed_context(fn):
            def measured(*args, **kwargs):
                started = time.process_time_ns()
                result = fn(*args, **kwargs)
                counts["legacy_neighbor_cpu_ns"] += time.process_time_ns() - started
                return result
            return measured
        monkeypatch.setattr(preprocess_context, "find_file_neighbors", timed_context(preprocess_context.find_file_neighbors))
        monkeypatch.setattr(preprocess_context, "format_neighborhood_prompt_section",
                            timed_context(preprocess_context.format_neighborhood_prompt_section))
        started = time.process_time_ns()
        assert prep._step_file_card({"root": resolved, "phase": "file_card_enrichment"})
        cpu_ms = (time.process_time_ns() - started) / 1e6
        measured = dict(counts)
        monkeypatch.setattr(prep, "_connect", original_connect)
        assert set(captured) == set(sources)
        with closing(prep._connect()) as con:
            cards = {row[0]: (row[1], json.loads(row[2])) for row in con.execute(
                "SELECT f.path,c.model,c.card_json FROM file_refs f JOIN content_cards c ON f.card_key=c.card_key WHERE f.root=? ORDER BY f.path", (resolved,))}
            claims = [tuple(row) for row in con.execute("SELECT status,attempts,last_error FROM file_card_enrichment ORDER BY content_hash")]
        payload_sha = digest(json.dumps(captured, sort_keys=True, ensure_ascii=False))
        card_sha = digest(json.dumps(cards, sort_keys=True, ensure_ascii=False))
        print(json.dumps({"compact": compact, "history": history, "files": nfiles,
                          "counts": measured, "cpu_ms": round(cpu_ms, 3), "prompt_sha": payload_sha,
                          "cards_sha": card_sha, "claims": claims}, sort_keys=True))
        assert set(cards) == set(sources)
        assert claims == [("complete", 1, None)] * nfiles
        assert all(m == model and data["epistemic_class"] == "llm_draft" for m, data in cards.values())
        for path, request in captured.items():
            expected_source = "\n".join(f"{i}: {line}" for i, line in enumerate(sources[path], 1))
            assert request["prompt"].endswith("CURRENT SOURCE (authority):\n" + expected_source)
            if compact:
                assert request["prompt"] == f"FILE: {path}\n\nCURRENT SOURCE (authority):\n{expected_source}"
            elif history == "minor":
                assert "PREVIOUS SUMMARY:\n" + old_cards[path] in request["prompt"]
                assert "DIFF (<15% lines changed):" in request["prompt"]
                assert "ARCHITECTURAL NEIGHBORHOOD CONTEXT:" in request["prompt"]
            else:
                assert "DETERMINISTIC BASELINE" in request["prompt"]
                assert "PREVIOUS SUMMARY" not in request["prompt"]
                assert "ARCHITECTURAL NEIGHBORHOOD CONTEXT:" in request["prompt"]
        if compact:
            assert all(measured.get(k, 0) == 0 for k in ("history", "old_cards", "neighbors", "diff_matchers",
                                                          "legacy_diff_cpu_ns", "legacy_neighbor_cpu_ns"))
        else:
            assert measured.get("history") == nfiles
            assert measured.get("neighbors") == 3 * nfiles
            assert measured.get("old_cards", 0) == (0 if history == "none" else nfiles)
            assert measured.get("diff_matchers", 0) == (0 if history == "none" else nfiles * (2 if history == "minor" else 1))
    finally:
        prep.close()
