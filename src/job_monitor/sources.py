"""Reads postings from job boards and from general web pages.

Greenhouse, Lever, and Ashby have public JSON interfaces. Google has a public XML feed.
All other URLs are read as HTML.
"""

import hashlib
import html
import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, urldefrag, urlencode, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

import httpx2
from bs4 import BeautifulSoup

from job_monitor.config import Source

USER_AGENT = "Mozilla/5.0 (compatible; job-monitor/0.1)"
BOARD_POSTING_URL = re.compile(
    r"https://("
    r"(job-)?boards(\.eu)?\.greenhouse\.io/[^/]+/jobs/\d+"
    r"|jobs(\.eu)?\.lever\.co/[^/]+/[0-9a-f-]{36}"
    r"|jobs\.ashbyhq\.com/[^/]+/[0-9a-f-]{36}"
    r")/?([?#].*)?"
)
GOOGLE_CAREERS = "https://www.google.com/about/careers/applications/jobs"
# These sites list the postings of many companies. The URL names the company.
PORTFOLIO_POSTING_URL = re.compile(
    r"https://(jobs\.a16z\.com/jobs/(?P<a16z>[^/]+)/[^/]+--[^/]+"
    r"|www\.ycombinator\.com/companies/(?P<yc>[^/]+)/jobs/[^/]+)"
)
TRACKING_PARAMETERS = {"gh_src", "lever-source", "ref", "source", "src"}


class SourceError(Exception):
    """A source or a posting could not be read."""


@dataclass(frozen=True)
class Link:
    text: str
    url: str


@dataclass(frozen=True)
class Posting:
    """One job posting. An HTML listing gives no description, so `description` can be None."""

    source: str
    title: str
    url: str
    location: str = ""
    description: str | None = None

    @property
    def posting_id(self) -> str:
        return hashlib.sha256(canonical_url(self.url).encode()).hexdigest()[:16]


# Selects the links that lead to a posting. The matcher supplies the implementation.
LinkPicker = Callable[[list[Link]], list[Link]]


def canonical_url(url: str) -> str:
    """Remove the parts of a URL that change while the posting stays the same."""
    parts = urlsplit(urldefrag(url).url)
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key not in TRACKING_PARAMETERS and not key.startswith("utm_")
    ]
    return urlunsplit(
        (parts.scheme, parts.netloc.lower(), parts.path.rstrip("/"), urlencode(sorted(query)), "")
    )


def new_http_client() -> httpx2.Client:
    return httpx2.Client(headers={"User-Agent": USER_AGENT}, timeout=30.0, follow_redirects=True)


def fetch_postings(source: Source, http: httpx2.Client, pick_links: LinkPicker) -> list[Posting]:
    """Return the postings that the source lists now. Raise SourceError on a failure."""
    url = str(source.url)
    board = _match_board(url)
    if board is None:
        return _read_html_listing(source.name, url, http, pick_links)
    api_url, parse = board
    try:
        return list(parse(source.name, _get(http, api_url)))
    except (KeyError, TypeError, AttributeError, ValueError, ElementTree.ParseError) as error:
        raise SourceError(f"unexpected data from {api_url}: {error!r}") from error


def fetch_description(posting: Posting, http: httpx2.Client) -> str:
    """Return the text of the posting. Read the posting page if the listing had no text."""
    if posting.description:
        return posting.description
    soup = _get_html(http, posting.url)
    structured = _structured_postings(soup)
    text = _structured_text(structured[0]) if len(structured) == 1 else _page_text(soup)
    if not text:
        raise SourceError(f"{posting.url} has no text. The page possibly needs JavaScript.")
    return text


# Job boards with a JSON interface

BoardParser = Callable[[str, httpx2.Response], Iterator[Posting]]


def _match_board(url: str) -> tuple[str, BoardParser] | None:
    """Return the interface URL and its parser if the URL is the front page of a known board."""
    if url.startswith(f"{GOOGLE_CAREERS}/results"):
        return f"{GOOGLE_CAREERS}/feed.xml", _parse_google
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    segments = [segment for segment in parts.path.split("/") if segment]
    if len(segments) != 1:
        return None
    board = segments[0]
    if re.fullmatch(r"(job-)?boards(\.eu)?\.greenhouse\.io", host):
        return (
            f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true",
            _parse_greenhouse,
        )
    if host in ("jobs.lever.co", "jobs.eu.lever.co"):
        api_host = host.replace("jobs.", "api.", 1)
        return f"https://{api_host}/v0/postings/{board}?mode=json", _parse_lever
    if host == "jobs.ashbyhq.com":
        return f"https://api.ashbyhq.com/posting-api/job-board/{board}", _parse_ashby
    return None


def _parse_greenhouse(source: str, response: httpx2.Response) -> Iterator[Posting]:
    for job in response.json()["jobs"]:
        yield Posting(
            source=source,
            title=job["title"],
            url=job["absolute_url"],
            location=(job.get("location") or {}).get("name") or "",
            # Greenhouse escapes the HTML of the description one additional time.
            description=_html_to_text(html.unescape(job.get("content") or "")),
        )


def _parse_lever(source: str, response: httpx2.Response) -> Iterator[Posting]:
    for job in response.json():
        lists = [
            f"{part['text']}\n{_html_to_text(part['content'])}" for part in job.get("lists") or []
        ]
        sections = [job.get("descriptionPlain"), *lists, job.get("additionalPlain")]
        yield Posting(
            source=source,
            title=job["text"],
            url=job["hostedUrl"],
            location=(job.get("categories") or {}).get("location") or "",
            description="\n\n".join(section for section in sections if section),
        )


def _parse_ashby(source: str, response: httpx2.Response) -> Iterator[Posting]:
    for job in response.json()["jobs"]:
        if not job.get("isListed", True):
            continue
        yield Posting(
            source=source,
            title=job["title"],
            url=job["jobUrl"],
            location=job.get("location") or "",
            description=job.get("descriptionPlain") or "",
        )


def _parse_google(source: str, response: httpx2.Response) -> Iterator[Posting]:
    """Read the feed of all open postings. It ignores the search words in the source URL."""
    jobs = ElementTree.fromstring(response.content).findall("job")
    if not jobs:
        raise ValueError("the feed has no jobs")
    for job in jobs:
        locations = [
            ", ".join(part.strip() for part in location.itertext() if part.strip())
            for location in job.iterfind("locations/location")
        ]
        yield Posting(
            source=source,
            title=_required_text(job, "title"),
            url=_required_text(job, "url"),
            location="; ".join(locations),
            description=_html_to_text(_required_text(job, "description")),
        )


def _required_text(element: ElementTree.Element, name: str) -> str:
    text = element.findtext(name)
    if not text:
        raise ValueError(f"a job has no {name}")
    return text


# HTML pages


def _read_html_listing(
    source: str, url: str, http: httpx2.Client, pick_links: LinkPicker
) -> list[Posting]:
    soup = _get_html(http, url)
    structured = _structured_postings(soup)
    is_single_posting = len(structured) == 1
    if is_single_posting:
        job = structured[0]
        title = str(job.get("title") or source)
        return [Posting(source=source, title=title, url=url, description=_structured_text(job))]

    links = _page_links(soup, url)
    postings = _known_postings(source, links)
    if postings:
        return postings
    if _says_no_results(url, soup):
        return []
    picked = pick_links(links) if links else []
    if not picked:
        raise SourceError(
            f"found no postings among {len(links)} links. The page possibly needs JavaScript."
        )
    return [Posting(source=source, title=link.text, url=link.url) for link in picked]


def _known_postings(source: str, links: list[Link]) -> list[Posting]:
    """Find postings by the fixed form of their URL, so Claude is not necessary."""
    postings = []
    for link in links:
        # Portfolio sites put an "Apply" link to the board next to the link with the title.
        has_title = link.text.lower() not in ("apply", "apply now")
        portfolio = PORTFOLIO_POSTING_URL.fullmatch(link.url)
        if has_title and portfolio:
            company = portfolio["a16z"] or portfolio["yc"]
            postings.append(Posting(f"{source}: {company}", link.text, link.url))
        elif has_title and BOARD_POSTING_URL.fullmatch(link.url):
            postings.append(Posting(source, link.text, link.url))
    return postings


def _says_no_results(url: str, soup: BeautifulSoup) -> bool:
    """Tell an empty a16z search, which is normal, from a page that the monitor cannot read."""
    is_a16z = urlsplit(url).hostname == "jobs.a16z.com"
    return is_a16z and re.search(r"(?<![\d,])0 jobs\b", soup.get_text(" ", strip=True)) is not None


def _page_links(soup: BeautifulSoup, base_url: str) -> list[Link]:
    links: dict[str, Link] = {}
    base = soup.find("base", href=True)
    link_base = urljoin(base_url, str(base["href"])) if base else base_url
    for anchor in soup.find_all("a", href=True):
        text = anchor.get_text(" ", strip=True) or str(anchor.get("aria-label") or "")
        try:
            url = urljoin(link_base, str(anchor["href"]))
            is_web_link = urlsplit(url).scheme in ("http", "https")
        except ValueError:
            continue
        if text and is_web_link:
            links.setdefault(canonical_url(url), Link(text=text, url=url))
    links.pop(canonical_url(base_url), None)
    return list(links.values())


def _structured_postings(soup: BeautifulSoup) -> list[dict[str, Any]]:
    """Return the schema.org JobPosting objects that many job pages contain."""
    found: list[dict[str, Any]] = []
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.get_text())
        except ValueError:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            graph = item.get("@graph", [item]) if isinstance(item, dict) else []
            found += [node for node in graph if isinstance(node, dict) and _is_job_posting(node)]
    return found


def _is_job_posting(node: dict[str, Any]) -> bool:
    return node.get("@type") == "JobPosting" and bool(node.get("description"))


def _structured_text(job: dict[str, Any]) -> str:
    """Return the description, plus the facts that the description frequently omits."""
    facts = {
        name: job[name]
        for name in ("title", "hiringOrganization", "jobLocation", "employmentType", "baseSalary")
        if job.get(name)
    }
    description = _html_to_text(html.unescape(str(job["description"])))
    return f"{json.dumps(facts, ensure_ascii=False)}\n\n{description}"


def _page_text(soup: BeautifulSoup) -> str:
    for tag in soup(["script", "style", "noscript", "nav", "header", "footer"]):
        tag.decompose()
    return soup.get_text("\n", strip=True)


def _html_to_text(fragment: str) -> str:
    return BeautifulSoup(fragment, "html.parser").get_text("\n", strip=True)


def _get_html(http: httpx2.Client, url: str) -> BeautifulSoup:
    return BeautifulSoup(_get(http, url).text, "html.parser")


def _get(http: httpx2.Client, url: str) -> httpx2.Response:
    try:
        response = http.get(url)
    except (httpx2.HTTPError, httpx2.InvalidURL) as error:
        raise SourceError(f"cannot read {url}: {type(error).__name__}") from error
    if not response.is_success:
        raise SourceError(f"{url} returned HTTP {response.status_code}")
    return response
