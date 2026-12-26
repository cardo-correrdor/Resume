"""Measures the size and the speed of the store. ADR 0001 uses the result.

Run: uv run python benchmarks/store_benchmark.py
"""

import resource
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from job_monitor.matcher import Match
from job_monitor.sources import Posting
from job_monitor.store import Store

ROWS = 50_000


def main() -> None:
    now = datetime.now(UTC)
    postings = [
        Posting(f"Company {n % 50}", f"Engineer {n}", f"https://example.com/jobs/{n}", "Berlin")
        for n in range(ROWS)
    ]
    match = Match(score=80, summary="A good fit. " * 10, strengths=["Python"] * 4, gaps=["Go"] * 4)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "postings.parquet"
        store = Store(path)
        _measure("add all postings", lambda: store.record_seen(postings, now))
        _measure(
            "record one score", lambda: store.record_match(postings[0].posting_id, "c1", match)
        )
        _measure("open the file", lambda: Store(path))
        print(f"{'file size':<20}{path.stat().st_size / 1e6:8.1f} MB")
    # Linux reports KiB. macOS reports bytes.
    unit = 1 if sys.platform == "darwin" else 1024
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit
    print(f"{'peak memory':<20}{peak / 1e6:8.1f} MB")


def _measure(name: str, action: object) -> None:
    assert callable(action)
    start = time.perf_counter()
    action()
    print(f"{name:<20}{(time.perf_counter() - start) * 1000:8.1f} ms")


if __name__ == "__main__":
    main()
