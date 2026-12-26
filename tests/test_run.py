"""Tests of the control flow. Only the network, Claude, and the delivery are replaced."""

import logging
from pathlib import Path
from typing import cast

import anthropic
import httpx2
import pytest
from conftest import fake_http

from job_monitor import cli
from job_monitor.cli import run_once
from job_monitor.config import Config, ConfigError, load_config, load_secrets
from job_monitor.matcher import Match, Matcher, MatchError
from job_monitor.notify import DeliveryError, Message, Notifier
from job_monitor.sources import Link, Posting
from job_monitor.store import Channel, Store


class FakeMatcher:
    criteria_id = "c1"

    def __init__(self) -> None:
        self.scored: list[str] = []
        self.failure: Exception | None = None

    def pick_job_links(self, links: list[Link]) -> list[Link]:
        return links

    def score(self, posting: Posting, description: str) -> Match:
        self.scored.append(posting.title)
        if self.failure:
            raise self.failure
        return Match(score=80, summary=description, strengths=[], gaps=[])


class FakeNotifier:
    def __init__(self) -> None:
        self.sent: list[tuple[Channel, Message]] = []
        self.broken: set[Channel] = set()

    def send(self, channel: Channel, message: Message) -> None:
        if channel in self.broken:
            raise DeliveryError(f"{channel} is down")
        self.sent.append((channel, message))

    def texts(self, channel: Channel) -> list[str]:
        return [message.text for used, message in self.sent if used == channel]


class Harness:
    def __init__(self, folder: Path, **settings: object) -> None:
        self.path = folder / "postings.parquet"
        self.matcher = FakeMatcher()
        self.notifier = FakeNotifier()
        self.config = Config.model_validate(
            {
                "sources": [
                    {"name": "Broken", "url": "https://broken.example/jobs"},
                    {"name": "Acme", "url": "https://acme.example/jobs"},
                ],
                **settings,
            }
        )

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "broken.example":
            return httpx2.Response(503)
        if request.url.path == "/jobs":
            names = ("Unreadable", "Engineer", "Analyst", "Intern")
            return httpx2.Response(200, text="".join(f'<a href="/{n}">{n}</a>' for n in names))
        if request.url.path == "/Unreadable":
            return httpx2.Response(404)
        return httpx2.Response(200, text=f"About {request.url.path}")

    def run(self, dry_run: bool = False) -> bool:
        return run_once(
            self.config,
            cast(Matcher, self.matcher),
            Store(self.path),
            fake_http(self.handle),
            None if dry_run else cast(Notifier, self.notifier),
        )


def test_a_run_scores_and_sends_each_posting_once(tmp_path: Path) -> None:
    harness = Harness(tmp_path, title_exclude=["intern"])
    assert harness.run()
    assert harness.matcher.scored == ["Engineer", "Analyst"]
    [first] = harness.notifier.texts(Channel.GMAIL)
    assert "2 new matches" in first
    assert "Broken: https://broken.example/jobs returned HTTP 503" in first
    assert harness.notifier.texts(Channel.TELEGRAM) == [first]

    assert harness.run()
    assert harness.matcher.scored == ["Engineer", "Analyst"]
    assert "0 new matches" in harness.notifier.texts(Channel.GMAIL)[1]


def test_a_failed_channel_gets_the_matches_in_the_next_run(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.notifier.broken = {Channel.TELEGRAM}
    assert not harness.run()
    assert "telegram is down" in harness.notifier.texts(Channel.GMAIL)[1]

    harness.notifier.broken = set()
    assert harness.run()
    assert "3 new matches" in harness.notifier.texts(Channel.TELEGRAM)[0]
    assert "0 new matches" in harness.notifier.texts(Channel.GMAIL)[2]


def test_a_dry_run_sends_nothing_and_keeps_the_matches(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    harness = Harness(tmp_path)
    assert harness.run(dry_run=True)
    assert "3 new matches" in capsys.readouterr().out
    assert harness.notifier.sent == []
    assert harness.run()
    assert "3 new matches" in harness.notifier.texts(Channel.GMAIL)[0]


def test_the_limit_postpones_postings_but_ignores_unreadable_pages(tmp_path: Path) -> None:
    harness = Harness(tmp_path, max_scored_per_run=1)
    harness.run()
    assert harness.matcher.scored == ["Engineer"]
    assert "2 postings wait" in harness.notifier.texts(Channel.GMAIL)[0]
    harness.run()
    assert harness.matcher.scored == ["Engineer", "Analyst"]


def test_one_bad_result_does_not_stop_the_run(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.matcher.failure = MatchError("no result")
    assert harness.run()
    assert len(harness.matcher.scored) == 3


def test_an_unavailable_claude_stops_scoring_but_not_the_digest(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    request = httpx2.Request("POST", "https://api.anthropic.com")
    harness.matcher.failure = anthropic.APIConnectionError(request=request)
    assert harness.run()
    assert len(harness.matcher.scored) == 1
    assert "Claude is not available" in harness.notifier.texts(Channel.TELEGRAM)[0]


def test_a_crash_sends_an_alert(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    notifier = FakeNotifier()
    monkeypatch.setattr(cli, "Notifier", lambda secrets, http: notifier)
    monkeypatch.setattr(cli, "load_secrets", lambda: None)
    monkeypatch.setattr("sys.argv", ["job-monitor", "--config", str(tmp_path / "x.yaml"), "run"])
    with pytest.raises(SystemExit) as caught:
        cli.main()
    assert caught.value.code == 1
    assert {channel for channel, _ in notifier.sent} == set(Channel)
    assert logging.getLogger("httpx2").level == logging.WARNING


def test_two_runs_at_the_same_time_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "postings.parquet"
    with (
        cli._single_run(path),
        pytest.raises(ConfigError, match="in progress"),
        cli._single_run(path),
    ):
        pass


def test_config_errors_name_the_problem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("sources: [{name: A, url: 'https://a.example'}]\nmin_scor: 5\n")
    with pytest.raises(ConfigError, match="min_scor"):
        load_config(path)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    with pytest.raises(ConfigError, match="TELEGRAM_CHAT_ID"):
        load_secrets()


def test_title_filters_compare_full_words() -> None:
    source = {"name": "A", "url": "https://a.example"}
    settings = {"sources": [source], "title_include": ["C++", "data"], "title_exclude": ["intern"]}
    config = Config.model_validate(settings)
    assert config.wants_title("Data Engineer, International")
    assert config.wants_title("C++ Developer")
    assert not config.wants_title("Data Intern")
    assert not config.wants_title("Database Developer")


def test_example_config_is_valid() -> None:
    config = load_config(Path(__file__).parent.parent / "config.example.yaml")
    assert config.cv_path.is_absolute()
