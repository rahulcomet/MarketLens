from __future__ import annotations

"""Alpha Vantage API client and response parsing."""

import os
import re
from datetime import datetime, timezone
from typing import List
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.models import NewsArticle, PricePoint, PriceRange
from app.services.env_utils import read_env_key
from app.services.news import score_article_match
from app.services.provider_errors import ProviderError, retry_after_header


class _DailyPrice(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    open: float = Field(alias="1. open")
    high: float = Field(alias="2. high")
    low: float = Field(alias="3. low")
    close: float = Field(alias="4. close")
    volume: int = Field(alias="5. volume")


class AlphaVantageClient:
    """Thin async client for Alpha Vantage market data."""
    def __init__(self) -> None:
        self.api_key = os.getenv("ALPHAVANTAGE_API_KEY", "").strip()
        if not self.api_key:
            self.api_key = (read_env_key("ALPHAVANTAGE_API_KEY") or "").strip()
        if not self.api_key:
            raise ProviderError(503, "Alpha Vantage is not configured.")

    async def _request(self, params: dict[str, str]) -> dict:
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.get("https://www.alphavantage.co/query", params={
                    **params, "apikey": self.api_key,
                })
        except httpx.TimeoutException:
            raise ProviderError(504, "Alpha Vantage timed out. Try again shortly.") from None
        except httpx.HTTPError:
            raise ProviderError(502, "Alpha Vantage is temporarily unavailable.") from None
        return _parse_alpha_response(response)

    async def fetch_prices(self, ticker: str, range: PriceRange) -> List[PricePoint]:
        """Fetch daily price points for a ticker within a range."""
        data = await self._request({
            "function": "TIME_SERIES_DAILY",
            "symbol": ticker.upper(),
            "outputsize": "compact",
        })
        series = data.get("Time Series (Daily)")
        if series is None or series == {}:
            raise ProviderError(404, "Alpha Vantage returned no price data for this ticker.")
        if not isinstance(series, dict):
            raise ProviderError(502, "Alpha Vantage returned unreadable price data.")

        cutoff = range.start_date(datetime.now(timezone.utc).date())
        points: List[PricePoint] = []
        try:
            for day, values in series.items():
                day_date = datetime.strptime(day, "%Y-%m-%d").date()
                if day_date >= cutoff:
                    points.append(PricePoint(date=day_date, **_DailyPrice.model_validate(values).model_dump()))
        except (ValueError, OverflowError):
            raise ProviderError(502, "Alpha Vantage returned unreadable price data.") from None

        points.sort(key=lambda item: item.date)
        return points

    async def fetch_news(self, ticker: str) -> List[NewsArticle]:
        """Fetch recent news articles for a ticker."""
        sanitized_ticker = _sanitize_news_ticker(ticker)
        data = await self._request({
            "function": "NEWS_SENTIMENT",
            "tickers": sanitized_ticker,
            "limit": "50",
        })
        feed = data.get("feed")
        if not isinstance(feed, list):
            raise ProviderError(502, "Alpha Vantage returned unreadable news data.")

        articles: List[NewsArticle] = []
        for item in feed:
            if not isinstance(item, dict) or not isinstance(item.get("title"), str):
                continue
            title = item["title"].strip()
            try:
                article = NewsArticle(
                    title=title,
                    url=item.get("url"),
                    source=item.get("source"),
                    published_at=item.get("time_published"),
                    summary=item.get("summary"),
                    relevance_score=0,
                    relevance_reason="Keyword match score",
                )
                link = urlsplit(article.url)
            except ValueError:
                continue
            if title and link.scheme in {"https", "http"} and link.hostname and not link.username and not link.password:
                article.relevance_score = score_article_match(ticker, title, article.summary or "")
                articles.append(article)

        return articles


def _parse_alpha_response(response: httpx.Response) -> dict:
    """Validate and decode Alpha Vantage responses."""
    if response.status_code == 429:
        raise ProviderError(429, "The Alpha Vantage request limit has been reached.", retry_after_header(response))
    if response.status_code in {401, 403}:
        raise ProviderError(503, "Alpha Vantage denied access to this data.")
    if not response.is_success:
        raise ProviderError(502, "Alpha Vantage is temporarily unavailable.")

    try:
        data = response.json()
    except ValueError:
        raise ProviderError(502, "Alpha Vantage returned unreadable data.") from None
    if not isinstance(data, dict):
        raise ProviderError(502, "Alpha Vantage returned unreadable data.")

    for key in ("Error Message", "Note", "Information"):
        message = data.get(key)
        if isinstance(message, str) and message.strip():
            if re.search(r"premium\s+(?:endpoint|api function|subscribers only)|requires (?:a )?premium|premium-only", message, re.I):
                raise ProviderError(503, "This Alpha Vantage endpoint requires a premium plan.")
            if re.search(r"rate limit|call frequency|requests per|quota", message, re.I):
                raise ProviderError(429, "The Alpha Vantage request limit has been reached.", retry_after_header(response))
            if "invalid api call" in message.lower():
                raise ProviderError(422, "Alpha Vantage did not recognize this ticker. Check the symbol and exchange.")
            raise ProviderError(502, "Alpha Vantage could not provide this data.")

    return data


def _sanitize_news_ticker(ticker: str) -> str:
    # Alpha Vantage news endpoint rejects tickers with non-alphanumeric chars (e.g., BRK.B).
    cleaned = re.sub(r"[^A-Za-z0-9:_]", "", ticker.upper())
    if not cleaned:
        raise ValueError(f"Invalid ticker format: {ticker}")
    return cleaned
