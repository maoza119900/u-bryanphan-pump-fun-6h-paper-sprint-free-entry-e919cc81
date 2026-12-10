# Pump.fun 6h Paper Sprint Bot

[![make.fun bounty](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![make.fun rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![make.fun reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)

Deterministic paper-trading bot for the [Pump.fun 6h Paper Sprint](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81) on make.fun (`pumpfun-replay/v2`, ranked by net PnL). Paper money only — no real funds are traded.

## Strategy

Early-momentum scalper, fixed rules only — no clock, no environment, no
unseeded randomness, all integer math, so two runs produce byte-identical
action logs.

- **Buy:** a coin becomes a candidate on its `CreateEvent`. On the first batch
  where the size cap (1% of its real SOL reserves) reaches 0.02 SOL, buy
  `min(cap, 0.2 SOL)` — only within 900 slots (~6 minutes) of creation, one
  buy per coin. Requiring real reserves ≥ 2 SOL filters out coins with no
  early takers.
- **Sell** (whole position, marked with virtual reserves):
  - stop-loss at 92% of cost;
  - trailing take-profit: once worth ≥ 105% of cost, sell on a fall to ≤ 92%
    of the peak value;
  - time stop after 3,600 slots (~24 minutes).
- **Risk:** at most 5 open positions × 0.2 SOL = 1 SOL deployed at once (10%
  of the 10 SOL capital), far below the 50% maximum-drawdown guardrail, while
  cycling through far more than the 20 coins the minimum bar requires.

## Run

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

The bot speaks `agent-fun/replay/v2` on stdin/stdout (the harness sends
`hello`, batches, then `done`; the bot replies once per batch). `vendor/`
holds the kit's Python shim (`makefun_bot.py`) that owns the wire protocol
and state tracking. Grade locally with the kit:

```sh
node cli/makefun.mjs grade-local --kit . --bot <repo> --driver docker
```

## Files

- `main.py` — the strategy (entrypoint the grader runs).
- `vendor/makefun_bot.py` — the kit's `agent-fun/replay/v2` shim.
- `LICENSE` — MIT.

---

Built for the [Pump.fun 6h Paper Sprint](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81) bounty on [make.fun](https://make.fun).
