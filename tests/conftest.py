"""Shared test objects. No test opens a network connection."""

from collections.abc import Callable
from datetime import UTC, datetime

import httpx2
import pytest

from job_monitor.config import Secrets

NOW = datetime(2026, 1, 1, tzinfo=UTC)

Handler = Callable[[httpx2.Request], httpx2.Response]


def fake_http(handler: Handler) -> httpx2.Client:
    return httpx2.Client(transport=httpx2.MockTransport(handler), follow_redirects=True)


@pytest.fixture
def secrets() -> Secrets:
    return Secrets("me@example.com", "app-password", "123:TOKEN", "42")
