"""Selective momentum bot for pump.fun paper sprint (replay v2).

Guardrails first: at least 20 coins round-tripped >= 0.01 SOL and drawdown
<= 50%, so entries are frequent but small, and every position has a hard
exit. Only coins with real money already in (reserves), real trade count,
and young age are bought; stake 0.8% of cash clamped to [0.02, 0.15] SOL.
Exits: take profit +80%, stop loss -35%, trailing stop armed at +45%
exiting at +20%, time stop 4800 slots.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot

SOL = 1_000_000_000
MIN_RESERVES = int(1.2 * SOL)      # real quote reserves already in the curve
MIN_TRADES = 8                     # other people are actually trading it
MAX_AGE_SLOTS = 3000               # young enough to still be moving
MAX_OPEN = 8
TAKE_PROFIT = 1.80
STOP_LOSS = 0.65
TRAIL_ARM = 1.45
TRAIL_EXIT = 1.20
TIME_STOP = 4800

book = {}  # mint -> {"slot": entry slot, "peak": best multiple seen}


def price(curve):
    if curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def on_batch(state, batch):
    orders = []
    slot = state.slot

    # --- exits first ---
    for mint, holding in list(state.positions.items()):
        curve = state.curves.get(mint)
        info = book.setdefault(mint, {"slot": slot, "peak": 1.0})
        if curve is None or holding.cost_lamports <= 0:
            continue
        value = holding.token_amount * price(curve)
        multiple = value / holding.cost_lamports
        info["peak"] = max(info["peak"], multiple)
        sell = (
            curve.complete
            or multiple >= TAKE_PROFIT
            or multiple <= STOP_LOSS
            or (info["peak"] >= TRAIL_ARM and multiple <= TRAIL_EXIT)
            or slot - info["slot"] >= TIME_STOP
        )
        if sell:
            orders.append({
                "side": "sell",
                "mint": mint,
                "token_amount": holding.token_amount,
                "max_slippage_bps": 1500,
            })
            book.pop(mint, None)

    # --- entries ---
    if state.committed_position_count() + len(orders) < MAX_OPEN:
        stake = int(state.cash * 0.008)
        stake = max(int(0.02 * SOL), min(int(0.15 * SOL), stake))
        candidates = []
        for mint, curve in state.curves.items():
            if mint in state.positions or mint in book or curve.complete:
                continue
            if curve.created_slot is None or slot - curve.created_slot > MAX_AGE_SLOTS:
                continue
            if curve.real_quote_reserves < MIN_RESERVES or curve.trades < MIN_TRADES:
                continue
            if curve.real_quote_reserves > 60 * SOL:
                continue  # late-stage curve: most of the move already happened
            candidates.append((curve.trades, mint))
        candidates.sort(reverse=True)
        for _, mint in candidates[:2]:
            if state.committed_position_count() + len(orders) >= MAX_OPEN:
                break
            amount = min(stake, state.max_buy_lamports(mint),
                         max(0, state.free_cash_lamports() - state.tx_fee_lamports()))
            if amount < int(0.01 * SOL):
                continue
            orders.append({
                "side": "buy",
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": 1000,
            })
            book[mint] = {"slot": slot, "peak": 1.0}
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
