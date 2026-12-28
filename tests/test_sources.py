import json

import httpx2
import pytest
from conftest import fake_http

from job_monitor.config import Source
from job_monitor.sources import (
    Link,
    Posting,
    SourceError,
    canonical_url,
    fetch_description,
    fetch_postings,
)


def read(url: str, pages: dict[str, httpx2.Response], picked: slice = slice(None)) -> list[Posting]:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return pages.get(str(request.url), httpx2.Response(404))

    source = Source.model_validate({"name": "Acme", "url": url})
    return fetch_postings(source, fake_http(handler), lambda links: links[picked])


def test_greenhouse_board() -> None:
    job = {
        "title": "Engineer",
        "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/1",
        "location": {"name": "Berlin"},
        "content": "&lt;p&gt;Use &amp;amp; like Python&lt;/p&gt;",
    }
    api = "https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true"
    [posting] = read(
        "https://boards.greenhouse.io/acme", {api: httpx2.Response(200, json={"jobs": [job]})}
    )
    assert posting.location == "Berlin"
    assert posting.description == "Use & like Python"


@pytest.mark.parametrize("region", ["", ".eu"])
def test_lever_board(region: str) -> None:
    job = {
        "text": "Engineer",
        "hostedUrl": "https://jobs.lever.co/acme/1",
        "categories": {"location": "Remote"},
        "descriptionPlain": "Intro",
        "lists": [{"text": "Needs", "content": "<li>Python</li>"}],
    }
    api = f"https://api{region}.lever.co/v0/postings/acme?mode=json"
    [posting] = read(f"https://jobs{region}.lever.co/acme", {api: httpx2.Response(200, json=[job])})
    assert posting.description == "Intro\n\nNeeds\nPython"


def test_ashby_board_skips_unlisted_jobs() -> None:
    jobs = [
        {"title": "A", "jobUrl": "https://jobs.ashbyhq.com/acme/1", "descriptionPlain": "x"},
        {"title": "B", "jobUrl": "https://jobs.ashbyhq.com/acme/2", "isListed": False},
    ]
    api = "https://api.ashbyhq.com/posting-api/job-board/acme"
    found = read("https://jobs.ashbyhq.com/acme", {api: httpx2.Response(200, json={"jobs": jobs})})
    assert [posting.title for posting in found] == ["A"]


def test_changed_board_data_is_a_source_error() -> None:
    api = "https://api.ashbyhq.com/posting-api/job-board/acme"
    for response in (httpx2.Response(200, json={"new": []}), httpx2.Response(200, text="<html>")):
        with pytest.raises(SourceError, match="unexpected data"):
            read("https://jobs.ashbyhq.com/acme", {api: response})


def test_html_listing_resolves_and_deduplicates_links() -> None:
    page = """<a href="/jobs/1">One</a><a href="/jobs/1#apply">Apply</a>
              <a href="mailto:x@y.z">Mail</a><a href="http://[bad">Bad</a><a href="#">Top</a>"""
    url = "https://acme.example/careers"
    [posting] = read(url, {url: httpx2.Response(200, text=page)})
    assert (posting.title, posting.url) == ("One", "https://acme.example/jobs/1")


def test_html_listing_recognizes_board_postings_without_claude() -> None:
    job_id = "0b1c2d3e-0000-4000-8000-123456789abc"
    urls = [
        "https://job-boards.greenhouse.io/acme/jobs/1?gh_src=x",
        f"https://jobs.lever.co/acme/{job_id}",
        f"https://jobs.ashbyhq.com/acme/{job_id}",
    ]
    others = ["https://acme.example/news", "https://job-boards.greenhouse.io/acme"]
    page = "".join(f'<a href="{url}">Job</a>' for url in [*urls, *others])

    def fail(links: list[Link]) -> list[Link]:
        raise AssertionError("Claude is not necessary")

    source = Source.model_validate({"name": "Acme", "url": "https://acme.example/careers"})
    http = fake_http(lambda request: httpx2.Response(200, text=page))
    assert [posting.url for posting in fetch_postings(source, http, fail)] == urls


def test_portfolio_site_gives_the_title_and_the_company() -> None:
    page = """<a href="/jobs/addi">Addi</a>
      <a href="/jobs/addi/17fe--risk-manager">Risk Manager</a>
      <a href="https://job-boards.greenhouse.io/addi/jobs/1">Apply</a>"""
    url = "https://jobs.a16z.com/jobs?titlePrefix=risk"
    [posting] = read(url, {url: httpx2.Response(200, text=page)}, slice(0))
    assert (posting.source, posting.title) == ("Acme: addi", "Risk Manager")

    page = '<a href="/companies/vouch/jobs/GUQ-risk-lead">Risk Lead</a><a href="/about">About</a>'
    url = "https://www.ycombinator.com/jobs/role"
    [posting] = read(url, {url: httpx2.Response(200, text=page)}, slice(0))
    assert (posting.source, posting.title) == ("Acme: vouch", "Risk Lead")


def test_google_careers_reads_the_feed() -> None:
    xml = """<jobs><job><title>Risk Manager</title><url>https://careers.google.com/jobs/1/</url>
      <description>&lt;p&gt;Manage &amp;amp; report&lt;/p&gt;</description>
      <locations><location><city>Zurich</city><country>Switzerland</country></location>
      <location><city>Dublin</city></location></locations></job></jobs>"""
    feed = "https://www.google.com/about/careers/applications/jobs/feed.xml"
    url = "https://www.google.com/about/careers/applications/jobs/results?hl=en-US"
    [posting] = read(url, {feed: httpx2.Response(200, text=xml)})
    assert posting.title == "Risk Manager"
    assert posting.location == "Zurich, Switzerland; Dublin"
    assert posting.description == "Manage & report"

    for broken in ("<html>", "<jobs></jobs>", "<jobs><job><title>A</title></job></jobs>"):
        with pytest.raises(SourceError, match="unexpected data"):
            read(url, {feed: httpx2.Response(200, text=broken)})


def test_hidden_link_labels_and_the_base_address() -> None:
    page = """<base href="https://acme.example/careers/">
      <a href="12-risk-manager" aria-label="Risk Manager"></a>"""
    url = "https://acme.example/search?q=risk"
    [posting] = read(url, {url: httpx2.Response(200, text=page)})
    assert posting.title == "Risk Manager"
    assert posting.url == "https://acme.example/careers/12-risk-manager"


def test_empty_portfolio_search_is_not_a_problem() -> None:
    url = "https://jobs.a16z.com/jobs?titlePrefix=credit"
    empty = '<a href="/companies">Companies</a><p>18,140 jobs.</p><p>0<!-- --> <!-- -->jobs</p>'
    assert read(url, {url: httpx2.Response(200, text=empty)}, slice(0)) == []
    changed = '<a href="/companies">Companies</a><p>18,140 jobs.</p>'
    with pytest.raises(SourceError, match="no postings"):
        read(url, {url: httpx2.Response(200, text=changed)}, slice(0))


def test_html_listing_without_postings_is_a_source_error() -> None:
    url = "https://acme.example/careers"
    with pytest.raises(SourceError, match="JavaScript"):
        read(url, {url: httpx2.Response(200, text="<div id=app></div>")})


def structured_page() -> str:
    job = {
        "@type": "JobPosting",
        "title": "Engineer",
        "description": "<p>Python</p>",
        "employmentType": "FULL_TIME",
    }
    return f'<script type="application/ld+json">{json.dumps({"@graph": [job]})}</script>'


def test_url_of_one_posting_is_one_posting() -> None:
    url = "https://boards.greenhouse.io/acme/jobs/1"
    [posting] = read(url, {url: httpx2.Response(200, text=structured_page())})
    assert posting.title == "Engineer"
    assert posting.description is not None
    assert "FULL_TIME" in posting.description
    assert posting.description.endswith("Python")


def test_description_uses_page_text_without_navigation() -> None:
    page = "<nav>Menu</nav><main>We need Python</main><script>x()</script>"
    posting = Posting("Acme", "Engineer", "https://acme.example/1")
    http = fake_http(lambda request: httpx2.Response(200, text=page))
    assert fetch_description(posting, http) == "We need Python"


def test_http_failures_are_source_errors() -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no route")

    posting = Posting("Acme", "Engineer", "https://acme.example/1")
    with pytest.raises(SourceError, match="ConnectError"):
        fetch_description(posting, fake_http(refuse))
    with pytest.raises(SourceError, match="HTTP 403"):
        fetch_description(posting, fake_http(lambda request: httpx2.Response(403)))


def test_canonical_url_keeps_the_job_and_removes_tracking() -> None:
    url = "https://Acme.example/jobs/?utm_source=x&gh_jid=7&ref=y#apply"
    assert canonical_url(url) == "https://acme.example/jobs?gh_jid=7"
