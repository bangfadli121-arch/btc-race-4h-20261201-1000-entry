"""BTC scalp-race bot (make.fun btc-race-4h-20261201-1000): 1-minute bars,
4-hour live race, $1,000 paper start.

Strategy: "slow core + pace-guard rotation".

The core is a slow trend rider. It holds up to 7 slices of $125 USDC
($875) and watches the 35-bar return of the close: at -50 bps or worse
it de-risks to flat (dodging the sharp drops that dominate this market's
drawdowns), at +12 bps or better it re-enters. Between those levels it
stays invested and lets the drift work. Positions are built and exited
exactly one $125 slice per bar: a whole-position dump would fill at the
exit bar's (often local-low) open and pay full price impact against a
pool that is frequently only ~$600k deep, while a gradual exit averages
up as the price bounces back.

The eighth slice rotates, but only as fast as the trade pace demands.
The race guardrail needs at least 20 trades on the 240-bar race window,
and a fixed-cadence rotation pays round-trip friction (~26 bps per cycle)
whether the trades are needed or not. So the bot counts its own fills
against a target pace of 22 trades per 240 bars (1 per ~11 bars, a 10%
margin over the bar): while ahead of pace it rotates at most every 60
bars, while behind pace every 10 bars. The rotation runs in the neutral
band (-50..+12 bps) — in a strong uptrend the core flips already supply
the trades, and in a strong downtrend the core is flat — except when the
pace is badly behind (4+ trades), when a standalone 1-slice buy/sell
rotation runs anyway so the flow never stalls. Each rotation leg is one
$125 slice, sold then bought back on the next bar (or bought then sold
back while flat).

Local results (REAL kit dev window, 1,440 bars, grade-local --driver process):
- v1 (O7: rerisk +25, pace 24): net PnL +$5.996, 144 trades, max DD 2.96%, 0 rejected
- v2 (this revision: rerisk +12, pace 22): net PnL +$15.330, 142 trades,
  max DD 2.54%, 0 rejected; at 2x fees still +$6.225 (v1 went -$0.571).
  Why: +25 bps confirmation left the bot flat through the early part of
  recoveries, and pace 24 paid for two rotation cycles the race does not
  need. The 10-15 bps rerisk band is a plateau on this window (+14.44 /
  +15.10 / +15.25 at 10 / 12 / 15 bps, same 2.55% DD), and pace 22 alone
  also beats pace 24 (+$6.46 vs +$6.00), so this is two small stacked
  improvements, not a one-parameter spike. Below +10 bps the gain
  collapses (rerisk +5: +$5.24, DD 3.39%), so the band stays at +12.
Proxy dev window (sibling 4h race's frozen 24h window, 1,440 bars — a
robustness check, not the final grade): v2 scores +$1.44, 150 trades,
max DD 2.07%, 0 rejected, min 22 trades per fresh 240-bar block.
For comparison on the same proxy window, the fixed 23-bar rotation
shipped in the sibling race scored +$3.53 / 156 trades / 1.77% DD,
and a fast 18-bar rotation went negative (-$2.94): the pace guard
buys the same trade safety for less friction.

Deterministic: no randomness, no wall clock, no network, no files.
All state is the bars the harness sends. Standard library only, plus
the kit's SDK shim vendored byte-identical under vendor/.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
# Strategy constants (bps unless noted).
LOOKBACK_BARS = 35          # bars of close history the trend return spans
DERISK_BPS = -50            # 35-bar return at/below this -> go flat
RERISK_BPS = 12             # 35-bar return at/above this -> go fully invested
CORE_SLICES = 7             # core slices held when invested
SLICE_USD = 125             # USDC per slice (a slice stays above the $100
                            # minimum sell value even after a 20% dip)
PACE_PER_BAR = 22 / 240     # target trade pace: 22 trades per 240 bars
ROT_FAST_BARS = 10          # rotation cadence while behind pace
ROT_SLOW_BARS = 60          # rotation cadence while ahead of pace
FLAT_SLACK = 4              # trades behind pace that also unlock rotation
                            # while flat / outside the neutral band
MAX_SLIPPAGE_BPS = 100      # orders are rejected past this vs latest close
MIN_NOTIONAL = 100_000_000  # $100, in quote units (micro-USDC)
SELL_FLOOR = 110_000_000    # a partial sell must be worth at least $110
QUOTE_SCALE = 6


class Bot:
    """The strategy. One instance per run; state is only the bars seen."""

    def __init__(self):
        self.closes = []          # closes seen so far (price-scale ints)
        self.core_target = CORE_SLICES
        self.rot_out = False      # rotation slice currently sold
        self.pending = None       # 'buy' (rebuy rotation slice) or 'sell'
        self.bars_since_rot = 0
        self.rot_enabled = True   # 35-bar return inside the neutral band
        self.bars_seen = 0        # batches answered so far (pace denominator)
        self.fills = 0            # orders sent so far (pace numerator; each
                                  # reply carries at most one order)

    # -- helpers ------------------------------------------------------
    def _slices(self, state, close):
        """Whole $125 slices the position is currently worth."""
        holding = state.positions.get(SYMBOL)
        qty = holding.qty if holding else 0
        if qty <= 0 or close is None:
            return 0
        value = state.value(SYMBOL, qty, close)
        return round(value / (SLICE_USD * 10 ** QUOTE_SCALE))

    def _sell_qty(self, state, close, cur, n_slices):
        """Quantity for n_slices, bumped until worth >= $110 at the close
        (the replay rejects a partial sell worth under $100)."""
        holding = state.positions.get(SYMBOL)
        qty = holding.qty if holding else 0
        if cur <= 0 or qty <= 0:
            return 0
        q = qty // cur * n_slices
        while q < qty and state.value(SYMBOL, q, close) < SELL_FLOOR:
            q += qty // cur
        return min(q, qty)

    def _buy_one(self, state):
        notional = min(SLICE_USD * 10 ** QUOTE_SCALE, state.cash)
        if notional < MIN_NOTIONAL:
            return []
        return [{"side": "buy", "symbol": SYMBOL,
                 "notional_quote_units": notional,
                 "max_slippage_bps": MAX_SLIPPAGE_BPS}]

    def _sell_one(self, state, close, cur):
        q = self._sell_qty(state, close, cur, 1)
        if q <= 0:
            return []
        return [{"side": "sell", "symbol": SYMBOL, "qty": q,
                 "max_slippage_bps": MAX_SLIPPAGE_BPS}]

    # -- per-batch decision -------------------------------------------
    def on_batch(self, state, batch):
        if state.warming_up:
            return []
        close = state.close(SYMBOL)
        if close is None:
            return []
        self.closes.append(close)
        self.bars_seen += 1
        if len(self.closes) <= LOOKBACK_BARS:
            return []
        orders = self._decide(state, close)
        if orders:
            self.fills += 1
        return orders

    def _decide(self, state, close):
        # 1) Complete a pending rotation leg first.
        if self.pending == "buy":
            self.pending = None
            self.bars_since_rot = 0
            self.rot_out = False
            return self._buy_one(state)
        if self.pending == "sell":
            self.pending = None
            self.bars_since_rot = 0
            cur = self._slices(state, close)
            return self._sell_one(state, close, cur)

        # 2) Slow core: 35-bar trend decides the target allocation.
        ret_bps = ((close - self.closes[-LOOKBACK_BARS - 1])
                   / self.closes[-LOOKBACK_BARS - 1] * 10000)
        if ret_bps <= DERISK_BPS:
            self.core_target = 0
        elif ret_bps >= RERISK_BPS:
            self.core_target = CORE_SLICES

        # 3) Pace guard: how far behind the target trade pace are we?
        behind = self.bars_seen * PACE_PER_BAR - self.fills
        neutral = DERISK_BPS < ret_bps < RERISK_BPS
        # Rotation runs in the neutral band, or when badly behind pace.
        self.rot_enabled = neutral or behind >= FLAT_SLACK
        rot_every = ROT_FAST_BARS if behind >= 0 else ROT_SLOW_BARS

        cur = self._slices(state, close)
        want = self.core_target + (0 if self.rot_out else 1)
        if self.core_target == 0:
            want = 0
        if cur > want:
            # Exactly one slice per bar: a multi-slice dump fills at the
            # exit bar's (often local-low) open and pays full impact,
            # while a gradual exit averages up as the price bounces back.
            return self._sell_one(state, close, cur)
        elif cur < want:
            return self._buy_one(state)

        # 4) At target: maybe start a rotation cycle.
        # The counter advances only at-target bars, so a rotation never
        # fires in the middle of a multi-bar core flip.
        self.bars_since_rot += 1
        if self.rot_enabled and self.bars_since_rot >= rot_every:
            if cur > 0:
                order = self._sell_one(state, close, cur)
                if order:
                    self.rot_out = True
                    self.pending = "buy"
                    return order
            else:
                # Flat but the flow needs trades: buy one slice and sell
                # it back next bar, so the trade flow never stalls while
                # the core waits to re-enter.
                order = self._buy_one(state)
                if order:
                    self.pending = "sell"
                    return order
        return []


def main():
    bot = Bot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
