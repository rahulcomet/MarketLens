# MarketLens

Lightweight stock market dashboard with a FastAPI backend and a Next.js frontend.

## Dashboard Preview

![MarketLens dashboard](docs/dashboard.png)

## Live Demo

- [Live Demo](https://mlens.vercel.app)
- Note: The backend is on Render's free tier and will sleep after 15 minutes of inactivity. First request can take ~1 minute to wake up.

## Architecture

- `backend/`: FastAPI service with versioned REST routes under `/api/v1`. Alpha Vantage supplies daily prices, Marketaux supplies ranked news, and Gemini explains a selected price period on request.
- `frontend/`: Next.js dashboard with a Chart.js price chart, dated article cards, and a Recent news link that opens ticker-specific coverage.

## Setup

### Backend

1. `cd backend`
2. `python -m venv ..\.venv`
3. `..\.venv\Scripts\python.exe -m pip install -r requirements.txt`
4. Copy `.env.example` to `.env` and add the keys for the features you want to use. The Recent news link needs no keys.
5. `..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload`

### Frontend

1. `cd frontend`
2. `npm install`
3. `npm run dev`

Open `http://localhost:3000` to view the dashboard.
The frontend expects the API at `http://localhost:8000/api/v1`.

## Environment Variables

- `ALPHAVANTAGE_API_KEY`: Alpha Vantage market data.
- `MARKETAUX_API_TOKEN`: Marketaux token for in-app news cards.
- `GEMINI_API_KEY`: Optional Gemini API key for **Explain this period**.
- `GEMINI_EXPLAIN_MODEL`: Optional explanation model override. Defaults to `gemini-3.5-flash-lite`.
- `NEWS_PROVIDER`: Defaults to `marketaux`. Existing trial modes can be selected explicitly with `gemini_search`, `publisher`, `gdelt`, or `alpha_vantage`. The Alpha Vantage news endpoint requires premium access.
- `GEMINI_MODEL`: Optional model override for the older news experiments.
- GDELT searches a starter set of company names (including MSFT, AAPL, and NVDA) and uses the ticker string for others. The news API accepts an optional `company` parameter to supply a more precise name.
- `NEXT_PUBLIC_API_BASE`: Frontend API base URL (e.g., `https://<render-url>/api/v1`).

## Deployment

Use the existing Render web service and Vercel project. Both can remain on their free plans.

| Project | Setting | Value |
| --- | --- | --- |
| Render | Root directory | `backend` |
| Render | Build command | `pip install -r requirements.txt` |
| Render | Start command | `uvicorn app.main:app --host 0.0.0.0 --port $PORT` |
| Render | News settings | `NEWS_PROVIDER=marketaux` and `MARKETAUX_API_TOKEN` from your Marketaux account |
| Render | Price and recap settings | `ALPHAVANTAGE_API_KEY` and, for Explain this period, `GEMINI_API_KEY` |
| Vercel | Root directory | `frontend` |
| Vercel | Node.js version | 24.x |
| Vercel | Production environment variable | `NEXT_PUBLIC_API_BASE=https://marketlens-fm9y.onrender.com/api/v1` |

Save provider keys in Render. Vercel only needs the public API address. Keep Render on the same published release commit as the Next.js project.

Verify Render's `/api/v1/health` first. If the service has spun down, allow it time to wake. After both builds finish, open the Vercel dashboard and use one supported ticker to check the chart, up to three dated news cards, and the on-demand explanation. When Marketaux is unavailable, the news panel offers **Recent news**. An unavailable Gemini recap leaves the chart statistics visible.

## API Endpoints

- `GET /api/v1/health`: health check.
- `GET /api/v1/prices?ticker=MSFT&range=1M`: price series.
- `GET /api/v1/news?ticker=MSFT&range=1M`: ranked, dated articles for the selected range.
- `POST /api/v1/explain`: takes the ticker, range, and currently displayed daily closes. Returns price statistics and an optional explanation with links to the news it used.

## Market news

Marketaux sorts by ticker match. MarketLens validates article dates against the same UTC start date as the chart, removes duplicate stories, and displays up to three original headlines and descriptions. Successful responses are cached in each backend process for 10 minutes. Beneath the headlines, **More coverage** opens a seven-day Google News search in a new tab. When the feed is empty or unavailable, the same link appears as **Recent news**.

Click **Explain this period** after loading the chart. It uses the chart's closing prices and any cached articles dated between the first and last displayed close dates in UTC. Successful explanations are reused for 10 minutes when the inputs match. If Gemini is unavailable, the dashboard still shows the period's price change and largest daily moves.

Use an exchange-qualified ticker such as `NASDAQ:NVDA` or `TSX:SHOP` in both the chart and news panel. For qualified news, MarketLens requires exchange metadata or a provider symbol suffix that identifies the listing.

### Experimental Google Search brief

`gemini_search` uses a rolling seven-day Google Search window. It asks for up to three distinct developments relevant to the company or stock, including major investments, planned projects, contracts, earnings, and regulation. The brief displays citations and the accompanying Google Search Suggestions. MarketLens checks the publication dates reported by Gemini against the window and withholds an answer containing a missing or out-of-window date. Publisher confirmation of those dates still depends on the linked reporting. If the brief is empty, **Include older coverage** runs a separate search without the cutoff. For ambiguous symbols, use an exchange-qualified ticker such as `NASDAQ:NVDA`.

Set `GEMINI_MODEL=gemini-3.5-flash-lite` to evaluate the newer model with a project that has paid Search grounding access. See [Google's model and pricing reference](https://aistudio.google.com/docs/models/gemini-3.5-flash-lite).

### Publisher brief

The optional `publisher` mode checks the rolling 168-hour UTC window before sending eligible headlines and publisher excerpts to Gemini. Microsoft and NVIDIA provide original publication timestamps in their RSS feeds. Apple provides date-only UTC publication metadata on Newsroom articles. The brief checks the first ten Apple feed entries and includes a date-only article only if its entire UTC day falls within the window.

Each item links to the publisher and shows its publication date. If Gemini is unavailable, the brief displays the eligible headlines. A publisher outage returns a news error, while a successful check can return an empty brief. The price chart uses its own endpoint.

From `backend`, run `..\.venv\Scripts\python.exe -m unittest discover -s tests -v` to test the search window, citations, publisher dates, and fallback behavior.

## Notes

- News provider failures return an upstream error. If Gemini fails, the API still returns the source headlines.
- Supported price ranges: `1W`, `1M`, `100D`.
