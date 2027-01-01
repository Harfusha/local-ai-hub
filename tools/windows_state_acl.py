"""Preserve Windows state DACLs during an offline, reversible state swap.

Ownership and group must already match. SACLs are never read or changed.
Callers must retain the original tree until verification succeeds.
"""

from collections import Counter
import ctypes as c
from ctypes import wintypes as w
import os
import pathlib
import time

P = c.c_void_p
adv = c.WinDLL("advapi32", use_last_error=True)
kernel = c.WinDLL("kernel32", use_last_error=True)
adv.GetFileSecurityW.argtypes = [w.LPCWSTR, w.DWORD, P, w.DWORD, c.POINTER(w.DWORD)]
adv.GetFileSecurityW.restype = w.BOOL
adv.GetSecurityDescriptorDacl.argtypes = [
    P,
    c.POINTER(w.BOOL),
    c.POINTER(P),
    c.POINTER(w.BOOL),
]
adv.GetSecurityDescriptorDacl.restype = w.BOOL
adv.GetSecurityDescriptorControl.argtypes = [P, c.POINTER(w.WORD), c.POINTER(w.DWORD)]
adv.GetSecurityDescriptorControl.restype = w.BOOL
adv.GetSecurityDescriptorOwner.argtypes = [P, c.POINTER(P), c.POINTER(w.BOOL)]
adv.GetSecurityDescriptorOwner.restype = w.BOOL
adv.GetSecurityDescriptorGroup.argtypes = [P, c.POINTER(P), c.POINTER(w.BOOL)]
adv.GetSecurityDescriptorGroup.restype = w.BOOL
adv.GetLengthSid.argtypes = [P]
adv.GetLengthSid.restype = w.DWORD
adv.GetAce.argtypes = [P, w.DWORD, c.POINTER(P)]
adv.GetAce.restype = w.BOOL
adv.InitializeAcl.argtypes = [P, w.DWORD, w.DWORD]
adv.InitializeAcl.restype = w.BOOL
adv.AddAce.argtypes = [P, w.DWORD, w.DWORD, P, w.DWORD]
adv.AddAce.restype = w.BOOL
adv.SetSecurityInfo.argtypes = [w.HANDLE, c.c_int, w.DWORD, P, P, P, P]
adv.SetSecurityInfo.restype = w.DWORD
kernel.CreateFileW.argtypes = [
    w.LPCWSTR,
    w.DWORD,
    w.DWORD,
    P,
    w.DWORD,
    w.DWORD,
    w.HANDLE,
]
kernel.CreateFileW.restype = w.HANDLE
kernel.CloseHandle.argtypes = [w.HANDLE]
kernel.CloseHandle.restype = w.BOOL


def checked(ok):
    if not ok:
        raise c.WinError(c.get_last_error())


def read(path):
    size = w.DWORD()
    adv.GetFileSecurityW(str(path), 7, None, 0, c.byref(size))
    if not size.value:
        raise c.WinError(c.get_last_error())
    buf = c.create_string_buffer(size.value)
    checked(adv.GetFileSecurityW(str(path), 7, buf, size, c.byref(size)))
    return buf


def describe(buf):
    present, defaulted, acl = w.BOOL(), w.BOOL(), P()
    checked(
        adv.GetSecurityDescriptorDacl(
            buf, c.byref(present), c.byref(acl), c.byref(defaulted)
        )
    )
    if not present.value or not acl.value:
        raise OSError("Absent or null state DACL")
    ctl, rev = w.WORD(), w.DWORD()
    checked(adv.GetSecurityDescriptorControl(buf, c.byref(ctl), c.byref(rev)))
    owners = []
    for fn in (adv.GetSecurityDescriptorOwner, adv.GetSecurityDescriptorGroup):
        sid = P()
        checked(fn(buf, c.byref(sid), c.byref(defaulted)))
        if not sid.value:
            raise OSError("Missing state owner or group")
        owners.append(c.string_at(sid, adv.GetLengthSid(sid)))
    header = c.string_at(acl, 8)
    count = int.from_bytes(header[4:6], "little")
    aces = []
    for i in range(count):
        ace = P()
        checked(adv.GetAce(acl, i, c.byref(ace)))
        length = int.from_bytes(c.string_at(ace, 4)[2:4], "little")
        if length < 4:
            raise OSError("Invalid ACE")
        aces.append(c.string_at(ace, length))
    return bool(ctl.value & 0x1000), tuple(owners), aces


def _verification_failure(expected, actual, *, directory):
    """Describe a failed exact comparison without exposing ACL or path contents."""
    expected_protected, expected_owners, expected_aces = expected
    actual_protected, actual_owners, actual_aces = actual
    # The byte multiset is diagnostic only. ACE order remains part of the
    # required exact comparison; matching multisets cannot admit a mismatch.
    return (
        "State DACL verification failed "
        f"(object={'directory' if directory else 'file'}, "
        f"protection_changed={expected_protected != actual_protected}, "
        f"owner_changed={expected_owners[0] != actual_owners[0]}, "
        f"group_changed={expected_owners[1] != actual_owners[1]}, "
        f"ace_sequence_changed={expected_aces != actual_aces}, "
        f"same_ace_byte_multiset={Counter(expected_aces) == Counter(actual_aces)}, "
        f"expected_ace_count={len(expected_aces)}, actual_ace_count={len(actual_aces)}, "
        f"expected_inherited_count={sum(bool(ace[1] & 0x10) for ace in expected_aces)}, "
        f"actual_inherited_count={sum(bool(ace[1] & 0x10) for ace in actual_aces)})"
    )


def apply(path, source):
    protected, owners, aces = describe(source)
    target_protected, target_owners, target_aces = describe(read(path))
    if (protected, owners, aces) == (target_protected, target_owners, target_aces):
        return False
    if owners != target_owners:
        raise OSError("State owner/group differs; refusing ACL replacement")
    explicit = aces if protected else [a for a in aces if not a[1] & 0x10]
    size = 8 + sum(map(len, explicit))
    acl = c.create_string_buffer(size)
    checked(adv.InitializeAcl(acl, size, 4))
    for ace in explicit:
        value = c.create_string_buffer(ace)
        checked(adv.AddAce(acl, 4, 0xFFFFFFFF, value, len(ace)))
    attrs = os.lstat(path).st_file_attributes
    if attrs & 0x400:
        raise OSError("State reparse point")
    # MAXIMUM_ALLOWED prevents propagation to descendants. Files need only ACL access.
    access = 0x02000000 if attrs & 0x10 else 0x00060000
    handle = kernel.CreateFileW(str(path), access, 7, None, 3, 0x02200000, None)
    if handle == w.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        result = adv.SetSecurityInfo(
            handle,
            1,
            4 | (0x80000000 if protected else 0x20000000),
            None,
            None,
            acl,
            None,
        )
        if result:
            raise c.WinError(result)
    finally:
        kernel.CloseHandle(handle)
    actual = describe(read(path))
    if actual != (protected, owners, aces):
        raise OSError(
            _verification_failure(
                (protected, owners, aces), actual, directory=bool(attrs & 0x10)
            )
        )
    return True


def restore_tree(original, published, *, max_entries=10000, timeout_seconds=30):
    """Use only while the original is retained and publication can still roll back."""
    original, published = pathlib.Path(original), pathlib.Path(published)
    deadline = time.monotonic() + timeout_seconds
    stack = [(original, published)]
    checked_count = changed = scanned = 0
    while stack:
        src, dst = stack.pop()
        if time.monotonic() > deadline or checked_count >= max_entries:
            raise OSError("State ACL verification budget exceeded")
        if (
            os.lstat(src).st_file_attributes & 0x400
            or os.lstat(dst).st_file_attributes & 0x400
        ):
            raise OSError("State reparse point")
        changed += apply(dst, read(src))
        checked_count += 1
        if src.is_dir():
            with os.scandir(src) as entries:
                for entry in entries:
                    scanned += 1
                    if scanned > max_entries or time.monotonic() > deadline:
                        raise OSError("State ACL scan budget exceeded")
                    child = dst / entry.name
                    if child.exists():
                        stack.append((pathlib.Path(entry.path), child))
                    if len(stack) + checked_count > max_entries:
                        raise OSError("State ACL entry budget exceeded")
    return {"checked": checked_count, "changed": changed}
