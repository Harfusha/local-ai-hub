from pathlib import Path
from threading import Lock

from local_ai_hub.preprocess_registry import PreprocessRegistryMixin


class Registry(PreprocessRegistryMixin):
    enabled = True

    def __init__(self, install_root: Path):
        self.install_root = install_root
        self._step_locks_guard = Lock()
        self._registration_locks = {}

    def _project_row(self, root):
        return None  # Fresh isolated registry has no existing projects.

    def _root(self, root):
        return str(Path(root).resolve())


def test_tool_agent_does_not_register_hub_build_outputs(tmp_path):
    install = tmp_path / "hub"
    generated = install / "artifacts" / "build" / "verification" / "fixture"
    generated.mkdir(parents=True)
    registry = Registry(install)
    result = registry.register(str(generated), source="tool-agent")
    assert result["success"] and result["ignored"]
    assert registry._is_generated_install_subroot(str(install / "desktop" / "target" / "release"))
    assert not registry._is_generated_install_subroot(str(install))
    assert not registry._is_generated_install_subroot(str(install / "src"))
    assert not registry._is_generated_install_subroot(str(tmp_path / "other" / "artifacts" / "build"))
