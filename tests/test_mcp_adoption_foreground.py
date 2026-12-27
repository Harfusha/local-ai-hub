"""MCP adoption telemetry remains exact and bounded, never blocks useful tools."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import sqlite3
import time
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from local_ai_hub.adoption_metrics import AdoptionMetricsStore


def _wait(predicate, timeout=3):
    until=time.monotonic()+timeout
    while not predicate() and time.monotonic()<until:time.sleep(.01)
    assert predicate()


def _reporter(store, allowed=lambda _store:True, **kwargs):
    from local_ai_hub.adoption_metrics import AdoptionMetricsReporter
    return AdoptionMetricsReporter(allowed, **kwargs)


def _event(reporter,store,attempts=2,retries=1):
    reporter.submit(store,'local_ai_repo','search','repository','used',client='codex',profile='high',attempts=attempts,retries=retries,duration_ms=30,output_size=500)


def test_adoption_concurrent_exact_counts_and_worker_retirement(tmp_path):
    store=AdoptionMetricsStore(tmp_path)
    reporter=_reporter(store,capacity=128,idle_seconds=.05)
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:list(pool.map(lambda _i:_event(reporter,store),range(100)))
        assert reporter.wait_idle(5)
        stats=reporter.diagnostic_snapshot(enabled=True)
        assert stats['written_events']==100 and stats['dropped_events']==stats['policy_discarded_events']==0
        report=store.report(days=1,include_activity=True)
        assert report['totals']['used']==100
        assert [(r['calls'],r['attempts'],r['retries']) for r in report['mcp_activity']]==[(100,200,100)]
        _wait(lambda:reporter._thread is None)
        _event(reporter,store,attempts=1,retries=0);assert reporter.wait_idle(2)
        assert store.report(days=1)['totals']['used']==101
    finally:reporter.close()


def test_adoption_queue_cap_and_bounded_shutdown(tmp_path):
    store=AdoptionMetricsStore(tmp_path)
    reporter=_reporter(store,capacity=2,retry_seconds=2,shutdown_seconds=.05)
    con=sqlite3.connect(store.path);con.execute('BEGIN IMMEDIATE')
    try:
        _event(reporter,store);_wait(lambda:reporter.diagnostic_snapshot(enabled=True)['inflight']==1)
        for _ in range(4):_event(reporter,store)
        stats=reporter.diagnostic_snapshot(enabled=True)
        assert (stats['queue_depth'],stats['dropped_events'])==(2,2)
    finally:con.rollback();con.close()
    assert reporter.wait_idle(3)
    stats=reporter.diagnostic_snapshot(enabled=True)
    assert stats['written_events']==3 and stats['dropped_events']==2
    assert store.report(days=1)['totals']['used']==3
    con=sqlite3.connect(store.path);con.execute('BEGIN IMMEDIATE')
    try:
        _event(reporter,store);_wait(lambda:reporter.diagnostic_snapshot(enabled=True)['inflight']==1)
        _event(reporter,store)
        t=time.monotonic();reporter.close();assert time.monotonic()-t<.5
    finally:con.rollback();con.close()
    _wait(lambda:reporter.diagnostic_snapshot(enabled=True)['inflight']==0)
    assert reporter.diagnostic_snapshot(enabled=True)['dropped_events']>=4
    assert store.report(days=1)['totals']['used']==3


def test_adoption_opt_out_and_old_owner_discards_waiting_rows(tmp_path):
    a=AdoptionMetricsStore(tmp_path/'a');b=AdoptionMetricsStore(tmp_path/'b')
    owner={'store':a,'opt_in':True}
    reporter=_reporter(a,lambda store:owner['opt_in'] and owner['store'] is store,retry_seconds=2)
    try:
        for transition in ('opt_out','owner'):
            con=sqlite3.connect(a.path);con.execute('BEGIN IMMEDIATE')
            try:
                _event(reporter,a);_wait(lambda:reporter.diagnostic_snapshot(enabled=True)['inflight']==1)
                if transition=='opt_out':owner['opt_in']=False
                else:owner['store']=b
            finally:con.rollback();con.close()
            assert reporter.wait_idle(3)
            assert a.report(days=1)['totals']['used']==0
            owner['opt_in']=True
        _event(reporter,b);assert reporter.wait_idle(2)
        assert b.report(days=1)['totals']['used']==1
        stats=reporter.diagnostic_snapshot(enabled=True)
        assert stats['policy_discarded_events']==2 and stats['written_events']==1
        assert reporter.diagnostic_snapshot(enabled=False)['written_events'] is None
    finally:reporter.close()


@pytest.mark.parametrize("phase", ["after_writer_acquired", "before_commit"])
def test_adoption_opt_out_rechecks_actual_sqlite_writer_and_rolls_back(tmp_path, monkeypatch, phase):
    store=AdoptionMetricsStore(tmp_path);allowed={'value':True}
    reporter=_reporter(store,lambda _store:allowed['value'])
    entered=threading.Event();acquired=threading.Event();release=threading.Event()
    original=store._connect
    class ObservedConnection:
        def __init__(self,connection):self.connection=connection
        def __getattr__(self,name):return getattr(self.connection,name)
        def execute(self,sql,*args):
            if phase=='after_writer_acquired' and sql=='BEGIN IMMEDIATE':
                entered.set();value=self.connection.execute(sql,*args);acquired.set();return value
            value=self.connection.execute(sql,*args)
            if phase=='before_commit' and sql.startswith('DELETE FROM adoption_actions'):
                entered.set();assert release.wait(3)
            return value
    monkeypatch.setattr(store,'_connect',lambda **kw:ObservedConnection(original(**kw)))
    blocker=sqlite3.connect(store.path) if phase=='after_writer_acquired' else None
    if blocker is not None:blocker.execute('BEGIN IMMEDIATE')
    try:
        _event(reporter,store);assert entered.wait(3)
        allowed['value']=False
        if blocker is not None:
            blocker.rollback();assert acquired.wait(2)
        release.set()
        assert reporter.wait_idle(3)
        assert store.report(days=1)['totals']['used']==0
        assert reporter.diagnostic_snapshot(enabled=True)['policy_discarded_events']==1
    finally:
        release.set()
        if blocker is not None:blocker.rollback();blocker.close()
        reporter.close()


def test_adoption_late_previous_day_does_not_regress_last_seen(tmp_path):
    from datetime import datetime, timezone
    store=AdoptionMetricsStore(tmp_path)
    store.record('local_ai_repo','search','repository','used',now=datetime(2026,1,2,tzinfo=timezone.utc))
    store.record('local_ai_repo','search','repository','used',now=datetime(2026,1,1,tzinfo=timezone.utc))
    with sqlite3.connect(store.path) as con:
        assert con.execute('SELECT last_seen_day FROM adoption_actions').fetchone()==('2026-01-02',)
    assert store.report(days=2,now=datetime(2026,1,2,tzinfo=timezone.utc))['totals']['used']==2


def test_actual_mcp_status_ignores_locked_adoption_database(tmp_path):
    home=tmp_path/'home';home.mkdir();config=tmp_path/'config.toml'
    config.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir='+json.dumps(str(tmp_path/'state'))+'\n[hardware]\nprofile="high"\nauto_tune=false\n[models]\nprimary="fixture-text"\n[ollama]\nenabled=true\n[telemetry]\nmode="full"\n',encoding='utf-8')
    driver=r'''
import asyncio,os,sqlite3,time
from pathlib import Path
from unittest.mock import patch
from local_ai_hub import mcp_server as m
assert m.ADOPTION_METRICS is not None and m.detailed_diagnostics_enabled(m.CFG)
async def call():
    t=time.monotonic();r=await m.mcp.call_tool('local_ai_status',{'detail':'brief'});assert r[1]['success'] is True
    return time.monotonic()-t
with patch.object(m.CLIENT,'get',lambda *args,**kw:{'hub_online':True,'scheduler':{},'observability':{}}),patch.object(m._ACCOUNTING_REPORTER,'record',lambda _event:None),patch.object(m.CONTEXT_LEDGER,'record',lambda **_kw:None),patch.object(m,'ENDPOINT_STATS',None):
    con=sqlite3.connect(m.ADOPTION_METRICS.path);con.execute('BEGIN IMMEDIATE')
    try:
        elapsed=asyncio.run(call());assert elapsed<1.0,elapsed
        print('foreground latency',round(elapsed*1000,3),'ms',flush=True)
        assert m.ADOPTION_METRICS.report()['totals']['used']==0
    finally:con.rollback();con.close()
    assert m._ADOPTION_REPORTER.wait_idle(3)
    assert m.ADOPTION_METRICS.report()['totals']['used']==1
    assert asyncio.run(call())<1.0
    assert m._ADOPTION_REPORTER.wait_idle(3)
    assert m.ADOPTION_METRICS.report()['totals']['used']==2
    assert m._ADOPTION_REPORTER.diagnostic_snapshot(enabled=True)['dropped_events']==0
    debug=asyncio.run(m.mcp.call_tool('local_ai_status',{'detail':'brief','response_profile':'debug','max_response_tokens':4096}))[1]
    assert debug['mcp_accounting']['adoption']['written_events']==2
    assert debug['mcp_accounting']['adoption']['dropped_events']==0
    assert m._ADOPTION_REPORTER.wait_idle(3)
    # The actual persisted policy is re-read after the writer becomes available.
    config=Path(os.environ['LOCAL_AI_CONFIG']);original=config.read_text()
    con=sqlite3.connect(m.ADOPTION_METRICS.path);con.execute('BEGIN IMMEDIATE')
    try:
        assert asyncio.run(call())<1.0
        config.write_text(original.replace('mode="full"','mode="off"'))
    finally:con.rollback();con.close()
    assert m._ADOPTION_REPORTER.wait_idle(3)
    assert m.ADOPTION_METRICS.report()['totals']['used']==3
    assert m._ADOPTION_REPORTER.diagnostic_snapshot(enabled=True)['policy_discarded_events']==1
    config.write_text(original)
    assert asyncio.run(call())<1.0 and m._ADOPTION_REPORTER.wait_idle(3)
    assert m.ADOPTION_METRICS.report()['totals']['used']==4
'''
    env=dict(os.environ);env.pop('LOCAL_AI_TENANT',None);env.update(LOCAL_AI_CONFIG=str(config),LOCAL_AI_AGENT='codex',HOME=str(home),USERPROFILE=str(home),PYTHONDONTWRITEBYTECODE='1')
    root=Path(__file__).resolve().parents[1]
    if (root/'src').is_dir():env['PYTHONPATH']=os.pathsep.join(value for value in (str(root/'src'),env.get('PYTHONPATH','')) if value)
    result=subprocess.run([sys.executable,'-B','-c',driver],cwd=tmp_path,env=env,capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr[-3000:]
