"""Synthetic coordinator acceptance; no real process, lock, state or network."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from local_ai_hub import current_state_preservation as v4
from local_ai_hub import current_state_preservation_operator as op
from local_ai_hub.install_identity import InstallIdentity, StateDirectoryLease
from test_current_state_preservation import (
    VirtualIO, STATE, INSTALL, PARENT, DEST, LINKS, BOUNDS, IDENTITY,
)

STAGE = INSTALL.parent / f".{INSTALL.name}.update-stage-owner"
JOURNAL = STAGE / "transaction.json"
CONFIG_PATHS = (INSTALL/"defaults.toml", INSTALL/"config.toml", INSTALL/"config.runtime.toml")
WRITERS = (op.WriterIdentity(10, "start-a", "mcp_stdio"),
           op.WriterIdentity(11, "start-b", "host_hook"))
MUTEX = INSTALL.with_name(f".{INSTALL.name}.hub-install")
MUTEX_FILE = MUTEX.with_name(MUTEX.name+".lock")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


class OperatorIO(VirtualIO):
    def __init__(self):
        super().__init__()
        self.insert(INSTALL.parent, "dir")
        self.insert(STAGE, "dir")
        self.insert(MUTEX_FILE, "file", b"\0")
        self.insert(JOURNAL, "file", json.dumps({
            "install": str(INSTALL), "status": "swapping"
        }).encode())
        for path, data in zip(CONFIG_PATHS, (b"defaults", b"config", b"overrides")):
            self.insert(path, "file", data)
        self.owner = None
        self.install_identity = IDENTITY
        self.config = op.ConfigBinding(STATE, *CONFIG_PATHS,
                          tuple(sha(self.data[path]) for path in CONFIG_PATHS), "b"*64)
        self.expected = op.OperatorExpectation(IDENTITY, STATE, None, JOURNAL,
                           sha(self.data[JOURNAL]), self.config, DEST, WRITERS)
        self.runtime = op.RuntimeObservation(IDENTITY, STATE, True, True, True, True, True,
                          (op.WriterObservation(WRITERS[0], "closed", True, True, True, False, True, False),
                           op.WriterObservation(WRITERS[1], "verified_non_writer", True, True, True, False, True, True)))
        self.events = []
        self.after_runtime = lambda: None
        self.after_config = lambda: None
        self.after_install_lock = lambda: None
        self.after_lease = lambda: None
        self.lease = StateDirectoryLease(STATE)
        self.active_install = False

    def _no_traversal(self, path):
        if path in (INSTALL.parent, MUTEX_FILE) or path.is_relative_to(INSTALL) or path.is_relative_to(STAGE):
            return
        return super()._no_traversal(path)

    def runtime_observation(self):
        value = self.runtime
        self.after_runtime()
        return value

    def config_observation(self):
        value = self.config
        self.after_config()
        return value

    @contextmanager
    def mutex(self, path, *, timeout):
        assert path == MUTEX and timeout == 2 and not self.active_install
        self.events.append("install_enter")
        self.active_install = True
        self.after_install_lock()
        try:
            yield
        finally:
            assert not self.lease.active
            self.active_install = False
            self.events.append("install_exit")

    @contextmanager
    def state_lease(self, path):
        assert self.active_install and path == STATE and not self.lease.active
        self.events.append("lease_enter")
        self.lease.state_dir = STATE
        self.lease._fd = 3
        self.after_lease()
        try:
            yield self.lease
        finally:
            self.lease._fd = None
            self.lease.state_dir = None
            self.events.append("lease_exit")

    def mkdir(self, path):
        assert self.active_install and self.lease.active
        return super().mkdir(path)

    def write(self, path, chunks, verify_private):
        assert self.active_install and self.lease.active
        return super().write(path, chunks, verify_private)


class TestOperator(unittest.TestCase):
    def setUp(self):
        self.io = OperatorIO()
        for module in (op, v4):
            q = patch.object(module, "read_install_identity", lambda path: self.io.install_identity)
            q.start(); self.addCleanup(q.stop)
            q = patch.object(module, "read_state_owner_identity", lambda path: self.io.owner)
            q.start(); self.addCleanup(q.stop)

    def run_copy(self, expected=None, **bounds):
        return op._run(self.io, expected or self.io.expected, self.io.runtime_observation,
                       self.io.config_observation, self.io.private, LINKS,
                       install_mutex=self.io.mutex, state_lease=self.io.state_lease,
                       **(BOUNDS | bounds))

    def assert_no_copy(self):
        self.assertFalse(self.io.events)
        self.assertFalse(self.io.actions)

    def test_exact_v4_current_copy_under_both_locks_no_journal_change(self):
        before = self.io.data[JOURNAL]
        receipt = self.run_copy()
        self.assertEqual(self.io.events, ["install_enter","lease_enter","lease_exit","install_exit"])
        self.assertEqual(self.io.data[JOURNAL], before)
        self.assertIsNone(self.io.owner)
        self.assertEqual(receipt["snapshot"], str(DEST))
        self.assertTrue(receipt["current_bytes_verified"])
        self.assertFalse(receipt["preupdate_snapshot"])
        self.assertFalse(receipt["restore_authorized"])
        manifest = v4._verify(self.io, DEST, receipt["manifest_sha256"],
                              max_entries=100,max_bytes=1024)
        self.assertEqual(manifest["pending_journal_sha256"], sha(before))
        self.assertEqual(manifest["ordinary_bytes"], receipt["ordinary_bytes"])
        self.assertEqual(set(manifest["junctions"]), set(LINKS))
        self.assertEqual(self.io.actions[-1], ("write", DEST / v4.MANIFEST))
        self.assertTrue(all(path.is_relative_to(DEST) for _,path in self.io.actions))
        self.assertEqual(json.loads(before)["status"], "swapping")

    def test_observation_alone_grants_no_copy_authority(self):
        self.io.lease.state_dir = STATE
        self.io.lease._fd = 3
        with patch.object(op, "_WindowsIO", lambda: self.io):
            receipt = op.observe_operator_evidence(self.io.lease, self.io.expected,
                     self.io.runtime_observation, self.io.config_observation, self.io.private)
        self.assertTrue(receipt.evidence_validated)
        self.assertFalse(receipt.copy_authorized)
        self.assert_no_copy()

    def test_writer_flags_roster_and_identity_fail_before_lock(self):
        for field in ("manager_disabled","supervisor_stopped","hub_stopped",
                      "roster_complete","writer_admissions_blocked"):
            for value in (False,None,1,"true"):
                with self.subTest(field=field,value=value):
                    self.io = OperatorIO()
                    self.io.runtime = replace(self.io.runtime, **{field:value})
                    with self.assertRaises(v4.PreservationError):
                        self.run_copy()
                    self.assert_no_copy()
        for field,value in (("owner_verified",False),("state_scope_verified",False),
                            ("state_handles_closed",False),("can_write_state",True),
                            ("respawn_prevented",False),("alive",True),
                            ("disposition","pending"),("owner_verified",1)):
            with self.subTest(field=field,value=value):
                self.io = OperatorIO()
                rows = self.io.runtime.writers
                self.io.runtime = replace(self.io.runtime,writers=(replace(rows[0],**{field:value}), rows[1]))
                with self.assertRaises(v4.PreservationError):
                    self.run_copy()
                self.assert_no_copy()
        for change in ("missing","extra","reused","duplicate","same_pid_different_start"):
            with self.subTest(change=change):
                self.io = OperatorIO()
                a,b = self.io.runtime.writers
                new = replace(a, identity=op.WriterIdentity(99,"new","mcp_stdio"))
                if change == "missing": rows = (a,)
                elif change == "extra": rows = (a,b,new)
                elif change == "reused": rows = (replace(a,identity=replace(a.identity,creation_identity="other")),b)
                elif change == "duplicate": rows = (a,a)
                else: rows = (a,replace(b,identity=replace(b.identity,pid=a.identity.pid)))
                self.io.runtime = replace(self.io.runtime,writers=rows)
                with self.assertRaises(v4.PreservationError):
                    self.run_copy()
                self.assert_no_copy()

    def test_exact_journal_and_stage_roster(self):
        for raw in (b'{}', b'{"install":"other","status":"swapping"}',
                    json.dumps({"install":str(INSTALL),"status":"rolled_back"}).encode(),
                    ('{"install":'+json.dumps(str(INSTALL))+',"status":"swapping","status":"swapping"}').encode(),
                    json.dumps({"install":str(INSTALL),"status":"swapping","extra":True}).encode()):
            with self.subTest(raw=raw):
                self.io = OperatorIO()
                self.io.change_file(JOURNAL,raw)
                expected = replace(self.io.expected,journal_sha256=sha(raw))
                with self.assertRaises(v4.PreservationError):
                    self.run_copy(expected)
                self.assert_no_copy()
        for extra in (INSTALL.parent/f".{INSTALL.name}.update-stage-other",
                      INSTALL.parent/f".{INSTALL.name}.auto-update-recovery"):
            with self.subTest(extra=extra):
                self.io = OperatorIO()
                self.io.insert(extra,"dir")
                with self.assertRaises(v4.PreservationError):
                    self.run_copy()
                self.assert_no_copy()

    def test_config_path_and_hash_and_owner_fail_before_copy(self):
        for change in ("bytes","semantic","state","foreign_owner","required_owner_missing",
                       "wrong_install","wrong_runtime_path","expected_empty_override"):
            with self.subTest(change=change):
                self.io = OperatorIO()
                expected = self.io.expected
                if change == "bytes":
                    self.io.change_file(CONFIG_PATHS[1],b"changed")
                elif change == "semantic":
                    self.io.config = replace(self.io.config,semantic_revision="c"*64)
                elif change == "state":
                    self.io.config = replace(self.io.config,state=INSTALL)
                elif change == "foreign_owner":
                    self.io.owner = InstallIdentity("foreign",INSTALL)
                elif change == "required_owner_missing":
                    expected = replace(expected,expected_owner=IDENTITY)
                elif change == "wrong_install":
                    self.io.install_identity = InstallIdentity("foreign",INSTALL)
                elif change == "wrong_runtime_path":
                    self.io.config = replace(self.io.config,runtime=INSTALL/"other.toml")
                    expected = replace(expected,config=self.io.config)
                else:
                    self.io.config = replace(self.io.config,layer_sha256=(*self.io.config.layer_sha256[:2],None))
                    expected = replace(expected,config=self.io.config)
                with self.assertRaises(v4.PreservationError):
                    self.run_copy(expected)
                self.assert_no_copy()

    def test_explicit_missing_override_and_matching_owner(self):
        del self.io.nodes[CONFIG_PATHS[2]]
        del self.io.data[CONFIG_PATHS[2]]
        self.io.config = replace(self.io.config,layer_sha256=(*self.io.config.layer_sha256[:2],None))
        self.io.owner = IDENTITY
        expected = replace(self.io.expected,expected_owner=IDENTITY,config=self.io.config)
        self.assertTrue(self.run_copy(expected)["current_bytes_verified"])
        self.assertEqual(self.io.owner, IDENTITY)

    def test_bad_destination_and_privacy_preflight(self):
        for change in ("same_volume","exists","parent_privacy","overlap"):
            with self.subTest(change=change):
                self.io=OperatorIO()
                expected=self.io.expected
                if change=="same_volume":
                    self.io.nodes[PARENT]=replace(self.io.nodes[PARENT],dev=1)
                elif change=="exists":
                    self.io.insert(DEST,"dir")
                elif change=="parent_privacy":
                    self.io.privacy_bad.add(PARENT)
                else:
                    expected=replace(expected,destination=STATE/"backup")
                with self.assertRaises(v4.PreservationError):
                    self.run_copy(expected)
                self.assert_no_copy()

    def test_destination_must_not_overlap_selected_stage_on_other_volume(self):
        for destination in (STAGE/"child-copy", STAGE, STAGE.parent):
            with self.subTest(destination=destination):
                self.io=OperatorIO()
                # Installation/stage and state may be on distinct volumes.
                # A child within the selected stage then passes a mere
                # destination-vs-state volume test, but must never be used.
                for path in (INSTALL.parent, INSTALL, STAGE, JOURNAL, MUTEX_FILE):
                    self.io.nodes[path]=replace(self.io.nodes[path],dev=2)
                self.assertNotEqual(self.io.nodes[STATE].dev,self.io.nodes[STAGE].dev)
                expected=replace(self.io.expected,destination=destination)
                with self.assertRaises(v4.PreservationError) as error:
                    self.run_copy(expected)
                self.assertIn("destination overlaps",str(error.exception))
                self.assert_no_copy()

    def test_absent_reserved_installer_siblings_and_descendants_refused(self):
        names = (f".{INSTALL.name}.update-stage-", f".{INSTALL.name}.update-stage-unused",
                 f".{INSTALL.name}.auto-update-recovery")
        for name in (*names, *(name.upper() for name in names)):
            for child in ("", "child-copy"):
                with self.subTest(name=name,child=child):
                    self.io=OperatorIO()
                    destination=INSTALL.parent/name
                    if child:
                        destination=destination/child
                    # Reserved directory is absent; the rejection must occur
                    # before reading/creating its parent or acquiring locks.
                    expected=replace(self.io.expected,destination=destination)
                    with self.assertRaises(v4.PreservationError) as error:
                        self.run_copy(expected)
                    self.assertIn("reserved installer recovery namespace",str(error.exception))
                    self.assert_no_copy()

    def test_lock_files_must_already_be_nonempty_ordinary_and_stable(self):
        for path in (MUTEX_FILE, STATE/v4.STATE_GUARD_NAME):
            for change in ("missing","empty","linked"):
                with self.subTest(path=path,change=change):
                    self.io=OperatorIO()
                    if change=="missing": del self.io.nodes[path]
                    elif change=="empty": self.io.change_file(path,b"")
                    else: self.io.nodes[path]=replace(self.io.nodes[path],attrs=v4.REPARSE,tag=v4.TAG_MOUNT_POINT)
                    with self.assertRaises(v4.PreservationError):
                        self.run_copy()
                    self.assert_no_copy()
        self.io=OperatorIO()
        self.io.after_install_lock=lambda:self.io.nodes.update({MUTEX_FILE:replace(self.io.nodes[MUTEX_FILE],ino=999)})
        with self.assertRaises(v4.PreservationError):
            self.run_copy()
        self.assertEqual(self.io.events,["install_enter","install_exit"])
        self.assertFalse(self.io.actions)

    def test_same_bytes_journal_or_stage_identity_replacement_refused(self):
        for path in (JOURNAL,STAGE):
            with self.subTest(path=path):
                self.io=OperatorIO()
                self.io.after_lease=lambda:self.io.nodes.update({path:replace(self.io.nodes[path],ino=999)})
                with self.assertRaises(v4.PreservationError):
                    self.run_copy()
                self.assertEqual(self.io.events,["install_enter","lease_enter","lease_exit","install_exit"])
                self.assertFalse(self.io.actions)
                self.io=OperatorIO()
                def hook(written):
                    if written==DEST/v4.MANIFEST:
                        self.io.nodes[path]=replace(self.io.nodes[path],ino=999)
                self.io.after_write=hook
                with self.assertRaises(v4.PreservationError):
                    self.run_copy()
                self.assertIn(DEST/v4.MANIFEST,self.io.nodes)

    def test_drift_at_install_or_lease_boundary_no_copy(self):
        self.io.after_install_lock=lambda: self.io.change_file(JOURNAL,b"drift")
        with self.assertRaises(v4.PreservationError):
            self.run_copy()
        self.assertEqual(self.io.events,["install_enter","install_exit"])
        self.assertFalse(self.io.actions)
        self.io=OperatorIO()
        self.io.after_lease=lambda:setattr(self.io,"runtime",replace(self.io.runtime,roster_complete=False))
        with self.assertRaises(v4.PreservationError):
            self.run_copy()
        self.assertEqual(self.io.events,["install_enter","lease_enter","lease_exit","install_exit"])
        self.assertFalse(self.io.actions)

    def test_drift_during_last_runtime_callback_no_copy(self):
        self.io.after_runtime=lambda:self.io.change_file(JOURNAL,b"drift")
        with self.assertRaises(v4.PreservationError):
            self.run_copy()
        self.assert_no_copy()

    def test_drift_after_manifest_no_receipt_and_no_cleanup(self):
        for change in ("writer","journal","owner","privacy"):
            with self.subTest(change=change):
                self.io=OperatorIO()
                def hook(path):
                    if path != DEST / v4.MANIFEST:
                        return
                    if change=="writer":
                        self.io.runtime=replace(self.io.runtime,writer_admissions_blocked=False)
                    elif change=="journal":
                        self.io.change_file(JOURNAL,b"drift")
                    elif change=="owner":
                        self.io.owner=IDENTITY
                    else:
                        self.io.privacy_bad.add(DEST/v4.PAYLOAD/"rag.sqlite3")
                self.io.after_write=hook
                with self.assertRaises(v4.PreservationError):
                    self.run_copy()
                self.assertIn(DEST/v4.MANIFEST,self.io.nodes)
                self.assertEqual(self.io.events,["install_enter","lease_enter","lease_exit","install_exit"])
                self.assertEqual(self.io.actions[-1],("write",DEST/v4.MANIFEST))

if __name__ == "__main__":
    unittest.main()
