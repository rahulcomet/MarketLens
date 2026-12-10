import json
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.main import app
from test_publisher_brief import FixedClock


class SearchBriefTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.enterContext(patch.dict("os.environ", {
            "NEWS_PROVIDER": "gemini_search", "GEMINI_API_KEY": "test", "GEMINI_MODEL": "gemini-2.5-flash-lite",
        }))
        self.enterContext(patch("app.routes.datetime", FixedClock))
        self.first_sentence = "2026-12-02 — Berkshire disclosed a $2 billion project in Québec."
        self.suggestions = '<div><a href="https://www.google.com/search?q=berkshire">Berkshire</a></div>'
        self.candidate = {
            "finishReason": "STOP",
            "content": {"parts": [
                {"thought": True, "text": "Internal reasoning"},
                {"text": self.first_sentence + " The plans are preliminary."},
            ]},
            "groundingMetadata": {
                "groundingChunks": [
                    {"web": {"uri": "https://example.com/project", "title": "Example publisher"}},
                    {"web": {"uri": "javascript:void(0)", "title": "Unsafe URL"}},
                ],
                "groundingSupports": [{
                    "segment": {"partIndex": 1, "endIndex": len(self.first_sentence.encode())},
                    "groundingChunkIndices": [0, 1, 0],
                }],
                "searchEntryPoint": {"renderedContent": self.suggestions},
            },
        }
        self.gemini_status = 200
        self.candidate_queue = []
        self.requested_hosts = []
        self.request_body = None
        real_client = httpx.AsyncClient
        self.enterContext(patch("httpx.AsyncClient", side_effect=lambda **options: real_client(
            transport=httpx.MockTransport(self.reply), **options,
        )))

    def reply(self, request):
        self.requested_hosts.append(request.url.host)
        if request.url.host == "generativelanguage.googleapis.com":
            self.assertEqual(request.headers["x-goog-api-key"], "test")
            self.request_body = json.loads(request.content)
            candidate = self.candidate_queue.pop(0) if self.candidate_queue else self.candidate
            return httpx.Response(self.gemini_status, json={"candidates": [candidate]})
        return httpx.Response(200, json={"feed": []})

    def test_exchange_qualified_ticker_has_a_cited_brief_with_the_requested_window(self):
        response = self.client.get("/api/v1/news", params={"ticker": "nyse:brk.b", "limit": 2})
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["news_source"], "gemini_search")
        self.assertEqual(result["ticker"], "NYSE:BRK.B")
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertEqual(self.request_body["tools"], [{"googleSearch": {"timeRangeFilter": {
            "startTime": "2026-11-29T12:00:00Z", "endTime": "2026-12-06T12:00:00Z",
        }}}])
        self.assertEqual(result["search_suggestions_html"], self.suggestions)
        self.assertEqual(result["paragraphs"], [[
            {"text": self.first_sentence, "sources": [{"number": 1, "title": "Example publisher", "url": "https://example.com/project"}]},
            {"text": " The plans are preliminary.", "sources": []},
        ]])

    def test_empty_and_upstream_failure_do_not_return_uncited_prose(self):
        self.candidate.pop("groundingMetadata")
        response = self.client.get("/api/v1/news?ticker=NVDA")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "empty")
        self.assertNotIn(self.first_sentence, response.text)
        self.gemini_status = 503
        response = self.client.get("/api/v1/news?ticker=NVDA")
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("https://", response.json()["detail"])

    def test_ambiguous_symbol_prompts_for_the_exchange(self):
        self.candidate["content"] = {"parts": [{"text": "AMBIGUOUS_TICKER"}]}
        response = self.client.get("/api/v1/news?ticker=ABC")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ambiguous")

    def test_brief_does_not_display_a_story_without_its_own_citation(self):
        uncited = "2026-12-03 — A separate project was announced."
        self.candidate["content"]["parts"][1]["text"] += "\n" + uncited
        response = self.client.get("/api/v1/news?ticker=NVDA")
        self.assertEqual(response.json()["status"], "ready")
        self.assertIn(self.first_sentence, response.text)
        self.assertNotIn(uncited, response.text)

    def test_provider_rate_limit_reaches_the_client(self):
        self.gemini_status = 429
        response = self.client.get("/api/v1/news?ticker=NVDA")
        self.assertEqual(response.status_code, 429)
        self.assertIn("rate limiting", response.json()["detail"])

    def test_empty_first_search_retries_with_a_focused_stock_news_query(self):
        self.candidate_queue.append({"content": {"parts": [{"text": "NO_RECENT_COVERAGE"}]}})
        response = self.client.get("/api/v1/news?ticker=NASDAQ%3ANVDA")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ready")
        prompt = self.request_body["contents"][0]["parts"][0]["text"]
        self.assertIn("NVDA stock news", prompt)

    def test_search_requests_and_accepts_a_timestamp_on_the_current_utc_date(self):
        story = "2026-12-06T10:30:00Z — The issuer announced a new project."
        self.candidate["content"]["parts"][1]["text"] = story
        self.candidate["groundingMetadata"]["groundingSupports"][0]["segment"]["endIndex"] = len(story.encode())
        response = self.client.get("/api/v1/news?ticker=NASDAQ%3ANVDA")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ready")
        prompt = self.request_body["contents"][0]["parts"][0]["text"]
        self.assertIn("2026-12-06T12:00:00Z", prompt)
        self.assertIn("before:2026-12-07", prompt)
        self.assertIn("YYYY-MM-DDTHH:MM:SSZ", prompt)

    def test_empty_weekly_search_uses_the_same_provider_for_every_symbol(self):
        self.candidate = {"content": {"parts": [{"text": "NO_RECENT_COVERAGE"}]}}
        for ticker in ("AAPL", "MSFT", "NASDAQ:NVDA", "NYSE:KO", "LON:AZN", "7203.T"):
            with self.subTest(ticker=ticker):
                self.requested_hosts.clear()
                response = self.client.get("/api/v1/news", params={"ticker": ticker})
                self.assertEqual(response.status_code, 200)
                result = response.json()
                self.assertEqual(result["news_source"], "gemini_search")
                self.assertEqual(result["status"], "empty")
                self.assertEqual(result["ticker"], ticker)
                self.assertEqual(result["cutoff_at"], "2026-11-29T12:00:00Z")
                self.assertEqual(self.requested_hosts, ["generativelanguage.googleapis.com"] * 2)

    def test_exchange_local_publication_timestamp_uses_the_utc_window(self):
        for timestamp, expected in (("2026-12-06T19:15:00+09:00", "ready"), ("2026-12-06T07:15:00-05:00", "empty")):
            with self.subTest(timestamp=timestamp):
                story = f"{timestamp} — The issuer announced a new project."
                self.candidate["content"]["parts"][1]["text"] = story
                self.candidate["groundingMetadata"]["groundingSupports"][0]["segment"]["endIndex"] = len(story.encode())
                response = self.client.get("/api/v1/news?ticker=7203.T")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["status"], expected)

    def test_unusable_suggestions_or_out_of_bounds_spans_yield_an_empty_brief(self):
        metadata = self.candidate["groundingMetadata"]
        metadata.pop("searchEntryPoint")
        response = self.client.get("/api/v1/news?ticker=NVDA")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "empty")
        metadata["searchEntryPoint"] = {"renderedContent": self.suggestions}
        metadata["groundingSupports"][0]["segment"]["endIndex"] = 9999
        response = self.client.get("/api/v1/news?ticker=NVDA")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "empty")

    def test_out_of_window_or_undated_story_blocks_the_entire_grounded_answer(self):
        part = self.candidate["content"]["parts"][1]
        for rejected in (
            "2026-11-28 — An older story.",
            "2026-11-29 — The cutoff crosses this date.",
            "2026-12-06T12:00:00Z — A future or end-boundary timestamp.",
            "A story with no publication date.",
        ):
            with self.subTest(story=rejected):
                part["text"] = f"{self.first_sentence}\n\n{rejected}"
                response = self.client.get("/api/v1/news?ticker=BRK.B")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["status"], "empty")
                self.assertNotIn(self.first_sentence, response.text)

    def test_explicit_broader_search_can_show_older_grounded_news_without_a_cutoff(self):
        self.first_sentence = "An earlier investment announcement affected the project schedule."
        self.candidate["content"]["parts"][1]["text"] = self.first_sentence
        self.candidate["groundingMetadata"]["groundingSupports"][0]["segment"]["endIndex"] = len(self.first_sentence)
        response = self.client.get("/api/v1/news?ticker=BRK.B&include_older=true")
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["status"], "ready")
        self.assertIsNone(result["cutoff_at"])
        self.assertEqual(self.request_body["tools"], [{"googleSearch": {}}])
        self.assertEqual(result["paragraphs"][0][0]["text"], self.first_sentence)

    def test_both_search_modes_cap_the_grounded_brief_at_three_stories(self):
        part = self.candidate["content"]["parts"][1]
        stories = [
            self.first_sentence,
            "2026-12-03 — The company announced a new contract.",
            "2026-12-04 — The company raised its guidance.",
            "2026-12-05 — The company received a permit.",
        ]
        offset = 0
        supports = []
        for story in stories:
            end = offset + len(story.encode("utf-8"))
            supports.append({"segment": {"partIndex": 1, "startIndex": offset, "endIndex": end},
                             "groundingChunkIndices": [0]})
            offset = end + len("\n\n")
        self.candidate["groundingMetadata"]["groundingSupports"] = supports
        for include_older in (False, True):
            with self.subTest(include_older=include_older):
                part["text"] = "\n\n".join(stories)
                params = {"ticker": "BRK.B", "limit": 10, "include_older": str(include_older).lower()}
                response = self.client.get("/api/v1/news", params=params)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["status"], "empty")
                self.assertNotIn(stories[-1], response.text)

                part["text"] = "\n\n".join(stories[:3])
                response = self.client.get("/api/v1/news", params=params)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["status"], "ready")
                self.assertEqual(
                    ["".join(segment["text"] for segment in paragraph) for paragraph in response.json()["paragraphs"]],
                    stories[:3],
                )
