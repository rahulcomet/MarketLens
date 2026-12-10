"""Build a brief from dated company newsroom and investor releases."""

import asyncio
import json
import re
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx

from app.models import PublisherArticle, PublisherBrief
from app.services.llm import LlmClient

_ATOM = "{http://www.w3.org/2005/Atom}"
_APPLE_FEED = "https://www.apple.com/newsroom/rss-feed.rss"
_RSS_FEEDS = {
    "MSFT": (
        "https://news.microsoft.com/source/feed/", "Microsoft Source", {"news.microsoft.com", "blogs.microsoft.com"},
    ),
    "NVDA": (
        "https://investor.nvidia.com/rss/PressRelease.aspx", "NVIDIA Investor Relations", {"investor.nvidia.com"},
    ),
}


async def build_publisher_brief(ticker: str, limit: int, as_of: datetime) -> PublisherBrief:
    cutoff = as_of - timedelta(hours=168)
    brief = PublisherBrief(
        ticker=ticker,
        cutoff_at=cutoff,
        as_of=as_of,
        status="unsupported",
        summary="Publisher coverage is available for AAPL, MSFT, and NVDA.",
        articles=[],
    )
    symbol = ticker.removeprefix("NASDAQ:")
    rss_feed = _RSS_FEEDS.get(symbol)
    if symbol != "AAPL" and rss_feed is None:
        return brief

    try:
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.get(rss_feed[0] if rss_feed else _APPLE_FEED)
            response.raise_for_status()
            feed = ElementTree.fromstring(response.content)
            if rss_feed:
                _, source, hosts = rss_feed
                candidates = _rss_items(feed, source, hosts)
            else:
                candidates = await _apple_items(client, feed)
    except (httpx.HTTPError, ElementTree.ParseError, ValueError) as exc:
        raise ValueError("Publisher news is temporarily unavailable.") from exc

    articles_by_url = {}
    for article, description in candidates:
        if _in_window(article.published_at, cutoff, as_of):
            articles_by_url.setdefault(article.url, (article, description))
    selected = sorted(
        articles_by_url.values(), key=lambda item: _publication_start(item[0].published_at), reverse=True,
    )[:limit]
    if not selected:
        brief.status = "empty"
        brief.summary = "No publisher coverage could be verified in this window."
        return brief

    brief.status = "ready"
    brief.summary = ""
    brief.articles = [article for article, _ in selected]
    try:
        recaps = await LlmClient().summarize_publisher_items(
            ticker, [(article.title, description) for article, description in selected],
        )
    except (httpx.HTTPError, ValueError):
        brief.summary = "AI recap unavailable. Publisher headlines are shown below."
    else:
        for index, article in enumerate(brief.articles, 1):
            article.summary = recaps.get(index)
    return brief


def _publication_start(published: datetime | date) -> datetime:
    if isinstance(published, datetime):
        return published
    return datetime.combine(published, time.min, timezone.utc)


def _in_window(published: datetime | date, cutoff: datetime, as_of: datetime) -> bool:
    start = _publication_start(published)
    end = start if isinstance(published, datetime) else start + timedelta(days=1)
    return cutoff <= start and end <= as_of


def _publisher_link(url: str, hosts: set[str]) -> bool:
    try:
        parsed = urlsplit(url)
        return parsed.scheme == "https" and parsed.netloc.lower() in hosts
    except ValueError:
        return False


def _rss_items(feed: ElementTree.Element, source: str, hosts: set[str]) -> list[tuple[PublisherArticle, str]]:
    channel = feed.find("channel")
    if feed.tag != "rss" or channel is None:
        raise ValueError("Expected an RSS publisher feed.")
    items = []
    for entry in channel.findall("item"):
        title = (entry.findtext("title") or "").strip()
        url = (entry.findtext("link") or "").strip()
        if not title or not _publisher_link(url, hosts):
            continue
        try:
            published = parsedate_to_datetime(entry.findtext("pubDate") or "")
        except (ValueError, OverflowError):
            continue
        if published.utcoffset() is None:
            continue
        # The RSS description is often a link back to the post. Use an opening paragraph when available.
        body = entry.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or ""
        first_paragraph = re.search(r"<p\b[^>]*>(.*?)</p>", body, re.IGNORECASE | re.DOTALL)
        description = first_paragraph[1] if first_paragraph else entry.findtext("description") or ""
        description = " ".join(unescape(re.sub(r"<[^>]+>", " ", description)).split())[:400]
        if description.startswith("The post ") and " appeared first on " in description:
            description = ""
        items.append((PublisherArticle(
            title=title, url=url, source=source, published_at=published.astimezone(timezone.utc),
        ), description))
    return items


async def _apple_items(
    client: httpx.AsyncClient, feed: ElementTree.Element,
) -> list[tuple[PublisherArticle, str]]:
    if feed.tag != f"{_ATOM}feed":
        raise ValueError("Expected the Apple Newsroom Atom feed.")
    titles = {}
    for entry in feed.findall(f"{_ATOM}entry"):
        title = (entry.findtext(f"{_ATOM}title") or "").strip()
        for link in entry.findall(f"{_ATOM}link"):
            url = link.get("href", "").strip()
            if (title and link.get("rel", "alternate") == "alternate"
                    and _publisher_link(url, {"www.apple.com"}) and urlsplit(url).path.startswith("/newsroom/")):
                titles.setdefault(url, title)
                break

    # Atom's updated field gives no original publication date. Read Apple Newsroom's article metadata.
    results = await asyncio.gather(*(
        _apple_article(client, url, title) for url, title in list(titles.items())[:10]
    ), return_exceptions=True)
    if results and all(isinstance(result, httpx.HTTPError) for result in results):
        raise ValueError("Apple Newsroom article pages are unavailable.")
    items = []
    for result in results:
        if isinstance(result, httpx.HTTPError) or result is None:
            continue
        if isinstance(result, BaseException):
            raise result
        items.append(result)
    return items


async def _apple_article(client: httpx.AsyncClient, url: str, title: str) -> tuple[PublisherArticle, str] | None:
    response = await client.get(url)
    response.raise_for_status()
    for script in re.finditer(
        r"""<script\b[^>]*\btype\s*=\s*['\"]application/ld\+json['\"][^>]*>(.*?)</script\s*>""",
        response.text, re.IGNORECASE | re.DOTALL,
    ):
        try:
            metadata = json.loads(script[1])
        except ValueError:
            continue
        if not isinstance(metadata, dict) or metadata.get("@type") != "NewsArticle":
            continue
        value = metadata.get("datePublished")
        if not isinstance(value, str):
            continue
        try:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}Z", value):
                published = date.fromisoformat(value[:-1])
            else:
                timestamp = datetime.fromisoformat(value)
                if timestamp.utcoffset() is None:
                    continue
                published = timestamp.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            continue
        description = metadata.get("description")
        return PublisherArticle(title=title, url=url, source="Apple Newsroom", published_at=published), (
            description.strip()[:400] if isinstance(description, str) else ""
        )
    return None
