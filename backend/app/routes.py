from __future__ import annotations

"""API route handlers for prices and news."""

import os
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, HTTPException, Query, Response

from app.models import (
    HealthResponse, MarketauxBrief, NewsResponse, PeriodExplanation, PeriodRequest,
    PriceRange, PricesResponse, PublisherBrief, SearchBrief,
)
from app.services.alpha_vantage import AlphaVantageClient
from app.services.gdelt import GdeltRateLimited, fetch_gdelt_news
from app.services.marketaux import fetch_marketaux_news
from app.services.news import curate_news, summarize_news
from app.services.period import explain_period
from app.services.provider_errors import ProviderError, retry_after_header
from app.services.publisher_news import build_publisher_brief
from app.services.search_news import build_search_brief
from app.tickers import Ticker

router = APIRouter()

@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """Lightweight health check for uptime monitoring."""
    return HealthResponse(status="ok")

@router.get("/prices", response_model=PricesResponse)
async def get_prices(
    ticker: str = Query(..., min_length=1, max_length=32),
    range: PriceRange = Query(PriceRange.ONE_MONTH, alias="range"),
) -> PricesResponse:
    """Fetch daily price series for a ticker within a range."""
    listing = _parse_ticker(ticker)
    symbol = _alpha_symbol(listing)
    points = await AlphaVantageClient().fetch_prices(symbol, range)

    return PricesResponse(
        ticker=listing.label,
        range=range,
        points=points,
    )

def _parse_ticker(ticker: str) -> Ticker:
    try:
        return Ticker.parse(ticker)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _alpha_symbol(listing: Ticker) -> str:
    try:
        return listing.alpha_symbol()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/news", response_model=MarketauxBrief | SearchBrief | PublisherBrief | NewsResponse)
async def get_news(
    response: Response,
    ticker: str = Query(..., min_length=1, max_length=32),
    limit: int = Query(3, ge=1, le=10),
    company: str | None = Query(None, min_length=3, max_length=80),
    include_older: bool = Query(False),
    range: PriceRange = Query(PriceRange.ONE_MONTH, alias="range"),
) -> MarketauxBrief | SearchBrief | PublisherBrief | NewsResponse:
    """Fetch news for a ticker from the configured provider."""
    listing = _parse_ticker(ticker)
    provider = os.getenv("NEWS_PROVIDER", "").strip().lower() or "marketaux"
    if provider == "marketaux":
        as_of = datetime.now(timezone.utc).replace(microsecond=0)
        return await fetch_marketaux_news(listing, range, as_of, limit)
    if provider not in {"gdelt", "alpha_vantage", "gemini_search", "publisher"}:
        raise HTTPException(status_code=503, detail="The news provider is not configured.")
    use_gdelt = provider == "gdelt"
    try:
        if provider in {"gemini_search", "publisher"}:
            as_of = datetime.now(timezone.utc).replace(microsecond=0)
            if provider == "gemini_search":
                response.headers["Cache-Control"] = "no-store"
                return await build_search_brief(listing.label, company, limit, as_of, include_older=include_older)
            return await build_publisher_brief(listing.label, limit, as_of)
        if use_gdelt:
            raw_articles = await fetch_gdelt_news(listing.symbol, limit, company)
        else:
            raw_articles = await AlphaVantageClient().fetch_news(_alpha_symbol(listing))
    except GdeltRateLimited as exc:
        raise HTTPException(
            status_code=429,
            detail="GDELT is rate limiting news requests.",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            raise ProviderError(
                429, "Google Search is rate limiting news requests.", retry_after_header(exc.response),
            ) from None
        raise HTTPException(status_code=502, detail="News is temporarily unavailable.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    curated = curate_news(raw_articles, limit=limit)
    summary = await summarize_news(listing.label, curated)

    return NewsResponse(
        ticker=listing.label,
        summary=summary,
        articles=curated,
        news_source="gdelt" if use_gdelt else "alpha_vantage",
    )


@router.post("/explain", response_model=PeriodExplanation)
async def post_explanation(request: PeriodRequest) -> PeriodExplanation:
    """Explain the price window currently on the dashboard."""
    ticker = _parse_ticker(request.ticker)
    try:
        return await explain_period(request, ticker, datetime.now(timezone.utc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
