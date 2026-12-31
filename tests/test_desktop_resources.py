from __future__ import annotations

import pytest

from local_ai_hub.desktop_resources import ProcessReading, ResourceSampler, collect_process_tree


@pytest.mark.parametrize("error", [OSError(1455, "paging file"), MemoryError()])
def test_resource_snapshot_recovers_from_process_enumeration_failure(monkeypatch, error):
    from local_ai_hub import desktop_resources as resources

    def unavailable(*args, **kwargs):
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(resources.psutil.Process, "children", unavailable)
        result = resources.resource_snapshot()
    assert result["success"] and not result["available"]
    assert result["memory_bytes"] is None and result["process_count"] is None
    assert result["shared_backend_included"] is None
    monkeypatch.setattr(resources, "collect_process_tree", lambda pid: [
        ProcessReading(pid, 10.0, 1.0, 400, "unique"),
    ])
    monkeypatch.setattr(resources, "_SAMPLER", ResourceSampler())
    assert resources.resource_snapshot()["memory_bytes"] == 400


@pytest.mark.parametrize("stage", ["listeners", "children"])
def test_backend_pressure_keeps_managed_process_metrics(monkeypatch, stage):
    from types import SimpleNamespace
    from local_ai_hub import desktop_resources as resources

    def listeners(kind):
        if stage == "listeners":
            raise MemoryError()
        return [SimpleNamespace(pid=20, status="LISTEN", laddr=SimpleNamespace(ip="127.0.0.1", port=11434))]

    def collect(pid):
        if pid == 20:
            raise OSError("process enumeration failed")
        return [ProcessReading(pid, 10.0, 1.0, 400, "unique")]

    monkeypatch.setattr(resources.psutil, "net_connections", listeners)
    monkeypatch.setattr(resources.psutil, "Process", lambda pid: SimpleNamespace(create_time=lambda: 20.0))
    monkeypatch.setattr(resources, "collect_process_tree", collect)
    monkeypatch.setattr(resources, "_SAMPLER", ResourceSampler())
    result = resources.resource_snapshot("http://localhost:11434")
    assert result["available"] and result["memory_bytes"] == 400
    assert result["shared_backend_state"] == "unavailable"
    assert result["shared_backend_memory_bytes"] is None


def test_resource_sampler_deduplicates_processes_and_waits_for_a_real_cpu_delta() -> None:
    sampler = ResourceSampler()
    first = sampler.summarize(
        [
            ProcessReading(10, 1000.0, 1.0, 200, "proportional"),
            ProcessReading(10, 1000.0, 1.0, 200, "proportional"),
        ],
        sampled_at=10.0,
    )
    assert first["process_count"] == 1
    assert first["memory_bytes"] == 200
    assert first["cpu_percent"] is None
    assert first["cpu_state"] == "warming"

    second = sampler.summarize(
        [ProcessReading(10, 1000.0, 2.0, 300, "proportional")],
        sampled_at=15.0,
    )
    assert second["cpu_percent"] == 20.0
    assert second["memory_bytes"] == 300
    assert second["cpu_state"] == "current"


def test_resource_sampler_marks_cpu_incomplete_when_a_process_exits_between_samples() -> None:
    sampler = ResourceSampler()
    sampler.summarize(
        [
            ProcessReading(10, 1000.0, 1.0, 200, "proportional"),
            ProcessReading(11, 1100.0, 1.0, 100, "proportional"),
        ],
        sampled_at=10.0,
    )

    after_child_exit = sampler.summarize(
        [ProcessReading(10, 1000.0, 2.0, 200, "proportional")],
        sampled_at=15.0,
    )
    assert after_child_exit["cpu_percent"] is None
    assert after_child_exit["cpu_state"] == "warming"

    next_sample = sampler.summarize(
        [ProcessReading(10, 1000.0, 3.0, 200, "proportional")],
        sampled_at=20.0,
    )
    assert next_sample["cpu_percent"] == 20.0
    assert next_sample["cpu_state"] == "current"


def test_process_tree_reports_only_hub_and_descendant_pids(monkeypatch) -> None:
    from local_ai_hub import desktop_resources

    class Process:
        def __init__(self, pid: int, children: list[Process] | None = None) -> None:
            self.pid = pid
            self._children = children or []

        def children(self, recursive: bool = True) -> list[Process]:
            assert recursive
            return self._children

        def create_time(self) -> float:
            return float(self.pid * 10)

        def cpu_times(self):
            return (1.0, 0.5)

        def memory_full_info(self):
            return type(
                "Memory",
                (),
                {"pss": self.pid * 75, "uss": self.pid * 60, "rss": self.pid * 100},
            )()

    root = Process(10, [Process(11)])
    monkeypatch.setattr(desktop_resources.psutil, "Process", lambda pid: root)

    readings = collect_process_tree(10)
    assert {reading.pid for reading in readings} == {10, 11}
    assert {reading.memory_bytes for reading in readings} == {750, 825}
    assert {reading.memory_basis for reading in readings} == {"proportional"}


def test_process_tree_falls_back_to_unique_memory_when_pss_is_unavailable(monkeypatch) -> None:
    from local_ai_hub import desktop_resources

    class Process:
        pid = 10

        def children(self, recursive: bool = True) -> list[Process]:
            assert recursive
            return []

        def create_time(self) -> float:
            return 100.0

        def cpu_times(self):
            return (1.0, 0.5)

        def memory_full_info(self):
            return type("Memory", (), {"uss": 700, "rss": 1000})()

    monkeypatch.setattr(desktop_resources.psutil, "Process", lambda _pid: Process())
    reading = collect_process_tree(10)[0]
    assert reading.memory_bytes == 700
    assert reading.memory_basis == "unique"


def test_process_tree_does_not_substitute_rss_when_unique_memory_is_unavailable(monkeypatch) -> None:
    from local_ai_hub import desktop_resources

    class Process:
        pid = 10

        def children(self, recursive: bool = True) -> list[Process]:
            assert recursive
            return []

        def create_time(self) -> float:
            return 100.0

        def cpu_times(self):
            return (1.0, 0.5)

        def memory_full_info(self):
            return type("Memory", (), {"rss": 1000})()

    monkeypatch.setattr(desktop_resources.psutil, "Process", lambda _pid: Process())
    reading = collect_process_tree(10)[0]
    summary = ResourceSampler().summarize([reading], sampled_at=10.0)
    assert summary["memory_bytes"] is None
    assert summary["memory_basis"] == "unavailable"


def test_shared_backend_reports_only_a_disjoint_local_process_tree(monkeypatch) -> None:
    from types import SimpleNamespace

    from local_ai_hub import desktop_resources

    monkeypatch.setattr(
        desktop_resources.psutil,
        "net_connections",
        lambda kind: [
            SimpleNamespace(
                pid=20,
                status="LISTEN",
                laddr=SimpleNamespace(ip="127.0.0.1", port=11434),
            )
        ],
    )

    class Process:
        def create_time(self) -> float:
            return 200.0

    monkeypatch.setattr(desktop_resources.psutil, "Process", lambda _pid: Process())
    monkeypatch.setattr(
        desktop_resources,
        "collect_process_tree",
        lambda _pid: [ProcessReading(20, 200.0, 2.0, 400, "unique")],
    )
    monkeypatch.setattr(desktop_resources, "_SHARED_BACKEND_SAMPLER", ResourceSampler())

    result = desktop_resources._shared_backend_snapshot(
        "http://localhost:11434",
        [ProcessReading(10, 100.0, 1.0, 200, "unique")],
    )

    assert result["shared_backend_state"] == "separate"
    assert result["shared_backend_process_count"] == 1
    assert result["shared_backend_memory_bytes"] == 400
    assert result["shared_backend_cpu_percent"] is None


def test_shared_backend_is_marked_included_without_counting_its_process_twice(monkeypatch) -> None:
    from types import SimpleNamespace

    from local_ai_hub import desktop_resources

    monkeypatch.setattr(
        desktop_resources.psutil,
        "net_connections",
        lambda kind: [
            SimpleNamespace(
                pid=20,
                status="LISTEN",
                laddr=SimpleNamespace(ip="127.0.0.1", port=11434),
            )
        ],
    )

    class Process:
        def create_time(self) -> float:
            return 200.0

    monkeypatch.setattr(desktop_resources.psutil, "Process", lambda _pid: Process())
    monkeypatch.setattr(
        desktop_resources,
        "collect_process_tree",
        lambda _pid: (_ for _ in ()).throw(AssertionError("included backend recollected")),
    )

    result = desktop_resources._shared_backend_snapshot(
        "http://localhost:11434",
        [ProcessReading(20, 200.0, 1.0, 400, "unique")],
    )

    assert result["shared_backend_state"] == "included"
    assert result["shared_backend_process_count"] is None
    assert result["shared_backend_memory_bytes"] is None


def test_shared_backend_does_not_inspect_or_attribute_remote_urls(monkeypatch) -> None:
    from local_ai_hub import desktop_resources

    monkeypatch.setattr(
        desktop_resources.psutil,
        "net_connections",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("remote backend inspected")),
    )

    result = desktop_resources._shared_backend_snapshot("https://backend.example:11434", [])

    assert result["shared_backend_state"] == "unavailable"
    assert result["shared_backend_cpu_percent"] is None
    assert result["shared_backend_memory_bytes"] is None


def test_resource_snapshot_restarts_cpu_window_after_missing_process_roster(monkeypatch) -> None:
    from local_ai_hub import desktop_resources as resources

    state = {"now": 10.0, "cpu": 1.0, "unavailable": False}

    def collect(pid):
        if state["unavailable"]:
            raise OSError("process enumeration failed")
        return [ProcessReading(pid, 10.0, state["cpu"], 400, "unique")]

    monkeypatch.setattr(resources, "collect_process_tree", collect)
    monkeypatch.setattr(resources, "_SAMPLER", ResourceSampler())
    monkeypatch.setattr(resources, "_SHARED_BACKEND_SAMPLER", ResourceSampler())
    monkeypatch.setattr(resources.time, "monotonic", lambda: state["now"])
    assert resources.resource_snapshot()["cpu_state"] == "warming"
    state.update(now=15.0, cpu=2.0)
    assert resources.resource_snapshot()["cpu_percent"] == 20.0

    state.update(now=20.0, unavailable=True)
    missing = resources.resource_snapshot()
    assert missing["available"] is False
    assert missing["cpu_percent"] is None

    state.update(now=25.0, cpu=5.0, unavailable=False)
    recovered = resources.resource_snapshot()
    assert recovered["available"] is True and recovered["memory_bytes"] == 400
    assert recovered["cpu_percent"] is None and recovered["cpu_state"] == "warming"
    state.update(now=30.0)
    assert resources.resource_snapshot()["cpu_percent"] == 0.0


@pytest.mark.parametrize("gap", ["unavailable", "included"])
def test_shared_backend_restarts_cpu_window_after_attribution_gap(monkeypatch, gap) -> None:
    from types import SimpleNamespace
    from local_ai_hub import desktop_resources as resources

    state = {"now": 10.0, "cpu": 1.0, "unavailable": False}
    backend = [ProcessReading(20, 200.0, 0.0, 400, "unique")]
    managed = [ProcessReading(10, 100.0, 0.0, 200, "unique")]
    url = "http://localhost:11434"

    def listeners(kind):
        if state["unavailable"]:
            raise OSError("listener enumeration failed")
        return [SimpleNamespace(pid=20, status="LISTEN", laddr=SimpleNamespace(ip="127.0.0.1", port=11434))]

    monkeypatch.setattr(resources.psutil, "net_connections", listeners)
    monkeypatch.setattr(resources.psutil, "Process", lambda pid: SimpleNamespace(create_time=lambda: 200.0))
    monkeypatch.setattr(resources, "collect_process_tree",
                        lambda pid: [ProcessReading(pid, 200.0, state["cpu"], 400, "unique")])
    monkeypatch.setattr(resources, "_SHARED_BACKEND_SAMPLER", ResourceSampler())
    monkeypatch.setattr(resources.time, "monotonic", lambda: state["now"])

    assert resources._shared_backend_snapshot(url, managed)["shared_backend_cpu_percent"] is None
    state.update(now=15.0, cpu=2.0)
    assert resources._shared_backend_snapshot(url, managed)["shared_backend_cpu_percent"] == 20.0
    state.update(now=20.0, unavailable=(gap == "unavailable"))
    missing = resources._shared_backend_snapshot(url, backend if gap == "included" else managed)
    assert missing["shared_backend_state"] == gap
    assert missing["shared_backend_cpu_percent"] is None

    state.update(now=25.0, cpu=5.0, unavailable=False)
    recovered = resources._shared_backend_snapshot(url, managed)
    assert recovered["shared_backend_state"] == "separate"
    assert recovered["shared_backend_memory_bytes"] == 400
    assert recovered["shared_backend_cpu_percent"] is None
    state.update(now=30.0)
    assert resources._shared_backend_snapshot(url, managed)["shared_backend_cpu_percent"] == 0.0
