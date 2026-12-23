# Mood filter

An EMA crossover strategy with one extra check: the daily crowd mood index from
[AssetFeed](https://assetfeed.com/market-data/api?utm_source=github&utm_medium=pr&utm_campaign=integrations&utm_content=aiomql), a number from 0 (very
bearish) to 100 (very bullish) built from what people write about an asset.

- The entry comes from price: a 20/50 EMA cross on closed H1 candles.
- A buy is blocked when the index is 40 or lower, a sell when it is above 60.
- With no recent value (request failed, too few posts, data too old) nothing is traded.

The index never opens a trade by itself and is not a trading signal. It is daily
and arrives late, so the newest day may be the day before yesterday. The log
line shows which day was used.

The `days` parameter is how many days are requested (7 by default; 14, 30, 90,
180 or 365 if your key covers them). Raise it together with `max_age_days` if an
older value should still count. A rejected key, a range the key does not include
and a key with no requests left are each written to the log in plain words.

## Run

Get an API key at https://assetfeed.com/api-keys?utm_source=github&utm_medium=pr&utm_campaign=integrations&utm_content=aiomql, then from the repository root,
with the MT5 terminal set up in `aiomql.json` as usual:

```bash
set ASSETFEED_API_KEY=your_key      # PowerShell: $env:ASSETFEED_API_KEY="your_key"
python -m examples.mood_filter.bot
```

Orders are off by default: the bot only logs what it would do. Set
`place_orders` to `True` in the parameters to send orders, and try it on a demo
account first. Edit `ASSETS` in `bot.py` to match your broker's symbol names.

## Tests

The tests mock the terminal and the API, so they need no account and no key:

```bash
pytest examples/mood_filter
```
