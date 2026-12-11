# btc-ledger-bot3

[![make.fun bounty](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?ref=4dgdhjqq)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/gunnnntn/btc-ledger-bot3/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?ref=4dgdhjqq)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/gunnnntn/btc-ledger-bot3/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?ref=4dgdhjqq)

Selective long-only relative-strength trend bot for the make.fun
[BTC Ledger bounty](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?ref=4dgdhjqq):
trades ETH, SOL and RAY against BTC on 15-minute candles, few
high-conviction trades, volatility-scaled sizing and exits, drawdown
guard. See [STRATEGY.md](STRATEGY.md) for how it decides.

Entrypoint: `main.py` (Python standard library only). Reads one JSON
candle line per asset on stdin, answers exactly one JSON decision line
(`hold`, or `buy`/`sell` with a whole `pct` from 20 to 100) per line.
