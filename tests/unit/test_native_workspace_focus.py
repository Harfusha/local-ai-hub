"""Portable regressions for metadata-only agent focus. No live hosts/models or extra dependencies."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from local_ai_hub import http_routes_post
from local_ai_hub.operational_mode import load_operational_mode, publish_preprocessing_ready
from local_ai_hub.preprocess import ProjectPreprocessor


class WorkspaceFocusTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name).resolve()
        self.a, self.b = (str(d / name) for name in ("other", "active"))
        for r in (self.a, self.b):
            Path(r).mkdir()
        self.now = time.time()
        self.trace, self.writer_calls = [], 0
        self.db = d / "fixture.sqlite"
        self.control = sqlite3.connect(self.db)
        self.addCleanup(self.control.close)
        self.control.executescript("""
            CREATE TABLE projects(root TEXT PRIMARY KEY, registered_at REAL, paused INTEGER, status TEXT,
              phase TEXT,last_requested_at REAL,updated_at REAL,retry_after REAL,force_refresh INTEGER,
              generation INTEGER,inventory_request_generation INTEGER,inventory_completed_generation INTEGER,
              next_check_at REAL DEFAULT 0, last_error TEXT);
            CREATE TABLE file_refs(root TEXT, path TEXT, card_key TEXT, size INTEGER, needs_hash INTEGER,
              last_accessed_at REAL DEFAULT 0, centrality_score REAL DEFAULT 0, PRIMARY KEY(root,path));
        """)
        p = self.p = object.__new__(ProjectPreprocessor)
        p.state_dir, p.enabled, p.cfg, p.config = d, True, {}, {"background_gpu": {"file_batch_size": 4}}
        p._dirty_lock, p._touch_lock, p._db_lock = threading.Lock(), threading.Lock(), threading.RLock()
        p._hash_git_maps_lock, p._hash_git_maps = threading.Lock(), {}
        p._paused, p._stop, p._cpu_wakeup = (threading.Event() for _ in range(3))
        p._recent_watch_events, p._dirty_paths, p._missed_watch_events, p._watch_revisions = {}, {}, {}, {}
        p._missed_watch_content = set()
        p._watcher_active, p._inventory_recovery_checked, p.max_preprocessing_projects = True, True, 1
        p._last_touch, p._touch_debounce_seconds = {}, 15.
        p._exclusive_mode_active = lambda: False
        p._learned_priority_paths = lambda _root: ()
        p._configured_preprocessing_model = lambda: ""
        p._file_card_enrichment_enabled = lambda: False
        p._warm_file_card_ready = lambda: True
        p.rag, p.ingest_cache = None, None
        p.repo_tools = SimpleNamespace(extensions={".py"}, special_filenames=set(), ignore_dirs={"build"})
        p._connect, p._write_retry = self.connect, self.write
        self.reset_roots()

    def connect(self):
        con = sqlite3.connect(self.db)
        con.row_factory = sqlite3.Row
        con.set_trace_callback(self.trace.append)
        return con

    def write(self, fn, **_kwargs):
        self.writer_calls += 1
        with closing(self.connect()) as con:
            value = fn(con)
            con.commit()
            return value

    def reset_roots(self):
        self.control.execute("DELETE FROM projects")
        self.control.executemany("INSERT INTO projects VALUES(?,?,0,'queued','lexical',0,?,0,0,9,13,13,0,NULL)",
                                [(self.a, self.now-200, self.now-20), (self.b, self.now-200, self.now-30)])
        self.control.commit()
        self.p._bound_workspace_focus, self.p._bound_workspace_focus_cooldown = {}, {}
        self.p._last_touch, self.p._card_focus_consumed = {}, {}

    def add_files(self):
        paths = [f"a_{i:03}.py" for i in range(100)] + ["z_focus.py"]
        self.control.executemany("INSERT INTO file_refs(root,path,card_key,size,needs_hash) VALUES(?,?,NULL,10,0)",
                                 [(r, path) for r in (self.a,self.b) for path in paths])
        self.control.commit()

    def batch(self, root, *, since=None, limit=4):
        rows = self.p._find_next_files(root, limit, enrich_cards=False, focus_registered_at=since)
        return [r["path"] for r in rows]

    def native_save(self, path="z_focus.py"):
        return self.p.notify_path_changed(str(Path(self.b)/path), root_hint=self.b, watcher_event="modified")

    def test_native_save_borrowed_slot_is_one_shot_with_complete_normal_coverage(self):
        self.add_files()
        for _ in range(100):
            self.assertTrue(self.native_save())
        self.assertEqual(self.writer_calls, 1)
        self.assertEqual(self.p._dirty_paths[self.b], {"z_focus.py"})
        self.assertEqual(len(self.p._recent_watch_events), 1)
        original = self.batch(self.b)
        self.assertNotIn("z_focus.py", original)
        self.trace.clear()
        batches = []
        while paths := self.batch(self.b, since=self.now-200):
            batches.append(paths)
            self.control.executemany("UPDATE file_refs SET card_key='simulated-complete' WHERE root=? AND path=?",
                                     [(self.b, path) for path in paths])
            self.control.commit()
        self.assertEqual(batches[0], ["z_focus.py", *original[:3]])
        flat = [path for paths in batches for path in paths]
        self.assertEqual((len(batches), len(flat), len(set(flat))), (26,101,101))
        self.assertEqual(sum(" AND path IN" in q for q in self.trace), 1)

    def test_weak_file_hint_does_not_expand_scope_or_eligibility(self):
        self.add_files()
        self.assertTrue(self.native_save())
        normal = self.batch(self.b)
        self.assertEqual(self.batch(self.a, since=self.now-200), normal)
        self.assertEqual(self.batch(self.b, since=time.time()+1), normal)
        self.p._dirty_lock.acquire()
        try:
            self.assertEqual(self.batch(self.b, since=self.now-200), normal)
        finally:
            self.p._dirty_lock.release()
        self.p._learned_priority_paths = lambda _r: ("a_099.py",)
        self.assertEqual(self.batch(self.b, since=self.now-200)[0], "a_099.py")
        self.p._learned_priority_paths = lambda _r: ()
        with self.control:
            self.control.execute("UPDATE file_refs SET card_key='already-current' WHERE root=? AND path='z_focus.py'", (self.b,))
        self.assertEqual(self.batch(self.b, since=self.now-200), normal)

    def test_file_worker_forwards_registration_timestamp_except_for_warm_only(self):
        class Selected(Exception):
            pass
        for warm, expected in ((False,self.now-200), (True,None)):
            with self.subTest(warm=warm):
                with patch.object(self.p, "_find_next_files", side_effect=Selected) as select:
                    with self.assertRaises(Selected):
                        self.p._step_file_card({"root":self.b, "registered_at":self.now-200,
                                                "phase":"files","_warm_cards_only":warm})
                select.assert_called_once_with(self.b,4,enrich_cards=False,focus_registered_at=expected)

    def test_gateway_input_to_real_cpu_ranking_has_no_added_sql_or_model_request(self):
        class Host:
            headers = {}
            def _bind_repository_root_payload(_self, payload):
                return payload["root"] == self.b
            def _send(_self,status,_body,**_kwargs):
                _self.status = status
        host = Host()
        calls = []
        def completion(*args, **kwargs):
            calls.append(kwargs["repository_root"])
            return {"done":True,"model":"fixture","message":{"role":"assistant","content":"synthetic"}}
        app = SimpleNamespace(config={"models":{"primary":"fixture","opencode":"fixture"}},
                              runtime=SimpleNamespace(installed_models=lambda:["fixture"]),
                              services=SimpleNamespace(proxy_request=completion),preprocessor=self.p)
        self.trace.clear()
        self.assertEqual(self.p._next_cpu_project()["root"],self.a)
        statements, writer = len(self.trace), self.writer_calls
        self.reset_roots()
        self.trace.clear()
        self.writer_calls = 0
        with patch.object(http_routes_post,"services_module",SimpleNamespace(APP=app,time=time)):
            for _ in range(100):
                http_routes_post.HTTPPostRoutesMixin._handle_post_opencode_gateway(
                    host, {"root":self.b,"model":"fixture","messages":[{"role":"user","content":"fixture"}]})
                self.assertEqual(host.status,200)
        self.assertEqual(calls, [self.b]*100)
        self.assertEqual(len(self.p._bound_workspace_focus), 1)
        self.assertFalse(self.trace)
        self.assertEqual(self.writer_calls, 0)
        self.assertEqual(self.p._next_cpu_project()["root"], self.b)
        self.assertEqual((len(self.trace), self.writer_calls), (statements,writer))
        self.assertEqual(tuple(self.control.execute("SELECT last_requested_at,generation,inventory_request_generation FROM projects WHERE root=?", (self.b,)).fetchone()),(0,9,13))
        self.assertFalse(self.p.note_bound_workspace_focus(self.b,self.now))

    def test_real_priority_fences_take_precedence_over_coarse_workspace_presence(self):
        for root, sql in ((self.a,"force_refresh=1"),(self.a,"last_requested_at=?"),(self.a,"updated_at=?"),
                          (self.b,"paused=1"),(self.b,"status='complete',phase='complete'"),
                          (self.b,"phase='file_card_enrichment'"),(self.b,"phase='rag'"),
                          (self.b,"registered_at=?"),(self.b,"retry_after=?")):
            with self.subTest(sql=sql):
                self.reset_roots()
                elapsed = {"last_requested_at=?":-2,"updated_at=?":-400,"registered_at=?":1,"retry_after=?":100}
                params = [self.now+elapsed[sql]] if sql in elapsed else []
                with self.control:
                    self.control.execute("UPDATE projects SET "+sql+" WHERE root=?", (*params,root))
                self.assertTrue(self.p.note_bound_workspace_focus(self.b,self.now))
                self.assertEqual(self.p._next_cpu_project()["root"], self.a)

    def test_existing_mode_and_resource_gates_do_not_start_new_work(self):
        def set_mode(mode, rev):
            (self.p.state_dir/"operational_mode.json").write_text(json.dumps({
                "mode":mode,"revision":rev,"updated_at":"2026-01-02T00:00:00Z"}), encoding="utf-8")
        for mode in ("gaming","maintenance","preprocessing"):
            with self.subTest(mode=mode):
                set_mode(mode,1)
                self.trace.clear()
                self.assertFalse(self.p._background_work_allowed())
                self.assertFalse(self.native_save())
                self.assertFalse(self.trace)
                self.assertEqual(self.writer_calls,0)
        publish_preprocessing_ready(self.p.state_dir,load_operational_mode(self.p.state_dir))
        self.assertTrue(self.p._background_work_allowed())
        set_mode("preprocessing",2)
        self.assertFalse(self.p._background_work_allowed())
        set_mode("active",3)
        self.p.background_admission_hold = SimpleNamespace(active=lambda:True)
        self.assertFalse(self.native_save())
        self.assertFalse(self.trace)
        self.p._paused.set()
        self.assertFalse(self.p.note_bound_workspace_focus(self.b,self.now))


if __name__ == "__main__":
    unittest.main()
