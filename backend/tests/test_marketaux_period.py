import json
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.main import app
from app.services.response_cache import ResponseCache
from test_publisher_brief import FixedClock


class MarketauxPeriodTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("app.services.marketaux._cache", ResponseCache()))
        self.enterContext(patch("app.services.period._draft_cache", ResponseCache()))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.enterContext(patch.dict("os.environ", {
            "NEWS_PROVIDER": "", "MARKETAUX_API_TOKEN": "fixture", "GEMINI_API_KEY": "fixture",
        }))
        self.enterContext(patch("app.routes.datetime", FixedClock))
        self.enterContext(patch("app.services.alpha_vantage.datetime", FixedClock))
        self.requests = []
        self.news_status = 200
        self.news_headers = {}
        self.alpha_response = None
        self.alpha_failure = None
        self.gemini_statuses = []
        self.articles = [self.article("Company announces a project", "2026-12-03T09:00:00Z")]
        real_client = httpx.AsyncClient
        self.enterContext(patch("httpx.AsyncClient", side_effect=lambda **options: real_client(
            transport=httpx.MockTransport(self.reply), **options,
        )))

    def article(self, title, published, url="https://example.com/project", exchange="NASDAQ"):
        return {
            "title": title, "published_at": published, "url": url, "source": "example.com",
            "description": "Publisher's original article description.",
            "entities": [{"symbol": "TEST", "exchange": exchange}],
        }

    def reply(self, request):
        self.requests.append(request)
        if request.url.host == "api.marketaux.com":
            return httpx.Response(self.news_status, json={"data": self.articles}, headers=self.news_headers)
        if request.url.host == "www.alphavantage.co":
            if self.alpha_failure:
                raise self.alpha_failure("fixture connection error", request=request)
            if self.alpha_response is not None:
                return self.alpha_response
            return httpx.Response(200, json={"Time Series (Daily)": {"2026-12-04": {
                "1. open": "100", "2. high": "110", "3. low": "99", "4. close": "107", "5. volume": "1000",
            }}})
        self.assertEqual(request.url.host, "generativelanguage.googleapis.com")
        if self.gemini_statuses:
            status = self.gemini_statuses.pop(0)
            if status != 200:
                return httpx.Response(status, json={"error": {"status": "fixture"}})
        body = {"recap": "The closing price rose over the selected period.", "news": [
            {"id": 1, "context": "The company announced a project during the period."},
            {"id": 9, "context": "Unknown source"},
        ]}
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(body)}]}}]})

    def test_news_filters_dates_exchanges_and_duplicates_without_gemini(self):
        self.articles.extend([
            self.article("Company announces a project", "2026-12-04T09:00:00Z", "https://example.org/reprint"),
            self.article("Old project", "2026-11-28T23:59:59Z", "https://example.com/old"),
            self.article("Future project", "2026-12-06T12:00:01Z", "https://example.com/future"),
            self.article("Different listing", "2026-12-05T10:00:00Z", "https://example.com/other", "LSE"),
        ])
        params = {"ticker": "NASDAQ:TEST", "range": "1W", "limit": 10}
        response = self.client.get("/api/v1/news", params=params)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["cutoff_at"], "2026-11-29T00:00:00Z")
        self.assertEqual(data["range"], "1W")
        self.assertEqual([article["summary"] for article in data["articles"]], [
            "Publisher's original article description.",
        ])
        self.assertEqual(self.client.get("/api/v1/news", params=params).json(), data)
        self.assertEqual(len(self.requests), 1)
        upstream = self.requests[0].url.params
        self.assertEqual(upstream["symbols"], "TEST")
        self.assertEqual(upstream["sort"], "entity_match_score")
        self.assertEqual(upstream["limit"], "3")

    def test_quota_error_is_distinct_and_a_retry_can_recover(self):
        self.news_status = 429
        self.news_headers = {"Retry-After": "45"}
        path = "/api/v1/news?ticker=TEST&range=100D"
        response = self.client.get(path, headers={"Origin": "https://mlens.vercel.app"})
        self.assertEqual(response.status_code, 429)
        self.assertIn("Marketaux", response.json()["detail"])
        self.assertNotIn("fixture", response.text)
        self.assertEqual(response.headers.get("Retry-After"), "45")
        self.assertIn("Retry-After", response.headers.get("Access-Control-Expose-Headers", ""))
        self.news_status = 200
        self.assertEqual(self.client.get(path).json()["status"], "ready")

    def test_price_timeout_returns_a_safe_error(self):
        self.alpha_failure = httpx.ReadTimeout
        with patch.dict("os.environ", {"ALPHAVANTAGE_API_KEY": "fixture"}):
            response = self.client.get("/api/v1/prices?ticker=TEST")
        self.assertEqual(response.status_code, 504)
        self.assertIn("timed out", response.json()["detail"])

    def test_price_failure_does_not_expose_the_provider_key(self):
        self.alpha_response = httpx.Response(500, text="not JSON")
        with patch.dict("os.environ", {"ALPHAVANTAGE_API_KEY": "fixture"}):
            response = self.client.get("/api/v1/prices?ticker=TEST")
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("fixture", response.text)

    def test_alpha_vantage_premium_and_quota_have_distinct_statuses(self):
        with patch.dict("os.environ", {"ALPHAVANTAGE_API_KEY": "fixture", "NEWS_PROVIDER": "alpha_vantage"}):
            self.alpha_response = httpx.Response(200, json={"Information": "This is a premium endpoint."})
            premium = self.client.get("/api/v1/news?ticker=TEST")
            self.alpha_response = httpx.Response(200, json={"Information":
                "Our standard API rate limit is 25 requests per day. Consider a premium plan."})
            quota = self.client.get("/api/v1/prices?ticker=TEST")
        self.assertEqual(premium.status_code, 503)
        self.assertIn("premium", premium.json()["detail"])
        self.assertEqual(quota.status_code, 429)
        self.assertIn("limit", quota.json()["detail"])

    def test_malformed_price_payload_returns_a_safe_upstream_error(self):
        self.alpha_response = httpx.Response(200, json=["unexpected payload"])
        with patch.dict("os.environ", {"ALPHAVANTAGE_API_KEY": "fixture"}):
            response = self.client.get("/api/v1/prices?ticker=TEST")
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["detail"], "Alpha Vantage returned unreadable data.")

    def test_nonfinite_price_in_provider_response_is_an_upstream_error(self):
        self.alpha_response = httpx.Response(200, json={"Time Series (Daily)": {"2026-12-04": {
            "1. open": "100", "2. high": "110", "3. low": "99", "4. close": "NaN", "5. volume": "1000",
        }}})
        with patch.dict("os.environ", {"ALPHAVANTAGE_API_KEY": "fixture"}):
            response = self.client.get("/api/v1/prices?ticker=TEST")
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["detail"], "Alpha Vantage returned unreadable price data.")

    def test_missing_token_keeps_the_news_panel_available_without_upstream_requests(self):
        with patch.dict("os.environ", {"MARKETAUX_API_TOKEN": ""}):
            response = self.client.get("/api/v1/news?ticker=TEST&range=100D")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "not_configured")
        self.assertEqual(response.json()["cutoff_at"], "2026-08-28T00:00:00Z")
        self.assertEqual(self.requests, [])

    def test_explanation_uses_chart_closes_and_cached_sources_on_request(self):
        self.client.get("/api/v1/news?ticker=TEST&range=1M")
        self.assertEqual(len(self.requests), 1)
        response = self.client.post("/api/v1/explain", json={
            "ticker": "TEST", "range": "1M", "closes": [
                {"date": "2026-12-02", "close": 100}, {"date": "2026-12-03", "close": 110},
            ],
        })
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["change_pct"], 10)
        self.assertEqual([item["source"]["url"] for item in result["news"]], ["https://example.com/project"])
        self.assertEqual(len(self.requests), 2)
        gemini = self.requests[-1]
        self.assertIn("gemini-3.5-flash-lite", gemini.url.path)
        self.assertNotIn("tools", json.loads(gemini.content))

    def test_explanation_rejects_price_points_outside_the_selected_period(self):
        response = self.client.post("/api/v1/explain", json={
            "ticker": "TEST", "range": "1W", "closes": [
                {"date": "2026-11-28", "close": 100}, {"date": "2026-12-03", "close": 110},
            ],
        })
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.requests, [])

    def test_explanation_retries_once_after_a_temporary_gemini_error(self):
        self.gemini_statuses = [503, 200]
        result = self.explain_week().json()
        self.assertEqual(result["status"], "ready")
        self.assertEqual(len(self.requests), 2)

    def test_repeated_gemini_error_keeps_price_statistics(self):
        self.gemini_statuses = [503, 503]
        result = self.explain_week().json()
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["change_pct"], 10)
        self.assertEqual(len(self.requests), 2)

    def test_gemini_quota_error_keeps_price_statistics_and_does_not_retry(self):
        self.gemini_statuses = [429]
        result = self.explain_week().json()
        self.assertEqual(result["status"], "rate_limited")
        self.assertEqual(result["change_pct"], 10)
        self.assertEqual(len(self.requests), 1)

    def test_cached_marketaux_news_stays_available_when_provider_rate_limits(self):
        first = self.client.get("/api/v1/news?ticker=TEST&range=1W")
        self.news_status = 429
        self.news_headers = {"Retry-After": "30"}
        cached = self.client.get("/api/v1/news?ticker=TEST&range=1W")
        blocked = self.client.get("/api/v1/news?ticker=NEXT&range=1W")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(cached.json(), first.json())
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked.headers)
        self.assertEqual(len(self.requests), 2)

    def test_cached_explanation_stays_available_when_gemini_rate_limits(self):
        first = self.explain_week()
        self.gemini_statuses = [429]
        cached = self.explain_week()
        blocked = self.explain_week(ticker="NEXT")
        self.assertEqual(first.json()["status"], "ready")
        self.assertEqual(cached.json(), first.json())
        self.assertEqual(blocked.json()["status"], "rate_limited")
        self.assertEqual(len(self.requests), 2)

    def test_explanation_excludes_headlines_published_after_the_last_close_date(self):
        self.articles = [self.article("Weekend project", "2026-12-05T09:00:00Z")]
        self.client.get("/api/v1/news?ticker=TEST&range=1W")
        result = self.explain_week().json()
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["news"], [])

    def test_exchange_qualified_news_rejects_unknown_listing_matches(self):
        self.articles[0]["entities"] = [{"symbol": "TEST", "exchange": None, "country": "gb"}]
        result = self.client.get("/api/v1/news?ticker=NASDAQ:TEST&range=1W").json()
        self.assertEqual(result["status"], "empty")

    def test_qualified_prices_use_the_provider_symbol(self):
        with patch.dict("os.environ", {"ALPHAVANTAGE_API_KEY": "fixture"}):
            result = self.client.get("/api/v1/prices", params={"ticker": "NASDAQ:NVDA", "range": "1W"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["ticker"], "NASDAQ:NVDA")
        self.assertEqual(result.json()["points"][0]["close"], 107)
        self.assertEqual(self.requests[0].url.params["symbol"], "NVDA")

    def test_toronto_listing_maps_to_both_provider_formats(self):
        self.articles[0]["entities"] = [{"symbol": "SHOP.TO", "exchange": None, "country": "ca"}]
        with patch.dict("os.environ", {"ALPHAVANTAGE_API_KEY": "fixture"}):
            price = self.client.get("/api/v1/prices", params={"ticker": "XTSE:SHOP", "range": "1W"})
            news = self.client.get("/api/v1/news", params={"ticker": "XTSE:SHOP", "range": "1W"})
        self.assertEqual(price.json()["ticker"], "XTSE:SHOP")
        self.assertEqual(news.json()["status"], "ready")
        self.assertEqual(self.requests[0].url.params["symbol"], "SHOP.TRT")
        self.assertEqual(self.requests[1].url.params["symbols"], "SHOP.TO")
        self.assertEqual(self.requests[1].url.params["countries"], "ca")

    def test_conflicting_exchange_qualifier_is_rejected_before_provider_call(self):
        for path in ("/api/v1/prices", "/api/v1/news"):
            response = self.client.get(path, params={"ticker": "NASDAQ:SHOP.TO"})
            self.assertEqual(response.status_code, 422)
        self.assertEqual(self.requests, [])

    def explain_week(self, ticker="TEST"):
        return self.client.post("/api/v1/explain", json={
            "ticker": ticker, "range": "1W", "closes": [
                {"date": "2026-12-02", "close": 100}, {"date": "2026-12-03", "close": 110},
            ],
        })
