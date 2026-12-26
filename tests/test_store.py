from datetime import timedelta
from pathlib import Path

import polars as pl
from conftest import NOW

from job_monitor.matcher import Match
from job_monitor.sources import Posting
from job_monitor.store import SCHEMA, Channel, Store

LATER = NOW + timedelta(days=1)
FIRST = Posting("Acme", "First", "https://acme.example/1")
SECOND = Posting("Acme", "Second", "https://acme.example/2")


def match(score: int) -> Match:
    return Match(score=score, summary="Fits.", strengths=["Python"], gaps=[])


def test_data_survives_a_reload_and_the_schema_stays_equal(tmp_path: Path) -> None:
    path = tmp_path / "data" / "postings.parquet"
    store = Store(path)
    store.record_seen([FIRST, SECOND, FIRST], NOW)
    store.record_match(FIRST.posting_id, "c1", match(80))
    store.record_seen([FIRST], LATER)

    frame = Store(path).frame
    assert frame.schema == SCHEMA
    assert frame.height == 2
    row = frame.row(by_predicate=pl.col("title") == "First", named=True)
    assert (row["first_seen_at"], row["last_seen_at"]) == (NOW, LATER)
    assert (row["score"], row["strengths"], row["gaps"]) == (80, ["Python"], [])


def test_new_criteria_request_a_new_score(tmp_path: Path) -> None:
    store = Store(tmp_path / "postings.parquet")
    store.record_seen([FIRST], NOW)
    assert store.ids_to_score("c1", NOW) == {FIRST.posting_id}
    store.record_match(FIRST.posting_id, "c1", match(80))
    assert store.ids_to_score("c1", NOW) == set()
    assert store.ids_to_score("c2", NOW) == {FIRST.posting_id}
    for channel in Channel:
        store.record_sent(channel, [FIRST.posting_id], NOW)
    assert store.ids_to_score("c2", NOW) == set()


def test_best_unsent_is_separate_for_each_channel(tmp_path: Path) -> None:
    store = Store(tmp_path / "postings.parquet")
    store.record_seen([FIRST, SECOND], NOW)
    store.record_match(FIRST.posting_id, "c1", match(75))
    store.record_match(SECOND.posting_id, "c1", match(90))

    def titles(channel: Channel, min_score: int = 70, limit: int = 10) -> list[str]:
        return store.best_unsent(channel, "c1", min_score, limit, NOW)["title"].to_list()

    assert titles(Channel.GMAIL) == ["Second", "First"]
    assert titles(Channel.GMAIL, min_score=80) == ["Second"]
    assert titles(Channel.GMAIL, limit=1) == ["Second"]
    store.record_sent(Channel.GMAIL, [SECOND.posting_id], NOW)
    assert titles(Channel.GMAIL) == ["First"]
    assert titles(Channel.TELEGRAM) == ["Second", "First"]


def test_closed_postings_are_not_sent(tmp_path: Path) -> None:
    store = Store(tmp_path / "postings.parquet")
    store.record_seen([FIRST], NOW)
    store.record_match(FIRST.posting_id, "c1", match(90))
    store.record_seen([], LATER)
    assert store.best_unsent(Channel.GMAIL, "c1", 70, 10, LATER).is_empty()


def test_the_backup_restores_the_state_before_the_run(tmp_path: Path) -> None:
    path = tmp_path / "postings.parquet"
    Store(path).record_seen([FIRST], NOW)
    Store(path).record_seen([SECOND], LATER)
    path.with_suffix(".backup.parquet").replace(path)
    assert Store(path).frame["title"].to_list() == ["First"]
