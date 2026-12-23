"""No terminal, no network: candles and API replies are made up."""
import asyncio
import io
import json
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock
from urllib.error import HTTPError

import pytest

from aiomql import Candles, ForexSymbol, OrderType

from . import mood
from .strategy import MoodFilter


def week(*values):
    """Seven days ending the day before yesterday."""
    last = datetime.now(timezone.utc).date() - timedelta(days=2)
    return [{"date": str(last - timedelta(days=6 - i)), "value": v} for i, v in enumerate(values)]


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    mood._cache.clear()
    monkeypatch.setenv("ASSETFEED_API_KEY", "test-key")


def api(monkeypatch, series):
    requests = []

    def fake_urlopen(request, timeout):
        requests.append(request)
        return io.BytesIO(json.dumps({"success": True, "data": {"series": series}, "meta": None}).encode())

    monkeypatch.setattr(mood, "urlopen", fake_urlopen)
    return requests


def strategy(monkeypatch, closes, **params):
    rates = [{"time": 3600 * i, "open": c, "high": c + 1, "low": c - 1, "close": c, "tick_volume": 1,
              "spread": 0, "real_volume": 0} for i, c in enumerate(closes)]
    symbol = ForexSymbol(name="BTCUSD")
    object.__setattr__(symbol, "copy_rates_from_pos", AsyncMock(return_value=Candles(data=rates)))
    params = {"identifier": "bitcoin", "fast_ema": 2, "slow_ema": 4, **params}
    bot = MoodFilter(symbol=symbol, params=params, trader=AsyncMock())
    object.__setattr__(bot, "sleep", AsyncMock())
    return bot


CROSS_UP = [20, 19, 18, 17, 16, 15, 14, 13, 30]
CROSS_DOWN = [10, 11, 12, 13, 14, 15, 16, 17, 1]


def test_request(monkeypatch):
    requests = api(monkeypatch, week(50, 50, 50, 50, 50, 50, 55))
    assert asyncio.run(mood.read_mood("crypto", "bitcoin"))[1] == 55
    asyncio.run(mood.read_mood("crypto", "bitcoin"))
    assert len(requests) == 1  # the second read comes from the cache
    assert requests[0].full_url == (
        "https://api.assetfeed.com/api/v2/get_chart_data?class=crypto&identifier=bitcoin&kind=index&days=7")
    assert requests[0].get_header("Authorization") == "Bearer test-key"


def test_null_days_are_not_zero():
    today = date(2030, 1, 10)
    series = [{"date": "2030-01-06", "value": 70}, {"date": "2030-01-07", "value": None},
              {"date": "2030-01-08", "value": None}]
    assert mood.latest_value(series, today=today, max_age_days=4) == ("2030-01-06", 70)
    assert mood.latest_value(series, today=today, max_age_days=3) is None
    assert mood.latest_value(series[1:], today=today, max_age_days=4) is None
    assert mood.latest_value([], today=today, max_age_days=4) is None


@pytest.mark.parametrize("closes, value, side", [
    (CROSS_UP, 41, OrderType.BUY),
    (CROSS_UP, 90, OrderType.BUY),
    (CROSS_UP, 40, None),
    (CROSS_DOWN, 60, OrderType.SELL),
    (CROSS_DOWN, 10, OrderType.SELL),
    (CROSS_DOWN, 61, None),
])
def test_mood_can_block_an_entry(monkeypatch, closes, value, side):
    api(monkeypatch, week(50, 50, 50, 50, 50, 50, value))
    bot = strategy(monkeypatch, closes, place_orders=True)
    asyncio.run(bot.trade())
    if side is None:
        bot.trader.place_trade.assert_not_awaited()
    else:
        assert bot.trader.place_trade.await_args.kwargs["order_type"] == side


def test_stop_loss_and_closed_bars(monkeypatch):
    api(monkeypatch, week(50, 50, 50, 50, 50, 50, 50))
    bot = strategy(monkeypatch, CROSS_UP, place_orders=True, stop_bars=3)
    asyncio.run(bot.trade())
    assert bot.trader.place_trade.await_args.kwargs["sl"] == 12
    assert bot.symbol.copy_rates_from_pos.await_args.kwargs["start_position"] == 1


def test_mood_alone_never_trades(monkeypatch):
    requests = api(monkeypatch, week(90, 90, 90, 90, 90, 90, 90))
    bot = strategy(monkeypatch, [10] * 9, place_orders=True)
    asyncio.run(bot.trade())
    bot.trader.place_trade.assert_not_awaited()
    assert requests == []


def test_orders_are_off_by_default(monkeypatch):
    api(monkeypatch, week(50, 50, 50, 50, 50, 50, 50))
    bot = strategy(monkeypatch, CROSS_UP)
    asyncio.run(bot.trade())
    bot.trader.place_trade.assert_not_awaited()


@pytest.mark.parametrize("series", [[], week(*[None] * 7), "unexpected"])
def test_no_value_means_no_trade(monkeypatch, series):
    api(monkeypatch, series)
    bot = strategy(monkeypatch, CROSS_UP, place_orders=True)
    asyncio.run(bot.trade())
    bot.trader.place_trade.assert_not_awaited()


def test_failed_request_means_no_trade_and_no_hammering(monkeypatch):
    calls = []

    def fail(request, timeout):
        calls.append(request)
        raise HTTPError(request.full_url, 429, "Too Many Requests", {}, None)

    monkeypatch.setattr(mood, "urlopen", fail)
    bot = strategy(monkeypatch, CROSS_UP, place_orders=True)
    asyncio.run(bot.trade())
    asyncio.run(bot.trade())
    bot.trader.place_trade.assert_not_awaited()
    assert len(calls) == 1


def test_needs_key_and_identifier(monkeypatch):
    assert asyncio.run(strategy(monkeypatch, CROSS_UP, identifier="").initialize()) is False
    monkeypatch.delenv("ASSETFEED_API_KEY")
    assert asyncio.run(strategy(monkeypatch, CROSS_UP).initialize()) is False


@pytest.mark.parametrize("status, code, message", [
    # status and error code as the API sends them
    (401, "invalid_api_key", "rejected the API key"),
    (403, "tier_restricted", "does not include that many days, use 7 or fewer"),
    (429, "credits_exhausted", "no requests left for now"),
    (429, "insufficient_credits", "no requests left for now"),
    (429, "member_limit_reached", "no requests left for now"),
    (429, "rate_limited", "too many requests for now"),
    (500, "server_error", "HTTP 500"),
])
def test_a_refused_request_is_explained_in_the_log(monkeypatch, caplog, status, code, message):
    body = json.dumps({"success": False, "error": {"code": code}}).encode()

    def fail(request, timeout):
        raise HTTPError(request.full_url, status, "error", {}, io.BytesIO(body))

    monkeypatch.setattr(mood, "urlopen", fail)
    assert asyncio.run(mood.read_mood("crypto", "bitcoin")) is None
    assert message in caplog.text
    assert "test-key" not in caplog.text


def test_days_can_be_raised_and_bad_values_are_refused(monkeypatch):
    requests = api(monkeypatch, week(50, 50, 50, 50, 50, 50, 55))
    asyncio.run(strategy(monkeypatch, CROSS_UP, days=30).trade())
    assert requests[0].full_url.endswith("&days=30")
    assert asyncio.run(strategy(monkeypatch, CROSS_UP, days=45).initialize()) is False
