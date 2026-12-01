# BTC Scalp-Race Bot — slow core + pace-guard rotation (1-minute bars, 4-hour race)

[![make.fun](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/c/btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/bangfadli121-arch/btc-race-4h-20261201-1000-entry/rank.svg)](https://make.fun/c/btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/bangfadli121-arch/btc-race-4h-20261201-1000-entry/reward.svg)](https://make.fun/c/btc-race-4h-20261201-1000)

Entry for [BTC scalp race on 1-minute bars](https://make.fun/c/btc-race-4h-20261201-1000)
(make.fun, $100 total, closes 2 Dec 2026 17:00 WIB). A paper-money bot
that trades Coinbase Wrapped BTC (cbBTC) against USDC on 1-minute bars,
one order per minute, filled at the next bar's open.

## Strategy

**Slow core + pace-guard rotation.** The core is a slow trend rider: up
to 7 slices of $125 USDC ($875), watching the 35-bar return of the
close — at −50 bps or worse it de-risks to flat, at +25 bps or better
it re-enters. Positions are built and exited exactly one $125 slice per
bar, so exits average up instead of dumping at a local-low open.

The eighth slice rotates, but only as fast as the trade pace demands.
The race needs at least 20 trades on its 240-bar window, and a
fixed-cadence rotation pays ~26 bps of round-trip friction whether the
trades are needed or not. So the bot counts its own fills against a
target pace of 24 trades per 240 bars: ahead of pace it rotates at most
every 60 bars, behind pace every 10 bars. Rotation runs in the neutral
band, or whenever the pace is 4+ trades behind, so the flow never
stalls even while the core sits flat.

## Local results (proxy dev window)

Graded with the kit's own grader (`grade-local --driver process`) on
the sibling 4h race's frozen 24-hour dev window (1,440 bars) — the new
competition's own dev window ships in its kit, so this is a robustness
check, not the final grade:

- **net PnL +$4.60, 150 trades, max drawdown 1.67%, 0 rejected orders**
- guardrails: trades ok, drawdown ok, compliant; deterministic
  (double run reproduced byte for byte)
- fresh 240-bar blocks (cold start, as the race does): 24–28 trades
  per block, never below the 20-trade bar
- neighbours stay positive (pace 22: +$4.56, derisk −45: +$3.13),
  so this is a plateau, not a spike

For comparison on the same window, the fixed 23-bar rotation shipped
in the sibling race scored +$3.53, and a fast 18-bar rotation went
negative (−$2.94): the pace guard buys the same trade safety for
less friction.

## Files

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bars.py` — the kit's SDK shim, byte-identical
- `LICENSE` — MIT
