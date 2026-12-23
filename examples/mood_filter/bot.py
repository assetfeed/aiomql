"""Run from the repository root: python -m examples.mood_filter.bot"""
import logging

from aiomql import Bot, ForexSymbol

from .strategy import MoodFilter

# MT5 symbol name (depends on your broker) -> AssetFeed asset
ASSETS = {
    "BTCUSD": {"asset_class": "crypto", "identifier": "bitcoin"},
    "ETHUSD": {"asset_class": "crypto", "identifier": "ethereum"},
}


def main():
    logging.basicConfig(level=logging.INFO)
    bot = Bot()
    bot.add_strategies([MoodFilter(symbol=ForexSymbol(name=name), params=asset) for name, asset in ASSETS.items()])
    bot.execute()


if __name__ == "__main__":
    main()
