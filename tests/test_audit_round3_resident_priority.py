"""Synthetic scheduler contention checks. No runtime or GPU is started."""

from local_ai_hub.scheduler import AffinityScheduler, Job


def _scheduler():
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._stats = {"model_switches": 2, "successful_switch_time_ms": 60000}
    scheduler._active_model = "resident"
    scheduler._active_execution_resource = None
    scheduler._last_foreground_activity = 100.0
    scheduler.background_switch_grace = 10.0
    scheduler.max_other_wait = 60.0
    return scheduler


def _job(number, model, priority, created=100.0, background=False):
    return Job(id=number, model=model, source="test", priority=priority,
               execute=lambda: {}, created_at=created, background=background)


def test_initial_selection_balances_residency_and_priority():
    scheduler = _scheduler()
    resident = _job(1, "resident", 4)
    cold = _job(2, "cold", 5)
    # One priority point equals the observed switch cost in this fixture.
    assert scheduler._choose_initial_model([cold, resident], 100, loaded_models={"resident"}) == "cold"
    cold.priority = 4
    assert scheduler._choose_initial_model([cold, resident], 100, loaded_models={"resident"}) == "resident"
    cold.priority = 7
    assert scheduler._choose_initial_model([resident, cold], 100, loaded_models={"resident"}) == "cold"


def test_active_route_does_not_hide_starving_foreground():
    scheduler = _scheduler()
    resident = _job(1, "resident", 8, created=170)
    starving = _job(2, "cold", 1, created=100)
    background = _job(3, "other", 9, created=90, background=True)
    jobs = [resident, background, starving]
    assert scheduler._choose_job_for_active_model(170, jobs) is resident
    assert scheduler._choose_next_job(jobs, exclude="resident", now=170) is starving


def test_admission_prefers_foreground_even_when_background_has_higher_priority():
    scheduler = _scheduler()
    foreground = _job(1, "cold", 1)
    background = _job(2, "resident", 9, background=True)
    delayed = _job(3, "other", 9)
    delayed.capacity_retry_at = 200
    scheduler._pending = [background, delayed, foreground]
    assert scheduler._eligible_jobs(170) == [foreground]


def test_background_wait_does_not_force_foreground_switch():
    scheduler = _scheduler()
    resident = _job(1, "resident", 3, created=169)
    background = _job(2, "cold", 9, created=1, background=True)
    scheduler._last_switch = 0
    scheduler.switch_cooldown = 0
    scheduler.batch_jobs = 0
    scheduler.batch_seconds = 0
    assert not scheduler._should_switch(170, [resident, background])
    assert scheduler._choose_next_job([resident, background], exclude="resident", now=105) is None
