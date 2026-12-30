from contextlib import closing
from types import SimpleNamespace
import sqlite3
import threading

import pytest
from local_ai_hub import code_index_demand
from local_ai_hub.preprocess import ProjectPreprocessor, _ensure_file_refs_revision_tracking
from local_ai_hub.project_config import ProjectSettings


class FakeIndex:
    def __init__(self, *, pending=False):
        self.pending = pending
        self.indexed = {}
        self.pages = []
        self.batches = []
        self.usage = []
        self.pruned = []

    def prune(self, root, paths):
        self.pruned.append((root, len(paths)))
        return {'success': True}

    def record_usage(self, root, rows):
        self.usage.append((root, tuple(row['path'] for row in rows)))

    def files_needing_reindex(self, root, refs):
        self.pages.append(tuple(refs))
        return [(path, digest) for path, digest in refs if self.indexed.get(path) != digest] if self.pending else []

    def update_files_batch(self, root, refs):
        self.batches.append(tuple(refs))
        self.indexed.update(refs)
        return {'files_processed': len(refs), 'cached': 0}


def make_pre(tmp_path, monkeypatch, *, count=1200, pending=False, tracking=True):
    root = tmp_path / 'repo'
    root.mkdir()
    root_s = str(root)
    db = tmp_path / 'pre.sqlite'
    path = lambda i: f'pkg/p{i:05}.py'
    with closing(sqlite3.connect(db)) as con:
        con.execute('CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,size INTEGER,mtime_ns INTEGER,needs_hash INTEGER, PRIMARY KEY(root,path))')
        if tracking:
            _ensure_file_refs_revision_tracking(con, allow_create=True)
        con.executemany('INSERT INTO file_refs VALUES(?,?,?,?,?,0)', ((root_s,path(i),f'hash-{i}',32,1) for i in range(count)))
        con.commit()
    state = SimpleNamespace(demand=[], git=[path(count-1)], neighbors=[], evidence_reads=0,
                            git_reads=0, expand_reads=0, path_checks=0, settings=None,
                            excluded=set(), sql=[], transitions=[], progress=[])

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        con.set_trace_callback(lambda q: state.sql.append(q.split(' WHERE ')[0]))
        return con

    def recent(root_arg, *, limit):
        assert root_arg == root_s and limit == 256
        state.evidence_reads += 1
        return [{'path': p} for p in state.demand]

    def git(root_arg, allowed):
        assert root_arg == root_s
        state.git_reads += 1
        return [p for p in state.git if p in allowed]

    def expand(root_arg, seeds, eligible, *args, **kwargs):
        assert str(root_arg) == root_s
        state.expand_reads += 1
        return [p for p in state.neighbors if p in eligible]

    def path_allowed(root_arg, rel, *args, **kwargs):
        assert root_arg == root_s
        state.path_checks += 1
        return rel not in state.excluded

    monkeypatch.setattr(code_index_demand, 'one_hop_related_files', expand)
    monkeypatch.setattr(code_index_demand, 'two_hop_related_files', expand)
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock = threading.RLock()
    pre._stats_lock = threading.RLock()
    pre._stats = {'code_index_files': 0}
    pre._connect = connect
    pre._code_index_allowed_cache_lock = threading.Lock()
    pre._code_index_allowed_cache = {}
    pre._code_index_demand_cache = {}
    pre._code_index_scan_cursors = {}
    pre._missing_refs_checked_generations = {(root_s, 1, 0), (root_s, 2, 0)}
    pre._prune_missing_file_refs = lambda *_: 0
    pre._project_settings = lambda *_: state.settings
    pre._project_path_allowed = path_allowed
    pre._proactive_git_seeds = git
    pre._set_project = lambda _root, **values: state.transitions.append(values)
    pre._record_progress = lambda _root, value: state.progress.append(value)
    pre.cfg = {'code_index_files_per_step': 8}
    pre.repo_tools = SimpleNamespace(ignore_dirs=set())
    pre.code_index = FakeIndex(pending=pending)
    pre.services = SimpleNamespace(evidence_store=SimpleNamespace(recent_paths=recent))
    row = {'root': root_s, 'generation': 1}
    return pre, row, state, db, path


def cursor(pre, row):
    return pre._code_index_scan_cursors[row['root']]


def test_unchanged_plan_reused_without_extra_queries_or_demand_reads(tmp_path, monkeypatch):
    pre, row, state, db, path = make_pre(tmp_path, monkeypatch)
    assert pre._step_code_index(row)
    first = cursor(pre, row)
    assert first[2] == 256 and first[1][0][0] == path(1199)
    state.sql.clear()
    assert pre._step_code_index(row)
    second = cursor(pre, row)
    assert second[2] == 512
    assert second[1] is first[1], 'unchanged full path/digest tuple was recreated'
    assert state.evidence_reads == state.git_reads == 2
    assert state.expand_reads == 1 and state.path_checks == 1200
    assert state.sql == ['BEGIN','SELECT revision FROM file_refs_revision']
    assert pre.code_index.pages[1] == first[1][256:512]


def test_new_git_and_demand_priority_applies_on_next_scan(tmp_path, monkeypatch):
    pre, row, state, db, path = make_pre(tmp_path, monkeypatch)
    pre._step_code_index(row)
    first = cursor(pre,row)[1]
    state.git[:] = [path(1000)]
    state.neighbors[:] = [path(999)]
    pre._step_code_index(row)
    second = cursor(pre,row)
    assert second[2] == 512 and second[1] is first
    state.demand[:] = [path(700),path(701),path(700)]
    state.neighbors[:] = [path(702)]
    pre._step_code_index(row)
    third = cursor(pre,row)
    assert third[2] == 768 and third[1] is first
    assert state.evidence_reads == 3 and state.git_reads == 2
    assert pre.code_index.usage[-1][1] == tuple(state.demand)
    pre._step_code_index(row)
    assert cursor(pre,row)[2] == 1024 and cursor(pre,row)[1] is first
    pre._step_code_index(row)
    assert row['root'] not in pre._code_index_scan_cursors
    pre._step_code_index(row)
    next_plan = cursor(pre,row)
    assert next_plan[2] == 256
    assert tuple(p for p,_ in next_plan[1][:3]) == (path(700),path(701),path(702))


def test_same_order_after_priority_change_retains_offset(tmp_path, monkeypatch):
    pre,row,state,db,path = make_pre(tmp_path,monkeypatch)
    state.git[:] = [path(0)]
    pre._step_code_index(row)
    initial = cursor(pre,row)[1]
    state.demand[:] = [path(0),path(1)]
    pre._step_code_index(row)
    second = cursor(pre,row)
    assert second[1] == initial and second[2] == 512
    pre._step_code_index(row)
    assert cursor(pre,row)[1] is second[1]
    assert cursor(pre,row)[2] == 768


def test_revision_change_same_count_and_eviction_rebuild_exact_plan(tmp_path,monkeypatch):
    pre,row,state,db,path = make_pre(tmp_path,monkeypatch)
    pre._step_code_index(row)
    initial = cursor(pre,row)[1]
    with closing(sqlite3.connect(db)) as con, con:
        con.execute('UPDATE file_refs SET content_hash=? WHERE root=? AND path=?',('new-digest',row['root'],path(1199)))
    pre._step_code_index(row)
    second = cursor(pre,row)
    assert second[2] == 511 and second[1][-1] == (path(1199),'new-digest')
    assert second[1][:255] == initial[1:256]
    assert len(second[1]) == len(initial) and second[1] != initial
    assert state.path_checks == 2400
    # Cache eviction/reconstitution is not the previous allowlist instance even
    # when revision and rows are equal. Rebuild exactly, retaining covered offset.
    pre._code_index_allowed_cache.clear()
    pre._step_code_index(row)
    third = cursor(pre,row)
    assert third[1] == second[1] and third[1] is not second[1] and third[2] == 767
    assert state.path_checks == 3600
    pre._step_code_index(row)
    assert cursor(pre,row)[1] is third[1] and cursor(pre,row)[2] == 1023


def test_unknown_revision_never_reuses_full_plan_and_checks_changed_paths(tmp_path,monkeypatch):
    pre,row,state,db,path = make_pre(tmp_path,monkeypatch,tracking=False)
    pre._step_code_index(row)
    first = cursor(pre,row)[1]
    pre._step_code_index(row)
    second = cursor(pre,row)
    assert second[1] == first and second[1] is not first and second[2] == 512
    assert not pre._code_index_allowed_cache
    with closing(sqlite3.connect(db)) as con, con:
        con.execute('UPDATE file_refs SET content_hash=? WHERE root=? AND path=?',('new-digest',row['root'],path(1199)))
    pre._step_code_index(row)
    assert cursor(pre,row)[2] == 767 and cursor(pre,row)[1][-1] == (path(1199),'new-digest')
    assert state.path_checks == 3600 and state.expand_reads == 3


def test_settings_generation_and_bundle_import_preserve_existing_scope(tmp_path,monkeypatch):
    pre,row,state,db,path = make_pre(tmp_path,monkeypatch)
    row['registration_source'] = 'bundle-import'
    state.demand[:] = [path(1199),path(0)]
    pre._step_code_index(row)
    initial = cursor(pre,row)[1]
    assert initial[0][0] == path(0) and initial[-1][0] == path(1199)
    assert state.git_reads == state.expand_reads == 0
    assert pre.code_index.usage[-1][1] == tuple(state.demand)
    pre._step_code_index(row)
    assert cursor(pre,row)[1] is initial
    state.settings = ProjectSettings(max_file_size_bytes=100)
    state.excluded.add(path(1))
    pre._step_code_index(row)
    second = cursor(pre,row)
    assert second[2] == 256 and len(second[1]) == 1199
    assert path(1) not in dict(second[1])
    row['generation'] = 2
    pre._step_code_index(row)
    assert cursor(pre,row)[2] == 256


def test_dependency_failure_does_not_drop_unprioritized_refs(tmp_path,monkeypatch):
    pre,row,state,db,path = make_pre(tmp_path,monkeypatch)
    state.demand[:] = [path(1000)]
    def fails(*args,**kwargs):
        raise OSError('synthetic unavailable')
    monkeypatch.setattr(code_index_demand,'one_hop_related_files',fails)
    pre._step_code_index(row)
    first=cursor(pre,row)[1]
    assert first[0][0] == path(1000) and len(first) == 1200
    pre._step_code_index(row)
    assert cursor(pre,row)[1] is first and cursor(pre,row)[2] == 512
