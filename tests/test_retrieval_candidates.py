from pathlib import Path
import hashlib
import json
import os
import subprocess
import uuid
from contextlib import closing

import pytest
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.laya_training_collector import LayaTrainingCollector
from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.pipeline_manifest_validation import validate_pipeline_manifest
from local_ai_hub.retrieval_candidates import (
    RetrievalCandidateStore,
    observation_identity,
    retrieval_project_group_id,
    _retrieval_training_group_identity,
)
from tools.model_training.embedding_training_dataset import validate_train


def fixture(tmp_path):
    root = tmp_path / 'personal'
    (root / 'src').mkdir(parents=True)
    state = tmp_path / 'state'
    policy = LayaTrainingCollector(enabled=True, mode='personal', personal_roots=[str(root)],
        personal_code_roots=[str(root / 'src')], triplet_inbox_path=state / 'legacy.jsonl')
    store = RetrievalCandidateStore(AgentStateStore(state / 'agent_state.sqlite'))
    policy.bind_retrieval_store(store)
    docs, source_rows = [], []
    for i, body in enumerate(('def reserve(): return 42', 'def invoice(): return 1', 'def cancel(): return 0')):
        rel = f'src/file{i}.py'
        path = root / rel
        path.write_text(body, encoding='utf-8')
        info = path.stat()
        source_rows.append((rel, info.st_mtime_ns, info.st_size, hashlib.sha1(path.read_bytes(), usedforsecurity=False).hexdigest()))
        docs.append({'path': rel, 'chunk_no': 0, 'content_hash': str(i)*40, 'text': body})
    return root, state, policy, store, docs, source_rows


def capture(policy, root, docs, rows, query='Where is reservation handled?'):
    return policy.record_retrieval_candidate(root, query, docs, rows,
        [{'index': 0, 'score': .9}, {'index': 2, 'score': .5}, {'index': 1, 'score': .1}],
        {'model': 'fixture', 'backend': 'fixture', 'device': 'cpu'})


def _enrolled_clone(root: Path, project_id: str, relative: str, text: str) -> Path:
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    project_config = root / ".local-ai-hub"
    project_config.mkdir()
    (project_config / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": project_id,
    }), encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(root), "config", "--local", "local-ai-hub.project-id", project_id],
        check=True,
    )
    source = root / relative
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(text, encoding="utf-8")
    return root


def test_registered_clones_share_opaque_group_but_keep_root_scoped_candidate_ids(tmp_path):
    family = str(uuid.uuid4())
    root_a = _enrolled_clone(tmp_path / "clone-a", family, "src/a.py", "def alpha(): return 1")
    root_b = _enrolled_clone(tmp_path / "clone-b", family, "src/b.py", "def beta(): return 2")
    candidate_a = observation_identity(str(root_a), "Where is alpha?", [
        {"path": "src/a.py", "chunk_no": 0, "content_hash": "a" * 40, "text": "def alpha(): return 1"},
    ])
    candidate_b = observation_identity(str(root_b), "Where is beta?", [
        {"path": "src/b.py", "chunk_no": 0, "content_hash": "b" * 40, "text": "def beta(): return 2"},
    ])

    group_a = retrieval_project_group_id(root_a)
    group_b = retrieval_project_group_id(root_b)
    assert group_a == group_b
    assert len(group_a) == 64 and set(group_a) <= set("0123456789abcdef")
    assert candidate_a != candidate_b

    class Pipeline:
        def __init__(self):
            self.samples = []

        def record(self, sample, *, capture_authorized):
            assert capture_authorized is True
            self.samples.append(sample)
            return {"record_id": f"record-{len(self.samples)}", "duplicate": False, "stage": "approved"}

    pipeline = Pipeline()
    store = RetrievalCandidateStore(
        AgentStateStore(tmp_path / "identity-state.sqlite"),
        model_pipeline=pipeline,
        capture_personal_roots=[root_a, root_b],
    )
    for index, (root, candidate, query, text) in enumerate((
        (root_a, candidate_a, "Where is alpha?", "def alpha(): return 1"),
        (root_b, candidate_b, "Where is beta?", "def beta(): return 2"),
    )):
        root_key = os.path.normcase(str(root.resolve()))
        result = store._capture_reviewed(root_key, {
            "query": query,
            "documents": [
                {"document_id": f"positive-{index}", "text": text},
                {"document_id": f"negative-{index}", "text": f"different synthetic {index}"},
            ],
        }, {
            "candidate_id": candidate,
            "judgment_id": f"review-{index}",
            "query": query,
            "judgments": {f"positive-{index}": "relevant", f"negative-{index}": "nonrelevant"},
            "source_sha256": {f"positive-{index}": "a" * 64, f"negative-{index}": "b" * 64},
        })
        assert result["status"] == "captured"
    samples = pipeline.samples
    assert samples[0]["group_id"] == samples[1]["group_id"] == group_a
    assert samples[0]["provenance"]["repository_sha256"] == samples[1]["provenance"]["repository_sha256"] == group_a
    assert all(sample["provenance"]["group_id_scheme"] == "project-id-sha256-v1" for sample in samples)
    unauthorized = RetrievalCandidateStore(
        AgentStateStore(tmp_path / "unapproved-state.sqlite"),
        model_pipeline=pipeline,
        capture_personal_roots=[],
    )
    blocked = unauthorized._capture_reviewed(root_a, {}, {})
    assert blocked == {"status": "disabled", "record_ids": []}
    assert len(pipeline.samples) == 2


def test_non_git_retrieval_identity_is_train_only(tmp_path):
    root = tmp_path / "local-only"
    root.mkdir()
    group_id, scheme = _retrieval_training_group_identity(root)
    assert len(group_id) == 64
    assert scheme == "checkout-path-train-only-v1"
    with pytest.raises(ValueError, match="explicitly enrolled Git project"):
        retrieval_project_group_id(root)


def test_retrieval_group_requires_matching_enrolled_git_identity(tmp_path):
    family = str(uuid.uuid4())
    manifest_only = tmp_path / "manifest-only"
    manifest_only.mkdir()
    (manifest_only / ".local-ai-hub").mkdir()
    (manifest_only / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": family,
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="explicitly enrolled"):
        retrieval_project_group_id(manifest_only)

    missing_git_identity = tmp_path / "missing-git-identity"
    subprocess.run(["git", "init", "-q", str(missing_git_identity)], check=True)
    with pytest.raises(ValueError):
        retrieval_project_group_id(missing_git_identity)

    conflict = _enrolled_clone(tmp_path / "conflict", str(uuid.uuid4()), "src/conflict.py", "synthetic")
    subprocess.run(
        ["git", "-C", str(conflict), "config", "--local", "local-ai-hub.project-id", str(uuid.uuid4())],
        check=True,
    )
    with pytest.raises(ValueError):
        retrieval_project_group_id(conflict)


def test_pending_then_human_labels_and_export_both_trainers(tmp_path):
    root, state, policy, store, docs, rows = fixture(tmp_path)
    try:
        assert capture(policy, root, docs, rows)
        assert policy.flush()
        assert not (state / 'legacy.jsonl').exists()
        pending = store.list(policy, root)
        assert len(pending) == 1 and pending[0]['status'] == 'pending'
        cid = pending[0]['candidate_id']
        assert 'query' not in pending[0] and 'documents' not in pending[0]
        visible = store.get(policy, root, cid)
        assert 'teacher' not in visible and 'score' not in json.dumps(visible)
        assert store.export_train(policy, root)['rows'] == 0
        ids = {x['path']: x['document_id'] for x in visible['documents']}
        store.label(policy, root, cid, {ids['src/file0.py']: 'relevant', ids['src/file1.py']: 'nonrelevant', ids['src/file2.py']: 'unknown'})
        out = store.export_train(policy, root)
        assert out['rows'] == 1
        exported = [json.loads(x) for x in Path(out['path']).read_text(encoding='utf-8').splitlines()]
        assert exported[0]['label_source'] == 'human_reviewed'
        assert exported[0]['positive'] == docs[0]['text'] and exported[0]['negative'] == docs[1]['text']
        validate_train(exported)
        assert len(exported) == 1
        assert capture(policy, root, docs, rows) and policy.flush()
        assert len(store.list(policy, root)) == 1
        store.delete(policy, root, cid)
        assert not Path(out['path']).exists() and store.list(policy, root) == []
    finally:
        policy.close()


def test_human_retrieval_labels_enter_shared_pipeline_and_delete_with_source(tmp_path):
    root, state, policy, _, docs, rows = fixture(tmp_path)
    pipeline = ModelPipelineStore(state / 'model_pipeline.sqlite')
    store = RetrievalCandidateStore(
        AgentStateStore(state / 'agent_state.sqlite'),
        model_pipeline=pipeline,
        capture_personal_roots=[root],
    )
    policy.bind_retrieval_store(store)
    try:
        assert capture(policy, root, docs, rows) and policy.flush()
        candidate = store.list(policy, root)[0]['candidate_id']
        visible = store.get(policy, root, candidate)
        document_ids = {item['path']: item['document_id'] for item in visible['documents']}
        result = store.label(policy, root, candidate, {
            document_ids['src/file0.py']: 'relevant',
            document_ids['src/file1.py']: 'nonrelevant',
            document_ids['src/file2.py']: 'unknown',
        })
        pipeline_capture = result['pipeline_capture']
        assert pipeline_capture['status'] == 'captured'
        assert len(pipeline_capture['record_ids']) == 1
        record_id = pipeline_capture['record_ids'][0]
        record = pipeline.get_record(record_id, retrieval_authorized=True)
        assert record['stage'] == 'approved'
        sample = record['sample']
        assert sample['task_types'] == ['embedding']
        assert sample['contract_version'] == 'nomic-retrieval-observation-v1'
        assert sample['quality']['label_source'] == 'human_reviewed'
        assert sample['provenance']['source'] == 'authorized-local-rag'
        assert sample['provenance']['judgment_id'] == result['judgment_id']
        assert len(sample['input']['candidate_ids']) == 3
        assert len(sample['result']['positive_ids']) == len(sample['result']['negative_ids']) == 1

        store.delete(policy, root, candidate)
        assert pipeline.get_record(record_id, retrieval_authorized=True) is None
    finally:
        policy.close()


def test_candidate_rejections_emit_only_aggregate_gate_and_complete_teacher_counts(tmp_path):
    root, _, policy, store, docs, rows = fixture(tmp_path)
    teacher = {"model": "fixture", "backend": "test", "device": "cpu"}
    ranking = [{"index": i, "score": float(3 - i)} for i in range(3)]
    try:
        # A caller merely checking eligibility does not count as a capture skip.
        assert not policy.can_stage_retrieval(root, ())
        assert not policy.can_stage_retrieval(root, (), observe_skip=True)
        invalid_identity = [(*row[:3], "bad") for row in rows]
        assert not policy.can_stage_retrieval(root, invalid_identity, observe_skip=True)
        excluded = [("docs/private.py", *rows[0][1:]), *rows[1:]]
        assert not policy.can_stage_retrieval(root, excluded, observe_skip=True)
        stale = [(rows[0][0], rows[0][1] + 1, *rows[0][2:]), *rows[1:]]
        assert not policy.can_stage_retrieval(root, stale, observe_skip=True)
        assert not policy.record_retrieval_candidate(root, "Synthetic query", docs, rows, ranking[:2], teacher)
        unsafe = [dict(doc) for doc in docs]
        unsafe[0]["text"] = "api_key=SECRET_VALUE"
        assert not policy.record_retrieval_candidate(root, "Synthetic query", unsafe, rows, ranking, teacher)
        counts = policy.get_stats()["retrieval_candidates"]
        assert counts["queued"] == counts["persisted"] == 0
        assert counts["full_ranked_observations"] == 1
        assert counts["full_ranked_documents"] == 3
        assert counts["skipped"] == {
            "source_binding_unavailable": 1, "source_identity_unavailable": 1,
            "source_path_excluded": 1, "source_changed": 1,
            "ranking_incomplete": 1, "excerpt_rejected": 1,
        }
        assert "SECRET_VALUE" not in json.dumps(counts) and "private.py" not in json.dumps(counts)
        policy._skip_retrieval_candidate("SECRET_VALUE")
        assert policy.get_stats()["retrieval_candidates"]["skipped"]["decision_unavailable"] == 1
        assert "SECRET_VALUE" not in json.dumps(policy.get_stats()["retrieval_candidates"])
        assert policy.record_retrieval_candidate(root, "Synthetic query", docs, rows, ranking, teacher)
        assert policy.flush()
        counts = policy.get_stats()["retrieval_candidates"]
        assert counts["full_ranked_observations"] == 2 and counts["full_ranked_documents"] == 6
        assert counts["persisted"] == 1 and len(store.list(policy, root)) == 1
    finally:
        policy.close()


@pytest.mark.parametrize("mode", ["truncated", "duplicate", "out_of_range", "nonfinite", "unsorted",
                                  "unknown_teacher", "too_few_verified", "unsafe_query"])
def test_partial_capture_rejects_unqualified_teacher_or_insufficient_verified_sources(tmp_path, mode):
    root, _, policy, store, docs, rows = fixture(tmp_path)
    teacher = {"model": "fixture", "backend": "test", "device": "cpu"}
    ranking = [{"index": i, "score": float(3 - i)} for i in range(3)]
    verified = (0, 1)
    query = "Synthetic query"
    if mode == "truncated":
        ranking = ranking[:2]
    elif mode == "duplicate":
        ranking[2]["index"] = 1
    elif mode == "out_of_range":
        ranking[2]["index"] = 8
    elif mode == "nonfinite":
        ranking[1]["score"] = float("nan")
    elif mode == "unsorted":
        ranking[2]["score"] = 10
    elif mode == "unknown_teacher":
        teacher["device"] = "unknown"
    elif mode == "too_few_verified":
        verified = (0,)
    elif mode == "unsafe_query":
        query = "api_key=SECRET_VALUE"
    try:
        # The authoritative RAG binder supplies exact current candidate indices;
        # direct tests emulate it using only these known synthetic source rows.
        assert not policy.record_retrieval_candidate(root, query, docs, rows[:2], ranking,
                                                     teacher, verified_indices=verified)
        assert policy.flush() and store.list(policy, root) == []
        assert policy.get_stats()["retrieval_candidates"]["persisted"] == 0
    finally:
        policy.close()


def test_legacy_observation_never_claims_full_collection_and_inconsistent_scope_rejected(tmp_path):
    root, _, policy, store, docs, rows = fixture(tmp_path)
    try:
        assert capture(policy, root, docs, rows) and policy.flush()
        listed = store.list(policy, root)[0]
        cid = listed["candidate_id"]
        with closing(store._connect()) as con:
            payload = json.loads(con.execute("SELECT observation_json FROM retrieval_candidates WHERE candidate_id=?",
                                             (cid,)).fetchone()[0])
            assert payload["collection_scope"]["kind"] == "complete"
            original = json.loads(json.dumps(payload))
            payload.pop("collection_scope")
            con.execute("UPDATE retrieval_candidates SET observation_json=? WHERE candidate_id=?", (json.dumps(payload), cid))
        visible = store.get(policy, root, cid, include_collection_scope=True)
        assert visible["collection_scope"] == {"kind": "unknown", "retained_documents": 3, "full_rank_verified": False}
        corrupt = json.loads(json.dumps(original))
        corrupt["collection_scope"]["teacher_documents"] = 2
        with closing(store._connect()) as con:
            con.execute("UPDATE retrieval_candidates SET observation_json=? WHERE candidate_id=?", (json.dumps(corrupt), cid))
        with pytest.raises(ValueError, match="collection scope"):
            store.get(policy, root, cid, include_collection_scope=True)
        rank_hints = list(original["teacher"]["ranking"].values())
        rank_hints[1]["rank"] = rank_hints[0]["rank"]
        with closing(store._connect()) as con:
            con.execute("UPDATE retrieval_candidates SET observation_json=? WHERE candidate_id=?", (json.dumps(original), cid))
        with pytest.raises(ValueError, match="teacher ranks"):
            store.get(policy, root, cid, include_collection_scope=True)
    finally:
        policy.close()


def test_changed_review_query_exports_only_explicit_new_positive_and_negative(tmp_path):
    root, _, policy, store, docs, rows = fixture(tmp_path)
    try:
        assert capture(policy, root, docs, rows, 'Kde se vytváří rezervace?') and policy.flush()
        cid = store.list(policy, root)[0]['candidate_id']
        ids = {x['path']: x['document_id'] for x in store.get(policy, root, cid)['documents']}
        store.label(policy, root, cid, {ids['src/file0.py']: 'relevant', ids['src/file2.py']: 'nonrelevant', ids['src/file1.py']: 'unknown'})
        old = store.export_train(policy, root)
        assert old['rows'] == 1
        old_rows = [json.loads(x) for x in Path(old['path']).read_text(encoding='utf-8').splitlines()]
        assert old_rows[0]['query'] == 'Kde se vytváří rezervace?'
        assert old_rows[0]['positive'] == docs[0]['text'] and old_rows[0]['negative'] == docs[2]['text']

        store.label(policy, root, cid, {ids['src/file2.py']: 'relevant', ids['src/file0.py']: 'nonrelevant', ids['src/file1.py']: 'unknown'}, query_override='Kde se ruší rezervace?')
        assert not Path(old['path']).exists()
        result = store.export_train(policy, root)
        assert result['rows'] == 1
        exported = [json.loads(x) for x in Path(result['path']).read_text(encoding='utf-8').splitlines()]
        assert exported[0]['query'] == 'Kde se ruší rezervace?'
        assert exported[0]['positive'] == docs[2]['text'] and exported[0]['negative'] == docs[0]['text']
        validate_train(exported)
        assert len(exported) == 1
    finally:
        policy.close()


def test_unbound_secret_or_changed_source_never_exported(tmp_path):
    root, state, policy, store, docs, rows = fixture(tmp_path)
    try:
        assert not capture(policy, tmp_path, docs, rows)
        assert not capture(policy, root, docs, rows, 'api_key=SECRET_VALUE')
        altered = [dict(x) for x in docs]
        altered[1]['path'] = 'docs/private.py'
        assert not capture(policy, root, altered, rows)
        assert policy.flush()
        assert store.list(policy, root) == []
        assert capture(policy, root, docs, rows) and policy.flush()
        cid = store.list(policy, root)[0]['candidate_id']
        visible = store.get(policy, root, cid)
        labels = {x['document_id']: 'relevant' if x['path'].endswith('0.py') else 'nonrelevant' for x in visible['documents']}
        store.label(policy, root, cid, labels)
        (root / 'src/file0.py').write_text('tampered source', encoding='utf-8')
        assert store.export_train(policy, root)['rows'] == 0
        with pytest.raises(ValueError, match='scope|source'):
            store.label(policy, root, cid, labels)
    finally:
        policy.close()


def test_restart_dedup_and_local_cli_real_config(tmp_path, capsys):
    root, state, policy, store, docs, rows = fixture(tmp_path)
    assert capture(policy, root, docs, rows) and policy.close()
    # Fresh AgentStateStore runs its strict source schema preflight again.
    replacement = RetrievalCandidateStore(AgentStateStore(state / 'agent_state.sqlite'))
    policy2 = LayaTrainingCollector(enabled=True, mode='personal', personal_roots=[str(root)],
        personal_code_roots=[str(root / 'src')])
    policy2.bind_retrieval_store(replacement)
    try:
        assert capture(policy2, root, docs, rows) and policy2.flush()
        assert policy2.get_stats()['retrieval_candidates']['duplicate'] == 1
        listed = replacement.list(policy2, root)
        assert len(listed) == 1
        config_file = tmp_path / 'fixture.toml'
        config_file.write_text('\n'.join(('[local_ai_hub]', 'config_schema_version = 1', '[server]',
            f'state_dir = {json.dumps(str(state))}', '[agent_state]', 'enabled = true', '[training_capture]',
            'enabled = false', 'mode = "personal"', f'personal_roots = {json.dumps([str(root)])}',
            f'personal_code_roots = {json.dumps([str(root / "src")])}')), encoding='utf-8')
        from tools.model_training.review_retrieval_candidates import main
        args = ['--config', str(config_file), '--root', str(root)]
        assert main(args + ['show', listed[0]['candidate_id']]) == 0
        shown = json.loads(capsys.readouterr().out)
        assert shown['status'] == 'pending' and len(shown['documents']) == 3
        judgments = {x['document_id']: ('relevant' if x['path'].endswith('0.py') else 'nonrelevant') for x in shown['documents']}
        labels = tmp_path / 'judgments.json'
        labels.write_text(json.dumps(judgments), encoding='utf-8')
        assert main(args + ['label', listed[0]['candidate_id'], '--judgments', str(labels), '--query-override', 'How is reservation handled?']) == 0
        assert json.loads(capsys.readouterr().out)['status'] == 'reviewed'
        assert main(args + ['export-train']) == 0
        exported = json.loads(capsys.readouterr().out)
        assert exported['rows'] == 2
        assert main(args + ['reject', listed[0]['candidate_id']]) == 0
        assert json.loads(capsys.readouterr().out)['success']
        assert not Path(exported['path']).exists()
    finally:
        policy2.close()


def test_source_touch_deduplicates_but_disagreeing_labels_fail_export(tmp_path):
    import os
    root, state, policy, store, docs, rows = fixture(tmp_path)
    try:
        assert capture(policy, root, docs, rows) and policy.flush()
        first = store.list(policy, root)[0]['candidate_id']
        path = root / rows[0][0]
        os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 5_000_000_000))
        info = path.stat()
        rows[0] = (rows[0][0], info.st_mtime_ns, info.st_size, rows[0][3])
        assert capture(policy, root, docs, rows) and policy.flush()
        assert len(store.list(policy, root)) == 1
        current = store.get(policy, root, first)
        labels = {d['document_id']: ('relevant' if d['path'].endswith('0.py') else 'nonrelevant') for d in current['documents']}
        store.label(policy, root, first, labels)
        assert capture(policy, root, docs, rows, '  Where is reservation handled? ') and policy.flush()
        second = next(d['candidate_id'] for d in store.list(policy, root) if d['candidate_id'] != first)
        reverse = {key: ('nonrelevant' if label == 'relevant' else 'relevant') for key, label in labels.items()}
        store.label(policy, root, second, reverse)
        with pytest.raises(ValueError, match='conflicting human judgments'):
            store.export_train(policy, root)
    finally:
        policy.close()


def test_reviewed_python_indentation_pair_exports_without_false_conflict(tmp_path):
    root, _, policy, store, docs, rows = fixture(tmp_path)
    code = [
        "def work(ready):\n    if ready:\n        audit()\n        notify()\n",
        "def work(ready):\n    if ready:\n        audit()\n    notify()\n",
    ]
    assert " ".join(code[0].split()) == " ".join(code[1].split())
    for i, body in enumerate(code):
        compile(body, "synthetic.py", "exec")
        path = root / rows[i][0]
        path.write_text(body, encoding="utf-8", newline="")
        info = path.stat()
        rows[i] = (rows[i][0], info.st_mtime_ns, info.st_size,
                   hashlib.sha1(path.read_bytes(), usedforsecurity=False).hexdigest())
        docs[i]["text"] = body
    try:
        for query in ("Where does notify run only when ready?", " WHERE  does notify run only when ready? "):
            assert capture(policy, root, docs, rows, query) and policy.flush()
        candidates = store.list(policy, root)
        assert len(candidates) == 2
        for candidate in candidates:
            visible = store.get(policy, root, candidate["candidate_id"])
            ids = {x["path"]: x["document_id"] for x in visible["documents"]}
            store.label(policy, root, candidate["candidate_id"], {
                ids["src/file0.py"]: "relevant", ids["src/file1.py"]: "nonrelevant", ids["src/file2.py"]: "unknown",
            })
        result = store.export_train(policy, root)
        assert result["rows"] == 1   # Same query family and exact pair deduplicate.
        exported = [json.loads(x) for x in Path(result["path"]).read_text(encoding="utf-8").splitlines()]
        assert exported[0]["positive"] == code[0] and exported[0]["negative"] == code[1]
        assert exported[0]["document_identity_mode"] == "exact_code.v1"
        assert json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))["document_identity_mode"] == "exact_code.v1"
        assert docs[2]["text"] not in (exported[0]["positive"], exported[0]["negative"])
        validate_train(exported)
        assert len(exported) == 1
        assert exported[0]["label_source"] == "human_reviewed"
    finally:
        policy.close()


def test_registered_clone_family_counts_once_for_split_and_keeps_shared_partition(tmp_path):
    family = str(uuid.uuid4())
    roots = [
        _enrolled_clone(tmp_path / "clone-a", family, "src/alpha.py", "def alpha(): return 101"),
        _enrolled_clone(tmp_path / "clone-b", family, "src/beta.py", "def beta(): return 202"),
    ]
    other_ids = [str(uuid.uuid4()), str(uuid.uuid4())]
    roots.extend([
        _enrolled_clone(tmp_path / "clone-c", other_ids[0], "src/gamma.py", "def gamma(): return 303"),
        _enrolled_clone(tmp_path / "clone-d", other_ids[1], "src/delta.py", "def delta(): return 404"),
    ])
    groups = [retrieval_project_group_id(root) for root in roots]
    assert groups[0] == groups[1]
    assert len(set(groups[:3])) == 2

    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    queries = [
        "Which orchard uses rain gauges?",
        "How does compiler handle UTF-16 escapes?",
        "What caused cobalt pigment to fade?",
        "Where is the lighthouse above tidal turbines?",
    ]
    positives = [
        "The hillside orchard measures spring rainfall before pruning apple branches.",
        "A compiler decodes UTF-16 escape sequences before tokenizing identifiers.",
        "Cobalt pigment fades when antique murals receive direct ultraviolet light.",
        "A lighthouse overlooks tidal turbines beside the northern coast.",
    ]
    negatives = [
        "A wooden sailboat drifted past a snowy harbor at sunrise.",
        "Granite lighthouse windows face powerful tidal turbines.",
        "The accounting ledger records unpaid invoices from winter deliveries.",
        "A violin maker selected maple for the instrument's carved body.",
    ]

    def add_example(index):
        group = groups[index]
        sample = {
            "task_types": ["embedding"],
            "group_id": group,
            "contract_version": "synthetic-v1",
            "model_version": "synthetic-fixture",
            "provenance": {
                "source": "synthetic-fixture",
                "source_id": f"clone-{index}",
                "group_id_scheme": "project-id-sha256-v1",
                "repository_sha256": group,
            },
            "input": {
                "query": queries[index],
                "candidate_ids": [f"positive-{index}", f"negative-{index}"],
                "candidate_texts": [positives[index], negatives[index]],
            },
        }
        record = store.record(sample, capture_authorized=True)
        store.transition(record["record_id"], "normalized", {"normalizer": "fixture"})
        store.transition(record["record_id"], "candidate", {"selection": "fixture"})
        store.transition(record["record_id"], "approved", {
            "reviewer": "fixture",
            "reason": "synthetic split test",
            "label": "positive",
        })

    for index in range(3):
        add_example(index)
    with pytest.raises(ValueError, match="at least three independent groups"):
        store.build_manifest(task_type="embedding")

    add_example(3)
    data = store.build_manifest(task_type="embedding")
    validate_pipeline_manifest(data, task_type="embedding")
    by_id = {row["sample"]["provenance"]["source_id"]: row for row in data["examples"]}
    assert len(by_id) == 4
    assert by_id["clone-0"]["group_id"] == by_id["clone-1"]["group_id"] == groups[0]
    assert by_id["clone-0"]["split"] == by_id["clone-1"]["split"]
    assert {row["split"] for row in by_id.values()} == {"train", "dev", "test"}
