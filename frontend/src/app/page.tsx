"use client";

import { useMemo, useState } from "react";
import { Line } from "react-chartjs-2";
import {
  Chart as ChartJS,
  CategoryScale,
  LinearScale,
  PointElement,
  LineElement,
  Tooltip,
  Filler,
} from "chart.js";

import { fetchNews, fetchPeriodExplanation, fetchPrices } from "../lib/api";
import type {
  NewsArticle, NewsResponse, PeriodExplanation, PriceRange, PricesResponse, PublisherArticle,
} from "../lib/types";
import { SearchCoverage } from "./search-coverage";

ChartJS.register(CategoryScale, LinearScale, PointElement, LineElement, Tooltip, Filler);

const ranges: PriceRange[] = ["1W", "1M", "100D"];
const rangeLabels: Record<PriceRange, string> = { "1W": "1 week", "1M": "1 month", "100D": "100 days" };
// Throttle requests to avoid tripping API rate limits.
const requestCooldownMs = 1000;
const utcDate = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeZone: "UTC" });
const utcTimestamp = new Intl.DateTimeFormat(undefined, {
  year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  second: "2-digit", timeZone: "UTC", timeZoneName: "short",
});

const heroCopy = {
  headline: "Markets, without the noise.",
  subhead: "A clean, signal-first view of price action and the most relevant coverage for your ticker.",
};

export default function Home() {
  const [ticker, setTicker] = useState("");
  const [range, setRange] = useState<PriceRange>("1M");
  const [priceData, setPriceData] = useState<PricesResponse | null>(null);
  const [newsResult, setNewsResult] = useState<{
    selection: string; data?: NewsResponse; error?: string;
  } | null>(null);
  const [periodResult, setPeriodResult] = useState<{
    prices: PricesResponse; data?: PeriodExplanation; error?: string;
  } | null>(null);
  const [priceLoading, setPriceLoading] = useState(false);
  const [newsLoading, setNewsLoading] = useState(false);
  const [priceFailure, setPriceFailure] = useState<{ selection: string; message: string } | null>(null);
  const [periodLoading, setPeriodLoading] = useState(false);
  const [lastPriceRequest, setLastPriceRequest] = useState(0);
  const [lastNewsRequest, setLastNewsRequest] = useState(0);

  const symbol = ticker.trim().toUpperCase();
  const isTickerValid = symbol.length > 0;
  const selection = JSON.stringify([symbol, range]);
  const priceError = priceFailure?.selection === selection ? priceFailure.message : null;
  const activeNews = newsResult?.selection === selection ? newsResult : null;
  const newsData = activeNews?.data;
  const newsError = activeNews?.error;
  const publisherBrief = newsData?.news_source === "publisher" ? newsData : null;
  const marketauxBrief = newsData?.news_source === "marketaux" ? newsData : null;
  const datedBrief = marketauxBrief ?? publisherBrief;
  const selectedPrices = priceData?.ticker === symbol && priceData.range === range ? priceData : null;
  const activePeriod = periodResult?.prices === selectedPrices ? periodResult : null;
  const hasNewsCoverage = newsData?.news_source === "gemini_search"
    ? newsData.status === "ready"
    : Boolean(newsData?.articles.length);
  const newsSearch = new URLSearchParams({ q: `${symbol.replace(":", " ")} stock when:7d` });

  const chartData = useMemo(() => {
    if (!selectedPrices) return null;
    const labels = selectedPrices.points.map((point) => point.date);
    const values = selectedPrices.points.map((point) => point.close);
    return {
      labels,
      datasets: [
        {
          label: `${selectedPrices.ticker} Close`,
          data: values,
          fill: true,
          borderColor: "#0d7265",
          backgroundColor: "rgba(13, 114, 101, 0.15)",
          tension: 0.3,
          pointRadius: 0,
        },
      ],
    };
  }, [selectedPrices]);

  const stats = useMemo(() => {
    if (!selectedPrices || selectedPrices.points.length === 0) return null;
    const points = selectedPrices.points;
    const latest = points[points.length - 1];
    const previous = points.length > 1 ? points[points.length - 2] : null;
    const change = previous ? latest.close - previous.close : null;
    const changePct = previous ? ((latest.close - previous.close) / previous.close) * 100 : null;
    let rangeHigh = points[0].high;
    let rangeLow = points[0].low;
    for (const point of points) {
      rangeHigh = Math.max(rangeHigh, point.high);
      rangeLow = Math.min(rangeLow, point.low);
    }
    return {
      latestClose: latest.close,
      change,
      changePct,
      rangeHigh,
      rangeLow,
    };
  }, [selectedPrices]);

  async function handlePrices(event: React.FormEvent) {
    event.preventDefault();
    const trimmed = ticker.trim();
    if (!trimmed) {
      setPriceFailure({ selection, message: "Enter a ticker symbol first." });
      return;
    }
    const now = Date.now();
    if (now - lastPriceRequest < requestCooldownMs) {
      setPriceFailure({ selection, message: "Please wait 1s before requesting prices again." });
      return;
    }
    setLastPriceRequest(now);
    setPriceLoading(true);
    setPriceFailure(null);
    try {
      const prices = await fetchPrices(trimmed, range);
      setPriceData(prices);
    } catch (err) {
      // Avoid Promise.all here: parallel price/news calls can trigger API failures.
      setPriceFailure({ selection, message: err instanceof Error ? err.message : "Could not load prices." });
    } finally {
      setPriceLoading(false);
    }
  }

  async function handleNews(includeOlder = false) {
    if (!isTickerValid) return;
    const now = Date.now();
    if (!includeOlder && now - lastNewsRequest < requestCooldownMs) {
      setNewsResult({ selection, error: "Please wait 1s before requesting news again." });
      return;
    }
    setLastNewsRequest(now);
    setNewsLoading(true);
    setNewsResult(null);
    try {
      const news = await fetchNews(symbol, range, includeOlder);
      setNewsResult({ selection, data: news });
    } catch (err) {
      setNewsResult({ selection, error: err instanceof Error ? err.message : "Could not load news." });
    } finally {
      setNewsLoading(false);
    }
  }

  async function handleExplain() {
    if (!selectedPrices || periodLoading) return;
    setPeriodLoading(true);
    setPeriodResult(null);
    try {
      const data = await fetchPeriodExplanation(selectedPrices);
      setPeriodResult({ prices: selectedPrices, data });
    } catch (err) {
      setPeriodResult({
        prices: selectedPrices, error: err instanceof Error ? err.message : "Could not explain this period.",
      });
    } finally {
      setPeriodLoading(false);
    }
  }

  return (
    <div className="app">
      <header className="hero">
        <div className="hero-copy">
          <p className="eyebrow">MarketLens</p>
          <h1>{heroCopy.headline}</h1>
          <p className="subhead">{heroCopy.subhead}</p>
        </div>
        <form className="ticker-form" onSubmit={handlePrices}>
          <label className="field">
            <span>Ticker</span>
            <input
              value={ticker}
              onChange={(event) => setTicker(event.target.value.toUpperCase())}
              placeholder="e.g., AAPL"
            />
          </label>
          <div className="range-group">
            {ranges.map((item) => (
              <button
                type="button"
                key={item}
                className={item === range ? "range active" : "range"}
                onClick={() => setRange(item)}
              >
                {item}
              </button>
            ))}
          </div>
          <button type="submit" className="primary" disabled={priceLoading || !isTickerValid}>
            {priceLoading ? "Loading prices." : "Analyze prices"}
          </button>
          <button
            type="button"
            className="primary"
            onClick={() => handleNews()}
            disabled={newsLoading || !isTickerValid}
          >
            {newsLoading ? "Loading news." : "Fetch news"}
          </button>
        </form>
      </header>

      {priceError ? <div className="error" role="alert">{priceError}</div> : null}

      <section className="grid">
        <div className="card chart-card">
          <div className="card-header">
            <div>
              <p className="label">Price trend</p>
              {selectedPrices ? <h2>{`${selectedPrices.ticker} - ${selectedPrices.range}`}</h2> : null}
            </div>
            <span className="pill">Daily close</span>
          </div>
          <div className="chart-wrapper">
            {chartData ? (
              <Line
                data={chartData}
                options={{
                  responsive: true,
                  maintainAspectRatio: false,
                  plugins: { legend: { display: false } },
                  scales: {
                    x: { ticks: { maxTicksLimit: 6 } },
                    y: {
                      ticks: {
                        callback: (value) => (value == null ? "" : `$${value}`),
                      },
                    },
                  },
                }}
              />
            ) : (
              <div className="empty chart-skeleton" aria-hidden="true">
                <div className="skeleton-line long" />
                <div className="skeleton-line medium" />
                <div className="skeleton-line short" />
                <div className="skeleton-area" />
              </div>
            )}
          </div>
          {stats ? (
            <div className="stats-strip">
              <div className="stat">
                <p className="stat-label">Last close</p>
                <p className="stat-value">${stats.latestClose.toFixed(2)}</p>
              </div>
              <div className="stat">
                <p className="stat-label">Day change</p>
                <p
                  className={`stat-value ${
                    stats.change !== null && stats.change >= 0
                      ? "positive"
                      : stats.change !== null
                      ? "negative"
                      : ""
                  }`}
                >
                  {stats.change !== null
                    ? `${stats.change >= 0 ? "+" : ""}${stats.change.toFixed(2)}`
                    : "--"}
                </p>
                <p
                  className={`stat-subtle ${
                    stats.changePct !== null && stats.changePct >= 0
                      ? "positive"
                      : stats.changePct !== null
                      ? "negative"
                      : ""
                  }`}
                >
                  {stats.changePct !== null
                    ? `${stats.changePct >= 0 ? "+" : ""}${stats.changePct.toFixed(2)}%`
                    : "--"}
                </p>
              </div>
              <div className="stat">
                <p className="stat-label">Range high</p>
                <p className="stat-value">${stats.rangeHigh.toFixed(2)}</p>
              </div>
              <div className="stat">
                <p className="stat-label">Range low</p>
                <p className="stat-value">${stats.rangeLow.toFixed(2)}</p>
              </div>
            </div>
          ) : null}
          {selectedPrices && selectedPrices.points.length >= 2 ? (
            <div className="period-panel">
              <button type="button" className="primary" disabled={periodLoading || priceLoading || newsLoading}
                onClick={handleExplain}>
                {periodLoading ? "Explaining…" : activePeriod?.error || activePeriod?.data?.status === "unavailable"
                  ? "Retry explanation" : "Explain this period"}
              </button>
              {activePeriod?.error ? <p className="error" role="alert">{activePeriod.error}</p> : null}
              {activePeriod?.data ? <PeriodDetails period={activePeriod.data} /> : null}
            </div>
          ) : null}
        </div>

        <div className="card news-card">
          <div className="card-header">
            <div>
              <p className="label">Market news</p>
              {newsData ? <h2>{newsData.ticker}</h2> : null}
            </div>
            <span className="pill">{newsData?.news_source === "gemini_search" ? "Google Search" :
              publisherBrief ? "Past 7 days" : rangeLabels[marketauxBrief?.range ?? range]}</span>
          </div>
          {newsData?.news_source === "gemini_search" ? (
            <div className="news-list">
              {newsData.cutoff_at ? (
                <p className="meta">
                  Search window <time dateTime={newsData.cutoff_at}>{utcTimestamp.format(new Date(newsData.cutoff_at))}</time>
                  {" to "}<time dateTime={newsData.as_of}>{utcTimestamp.format(new Date(newsData.as_of))}</time>
                </p>
              ) : <p className="meta">Broader search may include older reporting.</p>}
              <SearchCoverage key={`${newsData.ticker}-${newsData.as_of}`} brief={newsData}
                onWiden={() => handleNews(true)} />
            </div>
          ) : newsData ? (
            <div className="news-list">
              {datedBrief && datedBrief.status !== "unsupported" && datedBrief.status !== "not_configured" ? (
                <p className="meta">
                  Published from <time dateTime={datedBrief.cutoff_at}>{utcTimestamp.format(new Date(datedBrief.cutoff_at))}</time>
                  {" through "}<time dateTime={datedBrief.as_of}>{utcTimestamp.format(new Date(datedBrief.as_of))}</time>
                </p>
              ) : null}
              {marketauxBrief?.status === "not_configured" ? (
                <p>In-app headlines are unavailable.</p>
              ) : null}
              {marketauxBrief?.status === "empty" ? <p>No matching headlines in this period.</p> : null}
              {"summary" in newsData && newsData.summary ? <p className="summary">{newsData.summary}</p> : null}
              {newsData.news_source === "gdelt" ? (
                <p className="meta">
                  News index: <a href="https://www.gdeltproject.org/" target="_blank" rel="noreferrer">GDELT Project</a>
                </p>
              ) : null}
              {newsData.articles.map((article) => (
                <NewsItem key={article.url} article={article} />
              ))}
            </div>
          ) : newsError ? (
            <div className="error" role="alert">{newsError}</div>
          ) : <p className="empty">{newsLoading ? "Loading headlines…" : "Select a ticker and fetch news."}</p>}
          {activeNews ? (
            <p className="news-coverage">
              <a href={`https://news.google.com/search?${newsSearch}`} target="_blank" rel="noreferrer">
                {hasNewsCoverage ? "More coverage" : "Recent news"}
              </a>
            </p>
          ) : null}
        </div>
      </section>
    </div>
  );
}

function PeriodDetails({ period }: { period: PeriodExplanation }) {
  const percent = new Intl.NumberFormat(undefined, { signDisplay: "exceptZero", maximumFractionDigits: 2 });
  return (
    <div className="period-details" aria-live="polite">
      <p className="meta">
        {utcDate.format(new Date(period.start_date))} to {utcDate.format(new Date(period.end_date))}
        {" · "}{percent.format(period.change_pct)}% close to close
      </p>
      <p className="meta">
        Largest daily moves:{" "}
        {period.largest_moves.map((move) =>
          `${utcDate.format(new Date(move.date))} (${percent.format(move.change_pct)}%)`
        ).join(" · ")}
      </p>
      {period.recap ? <p>{period.recap}</p> : (
        <p>{period.status === "rate_limited" ? "The explanation quota has been reached." :
          "Gemini couldn’t generate a recap. The price breakdown above is still available."}</p>
      )}
      {period.news.length > 0 ? (
        <>
          <p className="label">News during the period</p>
          <ul>
            {period.news.map(({ context, source }) => (
              <li key={source.url}>
                <p>{context}</p>
                <a href={source.url} target="_blank" rel="noreferrer">{source.source}</a>
                {" · "}<time dateTime={source.published_at}>{utcDate.format(new Date(source.published_at))}</time>
              </li>
            ))}
          </ul>
          <p className="meta">Timing alone does not establish what caused a price move.</p>
        </>
      ) : null}
    </div>
  );
}

function NewsItem({ article }: { article: NewsArticle | PublisherArticle }) {
  return (
    <article className="news-item">
      <div>
        <h3>{article.title}</h3>
        <p className="meta">
          {article.source || "Source"}
          {"relevance_score" in article ? (
            <> · Score {article.relevance_score.toFixed(2)}</>
          ) : (
            <> · <time dateTime={article.published_at}>{utcDate.format(new Date(article.published_at))}</time></>
          )}
        </p>
        {article.summary ? <p className="snippet">{article.summary}</p> : null}
      </div>
      <a href={article.url} target="_blank" rel="noreferrer" aria-label={`Read ${article.title}`}>
        Read
      </a>
    </article>
  );
}
