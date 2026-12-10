from __future__ import annotations

"""News curation helpers and simple relevance scoring."""

from typing import List

from httpx import HTTPError

from app.models import NewsArticle
from app.services.llm import LlmClient

def curate_news(articles: List[NewsArticle], limit: int) -> List[NewsArticle]:
    """Rank headlines locally without requiring Gemini credentials."""
    return sorted(articles, key=lambda article: article.relevance_score, reverse=True)[:limit]

async def summarize_news(ticker: str, articles: List[NewsArticle]) -> str:
    """Keep articles available when the optional summary cannot be generated."""
    if not articles:
        return f"No matching headlines found for {ticker.upper()}."
    try:
        summary = await LlmClient().summarize(ticker, articles)
    except (ValueError, HTTPError):
        summary = ""
    return summary or "AI summary unavailable. The source headlines are listed below."


def score_article_match(ticker: str, title: str, summary: str) -> float:
    """Heuristic relevance score based on ticker mentions."""
    text = f"{title} {summary}".lower()
    ticker = ticker.lower()
    if not text.strip():
        return 0.0
    return 1.0 if ticker in text else 0.3
