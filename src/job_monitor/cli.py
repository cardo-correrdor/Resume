"""The command line and the control flow of one run."""

import argparse
import fcntl
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import anthropic
import httpx2

from job_monitor.config import Config, ConfigError, load_config, load_cv, load_secrets
from job_monitor.matcher import Matcher, MatchError
from job_monitor.notify import (
    DeliveryError,
    Message,
    Notifier,
    RunReport,
    digest_message,
    plain_message,
)
from job_monitor.sources import (
    Posting,
    SourceError,
    fetch_description,
    fetch_postings,
    new_http_client,
)
from job_monitor.store import Channel, Store

log = logging.getLogger(__name__)


def main() -> None:
    arguments = _parse_arguments()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # At level INFO, httpx2 logs each URL. The Telegram URL contains the bot token.
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    try:
        succeeded = _execute(arguments)
    except ConfigError as error:
        log.error("%s", error)
        succeeded = False
    except Exception:
        log.exception("the run stopped")
        succeeded = False
    sys.exit(0 if succeeded else 1)


def _parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="job-monitor", description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="read the sources, score postings, send the digest")
    run.add_argument("--dry-run", action="store_true", help="print the digest, send nothing")
    commands.add_parser("test-notify", help="send one test message to each channel")
    return parser.parse_args()


def _execute(arguments: argparse.Namespace) -> bool:
    with new_http_client() as http:
        if arguments.command == "test-notify":
            message = plain_message("Job monitor: test", "The delivery works.")
            return send_to_all(Notifier(load_secrets(), http), message)
        if arguments.dry_run:
            return _run(arguments.config, http, notifier=None)

        notifier = Notifier(load_secrets(), http)
        try:
            return _run(arguments.config, http, notifier)
        except Exception as error:
            text = f"The run stopped with {type(error).__name__}. Read the log."
            send_to_all(notifier, plain_message("Job monitor: run failed", text))
            raise


def _run(config_path: Path, http: httpx2.Client, notifier: Notifier | None) -> bool:
    config = load_config(config_path)
    matcher = Matcher(anthropic.Anthropic(), config.model, load_cv(config.cv_path))
    with _single_run(config.store_path):
        return run_once(config, matcher, Store(config.store_path), http, notifier)


@contextmanager
def _single_run(store_path: Path) -> Iterator[None]:
    """Prevent two runs at the same time. The system releases the lock after a crash."""
    store_path.parent.mkdir(parents=True, exist_ok=True)
    with store_path.with_suffix(".lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ConfigError("Another run is in progress.") from None
        yield


def run_once(
    config: Config,
    matcher: Matcher,
    store: Store,
    http: httpx2.Client,
    notifier: Notifier | None,
) -> bool:
    """Do one full run. Return False if a channel did not get its digest.

    Without a notifier, print each digest and send nothing.
    """
    now = datetime.now(UTC)
    report = RunReport()
    postings = _read_sources(config, matcher, http, report)
    store.record_seen(list(postings.values()), now)
    _score_postings(config, matcher, store, http, postings, report, now)

    failed: list[str] = []
    for channel in Channel:
        matches = store.best_unsent(
            channel, matcher.criteria_id, config.min_score, config.max_matches, now
        )
        message = digest_message(matches, report)
        if notifier is None:
            print(f"--- {channel} ---\n{message.text}\n")
            continue
        try:
            notifier.send(channel, message)
        except DeliveryError as error:
            log.error("%s", error)
            failed.append(str(error))
            continue
        store.record_sent(channel, matches["posting_id"].to_list(), now)

    if notifier and failed:
        send_to_all(notifier, plain_message("Job monitor: delivery failed", "\n".join(failed)))
    return not failed


def _read_sources(
    config: Config, matcher: Matcher, http: httpx2.Client, report: RunReport
) -> dict[str, Posting]:
    """Return the postings with a wanted title. A source that fails becomes a problem."""
    postings: dict[str, Posting] = {}
    for source in config.sources:
        try:
            found = fetch_postings(source, http, matcher.pick_job_links)
        except (SourceError, MatchError, anthropic.APIError) as error:
            _add_problem(report, f"{source.name}: {error}")
            continue
        log.info("source=%r postings=%d", source.name, len(found))
        report.postings_seen += len(found)
        for posting in found:
            if config.wants_title(posting.title):
                postings.setdefault(posting.posting_id, posting)
    return postings


def _score_postings(
    config: Config,
    matcher: Matcher,
    store: Store,
    http: httpx2.Client,
    postings: dict[str, Posting],
    report: RunReport,
    now: datetime,
) -> None:
    unscored = store.ids_to_score(matcher.criteria_id, now)
    waiting = [posting for posting_id, posting in postings.items() if posting_id in unscored]
    requests = 0
    for position, posting in enumerate(waiting):
        if requests == config.max_scored_per_run:
            postponed = len(waiting) - position
            _add_problem(report, f"{postponed} postings wait for the next run (max_scored_per_run)")
            return
        try:
            description = fetch_description(posting, http)
            requests += 1
            match = matcher.score(posting, description)
        except (SourceError, MatchError) as error:
            _add_problem(report, f"{posting.title}: {error}")
            continue
        except anthropic.APIError as error:
            # The SDK already did its retries, so the next posting would fail too.
            _add_problem(report, f"Scoring stopped, Claude is not available: {error.message}")
            return
        store.record_match(posting.posting_id, matcher.criteria_id, match)
        report.postings_scored += 1


def _add_problem(report: RunReport, problem: str) -> None:
    log.warning("%s", problem)
    report.problems.append(problem)


def send_to_all(notifier: Notifier, message: Message) -> bool:
    succeeded = True
    for channel in Channel:
        try:
            notifier.send(channel, message)
        except DeliveryError as error:
            log.error("%s", error)
            succeeded = False
    return succeeded
