"""Interpret a dashboard ticker consistently across data providers."""

import re
from dataclasses import dataclass

_SYMBOL = re.compile(r"[A-Z0-9.^=_-]*[A-Z0-9][A-Z0-9.^=_-]*")
_ALIASES = {
    "XNAS": "NASDAQ", "NASDAQ STOCK EXCHANGE": "NASDAQ", "NASDAQ GLOBAL SELECT": "NASDAQ",
    "XNYS": "NYSE", "NEW YORK STOCK EXCHANGE": "NYSE", "XASE": "AMEX", "XARC": "NYSEARCA",
    "XLON": "LSE", "LONDON STOCK EXCHANGE": "LSE", "XTSE": "TSX", "TORONTO STOCK EXCHANGE": "TSX",
    "XTSX": "TSXV", "TSX VENTURE EXCHANGE": "TSXV", "XETR": "XETRA",
    "XBOM": "BSE", "XSHG": "SSE", "XSHE": "SZSE", "XASX": "ASX",
}


@dataclass(frozen=True)
class Venue:
    country: str
    alpha_suffix: str = ""
    marketaux_suffix: str = ""


_VENUES = {
    "NASDAQ": Venue("us"),
    "NYSE": Venue("us"),
    "AMEX": Venue("us"),
    "NYSEARCA": Venue("us"),
    "LSE": Venue("gb", ".LON", ".L"),
    "TSX": Venue("ca", ".TRT", ".TO"),
    "TSXV": Venue("ca", ".TRV", ".V"),
    "XETRA": Venue("de", ".DEX", ".DE"),
    "BSE": Venue("in", ".BSE", ".BO"),
    "SSE": Venue("cn", ".SHH", ".SS"),
    "SZSE": Venue("cn", ".SHZ", ".SZ"),
}


def normalize_exchange(value: str) -> str:
    normalized = value.strip().upper()
    return _ALIASES.get(normalized, normalized)


@dataclass(frozen=True)
class Ticker:
    label: str
    symbol: str
    exchange: str | None

    @classmethod
    def parse(cls, value: str) -> "Ticker":
        label = value.strip().upper()
        prefix, separator, symbol = label.partition(":")
        exchange = normalize_exchange(prefix) if separator else None
        if not separator:
            symbol = prefix
        if (len(label) > 32 or not _SYMBOL.fullmatch(symbol)
                or (separator and not re.fullmatch(r"[A-Z0-9_-]+", prefix))):
            raise ValueError("Enter a valid ticker, such as NVDA or NASDAQ:NVDA.")
        if exchange:
            suffix_exchanges = [
                name for name, venue in _VENUES.items()
                if any(symbol.endswith(suffix) for suffix in (venue.alpha_suffix, venue.marketaux_suffix) if suffix)
            ]
            if suffix_exchanges and exchange not in suffix_exchanges:
                raise ValueError("The exchange prefix and symbol suffix refer to different listings.")
        return cls(label, symbol, exchange)

    @property
    def venue(self) -> Venue | None:
        return _VENUES.get(self.exchange) if self.exchange else None

    def alpha_symbol(self) -> str:
        venue = self.venue
        if venue:
            return self._with_suffix(venue, venue.alpha_suffix)
        if self.exchange:
            raise ValueError("Use the Alpha Vantage symbol for this exchange, such as TSCO.LON.")
        for exchange in _VENUES.values():
            if exchange.marketaux_suffix and self.symbol.endswith(exchange.marketaux_suffix):
                return self._with_suffix(exchange, exchange.alpha_suffix)
        return self.symbol

    def marketaux_symbol(self) -> str:
        venue = self.venue
        if venue:
            return self._with_suffix(venue, venue.marketaux_suffix)
        if not self.exchange:
            for exchange in _VENUES.values():
                if exchange.alpha_suffix and self.symbol.endswith(exchange.alpha_suffix):
                    return self._with_suffix(exchange, exchange.marketaux_suffix)
        return self.symbol

    def _with_suffix(self, venue: Venue, suffix: str) -> str:
        symbol = self.symbol
        for native_suffix in (venue.alpha_suffix, venue.marketaux_suffix):
            if native_suffix and symbol.endswith(native_suffix):
                symbol = symbol.removesuffix(native_suffix)
                break
        return symbol + suffix
