from local_ai_hub import repository_scope as scope


def test_inventory_reuses_only_allowlist_validation_within_request(tmp_path, monkeypatch):
    roots = [tmp_path / name for name in ("a", "b")]
    for root in roots:
        root.mkdir()
    calls = []
    canonical = scope.canonical_repository_root

    def observe(raw):
        calls.append(raw)
        return canonical(raw)

    monkeypatch.setattr(scope, "canonical_repository_root", observe)
    config = {"security": {"allowed_roots": [str(tmp_path)]}}
    with scope.repository_authorization_scope():
        for root in roots:
            assert scope.authorized_repository_root(config, str(root)) == str(root.resolve())
    assert calls.count(str(tmp_path)) == 1
    assert all(calls.count(str(root)) == 1 for root in roots)
    with scope.repository_authorization_scope():
        scope.authorized_repository_root(config, str(roots[0]))
    assert calls.count(str(tmp_path)) == 2


def test_invalid_allowlist_does_not_authorize_roots(tmp_path):
    config = {"security": {"allowed_roots": [str(tmp_path / "missing")]}}
    import pytest

    with scope.repository_authorization_scope():
        for _ in range(2):
            with pytest.raises(scope.RepositoryScopeError):
                scope.authorized_repository_root(config, str(tmp_path))
