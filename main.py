"""Pump.fun 6h Paper Sprint bot: confirmed-momentum scalper (agent-fun/replay/v2).

Deterministic paper trading on the pumpfun-replay/v2 harness. Every decision comes
only from the harness state (slots, reserves, fills, account); no clock, no
environment, no unseeded randomness, and all arithmetic is integer, so two runs
produce byte-identical action logs.

Why this shape
---------------
The dev window's coins spike in the first slots after they first attract
1 SOL of real reserves and then fade (median x0.91 five minutes later), while
a 2-slot execution latency means a bot that buys the spike buys the top: an
unfiltered buy-the-trigger bot lost about 4 SOL on the dev window. What
survives the latency is confirmation: buy only coins whose price is STILL up
after ~2 minutes and whose real reserves kept growing (sustained buying, not
a one-shot creator pump). Offline replay of the dev window with the harness's
own curve math (2-slot fill lag, fees, sell-size rejections included) puts
that family at roughly breakeven (-0.01 to -0.03 SOL over ~100 trades), while
every unfiltered or dip-buying variant loses several SOL. So this bot trades
that family with tight exits and small size: the aim is to clear the minimum
bar with a tiny drawdown and let the final window's regime decide the sign.

Strategy
---------
Buy: a coin becomes a candidate on the first batch where its size cap (1% of
real SOL reserves) reaches MIN_BUY_LAMPORTS (0.01 SOL, i.e. real reserves
>= 1 SOL); the trigger price and real reserves are snapshotted. 300 slots
(~2 minutes) later, buy min(cap, STAKE_LAMPORTS) only if BOTH hold:
  * momentum: current price >= 110% of the trigger price;
  * inflow: current real reserves >= 150% of the trigger real reserves.
One buy per coin; a coin whose curve completed, or that is still undecided
1200 slots after its trigger, is dropped for good. The buy needs a free
position slot (<= 5 open) and enough cash.

Sell (whole position): the position is marked with the curve's virtual
reserves, value = token_amount * virtual_quote_reserves // virtual_token_reserves,
compared against its cost basis (cost_lamports from the account):
  * take-profit: value >= 110% of cost;
  * stop-loss: value <= 92% of cost;
  * time stop: held >= MAX_HOLD_SLOTS (1500 slots, ~10 minutes), sell.
Completed curves are never ordered on (the harness closes them itself). A
sell the market rejects (e.g. proceeds above the real reserves) simply stays
open and is retried on the next batch while its exit condition still holds;
a mint with a sell already in flight is not re-sold, so no duplicate sell
is sent while the first one is still pending.

Risk: at most 5 open positions x 0.1 SOL = 0.5 SOL deployed at once (5% of
the 10 SOL capital), so even five simultaneous total losses stay far below
the 50% maximum-drawdown guardrail. Each round trip costs about 1.25%
protocol+creator fees per side plus ~0.000105 SOL of tx fees per order.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script directory off sys.path)

LAMPORTS_PER_SOL = makefun_bot.LAMPORTS_PER_SOL

#: SOL spent on one coin (0.1 SOL).
STAKE_LAMPORTS = LAMPORTS_PER_SOL // 10
#: Smallest buy worth sending: a round trip needs >= 0.01 SOL, and the size
#: cap only reaches this once real reserves are >= 1 SOL.
MIN_BUY_LAMPORTS = LAMPORTS_PER_SOL // 100
#: Slots to wait after the trigger before deciding (~2 minutes at 0.4 s/slot).
CONFIRM_SLOTS = 300
#: Drop a candidate still undecided this long after its trigger (~8 minutes).
CANDIDATE_TTL_SLOTS = 1200
#: Buy only if the price is still at least this share of the trigger price (x100).
MOMENTUM_NUM = 110
#: ... and real reserves grew to at least this share of the trigger reserves (x100).
INFLOW_NUM = 150
#: Slippage left wide open so orders fill at the curve price 2 slots later.
MAX_SLIPPAGE_BPS = 10_000
#: Sell when the position is worth at least this share of its cost (x100).
TAKE_PROFIT_NUM = 110
#: Sell when the position is worth at most this share of its cost (x100).
STOP_LOSS_NUM = 92
#: Longest hold, in slots (~10 minutes), then sell whatever is left.
MAX_HOLD_SLOTS = 1500

#: mint -> {"slot", "vq", "vt", "rq"} snapshotted at the trigger batch.
#: Only membership is tested and entries are removed on decision, so
#: iteration order never affects output.
candidates = {}
#: Mints already bought or dropped (membership only, never iterated).
decided = set()
#: mint -> {"slot": slot the position was first seen, "peak": peak value lamports}.
positions_seen = {}


def _position_value_lamports(holding, curve):
    """Mark a holding with the curve's virtual reserves (integer math)."""
    if curve.virtual_token_reserves <= 0:
        return 0
    return holding.token_amount * curve.virtual_quote_reserves // curve.virtual_token_reserves


def _maybe_buy(state, mint, orders, free, slots):
    """Decide a candidate mint: returns (orders, free, slots) updated.

    Records the trigger on the first batch the size cap allows a real buy,
    waits CONFIRM_SLOTS, then buys only on confirmed momentum + inflow.
    """
    curve = state.curves.get(mint)
    if mint in decided:
        return orders, free, slots
    if mint not in candidates:
        if curve is None or curve.complete:
            return orders, free, slots
        if state.max_buy_lamports(mint) < MIN_BUY_LAMPORTS:
            return orders, free, slots
        candidates[mint] = {
            "slot": state.slot,
            "vq": curve.virtual_quote_reserves,
            "vt": curve.virtual_token_reserves,
            "rq": curve.real_quote_reserves,
        }
        return orders, free, slots
    trig = candidates[mint]
    if curve is None or curve.complete:
        del candidates[mint]
        decided.add(mint)
        return orders, free, slots
    age = state.slot - trig["slot"]
    if age > CANDIDATE_TTL_SLOTS:
        del candidates[mint]
        decided.add(mint)
        return orders, free, slots
    if age < CONFIRM_SLOTS:
        return orders, free, slots
    # Confirmed (or not) on this batch: decide once, either way.
    del candidates[mint]
    decided.add(mint)
    if trig["vt"] <= 0 or curve.virtual_token_reserves <= 0:
        return orders, free, slots
    # Momentum: price_now >= 110% of price_trig, in integers:
    #   vq_now / vt_now >= 110/100 * vq_trig / vt_trig
    if curve.virtual_quote_reserves * trig["vt"] * 100 < trig["vq"] * curve.virtual_token_reserves * MOMENTUM_NUM:
        return orders, free, slots
    # Inflow: real reserves now >= 150% of real reserves at the trigger.
    if curve.real_quote_reserves * 100 < trig["rq"] * INFLOW_NUM:
        return orders, free, slots
    cap = state.max_buy_lamports(mint)
    if cap < MIN_BUY_LAMPORTS:
        return orders, free, slots
    amount = cap if cap < STAKE_LAMPORTS else STAKE_LAMPORTS
    if len(orders) >= state.hello["caps"]["max_orders_per_batch"]:
        return orders, free, slots
    if slots <= 0 or free < amount + state.tx_fee_lamports():
        return orders, free, slots
    orders.append(
        {
            "side": "buy",
            "mint": mint,
            "quote_lamports": amount,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }
    )
    return orders, free - amount - state.tx_fee_lamports(), slots - 1


def on_batch(state, batch):
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    slots = caps["max_open_positions"] - state.committed_position_count()
    orders = []

    # 1. Sells first: they decide the exits; buys below reuse the freed cash
    # only once their fills arrive, so slots are not credited here. A mint
    # with a sell already pending is left alone: re-selling it while the
    # first sell is still in flight only earns a rejected duplicate (the
    # position is still reported until the fill lands). If that sell fails,
    # its pending entry clears with the fill report and the next batch
    # re-decides the exit.
    pending_sells = set()
    for p in state.pending.values():
        if p.order["side"] == "sell":
            pending_sells.add(p.order["mint"])
    for mint in list(positions_seen):
        if mint not in state.positions:
            del positions_seen[mint]
    for mint, holding in state.positions.items():
        curve = state.curves.get(mint)
        if curve is None or curve.complete or mint in pending_sells:
            continue
        value = _position_value_lamports(holding, curve)
        cost = holding.cost_lamports
        info = positions_seen.get(mint)
        if info is None:
            info = {"slot": state.slot, "peak": value}
            positions_seen[mint] = info
        if value > info["peak"]:
            info["peak"] = value
        sell = False
        if value * 100 >= cost * TAKE_PROFIT_NUM:
            sell = True
        elif value * 100 <= cost * STOP_LOSS_NUM:
            sell = True
        elif state.slot - info["slot"] >= MAX_HOLD_SLOTS:
            sell = True
        if sell:
            orders.append(
                {
                    "side": "sell",
                    "mint": mint,
                    "token_amount": holding.token_amount,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }
            )

    # 2. Buys: each candidate mint is examined when it shows up in this
    # batch's events or marks (its reserves only change with its own activity).
    seen_mints = []
    for e in batch["events"]:
        if e["mint"] not in seen_mints:
            seen_mints.append(e["mint"])
    for m in batch["marks"]:
        if m["mint"] not in seen_mints:
            seen_mints.append(m["mint"])
    for mint in seen_mints:
        orders, free, slots = _maybe_buy(state, mint, orders, free, slots)
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
