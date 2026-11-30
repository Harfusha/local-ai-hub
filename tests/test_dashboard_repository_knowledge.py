import shutil
import subprocess
from pathlib import Path

import pytest


def test_projects_knowledge_ui_uses_scoped_query_and_operator_review_flow():
    html = (Path(__file__).parents[1] / "src/local_ai_hub/ui_static/dashboard.html").read_text(encoding="utf-8")

    assert 'id="knowledgeWorkspace"' in html
    assert 'id="knowledgeRoot"' in html
    assert "post('/api/repo/knowledge/query'" in html
    assert "knowledgeManage('preview_review'" in html
    assert "knowledgeManage('save_review'" in html
    assert "knowledgeManage('preview_remediation'" in html
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    assert "post('/api/agent-state/tasks'" in html
    assert 'id="knowledgeRemediationCreateBtn" disabled' in html
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
    assert "post('/api/agent-state/tasks'" in html
    assert 'id="knowledgeRemediationCreateBtn" disabled' in html
>>>>>>> codex/pr9-v4-completion
=======
    assert "post('/api/agent-state/tasks'" in html
    assert 'id="knowledgeRemediationCreateBtn" disabled' in html
>>>>>>> codex/pr9-v4-final-publish-20261130
    assert 'id="knowledgeReviewApplyBtn" disabled' in html
    assert "node.textContent=" in html


<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
def test_remediation_preview_creates_only_the_current_finding_task():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for dashboard behavior checks")
    html = (Path(__file__).parents[1] / "src/local_ai_hub/ui_static/dashboard.html").read_text(encoding="utf-8")
    assert 'id="knowledgeRemediationCreateBtn" disabled' in html
    start = html.index("async function knowledgePreviewRemediation()")
    end = html.index("async function knowledgePreviewRecord()", start)
    source = html[start:end]
    harness = r"""
const finding={id:'f-123',subject_digest:'sha256-current'};
const contract={goal:'Resolve finding',acceptance_criteria:['Revalidate current source']};
let currentContract=contract;
const calls=[];
const createButton={disabled:true};
const knowledgeSelectedFinding=()=>finding;
const knowledgeRootValue=()=>'/repo';
const knowledgeManage=async(...args)=>{calls.push(['manage',...args]);return {success:true,preview:true,contract:currentContract}};
const post=async(...args)=>{calls.push(['post',...args]);return {success:true,task:{task_id:'task-1'}}};
const knowledgeShow=()=>{};
const knowledgeSetStatus=()=>{};
const $=id=>id==='knowledgeRemediationCreateBtn'?createButton:null;
const loadAgentOsView=async()=>{};
const renderTaskModal=task=>calls.push(['render',task]);
let knowledgeRemediationPreview=null;
const knowledgeResetRemediationPreview=()=>{knowledgeRemediationPreview=null;createButton.disabled=true};
"""
    assertions = r"""
(async()=>{
  await knowledgePreviewRemediation();
  assert.equal(createButton.disabled,false);
  assert.deepEqual(calls[0],['manage','preview_remediation',{finding_id:'f-123',subject_digest:'sha256-current'}]);
  await knowledgeCreateRemediationTask();
  const create=calls.find(call=>call[0]==='post');
  assert.equal(create[1],'/api/agent-state/tasks');
  assert.deepEqual(create[2],{action:'create',root:'/repo',contract});
  assert.equal(calls.at(-1)[0],'render');
  assert.equal(createButton.disabled,true);
  await knowledgePreviewRemediation();
  finding.subject_digest='sha256-changed';
  await knowledgeCreateRemediationTask();
  assert.equal(calls.filter(call=>call[0]==='post').length,1);
  finding.subject_digest='sha256-current';
  await knowledgePreviewRemediation();
  currentContract={goal:'Changed review state'};
  await knowledgeCreateRemediationTask();
  assert.equal(calls.filter(call=>call[0]==='post').length,1);
})().catch(error=>{console.error(error);process.exitCode=1});
"""
    result = subprocess.run([node, "-e", "const assert=require('node:assert/strict');\n" + harness + "\n" + source + "\n" + assertions], capture_output=True, text=True, timeout=10, check=False)
    assert result.returncode == 0, result.stderr or result.stdout


<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
def test_knowledge_declaration_editor_requires_preview_before_operator_publish():
    html = (Path(__file__).parents[1] / "src/local_ai_hub/ui_static/dashboard.html").read_text(encoding="utf-8")
    assert 'id="knowledgeRecordJson"' in html
    assert 'id="knowledgeRecordPublishBtn" disabled' in html
    assert "knowledgeManage('preview_edit'" in html
    assert "knowledgeManage('save_edit'" in html
    assert "preview_digest:result.preview_digest" in html
    assert "knowledgeRecordJson')?.addEventListener('input',knowledgeResetRecordPreview)" in html


<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
def test_knowledge_query_status_distinguishes_declarations_from_verified_answer():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for dashboard behavior checks")
    html = (Path(__file__).parents[1] / "src/local_ai_hub/ui_static/dashboard.html").read_text(encoding="utf-8")
    start = html.index("async function knowledgeQuery()")
    end = html.index("async function knowledgeImpact()", start)
    source = html[start:end]
    result = subprocess.run([node, "-e", "const assert=require('node:assert/strict');\n" + source + "\n" + r"""
const statuses=[];
let response;
const knowledgeRootValue=()=>'/tmp/project';
const $=id=>({value:'payment timeout'});
const post=async()=>response;
const knowledgeShow=()=>{};
const knowledgeSetStatus=(message,isError=false)=>statuses.push({message,isError});
(async()=>{
  response={success:true,answer_status:'declarations_only',match_count:1};
  await knowledgeQuery();
  assert.match(statuses.at(-1).message,/declaration/i);
  assert.match(statuses.at(-1).message,/evidence.*not verified/i);
  response={success:true,answer_status:'declarations_only',match_count:0};
  await knowledgeQuery();
  assert.match(statuses.at(-1).message,/no matching.*declaration/i);
  response={success:true,answer_status:'future_unknown_status',match_count:1};
  await knowledgeQuery();
  assert.match(statuses.at(-1).message,/status unavailable/i);
  response={success:false,answer_status:'declarations_only',match_count:1};
  await knowledgeQuery();
  assert.equal(statuses.at(-1).message,'Query incomplete; inspect its status.');
})().catch(error=>{console.error(error);process.exitCode=1});
"""], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr or result.stdout


<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
def test_knowledge_record_publish_uses_the_exact_preview():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for dashboard behavior checks")
    html = (Path(__file__).parents[1] / "src/local_ai_hub/ui_static/dashboard.html").read_text(encoding="utf-8")
    reset_start = html.index("function knowledgeResetRecordPreview()")
    reset_end = html.index("\n", reset_start)
    record_start = html.index("async function knowledgePreviewRecord()")
    record_end = html.index("function bindKnowledgeUI()", record_start)
    source = html[reset_start:reset_end] + "\n" + html[record_start:record_end]
    result = subprocess.run([node, "-e", "const assert=require('node:assert/strict');\n" + source + "\n" + r"""
const nodes={knowledgeRecordJson:{value:''},knowledgeRecordPublishBtn:{disabled:true}};
const $=id=>nodes[id];
let calls=[];
let writableMode=true;
const knowledgeManage=async(action,fields)=>{calls.push({action,fields});return action==='preview_edit'?{success:true,after:fields.record,expected_revision:'',preview_digest:'reviewed-digest',writable_mode:writableMode}:{success:true}};
const knowledgeShow=()=>{},knowledgeSetStatus=()=>{},knowledgeRefreshInbox=async()=>{};
let knowledgeRecordPreview=null;
(async()=>{
  nodes.knowledgeRecordJson.value='{';
  await knowledgePreviewRecord();
  assert.equal(calls.length,0);
  nodes.knowledgeRecordJson.value=JSON.stringify({kind:'process',id:'order.reschedule'});
  writableMode=false;
  await knowledgePreviewRecord();
  assert.equal(nodes.knowledgeRecordPublishBtn.disabled,true);
  writableMode=true;
  await knowledgePreviewRecord();
  assert.equal(nodes.knowledgeRecordPublishBtn.disabled,false);
  assert.equal(knowledgeRecordPreview.preview_digest,'reviewed-digest');
  await knowledgePublishRecord();
  assert.equal(calls[2].action,'save_edit');
  assert.equal(calls[2].fields.preview_digest,'reviewed-digest');
  assert.equal(calls[2].fields.apply,true);
  assert.equal(nodes.knowledgeRecordPublishBtn.disabled,true);
})().catch(error=>{console.error(error);process.exitCode=1});
"""], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr or result.stdout


def test_dashboard_inline_javascript_parses(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required to parse dashboard JavaScript")
    html = (Path(__file__).parents[1] / "src/local_ai_hub/ui_static/dashboard.html").read_text(encoding="utf-8")
    script = html.split("<script>", 1)[1].split("</script>", 1)[0]
    script_path = tmp_path / "dashboard.js"
    script_path.write_text(script, encoding="utf-8")
    result = subprocess.run([node, "--check", str(script_path)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
