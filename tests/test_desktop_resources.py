from __future__ import annotations

from local_ai_hub.desktop_resources import ProcessReading, ResourceSampler, collect_process_tree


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
