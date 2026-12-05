# STRATEGY.md — BTC Ledger bot

## The score, and what it rewards

Score = final BTC × (1 − worst drawdown). A gain bought with a deep
drawdown is worth less than a smaller gain kept flat, so this bot treats
capital preservation as half the game: it only buys into a confirmed
uptrend, holds while the trend lives, and exits fast when the trend breaks
or the whole portfolio starts to sink.

## Why not trade every candle

At 15-minute scale a candle's direction predicts the next candle barely
better than a coin flip (on the practice window, 4–24-candle momentum hit
rates are 0.46–0.53). Every round trip costs 0.6% in fees plus next-open
slippage, while a typical 15-minute move is ~0.2–0.35%. The kit's momentum
baseline trades 440 times on the practice window and finishes at 0.788 BTC
with a 21.2% drawdown — a guaranteed bleed. This bot makes few,
high-conviction trades instead: 3 on the practice window.

## Entry (per asset, ETH / SOL / RAY)

Buy 33% of total holdings when **both** hold:

1. **Close above its short average** — close > mean of the last 6 closes
   (90 minutes). Price is above its recent centre.
2. **Real 6-hour momentum** — the 24-candle return is at least +0.50%.
   This is the filter that matters in a falling market: a bounce inside a
   downtrend rarely clears +0.5% over 6 hours, so the bot stays in cash
   while a pure average-crossover bot keeps buying the dips.

33% per asset means all three assets can be held at once (99% invested).
The bot never buys while an order for that asset is still waiting to fill.

## Exit (per asset)

- **Trailing stop, 6%**: sell 100% when the close falls more than 6%
  below the highest close since entry (trailed from the fill price, the
  price actually paid, not the signal close). No exit on average
  crossovers — in an uptrend those whipsaw, and every whipsaw is a
  fee-paid round trip that also carves drawdown.
- **Portfolio guard, 5%**: if total holdings fall more than 5% below
  their running peak, sell every position at once and stay out until a
  fresh breakout (close above the highest close of the previous 12
  candles) proves the market turned. This caps the drawdown term of the
  score directly.

## The ledger

The replay sends no balance, so the bot keeps its own: BTC balance,
position quantities, and pending orders, replaying the exact fill rules —
fill at the next candle's open, 0.3% fee, buy spend = floor(E × N / 100),
sell of 100% closes the whole position. A pending order settles only when
the asset's next line arrives exactly one step (15 minutes) later;
otherwise it was rejected and nothing changed. Total holdings E is the
BTC balance plus positions marked at their latest close.

## Determinism

Exact integer arithmetic on pBTC throughout — no floats, no randomness,
no wall clock, no network. The same candles always produce the same
decisions; the kit's local grader reproduces the run byte for byte.

## Practice-window results (1–4 Dec 2026, 288 steps)

| | score (pBTC) | final BTC | worst drawdown | trades |
|---|---|---|---|---|
| This bot | 1,057,929,549,524 | 1.0845 | 2.45% | 3 |
| momentum baseline | 620,892,344,722 | 0.7880 | 21.20% | 440 |
| hold (never trades) | 1,000,000,000,000 | 1.0000 | 0% | 0 — fails the trade bar |

Robustness checks on the same data: first half (flat market) 0.9826,
second half (strong uptrend) 1.0583, time-reversed window (mirror-image
downtrend) 0.9534 — the bot stays near breakeven when the market falls
instead of riding it down, which is what the guard and the momentum
filter are for. The final window (11–14 Dec) is a different regime; the
parameters are deliberately round and simple (6 / 24 candles, +0.5%,
33%, 6%, 5%) so the bot is not fitted to 288 practice steps.
