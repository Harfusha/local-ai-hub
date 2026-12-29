"""One actual bounded Git inventory path with synthetic NUL streams only."""
from __future__ import annotations

import fnmatch
import io
import ntpath
from pathlib import Path
import random
import subprocess
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from local_ai_hub import repo_tools_inventory as inventory
from local_ai_hub.operation_contracts import validate_operation_output
from local_ai_hub.repo_tools_files import RepoToolsFilesMixin
from local_ai_hub.repo_tools_models import GitFileInventory

ROOT = Path('/synthetic-only-repository').absolute()


class FakeProcess:
    pid = 1

    def __init__(self, rows, mode):
        self.stdout = io.BytesIO(b''.join(row + b'\0' for row in rows))
        self.mode = mode
        if mode == 'io':
            self.stdout.read = lambda *_: (_ for _ in ()).throw(OSError('fixture'))

    def poll(self):
        return 0

    def wait(self, **kwargs):
        if self.mode == 'timeout':
            raise subprocess.TimeoutExpired('fixture', 1)
        return 0


class FakeRepo:
    _apply_git_status_changes = staticmethod(inventory.RepoToolsInventoryMixin._apply_git_status_changes)

    def __init__(self, rows, limit=8000, mode=None):
        self.rows = [row.encode('utf-8', errors='surrogateescape') if isinstance(row, str) else row for row in rows]
        self.mode = mode
        self.prefer_git = True
        self.max_files = limit
        self.max_file_bytes = 1_000_000
        self.git_files_timeout = 20
        self.git_files_cache_ttl = 100
        self.git_files_slow_cooldown = 10
        self._git_files_lock = threading.RLock()
        self._git_files_cache = {}
        self._git_files_slow_until = {}
        self._git_files_flights = {}
        self._git_stats = dict(file_list_hits=0, file_list_misses=0, file_list_timeouts=0, file_list_coalesced=0)
        self.calls = []
        self.head_calls = 0
        self.delta_calls = 0
        self.changes = []
        self.head = 'a' * 40
        self.last_inventory = None
        self.lstat_calls = []
        self.terminations = []
        self.ignored = set()
        self.unsafe = set()
        self.missing = set()
        self.unavailable = set()
        self.oversized = set()

    def popen(self, command, **kwargs):
        self.calls.append(command)
        assert command == ['git', '-C', str(ROOT), 'ls-files', '-co', '--exclude-standard', '-z']
        return FakeProcess(self.rows, self.mode)

    def _git_head_revision(self, *args, **kwargs):
        self.head_calls += 1
        return self.head

    def _git_status_changes(self, *args, **kwargs):
        self.delta_calls += 1
        return self.changes

    def _root(self, root):
        assert root == str(ROOT)
        return ROOT

    def _is_ignored_relative_path(self, path):
        return path.as_posix() in self.ignored

    def _inventory_path_safe(self, base, path):
        return path.relative_to(base).as_posix() not in self.unsafe

    def lstat(self, path):
        rel = path.relative_to(ROOT).as_posix()
        self.lstat_calls.append(rel)
        if rel in self.missing:
            raise FileNotFoundError(rel)
        if rel in self.unavailable:
            raise PermissionError(rel)
        return SimpleNamespace(st_size=1_000_001 if rel in self.oversized else 3)

    def _iter_files_with_stat(self, *args, **kwargs):
        raise AssertionError('unexpected fallback')

    def _git_files(self, *args, **kwargs):
        self.last_inventory = inventory.RepoToolsInventoryMixin._git_files(self, *args, **kwargs)
        return self.last_inventory

    def find(self, pattern='*', limit=100, offset=0):
        with (patch.object(inventory, 'popen_managed', self.popen),
              patch.object(inventory, 'terminate_tree', lambda *a, **k: self.terminations.append(a)),
              patch.object(Path, 'exists', lambda p: p == ROOT / '.git'),
              patch.object(Path, 'resolve', lambda p, **kw: p),
              patch.object(Path, 'lstat', lambda p: self.lstat(p))):
            return RepoToolsFilesMixin.find_files(self, str(ROOT), pattern, limit, offset)


def large_rows():
    return [f'a/{i:05d}.md' for i in range(9000)] + ['z/A.PY', 'z/sub/target.py', 'z/A.PY']


def assert_retention_limit(result, scope):
    assert result['status_code'] == 422 and result['error_code'] == 'repository_inventory_retention_limit'
    assert result['inventory_scope'] == scope
    assert result['terminal'] is True and result['retryable'] is False
    assert 'more selective pattern' in result['error'] and 'infer absence' in result['error']
    assert not {'files', 'total_matches', 'has_more'} & result.keys()
    assert validate_operation_output('local_ai_repo', 'find_files', result) is None


def test_selective_late_matches_are_complete_but_not_whole_root_cache():
    repo = FakeRepo(large_rows())
    result = repo.find('*.py')
    assert result['success'] is True and result['files'] == ['z/A.PY', 'z/sub/target.py']
    assert result['total_matches'] == 2 and result['has_more'] is False
    assert repo.lstat_calls == ['z/A.PY', 'z/sub/target.py'] and len(repo.calls) == 1
    assert repo.last_inventory.scope_pattern == '*.py' and not repo._git_files_cache
    assert repo.head_calls == 1  # only existing head-before; no scoped root certification
    assert_retention_limit(repo.find('*'), 'root')
    assert len(repo.calls) == 2 and not repo._git_files_cache
    assert repo.find('target.py')['files'] == ['z/sub/target.py'] and len(repo.calls) == 3
    assert repo.find('does-not-exist.py')['total_matches'] == 0 and len(repo.calls) == 4
    assert_retention_limit(repo.find('*.md'), 'pattern')
    assert len(repo.calls) == 5


def test_scoped_pagination_preserves_exact_case_order_and_total():
    repo = FakeRepo(large_rows())
    first = repo.find(' *.PY ', 1, 0)
    second = repo.find('*.py', 1, 1)
    assert first['files'] == ['z/A.PY'] and first['has_more'] is True and first['pattern'] == '*.PY'
    assert second['files'] == ['z/sub/target.py'] and second['total_matches'] == first['total_matches'] == 2
    assert second['has_more'] is False and len(repo.calls) == 2


@pytest.mark.parametrize('seed', range(24))
def test_first_unique_overflow_preserves_previously_seen_late_matches(seed):
    rows = ['Z/early.PY', 'Z/name.TXT', 'm/b.txt', 'a/later.PY', 'a/a.txt', 'q/late.Py', 'a/later.PY']
    random.Random(seed).shuffle(rows)
    repo = FakeRepo(rows, limit=3)
    result = repo.find('*.py')
    assert result['success'] is True and result['files'] == ['Z/early.PY', 'a/later.PY', 'q/late.Py']
    assert result['total_matches'] == 3 and len(repo.calls) == 1


def test_relative_basename_and_lexical_path_normalization_match_exactly():
    rows = ['Z/early.PY', 'q/sub/late.Py', 'x//target.py', 'x/./name.py', 'x\\tail.py']
    assert FakeRepo(rows, limit=3).find('Z/*.PY')['files'] == ['Z/early.PY']
    assert FakeRepo(rows, limit=3).find('late.py')['files'] == ['q/sub/late.Py']
    assert FakeRepo(rows, limit=3).find('x/*.py')['files'] == ['x/name.py', 'x/target.py', 'x/tail.py']


def test_existing_matching_file_admission_and_metadata_unknown_preserved():
    rows = ['Z/early.PY', 'q/late.Py', 'a/later.PY', 'a/x.txt', 'b/y.txt']
    repo = FakeRepo(rows, limit=3)
    repo.ignored = {'Z/early.PY'}
    repo.unsafe = {'q/late.Py'}
    repo.oversized = {'a/later.PY'}
    assert repo.find('*.py')['total_matches'] == 0 and len(repo.lstat_calls) == 3
    repo = FakeRepo(rows, limit=3)
    repo.missing = {'q/late.Py'}
    assert repo.find('*.py')['files'] == ['Z/early.PY', 'a/later.PY']
    repo = FakeRepo(rows, limit=3)
    repo.unavailable = {'q/late.Py'}
    result = repo.find('*.py')
    assert result['status_code'] == 503 and result['error_code'] == 'repository_match_metadata_unavailable'
    assert 'files' not in result and len(repo.calls) == 1


@pytest.mark.parametrize('pattern', ['missing.py', '*.py', '*'])
@pytest.mark.parametrize('bound', ['MAX_EXACT_GIT_PATHS', 'MAX_EXACT_GIT_PATH_BYTES'])
def test_raw_bound_never_becomes_a_match_retention_or_empty_result(pattern, bound):
    repo = FakeRepo(large_rows(), limit=3)
    with patch.object(inventory, bound, 6 if bound.endswith('PATHS') else 55):
        result = repo.find(pattern)
    assert result['status_code'] == 422 and result['error_code'] == 'repository_inventory_incomplete'
    assert repo.last_inventory.limit_reason == 'raw_scan' and len(repo.calls) == 1
    assert not repo.lstat_calls and 'files' not in result


def test_actual_hard_raw_path_count_counts_duplicate_names():
    repo = FakeRepo([b'a.txt'] * inventory.MAX_EXACT_GIT_PATHS + [b'z.py'], limit=3)
    result = repo.find('missing.py')
    assert result['error_code'] == 'repository_inventory_incomplete' and repo.last_inventory.limit_reason == 'raw_scan'
    assert len(repo.calls) == 1 and not repo.lstat_calls


def test_actual_hard_raw_byte_count_counts_duplicate_names():
    row = b'a' * 2040 + b'.md'
    repo = FakeRepo([row] * (inventory.MAX_EXACT_GIT_PATH_BYTES // (len(row) + 1) + 1), limit=3)
    result = repo.find('missing.py')
    assert result['error_code'] == 'repository_inventory_incomplete' and repo.last_inventory.limit_reason == 'raw_scan'
    assert len(repo.calls) == 1 and not repo.lstat_calls


@pytest.mark.parametrize('mode', ['io', 'timeout'])
def test_existing_cooldown_no_second_stream(mode):
    repo = FakeRepo(large_rows(), mode=mode)
    assert repo.find('*.py')['error_code'] == 'repository_inventory_unavailable' and len(repo.calls) == 1
    assert repo.find('*.py')['error_code'] == 'repository_inventory_unavailable' and len(repo.calls) == 1


def test_small_complete_root_cache_and_actual_delta_remain_whole_root():
    repo = FakeRepo(['y.txt', 'x.py', 'z.md', 'x.py'], limit=3)
    assert repo.find('*.py')['files'] == ['x.py'] and repo.last_inventory.scope_pattern is None
    assert repo._git_files_cache[str(ROOT)][1] == ('x.py', 'y.txt', 'z.md') and len(repo.calls) == 1
    assert repo.find('*.md')['files'] == ['z.md'] and len(repo.calls) == 1 and repo.delta_calls == 1
    repo.changes = [('??', 'later.py')]
    result = repo.find('*.py')
    assert result['files'] == ['later.py', 'x.py'] and len(repo.calls) == 1
    assert repo.last_inventory.scope_pattern == '*.py'
    assert repo._git_files_cache[str(ROOT)][1] == ('later.py', 'x.py', 'y.txt', 'z.md')
    assert_retention_limit(repo.find('*'), 'root')
    assert len(repo.calls) == 1


def test_cached_selection_cannot_turn_oversized_raw_paths_or_late_deadline_into_success():
    paths = ('a' * 30 + '.md', 'b' * 30 + '.md', 'z.py')
    for pattern in ('*', '*.py'):
        with patch.object(inventory, 'MAX_EXACT_GIT_PATH_BYTES', 60):
            result = inventory._project_cached_git_inventory(ROOT, paths, 2, pattern, None)
        assert result.complete is False and result.limit_reason == 'raw_scan'
        result = inventory._project_cached_git_inventory(ROOT, paths, 2, pattern, time.monotonic() - 1)
        assert result.complete is False and result.limit_reason == 'raw_scan'


def test_cold_scoped_overflow_invalidates_unrecertified_full_cache():
    repo = FakeRepo(large_rows(), limit=3)
    repo._git_files_cache[str(ROOT)] = (time.monotonic(), ('old.py',), 'b' * 40)
    assert repo.find('*.py')['files'] == ['z/A.PY', 'z/sub/target.py']
    assert len(repo.calls) == 1 and repo.delta_calls == 1 and repo.head_calls == 2
    assert not repo._git_files_cache
    assert_retention_limit(repo.find('*'), 'root')
    assert len(repo.calls) == 2


def test_foreign_scope_never_renders_and_zero_retention_keeps_old_failure():
    repo = FakeRepo(['a.py'], limit=1)
    foreign = GitFileInventory([ROOT / 'a.py'], complete=True, scope_pattern='*.txt')
    repo._git_files = lambda *a, **kw: foreign
    assert repo.find('*.py')['error_code'] == 'repository_inventory_incomplete' and not repo.lstat_calls
    zero = FakeRepo(['a.md'], limit=0)
    assert zero.find('missing.py')['error_code'] == 'repository_inventory_incomplete'


def test_cold_conversion_finishing_after_deadline_is_not_complete_or_reterminated():
    repo = FakeRepo(large_rows(), limit=3)
    started = time.monotonic()
    offset = 0
    original_finish = inventory._FindFilesRetention.finish

    def finish(self):
        nonlocal offset
        result = original_finish(self)
        offset = 100
        return result

    with (patch.object(inventory._FindFilesRetention, 'finish', finish),
          patch.object(inventory.time, 'monotonic', lambda: started + offset)):
        result = repo.find('*.py')
    assert result['error_code'] == 'repository_inventory_incomplete'
    assert repo.last_inventory.limit_reason == 'raw_scan' and not repo.last_inventory.complete
    assert len(repo.calls) == 1 and not repo.terminations and not repo.lstat_calls



@pytest.mark.parametrize('pattern', [
    '*.py', '*.PY', 'src/*.py', r'src\*.py', 'SRC/*/*.PY', r'src\sub\*.PY',
    'src/[a-z].txt', r'src\[a-z].txt', 'src/bracket[[]1].py', r'src\bracket[[]1].py',
    '*.md', 'missing.py', '*', 'src/**', r'SRC\sub/*.PY', r' SRC\*.PY ',
])
def test_normalized_find_files_globs_match_windows_semantics_without_rewriting_receipt(pattern):
    rows = ['src/app.py', 'src/sub/FILE.PY', 'SRC/a.txt', 'x/readme.md', 'root.py', 'src/bracket[1].py']
    cleaned = pattern.strip()
    expected_pattern = ntpath.normcase(cleaned.lower())
    expected = sorted(rel for rel in rows if any(
        fnmatch.fnmatchcase(ntpath.normcase(value.lower()), expected_pattern)
        for value in (rel, ntpath.basename(rel))
    ))
    repo = FakeRepo(rows, limit=20)
    result = repo.find(pattern)
    assert result['success'] is True and result['files'] == expected
    assert result['pattern'] == cleaned and result['total_matches'] == len(expected)
    assert result['has_more'] is False and len(repo.calls) == 1
    assert validate_operation_output('local_ai_repo', 'find_files', result) is None


def test_backslash_query_cold_scope_preserves_exact_raw_receipt_and_canonical_selector():
    repo = FakeRepo(['a.md', 'b.txt', 'z.md', 'src/Target.PY'], limit=2)
    raw = r' SRC\*.PY '
    result = repo.find(raw)
    assert result['success'] is True and result['files'] == ['src/Target.PY']
    assert result['pattern'] == raw.strip() and repo.last_inventory.scope_pattern == 'src/*.py'
    assert repo.lstat_calls == ['src/Target.PY'] and len(repo.calls) == 1
    assert not repo._git_files_cache
    slash = repo.find('src/*.py')
    assert slash['files'] == result['files'] and slash['pattern'] == 'src/*.py'
    assert repo.last_inventory.scope_pattern == 'src/*.py' and len(repo.calls) == 2
    assert not repo._git_files_cache


def test_backslash_query_reuses_complete_full_cache_delta_without_pattern_cache_pollution():
    repo = FakeRepo(['a.md', 'b.txt'], limit=2)
    assert repo.find('*')['files'] == ['a.md', 'b.txt'] and len(repo.calls) == 1
    repo.changes = [('??', 'z.md'), ('??', 'src/Target.PY')]
    result = repo.find(r'src\*.py')
    assert result['success'] is True and result['files'] == ['src/Target.PY']
    assert result['pattern'] == r'src\*.py' and repo.last_inventory.scope_pattern == 'src/*.py'
    assert repo._git_files_cache[str(ROOT)][1] == ('a.md', 'b.txt', 'src/Target.PY', 'z.md')
    assert len(repo.calls) == 1 and repo.delta_calls == 1
    assert repo.find('src/*.py')['files'] == result['files'] and len(repo.calls) == 1
    assert repo.delta_calls == 2


@pytest.mark.parametrize('bound', ['MAX_EXACT_GIT_PATHS', 'MAX_EXACT_GIT_PATH_BYTES'])
def test_backslash_glob_cannot_bypass_raw_inventory_limits(bound):
    repo = FakeRepo(large_rows(), limit=3)
    with patch.object(inventory, bound, 6 if bound.endswith('PATHS') else 55):
        result = repo.find(r'z\*.py')
    assert result['error_code'] == 'repository_inventory_incomplete'
    assert repo.last_inventory.limit_reason == 'raw_scan' and not repo.last_inventory.complete
    assert len(repo.calls) == 1 and not repo.lstat_calls and not repo._git_files_cache


def test_backslash_glob_uses_same_normalized_matcher_on_existing_fallback():
    repo = FakeRepo([])
    repo._git_files = lambda *a, **kw: None
    repo._iter_files_with_stat = lambda *a, **kw: iter([
        (ROOT / 'src/Target.PY', None), (ROOT / 'README.md', None),
    ])
    result = repo.find(r'src\*.py')
    assert result['success'] is True and result['files'] == ['src/Target.PY']
    assert result['pattern'] == r'src\*.py' and not repo.calls and not repo.lstat_calls
