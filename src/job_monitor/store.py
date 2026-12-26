"""Keeps the postings, their scores, and their delivery status in one Parquet file."""

import shutil
from datetime import datetime
from enum import StrEnum
from pathlib import Path

import polars as pl

from job_monitor.matcher import Match
from job_monitor.sources import Posting

TIMESTAMP = pl.Datetime("us", "UTC")

COLUMNS: dict[str, pl.DataType | type[pl.DataType]] = {
    "posting_id": pl.String,
    "source": pl.String,
    "title": pl.String,
    "location": pl.String,
    "url": pl.String,
    "first_seen_at": TIMESTAMP,
    "last_seen_at": TIMESTAMP,
    "criteria_id": pl.String,
    "score": pl.Int64,
    "summary": pl.String,
    "strengths": pl.List(pl.String),
    "gaps": pl.List(pl.String),
    "gmail_sent_at": TIMESTAMP,
    "telegram_sent_at": TIMESTAMP,
}
SCHEMA = pl.Schema(COLUMNS)


class Channel(StrEnum):
    GMAIL = "gmail"
    TELEGRAM = "telegram"

    @property
    def sent_column(self) -> str:
        return f"{self.value}_sent_at"


class Store:
    """Each method that changes data also writes the file, so a crash loses at most one step."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._frame = SCHEMA.to_frame()
        if path.exists():
            self._frame = pl.read_parquet(path).select(SCHEMA.names()).cast(SCHEMA)
            shutil.copy2(path, path.with_suffix(".backup.parquet"))

    @property
    def frame(self) -> pl.DataFrame:
        return self._frame

    def record_seen(self, postings: list[Posting], now: datetime) -> None:
        """Add new postings. Update the listing data of known postings."""
        columns = ["posting_id", "source", "title", "location", "url"]
        seen = pl.DataFrame(
            [[p.posting_id, p.source, p.title, p.location, p.url] for p in postings],
            schema={name: SCHEMA[name] for name in columns},
            orient="row",
        ).unique("posting_id", keep="first", maintain_order=True)
        seen = seen.with_columns(pl.lit(now, TIMESTAMP).alias("last_seen_at"))
        new = seen.join(self._frame, on="posting_id", how="anti").with_columns(
            pl.lit(now, TIMESTAMP).alias("first_seen_at")
        )
        known = self._frame.update(seen, on="posting_id")
        self._replace(pl.concat([known, new], how="diagonal").select(SCHEMA.names()))

    def ids_to_score(self, criteria_id: str, now: datetime) -> set[str]:
        """Return the postings of this run that need a score and that a digest can still use."""
        has_valid_score = pl.col("criteria_id").eq_missing(criteria_id)
        is_sent_everywhere = pl.all_horizontal(
            pl.col(channel.sent_column).is_not_null() for channel in Channel
        )
        rows = self._frame.filter(
            pl.col("last_seen_at") == now, ~has_valid_score, ~is_sent_everywhere
        )
        return set(rows["posting_id"])

    def record_match(self, posting_id: str, criteria_id: str, match: Match) -> None:
        row = {"posting_id": posting_id, "criteria_id": criteria_id, **match.model_dump()}
        schema = {name: SCHEMA[name] for name in row}
        self._replace(self._frame.update(pl.DataFrame([row], schema=schema), on="posting_id"))

    def best_unsent(
        self, channel: Channel, criteria_id: str, min_score: int, limit: int, now: datetime
    ) -> pl.DataFrame:
        """Return the best open postings that this channel did not send before."""
        return (
            self._frame.filter(
                pl.col("last_seen_at") == now,
                pl.col("criteria_id") == criteria_id,
                pl.col("score") >= min_score,
                pl.col(channel.sent_column).is_null(),
            )
            .sort("score", "first_seen_at", descending=True)
            .head(limit)
        )

    def record_sent(self, channel: Channel, posting_ids: list[str], now: datetime) -> None:
        is_sent = pl.col("posting_id").is_in(posting_ids)
        column = pl.col(channel.sent_column)
        self._replace(
            self._frame.with_columns(
                pl.when(is_sent)
                .then(pl.lit(now, TIMESTAMP))
                .otherwise(column)
                .alias(channel.sent_column)
            )
        )

    def _replace(self, frame: pl.DataFrame) -> None:
        """Write a temporary file, then rename it. A crash cannot leave a partial file."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(".tmp")
        frame.write_parquet(temporary)
        temporary.replace(self._path)
        self._frame = frame
