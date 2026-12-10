import type { NewsResponse, PeriodExplanation, PriceRange, PricesResponse } from "./types";

// Relative base for the backend API.
const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";

function retryMessage(header: string | null): string {
  if (!header) return "";
  const seconds = /^\d+$/.test(header) ? Number(header) : Math.ceil((Date.parse(header) - Date.now()) / 1000);
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  const [amount, unit] = seconds >= 3600 ? [Math.ceil(seconds / 3600), "hour"] :
    seconds >= 60 ? [Math.ceil(seconds / 60), "minute"] : [seconds, "second"];
  return ` Try again in about ${amount} ${unit}${amount === 1 ? "" : "s"}.`;
}

async function readErrorMessage(response: Response, fallback: string): Promise<string> {
  const retry = response.status === 429 ? retryMessage(response.headers.get("Retry-After")) : "";
  const message = response.status === 429 ? "The request limit has been reached." + (retry || " Try again later.") :
    response.status === 422 ? "Check the ticker and selected period, then try again." : fallback;
  try {
    const data: unknown = await response.json();
    if (data && typeof data === "object" && "detail" in data && typeof data.detail === "string" && data.detail.trim()) {
      return data.detail + retry;
    }
  } catch {
    // The hosting provider can return an HTML error page before the API starts.
  }
  return message;
}

async function requestJson<T>(path: string, fallback: string, options?: RequestInit): Promise<T> {
  const signal = AbortSignal.timeout(90_000);
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...options, signal });
  } catch {
    throw new Error(signal.aborted ? "MarketLens took too long to respond. Try again shortly." :
      "Couldn’t reach MarketLens. Try again shortly.");
  }
  if (!response.ok) {
    throw new Error(await readErrorMessage(response, fallback));
  }
  try {
    return await response.json();
  } catch {
    throw new Error(fallback);
  }
}

export async function fetchPrices(ticker: string, range: PriceRange): Promise<PricesResponse> {
  const query = new URLSearchParams({ ticker, range });
  return requestJson(`/prices?${query}`, "Prices are temporarily unavailable.");
}

export async function fetchNews(ticker: string, range: PriceRange, includeOlder = false): Promise<NewsResponse> {
  const query = new URLSearchParams({ ticker, range });
  if (includeOlder) query.set("include_older", "true");
  return requestJson(`/news?${query}`, "News is temporarily unavailable.", { cache: "no-store" });
}

export async function fetchPeriodExplanation(prices: PricesResponse): Promise<PeriodExplanation> {
  const { ticker, range, points } = prices;
  return requestJson("/explain", "Could not explain this period.", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ticker, range, closes: points.map(({ date, close }) => ({ date, close })) }),
  });
}

