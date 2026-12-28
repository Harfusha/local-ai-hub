from local_ai_hub.preprocess_registry import PreprocessRegistryMixin


def test_build_fixtures_are_internal_but_repository_is_not(tmp_path):
    repo = tmp_path / 'hub'
    repo.mkdir()
    (repo / 'pyproject.toml').touch()
    worker = object.__new__(PreprocessRegistryMixin)
    worker.cfg = {}
    worker.install_root = repo
    worker.state_dir = tmp_path / 'state'
    assert not worker._is_internal_root(str(repo))
    assert not worker._is_internal_root(str(repo / 'src'))
    assert worker._is_internal_root(str(repo / 'artifacts' / 'build' / 'verification' / 'fixture'))
