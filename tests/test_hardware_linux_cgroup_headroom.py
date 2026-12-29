from pathlib import Path

import pytest

from local_ai_hub import hardware


def test_v2_root_without_memory_files(tmp_path):
    membership = tmp_path / "membership"
    membership.write_text("0::/worker", encoding="ascii")
    (tmp_path / "cgroup.controllers").write_text("cpu memory", encoding="ascii")
    worker = tmp_path / "worker"
    worker.mkdir()
    read = hardware.linux_cgroup_headroom_bytes
    assert read(cgroup_file=membership, mount=tmp_path) == (False, None)
    (worker / "memory.max").write_text("1000", encoding="ascii")
    (worker / "memory.current").write_text("950", encoding="ascii")
    assert read(cgroup_file=membership, mount=tmp_path) == (True, 50)
    membership.write_text("0::/", encoding="ascii")
    assert read(cgroup_file=membership, mount=tmp_path) == (True, None)
    (tmp_path / "memory.max").write_text("100", encoding="ascii")
    assert read(cgroup_file=membership, mount=tmp_path) == (False, None)
    (tmp_path / "memory.current").write_text("81", encoding="ascii")
    assert read(cgroup_file=membership, mount=tmp_path) == (True, 19)


@pytest.mark.parametrize("marker", ["cgroup.events", "memory.current"])
def test_missing_limit_with_non_root_files_fails_closed(tmp_path, marker):
    membership = tmp_path / "membership"
    membership.write_text("0::/", encoding="ascii")
    (tmp_path / "cgroup.controllers").write_text("cpu", encoding="ascii")
    (tmp_path / marker).write_text("0", encoding="ascii")
    assert hardware.linux_cgroup_headroom_bytes(cgroup_file=membership, mount=tmp_path) == (False, None)


def test_root_probe_error_fails_closed(tmp_path, monkeypatch):
    membership = tmp_path / "membership"
    membership.write_text("0::/", encoding="ascii")
    (tmp_path / "cgroup.controllers").write_text("memory", encoding="ascii")
    original_stat = Path.stat

    def stat(path, **kwargs):
        if path == tmp_path / "memory.current":
            raise PermissionError
        return original_stat(path, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)
    assert hardware.linux_cgroup_headroom_bytes(cgroup_file=membership, mount=tmp_path) == (False, None)


def test_background_checks_worker_even_without_root_memory_files(tmp_path, monkeypatch):
    from local_ai_hub import background_gpu

    (tmp_path / "cgroup.controllers").write_text("memory", encoding="ascii")
    monkeypatch.setattr(background_gpu, "Path", lambda path: tmp_path / Path(path).name)
    monkeypatch.setattr(hardware, "_cached_memory_bytes", lambda: (2**32, 2**31))
    monkeypatch.setattr(hardware, "_windows_commit_available_bytes", lambda: 2**31)
    monkeypatch.setattr(hardware, "linux_cgroup_headroom_bytes", lambda: (True, 128 * 1024**2))
    assert background_gpu._host_memory_admission() == "system_memory_pressure"


def test_linux_cgroup_headroom_uses_minimum_finite_ancestor(monkeypatch):
    cgroup_file = Path("mock/proc/self/cgroup")
    mount = Path("mock/sys/fs/cgroup")
    leaf = mount / "team" / "worker"
    contents = {
        cgroup_file: "0::/team/worker\n",
        leaf / "memory.max": "1000\n",
        leaf / "memory.current": "700\n",
        leaf.parent / "memory.max": "500\n",
        leaf.parent / "memory.current": "450\n",
        mount / "memory.max": "max\n",
    }
    reads = []

    def read_text(path, *, encoding=None):
        reads.append(path)
        return contents[path]

    monkeypatch.setattr(Path, "read_text", read_text)

    assert hardware.linux_cgroup_headroom_bytes(cgroup_file=cgroup_file, mount=mount) == (True, 50)
    assert reads == [
        cgroup_file,
        leaf / "memory.max",
        leaf / "memory.current",
        leaf.parent / "memory.max",
        leaf.parent / "memory.current",
        mount / "memory.max",
    ]


@pytest.mark.parametrize("membership", ["", "1:name=/group\n", "0::/../escape\n", "0::/a\n0::/b\n"])
def test_linux_cgroup_headroom_rejects_invalid_membership(monkeypatch, membership):
    cgroup_file = Path("mock/proc/self/cgroup")

    def read_text(path, *, encoding=None):
        assert path == cgroup_file
        return membership

    monkeypatch.setattr(Path, "read_text", read_text)

    assert hardware.linux_cgroup_headroom_bytes(cgroup_file=cgroup_file, mount=Path("mock/sys/fs/cgroup")) == (False, None)


@pytest.mark.parametrize(
    ("limit", "used"),
    [("invalid", "10"), ("100", "invalid")],
)
def test_linux_cgroup_headroom_rejects_malformed_finite_values(monkeypatch, limit, used):
    cgroup_file = Path("mock/proc/self/cgroup")
    mount = Path("mock/sys/fs/cgroup")
    leaf = mount / "worker"
    contents = {
        cgroup_file: "0::/worker\n",
        leaf / "memory.max": limit,
        leaf / "memory.current": used,
    }

    def read_text(path, *, encoding=None):
        return contents[path]

    monkeypatch.setattr(Path, "read_text", read_text)

    assert hardware.linux_cgroup_headroom_bytes(cgroup_file=cgroup_file, mount=mount) == (False, None)


def test_linux_cgroup_headroom_returns_none_when_all_ancestors_unlimited(monkeypatch):
    cgroup_file = Path("mock/proc/self/cgroup")
    mount = Path("mock/sys/fs/cgroup")
    leaf = mount / "team" / "worker"
    contents = {
        cgroup_file: "0::/team/worker\n",
        leaf / "memory.max": "max",
        leaf.parent / "memory.max": "max",
        mount / "memory.max": "max",
    }
    reads = []

    def read_text(path, *, encoding=None):
        reads.append(path)
        return contents[path]

    monkeypatch.setattr(Path, "read_text", read_text)

    assert hardware.linux_cgroup_headroom_bytes(cgroup_file=cgroup_file, mount=mount) == (True, None)
    assert reads == [
        cgroup_file,
        leaf / "memory.max",
        leaf.parent / "memory.max",
        mount / "memory.max",
    ]
