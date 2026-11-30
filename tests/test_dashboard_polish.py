from __future__ import annotations

import shutil
import subprocess
import re
import json
from html.parser import HTMLParser

from local_ai_hub.dashboard import DASHBOARD_HTML
from local_ai_hub.process_utils import hidden_run_kwargs


def run_javascript(source: str, scenario: str) -> None:
    node = shutil.which("node")
    assert node, "Node.js required for dashboard behavior checks"
    script = "const assert=require('node:assert/strict');\n" + source + "\n" + scenario
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=5, **hidden_run_kwargs())
    assert result.returncode == 0, result.stderr or result.stdout


def extract(start: str, end: str) -> str:
    first = DASHBOARD_HTML.index(start)
    return DASHBOARD_HTML[first:DASHBOARD_HTML.index(end, first)]


def test_tasks_subtabs_stay_on_tasks_and_exclude_coordination_shortcuts():
    local_tabs = re.findall(r'data-agentos-tab="([^"]+)"', DASHBOARD_HTML)
    assert local_tabs == ["tasks", "memory", "incidents", "trajectories"]
    source = extract("function switchAgentOsSubtab(", "document.querySelectorAll('.subtab-btn[data-agentos-tab]')")
    run_javascript(source, """
const nodes={};let trajectoryLoads=0;
for(const key of ['tasks','memory','incidents','trajectories']){
  const suffix=key[0].toUpperCase()+key.slice(1);
  nodes['subtab'+suffix]={classList:{toggle(name,value){this.active=value}}};
  nodes['agentOs'+suffix+'Sec']={style:{display:'none'}};
}
const $=id=>nodes[id];
function switchTab(){assert.fail('Tasks subtabs must not switch pages')}
function switchCoordSubtab(){assert.fail('Tasks subtabs must not switch to Coordination')}
function loadTrajectories(){trajectoryLoads++}
for(const key of ['tasks','memory','incidents','trajectories']){
  switchAgentOsSubtab(key);
  assert.equal(nodes['agentOs'+key[0].toUpperCase()+key.slice(1)+'Sec'].style.display,'block');
}
assert.equal(trajectoryLoads,1);
switchAgentOsSubtab('board');
assert.equal(nodes.agentOsTrajectoriesSec.style.display,'block');
""")


def test_coordination_subtabs_toggle_active_and_sections():
    coord_tabs = re.findall(r'data-coord-subtab="([^"]+)"', DASHBOARD_HTML)
    assert coord_tabs == ["board", "semaphores", "plan-progress", "briefing"]
    source = extract("function switchCoordSubtab(", "document.querySelectorAll('.subtab-btn[data-coord-subtab]')")
    run_javascript(source, """
const nodes = {};
const tabNames = {
  'board': 'Board',
  'semaphores': 'Semaphores',
  'plan-progress': 'PlanProgress',
  'briefing': 'Briefing'
};
for(const [key, name] of Object.entries(tabNames)){
  nodes['subtabCoord' + name] = {
    classList: {
      active: false,
      toggle(cls, val){
        if(cls === 'active') this.active = Boolean(val);
      }
    }
  };
  nodes['coord' + name + 'Sec'] = { style: { display: 'none' } };
}
const $ = id => nodes[id];

for(const [key, name] of Object.entries(tabNames)){
  switchCoordSubtab(key);
  for(const [otherKey, otherName] of Object.entries(tabNames)){
    if(otherKey === key){
      assert.equal(nodes['subtabCoord' + otherName].classList.active, true);
      assert.equal(nodes['coord' + otherName + 'Sec'].style.display, 'block');
    } else {
      assert.equal(nodes['subtabCoord' + otherName].classList.active, false);
      assert.equal(nodes['coord' + otherName + 'Sec'].style.display, 'none');
    }
  }
}

switchCoordSubtab('unknown-subtab');
assert.equal(nodes['subtabCoordBriefing'].classList.active, true);
""")


def test_initial_form_fields_have_accessible_names():
    class Fields(HTMLParser):
        def __init__(self):
            super().__init__()
            self.label_depth = 0
            self.unnamed = []

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "label":
                self.label_depth += 1
            if tag in {"input", "select", "textarea"} and attrs.get("type") != "hidden":
                if not self.label_depth and not attrs.get("aria-label") and not attrs.get("aria-labelledby"):
                    self.unnamed.append(attrs.get("id", tag))

        def handle_endtag(self, tag):
            if tag == "label":
                self.label_depth -= 1

    fields = Fields()
    fields.feed(DASHBOARD_HTML.split("<script>", 1)[0])
    assert not fields.unnamed, fields.unnamed


def test_retired_dashboard_token_feature_is_absent():
    for retired in ("apiToken", "saveToken", "getSavedToken", "localAiHubToken", "X-LocalAI-Token", ".control-popover .token"):
        assert retired not in DASHBOARD_HTML, retired


def test_removed_pages_leave_no_orphan_control_handlers():
    for retired in ("archSvg", "archRefresh", "symbolGraphBtn", "modelPullName", "installedModelsList", "dbQueryInput", "sseStreamBadge", "sseReconnectBtn", "cmdClassify", "cmdGitDiffBtn", "intelRediscover"):
        assert retired not in DASHBOARD_HTML, retired


def test_literal_dom_references_have_a_rendered_target():
    identifiers = set(re.findall(r'\bid="([\w-]+)"', DASHBOARD_HTML))
    references = set(re.findall(r"\$\('([\w-]+)'\)", DASHBOARD_HTML))
    assert not references - identifiers, sorted(references - identifiers)


def test_complete_dashboard_script_parses_after_dead_code_removal():
    node = shutil.which("node")
    assert node
    source = DASHBOARD_HTML.split("<script>", 1)[1].rsplit("</script>", 1)[0]
    script = "new (require('node:vm').Script)(" + json.dumps(source) + ");"
    result = subprocess.run([node], input=script, capture_output=True, text=True, timeout=10, **hidden_run_kwargs())
    assert result.returncode == 0, result.stderr


def test_retired_panels_do_not_keep_background_requests():
    for endpoint in ("/api/adoption", "/api/models/manage", "/api/db/query", "/api/agent-state/events/stream"):
        assert endpoint not in DASHBOARD_HTML


def test_incident_ui_uses_only_supported_read_and_record_actions():
    assert "`/api/agent-state/incidents?root=${encodeURIComponent(selectedRoot)}`" in DASHBOARD_HTML
    for retired in ("resolveIncidentAction", "setIncidentIgnoredAction", "resolveFixInput", '<option value="ignored">Ignored</option>'):
        assert retired not in DASHBOARD_HTML


def test_project_text_input_layout_excludes_checkboxes():
    assert '.project-toolbar input{' not in DASHBOARD_HTML
    assert '.project-toolbar input:not([type=checkbox]):not([type=radio])' in DASHBOARD_HTML


def test_unauthorized_response_never_prompts_or_retries_for_a_token():
    source = extract("function scopeAgentOsRequest(", "function setFrontendVisionCaptureState(")
    run_javascript(source, """
let requests=0;
const nativeFetch=async(_path,options)=>{
  requests++;
  assert.equal(options.headers.get('X-LocalAI-Client'),'dashboard');
  assert.equal(options.headers.has('X-LocalAI-Token'),false);
  return {status:401};
};
(async()=>{
  assert.equal((await apiFetch('/private')).status,401);
  assert.equal(requests,1);
})();
""")


def test_agent_os_requests_require_explicit_repository_scope():
    source = extract("function scopeAgentOsRequest(", "async function apiFetch(")
    run_javascript(source, """
let root='';
const $=()=>({value:root});
assert.throws(()=>scopeAgentOsRequest('/api/agent-state/tasks'),/Choose a repository/);
root='C:/repo with spaces';
const get=scopeAgentOsRequest('/api/agent-state/tasks?limit=100');
assert.equal(new URL(get.path,'http://localhost').searchParams.get('root'),root);
const post=scopeAgentOsRequest('/api/agent-state/tasks',{method:'POST',body:JSON.stringify({action:'create',contract:{goal:'A task'}})});
assert.equal(JSON.parse(post.options.body).root,root);
assert.equal(JSON.parse(post.options.body).contract.goal,'A task');
assert.equal(scopeAgentOsRequest('/api/live?after=0').path,'/api/live?after=0');
""")


def test_task_memory_requires_task_identity_before_submission():
    source = extract("async function submitRecordMemory(", "function renderIncidentModal(")
    run_javascript(source, """
const nodes={newMemKey:{value:'fact'},newMemVal:{value:'value'},newMemScope:{value:'task'},newMemKind:{value:'fact'},newMemTaskId:{value:''},recordMemStatus:{textContent:''}};
const $=id=>nodes[id];let calls=0;
const esc=String;
const post=async(_path,payload)=>{calls++;assert.equal(payload.task_id,'task_123');return {success:false,error:'fixture refusal'}};
(async()=>{
  await submitRecordMemory({preventDefault(){}});
  assert.equal(calls,0);
  assert.match(nodes.recordMemStatus.textContent,/Task ID/);
  nodes.newMemTaskId.value='task_123';
  await submitRecordMemory({preventDefault(){}});
  assert.equal(calls,1);
})();
""")


def test_trace_metadata_placeholder_is_not_presented_as_captured_input():
    source = extract("function tracePrimaryInput(", "function traceMainContent(")
    run_javascript(source, """
assert.equal(tracePrimaryInput({capture_status:'metadata_only',field_count:4}),undefined);
assert.deepEqual(tracePrimaryInput({prompt:'User task',model:'selected model'}),{prompt:'User task'});
assert.deepEqual(tracePrimaryInput({capture_status:'metadata_only',prompt:'real user data'}),{capture_status:'metadata_only',prompt:'real user data'});
""")


def test_dashboard_json_rejects_http_and_business_failures():
    source = extract("async function fetchDashboardJson(", "const ACTIVITY_MODES=")
    run_javascript(source, """
let response={ok:true,status:200,json:async()=>({success:true,items:[]})};
const apiFetch=async()=>response;
(async()=>{
  assert.deepEqual(await fetchDashboardJson('/test'),{success:true,items:[]});
  response={ok:true,status:200,json:async()=>({success:false,error:'operation refused'})};
  await assert.rejects(fetchDashboardJson('/test'),/operation refused/);
  response={ok:false,status:503,json:async()=>({error:'service unavailable'})};
  await assert.rejects(fetchDashboardJson('/test'),/service unavailable/);
  response={ok:false,status:502,json:async()=>{throw Error('invalid JSON')}};
  await assert.rejects(fetchDashboardJson('/test'),/502/);
})();
""")


def test_task_counts_distinguish_missing_invalid_and_explicit_zero_totals():
    source = extract("let agentOsTasks=[]", "$('agentOsTasksMore')?.addEventListener")
    source += extract("function renderAgentOsView(){", "function renderAgentOsLoadErrors(){")
    run_javascript(source, """
const nodes=new Map();
const $=id=>{if(!nodes.has(id))nodes.set(id,{value:'',textContent:''});return nodes.get(id)};
const rows=()=>{},renderAgentOsLoadErrors=()=>{};
let taskPage={tasks:[{task_id:'one',status:'active'}]};
const fetchDashboardJson=async path=>path.split('?')[0].endsWith('/tasks')?taskPage:{records:[],incidents:[]};
(async()=>{
  for(const value of [undefined,null,'0',false,-1,1.5,Infinity]){
    taskPage={tasks:[{task_id:'one',status:'active'}],total_count:value,active_count:value};
    await loadAgentOsView();
    assert.match($('agentOsSummary').textContent,/1 shown · 1 loaded · Task total unavailable/);
    assert.match($('agentOsState').textContent,/Active count unavailable/);
    assert.equal($('agentOsTasksMore').hidden,true);
    assert.equal($('agentOsTasksMore').disabled,true);
  }
  taskPage={tasks:[],total_count:0,active_count:0,next_offset:0};
  await loadAgentOsView();
  assert.match($('agentOsState').textContent,/0 active · 0 total tasks/);
  taskPage={tasks:[{task_id:'one',status:'active'}],total_count:201,active_count:7,next_offset:100};
  await loadAgentOsView();
  assert.match($('agentOsState').textContent,/7 active · 201 total tasks/);
  assert.match($('agentOsSummary').textContent,/1 shown · 1 loaded · 201 total tasks/);
  assert.equal($('agentOsTasksMore').hidden,false);
  assert.equal($('agentOsTasksMore').disabled,false);
  assert.equal($('agentOsTasksMore').textContent,'Load next 100 tasks');
})();
""")


def test_agent_os_scoped_pages_follow_only_an_advancing_cursor():
    source = extract("let agentOsTasks=[]", "$('agentOsTasksMore')?.addEventListener")
    source += extract("function renderAgentOsView(){", "function renderAgentOsLoadErrors(){")
    run_javascript(source, """
const nodes=new Map();
const $=id=>{if(!nodes.has(id))nodes.set(id,{value:'',textContent:''});return nodes.get(id)};
const rows=()=>{},renderAgentOsLoadErrors=()=>{};
const requested=[],otherRequests=[];
let page={tasks:[{task_id:'one'}],count_scope:'repository',total_count:null,has_more:true,next_offset:1};
const fetchDashboardJson=async(path,options)=>{
  const separator=path.includes('?')?'&':'?';
  const scopedPath=options.unscoped?path:path+separator+'root='+encodeURIComponent($('agentOsRoot').value.trim());
  const url=new URL(scopedPath,'http://localhost');
  if(!url.pathname.endsWith('/tasks')){otherRequests.push(url.pathname);return {records:[],incidents:[]}}
  requested.push({scope:url.searchParams.get('root'),offset:url.searchParams.get('offset'),unscoped:options.unscoped});
  return page;
};
(async()=>{
  $('agentOsRoot').value='C:/repo';
  await loadAgentOsView();
  assert.deepEqual(requested[0],{scope:'C:/repo',offset:'0',unscoped:false});
  assert.equal($('agentOsTasksMore').hidden,false);
  page={tasks:[{task_id:'two'}],count_scope:'repository',total_count:3,has_more:true,next_offset:2};
  await loadAgentOsView({appendTasks:true});
  assert.equal(requested[1].offset,'1');
  assert.deepEqual(agentOsTasks.map(task=>task.task_id),['one','two']);
  assert.match($('agentOsSummary').textContent,/3 total tasks in this repository/);
  page={tasks:[],count_scope:'repository',total_count:null,has_more:true,next_offset:2,query_truncated:true};
  await loadAgentOsView({appendTasks:true});
  assert.equal($('agentOsTasksMore').hidden,true);
  assert.match($('agentOsSummary').textContent,/Task list incomplete/);
  await loadAgentOsView({appendTasks:true});
  assert.equal(requested.length,3);
  assert.deepEqual(otherRequests,['/api/agent-state/memory','/api/agent-state/incidents']);
  $('agentOsRoot').value='all';
  page={tasks:[],total_count:0,active_count:0,has_more:false,next_offset:0};
  await loadAgentOsView();
  assert.deepEqual(requested[3],{scope:null,offset:'0',unscoped:true});
  assert.doesNotMatch($('agentOsSummary').textContent,/Task list incomplete/);
})().catch(error=>{console.error(error);process.exitCode=1});
""")


def test_agent_os_partial_failure_remains_visible_after_filtering():
    source = extract("let agentOsTasks=[]", "$('agentOsTasksMore')?.addEventListener")
    run_javascript(source, """
let renders=0;
const $=()=>({value:"C:/repo"});
const renderAgentOsView=()=>renders++;
const fetchDashboardJson=async path=>{
  if(path.split('?')[0].endsWith('/tasks'))throw Error('tasks unavailable');
  return path.split('?')[0].endsWith('/memory')?{records:[{key:'fact'}]}:{incidents:[]};
};
const post=async()=>({incidents:[]});
(async()=>{
  await loadAgentOsView();
  assert.equal(renders,1);
  assert.match(agentOsLoadErrors.tasks,/tasks unavailable/);
  assert.equal(agentOsMemories.length,1);
  assert.equal(agentOsLoadErrors.memory,undefined);
})();
""")


def test_worktree_and_arena_failures_do_not_look_successful():
    source = extract("async function loadWorktrees()", "let cachedTrajTasks=")
    setup = """
const nodes={},handlers={},alerts=[];
const $=id=>nodes[id]??=( {value:'C:/missing',textContent:'',innerHTML:'',disabled:false,addEventListener:(_,fn)=>handlers[id]=fn} );
const document={addEventListener:()=>{}};
"""
    run_javascript(setup + source, """
const esc=s=>String(s).replaceAll('<','&lt;');
const rows=()=>{};
const apiFetch=async()=>{throw Error('use checked JSON loader')};
const fetchDashboardJson=async()=>{throw Error('not a repository')};
const post=async()=>({success:false,error:'model unavailable'});
const alert=s=>alerts.push(s);
(async()=>{
  await loadWorktrees();
  assert.equal($('worktreeSummary').textContent,'Worktrees unavailable');
  assert.match($('worktreesTable').innerHTML,/not a repository/);
  await handlers.arenaRunBtn();
  assert.match($('arenaFastStats').innerHTML,/Error/);
  assert.match($('arenaSmartOutput').textContent,/model unavailable/);
  assert.equal($('arenaRunBtn').disabled,false);
})();
""")


def test_worktree_empty_root_does_not_query_implicit_repository():
    source = extract("async function loadWorktrees()", "$('refreshWorktreesBtn')")
    run_javascript(source, """
const nodes={};
const $=id=>nodes[id]??={value:'',textContent:'',innerHTML:'',disabled:false};
const fetchDashboardJson=async()=>{throw Error('must not query implicit root')};
(async()=>{
  await loadWorktrees();
  assert.match($('worktreeSummary').textContent,/Choose a repository/);
  assert.equal($('pruneWorktreesBtn').disabled,true);
})();
""")


def test_telemetry_availability_distinguishes_zero_missing_and_dropped_data():
    assert "function dashboardTelemetryState" in DASHBOARD_HTML
    source = extract("function dashboardTelemetryState", "function dashboardHealth(")
    run_javascript(source, """
const empty=dashboardTelemetryState({});
assert.equal(empty.available,false);
assert.equal(dashboardTelemetryState({enabled:false}).available,false);
assert.equal(dashboardTelemetryState({data_available:false,net_cloud_token_delta_est:0}).available,false);
const zero=dashboardTelemetryState({data_available:true,net_cloud_token_delta_est:0,writer:{activity_observed:true,accounting_balanced:true,dropped:0,writer_errors:0,pending:0},cohorts:{agent_http:{events:0,failures:0},policy_rejection:{events:0}}});
assert.equal(zero.available,true);
assert.equal(zero.complete,true);
const missing=dashboardTelemetryState({data_available:true,writer:{activity_observed:true,accounting_balanced:true}});
assert.equal(missing.complete,false);
assert.equal(missing.dropped,null);
const missingLatency=dashboardTelemetryState({data_available:true,writer:{activity_observed:true,accounting_balanced:true,dropped:0,writer_errors:0,pending:0},cohorts:{agent_http:{events:3,failures:0},policy_rejection:{events:0}}});
assert.equal(missingLatency.metricsAvailable,false);
assert.equal(missingLatency.complete,false);
assert.equal(dashboardTelemetryState({data_available:true,writer:{activity_observed:true,accounting_balanced:true,dropped:4}}).complete,false);
assert.equal(dashboardTelemetryState({data_available:true,writer:{activity_observed:true,accounting_balanced:true,writer_errors:2}}).complete,false);
assert.equal(dashboardTelemetryState({data_available:true,writer:{activity_observed:true,accounting_balanced:true},accounting_boundary_incomplete:true}).complete,false);
assert.equal(dashboardTelemetryState({data_available:true,stale:true}).available,false);
assert.equal(formatEstimatedUsd(0.0008),'≈ $0.0008');
assert.equal(formatEstimatedUsd(0),'≈ $0.00');
assert.equal(formatEstimatedUsd(-0.0008),'≈ −$0.0008');
assert.equal(formatEstimatedUsd(1.234),'≈ $1.23');
""")


def test_aggregate_health_exposes_telemetry_faults_without_runtime_offline():
    source = extract("function dashboardPreprocessingHealth(", "function dashboardFreshness(")
    run_javascript(source, """
const base={hub_online:true,ollama_online:true,headless:{state:'running'}};
assert.equal(dashboardHealth(base).level,'attention');
assert.equal(dashboardHealth(base).data_completeness,'unknown');
const incomplete=dashboardHealth({...base,observability:{data_available:true,writer:{activity_observed:true,accounting_balanced:true,dropped:12}}});
assert.equal(incomplete.level,'attention');
assert.match(incomplete.reason,/telemetry coverage is incomplete/i);
const unavailable=dashboardHealth({...base,observability:{data_available:false}});
assert.equal(unavailable.level,'attention');
assert.match(unavailable.reason,/telemetry data is unavailable or stale/i);
assert.equal(dashboardHealth({...base,observability:{data_available:true,writer:{activity_observed:true,accounting_balanced:true,dropped:0,writer_errors:0,pending:0},cohorts:{agent_http:{events:0,failures:0},policy_rejection:{events:0}}}}).level,'healthy');
assert.equal(dashboardHealth({...base,degraded:true,dependency_status:{'preprocessing.status':{degraded:true}}}).level,'attention');
""")


def test_overview_health_separates_liveness_completeness_and_function_health():
    source = extract("function dashboardPreprocessingHealth(", "function dashboardFreshness(")
    run_javascript(source, """
const base={hub_online:true,ollama_online:true,headless:{state:'running'}};
const healthy=dashboardHealth({...base,observability:{data_available:true,writer:{activity_observed:true,accounting_balanced:true,dropped:0,writer_errors:0,pending:0},cohorts:{agent_http:{events:0,failures:0},policy_rejection:{events:0}}},preprocessing:{projects:[]}});
assert.equal(healthy.process_liveness,'live');
assert.equal(healthy.data_completeness,'complete');
assert.equal(healthy.functional_health,'healthy');
const telemetryMissing=dashboardHealth({...base,observability:{data_available:false},preprocessing:{projects:[]}});
assert.equal(telemetryMissing.process_liveness,'live');
assert.equal(telemetryMissing.data_completeness,'unavailable');
assert.equal(telemetryMissing.functional_health,'healthy');
const offline=dashboardHealth({...base,hub_online:false,observability:{data_available:true,writer:{activity_observed:true,accounting_balanced:true,dropped:0,writer_errors:0,pending:0},cohorts:{agent_http:{events:0,failures:0},policy_rejection:{events:0}}},preprocessing:{projects:[]}});
assert.equal(offline.process_liveness,'offline');
assert.equal(offline.functional_health,'degraded');
const projectFailed=dashboardHealth({...base,observability:{data_available:true,writer:{activity_observed:true,accounting_balanced:true,dropped:0,writer_errors:0,pending:0},cohorts:{agent_http:{events:0,failures:0},policy_rejection:{events:0}}},preprocessing:{projects:[{status:'error'}]}});
assert.equal(projectFailed.process_liveness,'live');
assert.equal(projectFailed.data_completeness,'complete');
assert.equal(projectFailed.functional_health,'degraded');
""")


def test_overview_history_never_turns_missing_metrics_into_zero():
    source = extract("function dashboardPreprocessingHealth(", "function redactDiagnostic(")
    run_javascript(source, """
const nodes={};
const $=id=>nodes[id]??={textContent:'',className:'',style:{},onclick:null};
const switchTab=()=>{};
const age=value=>`${Math.round(value)}ms`;
let lastOverviewAnnouncement='';
const base={hub_online:true,ollama_online:true,headless:{state:'running'},updated_at:Date.now(),preprocessing:{projects:[]}};
renderOverviewHealth({...base,observability:{data_available:true,writer:{activity_observed:true,accounting_balanced:true,dropped:0,writer_errors:0,pending:0},cohorts:{agent_http:{},policy_rejection:{}}}});
assert.match(nodes.overviewHistorySummary.textContent,/unknown request failures/i);
assert.match(nodes.overviewHistorySummary.textContent,/unknown policy rejections/i);
assert.match(nodes.overviewHistorySummary.textContent,/0 telemetry queue drops/i);
assert.match(nodes.overviewHealthEvidence.textContent,/data completeness: incomplete/i);
assert.match(nodes.overviewHealthEvidence.textContent,/Active API requests: unknown/i);
renderOverviewHealth({...base,observability:{data_available:true,writer:{activity_observed:true,accounting_balanced:true,dropped:0,writer_errors:0,pending:0},cohorts:{agent_http:{events:0,failures:0},policy_rejection:{events:0}}}});
assert.match(nodes.overviewHistorySummary.textContent,/0 request failures/i);
assert.match(nodes.overviewHistorySummary.textContent,/0 policy rejections/i);
""")


def test_overview_telemetry_cards_keep_absent_values_unknown():
    source = extract("function dashboardTelemetryState(", "function preprocessingSummary(")
    run_javascript(source, """
const nodes={};
const $=id=>nodes[id]??={textContent:'',classList:{toggle:()=>{}}};
const n=value=>Number(value||0).toLocaleString();
const sloScope='process';
renderTelemetryMetrics({data_available:true,writer:{activity_observed:true,accounting_balanced:true}});
assert.equal(nodes.tokensSaved.textContent,'unknown');
assert.match(nodes.efficiencyBreakdown.textContent,/Accounted calls: unknown/);
assert.match(nodes.efficiencyBreakdown.textContent,/unknown records dropped/);
assert.match(nodes.efficiencyBreakdown.textContent,/unknown pending/);
""")


def test_telemetry_charts_skip_missing_latency_and_wait_points():
    source = extract("function telemetryPeriod(", "function dashboardHealth(")
    run_javascript(source, """
let lastChartSnapshot=null,lastChartScope=null;
const latencySparkData=[],throughputSparkData=[],liveChartLatency=[],liveChartQueue=[];
recordTelemetrySnapshot({scope:'process',data_available:true,cohorts:{agent_http:{events:5}}});
assert.equal(latencySparkData.length,0);
assert.deepEqual(throughputSparkData,[5]);
assert.equal(liveChartLatency.length,0);
assert.equal(liveChartQueue.length,0);
""")


def test_telemetry_breakdown_shows_writer_acceptance_and_loss_counters():
    source = extract("function dashboardTelemetryState", "function preprocessingSummary(")
    run_javascript(source, """
const nodes={
  efficiencyStatus:{textContent:'',classList:{toggle(){}}},
  efficiencyBreakdown:{textContent:''},
};
globalThis.$=id=>nodes[id]||null;
globalThis.sloScope='process';
globalThis.n=value=>String(value??'unknown');
renderTelemetryMetrics({
  data_available:true,
  net_cloud_token_delta_est:0,
  tool_accounting_events:0,
  detail:{incomplete:true},
  writer:{accepted:9,written:7,dropped:1,writer_errors:2,activity_observed:true,accounting_balanced:true},
});
assert.match(nodes.efficiencyStatus.textContent,/Since restart · Incomplete telemetry/);
assert.match(nodes.efficiencyBreakdown.textContent,/Writer: 9 accepted; 7 written; 1 records dropped; 2 caught error attempts/);
""")


def test_failed_project_action_is_visible_and_does_not_refresh_as_success():
    source = extract("async function projectAction(root, action)", "$('regProjectBtn').onclick")
    run_javascript(source, """
let messages=[],polls=0;
const alert=message=>messages.push(message);
const pollStatus=async()=>{polls++};
let post=async()=>({success:false,error:'project unavailable'});
(async()=>{
  await projectAction('C:/repo','refresh');
  assert.equal(polls,0);
  assert.match(messages[0],/project unavailable/);
  post=async()=>({success:true});
  await projectAction('C:/repo','pause');
  assert.equal(polls,1);
})().catch(error=>{console.error(error);process.exitCode=1});
""")


def test_preprocessing_summary_separates_project_count_from_capacity():
    assert "function preprocessingSummary" in DASHBOARD_HTML
    source = extract("function preprocessingSummary", "function dashboardHealth(")
    run_javascript(source, """
const projects=Array.from({length:58},(_,index)=>({status:index<4?'running':'idle'}));
const running=preprocessingSummary({projects,max_preprocessing_projects:3});
assert.equal(running.available,true);
assert.match(running.text,/58 registered/);
assert.match(running.text,/4 currently running/);
assert.match(running.text,/3 concurrent slots/);
assert(!running.text.includes('4/3'));
assert.equal(preprocessingSummary({success:false}).available,false);
assert.equal(preprocessingSummary({}, {'preprocessing.status':{degraded:true}}).available,false);
""")


def test_metric_cards_hide_false_zero_and_explain_partial_estimates():
    assert "function renderTelemetryMetrics" in DASHBOARD_HTML
    source = extract("function dashboardTelemetryState", "function dashboardHealth(")
    run_javascript(source, """
const nodes={};
const $=id=>nodes[id]||(nodes[id]={textContent:'0',classList:{toggle(){}}});
const n=value=>String(Number(value)||0);
let sloScope='process';
renderTelemetryMetrics({data_available:false});
assert.equal(nodes.tokensSaved.textContent,'Unavailable');
assert.equal(nodes.dollarsSaved.textContent,'Unavailable');
assert.match(nodes.efficiencyStatus.textContent,/unavailable/i);
renderTelemetryMetrics({data_available:true,net_cloud_token_delta_est:0,tool_accounting_events:0,writer:{activity_observed:true,accounting_balanced:true}});
assert.equal(nodes.tokensSaved.textContent,'0');
assert.match(nodes.tokensSavedSub.textContent,/No accounted calls/);
renderTelemetryMetrics({data_available:true,net_cloud_token_delta_est:-42,estimated_savings_usd:-0.0008,tool_accounting_events:2,writer:{activity_observed:true,accounting_balanced:true,dropped:4}});
assert.match(nodes.dollarsSaved.textContent,/^≈ .* [.][.] ≈ .*/);
assert.match(nodes.efficiencyStatus.textContent,/Incomplete/);
assert.match(nodes.tokensSavedSub.textContent,/Since restart/);
assert.match(nodes.efficiencyBreakdown.textContent,/4 records dropped/);
""")


def test_configuration_controls_stay_disabled_until_loaded_and_after_error():
    assert "function setConfigFormReady" in DASHBOARD_HTML
    source = extract("function setConfigFormReady", "$('cfgReload').onclick=loadConfigView;")
    run_javascript(source, """
const nodes={};
const $=id=>nodes[id]||(nodes[id]={disabled:false,textContent:'',checked:false});
const controls=[{disabled:false},{disabled:false}];
const document={querySelectorAll:()=>controls};
let finish;
let apiFetch=()=>new Promise(resolve=>{finish=resolve});
(async()=>{
  const pending=loadConfigView();
  assert(controls.every(c=>c.disabled));
  assert.equal(nodes.cfgSave.disabled,true);
  finish({ok:true,json:async()=>({success:true,config:{features:{repo:true}}})});
  await pending;
  assert(controls.every(c=>!c.disabled));
  assert.equal(nodes.cfgSave.disabled,false);
  apiFetch=async()=>{throw Error('offline')};
  await loadConfigView();
  assert.equal(nodes.cfgSave.disabled,true);
  assert.equal(nodes.cfgReset.disabled,true);
  assert.match(nodes.cfgStatus.textContent,/offline/);
})().catch(error=>{console.error(error);process.exitCode=1});
""")



def test_kanban_compact_mode_toggle_and_card_expansion():
    assert 'id="coordCompactBtn"' in DASHBOARD_HTML
    assert ".kanban-card.compact" in DASHBOARD_HTML
    assert ".kanban-card-collapsible" in DASHBOARD_HTML
    assert "toggleKanbanCompact" in DASHBOARD_HTML
    assert "toggleCardCompact" in DASHBOARD_HTML

    source = extract("let kanbanCompact = true;", "function renderSemaphoresTable(){")
    run_javascript(source, """
const nodes={
  coordCompactBtn:{textContent:'▤ Compact (On)'},
  kanbanBoardContainer:{innerHTML:''},
  coordBoardSearch:{value:''},
  coordBoardSummaryText:{textContent:''}
};
const $=id=>nodes[id]||null;
const esc=s=>String(s);
const coordinationLoadErrors={};
const cachedPlanBoard={project_root:'repo',columns:{in_progress:[]}};
const cachedBoardItems=[
  {plan_id:'p1',task_id:'t1',title:'First Task',description:'Deep description here',next_action:'Fix bug',status:'in_progress'}
];

renderKanbanBoard();
assert.match(nodes.kanbanBoardContainer.innerHTML, /class="kanban-card compact/);
assert.match(nodes.kanbanBoardContainer.innerHTML, /class="kanban-card-collapsible"/);
assert.match(nodes.kanbanBoardContainer.innerHTML, /toggleCardCompact/);
assert.match(nodes.kanbanBoardContainer.innerHTML, /▼/);

// Expand card t1
toggleCardCompact('t1');
assert.match(nodes.kanbanBoardContainer.innerHTML, /class="kanban-card compact expanded/);
assert.match(nodes.kanbanBoardContainer.innerHTML, /▲/);

// Toggle global compact mode off
toggleKanbanCompact();
assert.equal(nodes.coordCompactBtn.textContent, '▤ Compact (Off)');
assert(!nodes.kanbanBoardContainer.innerHTML.includes('class="kanban-card compact'));
""")


def test_purge_all_statistics_control_and_modal_confirmation():
    assert 'id="purgeStatsBtn"' in DASHBOARD_HTML
    assert 'data-control-action="purge_stats"' in DASHBOARD_HTML

    source = extract("function openControlConfirmation(action){", "$('optDbBtn').onclick")
    run_javascript(source, """
const nodes={
  modalTitle:{textContent:''},
  modalLive:{textContent:''},
  modalBody:{innerHTML:''},
  modalBg:{classList:{add(c){this.open=true}}},
  modalClose:{click(){this.closed=true}},
  confirmControlAction:{onclick:null}
};
const $=id=>nodes[id]||null;
const esc=s=>String(s);
let posted=null;
const post=async(url,payload)=>{posted={url,payload};return {success:true}};

openControlConfirmation('purge_stats');
assert.equal(nodes.modalTitle.textContent, 'Purge all statistics');
assert.match(nodes.modalBody.innerHTML, /All recorded telemetry/);
assert(nodes.confirmControlAction);

(async()=>{
  await nodes.confirmControlAction.onclick();
  assert.equal(posted.url, '/api/telemetry/endpoint-stats/reset');
  assert.equal(posted.payload.purge_telemetry, true);
  assert.equal(nodes.modalClose.closed, true);
})().catch(error=>{console.error(error);process.exitCode=1});
""")


def test_preprocessing_progress_weighted_and_phase_step_display():
    from local_ai_hub.preprocess import ProjectPreprocessor
    # Test non-linear weights: RAG has high weight (40), AST code_index has 10
    assert ProjectPreprocessor.calculate_overall_progress("inventory", 100.0) == 2.0
    assert ProjectPreprocessor.calculate_overall_progress("code_index", 50.0) == 10.0
    assert ProjectPreprocessor.calculate_overall_progress("rag", 50.0) == 50.0
    assert ProjectPreprocessor.calculate_overall_progress("complete", 100.0, is_complete=True) == 100.0

    # In dashboard: ensure phase step derived from PHASES.findIndex + 1 (not stuck at 1/13)
    assert "currentStep=phaseIndex>=0?phaseIndex+1" in DASHBOARD_HTML
    assert "phaseDetailText=isComplete?'100% complete'" in DASHBOARD_HTML
    assert "${esc(phaseDetailText)}" in DASHBOARD_HTML


def test_button_loading_state_helper_and_feedback():
    assert "function setButtonLoading" in DASHBOARD_HTML
    assert ".btn.is-loading" in DASHBOARD_HTML
    assert ".btn-spinner" in DASHBOARD_HTML

    source = extract("function setButtonLoading(btn, isLoading, loadingText){", "function dashboardPreprocessingHealth")
    run_javascript(source, """
const btn={
  textContent:'Save Changes',
  innerHTML:'<b>Save Changes</b>',
  disabled:false,
  classList:{
    add(c){this[c]=true},
    remove(c){this[c]=false}
  },
  dataset:{}
};
const esc=s=>String(s);

// Activate loading
setButtonLoading(btn, true, 'Saving…');
assert.equal(btn.disabled, true);
assert.equal(btn.classList['is-loading'], true);
assert.match(btn.innerHTML, /btn-spinner/);
assert.match(btn.innerHTML, /Saving…/);

// Deactivate loading
setButtonLoading(btn, false);
assert.equal(btn.disabled, false);
assert.equal(btn.classList['is-loading'], false);
assert.equal(btn.innerHTML, '<b>Save Changes</b>');
""")
