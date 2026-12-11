#!/usr/bin/env python3
"""BTC Ledger bot: selective long-only relative-strength trend follower.

Trades ETH/SOL/RAY quoted in BTC on 15-minute candles. One position at a
time, few high-conviction trades, volatility-scaled sizing, wide
volatility-scaled exits, and a small late "probe" position so the entry
always has at least one filled trade. Deterministic, stdlib only.

Protocol: one JSON candle line in on stdin, exactly one JSON decision
line out on stdout, per line, until EOF.
"""
import json
import math
import sys

ASSETS = ("ETH", "SOL", "RAY")
STEP_MS = 900_000          # 15 minutes
FEE_KEEP = 0.997           # 0.3% fee on every fill

# --- strategy parameters (see STRATEGY.md) ---
WARMUP = 48                # bars before a signal entry is allowed
EMA_FAST = 8
EMA_SLOW = 32
GAP_MIN = 0.003            # fast EMA at least 0.2% above slow EMA
SLOPE_BARS = 12
SLOPE_MIN = 0.0012         # slow EMA rising over the last 12 bars
MOM_BARS = 32
MOM_MIN = 0.022            # +1.2% vs BTC over 32 bars (8h)
MOM_SHORT_BARS = 16
MOM_SHORT_MIN = 0.004      # +0.3% over 16 bars (4h)
VOL_BARS = 24
VOL_MIN = 0.0008
VOL_MAX = 0.006
EXT_MAX = 0.03             # do not chase >4% above the slow EMA
BREAKOUT_BARS = 64
BREAKOUT_FRAC = 0.996      # close within 0.8% of the 64-bar high
STRONG_TOL = 0.015         # momentum within 1.5% of the strongest asset
DD_GUARD = 0.03            # no new entries beyond 3% equity drawdown
SIZE_BASE = 55.0           # pct at reference volatility
SIZE_REF_VOL = 0.0035
SIZE_MAX = 65
SIZE_CAP = {"ETH": 65, "SOL": 60, "RAY": 40}  # RAY is the most volatile
ADDON_MAX = 60
STOP_MIN = 0.014
STOP_VOL_MULT = 4.0
TRAIL_ARM = 0.02
TRAIL_MIN = 0.016
TRAIL_VOL_MULT = 4.5
TAKE_PROFIT = 0.09
TREND_BREAK_FRAC = 1.0
MIN_HOLD_TREND = 10
TIME_STOP = 200
COOLDOWN_STEPS = 32
MAX_ROUND_TRIPS = 3
PROBE_STEP = 216           # late small position if nothing traded yet
PROBE_FORCE_STEP = 256     # unconditional eligibility trade
LAST_ENTRY_STEP = 272


def pct_for_vol(vol, cap):
    """Volatility-scaled position size as a whole percent of holdings."""
    raw = SIZE_BASE * SIZE_REF_VOL / max(vol, 0.0012)
    return max(20, min(cap, int(round(raw))))


class AssetState:
    __slots__ = ("closes", "ema_fast", "ema_slow", "slow_hist", "last_close")

    def __init__(self):
        self.closes = []
        self.ema_fast = None
        self.ema_slow = None
        self.slow_hist = []
        self.last_close = None

    def update(self, close):
        self.closes.append(close)
        self.last_close = close
        kf = 2.0 / (EMA_FAST + 1)
        ks = 2.0 / (EMA_SLOW + 1)
        if self.ema_fast is None:
            self.ema_fast = close
            self.ema_slow = close
        else:
            self.ema_fast += kf * (close - self.ema_fast)
            self.ema_slow += ks * (close - self.ema_slow)
        self.slow_hist.append(self.ema_slow)

    def momentum(self, bars):
        if len(self.closes) <= bars:
            return None
        return self.closes[-1] / self.closes[-1 - bars] - 1.0

    def volatility(self):
        h = self.closes
        if len(h) <= VOL_BARS:
            return None
        rets = [h[i] / h[i - 1] - 1.0 for i in range(len(h) - VOL_BARS, len(h))]
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / len(rets)
        return math.sqrt(var)


class Bot:
    def __init__(self):
        self.state = {a: AssetState() for a in ASSETS}
        self.cash = 1.0                    # BTC
        self.qty = {a: 0.0 for a in ASSETS}  # asset units held
        self.pos = None                    # open position dict or None
        self.pending = None                # order awaiting next-open fill
        self.trades = 0                    # filled orders
        self.round_trips = 0
        self.cooldown_until = -1
        self.first_t = None
        self.equity_peak = 1.0

    # -- accounting helpers (mirror of the ledger rules, float approx.) --
    def equity(self):
        total = self.cash
        for a in ASSETS:
            st = self.state[a]
            if self.qty[a] and st.last_close:
                total += self.qty[a] * st.last_close / 1e12
        return total

    def settle_pending(self, asset, t, open_price):
        """Fill (or drop) the pending order when its asset's next candle
        arrives. Fills happen at that candle's open; an order whose asset
        has no candle at the next step never fills."""
        p = self.pending
        if p is None or p["asset"] != asset:
            return
        if t != p["t"] + STEP_MS:
            if t > p["t"] + STEP_MS:
                self.pending = None
            return
        self.pending = None
        open_btc = open_price / 1e12
        if p["kind"] == "buy":
            spend = p["spend"]
            if spend > self.cash + 1e-12 or open_btc <= 0:
                return
            self.cash -= spend
            self.qty[asset] += spend * FEE_KEEP / open_btc
            self.trades += 1
            if self.pos is not None and self.pos["asset"] == asset:
                self.pos["adds"] += 1
                self.pos["pct"] += p["pct"]
            else:
                self.pos = {
                    "asset": asset, "entry": open_price, "peak": open_price,
                    "bars": 0, "vol": p["vol"], "adds": 0, "pct": p["pct"],
                }
        else:
            amount = min(p["amount"], self.qty[asset])
            if amount <= 0:
                return
            self.qty[asset] -= amount
            self.cash += amount * open_btc * FEE_KEEP
            self.trades += 1
            if self.qty[asset] <= 1e-15:
                self.qty[asset] = 0.0
                self.pos = None
                self.round_trips += 1
                self.cooldown_until = p["step"] + COOLDOWN_STEPS

    def place_buy(self, asset, t, step, pct, vol):
        eq = self.equity()
        spend = eq * pct / 100.0
        if spend > self.cash:      # never ask for more BTC than we hold
            pct = int(self.cash / eq * 100)
            if pct < 20:
                return None
            spend = eq * pct / 100.0
        self.pending = {"asset": asset, "kind": "buy", "t": t, "step": step,
                        "pct": pct, "spend": spend, "vol": vol}
        return pct

    def place_sell_all(self, asset, t, step):
        self.pending = {"asset": asset, "kind": "sell", "t": t, "step": step,
                        "amount": self.qty[asset]}
        return 100


    def strongest(self, asset, mom):
        for a in ASSETS:
            if a == asset:
                continue
            other = self.state[a].momentum(MOM_BARS)
            if other is not None and mom < other - STRONG_TOL:
                return False
        return True

    def decide(self, asset, t, open_price, close):
        if self.first_t is None:
            self.first_t = t
        step = (t - self.first_t) // STEP_MS
        self.settle_pending(asset, t, open_price)
        st = self.state[asset]
        st.update(close)
        eq = self.equity()
        self.equity_peak = max(self.equity_peak, eq)
        drawdown = 1.0 - eq / self.equity_peak if self.equity_peak else 0.0

        if self.pending is not None:
            return {"action": "hold"}

        # ---- manage an open position ----
        if self.pos is not None:
            if self.pos["asset"] != asset:
                return {"action": "hold"}
            pos = self.pos
            pos["bars"] += 1
            pos["peak"] = max(pos["peak"], close)
            ret = close / pos["entry"] - 1.0
            giveback = 1.0 - close / pos["peak"]
            stop = max(STOP_MIN, STOP_VOL_MULT * pos["vol"])
            trail = max(TRAIL_MIN, TRAIL_VOL_MULT * pos["vol"])
            trend_broken = (
                pos["bars"] >= MIN_HOLD_TREND
                and st.ema_fast < st.ema_slow * TREND_BREAK_FRAC
            )
            if (ret <= -stop or ret >= TAKE_PROFIT or trend_broken
                    or pos["bars"] >= TIME_STOP
                    or (ret >= TRAIL_ARM and giveback >= trail)):
                pct = self.place_sell_all(asset, t, step)
                return {"action": "sell", "pct": pct}
            # one pyramid add-on when the trend confirms again
            mom = st.momentum(MOM_BARS)
            vol = st.volatility()
            if (pos["adds"] < 1 and pos["bars"] >= 12
                    and step < LAST_ENTRY_STEP - 8 and mom is not None
                    and vol is not None and (ret > 0.025 or pos["pct"] <= 25)
                    and st.ema_fast > st.ema_slow * (1 + GAP_MIN)
                    and mom > MOM_MIN):
                want = min(pct_for_vol(vol, ADDON_MAX), 70 - pos["pct"])
                pct = (self.place_buy(asset, t, step, want, vol)
                       if want >= 20 else None)
                if pct:
                    return {"action": "buy", "pct": pct}
            return {"action": "hold"}

        # ---- flat: look for an entry ----
        n = len(st.closes)
        mom = st.momentum(MOM_BARS)
        vol = st.volatility()
        if (n >= WARMUP and step < LAST_ENTRY_STEP
                and step > self.cooldown_until
                and self.round_trips < MAX_ROUND_TRIPS
                and mom is not None and vol is not None
                and drawdown < DD_GUARD):
            mom_short = st.momentum(MOM_SHORT_BARS)
            slope = (st.ema_slow / st.slow_hist[-1 - SLOPE_BARS] - 1.0
                     if len(st.slow_hist) > SLOPE_BARS else 0.0)
            breakout = close >= BREAKOUT_FRAC * max(st.closes[-BREAKOUT_BARS:])
            signal = (
                st.ema_fast > st.ema_slow * (1 + GAP_MIN)
                and slope > SLOPE_MIN
                and mom > MOM_MIN
                and mom_short is not None and mom_short > MOM_SHORT_MIN
                and VOL_MIN < vol < VOL_MAX
                and close / st.ema_slow - 1.0 < EXT_MAX
                and breakout
                and self.strongest(asset, mom)
            )
            if signal:
                pct = self.place_buy(asset, t, step,
                                     pct_for_vol(vol, SIZE_CAP[asset]), vol)
                if pct:
                    return {"action": "buy", "pct": pct}

        # ---- probe: guarantee at least one filled trade ----
        if self.trades == 0 and mom is not None and vol is not None:
            probe = (
                step >= PROBE_STEP and mom > -0.005
                and st.ema_fast >= st.ema_slow * 0.999
                and self.strongest(asset, mom)
            )
            if probe or step >= PROBE_FORCE_STEP:
                pct = self.place_buy(asset, t, step, 20, max(vol, 0.002))
                if pct:
                    return {"action": "buy", "pct": pct}
        return {"action": "hold"}


def main():
    bot = Bot()
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            decision = bot.decide(
                str(msg["asset"]), int(msg["t"]),
                int(msg["open"]), int(msg["close"]),
            )
        except Exception:
            decision = {"action": "hold"}
        out.write(json.dumps(decision, separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
