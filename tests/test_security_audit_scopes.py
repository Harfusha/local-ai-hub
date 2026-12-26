from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.repo_tools import RepositoryTools


def test_php_audit_scans_requested_subtree_independently(tmp_path):
    src = tmp_path / 'src'
    security = src / 'Services' / 'Security'
    security.mkdir(parents=True)
    (src / 'index.php').write_text('<?php\n$value = 1;\n', encoding='utf-8')
    (security / 'one.php').write_text('<?php\n$value = 1;\n', encoding='utf-8')
    (security / 'two.php').write_text('<?php\n$value = 2;\n', encoding='utf-8')
    (security / 'notes.txt').write_text('documentation', encoding='utf-8')
    engine = DeterministicEngine({}, RepositoryTools({'rag': {'extensions': ['.py']}}))

    for root, count in ((src, 3), (security, 2)):
        result = engine.security_audit(str(root))
        assert result['scanned_files'] == count
        assert result['scan_complete'] is True
        assert result['is_clean'] is True
        assert result['out_of_scope_files'] == 1


def test_unsupported_source_is_not_clean_or_complete(tmp_path):
    (tmp_path / 'app.php').write_text('<?php\n$value = 1;\n', encoding='utf-8')
    (tmp_path / 'app.java').write_text('class App {}', encoding='utf-8')
    engine = DeterministicEngine({}, RepositoryTools({'rag': {'extensions': ['.py']}}))
    result = engine.security_audit(str(tmp_path))
    assert result['scanned_files'] == 1
    assert result['unsupported_file_types'] == {'.java': 1}
    assert result['scan_complete'] is False
    assert result['is_clean'] is False
    assert result['triage_complete'] is False
