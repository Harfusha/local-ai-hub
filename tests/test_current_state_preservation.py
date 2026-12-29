"""Synthetic current-state preservation tests. No real files, links or processes."""
from __future__ import annotations
from dataclasses import replace
import hashlib
import ctypes
from types import SimpleNamespace
import json
import os
from pathlib import Path, PureWindowsPath
import stat
import struct
import unittest
from unittest.mock import patch

from local_ai_hub import current_state_preservation as p
from local_ai_hub.install_identity import InstallIdentity, StateDirectoryLease

# A Windows rooted path without a drive is not absolute. Use fake, never
# accessed, drive-qualified paths there; use POSIX absolute paths elsewhere.
SOURCE_VOLUME = Path("C:/volume-c") if os.name == "nt" else Path("/volume-c")
DEST_VOLUME = Path("D:/volume-d") if os.name == "nt" else Path("/volume-d")
STATE = SOURCE_VOLUME / "state"
INSTALL = SOURCE_VOLUME / "install"
PARENT = DEST_VOLUME / "backup"
DEST = PARENT / "new"
EXP = "experiments/embedding-retrieval/e5"
LINKS = {"models": r"C:\AI\trained\preprocessing", EXP: r"C:\AI\trained\e5"}
IDENTITY = InstallIdentity("install-example", INSTALL)
OBS = p.StopObservation(IDENTITY, STATE, "a" * 64, DEST, True, True, True, True, True)
BOUNDS = dict(max_entries=100, max_bytes=1024, reserve_bytes=4096)


def raw_descriptor(target: str, print_name: str | None = None) -> bytes:
    sub = ("\\??\\" + target).encode("utf-16-le")
    pr = (target if print_name is None else print_name).encode("utf-16-le")
    names = sub + b"\0\0" + pr + b"\0\0"
    return struct.pack("<I6H", p.TAG_MOUNT_POINT, len(names)+8, 0,
                       0, len(sub), len(sub)+2, len(pr)) + names


class VirtualIO:
    def __init__(self):
        self.nodes = {}
        self.data = {}
        self.raw = {}
        self.reads = []
        self.actions = []
        self.capacity = p.MAX_MANIFEST + 100000
        self.fail_on = None
        self.after_write = lambda path: None
        self.stream_bad = set()
        self.privacy_bad = set()
        self.privacy_checks = []
        self.stopped = OBS
        self.links = dict(LINKS)
        self.insert(STATE, "dir")
        self.insert(INSTALL, "dir")
        self.insert(PARENT, "dir")
        for d in ("experiments", "experiments/embedding-retrieval", "empty"):
            self.insert(STATE / d, "dir")
        for name, value in (("rag.sqlite3", b"private synthetic db"), ("rag.sqlite3-wal", b"wal"),
                            ("rag.sqlite3-shm", b"shm"), ("empty.txt", b""),
                            (p.STATE_GUARD_NAME, b"\0")):
            self.insert(STATE / name, "file", value)
        for name, target in self.links.items():
            self.insert(STATE / name, "junction", raw_descriptor(target))

    def insert(self, path, kind, value=b""):
        dev = 2 if path.is_relative_to(PARENT) else 1
        mode = stat.S_IFDIR | 0o700 if kind != "file" else stat.S_IFREG | 0o600
        self.nodes[path] = p.Node(dev, len(self.nodes)+100, mode, len(value),
                                  100, 100, 1, p.REPARSE if kind == "junction" else 0,
                                  p.TAG_MOUNT_POINT if kind == "junction" else 0)
        if kind == "file":
            self.data[path] = value
        elif kind == "junction":
            self.raw[path] = value

    def _no_traversal(self, path):
        assert not any(path != node and path.is_relative_to(node) for node in self.raw)
        assert path.is_relative_to(STATE) or path.is_relative_to(PARENT) or path == INSTALL

    def node(self, path):
        self._no_traversal(path)
        if path not in self.nodes:
            raise FileNotFoundError(path)
        return self.nodes[path]

    def names(self, path):
        self._no_traversal(path)
        assert self.node(path).kind == "dir"
        return [v.name for v in self.nodes if v != path and v.parent == path]

    def ordinary_streams(self, path, node):
        assert self.node(path) == node and node.kind != "junction"
        if path in self.stream_bad:
            raise p.PreservationError("named stream")

    def chunks(self, path, node):
        assert self.node(path) == node and node.kind == "file"
        self.reads.append(path)
        value = self.data[path]
        for offset in range(0, len(value), 3):
            yield value[offset:offset+3]

    def junction(self, path, node):
        assert self.node(path) == node and node.kind == "junction"
        self.reads.append(path)
        return self.raw[path]

    def mkdir(self, path):
        assert path.is_relative_to(DEST)
        if path in self.nodes:
            raise FileExistsError(path)
        self.insert(path, "dir")
        self.actions.append(("mkdir", path))

    def private(self, path):
        self.privacy_checks.append((path, self.data.get(path)))
        return path in self.nodes and path not in self.privacy_bad

    def write(self, path, chunks, verify_private):
        assert path.is_relative_to(DEST)
        if path in self.nodes:
            raise FileExistsError(path)
        self.actions.append(("write", path))
        self.insert(path, "file")
        if verify_private(path) is not True:
            raise p.PreservationError("new empty file privacy unverified")
        if path == self.fail_on:
            self.change_file(path, b"partial")
            raise OSError("incomplete")
        self.change_file(path, b"".join(chunks))
        self.after_write(path)

    def free(self, path):
        assert path == PARENT
        return self.capacity

    def change_file(self, path, value, *, preserve_stat=False):
        self.data[path] = value
        if not preserve_stat:
            self.nodes[path] = replace(self.nodes[path], size=len(value), mtime_ns=101)

    def changed_manifest(self, change):
        path = DEST / p.MANIFEST
        manifest = json.loads(self.data[path])
        change(manifest)
        raw = p._canonical(manifest)
        self.change_file(path, raw)
        return hashlib.sha256(raw).hexdigest()


class TestPreservation(unittest.TestCase):
    def setUp(self):
        self.io = VirtualIO()
        # Real lease validation method, virtual held-lock fields; no OS lock.
        self.lease = StateDirectoryLease(STATE)
        self.lease._fd = 3
        self.lease.state_dir = STATE
        self.owner = None
        self.patch1 = patch.object(p, "read_install_identity", lambda path: IDENTITY)
        self.patch2 = patch.object(p, "read_state_owner_identity", lambda path: self.owner)
        self.patch1.start()
        self.patch2.start()
        self.addCleanup(self.patch1.stop)
        self.addCleanup(self.patch2.stop)

    def run_copy(self, expected=OBS, **bounds):
        return p._preserve(self.io, self.lease, expected, lambda: self.io.stopped, DEST,
                           self.io.links, verify_private=self.io.private, **(BOUNDS | bounds))

    def verify(self, receipt):
        return p._verify(self.io, DEST, receipt["manifest_sha256"],
                         max_entries=100, max_bytes=1024)

    def no_manifest(self):
        self.assertNotIn(DEST / p.MANIFEST, self.io.nodes)

    def test_exact_current_snapshot_and_independent_digest(self):
        receipt = self.run_copy()
        manifest = self.verify(receipt)
        self.assertTrue(receipt["current_bytes_verified"])
        self.assertFalse(receipt["preupdate_snapshot"])
        self.assertFalse(receipt["restore_authorized"])
        self.assertEqual(receipt["ordinary_files"], 4)
        self.assertEqual(receipt["opaque_junctions"], 2)
        self.assertTrue(manifest["not_preupdate"])
        self.assertIsNone(manifest["state_owner"])
        self.assertEqual(manifest["pending_journal_sha256"], OBS.pending_journal_sha256)
        self.assertEqual(set(manifest["junctions"]), set(LINKS))
        self.assertEqual(manifest["excluded"], [p.STATE_GUARD_NAME])
        self.assertIn("empty", manifest["directories"])
        self.assertEqual(self.io.actions[-1], ("write", DEST / p.MANIFEST))
        raw_manifest = self.io.data[DEST / p.MANIFEST]
        self.assertNotIn(b"private synthetic db", raw_manifest)
        for rel in LINKS:
            self.assertNotIn(DEST / p.PAYLOAD / rel, self.io.nodes)
            self.assertEqual(manifest["junctions"][rel],
                             p._junction_descriptor(self.io.raw[STATE / rel], LINKS[rel]))
        for rel in manifest["files"]:
            src = STATE / rel
            dst = DEST / p.PAYLOAD / rel
            self.assertEqual(self.io.data[src], self.io.data[dst])
            self.assertEqual(self.io.reads.count(src), 2)
            self.assertGreaterEqual(self.io.reads.count(dst), 2)
        self.assertNotIn(STATE / p.STATE_GUARD_NAME, self.io.reads)

    def test_valid_existing_same_owner(self):
        self.owner = IDENTITY
        self.assertEqual(self.verify(self.run_copy())["state_owner"], IDENTITY.install_id)

    def test_stopped_evidence_literal_and_scope(self):
        for field in ("manager_disabled", "supervisor_stopped", "hub_stopped", "all_state_writers_stopped", "destination_parent_private"):
            for value in (False, None, 1, "true"):
                with self.subTest(field=field, value=value):
                    self.io.stopped = replace(OBS, **{field:value})
                    with self.assertRaises(p.PreservationError):
                        self.run_copy(self.io.stopped)
                    self.assertFalse(self.io.actions)
        self.io.stopped = replace(OBS, pending_journal_sha256="b"*64)
        with self.assertRaises(p.PreservationError):
            self.run_copy()
        self.assertFalse(self.io.actions)
        self.io.stopped = replace(OBS, destination=PARENT/"different")
        with self.assertRaises(p.PreservationError):
            self.run_copy(self.io.stopped)
        self.assertFalse(self.io.actions)

    def test_wrong_owner_and_lease(self):
        self.owner = InstallIdentity("foreign", INSTALL)
        with self.assertRaises(p.PreservationError):
            self.run_copy()
        self.assertFalse(self.io.actions)
        self.owner = None
        self.lease.state_dir = Path("/wrong")
        with self.assertRaises(p.PreservationError):
            self.run_copy()
        self.lease.state_dir = STATE
        self.lease._fd = None
        with self.assertRaises(RuntimeError):
            self.run_copy()
        self.assertFalse(self.io.actions)

    def test_invalid_unsupported_nodes_streams_and_missing_links_refused(self):
        for kind in ("missing", "extra", "wrongtag", "target", "symlink", "ads", "hardlink"):
            with self.subTest(kind=kind):
                self.io = VirtualIO()
                node = STATE / "models"
                if kind == "missing":
                    del self.io.nodes[node]
                    del self.io.raw[node]
                elif kind == "extra":
                    self.io.insert(STATE / "foreign", "junction", raw_descriptor(LINKS["models"]))
                elif kind == "wrongtag":
                    self.io.nodes[node] = replace(self.io.nodes[node], tag=0xA000000C)
                elif kind == "target":
                    self.io.raw[node] = raw_descriptor(r"C:\Other\foreign")
                elif kind == "symlink":
                    self.io.nodes[node] = replace(self.io.nodes[node], tag=0, mode=stat.S_IFLNK)
                elif kind == "ads":
                    self.io.stream_bad.add(STATE / "rag.sqlite3")
                else:
                    file = STATE / "rag.sqlite3"
                    self.io.nodes[file] = replace(self.io.nodes[file], links=2)
                with self.assertRaises(p.PreservationError):
                    self.run_copy()
                self.assertFalse(self.io.actions)

    def test_descriptor_bounds_and_utf16_and_exact_target(self):
        good = raw_descriptor(LINKS["models"], "opaque alternate display name")
        proof = p._junction_descriptor(good, LINKS["models"])
        self.assertEqual(proof["sha256"], hashlib.sha256(good).hexdigest())
        variants = [b"", good[:-1], good+b"x", b"\0"*len(good)]
        for offset, replacement in ((4,b"\0\0"), (6,b"\1\0"), (8,b"\1\0"),
                                    (10,b"\xff\xff"), (12,b"\xff\xff"), (14,b"\xff\xff"),
                                    (16,b"\0\xd8")):
            variants.append(good[:offset]+replacement+good[offset+len(replacement):])
        for raw in variants:
            with self.subTest(raw=raw):
                with self.assertRaises(p.PreservationError):
                    p._junction_descriptor(raw, LINKS["models"])
        with self.assertRaises(p.PreservationError):
            p._junction_descriptor(good, LINKS[EXP])

    def test_capacity_bounds_separate_volume_and_existing_destination(self):
        for params in ({"max_entries":4}, {"max_bytes":1}, {"reserve_bytes":-1}, {"max_bytes":True}):
            with self.subTest(params=params):
                with self.assertRaises(p.PreservationError):
                    self.run_copy(**params)
                self.assertFalse(self.io.actions)
        self.io.capacity = p.MAX_MANIFEST
        with self.assertRaises(p.PreservationError):
            self.run_copy()
        self.io.capacity = p.MAX_MANIFEST+100000
        self.io.nodes[PARENT] = replace(self.io.nodes[PARENT], dev=1)
        with self.assertRaises(p.PreservationError):
            self.run_copy()
        self.assertFalse(self.io.actions)
        self.io.nodes[PARENT] = replace(self.io.nodes[PARENT], dev=2)
        self.io.insert(DEST, "dir")
        with self.assertRaises(FileExistsError):
            self.run_copy()
        self.assertFalse(self.io.actions)

    def test_destination_root_conflicts_refused_before_any_copy(self):
        for destination in (STATE, STATE / "inside", INSTALL, INSTALL / "inside",
                            SOURCE_VOLUME, PureWindowsPath(LINKS["models"]),
                            PureWindowsPath(LINKS[EXP]) / "inside",
                            PureWindowsPath(LINKS["models"]).parent):
            with self.subTest(destination=destination):
                expected = replace(OBS, destination=destination)
                self.io.stopped = expected
                with self.assertRaises(p.PreservationError):
                    p._preserve(self.io, self.lease, expected, lambda: self.io.stopped,
                                destination, self.io.links, verify_private=self.io.private, **BOUNDS)
                self.assertFalse(self.io.actions)
        with self.assertRaises(p.PreservationError):
            p._target_paths(PureWindowsPath("C:/AI/trained"), LINKS)

    def test_private_destination_observation_drift_refused(self):
        first_file = DEST / p.PAYLOAD / "empty.txt"
        def hook(path):
            if path == first_file:
                self.io.stopped = replace(OBS, destination_parent_private=False)
        self.io.after_write = hook
        with self.assertRaises(p.PreservationError):
            self.run_copy()
        self.no_manifest()
        self.assertIn(first_file, self.io.nodes)

    def test_actual_new_entry_privacy_before_any_sensitive_bytes(self):
        for path in (PARENT, DEST, DEST / p.PAYLOAD, DEST / p.PAYLOAD / "experiments",
                     DEST / p.PAYLOAD / "rag.sqlite3", DEST / p.MANIFEST):
            with self.subTest(path=path):
                self.io = VirtualIO()
                self.io.privacy_bad.add(path)
                with self.assertRaises(p.PreservationError):
                    self.run_copy()
                if path in self.io.data:
                    self.assertEqual(self.io.data[path], b"")
                if path in (PARENT, DEST, DEST / p.PAYLOAD, DEST / p.PAYLOAD / "experiments"):
                    self.assertFalse(any(action == "write" for action,_ in self.io.actions))
        self.io = VirtualIO()
        receipt = self.run_copy()
        for rel in self.verify(receipt)["files"]:
            path = DEST / p.PAYLOAD / rel
            first = next(value for entry,value in self.io.privacy_checks if entry == path)
            self.assertEqual(first, b"")

    def test_copy_failure_keeps_partial_never_manifest(self):
        self.io.fail_on = DEST / p.PAYLOAD / "rag.sqlite3"
        with self.assertRaises(OSError):
            self.run_copy()
        self.no_manifest()
        self.assertIn(self.io.fail_on, self.io.nodes)
        self.assertEqual(self.io.data[STATE/"rag.sqlite3"], b"private synthetic db")
        self.io.fail_on = None
        with self.assertRaises(FileExistsError):
            self.run_copy()
        self.no_manifest()

    def test_state_bytes_or_junction_or_owner_drift_denied(self):
        for change in ("stat", "bytes", "extra", "junction", "stop", "owner", "dest", "reserve"):
            with self.subTest(change=change):
                self.io = VirtualIO()
                self.owner = None
                src = STATE / "rag.sqlite3"
                dst = DEST / p.PAYLOAD / "rag.sqlite3"
                def hook(path):
                    if path != dst:
                        return
                    if change == "stat":
                        self.io.change_file(src, b"new")
                    elif change == "bytes":
                        self.io.change_file(src, b"x"*len(self.io.data[src]), preserve_stat=True)
                    elif change == "extra":
                        self.io.insert(STATE / "new", "file", b"x")
                    elif change == "junction":
                        self.io.raw[STATE/"models"] = raw_descriptor(LINKS["models"], "changed")
                    elif change == "stop":
                        self.io.stopped = replace(OBS, hub_stopped=False)
                    elif change == "owner":
                        self.owner = IDENTITY
                    elif change == "dest":
                        self.io.change_file(dst, b"wrong")
                    else:
                        self.io.capacity = 0
                self.io.after_write = hook
                with self.assertRaises(p.PreservationError):
                    self.run_copy()
                self.no_manifest()

    def test_final_callback_loses_lease_no_receipt(self):
        def observe():
            if DEST / p.MANIFEST in self.io.nodes:
                self.lease._fd = None
            return OBS
        with self.assertRaises((RuntimeError, p.PreservationError)):
            p._preserve(self.io, self.lease, OBS, observe, DEST, self.io.links,
                            verify_private=self.io.private, **BOUNDS)
        self.assertIn(DEST / p.MANIFEST, self.io.nodes)

    def test_final_destination_roster_drift_refused(self):
        receipt = self.run_copy()
        for change in ("payload", "root", "root_identity", "root_stream", "manifest"):
            with self.subTest(change=change):
                original = self.io.chunks
                last = DEST / p.PAYLOAD / "rag.sqlite3-wal"
                def drifting(path, node):
                    yield from original(path, node)
                    if path == last:
                        if change == "payload":
                            self.io.insert(DEST / p.PAYLOAD / "foreign", "file", b"x")
                        elif change == "root":
                            self.io.insert(DEST / "foreign", "file", b"x")
                        elif change == "root_identity":
                            self.io.nodes[DEST] = replace(self.io.nodes[DEST], ino=900)
                        elif change == "root_stream":
                            self.io.stream_bad.add(DEST)
                        else:
                            manifest = DEST / p.MANIFEST
                            self.io.nodes[manifest] = replace(self.io.nodes[manifest], mtime_ns=900)
                with patch.object(self.io, "chunks", drifting):
                    with self.assertRaises(p.PreservationError):
                        self.verify(receipt)
                # Recreate the virtual fixture; no real cleanup or filesystem.
                self.io = VirtualIO()
                receipt = self.run_copy()

    def test_outer_root_named_stream_refused_before_copy_and_on_verify(self):
        self.io.stream_bad.add(DEST)
        with self.assertRaises(p.PreservationError):
            self.run_copy()
        self.assertEqual(self.io.actions, [("mkdir", DEST)])
        self.io = VirtualIO()
        receipt = self.run_copy()
        self.io.stream_bad.add(DEST)
        with self.assertRaises(p.PreservationError):
            self.verify(receipt)

    def test_post_manifest_failure_never_returns_success_receipt(self):
        for change in ("payload", "owner", "privacy", "capacity"):
            with self.subTest(change=change):
                self.io = VirtualIO()
                self.owner = None
                path = DEST / p.MANIFEST
                def hook(written):
                    if written != path:
                        return
                    if change == "payload":
                        file = DEST / p.PAYLOAD / "rag.sqlite3"
                        self.io.change_file(file, b"x"*len(self.io.data[file]), preserve_stat=True)
                    elif change == "owner":
                        self.owner = IDENTITY
                    elif change == "privacy":
                        self.io.stopped = replace(OBS, destination_parent_private=False)
                    else:
                        self.io.capacity = 0
                self.io.after_write = hook
                with self.assertRaises(p.PreservationError):
                    self.run_copy()
                self.assertIn(path, self.io.nodes)
                self.assertEqual(self.io.actions[-1], ("write", path))
                if change == "payload":
                    identity = hashlib.sha256(self.io.data[path]).hexdigest()
                    with self.assertRaises(p.PreservationError):
                        self.verify({"manifest_sha256": identity})

    def test_independent_verify_refuses_missing_extra_or_corrupt_payload(self):
        for change in ("missing", "extra", "bytes", "link", "wrong_digest", "root_extra"):
            with self.subTest(change=change):
                self.io = VirtualIO()
                receipt = self.run_copy()
                path = DEST / p.PAYLOAD / "rag.sqlite3"
                if change == "missing":
                    del self.io.nodes[path]
                elif change == "extra":
                    self.io.insert(DEST/p.PAYLOAD/"foreign", "file", b"")
                elif change == "bytes":
                    self.io.change_file(path, b"x"*len(self.io.data[path]), preserve_stat=True)
                elif change == "link":
                    self.io.nodes[path] = replace(self.io.nodes[path], attrs=p.REPARSE, tag=p.TAG_MOUNT_POINT)
                elif change == "wrong_digest":
                    receipt["manifest_sha256"] = "0"*64
                else:
                    self.io.insert(DEST/"foreign", "file", b"")
                with self.assertRaises(p.PreservationError):
                    self.verify(receipt)

    def test_independent_verify_very_strict_manifest_even_rebound_digest(self):
        changes = [
            lambda m: m.update(not_preupdate=False),
            lambda m: m.update(restore_authorized=True),
            lambda m: m.update(ordinary_bytes=True),
            lambda m: m.update(pending_journal_sha256="wrong"),
            lambda m: m.update(state_owner="foreign"),
            lambda m: m["files"].update({"../foreign": m["files"]["empty.txt"]}),
            lambda m: m["junctions"]["models"].update(sha256="0"*64),
            lambda m: m["source_nodes"]["rag.sqlite3"].update(size=999),
            lambda m: m["source_nodes"].pop("empty"),
            lambda m: (m["directories"].remove("experiments/embedding-retrieval"),
                       m["source_nodes"].pop("experiments/embedding-retrieval")),
        ]
        for change in changes:
            with self.subTest(change=change):
                self.io = VirtualIO()
                receipt = self.run_copy()
                receipt["manifest_sha256"] = self.io.changed_manifest(change)
                with self.assertRaises(p.PreservationError):
                    self.verify(receipt)

class TestWindowsAdapterSynthetic(unittest.TestCase):
    def test_open_specific_leaf_without_follow_flags(self):
        io = object.__new__(p._WindowsIO)
        io._ancestors = lambda path: self.assertEqual(path, STATE/"models")
        calls = []
        io.k = type("Kernel", (), {})()
        io.k.CreateFileW = lambda *args: calls.append(args) or 19
        io.invalid = -1
        self.assertEqual(io._handle(STATE/"models", 0), 19)
        self.assertEqual(calls, [(str(STATE/"models"),0,7,None,3,0x02200000,None)])

    def test_same_handle_clock_and_identity_fields(self):
        io = object.__new__(p._WindowsIO)
        # Native APIs are entirely synthetic. Structures use exact Windows
        # widths rather than host ctypes.wintypes on POSIX.
        class Basic(ctypes.Structure):
            _fields_ = [("created", ctypes.c_longlong), ("accessed", ctypes.c_longlong),
                        ("written", ctypes.c_longlong), ("changed", ctypes.c_longlong),
                        ("attributes", ctypes.c_uint32)]
        class Standard(ctypes.Structure):
            _fields_ = [("allocation", ctypes.c_longlong), ("size", ctypes.c_longlong),
                        ("links", ctypes.c_uint32), ("delete_pending", ctypes.c_ubyte),
                        ("directory", ctypes.c_ubyte)]
        class Identity(ctypes.Structure):
            _fields_ = [("volume", ctypes.c_ulonglong), ("file_id", ctypes.c_ubyte*16)]
        class Tag(ctypes.Structure):
            _fields_ = [("attributes", ctypes.c_uint32), ("tag", ctypes.c_uint32)]
        io.BasicInfo, io.StandardInfo, io.IdInfo, io.TagInfo = Basic, Standard, Identity, Tag
        io.c = ctypes
        io.k = SimpleNamespace()
        epoch = 116444736000000000
        values = {0:{"created":epoch+10, "accessed":epoch+50,
                    "written":epoch+20,"changed":epoch+31,"attributes":32},
                  1:{"size":12,"links":1,"delete_pending":0,"directory":0},
                  18:{"volume":17,"file_id":(ctypes.c_ubyte*16)(33)},
                  9:{"attributes":32,"tag":0}}
        calls = []
        def get(handle, kind, output, size):
            self.assertEqual(handle, 19)
            self.assertEqual(size, ctypes.sizeof(output._obj))
            for key, value in values[kind].items():
                setattr(output._obj, key, value)
            calls.append(kind)
            return True
        io.k.GetFileInformationByHandleEx = get
        path_stat = SimpleNamespace(st_dev=17,st_ino=33,st_mode=stat.S_IFREG,
                                    st_size=12,st_mtime_ns=2000,st_ctime_ns=1000,st_nlink=1,
                                    st_file_attributes=32,st_reparse_tag=0,st_birthtime_ns=1000)
        expected = p._node(path_stat)
        self.assertEqual(expected.ctime_ns, expected.birthtime_ns)  # legacy lstat
        actual = io._handle_node(19, expected)
        self.assertEqual(calls, [0,1,18,9])
        self.assertEqual(actual, replace(expected, ctime_ns=3100))
        self.assertEqual(io._handle_node(19, actual), actual)
        for kind, field, wrong in (
            (0,"created",epoch+11),(0,"written",epoch+21),(0,"attributes",33),
            (1,"size",13),(1,"links",2),(1,"delete_pending",1),(1,"directory",1),
            (18,"volume",18),(18,"file_id",(ctypes.c_ubyte*16)(34)),
            (9,"attributes",33),(9,"tag",p.TAG_MOUNT_POINT),
        ):
            with self.subTest(kind=kind, field=field):
                previous = values[kind][field]
                values[kind][field] = wrong
                with self.assertRaises(p.PreservationError):
                    io._handle_node(19, actual)
                values[kind][field] = previous
        values[0]["changed"] = epoch+32
        self.assertNotEqual(io._handle_node(19, actual), actual)

    def test_raw_descriptor_uses_same_leaf_handle_and_closes(self):
        io = object.__new__(p._WindowsIO)
        node = p.Node(1,2,stat.S_IFDIR,0,1,1,1,p.REPARSE,p.TAG_MOUNT_POINT)
        io.node = lambda path: node
        io._handle = lambda path, access: 19 if path == STATE/"models" and access == 0x80 else None
        io._handle_node = lambda handle, expected: expected if handle == 19 else None
        io.c = ctypes
        io.w = type("WinTypes", (), {"DWORD":ctypes.c_uint32})
        io.k = type("Kernel", (), {})()
        raw = raw_descriptor(LINKS["models"])
        calls = []
        def control(handle, code, inbuf, inlen, output, capacity, count, overlapped):
            self.assertEqual((handle,code,inbuf,inlen,capacity,overlapped),
                             (19,0x000900A8,None,0,16*1024,None))
            ctypes.memmove(output,raw,len(raw))
            count._obj.value = len(raw)
            calls.append("read")
            return True
        io.k.DeviceIoControl = control
        io.k.CloseHandle = lambda handle: calls.append(("close",handle)) or True
        self.assertEqual(io.junction(STATE/"models", node), raw)
        self.assertEqual(calls, ["read",("close",19)])

if __name__ == "__main__":
    unittest.main()
