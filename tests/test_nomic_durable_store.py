"""Actual reservation-store transaction against an in-memory capacity file."""
from contextlib import contextmanager, ExitStack
import copy
import io
import json
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch

from local_ai_hub import external_gpu_reservation as m
from local_ai_hub import nomic_terminal_evidence as e
from local_ai_hub import process_utils

TOKEN="2"*64
PARENT="1"*32
LAUNCH="3"*32
GPU="6"*64
ENGINE=r"c:\synthetic\llama-server.exe"
SCHEMA1={"schema_version":1,"leases":[]}


def identity(pid,birth):
    return {"pid":pid,"creation_identity":birth,"creation_identity_type":"windows_creation_filetime_100ns",
            "executable":ENGINE if pid==19 else r"c:\synthetic\python.exe"}


class Process:
    def __init__(self):
        self.pid=19
        self.code=None
        self._local_ai_job_handle=object()
    def poll(self):
        return self.code


class VirtualPath:
    def __init__(self,case):
        self.case=case
        self.name="virtual.capacity.json"
        self.parent="/virtual"
    def is_symlink(self):return False
    def exists(self):return self.case.raw is not None
    def open(self,mode):
        assert self.case.lock and mode=="rb"
        if self.case.fail_read:
            self.case.fail_read=False
            raise OSError("readback unavailable")
        if self.case.raw is None:raise FileNotFoundError()
        return io.BytesIO(self.case.raw)
    def unlink(self,missing_ok=False):
        assert self.case.lock
        if self.case.fail_unlink:raise OSError("unlink")
        self.case.raw=None
        self.case.writes.append("unlink")


class Writer(io.StringIO):
    def __init__(self,case):
        super().__init__()
        self.case=case
    def fileno(self):return 42
    def __exit__(self,*args):
        self.case.temp=self.getvalue().encode("utf-8")
        self.close()


class Case:
    def __init__(self, old_store=None):
        self.now=time.time()
        base=116444736000000000+int(self.now*10_000_000)
        self.owner=identity(17,base-100000000)
        self.native=identity(19,base+10000000)
        self.processes={17:self.owner,19:self.native}
        self.alive={17:True,19:True}
        self.host="7"*64
        self.parent={"owner":"embedding:17:7","generation":PARENT,"token_digest":TOKEN,
                     "state":"active","expires_at":self.now+100,"owner_vram_budget_bytes":2000}
        self.raw=None
        self.temp=None
        self.lock=False
        self.operation=False
        self.lost=threading.Event()
        self.writes=[]
        self.audits=[]
        self.fail_replace=False
        self.fail_unlink=False
        self.fail_read=False
        self.fail_after_replace=False
        self.fail_audit=False
        self.job_empty=True
        self.job_member=True
        self.proc=Process()
        self.store=m.ExternalGpuReservationStore(Path("/virtual/reservation"),clock=lambda:self.now)
        self.restart_store=m.ExternalGpuReservationStore(Path("/virtual/reservation"),clock=lambda:self.now)
        self.old_store=old_store(Path("/virtual/reservation"),clock=lambda:self.now) if old_store else None
        for store in [self.store,self.restart_store]+([self.old_store] if self.old_store else []):
            store.capacity_leases_path=VirtualPath(self)
            store._locked=self._locked
            store._operation_guard=self._operation_guard
            store._heartbeat=self._heartbeat
            store._read_unlocked=self._parent
            store._append_audit=self._audit
            store._operator_release_marker_unlocked=lambda:None
            store._remove_unlocked=self._unexpected_remove
    @contextmanager
    def _locked(self):
        assert not self.lock
        self.lock=True
        try:yield
        finally:self.lock=False
    @contextmanager
    def _operation_guard(self):
        if self.operation:raise OSError("busy")
        self.operation=True
        try:yield
        finally:self.operation=False
    @contextmanager
    def _heartbeat(self,token,generation,state):
        assert self.operation
        yield self.lost
    def _parent(self):
        assert self.lock
        return copy.deepcopy(self.parent)
    def _audit(self,event):
        assert self.lock
        if self.fail_audit:raise OSError("audit unavailable")
        self.audits.append(copy.deepcopy(event))
    def _unexpected_remove(self,*args,**kw):
        raise AssertionError("Unexpected parent removal")
    def _replace(self,*args,**kw):
        assert self.lock
        if self.fail_replace:raise OSError("interrupted replace")
        self.raw=self.temp
        self.writes.append("replace")
        if self.fail_after_replace:
            self.fail_read=True
            self.fail_after_replace=False
    def _mkstemp(self,*args,**kw):
        assert self.lock
        return 42,"virtual-temp"
    def _temp_unlink(self,*args):
        self.temp=None
    def _identity(self,pid):
        return copy.deepcopy(self.processes.get(pid))
    @contextmanager
    def mocks(self):
        with ExitStack() as stack:
            for obj,k,val in ((m.os,"name","nt"),(m.os,"getpid",lambda:17),
                (m.os,"fdopen",lambda *a,**k:Writer(self)),(m.os,"fsync",lambda fd:None),
                (m.os,"replace",self._replace),(m.os,"unlink",self._temp_unlink),
                (m.tempfile,"mkstemp",self._mkstemp),(e.subprocess,"Popen",Process),
                (e,"windows_host_identity",lambda:self.host),(e,"process_identity",self._identity),
                (process_utils,"process_identity",self._identity),
                (e,"process_is_alive",lambda pid:self.alive.get(pid)),
                (process_utils,"process_is_alive",lambda pid:self.alive.get(pid)),
                (e,"windows_job_contains_process",lambda j,p,i:
                    self.job_member and j is self.proc._local_ai_job_handle and p==19 and i==self.native),
                (e,"wait_job_object_empty",lambda j,timeout_ms:
                    self.job_empty if j is self.proc._local_ai_job_handle and timeout_ms==0 else False)):
                stack.enter_context(patch.object(obj,k,val))
            yield
    def with_keepalive(self,store=None):
        return (store or self.store).keepalive(TOKEN,PARENT,state="active")
    def begin(self,store=None,**change):
        args={"launch_id":LAUNCH,"engine":ENGINE,"requested_bytes":1000,"total_bytes":5000,
              "available_bytes":4000,"protected_free_bytes":1000,"free_sample_timestamp":self.now,
              "capacity_gpu_identity":GPU}
        args.update(change)
        return (store or self.store).begin_nomic_capacity_lease(TOKEN,PARENT,**args)
    def persisted(self,store=None):
        with self._locked():
            return (store or self.store)._read_capacity_leases_unlocked()
    def bind(self,row,store=None):
        return (store or self.store).bind_nomic_capacity_launch(TOKEN,PARENT,row["lease_id"],row["generation"],self.proc)
    def record(self,row,store=None):
        return (store or self.store).record_nomic_terminal(TOKEN,PARENT,row["lease_id"],row["generation"])
    def release(self,row,store=None):
        return (store or self.store).release_nomic_terminal_capacity(TOKEN,PARENT,row["lease_id"],row["generation"])
    def recover(self,row,**change):
        args={"consent":True,"audit_reason":"synthetic approved exact terminal"}
        args.update(change)
        return self.restart_store.recover_nomic_terminal_capacity(row["lease_id"],row["generation"],**args)
    def clear_originals(self):
        self.processes={17:None,19:None}
        self.alive={17:False,19:False}
    def start_to_bound(self):
        row=self.begin()
        assert row is not None
        assert self.bind(row)
        return row
    def start_to_terminal(self):
        row=self.start_to_bound()
        self.proc.code=0
        assert self.record(row)
        return row
    def assert_generic_denied(self,row):
        before=self.raw
        assert not self.store.release_capacity_lease(row["lease_id"],row["owner"],row["generation"])
        assert not self.store.release_current_with_consent(consent=True,audit_reason="synthetic")
        assert not self.store.release_with_consent(PARENT,consent=True,audit_reason="synthetic")
        assert self.raw==before


class DurableStoreTests(unittest.TestCase):
    def test_exact_intent_bound_terminal_cas_and_ordinary_schema_restore(self):
        c=Case()
        with c.mocks(),c.with_keepalive():
            row=c.begin()
            self.assertIsNotNone(row)
            self.assertEqual(c.persisted()["schema_version"],2)
            self.assertNotIn("nomic_launch_binding",row)
            self.assertFalse(c.release(row))
            self.assertFalse(c.record(row))
            c.assert_generic_denied(row)
            self.assertIsNone(c.begin())
            self.assertTrue(c.bind(row))
            self.assertFalse(c.bind(row))
            self.assertFalse(c.record(row))
            c.proc.code=0
            c.job_empty=False
            self.assertFalse(c.record(row))
            c.job_empty=True
            self.assertTrue(c.record(row))
            self.assertTrue(c.record(row))
            self.assertIn("nomic_terminal_receipt",c.persisted()["leases"][0])
            c.assert_generic_denied(row)
            self.assertTrue(c.release(row))
            self.assertEqual(c.persisted(),SCHEMA1)
            self.assertFalse(c.release(row))
            self.assertEqual(c.parent["generation"],PARENT)
            self.assertEqual(c.writes,["replace","replace","replace","unlink"])

    def test_prelaunch_refusals(self):
        for bad in ("no-operation","other-instance","wrong-thread","lost","expired","foreign-owner",
                    "owner-unknown","host-unknown","nonwindows","stale-sample","bad-engine","small-capacity","parent-budget","ordinary-capacity"):
            c=Case()
            with c.mocks(),c.with_keepalive():
                if bad=="no-operation":c.store._operation_local.authority=None
                elif bad=="lost":c.lost.set()
                elif bad=="expired":c.parent["expires_at"]=c.now-1
                elif bad=="foreign-owner":c.parent["owner"]="embedding:18:7"
                elif bad=="owner-unknown":c.processes[17]=None
                elif bad=="host-unknown":c.host=None
                elif bad=="parent-budget":c.parent["owner_vram_budget_bytes"]=999
                elif bad=="ordinary-capacity":
                    c.raw=json.dumps({"schema_version":1,"leases":[{"owner":"scheduler-job:2","requested_bytes":1,
                        "lease_id":"1","generation":"2","reservation_generation":PARENT,"created_at":c.now}]}).encode()
                if bad=="other-instance":result=c.begin(c.restart_store)
                elif bad=="wrong-thread":
                    result=[]
                    worker=threading.Thread(target=lambda:result.append(c.begin()))
                    worker.start();worker.join()
                    result=result[0]
                elif bad=="nonwindows":
                    with patch.object(m.os,"name","posix"):result=c.begin()
                elif bad=="stale-sample":result=c.begin(free_sample_timestamp=c.now-6)
                elif bad=="bad-engine":result=c.begin(engine=r"c:\synthetic\other.exe")
                elif bad=="small-capacity":result=c.begin(available_bytes=1999)
                else:result=c.begin()
                self.assertIsNone(result,bad)
                self.assertEqual(c.writes,[],bad)

    def test_post_write_sample_expiry_leaves_intent_fenced(self):
        for delay, expected in ((0, True), (5, True), (5.0001, False), (6, False), (-0.5, False), (101, False)):
            c=Case()
            original_replace=c._replace
            def slow_replace(*args, **kwargs):
                original_replace(*args, **kwargs)
                c.now+=delay
            c._replace=slow_replace
            with c.mocks(),c.with_keepalive():
                row=c.begin()
                self.assertEqual(row is not None,expected,delay)
                ledger=c.persisted()
                self.assertEqual(ledger["schema_version"],2)
                persisted=ledger["leases"][0]
                self.assertNotIn("nomic_launch_binding",persisted)
                self.assertNotIn("nomic_terminal_receipt",persisted)
                self.assertEqual(c.writes,["replace"])
                if row is not None:
                    self.assertEqual(row,persisted)
                c.assert_generic_denied(persisted)
        c=Case()
        delayed=False
        def slow_final_host():
            nonlocal delayed
            if c.writes and not delayed:
                c.now+=6
                delayed=True
            return c.host
        with c.mocks(),c.with_keepalive(),patch.object(e,"windows_host_identity",slow_final_host):
            self.assertIsNone(c.begin())
            self.assertTrue(delayed)
            persisted=c.persisted()["leases"][0]
            self.assertNotIn("nomic_launch_binding",persisted)
            self.assertEqual(c.writes,["replace"])
            c.assert_generic_denied(persisted)

    def test_partial_and_interrupted_writes_remain_fenced(self):
        for step in ("intent","binding","terminal","release"):
            for mode in ("before-replace","after-replace") if step!="release" else ("unlink","audit"):
                c=Case()
                with c.mocks(),c.with_keepalive():
                    if step=="intent":
                        c.fail_replace=mode=="before-replace";c.fail_after_replace=mode=="after-replace"
                        self.assertIsNone(c.begin())
                        self.assertEqual(c.persisted()["schema_version"],1 if c.fail_replace else 2)
                        continue
                    row=c.begin()
                    if step=="binding":
                        c.fail_replace=mode=="before-replace";c.fail_after_replace=mode=="after-replace"
                        self.assertFalse(c.bind(row))
                        self.assertFalse(c.record(row))
                    else:
                        self.assertTrue(c.bind(row));c.proc.code=0
                        if step=="terminal":
                            c.fail_replace=mode=="before-replace";c.fail_after_replace=mode=="after-replace"
                            self.assertFalse(c.record(row))
                        else:
                            self.assertTrue(c.record(row))
                            c.fail_unlink=mode=="unlink";c.fail_audit=mode=="audit"
                            self.assertFalse(c.release(row))
                    self.assertEqual(c.persisted()["schema_version"],2)
                    c.assert_generic_denied(row)

    def test_restart_recovery_only_positive_exact_terminal(self):
        for phase in ("intent","binding","terminal"):
            for owner in ("dead","reused","live","unknown"):
                c=Case()
                with c.mocks():
                    with c.with_keepalive():
                        row=c.begin()
                        if phase!="intent":self.assertTrue(c.bind(row))
                        if phase=="terminal":c.proc.code=0;self.assertTrue(c.record(row))
                    c.clear_originals()
                    if owner=="live":c.processes[17]=c.owner
                    elif owner=="reused":c.processes[17]=identity(17,c.owner["creation_identity"]+1)
                    elif owner=="unknown":c.alive[17]=None
                    c.parent["expires_at"]=c.now-100
                    old=c.raw
                    expected=phase=="terminal" and owner in ("dead","reused")
                    self.assertIs(c.recover(row),expected,(phase,owner))
                    self.assertEqual(c.persisted()["schema_version"],1 if expected else 2)
                    if not expected:self.assertEqual(c.raw,old)
                    self.assertEqual(c.parent["generation"],PARENT)

    def test_owner_lost_or_generation_drift_no_release(self):
        for bad in ("lost","expired","parent-token","parent-gen","host","pid-reuse","foreign-instance"):
            c=Case()
            with c.mocks(),c.with_keepalive():
                row=c.start_to_bound()
                c.proc.code=0
                self.assertTrue(c.record(row))
                if bad=="lost":c.lost.set()
                elif bad=="expired":c.parent["expires_at"]=0
                elif bad=="parent-token":c.parent["token_digest"]="8"*64
                elif bad=="parent-gen":c.parent["generation"]="8"*32
                elif bad=="host":c.host="8"*64
                elif bad=="pid-reuse":c.processes[17]=identity(17,c.owner["creation_identity"]+1)
                self.assertFalse(c.release(row,c.restart_store if bad=="foreign-instance" else None),bad)
                self.assertEqual(c.persisted()["schema_version"],2)

    def test_preintent_process_and_receipt_shaped_bytes_not_authority(self):
        c=Case()
        with c.mocks(),c.with_keepalive():
            row=c.begin()
            c.native["creation_identity"]=116444736000000000+int((c.now-10)*10_000_000)
            self.assertFalse(c.bind(row))
            c.native["creation_identity"]=116444736000000000+int((c.now+1)*10_000_000)
            self.assertTrue(c.bind(row))
            ledger=c.persisted()
            bound=ledger["leases"][0]
            bound["nomic_terminal_receipt"]={"schema":e._SCHEMA,"binding_sha256":e._digest(bound["nomic_launch_binding"]),
                                            "root_exit_code":0,"job_active_processes":0}
            c.raw=json.dumps(ledger).encode()
            self.assertFalse(c.record(row))
            self.assertFalse(c.release(row))

    def test_recovery_consent_mutex_host_and_audit(self):
        for bad in ("no-consent","bad-reason","mutex","host","unknown-host","native-live","missing-parent",
                    "foreign-token","audit","unlink","late-identity"):
            c=Case()
            with c.mocks():
                with c.with_keepalive():row=c.start_to_terminal()
                c.clear_originals()
                if bad=="host":c.host="8"*64
                elif bad=="unknown-host":c.host=None
                elif bad=="native-live":c.processes[19]=c.native
                elif bad=="missing-parent":c.parent=None
                elif bad=="foreign-token":c.parent["token_digest"]="8"*64
                elif bad=="audit":c.fail_audit=True
                elif bad=="unlink":c.fail_unlink=True
                elif bad=="late-identity":
                    def drift(event):
                        c.audits.append(event);c.processes[19]=c.native
                    c.restart_store._append_audit=drift
                before=c.raw
                if bad=="mutex":
                    with c.with_keepalive():self.assertFalse(c.recover(row))
                else:self.assertFalse(c.recover(row,**({"consent":False} if bad=="no-consent" else
                                   {"audit_reason":" "} if bad=="bad-reason" else {})),bad)
                self.assertEqual(c.raw,before)

    def test_schema2_parser_denies_partial_wrong_schema_and_downgrade(self):
        c=Case()
        with c.mocks(),c.with_keepalive():
            row=c.begin()
            exact=c.persisted()
            self.assertEqual(exact,{"schema_version":2,"leases":[row]})
            for bad in ("v1","v2-float","v2-empty","two","foreign","partial","token","hash","extra"):
                altered=copy.deepcopy(exact)
                if bad=="v1":altered["schema_version"]=1
                elif bad=="v2-float":altered["schema_version"]=2.0
                elif bad=="v2-empty":altered["leases"]=[]
                elif bad=="two":altered["leases"].append(copy.deepcopy(row))
                elif bad=="foreign":altered["leases"][0]["owner"]="scheduler-job:2"
                elif bad=="partial":altered["leases"][0]["nomic_terminal_receipt"]={}
                elif bad=="token":altered["leases"][0]["nomic_launch_intent"]["parent_token_sha256"]="none"
                elif bad=="hash":altered["leases"][0]["nomic_launch_intent"]["model_sha256"]="8"*64
                elif bad=="extra":altered["leases"][0]["other"]=False
                c.raw=json.dumps(altered).encode()
                self.assertIsNone(c.persisted(),bad)
            c.raw=json.dumps(exact).replace('"schema_version": 2','"schema_version": 2, "schema_version": 2').encode()
            self.assertIsNone(c.persisted())
            c.raw=json.dumps(exact).encode()
            self.assertIsNone(c.store.acquire_capacity_lease(owner="scheduler-job:8",requested_bytes=10,
                total_bytes=5000,available_bytes=4000,expected_reservation_generation=PARENT))
            self.assertFalse(c.store.release_current_with_consent(consent=True,audit_reason="synthetic"))
            self.assertEqual(c.persisted(),exact)


    def test_ambiguous_capacity_schema_and_reserved_fields_fail_closed(self):
        for mode in ("version-shadow", "leases-shadow", "ordinary-top-duplicate",
                     "intent", "binding", "receipt"):
            c=Case()
            with c.mocks(),c.with_keepalive():
                row=c.begin()
                exact=c.persisted()
                plain={k:v for k,v in row.items() if not k.startswith("nomic_")}
                plain["owner"]="scheduler-job:2"
                if mode=="version-shadow":
                    c.raw=('{"schema_version":2,"leases":'+json.dumps(exact["leases"])
                           +',"schema_version":1,"leases":[]}').encode()
                elif mode=="leases-shadow":
                    c.raw=('{"schema_version":1,"leases":'+json.dumps(exact["leases"])
                           +',"leases":[]}').encode()
                elif mode=="ordinary-top-duplicate":
                    c.raw=('{"schema_version":1,"schema_version":1,"leases":'
                           +json.dumps([plain])+'}').encode()
                else:
                    key={"intent":"nomic_launch_intent","binding":"nomic_launch_binding",
                         "receipt":"nomic_terminal_receipt"}[mode]
                    mixed={**plain,key:{}}
                    payload={"schema_version":1,"leases":[mixed]}
                    c.raw=json.dumps(payload).encode()
                    before=c.raw
                    with c._locked():
                        self.assertFalse(c.store._write_capacity_leases(payload),mode)
                    self.assertEqual(c.raw,before)
                self.assertIsNone(c.persisted(),mode)
                self.assertTrue(c.store.has_capacity_lease(),mode)
                c.assert_generic_denied(row)
                self.assertEqual(c.writes,["replace"],mode)
                c.raw=json.dumps({"schema_version":1,"leases":[plain]}).encode()
                self.assertEqual(c.persisted(),{"schema_version":1,"leases":[plain]})
                # Preserve the old nested ordinary metadata decoding behavior;
                # only top-level ambiguity and dedicated nested duplicates deny.
                nested=json.dumps({"schema_version":1,"leases":[plain]}).replace(
                        '"owner": "scheduler-job:2"', '"owner": "scheduler-job:1", "owner": "scheduler-job:2"')
                c.raw=nested.encode()
                self.assertEqual(c.persisted(),{"schema_version":1,"leases":[plain]})
                c.raw=json.dumps(exact).encode()
                self.assertEqual(c.persisted(),exact)

    def test_post_bind_host_or_row_drift_leaves_schema2_fenced(self):
        for mode in ("host", "row"):
            c=Case()
            with c.mocks(),c.with_keepalive():
                row=c.begin()
                pending=copy.deepcopy(c.persisted())
                original_replace=c._replace
                original_read=c.store._read_capacity_leases_unlocked
                reads=0
                def drift_replace(*args, **kwargs):
                    original_replace(*args, **kwargs)
                    c.host="8"*64
                def drift_late_read():
                    nonlocal reads
                    if len(c.writes)==2:
                        reads+=1
                        if reads==2:
                            # Simulate the final row observation reverting to
                            # the exact protected pending intent after first
                            # successful post-write readback.
                            c.raw=json.dumps(pending).encode()
                    return original_read()
                if mode=="host":
                    with patch.object(m.os,"replace",drift_replace):
                        self.assertFalse(c.bind(row))
                else:
                    with patch.object(c.store,"_read_capacity_leases_unlocked",drift_late_read):
                        self.assertFalse(c.bind(row))
                    self.assertGreaterEqual(reads,2)
                persisted=c.persisted()
                self.assertEqual(persisted["schema_version"],2)
                self.assertEqual(persisted["leases"][0]["nomic_launch_intent"],
                                 pending["leases"][0]["nomic_launch_intent"])
                self.assertNotIn("nomic_terminal_receipt",persisted["leases"][0])
                self.assertIn((row["lease_id"],row["generation"]),c.store._nomic_witnesses)
                c.assert_generic_denied(row)
                self.assertEqual(c.writes,["replace","replace"])

    def test_expiry_never_reaps_dedicated_capacity(self):
        c=Case()
        with c.mocks():
            with c.with_keepalive():row=c.begin()
            c.parent["expires_at"]=c.now-1
            before=c.raw
            store=c.store
            self.assertEqual(store.scheduler_snapshot()[:2],(False,c.parent))
            # Exact production remove gate, not our no-effect sentinel.
            with c._locked():
                self.assertFalse(type(store)._remove_unlocked(store,PARENT))
            self.assertFalse(store.release_with_consent(PARENT,consent=True,audit_reason="synthetic"))
            self.assertIsNone(store.reserve("9"*64,owner="other",owner_vram_budget_bytes=10))
            self.assertEqual(c.raw,before)

    def test_windows_machine_fingerprint_is_hashed_and_unknown_fails(self):
        from types import SimpleNamespace
        import hashlib
        import sys
        import uuid
        raw="B0D00522-7381-43D1-9CE6-B485D9682CA0"
        class Key:
            def __enter__(self):return self
            def __exit__(self,*args):pass
        value=[raw,1]
        fake=SimpleNamespace(HKEY_LOCAL_MACHINE=1,KEY_READ=2,KEY_WOW64_64KEY=4,REG_SZ=1,
            OpenKey=lambda *a:Key(),QueryValueEx=lambda *a:tuple(value))
        with patch.dict(sys.modules,{"winreg":fake}),patch.object(e.os,"name","nt"):
            self.assertEqual(e.windows_host_identity(),hashlib.sha256(
                ("windows-machine-guid-v1:"+str(uuid.UUID(raw))).encode("ascii")).hexdigest())
            for invalid in ("",None,"bad","00000000-0000-0000-0000-000000000000"):
                value[:]=[invalid,1]
                self.assertIsNone(e.windows_host_identity())
            value[:]=[raw,2]
            self.assertIsNone(e.windows_host_identity())
        with patch.object(e.os,"name","posix"):
            self.assertIsNone(e.windows_host_identity())

    def test_ordinary_existing_generic_leases_same_schema_and_release(self):
        c=Case()
        with c.mocks():
            store=c.store
            # Ordinary parent active, no Nomic row. Generic behavior and
            # exact v1 bytes retained; no parent removal while active.
            row=store.acquire_capacity_lease(owner="scheduler-job:8",requested_bytes=10,
                total_bytes=5000,available_bytes=4000,expected_reservation_generation=PARENT)
            self.assertIsNotNone(row)
            self.assertEqual(c.persisted(store)["schema_version"],1)
            self.assertTrue(store.release_capacity_lease(row["lease_id"],row["owner"],row["generation"]))
            self.assertEqual(c.persisted(store),SCHEMA1)
        c=Case()
        with c.mocks():
            self.assertIsNone(c.store.acquire_capacity_lease(owner="nomic-runtime:17:"+LAUNCH,
                requested_bytes=10,total_bytes=5000,available_bytes=4000,expected_reservation_generation=PARENT))
            self.assertEqual(c.writes,[])

    def test_pending_launch_authorization_is_read_only_and_exact(self):
        for mode in ("valid", "five_seconds", "old", "future", "bool_bytes", "insufficient",
                     "gpu", "different_requested", "wrong_generation", "wrong_token",
                     "host", "owner_birth", "lost", "expired", "foreign_thread", "restart_store",
                     "changed_row", "malformed_ledger", "already_bound", "late_clock",
                     "late_lost", "late_host"):
            with self.subTest(mode=mode):
                c=Case()
                with c.mocks(),c.with_keepalive():
                    row=c.begin()
                    self.assertIsNotNone(row)
                    sample={"requested_bytes":1000,"total_bytes":5000,"available_bytes":4000,
                            "free_sample_timestamp":c.now,"capacity_gpu_identity":GPU,"protected_free_bytes":1000}
                    token,generation=TOKEN,PARENT
                    if mode=="five_seconds":sample["free_sample_timestamp"]-=5
                    if mode=="old":sample["free_sample_timestamp"]-=5.01
                    if mode=="future":sample["free_sample_timestamp"]+=1
                    if mode=="bool_bytes":sample["available_bytes"]=True
                    if mode=="insufficient":sample["available_bytes"]=1999
                    if mode=="gpu":sample["capacity_gpu_identity"]="9"*64
                    if mode=="different_requested":sample["requested_bytes"]=999
                    if mode=="wrong_generation":generation="8"*32
                    if mode=="wrong_token":token="9"*64
                    if mode=="host":c.host="9"*64
                    if mode=="owner_birth":c.processes[17]={**c.owner,"creation_identity":c.owner["creation_identity"]+1}
                    if mode=="lost":c.lost.set()
                    if mode=="expired":c.parent["expires_at"]=c.now
                    if mode=="changed_row":
                        new=copy.deepcopy(row)
                        new["generation"]="9"*32
                        new["nomic_launch_intent"]=e.build_launch_intent(c.parent,new,c.owner,ENGINE,LAUNCH,c.host)
                        self.assertTrue(e.validate_nomic_capacity_row(new))
                        c.raw=json.dumps({"schema_version":2,"leases":[new]}).encode()
                    if mode=="malformed_ledger":c.raw=b"not a ledger"
                    if mode=="already_bound":self.assertTrue(c.bind(row))
                    store=c.restart_store if mode=="restart_store" else c.store
                    before=c.raw; writes=list(c.writes); audits=list(c.audits)
                    def check():
                        return store.authorize_pending_nomic_launch(token,generation,row,**sample)
                    if mode=="foreign_thread":
                        result=[]
                        t=threading.Thread(target=lambda:result.append(check()))
                        t.start();t.join()
                        allowed=result[0]
                    elif mode.startswith("late_"):
                        original=e.windows_host_identity
                        count=[0]
                        def host():
                            value=original()
                            count[0]+=1
                            if count[0]==2:
                                if mode=="late_clock":c.now+=6
                                if mode=="late_lost":c.lost.set()
                                if mode=="late_host":c.host="9"*64
                            return value
                        with patch.object(e,"windows_host_identity",host):allowed=check()
                    else:allowed=check()
                    self.assertIs(allowed,mode in ("valid","five_seconds"))
                    self.assertEqual((c.raw,c.writes,c.audits),(before,writes,audits))


def assert_isolated_old_runtime_compatibility(old_store_class):
    """Portable comparator supplied with the exact archived source explicitly.

    Ordinary repository tests always exercise the installed current runtime.
    They never import a nonexistent old product module or silently skip a
    current-runtime assertion. The private portable proof loads the exact
    original source in isolation and calls this comparator separately.
    """
    check=unittest.TestCase()
    c=Case(old_store_class)
    with c.mocks(),c.with_keepalive():
        row=c.begin()
        exact=c.persisted()
        check.assertIsNone(c.persisted(c.old_store))
        check.assertIsNone(c.old_store.acquire_capacity_lease(owner="scheduler-job:8",requested_bytes=10,
            total_bytes=5000,available_bytes=4000,expected_reservation_generation=PARENT))
        check.assertFalse(c.old_store.release_current_with_consent(consent=True,audit_reason="synthetic"))
        check.assertEqual(c.persisted(),exact)
    c=Case(old_store_class)
    with c.mocks():
        with c.with_keepalive():row=c.begin()
        c.parent["expires_at"]=c.now-1
        before=c.raw
        store=c.old_store
        check.assertEqual(store.scheduler_snapshot()[:2],(False,c.parent))
        with c._locked():
            check.assertFalse(type(store)._remove_unlocked(store,PARENT))
        check.assertFalse(store.release_with_consent(PARENT,consent=True,audit_reason="synthetic"))
        check.assertIsNone(store.reserve("9"*64,owner="other",owner_vram_budget_bytes=10))
        check.assertEqual(c.raw,before)
    c=Case(old_store_class)
    with c.mocks():
        store=c.old_store
        row=store.acquire_capacity_lease(owner="scheduler-job:8",requested_bytes=10,
            total_bytes=5000,available_bytes=4000,expected_reservation_generation=PARENT)
        check.assertIsNotNone(row)
        check.assertEqual(c.persisted(store)["schema_version"],1)
        check.assertTrue(store.release_capacity_lease(row["lease_id"],row["owner"],row["generation"]))
        check.assertEqual(c.persisted(store),SCHEMA1)
