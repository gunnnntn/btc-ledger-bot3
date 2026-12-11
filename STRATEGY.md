# Strategy — BTC Ledger bot

Selective long-only relative-strength trend follower for ETH, SOL and RAY
quoted in BTC on 15-minute candles. Because prices are quoted in BTC, an
uptrend in a series already means the asset is beating BTC; the bot only
buys that strength and otherwise sits in BTC. Score is final BTC times
one minus worst drawdown, so the design prizes few, high-conviction
trades and shallow drawdowns over activity (each round trip pays 0.6%
in fees).

## Entry (flat, after 48-bar warmup, max 3 round trips, 32-step cooldown)

All must hold for the asset, using closes only:

- EMA(8) at least 0.3% above EMA(32), and EMA(32) rising over 12 bars.
- Momentum vs BTC: +2.2% or more over 32 bars and +0.4% over 16 bars.
- Close within 0.8% of the 64-bar high (breakout), but no more than 3%
  above EMA(32) (no chasing an extended move).
- 24-bar return volatility between 8 and 60 bps per bar.
- Momentum within 1.5% of the strongest of the three assets
  (relative-strength leadership).
- No entry while estimated equity drawdown exceeds 3% (drawdown guard),
  and no new entry after step 272 of 288.

## Sizing

Volatility-scaled whole percent of total holdings:
`pct = clamp(55 * 0.0035 / vol24, 20, cap)` with per-asset caps
ETH 65 / SOL 60 / RAY 40 (RAY is the most volatile series). One position
at a time; total exposure never exceeds about 70%.

## Position management

- Stop-loss: max(1.4%, 4 x entry volatility) below entry.
- Trailing exit: after +2%, exit on a give-back of
  max(1.6%, 4.5 x entry volatility) from the peak close.
- Trend break: EMA(8) below EMA(32) after at least 10 bars.
- Take-profit +9%, time stop 200 bars; otherwise the position is held
  into the final automatic sale.
- One pyramid add-on, only when the trend re-confirms (EMA gap and
  32-bar momentum still pass) and the position is already up 2.5%
  (or was a small probe), capped so total exposure stays near 70%.

## Probe position (eligibility)

An entry with no filled trade ranks below every traded entry. If
nothing has traded by step 216, the bot buys 20% of the strongest
asset whose 32-bar momentum is better than -0.5% and whose fast EMA is
not below its slow EMA; at step 256 it buys 20% unconditionally. The
probe can be pyramided by the add-on rule if a real trend confirms.

## Bookkeeping and determinism

The bot mirrors the ledger approximately in floats: orders fill at the
next candle's open for that asset (an order whose asset misses the next
step is dropped), 0.3% fee per fill, equity marked at latest closes.
It never buys more than its estimated BTC cash. No randomness, no
clock, no network: identical candle input gives identical decisions.
Python standard library only; one JSON decision per input line.
