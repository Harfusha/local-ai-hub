"""Runtime repository descriptions honor the existing safe native fallback contract."""
from unittest.mock import patch

from local_ai_hub.agent_instruction_contracts import HUB_FIRST_ROUTING, HUB_POST_CALL_FALLBACK
from local_ai_hub.features import FeatureSet
from local_ai_hub.mcp_tool_descriptions import describe_repo
from local_ai_hub.inprocess_transport import InProcessTransport
from local_ai_hub.operational_mode import OperationalModeSnapshot


def _description(*, tasks, lean, profile):
    features=FeatureSet.from_config({
        "features":{"tasks":tasks,"rag":True,"code_intelligence":True,"local_semantic_analysis":True},
        "server":{"auto_start_ollama":False},"ollama":{"enabled":tasks},
        "models":{"primary":"synthetic-text"} if tasks else {},
        "hardware":{"profile":profile},
    },execution_manifest={})
    assert features.tasks is tasks
    return describe_repo(features,lean,lambda value:value,
                         lambda actions:" Actions: "+", ".join(actions),
                         lambda *_:"",lambda *_:"")


def test_every_runtime_repo_profile_uses_exact_existing_fallback_clause():
    assert HUB_FIRST_ROUTING.count(HUB_POST_CALL_FALLBACK)==1
    for tasks,lean,profile in ((True,True,"high"),(True,False,"high"),
                               (False,True,"cpu"),(False,False,"cpu")):
        rendered=_description(tasks=tasks,lean=lean,profile=profile)
        assert rendered.count(HUB_POST_CALL_FALLBACK)==1
        assert "native fallback only when" not in rendered
        assert "`terminal=true`" in rendered and "`retryable=false`" in rendered
        assert "`operation_not_started=true`" in rendered and "`outcome_unknown=false`" in rendered
        assert "bounded native read after read-only transport failure" in rendered
        assert "never bypass authorization or repeat an unresolved mutation" in rendered
        if not tasks:
            assert "Local inference is disabled on this installation." in rendered


def test_actual_predispatch_mode_receipt_matches_advertised_safe_exception():
    # Invoke the exact transport admission projection without initializing
    # a transport, app, server, socket, model, or reading installed state.
    transport=object.__new__(InProcessTransport)
    transport.config={"server":{"state_dir":"synthetic-not-read"}}
    for mode in ("gaming","preprocessing","maintenance"):
        snapshot=OperationalModeSnapshot(mode,1,None)
        with patch("local_ai_hub.inprocess_transport.load_operational_mode",return_value=snapshot):
            blocked=transport._mode_rejection("context",True)
            assert blocked["error_code"]=="operational_mode_blocked"
            assert blocked["operation_not_started"] is True and blocked["outcome_unknown"] is False
            assert blocked["terminal"] is False and blocked["retryable"] is True
            if mode!="maintenance":
                assert transport._mode_rejection("source",False) is None
        # The existing safe exception is not the ordinary terminal-only rule.
        assert "explicit mode rejection with `operation_not_started=true` and `outcome_unknown=false`" in HUB_POST_CALL_FALLBACK
    with patch("local_ai_hub.inprocess_transport.load_operational_mode",
               return_value=OperationalModeSnapshot("active",1,None)):
        assert transport._mode_rejection("context",True) is None
