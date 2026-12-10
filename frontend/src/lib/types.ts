export type PriceRange = "1W" | "1M" | "100D";

export interface PricePoint {
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface PricesResponse {
  ticker: string;
  range: PriceRange;
  points: PricePoint[];
}

export interface NewsArticle {
  title: string;
  url: string;
  source?: string | null;
  published_at?: string | null;
  summary?: string | null;
  relevance_score: number;
  relevance_reason?: string | null;
}

interface HeadlineNewsResponse {
  ticker: string;
  summary: string;
  articles: NewsArticle[];
  news_source?: "gdelt" | "alpha_vantage";
}

export interface PublisherArticle {
  title: string;
  url: string;
  source: string;
  published_at: string;
  summary: string | null;
}

interface PublisherBrief {
  ticker: string;
  news_source: "publisher";
  status: "ready" | "empty" | "unsupported";
  cutoff_at: string;
  as_of: string;
  summary: string;
  articles: PublisherArticle[];
}

interface MarketauxBrief {
  ticker: string;
  range: PriceRange;
  news_source: "marketaux";
  status: "ready" | "empty" | "not_configured";
  cutoff_at: string;
  as_of: string;
  articles: PublisherArticle[];
}

export interface PeriodExplanation {
  status: "ready" | "unavailable" | "rate_limited";
  start_date: string;
  end_date: string;
  change_pct: number;
  largest_moves: { date: string; change_pct: number }[];
  recap: string | null;
  news: { context: string; source: PublisherArticle }[];
}

interface SearchSource {
  number: number;
  title: string;
  url: string;
}

interface SearchText {
  text: string;
  sources: SearchSource[];
}

export interface SearchBrief {
  ticker: string;
  news_source: "gemini_search";
  status: "ready" | "empty" | "ambiguous";
  cutoff_at: string | null;
  as_of: string;
  paragraphs: SearchText[][];
  search_suggestions_html: string | null;
}

export type NewsResponse = HeadlineNewsResponse | PublisherBrief | SearchBrief | MarketauxBrief;
