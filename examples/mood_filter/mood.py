"""Read the daily crowd mood index of one asset from AssetFeed.

API reference: https://assetfeed.com/market-data/api?utm_source=github&utm_medium=pr&utm_campaign=integrations&utm_content=aiomql

The index goes from 0 (very bearish) to 100 (very bullish). A null value is a
day with too few posts to tell, not a zero.
"""
import asyncio
import json
import os
import time
from datetime import date, datetime, timezone
from logging import getLogger
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

logger = getLogger(__name__)

URL = "https://api.assetfeed.com/api/v2/get_chart_data"
REFRESH_SECONDS = 12 * 60 * 60  # the index is daily
RETRY_SECONDS = 60 * 60
DAYS = 7
# the windows the API accepts; what a key may ask for depends on the key
DAY_CHOICES = (3, 7, 14, 30, 90, 180, 365)

# shared by all strategy instances: (asset_class, identifier, days) -> (expires_at, series)
_cache: dict[tuple[str, str, int], tuple[float, list]] = {}


def explain(error: Exception) -> str:
    """What happened, and what to do, for a failed request."""
    if not isinstance(error, HTTPError):
        return str(error)
    try:
        code = json.load(error)["error"]["code"]
    except Exception:
        code = None
    if error.code == 401:
        return "AssetFeed rejected the API key. Check ASSETFEED_API_KEY."
    if code == "tier_restricted":
        return "AssetFeed: this key does not include that many days, use 7 or fewer (the days parameter)."
    if code in ("credits_exhausted", "insufficient_credits", "member_limit_reached"):
        return "AssetFeed: this key has no requests left for now."
    if error.code == 429:
        return "AssetFeed: too many requests for now. Try again later."
    return f"AssetFeed request failed (HTTP {error.code})."


def fetch_series(asset_class: str, identifier: str, days: int = DAYS) -> list[dict]:
    """Return the last days of the index as [{"date": ..., "value": ...}, ...]."""
    query = urlencode({"class": asset_class, "identifier": identifier, "kind": "index", "days": days})
    request = Request(f"{URL}?{query}", headers={
        "Authorization": f"Bearer {os.environ['ASSETFEED_API_KEY']}",
        "Accept": "application/json",
        "User-Agent": "aiomql-mood-filter",
    })
    with urlopen(request, timeout=15) as response:
        return json.load(response)["data"]["series"]


def latest_value(series: list[dict], *, today: date, max_age_days: int) -> tuple[str, float] | None:
    """The newest day that has a value, as (date, value). None if there is no recent one."""
    days = sorted((point for point in series if point.get("value") is not None), key=lambda p: p["date"])
    if not days:
        return None
    day, value = days[-1]["date"], days[-1]["value"]
    if (today - date.fromisoformat(day)).days > max_age_days:
        return None
    return day, value


async def read_mood(asset_class: str, identifier: str, *, max_age_days: int = 4,
                    days: int = DAYS) -> tuple[str, float] | None:
    """Latest (date, value) of the index, or None if it can't be read. Never raises."""
    key = (asset_class, identifier, days)
    expires_at, series = _cache.get(key, (0.0, []))
    if time.monotonic() >= expires_at:
        try:
            series = await asyncio.to_thread(fetch_series, asset_class, identifier, days)
            _cache[key] = (time.monotonic() + REFRESH_SECONDS, series)
        except Exception as err:
            logger.warning("Could not read the mood index for %s: %s", identifier, explain(err))
            series = []
            _cache[key] = (time.monotonic() + RETRY_SECONDS, series)
    try:
        return latest_value(series, today=datetime.now(timezone.utc).date(), max_age_days=max_age_days)
    except (KeyError, TypeError, ValueError, AttributeError) as err:
        logger.warning("Unexpected mood data for %s: %r", identifier, err)
        return None
