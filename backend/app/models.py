from __future__ import annotations

"""Pydantic models and enums for API requests/responses."""

from datetime import date, datetime, timedelta
from enum import Enum
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

class HealthResponse(BaseModel):
    status: str

class PriceRange(str, Enum):
    """Supported ranges for price queries."""
    ONE_WEEK = "1W"
    ONE_MONTH = "1M"
    ONE_HUNDRED_DAYS = "100D"

    def start_date(self, today: date) -> date:
        days = {self.ONE_WEEK: 7, self.ONE_MONTH: 31, self.ONE_HUNDRED_DAYS: 100}
        return today - timedelta(days=days[self])

class PricePoint(BaseModel):
    date: date
    open: float
    high: float
    low: float
    close: float
    volume: int

class PricesResponse(BaseModel):
    ticker: str
    range: PriceRange
    points: List[PricePoint]

class NewsArticle(BaseModel):
    """Normalized news article with relevance metadata."""
    title: str
    url: str
    source: Optional[str] = None
    published_at: Optional[str] = None
    summary: Optional[str] = None
    relevance_score: float = Field(ge=0, le=1)
    relevance_reason: Optional[str] = None

class NewsResponse(BaseModel):
    ticker: str
    summary: str
    articles: List[NewsArticle]
    news_source: Literal["gdelt", "alpha_vantage"] = "alpha_vantage"


class PublisherArticle(BaseModel):
    title: str
    url: str
    source: str
    published_at: datetime | date
    summary: str | None = None


class PublisherBrief(BaseModel):
    ticker: str
    news_source: Literal["publisher"] = "publisher"
    status: Literal["ready", "empty", "unsupported"]
    cutoff_at: datetime
    as_of: datetime
    summary: str
    articles: list[PublisherArticle]


class MarketauxBrief(BaseModel):
    ticker: str
    range: PriceRange
    news_source: Literal["marketaux"] = "marketaux"
    status: Literal["ready", "empty", "not_configured"]
    cutoff_at: datetime
    as_of: datetime
    articles: list[PublisherArticle]


class PeriodClose(BaseModel):
    date: date
    close: float = Field(gt=0, allow_inf_nan=False)


class PeriodRequest(BaseModel):
    ticker: str = Field(min_length=1, max_length=32)
    range: PriceRange
    closes: list[PeriodClose] = Field(min_length=2, max_length=101)


class PeriodMove(BaseModel):
    date: date
    change_pct: float


class PeriodNewsContext(BaseModel):
    context: str
    source: PublisherArticle


class PeriodExplanation(BaseModel):
    status: Literal["ready", "unavailable", "rate_limited"]
    start_date: date
    end_date: date
    change_pct: float
    largest_moves: list[PeriodMove]
    recap: str | None = None
    news: list[PeriodNewsContext] = Field(default_factory=list)


class SearchSource(BaseModel):
    number: int
    title: str
    url: str


class SearchText(BaseModel):
    text: str
    sources: list[SearchSource] = Field(default_factory=list)


class SearchBrief(BaseModel):
    ticker: str
    news_source: Literal["gemini_search"] = "gemini_search"
    status: Literal["ready", "empty", "ambiguous"]
    cutoff_at: datetime | None
    as_of: datetime
    paragraphs: list[list[SearchText]] = Field(default_factory=list)
    search_suggestions_html: str | None = None

