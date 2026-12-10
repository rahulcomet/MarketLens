"""Safe API errors derived from provider responses."""

from datetime import timezone
from email.utils import format_datetime, parsedate_to_datetime

import httpx


class ProviderError(Exception):
    def __init__(self, status_code: int, message: str, retry_after: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


def retry_after_header(response: httpx.Response) -> str | None:
    value = response.headers.get("Retry-After", "").strip()
    if value.isascii() and value.isdecimal() and len(value) <= 10:
        return value
    try:
        timestamp = parsedate_to_datetime(value)
        if timestamp.tzinfo is not None:
            return format_datetime(timestamp.astimezone(timezone.utc), usegmt=True)
    except (TypeError, ValueError, OverflowError):
        pass
    return None
