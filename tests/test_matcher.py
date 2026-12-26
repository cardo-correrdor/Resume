import json
from typing import Any

import anthropic
import httpx2
import pytest

from job_monitor.matcher import Matcher, MatchError
from job_monitor.sources import Link, Posting

POSTING = Posting("Acme", "Engineer", "https://acme.example/1")
MATCH = {"score": 80, "summary": "Fits.", "strengths": ["Python"], "gaps": []}


class FakeClaude:
    """Answers at the HTTP level, so the tests run the real SDK."""

    def __init__(self, answer: object, stop_reason: str = "end_turn", status: int = 200) -> None:
        self.requests: list[dict[str, Any]] = []
        self._answer = answer
        self._stop_reason = stop_reason
        self._status = status

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(json.loads(request.content))
        if self._status != 200:
            error = {"type": "invalid_request_error", "message": "too long"}
            return httpx2.Response(self._status, json={"type": "error", "error": error})
        text = self._answer if isinstance(self._answer, str) else json.dumps(self._answer)
        body = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-6",
            "content": [{"type": "text", "text": text}],
            "stop_reason": self._stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
        return httpx2.Response(200, json=body)

    def matcher(self, cv: str = "My CV") -> Matcher:
        http = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self.handle))
        client = anthropic.Anthropic(api_key="test", http_client=http, max_retries=0)
        return Matcher(client, "claude-opus-5-6", cv)


def test_score_sends_the_cv_as_cached_text_and_the_posting_as_user_text() -> None:
    claude = FakeClaude(MATCH)
    assert claude.matcher().score(POSTING, "We need Python").score == 80
    [request] = claude.requests
    [system] = request["system"]
    assert "My CV" in system["text"]
    assert system["cache_control"] == {"type": "ephemeral"}
    assert "We need Python" in request["messages"][0]["content"]
    assert "We need Python" not in system["text"]
    assert request["output_config"]["format"]["type"] == "json_schema"
    assert request["output_config"]["effort"] == "medium"


@pytest.mark.parametrize(
    "claude",
    [
        FakeClaude(MATCH, stop_reason="schema_enforcement_failed"),
        FakeClaude(MATCH, stop_reason="refusal"),
        FakeClaude('{"score": 8', stop_reason="max_tokens"),
        FakeClaude({**MATCH, "score": 101}),
        FakeClaude(MATCH, status=400),
    ],
)
def test_unusable_results_are_match_errors(claude: FakeClaude) -> None:
    with pytest.raises(MatchError):
        claude.matcher().score(POSTING, "text")


def test_link_numbers_out_of_range_are_ignored() -> None:
    links = [Link("About", "https://a.example/about"), Link("Job", "https://a.example/1")]
    claude = FakeClaude({"job_link_numbers": [1, 1, 7, -1]})
    assert claude.matcher().pick_job_links(links) == [links[1]]


def test_a_changed_cv_changes_the_criteria() -> None:
    claude = FakeClaude(MATCH)
    assert claude.matcher("a").criteria_id == claude.matcher("a").criteria_id
    assert claude.matcher("a").criteria_id != claude.matcher("b").criteria_id
