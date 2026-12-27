import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from local_ai_hub import project_config as pc
from local_ai_hub.repo_tools_search_backend import RepoToolsSearchBackendMixin
from test_preprocess_inventory_project_policy_drift import _prep, _row, _refs, _assert_wait

OLD = 'exclude_paths = ["private/**"]\n'
NEW = 'exclude_paths = ["publicx/**"]\n'


def _same_stat_write(path, text):
    before = path.stat()
    path.write_text(text, encoding='utf-8')
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    assert (after.st_mtime_ns, after.st_size) == (before.st_mtime_ns, before.st_size)
    return before, after


@pytest.mark.parametrize('name', ['.local-ai.toml', '.local-ai.worktree.toml'])
def test_same_size_restored_mtime_policy_is_never_reused(tmp_path, name):
    root = tmp_path / 'repo'; root.mkdir(); file = root / name
    file.write_text(OLD, encoding='utf-8')
    state = tmp_path / 'state'
    prior = pc.resolve_project_context(root, state)
    before, after = _same_stat_write(file, NEW)
    assert before.st_ino == after.st_ino
    assert not prior.config_is_current()
    current = pc.resolve_project_context(root, state)
    assert current.settings.exclude_paths == ('publicx/**',)
    assert current.config_digest != prior.config_digest
    assert current.config_is_current()
    assert pc.resolve_project_context(root, state) is current


def test_same_stat_atomic_replacement_is_detected(tmp_path):
    root = tmp_path / 'repo'; root.mkdir(); file = root / '.local-ai.toml'
    file.write_text(OLD, encoding='utf-8')
    prior = pc.resolve_project_context(root, tmp_path / 'state')
    old = file.stat(); other = root / 'replacement.tmp'; other.write_text(NEW, encoding='utf-8')
    os.utime(other, ns=(old.st_atime_ns, old.st_mtime_ns)); os.replace(other, file)
    now = file.stat(); assert (now.st_size, now.st_mtime_ns) == (old.st_size, old.st_mtime_ns)
    assert now.st_ino != old.st_ino
    assert not prior.config_is_current()
    assert pc.resolve_project_context(root, tmp_path / 'state').settings.exclude_paths == ('publicx/**',)


def test_contained_symlink_target_edit_and_foreign_redirect(tmp_path):
    root = tmp_path / 'repo'; root.mkdir(); file = root / '.local-ai.toml'; target = root / 'policy.toml'
    target.write_text(OLD, encoding='utf-8'); file.symlink_to(target)
    state = tmp_path / 'state'; prior = pc.resolve_project_context(root, state)
    assert prior.resolution.error_codes == () and prior.settings.exclude_paths == ('private/**',)
    _same_stat_write(target, NEW)
    assert not prior.config_is_current()
    current = pc.resolve_project_context(root, state)
    assert current.settings.exclude_paths == ('publicx/**',)
    outside = tmp_path / 'outside.toml'; outside.write_text(OLD, encoding='utf-8')
    before = target.stat(); os.utime(outside, ns=(before.st_atime_ns, before.st_mtime_ns))
    file.unlink(); file.symlink_to(outside)
    assert not current.config_is_current()
    rejected = pc.resolve_project_context(root, state)
    assert rejected.resolution.error_codes == ('unsafe_config_path',)
    assert rejected.coordination_id is None


def test_dangling_config_is_not_confirmed_absent(tmp_path):
    root = tmp_path / 'repo'; root.mkdir(); state = tmp_path / 'state'; file = root / '.local-ai.toml'
    before = pc.resolve_project_context(root, state)
    assert before.config_is_current()
    file.symlink_to(root / 'missing.toml')
    assert not before.config_is_current()
    rejected = pc.resolve_project_context(root, state)
    assert rejected.resolution.error_codes == ('unsafe_config_path',)
    assert not rejected.config_is_current() and rejected.coordination_id is None


def test_unreadable_never_equals_missing_or_reuses_default(tmp_path, monkeypatch):
    root = tmp_path / 'repo'; root.mkdir(); state = tmp_path / 'state'; file = root / '.local-ai.toml'
    prior = pc.resolve_project_context(root, state)
    assert prior.config_is_current()
    lstat = Path.lstat; stat_method = Path.stat
    def no_lstat(path, *args, **kwargs):
        if path == file: raise PermissionError('synthetic unavailable')
        return lstat(path, *args, **kwargs)
    def no_stat(path, *args, **kwargs):
        if path == file: raise PermissionError('synthetic unavailable')
        return stat_method(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'lstat', no_lstat)
    monkeypatch.setattr(Path, 'stat', no_stat)
    assert not prior.config_is_current()
    first = pc.resolve_project_context(root, state); second = pc.resolve_project_context(root, state)
    assert first is not prior and first is not second
    assert first.resolution.error_codes == second.resolution.error_codes == ('unsafe_config_path',)
    assert not first.config_is_current()


def test_post_parse_same_stat_drift_is_not_published(tmp_path, monkeypatch):
    root = tmp_path / 'repo'; root.mkdir(); file = root / '.local-ai.toml'
    file.write_text(OLD, encoding='utf-8'); state = tmp_path / 'state'; reader = pc._read_layer
    def read_then_replace(safe):
        result = reader(safe); _same_stat_write(file, NEW); return result
    monkeypatch.setattr(pc, '_read_layer', read_then_replace)
    result = pc.resolve_project_context(root, state)
    assert result.resolution.error_codes == ('config_changed',)
    assert result.coordination_id is None and not result.config_is_current()
    monkeypatch.setattr(pc, '_read_layer', reader)
    current = pc.resolve_project_context(root, state)
    assert current.resolution.error_codes == () and current.settings.exclude_paths == ('publicx/**',)
    assert pc.resolve_project_context(root, state) is current


def test_warm_missing_and_valid_config_reuse_no_parse_or_git(tmp_path, monkeypatch):
    root = tmp_path / 'repo'; root.mkdir(); state = tmp_path / 'state'
    file = root / '.local-ai.toml'; file.write_text(OLD, encoding='utf-8')
    current = pc.resolve_project_context(root, state)
    monkeypatch.setattr(pc, '_resolve_project_config', lambda *a, **k: pytest.fail('warm TOML parse'))
    monkeypatch.setattr(pc, '_git_common_dir', lambda *a, **k: pytest.fail('warm Git probe'))
    for _ in range(50):
        assert pc.resolve_project_context(root, state) is current
        assert current.config_is_current()


def test_unavailable_native_change_identity_is_fresh_but_uncached(tmp_path, monkeypatch):
    root = tmp_path / 'repo'; root.mkdir(); file = root / '.local-ai.toml'; file.write_text(OLD, encoding='utf-8')
    state = tmp_path / 'state'; original = pc._config_file_change_time
    monkeypatch.setattr(pc, '_config_file_change_time', lambda p, i: None if p == file else original(p, i))
    first = pc.resolve_project_context(root, state); second = pc.resolve_project_context(root, state)
    assert first.resolution.error_codes == second.resolution.error_codes == ()
    assert first is not second and not first.config_is_current() and not second.config_is_current()
    _same_stat_write(file, NEW)
    assert pc.resolve_project_context(root, state).settings.exclude_paths == ('publicx/**',)


def test_windows_regular_file_identity_consumes_native_reader_value(tmp_path, monkeypatch):
    file = tmp_path / '.local-ai.toml'; file.write_text(OLD, encoding='utf-8'); info = file.stat()
    monkeypatch.setattr(pc, 'os', SimpleNamespace(name='nt'))
    seen=[]
    monkeypatch.setattr(RepoToolsSearchBackendMixin, '_windows_change_time', staticmethod(lambda p: seen.append(p) or 133801234560000000))
    assert pc._config_file_change_time(file, info) == 133801234560000000
    assert seen == [file]
    for bad in (None, 0, -1, True):
        monkeypatch.setattr(RepoToolsSearchBackendMixin, '_windows_change_time', staticmethod(lambda p: bad))
        assert pc._config_file_change_time(file, info) is None
    # A Git directory is metadata identity only; no file API/read/hash is needed.
    monkeypatch.setattr(RepoToolsSearchBackendMixin, '_windows_change_time', staticmethod(lambda p: pytest.fail('directory native handle')))
    assert pc._config_file_change_time(tmp_path, tmp_path.stat()) == tmp_path.stat().st_ctime_ns


def test_same_stat_inventory_drift_defers_before_ref_mutation(tmp_path, monkeypatch):
    root, prep = _prep(tmp_path)
    try:
        previous = root / '.local-ai.toml'; previous.write_text(NEW, encoding='utf-8')
        api, context = prep._project_config_context(str(root))
        assert context.settings.exclude_paths == ('publicx/**',)
        prior = _row(prep, root); original = prep.repo_tools.file_inventory
        def scan(*a, **k):
            result = original(*a, **k); _same_stat_write(previous, OLD); return result
        monkeypatch.setattr(prep.repo_tools, 'file_inventory', scan)
        assert not prep._step_inventory(prior)
        _assert_wait(prep, root, 'project_policy_changed_during_inventory')
        monkeypatch.setattr(prep.repo_tools, 'file_inventory', original)
        assert prep._step_inventory(_row(prep, root))
        assert [ref['path'] for ref in _refs(prep, root)] == ['public.py']
    finally: prep.close()


def test_actual_git_common_policy_same_stat_and_warm_reuse(tmp_path, monkeypatch):
    root = tmp_path / 'repo'; root.mkdir(); state = tmp_path / 'state'
    subprocess.run(['git', 'init', '-q', str(root)], check=True, capture_output=True)
    common = root / '.git'; assert pc._git_common_dir(root) == common
    file = common / 'info' / 'local-ai.toml'; file.write_text(OLD, encoding='utf-8')
    prior = pc.resolve_project_context(root, state)
    assert prior.resolution.active_sources == ('defaults', 'git_common')
    assert prior.config_is_current()
    _same_stat_write(file, NEW)
    assert not prior.config_is_current()
    current = pc.resolve_project_context(root, state)
    assert current.settings.exclude_paths == ('publicx/**',)
    assert current.config_digest != prior.config_digest
    monkeypatch.setattr(pc, '_resolve_project_config', lambda *a, **k: pytest.fail('warm TOML parse'))
    monkeypatch.setattr(pc, '_git_common_dir', lambda *a, **k: pytest.fail('warm Git probe'))
    for _ in range(50):
        assert pc.resolve_project_context(root, state) is current
