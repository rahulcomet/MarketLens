import json
import unittest
from datetime import datetime
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.main import app


class FixedClock(datetime):
    @classmethod
    def now(cls, tz):
        return cls.fromisoformat("2026-12-06T12:00:00+00:00").astimezone(tz)


def rss_item(slug, published):
    return f"""<item><title>{slug}</title>
        <link>https://news.microsoft.com/source/{slug}/</link>
        <pubDate>{published}</pubDate><description>Publisher description</description></item>"""


class PublisherBriefTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.enterContext(patch.dict("os.environ", {"NEWS_PROVIDER": "publisher", "GEMINI_API_KEY": "test"}))
        self.enterContext(patch("app.routes.datetime", FixedClock, create=True))
        self.requests = []
        self.gemini_input = []
        self.gemini_status = 200
        self.microsoft_response = httpx.Response(200, text="<rss><channel/></rss>")
        self.apple_entries = {}
        real_client = httpx.AsyncClient
        self.enterContext(patch("httpx.AsyncClient", side_effect=lambda **options: real_client(
            transport=httpx.MockTransport(self.reply), **options,
        )))

    def reply(self, request):
        url = request.url
        self.requests.append(url)
        if str(url) == "https://news.microsoft.com/source/feed/":
            return self.microsoft_response
        if str(url) == "https://www.apple.com/newsroom/rss-feed.rss":
            entries = "".join(f"""<entry><title>{slug}</title><updated>2026-12-05T10:00:00Z</updated>
                <link href="https://www.apple.com/newsroom/2026/12/{slug}/"/></entry>"""
                for slug in self.apple_entries)
            return httpx.Response(200, text=f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>')
        if url.host == "www.apple.com":
            published = self.apple_entries[url.path.split("/")[-2]]
            schema = json.dumps({"@type": "NewsArticle", "datePublished": published, "description": "Apple release"})
            return httpx.Response(200, text=f'<script type="application/ld+json">{schema}</script>')
        if url.host == "generativelanguage.googleapis.com":
            self.gemini_input = json.loads(request.content)["contents"][0]["parts"][0]["text"]
            return httpx.Response(self.gemini_status, json={"candidates": [{"content": {"parts": [{"text":
                '[{"id": 1, "summary": "Recap from the publisher text."}]'
            }]}}]})
        self.fail(f"Unexpected network request to {url.host}")

    def set_microsoft_items(self, *items):
        self.microsoft_response = httpx.Response(200, text=f"<rss><channel>{''.join(items)}</channel></rss>")

    def test_microsoft_applies_inclusive_utc_bounds_before_sending_to_gemini(self):
        self.set_microsoft_items(
            rss_item("stale", "Sun, 29 Nov 2026 11:59:59 +0000"),
            rss_item("at-cutoff", "Sun, 29 Nov 2026 20:00:00 +0800"),
            rss_item("at-as-of", "Sun, 06 Dec 2026 12:00:00 +0000"),
            rss_item("future", "Sun, 06 Dec 2026 12:00:01 +0000"),
            rss_item("missing", ""),
        )
        response = self.client.get("/api/v1/news", params={"ticker": "msft"})
        self.assertEqual(response.status_code, 200)
        brief = response.json()
        self.assertEqual(brief["news_source"], "publisher")
        self.assertEqual(brief["cutoff_at"], "2026-11-29T12:00:00Z")
        self.assertEqual(brief["as_of"], "2026-12-06T12:00:00Z")
        self.assertEqual([article["title"] for article in brief["articles"]], ["at-as-of", "at-cutoff"])
        self.assertEqual(brief["articles"][0]["url"], "https://news.microsoft.com/source/at-as-of/")
        self.assertEqual(brief["articles"][0]["summary"], "Recap from the publisher text.")
        for excluded in ('"stale"', '"future"', '"missing"'):
            self.assertNotIn(excluded, self.gemini_input)

    def test_apple_uses_original_publication_date_and_excludes_partial_days(self):
        self.apple_entries = {
            "old-but-recently-updated": "2026-11-24Z",
            "partial-cutoff-day": "2026-11-29Z",
            "partial-as-of-day": "2026-12-06Z",
            "recent": "2026-12-03Z",
            "undated": None,
        }
        response = self.client.get("/api/v1/news", params={"ticker": "AAPL"})
        self.assertEqual(response.status_code, 200)
        articles = response.json()["articles"]
        self.assertEqual([article["title"] for article in articles], ["recent"])
        self.assertEqual(articles[0]["published_at"], "2026-12-03")

    def test_gemini_error_preserves_publisher_headlines(self):
        self.set_microsoft_items(rss_item("news", "Wed, 02 Dec 2026 12:00:00 +0000"))
        self.gemini_status = 503
        response = self.client.get("/api/v1/news?ticker=MSFT")
        self.assertEqual(response.status_code, 200)
        brief = response.json()
        self.assertIn("unavailable", brief["summary"].lower())
        self.assertEqual(brief["articles"][0]["title"], "news")
        self.assertIsNone(brief["articles"][0]["summary"])

    def test_empty_unsupported_and_unavailable_are_distinct(self):
        empty = self.client.get("/api/v1/news?ticker=MSFT").json()
        self.assertEqual(empty["status"], "empty")
        self.assertEqual(empty["articles"], [])
        unsupported = self.client.get("/api/v1/news?ticker=TSLA").json()
        self.assertEqual(unsupported["status"], "unsupported")
        self.assertEqual(len(self.requests), 1)
        self.microsoft_response = httpx.Response(503)
        unavailable = self.client.get("/api/v1/news?ticker=MSFT")
        self.assertEqual(unavailable.status_code, 502)
        self.assertIn("unavailable", unavailable.json()["detail"].lower())


if __name__ == "__main__":
    unittest.main()
