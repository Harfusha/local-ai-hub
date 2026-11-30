"""HTTP incident search requires an explicit nonempty query."""
import pytest

from local_ai_hub.http_server import Handler, RequestBodyError


@pytest.mark.parametrize("query", [None, "", "   ", "\x00"])
def test_incident_search_still_requires_a_real_query(query):
    payload = {"action": "find", "root": "C:/repository", "limit": 100}
    if query is not None:
        payload["query"] = query
    with pytest.raises(RequestBodyError, match="query is required"):
        Handler._validate_payload("/api/agent-state/incidents", payload)



def test_incident_search_accepts_an_explicit_nonempty_query():
    Handler._validate_payload("/api/agent-state/incidents", {
        "action": "find", "root": "C:/repository", "query": "timeout", "limit": 100,
    })

