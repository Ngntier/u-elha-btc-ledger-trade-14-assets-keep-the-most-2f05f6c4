# BTC Ledger bot: trend-following with drawdown control.
#
# Idea: the score is final BTC times (1 - worst drawdown), so a gain bought
# with a deep drawdown is worth less than a smaller gain kept flat. This bot
# therefore only buys into a confirmed medium-term uptrend, holds while the
# trend lives, and gets out fast when the trend breaks or the whole portfolio
# starts to sink. It never chases single-candle noise: at 15-minute scale a
# candle's direction predicts the next candle barely better than a coin flip,
# and every round trip costs 0.6% in fees plus next-open slippage, so
# high-frequency signals are a guaranteed bleed.
#
# Rules, per asset (ETH, SOL, RAY quoted in pBTC):
#   ENTER when close > mean of last 6 closes AND the 24-candle return is at
#   least +0.50%: the short average says price is above its recent centre,
#   the 6-hour return says the move is real, not a bounce inside a downtrend.
#   Buy 33% of total holdings, so three assets can be held at once (99%).
#   EXIT on a trailing stop: close more than 6% below the highest close
#   since entry. No exit on average crossovers: in an uptrend those whipsaw
#   and each whipsaw is a fee-paid round trip that also carves drawdown.
#   GUARD: if total holdings fall more than 5% below their running peak,
#   sell every position at once and stay out until a fresh breakout (close
#   above the highest close of the previous 12 candles) proves the market
#   turned. This caps the drawdown term of the score directly.
#
# The bot keeps its own ledger because the replay sends no balance: BTC
# balance, position quantities, and pending orders, replaying the exact fill
# rules (fill at the next candle's open, 0.3% fee, spend = floor(E*N/100)).
# All arithmetic is exact integer math on pBTC; no floats, no randomness,
# no clock, no network, so repeated runs decide identically on every line.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle line in per asset per
# 15-minute step (ETH, SOL, RAY), one JSON decision out per line, stdin
# closes after the last line and the bot exits.

import json
import sys

SCALE = 10 ** 12          # pBTC per BTC; also 10^-12 units per asset unit
START_BTC = 10 ** 12      # 1 BTC of paper money
STEP_MS = 15 * 60_000      # 15 minutes between candles

ENTRY_AVG_N = 6            # entry needs close above the mean of the last 6 closes
MOM_N = 24                 # ... and a 24-candle (6-hour) return of at least ...
MOM_MIN_BP = 50            # ... +50 basis points
BUY_PCT = 33               # buy 33% of total holdings per asset
TRAIL_BP = 600             # trailing stop: 6% below the peak close since entry
GUARD_BP = 500             # portfolio guard: 5% below the equity peak -> sell all
BREAKOUT_N = 12            # after the guard fires, re-enter only on a fresh
                           # close above the highest of the previous 12 closes

HOLD = {"action": "hold"}


def value_pbtc(qty, price):
    """BTC value of qty asset units at price pBTC per unit, floored."""
    return qty * price // SCALE


class AssetState:
    __slots__ = ("closes", "qty", "pending", "peak")

    def __init__(self):
        self.closes = []     # close prices seen, oldest first
        self.qty = 0         # units held (10^-12 units), 0 when flat
        self.pending = None  # (side, t_decided, spend_or_qty) or None
        self.peak = 0        # highest close since entry, 0 when flat


class LedgerBot:
    def __init__(self):
        self.btc = START_BTC
        self.assets = {}
        self.latest = {}     # asset -> latest close price
        self.eq_peak = START_BTC
        self.guarded = False

    def state(self, asset):
        st = self.assets.get(asset)
        if st is None:
            st = AssetState()
            self.assets[asset] = st
        return st

    def total_holdings(self):
        total = self.btc
        for asset, st in self.assets.items():
            if st.qty and asset in self.latest:
                total += value_pbtc(st.qty, self.latest[asset])
        return total

    def settle_pending(self, asset, t, open_price):
        """Apply the fill of an order decided on this asset's previous line.
        It fills at this candle's open only when this is the very next step;
        otherwise the replay rejected it and nothing changed."""
        st = self.state(asset)
        pending = st.pending
        st.pending = None
        if pending is None:
            return
        side, decided_t, amount = pending
        if t != decided_t + STEP_MS:
            return
        if side == "buy":
            spend = amount
            net = spend * 9970 // 10000
            qty = net * SCALE // open_price
            if qty > 0:
                self.btc -= spend
                st.qty += qty
                # The trailing stop trails from the price actually paid (the
                # fill open), not the signal close: the position never held
                # the entry-close price, so a drop from the fill price is a
                # real loss even if it is still above the signal close.
                if open_price > st.peak:
                    st.peak = open_price
        else:
            qty = amount
            proceeds = value_pbtc(qty, open_price) * 9970 // 10000
            self.btc += proceeds
            st.qty -= qty
            if st.qty <= 0:
                st.qty = 0

    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset = c.get("asset")
        t = c.get("t")
        open_s = c.get("open")
        close_s = c.get("close")
        if not isinstance(asset, str) or type(t) is not int:
            return HOLD
        if not (isinstance(open_s, str) and open_s.isascii() and open_s.isdigit()
                and isinstance(close_s, str) and close_s.isascii() and close_s.isdigit()):
            return HOLD
        if len(open_s) > 20 or len(close_s) > 20:
            return HOLD
        open_price = int(open_s)
        close_price = int(close_s)
        if open_price <= 0 or close_price <= 0:
            return HOLD

        st = self.state(asset)
        self.settle_pending(asset, t, open_price)
        self.latest[asset] = close_price
        st.closes.append(close_price)

        # Portfolio guard: total holdings against their running peak. Checked
        # on every line; the peak only ever rises while we are invested.
        equity = self.total_holdings()
        if equity > self.eq_peak:
            self.eq_peak = equity
        if equity * 10000 < self.eq_peak * (10000 - GUARD_BP):
            self.guarded = True

        if st.qty > 0:
            if st.pending is not None:
                # An order for this asset is still waiting to fill; never
                # stack a second one on top of it.
                return HOLD
            # Holding: trail the peak, exit on the stop or on the guard.
            if close_price > st.peak:
                st.peak = close_price
            if (close_price * 10000 < st.peak * (10000 - TRAIL_BP)
                    or self.guarded):
                st.peak = 0
                st.pending = ("sell", t, st.qty)
                return {"action": "sell", "pct": 100}
            return HOLD

        if st.pending is not None:
            # A buy is still waiting to fill; never stack a second order.
            return HOLD

        # Flat: enter only on a confirmed uptrend.
        closes = st.closes
        if len(closes) < MOM_N + 1:
            return HOLD
        avg = sum(closes[-ENTRY_AVG_N:]) // ENTRY_AVG_N
        if close_price <= avg:
            return HOLD
        old = closes[-MOM_N - 1]
        if (close_price - old) * 10000 // old < MOM_MIN_BP:
            return HOLD
        if self.guarded:
            # After a guard exit, demand a fresh breakout before re-entering.
            if len(closes) <= BREAKOUT_N:
                return HOLD
            if close_price <= max(closes[-BREAKOUT_N - 1:-1]):
                return HOLD
            self.guarded = False
            self.eq_peak = equity
        spend = self.total_holdings() * BUY_PCT // 100
        reserved = sum(s.pending[2] for s in self.assets.values()
                       if s.pending is not None and s.pending[0] == "buy")
        if spend <= 0 or spend > self.btc - reserved:
            return HOLD
        st.pending = ("buy", t, spend)
        st.peak = close_price
        return {"action": "buy", "pct": BUY_PCT}


def main():
    bot = LedgerBot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


main()
