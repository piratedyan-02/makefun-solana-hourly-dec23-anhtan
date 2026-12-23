#!/usr/bin/env python3
"""Hourly Dip Ledger (Dec 23): Solana hourly bars bot (agent-fun/bars-replay/v1).

Entry for the make.fun bounty "Hourly Solana Trading Bot Challenge (Dec 23)"
by @piratedyan-02. Seven assets (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH,
WIF), hourly bars, final 72-hour window after the deadline, ranked by net
PnL; a placement needs beating buy-and-hold.

Strategy: cash-defended dip harvesting, retuned for this sprint. Deep
hourly dips (24h <= -650 bps, 8h <= -350 bps, 16h <= -550 bps, or RSI(14)
crossing under 30) buy $800-$1,400 legs capped near 20% of equity per
symbol; a small 24h breakout leg ($600) covers up-markets. Exits are a
profit ladder (+80/+160/+280 bps), a -180 bps stop, a trailing exit after
+160 bps, and a 40-bar max hold, with a 6-bar cooldown after each exit.
Deterministic: no clock, no environment, no randomness. Newline JSON on
stdin/stdout, standard library only.
"""
import json
import sys

closes = {}
legs = {}
cooldown_until = {}
last_buy = {}
order_seq = 0
quote_scale = 6
symbols = {}
warmup_bars = 0
max_weight_bps = 2500


def ret_bps(hist, n):
    if len(hist) <= n or hist[-1 - n] <= 0:
        return None
    return (hist[-1] / hist[-1 - n] - 1.0) * 10000.0


def rsi(hist, n=14):
    if len(hist) <= n:
        return None
    gains = losses = 0.0
    for i in range(len(hist) - n, len(hist)):
        d = hist[i] - hist[i - 1]
        if d > 0:
            gains += d
        else:
            losses -= d
    if losses == 0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + gains / losses)


def position_value(sym, qty, close_raw):
    info = symbols.get(sym)
    if not info or not close_raw:
        return 0
    return qty * close_raw * 10 ** quote_scale // 10 ** (info["qty_scale"] + info["price_scale"])


def decide(batch):
    global order_seq
    seq = batch["seq"]
    account = batch["account"]
    cash = int(account["cash_quote_units"])
    equity = int(account["equity_quote_units"])
    positions = {p["symbol"]: p for p in account["positions"]}
    latest = {}
    for bar in batch["bars"]:
        sym = bar["symbol"]
        if sym not in symbols:
            continue
        scale = symbols[sym]["price_scale"]
        closes.setdefault(sym, []).append(int(bar["c"]) / 10 ** scale)
        latest[sym] = int(bar["c"])
    if seq < warmup_bars:
        return []
    orders = []

    def add(order):
        global order_seq
        order_seq += 1
        order["client_id"] = "o%d" % order_seq
        order["max_slippage_bps"] = 150
        orders.append(order)

    for sym in sorted(positions):
        pos = positions[sym]
        qty = int(pos["qty"])
        cost = int(pos["cost_quote_units"])
        if qty <= 0 or cost <= 0 or sym not in latest:
            continue
        value = position_value(sym, qty, latest[sym])
        gain_bps = (value / cost - 1.0) * 10000.0
        leg = legs.setdefault(sym, {"since": seq, "rung": 0, "peak": gain_bps})
        leg["peak"] = max(leg["peak"], gain_bps)
        sell_frac = 0.0
        if gain_bps <= -180 or seq - leg["since"] >= 40:
            sell_frac = 1.0
        elif leg["peak"] >= 160 and gain_bps <= leg["peak"] - 80:
            sell_frac = 1.0
        elif gain_bps >= 280:
            sell_frac = 1.0
        elif leg["rung"] < 2 and gain_bps >= 160:
            sell_frac, leg["rung"] = 0.40, 2
        elif leg["rung"] == 0 and gain_bps >= 80:
            sell_frac, leg["rung"] = 0.35, 1
        if sell_frac > 0:
            sell_qty = qty if sell_frac >= 1.0 else int(qty * sell_frac)
            if sell_qty > 0:
                add({"side": "sell", "symbol": sym, "qty": str(sell_qty)})
                if sell_frac >= 1.0:
                    legs.pop(sym, None)
                    cooldown_until[sym] = seq + 6

    for sym in sorted(closes):
        if sym in positions or seq < cooldown_until.get(sym, 0):
            continue
        if seq - last_buy.get(sym, -99) < 6:
            continue
        hist = closes[sym]
        if len(hist) < 25:
            continue
        r24, r16, r8 = ret_bps(hist, 24), ret_bps(hist, 16), ret_bps(hist, 8)
        now_rsi = rsi(hist)
        prev_rsi = rsi(hist[:-1])
        size = 0
        if r24 is not None and r24 <= -650:
            size = 1400
        elif (r8 is not None and r8 <= -350) or (r16 is not None and r16 <= -550):
            size = 1000
        elif now_rsi is not None and prev_rsi is not None and prev_rsi >= 30 > now_rsi:
            size = 800
        elif r24 is not None and r24 >= 700 and hist[-1] >= max(hist[-25:-1]):
            size = 600
        if not size:
            continue
        notional = int(size * 10 ** quote_scale)
        cap = int(equity * 0.20)
        room = max_weight_bps * equity // 10000
        notional = min(notional, cap, room, cash)
        if notional >= 10 ** quote_scale:
            add({"side": "buy", "symbol": sym, "notional_quote_units": str(notional)})
            cash -= notional
            last_buy[sym] = seq
    return orders


def main():
    global quote_scale, symbols, warmup_bars, max_weight_bps
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            quote_scale = msg["capital"]["quote_scale"]
            symbols = {s["symbol"]: s for s in msg["symbols"]}
            warmup_bars = msg.get("warmup_bars", 0)
            max_weight_bps = msg.get("caps", {}).get("max_weight_bps", 2500)
        elif kind == "batch":
            orders = decide(msg)
            sys.stdout.write(json.dumps(
                {"type": "reply", "seq": msg["seq"], "orders": orders},
                separators=(",", ":")) + "\n")
            sys.stdout.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
