"""Fetch recent headlines and publisher links from the GDELT DOC API."""

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import ceil
import re
from urllib.parse import urlsplit

import httpx

from app.models import NewsArticle
from app.services.news import score_article_match

_DOC_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
_MIN_RETRY_DELAY = 6
_MAX_INLINE_RETRY_DELAY = 10
_COMPANIES = {
    "AAPL": "Apple",
    "AMD": "Advanced Micro Devices",
    "AMZN": "Amazon",
    "GOOG": "Alphabet",
    "GOOGL": "Alphabet",
    "META": "Meta Platforms",
    "MSFT": "Microsoft",
    "NVDA": "Nvidia",
    "TSLA": "Tesla",
}


class GdeltRateLimited(ValueError):
    def __init__(self, retry_after: int) -> None:
        self.retry_after = retry_after
        super().__init__(f"GDELT is rate limiting news requests. Try again in {retry_after} seconds.")


def _retry_after(response: httpx.Response) -> int:
    value = response.headers.get("Retry-After", "").strip()
    try:
        delay = int(value)
    except ValueError:
        if not value:
            return _MIN_RETRY_DELAY
        try:
            when = parsedate_to_datetime(value)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            delay = ceil((when - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return _MIN_RETRY_DELAY
    return max(_MIN_RETRY_DELAY, delay)


async def fetch_gdelt_news(ticker: str, limit: int, company: str | None = None) -> list[NewsArticle]:
    name = company or _COMPANIES.get(ticker.upper(), ticker)
    company_query = re.sub(r"[^\w .&-]", " ", name).strip()
    if len(company_query) < 3:
        raise ValueError("GDELT needs a company name for ticker symbols shorter than three characters.")

    params = {
        "query": f'"{company_query}" sourcelang:english',
        "mode": "artlist",
        "format": "json",
        "sort": "hybridrel",
        "timespan": "7d",
        "maxrecords": max(10, limit),
    }
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            response = await client.get(_DOC_URL, params=params)
            if response.status_code == 429:
                delay = _retry_after(response)
                if delay > _MAX_INLINE_RETRY_DELAY:
                    raise GdeltRateLimited(delay)
                await asyncio.sleep(delay)
                response = await client.get(_DOC_URL, params=params)
                if response.status_code == 429:
                    raise GdeltRateLimited(_retry_after(response))
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ValueError("News is temporarily unavailable from GDELT.") from exc

    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError("GDELT returned an unreadable news response.") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("articles", []), list):
        raise ValueError("GDELT returned an unexpected news response.")

    articles = []
    seen_urls = set()
    for item in payload.get("articles", []):
        if not isinstance(item, dict):
            continue
        title = item.get("title")
        url = item.get("url")
        if not isinstance(title, str) or not title.strip() or not isinstance(url, str):
            continue
        try:
            link = urlsplit(url)
        except ValueError:
            continue
        if link.scheme not in {"https", "http"} or not link.hostname or url in seen_urls:
            continue
        seen_urls.add(url)
        articles.append(NewsArticle(
            title=title.strip(),
            url=url,
            source=link.hostname,
            relevance_score=max(
                score_article_match(company_query, title, ""),
                score_article_match(ticker, title, ""),
            ),
            relevance_reason="Company name or ticker match",
        ))
    return articles
