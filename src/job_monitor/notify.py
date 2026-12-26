"""Writes the digest and sends it to the operator by Gmail and by Telegram."""

import html
import logging
import smtplib
from collections.abc import Callable
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Any

import httpx2
import polars as pl

from job_monitor.config import Secrets
from job_monitor.store import Channel

log = logging.getLogger(__name__)

TELEGRAM_MAX_CHARACTERS = 4096
MAX_PROBLEMS_SHOWN = 10


class DeliveryError(Exception):
    """A channel did not accept the message. The text never contains a secret."""


@dataclass
class RunReport:
    """The facts about one run that each digest shows."""

    postings_seen: int = 0
    postings_scored: int = 0
    problems: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Message:
    """`blocks` are the paragraphs of the plain text. A Telegram split occurs between blocks."""

    subject: str
    blocks: list[str]
    html_body: str

    @property
    def text(self) -> str:
        return "\n\n".join(self.blocks)


def plain_message(subject: str, text: str) -> Message:
    return Message(subject, [subject, text], f"<p>{html.escape(text)}</p>")


def digest_message(matches: pl.DataFrame, report: RunReport) -> Message:
    count = matches.height
    subject = f"Job monitor: {count} new {'match' if count == 1 else 'matches'}"
    facts = f"{report.postings_seen} open postings read, {report.postings_scored} scored."
    rows = matches.to_dicts()

    blocks = [f"{subject}\n{facts}", *(_match_text(row) for row in rows)]
    parts = [f"<p>{html.escape(facts)}</p>", *(_match_html(row) for row in rows)]
    if report.problems:
        problems = report.problems[:MAX_PROBLEMS_SHOWN]
        hidden = len(report.problems) - len(problems)
        if hidden:
            problems = [*problems, f"{hidden} more problems are in the log."]
        blocks.append("Problems:\n" + "\n".join(f"- {problem}" for problem in problems))
        parts.append(f"<h3>Problems</h3>{_html_list(problems)}")
    return Message(subject, blocks, "\n".join(parts))


def _match_text(row: dict[str, Any]) -> str:
    lines = [f"[{row['score']}] {row['title']}", _origin(row), row["summary"]]
    lines += [f"+ {strength}" for strength in row["strengths"]]
    lines += [f"- {gap}" for gap in row["gaps"]]
    return "\n".join([*lines, row["url"]])


def _match_html(row: dict[str, Any]) -> str:
    # Each value comes from a web page, so each value is escaped.
    url = html.escape(row["url"], quote=True)
    return (
        f'<h3>{row["score"]} &middot; <a href="{url}">{html.escape(row["title"])}</a></h3>'
        f"<p><em>{html.escape(_origin(row))}</em><br>{html.escape(row['summary'])}</p>"
        f"<p>Strengths</p>{_html_list(row['strengths'])}"
        f"<p>Gaps</p>{_html_list(row['gaps'])}"
    )


def _origin(row: dict[str, Any]) -> str:
    return " | ".join(part for part in (row["source"], row["location"]) if part)


def _html_list(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{html.escape(item)}</li>" for item in items) + "</ul>"


class Notifier:
    """Sends only to the addresses in the secrets. No caller can supply a different recipient."""

    def __init__(self, secrets: Secrets, http: httpx2.Client) -> None:
        self._secrets = secrets
        self._http = http

    def send(self, channel: Channel, message: Message) -> None:
        senders: dict[Channel, Callable[[Message], None]] = {
            Channel.GMAIL: self._send_gmail,
            Channel.TELEGRAM: self._send_telegram,
        }
        senders[channel](message)
        log.info("actor=job-monitor action=send channel=%s subject=%r", channel, message.subject)

    def _send_gmail(self, message: Message) -> None:
        address = self._secrets.gmail_address
        email = EmailMessage()
        email["Subject"] = message.subject
        email["From"] = address
        email["To"] = address
        email.set_content(message.text)
        email.add_alternative(message.html_body, subtype="html")
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
                smtp.login(address, self._secrets.gmail_app_password)
                smtp.send_message(email)
        except smtplib.SMTPAuthenticationError as error:
            raise DeliveryError("Gmail rejected the app password") from error
        except (smtplib.SMTPException, OSError) as error:
            raise DeliveryError(f"Gmail delivery failed: {type(error).__name__}") from error

    def _send_telegram(self, message: Message) -> None:
        for text in split_for_telegram(message.blocks):
            self._post_to_telegram(text)

    def _post_to_telegram(self, text: str) -> None:
        url = f"https://api.telegram.org/bot{self._secrets.telegram_bot_token}/sendMessage"
        body = {
            "chat_id": self._secrets.telegram_chat_id,
            "text": text,
            "link_preview_options": {"is_disabled": True},
        }
        # The URL contains the token. `from None` keeps the URL out of the traceback.
        try:
            response = self._http.post(url, json=body)
        except httpx2.HTTPError as error:
            raise DeliveryError(f"Telegram delivery failed: {type(error).__name__}") from None
        if not response.is_success:
            raise DeliveryError(f"Telegram returned HTTP {response.status_code}: {response.text}")


def split_for_telegram(blocks: list[str]) -> list[str]:
    """Join blocks into messages that Telegram accepts. Cut only a block that is too long."""
    messages: list[str] = []
    current = ""
    for block in blocks:
        joined = f"{current}\n\n{block}" if current else block
        if _telegram_length(joined) <= TELEGRAM_MAX_CHARACTERS:
            current = joined
            continue
        if current:
            messages.append(current)
        current = block
        while _telegram_length(current) > TELEGRAM_MAX_CHARACTERS:
            # Half of the limit is safe, because one character counts as at most two units.
            cut = TELEGRAM_MAX_CHARACTERS // 2
            messages.append(current[:cut])
            current = current[cut:]
    return [*messages, current] if current else messages


def _telegram_length(text: str) -> int:
    """Telegram counts UTF-16 code units, not characters."""
    return len(text.encode("utf-16-le")) // 2
