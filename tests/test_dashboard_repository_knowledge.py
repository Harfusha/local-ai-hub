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
    assert 'id="knowledgeReviewApplyBtn" disabled' in html
    assert "node.textContent=" in html


def test_knowledge_declaration_editor_requires_preview_before_operator_publish():
    html = (Path(__file__).parents[1] / "src/local_ai_hub/ui_static/dashboard.html").read_text(encoding="utf-8")
    assert 'id="knowledgeRecordJson"' in html
    assert 'id="knowledgeRecordPublishBtn" disabled' in html
    assert "knowledgeManage('preview_edit'" in html
    assert "knowledgeManage('save_edit'" in html
    assert "preview_digest:result.preview_digest" in html
    assert "knowledgeRecordJson')?.addEventListener('input',knowledgeResetRecordPreview)" in html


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
