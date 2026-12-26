from types import SimpleNamespace
from unittest.mock import patch

from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime


def test_non_windows_cache_uses_physical_headroom_without_inventing_commit():
    with (patch("local_ai_hub.llama_cpp_runtime.os", SimpleNamespace(name="posix")),
          patch("local_ai_hub.llama_cpp_runtime.sys", SimpleNamespace(platform="darwin")),
          patch("local_ai_hub.hardware.available_memory_mb", return_value=6000),
          patch("local_ai_hub.hardware._windows_commit_available_bytes", return_value=None)):
        plan = LlamaCppManagedRuntime._plan_moe_ram_cache(2048)
    assert plan["effective_mib"] == 1904
    assert plan["commit_required"] is False and plan["commit_available_bytes"] is None


def test_windows_unknown_commit_cannot_allocate_cache():
    with (patch("local_ai_hub.llama_cpp_runtime.os", SimpleNamespace(name="nt")),
          patch("local_ai_hub.llama_cpp_runtime.sys", SimpleNamespace(platform="win32")),
          patch("local_ai_hub.hardware.available_memory_mb", return_value=6000),
          patch("local_ai_hub.hardware._windows_commit_available_bytes", return_value=None)):
        plan = LlamaCppManagedRuntime._plan_moe_ram_cache(2048)
    assert plan["effective_mib"] == 0 and plan["reason"] == "memory_headroom_unknown"


def test_linux_cgroup_ancestor_limit_and_unknown(tmp_path):
    from local_ai_hub.hardware import linux_cgroup_headroom_bytes

    mount = tmp_path / "cgroup"
    child = mount / "group"
    child.mkdir(parents=True)
    proc = tmp_path / "cgroup.txt"
    proc.write_text("0::/group\n", encoding="ascii")
    (mount / "memory.max").write_text("10000", encoding="ascii")
    (mount / "memory.current").write_text("9000", encoding="ascii")
    (child / "memory.max").write_text("8000", encoding="ascii")
    (child / "memory.current").write_text("1000", encoding="ascii")
    assert linux_cgroup_headroom_bytes(cgroup_file=proc, mount=mount) == (True, 1000)
    (mount / "memory.max").write_text("max", encoding="ascii")
    (child / "memory.max").write_text("max", encoding="ascii")
    assert linux_cgroup_headroom_bytes(cgroup_file=proc, mount=mount) == (True, None)
    proc.write_text("0::/../escape\n", encoding="ascii")
    assert linux_cgroup_headroom_bytes(cgroup_file=proc, mount=mount) == (False, None)


def test_linux_cache_respects_cgroup_headroom():
    with (patch("local_ai_hub.llama_cpp_runtime.os", SimpleNamespace(name="posix")),
          patch("local_ai_hub.llama_cpp_runtime.sys", SimpleNamespace(platform="linux")),
          patch("local_ai_hub.hardware.available_memory_mb", return_value=20000),
          patch("local_ai_hub.hardware._windows_commit_available_bytes", return_value=None),
          patch("local_ai_hub.hardware.linux_cgroup_headroom_bytes", return_value=(True, 5000 * 1024**2))):
        plan = LlamaCppManagedRuntime._plan_moe_ram_cache(2048)
    assert plan["effective_mib"] == 904
