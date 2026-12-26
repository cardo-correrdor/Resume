import json
from email.message import EmailMessage
from typing import Any, Self

import httpx2
import polars as pl
import pytest
from conftest import fake_http

from job_monitor.config import Secrets
from job_monitor.notify import (
    DeliveryError,
    Notifier,
    RunReport,
    digest_message,
    plain_message,
    split_for_telegram,
)
from job_monitor.store import Channel

ROW = {
    "score": 88,
    "title": "Engineer <script>",
    "source": "Acme",
    "location": "Berlin",
    "url": 'https://acme.example/1?a="b"',
    "summary": "Fits.",
    "strengths": ["Python"],
    "gaps": ["Rust & Go"],
}


def test_digest_escapes_html_and_keeps_plain_text() -> None:
    message = digest_message(pl.DataFrame([ROW]), RunReport(3, 1, ["Beta: HTTP 403"]))
    assert message.subject == "Job monitor: 1 new match"
    assert "<script>" not in message.html_body
    assert '?a="b"' not in message.html_body
    assert "Rust &amp; Go" in message.html_body
    assert "[88] Engineer <script>" in message.text
    assert "Beta: HTTP 403" in message.text


def test_digest_without_matches_is_still_a_message() -> None:
    message = digest_message(pl.DataFrame([ROW]).clear(), RunReport(3, 0))
    assert message.text == "Job monitor: 0 new matches\n3 open postings read, 0 scored."


def test_digest_limits_the_problems() -> None:
    report = RunReport(problems=[f"problem {number}" for number in range(12)])
    text = digest_message(pl.DataFrame([ROW]).clear(), report).text
    assert "problem 9" in text
    assert "problem 10" not in text
    assert "2 more problems" in text


def test_split_keeps_blocks_together_and_obeys_the_limit() -> None:
    assert split_for_telegram(["a", "b"]) == ["a\n\nb"]
    assert split_for_telegram(["a" * 3000, "b" * 3000]) == ["a" * 3000, "b" * 3000]
    emoji = "\N{ROCKET}" * 5000
    parts = split_for_telegram([emoji])
    assert "".join(parts) == emoji
    assert all(len(part.encode("utf-16-le")) // 2 <= 4096 for part in parts)


def test_telegram_sends_only_to_the_operator(secrets: Secrets) -> None:
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(200, json={"ok": True})

    Notifier(secrets, fake_http(handler)).send(Channel.TELEGRAM, plain_message("Hi", "text"))
    [request] = requests
    assert str(request.url) == "https://api.telegram.org/bot123:TOKEN/sendMessage"
    assert json.loads(request.content)["chat_id"] == "42"


def test_telegram_errors_do_not_contain_the_token(secrets: Secrets) -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError(f"cannot reach {request.url}")

    for handler in (refuse, lambda request: httpx2.Response(401, text="Unauthorized")):
        with pytest.raises(DeliveryError) as caught:
            Notifier(secrets, fake_http(handler)).send(Channel.TELEGRAM, plain_message("a", "b"))
        assert "TOKEN" not in str(caught.value)
        assert caught.value.__suppress_context__ or caught.value.__context__ is None
    assert "TOKEN" not in repr(secrets)


def test_gmail_sends_text_and_html_to_the_operator(
    secrets: Secrets, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[EmailMessage] = []

    class FakeSmtp:
        def __init__(self, *arguments: Any, **options: Any) -> None: ...
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *details: object) -> None: ...
        def login(self, user: str, password: str) -> None:
            assert (user, password) == ("me@example.com", "app-password")

        def send_message(self, email: EmailMessage) -> None:
            sent.append(email)

    monkeypatch.setattr("smtplib.SMTP_SSL", FakeSmtp)
    http = fake_http(lambda request: httpx2.Response(500))
    Notifier(secrets, http).send(Channel.GMAIL, plain_message("Hi", "text"))
    [email] = sent
    assert email["To"] == email["From"] == "me@example.com"
    assert [part.get_content_type() for part in email.iter_parts()] == ["text/plain", "text/html"]
