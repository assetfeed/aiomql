"""An EMA crossover whose entries can be vetoed by the crowd mood index."""
import os
from logging import getLogger

from aiomql import ForexSymbol, OrderType, Sessions, SimpleTrader, Strategy, TimeFrame, Trader

from .mood import DAY_CHOICES, read_mood

logger = getLogger(__name__)


class MoodFilter(Strategy):
    """Price gives the entry, mood can only block it.

    A buy is dropped when the index is at or below ``bearish_at``, a sell when it
    is above ``bullish_above``. Without a recent index value nothing is traded.
    The mood never opens a trade on its own and is not a trading signal.
    """

    parameters = {
        "asset_class": "crypto",  # crypto, stock, etf, forex or commodity
        "identifier": "",  # e.g. "bitcoin", "AAPL", "EUR-USD"
        "timeframe": TimeFrame.H1,
        "fast_ema": 20,
        "slow_ema": 50,
        "candles_count": 300,
        "stop_bars": 20,  # stop loss: lowest low / highest high of these bars
        "bearish_at": 40,
        "bullish_above": 60,
        "max_age_days": 4,
        "days": 7,  # days of mood data to request; more than 7 needs a key that includes them
        "place_orders": False,  # False: only log what would be done
    }

    def __init__(self, *, symbol: ForexSymbol, params: dict = None, trader: Trader = None,
                 sessions: Sessions = None, name: str = "MoodFilter"):
        super().__init__(symbol=symbol, params=params, sessions=sessions, name=name)
        self.trader = trader or SimpleTrader(symbol=self.symbol)

    async def initialize(self):
        if not os.environ.get("ASSETFEED_API_KEY"):
            logger.error("Set the ASSETFEED_API_KEY environment variable to run %s", self.name)
            return False
        if not self.identifier:
            logger.error("%s on %s needs an 'identifier' parameter", self.name, self.symbol.name)
            return False
        if self.days not in DAY_CHOICES:
            logger.error("%s on %s: AssetFeed days must be one of %s", self.name, self.symbol.name, DAY_CHOICES)
            return False
        return await super().initialize()

    async def find_entry(self) -> tuple[OrderType, float] | None:
        """(order type, stop loss) if the EMAs crossed on the last closed bar."""
        # start_position=1 skips the bar that is still forming
        candles = await self.symbol.copy_rates_from_pos(
            timeframe=self.timeframe, count=self.candles_count, start_position=1
        )
        candles.ta.ema(length=self.fast_ema, append=True)
        candles.ta.ema(length=self.slow_ema, append=True)
        fast, slow = candles[f"EMA_{self.fast_ema}"], candles[f"EMA_{self.slow_ema}"]
        if fast.iloc[-2] <= slow.iloc[-2] and fast.iloc[-1] > slow.iloc[-1]:
            return OrderType.BUY, float(candles["low"].iloc[-self.stop_bars:].min())
        if fast.iloc[-2] >= slow.iloc[-2] and fast.iloc[-1] < slow.iloc[-1]:
            return OrderType.SELL, float(candles["high"].iloc[-self.stop_bars:].max())
        return None

    async def allowed(self, order_type: OrderType) -> bool:
        mood = await read_mood(self.asset_class, self.identifier, max_age_days=self.max_age_days,
                               days=self.days)
        if mood is None:
            logger.info("%s: no recent mood value, skipping the %s entry", self.symbol.name, order_type.name)
            return False
        day, value = mood
        if order_type == OrderType.BUY:
            ok = value > self.bearish_at
        else:
            ok = value <= self.bullish_above
        logger.info("%s: mood index %s on %s, %s entry %s", self.symbol.name, value, day,
                    order_type.name, "kept" if ok else "blocked")
        return ok

    async def trade(self):
        try:
            entry = await self.find_entry()
            if entry and await self.allowed(entry[0]):
                order_type, stop_loss = entry
                if self.place_orders:
                    await self.trader.place_trade(order_type=order_type, sl=stop_loss, parameters=self.parameters)
                else:
                    logger.info("%s: would %s with stop loss %s (place_orders is off)",
                                self.symbol.name, order_type.name, stop_loss)
        except Exception as err:
            logger.error("%s failed on %s: %s", self.name, self.symbol.name, err)
        await self.sleep(secs=self.timeframe.seconds)
