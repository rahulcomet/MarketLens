"""Fetch dated and ranked article records without calling Gemini."""

import os
import re
from datetime import datetime, time, timezone
from urllib.parse import parse_qsl, urlsplit

import httpx
from pydantic import AwareDatetime, BaseModel, Field, HttpUrl, ValidationError

from app.models import MarketauxBrief, PriceRange, PublisherArticle
from app.services.provider_errors import ProviderError, retry_after_header
from app.services.response_cache import ResponseCache
from app.tickers import Ticker, normalize_exchange

_NEWS_URL = "https://api.marketaux.com/v1/news/all"
_MAX_ARTICLES = 3
_cache: ResponseCache[tuple[str, PriceRange, datetime], MarketauxBrief] = ResponseCache()


class _Entity(BaseModel):
    symbol: str
    exchange: str | None = None
    exchange_long: str | None = None
    country: str | None = None

    def matches(self, ticker: Ticker) -> bool:
        symbol = ticker.marketaux_symbol()
        if self.symbol.upper() != symbol:
            return False
        if not ticker.exchange:
            return True
        venue = ticker.venue
        if venue and self.country and self.country.lower() != venue.country:
            return False
        exchanges = {normalize_exchange(value) for value in (self.exchange, self.exchange_long) if value}
        if exchanges:
            return ticker.exchange in exchanges
        # A provider-native venue suffix can identify a listing when exchange fields are absent.
        return bool(venue and venue.marketaux_suffix and symbol.endswith(venue.marketaux_suffix))


class _Article(BaseModel):
    title: str
    published_at: AwareDatetime
    url: HttpUrl
    source: str | None = None
    description: str | None = None
    entities: list[_Entity] = Field(default_factory=list)


def _cutoff(price_range: PriceRange, as_of: datetime) -> datetime:
    return datetime.combine(price_range.start_date(as_of.date()), time.min, tzinfo=timezone.utc)


def get_cached_news(ticker: str, price_range: PriceRange, as_of: datetime) -> MarketauxBrief | None:
    key = (ticker, price_range, _cutoff(price_range, as_of))
    return _cache.get(key)


async def fetch_marketaux_news(
    ticker: Ticker, price_range: PriceRange, as_of: datetime, limit: int,
) -> MarketauxBrief:
    cutoff = _cutoff(price_range, as_of)
    token = os.getenv("MARKETAUX_API_TOKEN", "").strip()
    if not token:
        return MarketauxBrief(ticker=ticker.label, range=price_range, cutoff_at=cutoff, as_of=as_of,
                              status="not_configured", articles=[])
    key = (ticker.label, price_range, cutoff)
    brief = await _cache.get_or_load(key, lambda: _load_news(token, ticker, price_range, cutoff, as_of))
    return brief.model_copy(update={"articles": brief.articles[:limit]})


async def _load_news(
    token: str, ticker: Ticker, price_range: PriceRange, cutoff: datetime, as_of: datetime,
) -> MarketauxBrief:
    params = {
        "api_token": token,
        "symbols": ticker.marketaux_symbol(),
        "sort": "entity_match_score",
        "sort_order": "desc",
        "filter_entities": "true",
        "group_similar": "true",
        "limit": _MAX_ARTICLES,
        "published_after": cutoff.strftime("%Y-%m-%dT%H:%M:%S"),
        "published_before": as_of.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    if ticker.venue:
        params["countries"] = ticker.venue.country
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(_NEWS_URL, params=params)
        if response.status_code == 402:
            raise ProviderError(429, "The Marketaux news allowance has been used up.", retry_after_header(response))
        if response.status_code == 429:
            raise ProviderError(429, "The Marketaux news limit has been reached.", retry_after_header(response))
        if response.status_code in {401, 403}:
            raise ProviderError(503, "Marketaux did not accept the news API credentials.")
        response.raise_for_status()
        payload = response.json()
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            raise ValueError("Invalid news response")
        articles = _select_articles(data, ticker, cutoff, as_of)
        return MarketauxBrief(
            ticker=ticker.label, range=price_range, cutoff_at=cutoff, as_of=as_of,
            status="ready" if articles else "empty", articles=articles,
        )
    except httpx.TimeoutException:
        raise ProviderError(504, "The news provider took too long to respond.") from None
    except (httpx.HTTPError, ValueError):
        raise ProviderError(502, "The news feed is temporarily unavailable.") from None


def _select_articles(
    rows: list[object], ticker: Ticker, cutoff: datetime, as_of: datetime,
) -> list[PublisherArticle]:
    articles = []
    titles = set()
    urls = set()
    for row in rows:
        try:
            item = _Article.model_validate(row)
        except ValidationError:
            continue
        if not cutoff <= item.published_at <= as_of:
            continue
        if not any(entity.matches(ticker) for entity in item.entities):
            continue
        title = item.title.strip()
        title_key = tuple(re.findall(r"\w+", title.casefold()))
        url = str(item.url)
        parsed_url = urlsplit(url)
        query = tuple(sorted(
            (name, value) for name, value in parse_qsl(parsed_url.query, keep_blank_values=True)
            if not name.lower().startswith("utm_")
        ))
        url_key = (parsed_url.netloc, parsed_url.path, query)
        if not title or item.url.username or item.url.password or title_key in titles or url_key in urls:
            continue
        titles.add(title_key)
        urls.add(url_key)
        articles.append(PublisherArticle(
            title=title, url=url, source=(item.source or "").strip() or item.url.host or "Publisher",
            published_at=item.published_at, summary=(item.description or "").strip() or None,
        ))
        if len(articles) == _MAX_ARTICLES:
            break
    return articles
