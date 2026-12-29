"""Protect original dirty Git hunks across normalized and sequential edits."""
from __future__ import annotations

import hashlib
from itertools import product
from pathlib import PurePosixPath
import posixpath
from types import SimpleNamespace

import pytest

from local_ai_hub import deterministic_search


ROOT = "/synthetic/project"
BASE = b"a=1\nb=2\ndirty=3\nc=4\n"
MULTI = b"a=1\ndirty1=2\nb1=3\nb2=4\ndirty2=5\nc=6\n"
MIXED = b"a=1\rb=2\ndirty=3\nc=4\n"


def _edit(old, new, path="value.py"):
    return {"path": path, "old": old, "new": new}


INSERT = _edit("a=1", "a=1\nx=10")
DELETE = _edit("a=1\nb=2", "a=1")
DIRTY = _edit("dirty=3", "dirty=30")
TAIL = _edit("c=4", "c=40")
CUMULATIVE = [_edit("a=1", "a=1\nx=10"),
              _edit("b1=3", "b1=3\ny=11\nz=12")]


def _receipt(monkeypatch, raw, hunks, edits, *, preview=True, owned=None, untracked=False):
    """Actual deterministic method with only virtual paths, Git and writes."""
    path = PurePosixPath(ROOT) / "value.py"
    memory = {path: raw}
    reads, writes, calls = [], [], []

    class VirtualPath(PurePosixPath):
        def resolve(self):
            return type(self)(posixpath.normpath(str(self)))

        def is_file(self):
            return self in memory

        def read_bytes(self):
            reads.append(self)
            return memory[self]

        def write_bytes(self, data):
            writes.append((self, data))
            memory[self] = data
            return len(data)

    def fake_git(argv, **kwargs):
        assert argv[:3] == ["git", "-C", ROOT] and argv[-2:] == ["--", "value.py"]
        stage = argv[3]
        calls.append(stage)
        if stage == "status":
            stdout = b"?? value.py\n" if untracked else b"" if hunks is None else b" M value.py\n"
        else:
            assert stage == "diff" and not untracked
            stdout = b"".join(f"@@ -{start},{end-start+1} +{start},{end-start+1} @@\n".encode()
                              for start, end in hunks)
        return SimpleNamespace(returncode=0, stdout=stdout, stderr=b"",
                               stdout_truncated=False, stderr_truncated=False)

    monkeypatch.setattr(deterministic_search, "Path", VirtualPath)
    monkeypatch.setattr(deterministic_search, "run_hidden", fake_git)
    monkeypatch.setattr(deterministic_search, "hidden_run_kwargs", lambda: {})
    result = deterministic_search.DeterministicSearchMixin.batch_replace(
        SimpleNamespace(_root=lambda root: root), ROOT, edits, dry_run=preview, owned_paths=owned,
    )
    assert calls == (["status"] if untracked or hunks is None else ["status", "diff"])
    return result, reads, writes, memory[path]


@pytest.mark.parametrize(
    ("raw", "hunks", "edits", "success", "preview", "owned", "untracked"),
    [
        pytest.param(BASE, [(3, 3)], [DIRTY], False, True, None, False, id="dirty-alone"),
        pytest.param(BASE, [(3, 3)], [INSERT, DIRTY], False, True, None, False, id="insert-before"),
        pytest.param(BASE, [(3, 3)], [DELETE, DIRTY], False, True, None, False, id="delete-before"),
        pytest.param(BASE.replace(b"\n", b"\r\n"), [(3, 3)],
                     [_edit("a=1\nb=2", "a=1\r\nx=10\r\ny=11\r\nb=2"), DIRTY],
                     False, True, None, False, id="crlf-multiline"),
        pytest.param(BASE, [(3, 3)], [_edit("b=2\n", "b=20\n")],
                     False, True, None, False, id="conservative-trailing-newline"),
        pytest.param(BASE, [(3, 3)], [DIRTY, INSERT], False, True, None, False, id="dirty-first"),
        pytest.param(BASE, [(3, 3)], [INSERT, TAIL], True, True, None, False, id="clean-insert-tail"),
        pytest.param(BASE, [(3, 3)], [DELETE, TAIL], True, True, None, False, id="clean-shifted-tail"),
        pytest.param(MULTI, [(2, 2), (5, 5)], [*CUMULATIVE, _edit("dirty1=2", "dirty1=20")],
                     False, True, None, False, id="cumulative-first-dirty"),
        pytest.param(MULTI, [(2, 2), (5, 5)], [*CUMULATIVE, _edit("dirty2=5", "dirty2=50")],
                     False, True, None, False, id="cumulative-second-dirty"),
        pytest.param(MULTI, [(2, 2), (5, 5)], [*CUMULATIVE, _edit("c=6", "c=60")],
                     True, True, None, False, id="cumulative-clean"),
        pytest.param(BASE, [(3, 3)], [INSERT, _edit("dirty=3", "dirty=30", "sub/../value.py")],
                     False, True, None, False, id="canonical-alias"),
        pytest.param(BASE, [(3, 3)], [INSERT, DIRTY], False, True, ["other.py"], False, id="unrelated-lease"),
        pytest.param(BASE, [(3, 3)], [INSERT, DIRTY], True, True, ["value.py"], False, id="exact-lease"),
        pytest.param(BASE, [], [INSERT], False, True, None, True, id="untracked"),
        pytest.param(BASE, [], [INSERT, DIRTY], True, True, ["value.py"], True, id="untracked-owned"),
        pytest.param(BASE, [(3, 3)], [INSERT, DIRTY], False, False, None, False, id="no-write-before-denial"),
        pytest.param(BASE.replace(b"\n", b"\r\n"), [(3, 3)], [DELETE, TAIL],
                     True, False, None, False, id="mock-commit-crlf"),
        pytest.param(MIXED, [(2, 2)], [DIRTY], False, True, None, False, id="mixed-single-dirty"),
        pytest.param(MIXED, [(2, 2)], [_edit("b=2", "b=20")], True, True, None, False, id="mixed-clean-subline"),
        pytest.param(MIXED, [(1, 1)], [_edit("a=1", "a=10")], False, True, None, False, id="physical-dirty-first-subline"),
        pytest.param(MIXED, [(1, 1)], [_edit("b=2", "b=20")], False, True, None, False, id="physical-dirty-second-subline"),
        pytest.param(b"a=1\rb=2\rc=3\r", [(1, 1)], [_edit("c=3", "c=30")],
                     False, True, None, False, id="cr-only-physical-line"),
        pytest.param(MIXED, [(2, 2)], [_edit("b=2", "b=2\nx=10"), DIRTY],
                     False, True, None, False, id="mixed-then-shift"),
        pytest.param(MIXED, [(2, 2)], [_edit("b=2", "b=2\nx=10"), TAIL],
                     True, True, None, False, id="mixed-then-clean-tail"),
        pytest.param(b"a=1\nd1=2\rd2=3\nd3=4\nc=5\n", [(2, 3)], [_edit("d3=4", "d3=40")],
                     False, True, None, False, id="dirty-range-spans-cr"),
        pytest.param(b"a=1\r\ndirty=2\r\nc=3\r\n", [(2, 2)], [_edit("c=3", "c=30")],
                     True, True, None, False, id="ordinary-crlf"),
        pytest.param(b"dirty=1\r\na=2\rb=3\r\nc=4\r\n", [(1, 1)], [_edit("b=3", "b=30")],
                     True, True, None, False, id="cr-after-dirty"),
        pytest.param(b"a=1\nb=2\n", [(99, 99)], [_edit("b=2", "b=20")],
                     False, True, None, False, id="out-of-range-lf"),
        pytest.param(MIXED, [(99, 99)], [_edit("b=2", "b=20")],
                     False, True, None, False, id="out-of-range-cr"),
        pytest.param(MIXED, [(99, 99)], [_edit("b=2", "b=20")],
                     True, True, ["value.py"], False, id="out-of-range-exact-lease"),
        pytest.param(MIXED, [(2, 2)], [DIRTY], True, True, ["value.py"], False, id="mixed-dirty-exact-lease"),
    ],
)
def test_original_dirty_provenance(monkeypatch, raw, hunks, edits, success, preview, owned, untracked):
    result, reads, writes, after = _receipt(
        monkeypatch, raw, hunks, edits, preview=preview, owned=owned, untracked=untracked,
    )
    assert result["success"] is success
    if not success:
        assert result["status_code"] == 409 and result["error_code"] == "batch_replace_dirty_hunk_conflict"
        assert result["applied"] is False and result["terminal"] is True and result["retryable"] is False
        assert not writes and after == raw and len(reads) == 1
    elif preview:
        assert result["applied"] is False and result["dry_run"] is True
        assert result["edits_count"] == len(edits)
        assert not writes and after == raw and len(reads) == 1
    else:
        assert result["applied"] is True and result["edits_count"] == len(edits)
        assert len(writes) == 1 and len(reads) == 2
        assert after == b"a=1\r\ndirty=3\r\nc=40\r\n"
        assert result["sha256"]["value.py"] == hashlib.sha256(after).hexdigest()


def test_physical_to_normalized_ranges_match_independent_split_oracle():
    # Exhaustive small strings; independent split-based oracle does not share
    # the implementation's endpoint walk or bounds storage.
    def oracle(source, hunks):
        pieces = source.split("\n")
        if source.endswith("\n"):
            pieces.pop()
        if not pieces:
            pieces = [""]
        bounds = []
        cursor = 1
        for index, piece in enumerate(pieces):
            has_lf = index < len(pieces) - 1 or source.endswith("\n")
            if has_lf and piece.endswith("\r"):
                piece = piece[:-1]
            last = cursor + piece.count("\r")
            bounds.append((cursor, last))
            cursor = last + 1
        if any(start < 1 or end < start or end > len(bounds) for start, end in hunks):
            return [(1, 2**31 - 1)]
        return [(bounds[start-1][0], bounds[end-1][1]) for start, end in hunks]

    for size in range(8):
        for chars in product("a\r\n", repeat=size):
            source = "".join(chars)
            maximum = source.count("\n") + 2
            for start in range(maximum + 1):
                for end in range(start - 1, maximum + 1):
                    hunks = [(start, end)]
                    assert deterministic_search._normalized_git_hunk_ranges(source, hunks) == oracle(source, hunks)



@pytest.mark.parametrize("preview", [True, False])
@pytest.mark.parametrize(
    ("raw", "hunks", "edits"),
    [
        pytest.param(b"a=1\rb=2\rc=3\ndirty=4\nz=5\n", [(2, 2)],
                     [_edit("b=2", "\nb=2"), _edit("c=3", "c=30")], id="insert-lf-after-lone-cr"),
        pytest.param(b"a=1\rb=2\nc=3\ndirty=4\n", [(3, 3)],
                     [_edit("b=2", ""), _edit("c=3", "c=30")], id="deletion-joins-cr-lf"),
        pytest.param(b"a=1\rX\nb=2\n", None, [_edit("X", "")], id="clean-deletion-joins-cr-lf"),
    ],
)
def test_raw_logical_splice_divergence_refuses_before_write(monkeypatch, preview, raw, hunks, edits):
    result, reads, writes, after = _receipt(monkeypatch, raw, hunks, edits, preview=preview)
    assert result["success"] is False and result["status_code"] == 422
    assert result["error_code"] == "batch_replace_source_newline_conflict"
    assert result["applied"] is False and result["operation_not_started"] is True
    assert result["terminal"] is True and result["retryable"] is False
    assert reads and len(reads) == 1 and not writes and after == raw


@pytest.mark.parametrize(
    ("raw", "hunks", "edits", "expected"),
    [
        pytest.param(MIXED, [(2, 2)], [_edit("b=2", "b=20"), TAIL],
                     b"a=1\rb=20\ndirty=3\nc=40\n", id="valid-mixed-replace"),
        pytest.param(MIXED, [(2, 2)], [_edit("b=2", "b=2\nx=10"), TAIL],
                     b"a=1\rb=2\nx=10\ndirty=3\nc=40\n", id="valid-mixed-insert"),
        pytest.param(BASE.replace(b"\n", b"\r\n"), [(3, 3)], [_edit("b=2", "\nb=2"), TAIL],
                     b"a=1\r\n\r\nb=2\r\ndirty=3\r\nc=40\r\n", id="valid-crlf-leading-lf"),
    ],
)
def test_valid_raw_logical_splices_keep_exact_bytes(monkeypatch, raw, hunks, edits, expected):
    result, reads, writes, after = _receipt(monkeypatch, raw, hunks, edits, preview=False)
    assert result["success"] is True and result["applied"] is True
    assert len(reads) == 2 and len(writes) == 1 and after == expected
    assert result["sha256"]["value.py"] == hashlib.sha256(expected).hexdigest()



def test_splice_boundary_predicate_matches_full_normalization_oracle():
    # Normalization depends only on CR/LF boundaries, all other characters
    # are ordinary units. Exhaust every nonempty span in small raw strings,
    # including empty replacements and both native newline encodings.
    def normalize(text):
        return text.replace("\r\n", "\n").replace("\r", "\n")

    replacements = {normalize("".join(chars))
                    for size in range(5) for chars in product("a\r\n", repeat=size)}
    for size in range(7):
        for chars in product("a\r\n", repeat=size):
            source = "".join(chars)
            logical = normalize(source)
            newline = deterministic_search._source_newlines(source)
            for start in range(len(logical)):
                raw_start = deterministic_search._source_offset(source, start)
                for end in range(start + 1, len(logical) + 1):
                    raw_end = deterministic_search._source_offset(source, end)
                    prefix, suffix = source[:raw_start], source[raw_end:]
                    assert normalize(prefix) == logical[:start]
                    assert normalize(suffix) == logical[end:]
                    for replacement in replacements:
                        encoded = replacement.replace("\n", newline)
                        assert normalize(encoded) == replacement
                        mismatch = normalize(prefix + encoded + suffix) != (
                            logical[:start] + replacement + logical[end:]
                        )
                        assert deterministic_search._splice_collapses_newline(
                            source, raw_start, raw_end, encoded,
                        ) == mismatch
