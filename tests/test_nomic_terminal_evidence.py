"""Synthetic terminal receipt/recovery guards; no real store, process or Job."""
import copy
from contextlib import contextmanager, ExitStack
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

from local_ai_hub import nomic_terminal_evidence as m


class Process:
    def __init__(self):
        self.pid=19
        self.code=None
        self._local_ai_job_handle=object()
    def poll(self):
        return self.code


def identity(pid, birth):
    return {"pid":pid,"creation_identity":birth,"creation_identity_type":"windows_creation_filetime_100ns",
            "executable":"c:\\synthetic\\" + ("python.exe" if pid==17 else "llama-server.exe")}


class Case:
    def __init__(self):
        self.now=time.time()
        base=116444736000000000+int(self.now*10_000_000)
        self.owner=identity(17,base-100000000)
        self.native=identity(19,base+10000000)
        self.host="7"*64
        self.parent={"owner":"embedding:17:7","generation":"1"*32,"token_digest":"2"*64,
                     "state":"active","expires_at":time.time()+30,"owner_vram_budget_bytes":2048}
        self.cap={"owner":"nomic-runtime:17:"+"3"*32,"lease_id":"4"*32,"generation":"5"*32,
                  "reservation_generation":"1"*32,"capacity_gpu_identity":"6"*64,
                  "requested_bytes":1024,"created_at":self.now}
        self.proc=Process()
        self.processes={17:self.owner,19:self.native}
        self.alive={17:True,19:True}
        self.job_member=True
        self.job_empty=True
        self.observe_count=0
        self.lock=False
        self.operation=False
        self.contended=""
        self.rows=[self.cap]
        self.read_count=0
        self.drift=False
    def _identity(self,pid):
        return copy.deepcopy(self.processes.get(pid))
    def empty(self,handle,timeout_ms):
        self.observe_count+=1
        assert handle is self.proc._local_ai_job_handle and timeout_ms==0
        return self.job_empty
    @contextmanager
    def mocks(self):
        with ExitStack() as stack:
            for obj,k,val in ((m.os,"getpid",lambda:17),(m.os,"name","nt"),(m.subprocess,"Popen",Process),
                (m,"windows_host_identity",lambda:self.host),
                (m,"process_identity",self._identity),(m,"process_is_alive",lambda pid:self.alive.get(pid)),
                (m,"windows_job_contains_process",lambda j,p,i:
                    self.job_member and j is self.proc._local_ai_job_handle and p==19 and i==self.native),
                (m,"wait_job_object_empty",self.empty)):
                stack.enter_context(patch.object(obj,k,val))
            yield
    def witness(self):
        self.cap["nomic_launch_intent"]=m.build_launch_intent(self.parent,self.cap,self.owner,self.native["executable"],"3"*32,self.host)
        return m.NomicTerminalWitness(self.proc,parent=self.parent,capacity=self.cap,
                gpu="6"*64,launch_id="3"*32,engine=self.native["executable"])
    @contextmanager
    def _locked(self):
        if self.contended=="store":raise OSError("busy")
        self.lock=True
        try:yield
        finally:self.lock=False
    @contextmanager
    def _operation_guard(self):
        assert self.lock
        if self.contended=="operation":raise OSError("busy")
        self.operation=True
        try:yield
        finally:self.operation=False
    def _read_unlocked(self):
        assert self.lock and self.operation
        self.read_count+=1
        p=copy.deepcopy(self.parent)
        if self.drift and self.read_count>1:p["generation"]="9"*32
        return p
    def _read_capacity_leases_unlocked(self):
        assert self.lock and self.operation
        return {"schema_version":2,"leases":copy.deepcopy(self.rows)}
    def recover(self):
        return m.inspect_terminal_recovery_evidence(self,"4"*32,"5"*32)
    def complete(self):
        w=self.witness()
        self.proc.code=0
        self.cap["nomic_launch_binding"]=w.launch_binding()
        self.cap["nomic_terminal_receipt"]=w.terminal_receipt()
        assert self.cap["nomic_terminal_receipt"] is not None
        self.processes={17:None,19:None}
        self.alive={17:False,19:False}
        return w


class TerminalTests(unittest.TestCase):
    def test_exact_live_binding_and_terminal_positive(self):
        for code in (0,-1,3221225477):
            c=Case()
            with c.mocks():
                w=c.witness()
                self.assertIsNone(w.terminal_receipt())
                self.assertEqual(c.observe_count,0)
                c.proc.code=code
                evidence=w.terminal_receipt()
                self.assertEqual(evidence["root_exit_code"],code)
                self.assertEqual(evidence["job_active_processes"],0)
                self.assertEqual(evidence["binding_sha256"],m._digest(w.launch_binding()))
                self.assertEqual(c.observe_count,1)
    def test_launch_binding_mismatch_denials(self):
        for bad in ("foreign-parent","gen","token","cap-owner","cap-gen","gpu","id","bytes",
                    "owner-lost","native-reuse","membership","job","root-exited","expired"):
            c=Case()
            with c.mocks():
                if bad=="foreign-parent":c.parent["owner"]="embedding:18:7"
                elif bad=="gen":c.cap["reservation_generation"]="9"*32
                elif bad=="token":c.parent["token_digest"]="bad"
                elif bad=="cap-owner":c.cap["owner"]="scheduler-job:2"
                elif bad=="cap-gen":c.cap["generation"]=True
                elif bad=="gpu":c.cap["capacity_gpu_identity"]="9"*64
                elif bad=="id":c.cap["lease_id"]="bad"
                elif bad=="bytes":c.cap["requested_bytes"]=True
                elif bad=="owner-lost":c.processes[17]=None
                elif bad=="native-reuse":c.processes[19]=identity(19,201)
                elif bad=="membership":c.job_member=False
                elif bad=="job":c.proc._local_ai_job_handle=None
                elif bad=="root-exited":c.proc.code=0
                elif bad=="expired":c.parent["expires_at"]=0
                with self.assertRaises((ValueError,TypeError)):
                    c.witness()
    def test_drain_timeout_and_owner_handle_drift(self):
        for bad in ("timeout","untyped","job-lost","job-reused","owner-reused","owner-unknown","code-bool","code-huge","after-query"):
            c=Case()
            with c.mocks():
                w=c.witness();c.proc.code=0
                if bad=="timeout":c.job_empty=False
                elif bad=="untyped":c.job_empty=1
                elif bad=="job-lost":c.proc._local_ai_job_handle=None
                elif bad=="job-reused":c.proc._local_ai_job_handle=object()
                elif bad=="owner-reused":c.processes[17]=identity(17,101)
                elif bad=="owner-unknown":c.processes[17]=None
                elif bad=="code-bool":c.proc.code=False
                elif bad=="code-huge":c.proc.code=2**80
                def drift(handle,timeout_ms):
                    c.proc._local_ai_job_handle=object()
                    return True
                if bad=="after-query":
                    with patch.object(m,"wait_job_object_empty",drift):
                        self.assertIsNone(w.terminal_receipt(),bad)
                else:self.assertIsNone(w.terminal_receipt(),bad)
    def test_recovery_requires_positive_durable_evidence(self):
        for mode in ("dead","owner-reused","native-reused","both-reused"):
            c=Case()
            with c.mocks():
                c.complete()
                if mode in ("owner-reused","both-reused"):c.processes[17]=identity(17,101);c.alive[17]=True
                if mode in ("native-reused","both-reused"):c.processes[19]=identity(19,201);c.alive[19]=True
                before=copy.deepcopy(c.rows)
                self.assertTrue(c.recover(),mode)
                self.assertEqual(c.rows,before)
                self.assertFalse(c.lock or c.operation)
    def test_recovery_requires_same_windows_host(self):
        for bad in ("foreign-host","unknown-host","cross-os"):
            c=Case()
            with c.mocks():
                c.complete()
                if bad=="foreign-host":c.host="8"*64
                if bad=="unknown-host":c.host=None
                if bad=="cross-os":
                    with patch.object(m.os,"name","posix"):
                        self.assertFalse(c.recover())
                else:self.assertFalse(c.recover())

    def test_recovery_fail_closed_on_lost_or_foreign_evidence(self):
        for bad in ("missing-launch","missing-terminal","wrong-schema","extra","bool-active","float-active","code-bool",
                    "parent-owner","parent-gen","parent-token","parent-state","cap-gen","cap-parent","gpu",
                    "cap-id","cap-duplicate","binding-owner","binding-native","owner-live","native-live",
                    "owner-unknown","native-unknown","owner-reused-untyped","store-lock","operation-lock","late-parent"):
            c=Case()
            with c.mocks():
                c.complete()
                receipt=c.cap["nomic_terminal_receipt"]
                binding=c.cap["nomic_launch_binding"]
                if bad=="missing-launch":c.cap.pop("nomic_launch_binding")
                elif bad=="missing-terminal":c.cap.pop("nomic_terminal_receipt")
                elif bad=="wrong-schema":receipt["schema"]="old"
                elif bad=="extra":receipt["unknown"]=True
                elif bad=="bool-active":receipt["job_active_processes"]=False
                elif bad=="float-active":receipt["job_active_processes"]=0.0
                elif bad=="code-bool":receipt["root_exit_code"]=True
                elif bad=="parent-owner":c.parent["owner"]="embedding:18:7"
                elif bad=="parent-gen":c.parent["generation"]="9"*32
                elif bad=="parent-token":c.parent["token_digest"]="9"*64
                elif bad=="parent-state":c.parent["state"]="releasing"
                elif bad=="cap-gen":c.cap["generation"]="9"*32
                elif bad=="cap-parent":c.cap["reservation_generation"]="9"*32
                elif bad=="gpu":c.cap["capacity_gpu_identity"]="9"*64
                elif bad=="cap-id":c.cap["lease_id"]="9"*32
                elif bad=="cap-duplicate":c.rows.append(copy.deepcopy(c.cap))
                elif bad=="binding-owner":binding["owner_identity"]["creation_identity"]+=1
                elif bad=="binding-native":binding["native_identity"]["creation_identity"]+=1
                elif bad=="owner-live":c.processes[17]=c.owner
                elif bad=="native-live":c.processes[19]=c.native
                elif bad=="owner-unknown":c.alive[17]=None
                elif bad=="native-unknown":c.alive[19]=None
                elif bad=="owner-reused-untyped":c.processes[17]={**identity(17,101),"creation_identity_type":"other"}
                elif bad=="store-lock":c.contended="store"
                elif bad=="operation-lock":c.contended="operation"
                elif bad=="late-parent":c.drift=True
                self.assertFalse(c.recover(),bad)
                self.assertFalse(c.lock or c.operation)
