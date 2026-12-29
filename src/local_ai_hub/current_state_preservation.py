"""Current-state preservation only; never rollback, adopt an owner or start a service.

A reviewed operator coordinator must retain the existing installation-update
mutex and the normal state-directory lease, with the old manager disabled and
all state writers stopped. No CLI is provided: this module cannot establish
that historical authority itself. The evidence callback must re-observe it,
not return a cached successful stop. A backup is of the current bytes, NOT a
pre-update snapshot. This is a cooperative-writer guarantee, not an NTFS image
or an adversarial filesystem sandbox. No restore or reparse recreation exists.
"""
from __future__ import annotations

import base64
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import struct
from typing import Callable, Iterable

from .install_identity import (
    InstallIdentity, StateDirectoryLease, STATE_GUARD_NAME, read_install_identity,
    read_state_owner_identity,
)

MANIFEST = "current-state-manifest.json"
PAYLOAD = "ordinary"
KIND = "local-ai-hub-current-state-preservation-v1"
TAG_MOUNT_POINT = 0xA0000003
REPARSE = 0x400
MAX_MANIFEST = 16 * 1024 * 1024
CHUNK = 1024 * 1024
HEX = re.compile(r"[0-9a-f]{64}")


class PreservationError(ValueError):
    pass


@dataclass(frozen=True)
class StopObservation:
    # Must be supplied by an independently verified, stopped-manager coordinator.
    install: InstallIdentity
    state: Path
    pending_journal_sha256: str
    destination: Path
    destination_parent_private: bool
    manager_disabled: bool
    supervisor_stopped: bool
    hub_stopped: bool
    all_state_writers_stopped: bool


@dataclass(frozen=True)
class Node:
    dev: int
    ino: int
    mode: int
    size: int
    mtime_ns: int
    ctime_ns: int
    links: int
    attrs: int = 0
    tag: int = 0
    birthtime_ns: int = 0

    @property
    def kind(self) -> str:
        if self.attrs & REPARSE or stat.S_ISLNK(self.mode):
            return "junction" if self.tag == TAG_MOUNT_POINT else "unsupported"
        if stat.S_ISDIR(self.mode):
            return "dir"
        if stat.S_ISREG(self.mode) and self.links == 1:
            return "file"
        return "unsupported"


def _node(info: os.stat_result) -> Node:
    return Node(info.st_dev, info.st_ino, info.st_mode, info.st_size,
                info.st_mtime_ns, info.st_ctime_ns, info.st_nlink,
                int(getattr(info, "st_file_attributes", 0)),
                int(getattr(info, "st_reparse_tag", 0)),
                int(getattr(info, "st_birthtime_ns", 0)))


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise PreservationError(message)


def _name(value: str) -> None:
    # A portable, unambiguous single component; do not normalize or rename.
    _require(isinstance(value, str) and value not in {"", ".", ".."}
             and not any(c in value for c in "/\\:<>\"|?*")
             and not any(ord(c) < 32 for c in value)
             and not value.endswith((".", " "))
             and not PureWindowsPath(value).is_reserved(),
             "unsupported state entry name")


def _absolute(path: Path) -> None:
    _require(path.is_absolute() and path != path.parent and ".." not in path.parts,
             "expected an explicit ordinary absolute path")


def _junction_descriptor(data: bytes, expected_target: str) -> dict:
    # REPARSE_DATA_BUFFER MountPointReparseBuffer; preserve the raw buffer,
    # including print-name and any padding, rather than follow or recreate it.
    _require(type(data) is bytes and 16 <= len(data) <= 16 * 1024,
             "invalid mount-point descriptor size")
    tag, length, reserved, suboff, sublen, printoff, printlen = struct.unpack_from("<I6H", data)
    _require(tag == TAG_MOUNT_POINT and length + 8 == len(data) and reserved == 0,
             "invalid mount-point header")
    payload = data[16:]
    for offset, size in ((suboff, sublen), (printoff, printlen)):
        _require(offset % 2 == size % 2 == 0 and offset + size <= len(payload),
                 "invalid mount-point name range")
    try:
        substitute = payload[suboff:suboff+sublen].decode("utf-16-le")
        print_name = payload[printoff:printoff+printlen].decode("utf-16-le")
    except UnicodeError as exc:
        raise PreservationError("invalid mount-point name encoding") from exc
    _require(substitute == "\\??\\" + expected_target and "\0" not in print_name,
             "unexpected opaque mount-point target")
    return {"tag": tag, "raw_base64": base64.b64encode(data).decode("ascii"),
            "sha256": hashlib.sha256(data).hexdigest(),
            "target": expected_target}


def _target_paths(state: Path, links: dict[str, str]) -> None:
    # The supported scope is the existing external models junction and one
    # embedding experiment under the same external model parent, not general
    # symlink handling. Do not stat, resolve or enumerate either target.
    _require(type(links) is dict and len(links) == 2 and "models" in links,
             "expected exactly two approved opaque model links")
    base = "experiments/embedding-retrieval/"
    other = next(k for k in links if k != "models")
    _require(isinstance(other, str) and other.startswith(base),
             "unexpected experiment link path")
    _name(other[len(base):])
    targets = []
    for target in links.values():
        _require(type(target) is str and "\0" not in target, "invalid target")
        p = PureWindowsPath(target)
        _require(re.fullmatch(r"[A-Za-z]:", p.drive) is not None
                 and p.is_absolute() and p != p.parent and ".." not in p.parts
                 and str(p) == target and not p.is_relative_to(PureWindowsPath(str(state))),
                 "noncanonical or internal junction target")
        for part in p.parts[1:]:
            _name(part)
        targets.append(p)
    _require(targets[0] != targets[1] and targets[0].parent == targets[1].parent,
             "unexpected external model target relationship")


def _canonical(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=True, sort_keys=True,
                       separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


class _WindowsIO:
    """No-follow final handles; lexical ordinary ancestors checked at each use.

    The lease and disabled manager are still required. Path components must
    remain stable against cooperating writers. The snapshot covers ordinary
    unnamed file streams + directory names + raw approved mount-point buffers,
    not NTFS security descriptors. Nondefault named streams are refused. The
    reviewed coordinator must verify a private destination ACL; the facility
    does not clone source ACLs or arbitrary NTFS metadata.
    """
    def __init__(self) -> None:
        _require(os.name == "nt", "current-state Windows preservation requires Windows")
        import ctypes
        from ctypes import wintypes
        self.c, self.w = ctypes, wintypes
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.invalid = ctypes.c_void_p(-1).value
        self.k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        self.k.CreateFileW.restype = wintypes.HANDLE
        self.k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        self.k.DeviceIoControl.restype = wintypes.BOOL
        self.k.CloseHandle.argtypes = [wintypes.HANDLE]
        self.k.CloseHandle.restype = wintypes.BOOL
        self.k.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                       wintypes.LPVOID, wintypes.DWORD]
        self.k.GetFileInformationByHandleEx.restype = wintypes.BOOL
        class BasicInfo(ctypes.Structure):
            _fields_ = [("created", ctypes.c_longlong), ("accessed", ctypes.c_longlong),
                        ("written", ctypes.c_longlong), ("changed", ctypes.c_longlong),
                        ("attributes", wintypes.DWORD)]
        class StandardInfo(ctypes.Structure):
            _fields_ = [("allocation", ctypes.c_longlong), ("size", ctypes.c_longlong),
                        ("links", wintypes.DWORD), ("delete_pending", ctypes.c_ubyte),
                        ("directory", ctypes.c_ubyte)]
        class IdInfo(ctypes.Structure):
            _fields_ = [("volume", ctypes.c_ulonglong), ("file_id", ctypes.c_ubyte * 16)]
        class TagInfo(ctypes.Structure):
            _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]
        self.BasicInfo, self.StandardInfo, self.IdInfo, self.TagInfo = (
            BasicInfo, StandardInfo, IdInfo, TagInfo)
        class StreamData(ctypes.Structure):
            _fields_ = [("size", ctypes.c_longlong), ("name", wintypes.WCHAR * 296)]
        self.StreamData = StreamData
        self.k.FindFirstStreamW.argtypes = [wintypes.LPCWSTR, ctypes.c_int,
            ctypes.POINTER(StreamData), wintypes.DWORD]
        self.k.FindFirstStreamW.restype = wintypes.HANDLE
        self.k.FindNextStreamW.argtypes = [wintypes.HANDLE, ctypes.POINTER(StreamData)]
        self.k.FindNextStreamW.restype = wintypes.BOOL
        self.k.FindClose.argtypes = [wintypes.HANDLE]
        self.k.FindClose.restype = wintypes.BOOL

    def _ancestors(self, path: Path) -> None:
        _absolute(path)
        _require(re.fullmatch(r"[A-Za-z]:", path.drive) is not None,
                 "unsupported Windows path namespace")
        for component in path.parts[1:]:
            _name(component)
        for ancestor in reversed(path.parents):
            _require(_node(ancestor.lstat()).kind == "dir", "linked or nonordinary ancestor")

    def node(self, path: Path) -> Node:
        self._ancestors(path)
        path_node = _node(path.lstat())
        _require(path_node.ino > 0 and path_node.kind != "unsupported",
                 "missing or unsupported file identity")
        handle = self._handle(path, 0x80)  # FILE_READ_ATTRIBUTES, final no-follow
        try:
            observed = self._handle_node(handle, path_node)
        finally:
            self.k.CloseHandle(handle)
        _require(_node(path.lstat()) == path_node, "path identity changed")
        return observed

    def _handle_node(self, handle, expected: Node) -> Node:
        # Windows path stat in CPython 3.12/3.13 exposes creation time as
        # st_ctime, whereas descriptor stat reports actual NTFS ChangeTime.
        # Query the same native fields on both observation/read handles.
        def get(kind, structure):
            result = structure()
            if not self.k.GetFileInformationByHandleEx(
                    handle, kind, self.c.byref(result), self.c.sizeof(result)):
                raise self.c.WinError(self.c.get_last_error())
            return result
        basic = get(0, self.BasicInfo)
        standard = get(1, self.StandardInfo)
        identity = get(18, self.IdInfo)
        tag = get(9, self.TagInfo)
        def ns(ticks: int) -> int:
            return (ticks - 116444736000000000) * 100
        ino = int.from_bytes(bytes(identity.file_id), "little")
        _require(ino > 0 and ino == expected.ino and identity.volume == expected.dev
                 and standard.size == expected.size and standard.links == expected.links
                 and standard.delete_pending == 0
                 and standard.directory == int(stat.S_ISDIR(expected.mode))
                 and basic.attributes == tag.attributes == expected.attrs
                 and tag.tag == expected.tag
                 and ns(basic.created) == expected.birthtime_ns
                 and ns(basic.written) == expected.mtime_ns,
                 "opened file identity or metadata differs")
        return replace(expected, ctime_ns=ns(basic.changed))

    def names(self, path: Path) -> list[str]:
        _require(self.node(path).kind == "dir", "not an ordinary directory")
        with os.scandir(path) as entries:
            return [entry.name for entry in entries]

    def _handle(self, path: Path, access: int):
        self._ancestors(path)
        handle = self.k.CreateFileW(str(path), access, 7, None, 3,
                                   0x00200000 | 0x02000000, None)
        if handle == self.invalid:
            raise self.c.WinError(self.c.get_last_error())
        return handle

    def ordinary_streams(self, path: Path, node: Node) -> None:
        # Windows stream enumeration on a verified ordinary entry only.
        _require(self.node(path) == node and node.kind in {"file", "dir"},
                 "ordinary entry changed")
        data = self.StreamData()
        handle = self.k.FindFirstStreamW(str(path), 0, self.c.byref(data), 0)
        if handle == self.invalid:
            error = self.c.get_last_error()
            _require(error == 38 and node.kind == "dir", "stream enumeration unavailable")
        else:
            try:
                _require(data.name == "::$DATA", "named stream not supported")
                more = self.k.FindNextStreamW(handle, self.c.byref(data))
                _require(not more and self.c.get_last_error() == 38,
                         "named stream or incomplete stream enumeration")
            finally:
                self.k.FindClose(handle)
        _require(self.node(path) == node, "ordinary entry changed")

    def junction(self, path: Path, expected: Node) -> bytes:
        _require(self.node(path) == expected and expected.kind == "junction",
                 "junction changed")
        handle = self._handle(path, 0x80)
        try:
            _require(self._handle_node(handle, expected) == expected, "opened junction changed")
            buffer = self.c.create_string_buffer(16 * 1024)
            count = self.w.DWORD()
            ok = self.k.DeviceIoControl(handle, 0x000900A8, None, 0, buffer,
                                       len(buffer), self.c.byref(count), None)
            if not ok:
                raise self.c.WinError(self.c.get_last_error())
            raw = buffer.raw[:count.value]
            _require(self._handle_node(handle, expected) == expected, "opened junction changed")
        finally:
            self.k.CloseHandle(handle)
        _require(self.node(path) == expected, "junction changed")
        return raw

    def chunks(self, path: Path, expected: Node) -> Iterable[bytes]:
        import msvcrt
        _require(expected.kind == "file" and self.node(path) == expected,
                 "ordinary file changed")
        handle = self._handle(path, 0x80000000)
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            self.k.CloseHandle(handle)
            raise
        def match() -> bool:
            return self._handle_node(handle, expected) == expected
        with os.fdopen(fd, "rb") as stream:
            _require(match(), "opened file identity differs")
            while chunk := stream.read(CHUNK):
                yield chunk
            _require(match(), "opened file changed")
        _require(self.node(path) == expected, "ordinary file changed")

    def mkdir(self, path: Path) -> None:
        self._ancestors(path)
        path.mkdir(exist_ok=False)

    def write(self, path: Path, chunks: Iterable[bytes], verify_private: Callable[[Path], bool]) -> None:
        self._ancestors(path)
        with path.open("xb") as stream:
            _require(verify_private(path) is True, "new empty file privacy unverified")
            for chunk in chunks:
                stream.write(chunk)
            stream.flush()
            os.fsync(stream.fileno())

    def free(self, path: Path) -> int:
        _require(self.node(path).kind == "dir", "destination parent not ordinary")
        return shutil.disk_usage(path).free


def _scan(io, root: Path, links: dict[str, str], max_entries: int, max_bytes: int,
          *, exclude_guard: bool) -> tuple[dict[str, Node], dict[str, dict]]:
    root_node = io.node(root)
    _require(root_node.kind == "dir" and root_node.ino > 0, "invalid snapshot root")
    records, junctions = {"": root_node}, {}
    used = 0

    def walk(path: Path, prefix: str, expected: Node) -> None:
        nonlocal used
        _require(io.node(path) == expected, "directory changed")
        io.ordinary_streams(path, expected)
        names = io.names(path)
        _require(len(names) <= max_entries and len({n.casefold() for n in names}) == len(names),
                 "directory entry limit or ambiguous spelling")
        for name in sorted(names):
            _name(name)
            item = path / name
            node = io.node(item)
            rel = prefix + name
            _require(node.ino > 0 and node.dev == root_node.dev,
                     "entry identity or device differs")
            if exclude_guard and rel == STATE_GUARD_NAME:
                _require(node.kind == "file", "invalid lease guard")
                continue
            _require(len(records) < max_entries, "snapshot entry limit")
            records[rel] = node
            if node.kind == "junction":
                _require(rel in links, "unapproved junction")
                junctions[rel] = _junction_descriptor(io.junction(item, node), links[rel])
                _require(io.node(item) == node, "junction changed")
            elif node.kind == "dir":
                walk(item, rel + "/", node)
            elif node.kind == "file":
                _require(rel not in links and node.size >= 0, "expected junction or invalid size")
                used += node.size
                _require(used <= max_bytes, "snapshot byte limit")
                io.ordinary_streams(item, node)
            else:
                raise PreservationError("unsupported state entry")
        _require(io.node(path) == expected, "directory changed during enumeration")

    walk(root, "", root_node)
    _require(set(junctions) == set(links), "approved junction roster differs")
    return records, junctions


def _digest_chunks(io, path: Path, node: Node, result: dict) -> Iterable[bytes]:
    digest = hashlib.sha256()
    size = 0
    _require(io.node(path) == node, "file changed before read")
    for chunk in io.chunks(path, node):
        _require(type(chunk) is bytes and 0 < len(chunk) <= CHUNK, "invalid read chunk")
        size += len(chunk)
        _require(size <= node.size, "file grew during read")
        digest.update(chunk)
        yield chunk
    _require(size == node.size and io.node(path) == node, "file changed during read")
    result.update(size=size, sha256=digest.hexdigest())


def _digest(io, path: Path, node: Node) -> dict:
    result = {}
    for _ in _digest_chunks(io, path, node, result):
        pass
    return result


def _verify_payload(io, directory: Path, files: dict, dirs: list[str], max_entries: int, max_bytes: int) -> None:
    records, links = _scan(io, directory, {}, max_entries, max_bytes, exclude_guard=False)
    _require(not links and set(records) == set(dirs) | set(files), "snapshot payload roster differs")
    _require(all(records[d].kind == "dir" for d in dirs), "snapshot directory differs")
    for rel, expected in files.items():
        node = records[rel]
        _require(node.kind == "file" and _digest(io, directory / rel, node) == expected,
                 "snapshot file digest differs")
    _require(_scan(io, directory, {}, max_entries, max_bytes, exclude_guard=False) == (records, links),
             "snapshot payload changed during verification")


def _context(lease, expected: StopObservation, observe: Callable[[], StopObservation]):
    _require(type(expected) is StopObservation and type(expected.install) is InstallIdentity
             and type(expected.pending_journal_sha256) is str
             and HEX.fullmatch(expected.pending_journal_sha256) is not None
             and all(x is True for x in (expected.destination_parent_private, expected.manager_disabled,
                                        expected.supervisor_stopped, expected.hub_stopped,
                                        expected.all_state_writers_stopped)),
             "stopped-owner evidence incomplete")
    _require(isinstance(lease, StateDirectoryLease) and lease.require_active() == expected.state,
             "state lease mismatch")
    actual = observe()
    _require(type(actual) is StopObservation and actual == expected
             and all(x is True for x in (actual.destination_parent_private, actual.manager_disabled,
                                        actual.supervisor_stopped, actual.hub_stopped,
                                        actual.all_state_writers_stopped)),
             "stopped-owner evidence changed")
    _require(read_install_identity(expected.install.install_root) == expected.install,
             "installation identity changed")
    owner = read_state_owner_identity(expected.state)
    _require(owner is None or owner == expected.install, "state owner differs")
    _require(lease.require_active() == expected.state, "state lease changed during observation")
    return owner


def _limits(max_entries: int, max_bytes: int, reserve_bytes: int = 0) -> None:
    _require(type(max_entries) is int and 4 <= max_entries <= 100_000
             and type(max_bytes) is int and max_bytes > 0
             and type(reserve_bytes) is int and reserve_bytes >= 0,
             "explicit bounds required")


def _preserve(io, lease: StateDirectoryLease, expected: StopObservation,
              observe: Callable[[], StopObservation], destination: Path,
              links: dict[str, str], *, verify_private: Callable[[Path], bool],
              max_entries: int, max_bytes: int, reserve_bytes: int) -> dict:
    _limits(max_entries, max_bytes, reserve_bytes)
    _require(type(expected) is StopObservation and type(expected.install) is InstallIdentity,
             "missing stopped-owner observation")
    _require(expected.destination == destination, "approved destination differs")
    state, install = expected.state, expected.install.install_root
    for path in (state, install, destination):
        _absolute(path)
    _require(not any(destination.is_relative_to(x) or x.is_relative_to(destination)
                     for x in (state, install)), "destination overlaps installation or state")
    _target_paths(state, links)
    links = dict(links)
    _require(not any(PureWindowsPath(str(destination)).is_relative_to(PureWindowsPath(x))
                     or PureWindowsPath(x).is_relative_to(PureWindowsPath(str(destination)))
                     for x in links.values()), "destination overlaps opaque target")
    owner = _context(lease, expected, observe)
    before, junctions = _scan(io, state, links, max_entries, max_bytes, exclude_guard=True)
    total = sum(v.size for v in before.values() if v.kind == "file")
    _require(total > 0, "no ordinary state bytes to preserve")
    parent_node = io.node(destination.parent)
    _require(parent_node.kind == "dir" and parent_node.dev != before[""].dev,
             "destination must be an ordinary separate volume")
    _require(io.free(destination.parent) >= total + MAX_MANIFEST + reserve_bytes,
             "insufficient reserved destination space")
    _require(verify_private(destination.parent) is True, "destination parent privacy unverified")
    _require(_context(lease, expected, observe) == owner, "state owner changed")
    io.mkdir(destination)  # exclusive; retain a failed partial, never delete it
    _require(_context(lease, expected, observe) == owner, "state owner changed")
    _require(verify_private(destination) is True, "new destination root privacy unverified")
    created_root = io.node(destination)
    _require(created_root.kind == "dir", "new destination root not ordinary")
    io.ordinary_streams(destination, created_root)
    payload = destination / PAYLOAD
    io.mkdir(payload)
    _require(verify_private(payload) is True, "new payload directory privacy unverified")
    dirs = sorted(rel for rel, node in before.items() if node.kind == "dir")
    files = {}
    for rel in dirs:
        if rel:
            io.mkdir(payload / rel)
            _require(verify_private(payload / rel) is True, "new directory privacy unverified")
    for rel, node in sorted(before.items()):
        if node.kind != "file":
            continue
        lease.require_active(state)
        _require(io.free(destination.parent) >= node.size + MAX_MANIFEST + reserve_bytes,
                 "destination reserve fell")
        receipt = {}
        io.write(payload / rel, _digest_chunks(io, state / rel, node, receipt), verify_private)
        _require(receipt.get("size") == node.size, "incomplete source read")
        files[rel] = receipt

    # Read the destination independently, then re-enumerate and re-read the
    # source. No completed receipt if any byte, directory or junction drifted.
    _require(_context(lease, expected, observe) == owner, "state owner changed")
    _verify_payload(io, payload, files, dirs, max_entries, max_bytes)
    after, after_links = _scan(io, state, links, max_entries, max_bytes, exclude_guard=True)
    _require(after == before and after_links == junctions, "source roster or descriptor changed")
    for rel, receipt in files.items():
        lease.require_active(state)
        _require(_digest(io, state / rel, before[rel]) == receipt, "source bytes changed")
    _require(_scan(io, state, links, max_entries, max_bytes, exclude_guard=True) == (before, junctions),
             "source changed during verification")
    _require(_context(lease, expected, observe) == owner, "state owner changed")
    manifest = {
        "kind": KIND, "not_preupdate": True, "restore_authorized": False,
        "state": str(state), "install_id": expected.install.install_id,
        "install_root": str(install), "pending_journal_sha256": expected.pending_journal_sha256,
        "state_owner": None if owner is None else owner.install_id,
        "excluded": [STATE_GUARD_NAME], "ordinary_bytes": total,
        "directories": dirs, "files": files, "junctions": junctions,
        "source_nodes": {name: asdict(node) for name, node in before.items()},
    }
    encoded = _canonical(manifest)
    _require(len(encoded) <= MAX_MANIFEST, "manifest limit")
    identity = hashlib.sha256(encoded).hexdigest()
    def private_payload() -> None:
        for path in (destination.parent, destination, *(payload / rel for rel in dirs),
                     *(payload / rel for rel in files)):
            _require(verify_private(path) is True, "snapshot privacy changed")
    private_payload()
    _require(io.names(destination) == [PAYLOAD], "unexpected snapshot root entry")
    _require(io.free(destination.parent) >= len(encoded) + reserve_bytes,
             "destination reserve fell before manifest")
    io.write(destination / MANIFEST, [encoded], verify_private)  # manifest last, exclusive creation
    _verify(io, destination, identity, max_entries=max_entries, max_bytes=max_bytes)
    private_payload()
    _require(verify_private(destination / MANIFEST) is True, "manifest privacy changed")
    _require(_context(lease, expected, observe) == owner, "state owner changed")
    _require(io.free(destination.parent) >= reserve_bytes, "destination reserve fell")
    return {"kind": KIND, "snapshot": str(destination), "manifest_sha256": identity,
            "ordinary_bytes": total, "ordinary_files": len(files), "opaque_junctions": len(junctions),
            "current_bytes_verified": True, "preupdate_snapshot": False, "restore_authorized": False}


def _verify(io, destination: Path, manifest_sha256: str, *, max_entries: int, max_bytes: int) -> dict:
    _limits(max_entries, max_bytes)
    _absolute(destination)
    _require(type(manifest_sha256) is str and HEX.fullmatch(manifest_sha256) is not None,
             "independently retained manifest digest required")
    root_node = io.node(destination)
    _require(root_node.kind == "dir"
             and sorted(io.names(destination)) == sorted([PAYLOAD, MANIFEST]),
             "incomplete or unexpected snapshot")
    io.ordinary_streams(destination, root_node)
    path = destination / MANIFEST
    manifest_node = io.node(path)
    _require(manifest_node.kind == "file" and 0 < manifest_node.size <= MAX_MANIFEST, "invalid manifest file")
    io.ordinary_streams(path, manifest_node)
    record = {}
    raw = b"".join(_digest_chunks(io, path, manifest_node, record))
    _require(record["sha256"] == manifest_sha256, "manifest digest differs")
    try:
        manifest = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise PreservationError("invalid snapshot manifest") from exc
    fields = {"kind", "not_preupdate", "restore_authorized", "state", "install_id",
              "install_root", "pending_journal_sha256", "state_owner", "excluded",
              "ordinary_bytes", "directories", "files", "junctions", "source_nodes"}
    _require(type(manifest) is dict and set(manifest) == fields and _canonical(manifest) == raw
             and manifest.get("kind") == KIND and manifest.get("not_preupdate") is True
             and manifest.get("restore_authorized") is False
             and manifest.get("excluded") == [STATE_GUARD_NAME],
             "invalid current-state manifest")
    for field in ("state", "install_root"):
        _require(type(manifest[field]) is str, "invalid manifest identity path")
        _absolute(Path(manifest[field]))
    _require(type(manifest["install_id"]) is str and bool(manifest["install_id"].strip())
             and type(manifest["pending_journal_sha256"]) is str
             and HEX.fullmatch(manifest["pending_journal_sha256"]) is not None
             and (manifest["state_owner"] is None or manifest["state_owner"] == manifest["install_id"]),
             "invalid manifest ownership metadata")
    files, dirs, links = manifest.get("files"), manifest.get("directories"), manifest.get("junctions")
    _require(type(files) is dict and type(dirs) is list and type(links) is dict
             and len(files) + len(dirs) + len(links) <= max_entries and "" in dirs,
             "invalid manifest roster")
    # Validate all names before using any path from the manifest.
    for rel in [*files, *dirs, *links]:
        _require(type(rel) is str, "invalid manifest path")
        if rel:
            for part in rel.split("/"):
                _name(part)
    _require(len(set(dirs)) == len(dirs)
             and all(rel.rpartition("/")[0] in dirs for rel in [*files, *dirs, *links] if rel)
             and not (set(files) & set(dirs) or set(files) & set(links) or set(dirs) & set(links)),
             "ambiguous manifest roster")
    targets = {}
    for rel, data in links.items():
        _require(type(data) is dict and type(data.get("target")) is str
                 and type(data.get("raw_base64")) is str, "invalid descriptor record")
        try:
            descriptor = base64.b64decode(data["raw_base64"], validate=True)
        except ValueError as exc:
            raise PreservationError("invalid descriptor encoding") from exc
        _require(_junction_descriptor(descriptor, data["target"]) == data, "descriptor digest differs")
        targets[rel] = data["target"]
    _target_paths(Path(manifest["state"]), targets)
    nodes = manifest["source_nodes"]
    _require(type(nodes) is dict and set(nodes) == set(files) | set(dirs) | set(links)
             and STATE_GUARD_NAME not in nodes, "invalid source node roster")
    _require(all(type(data) is dict and set(data) == set(Node.__dataclass_fields__)
                 and all(type(value) is int for value in data.values()) for data in nodes.values()),
             "invalid source identity")
    for rel, data in nodes.items():
        node = Node(**data)
        kind = "file" if rel in files else "dir" if rel in dirs else "junction"
        _require(node.kind == kind and node.ino > 0 and node.size >= 0
                 and node.dev == nodes[""]["dev"], "invalid source node identity")
    for rel, entry in files.items():
        _require(type(entry) is dict and set(entry) == {"size", "sha256"}
                 and type(entry["size"]) is int and entry["size"] >= 0
                 and type(entry["sha256"]) is str and HEX.fullmatch(entry["sha256"]) is not None,
                 "invalid file receipt")
        _require(entry["size"] == nodes[rel]["size"], "source and payload size differ")
    total = sum(entry["size"] for entry in files.values())
    _require(type(manifest.get("ordinary_bytes")) is int and total == manifest["ordinary_bytes"]
             and 0 < total <= max_bytes, "invalid snapshot byte count")
    _verify_payload(io, destination / PAYLOAD, files, dirs, max_entries, max_bytes)
    _require(io.node(destination) == root_node and io.node(path) == manifest_node
             and sorted(io.names(destination)) == sorted([PAYLOAD, MANIFEST]),
             "snapshot root or manifest changed during verification")
    io.ordinary_streams(destination, root_node)
    return manifest


def preserve_current_state(lease: StateDirectoryLease, expected: StopObservation,
                           observe: Callable[[], StopObservation], destination: Path,
                           approved_links: dict[str, str], *, verify_private: Callable[[Path], bool],
                           max_entries: int, max_bytes: int, reserve_bytes: int) -> dict:
    """Copy under a live normal lease and independently re-observed stopped owner.

    Creates only a new destination. A failed partial is never reused or deleted.
    The coordinator must verify actual private ACLs on the exact supplied paths;
    newly created files are still empty when the callback first checks them.
    No pre-update or restore authorization is conferred by the returned digest.
    """
    return _preserve(_WindowsIO(), lease, expected, observe, destination,
                     approved_links, verify_private=verify_private, max_entries=max_entries, max_bytes=max_bytes,
                     reserve_bytes=reserve_bytes)


def verify_current_state_snapshot(destination: Path, manifest_sha256: str, *,
                                  max_entries: int, max_bytes: int) -> dict:
    """Independently verify the preserved current bytes, using a retained digest."""
    return _verify(_WindowsIO(), destination, manifest_sha256,
                   max_entries=max_entries, max_bytes=max_bytes)
