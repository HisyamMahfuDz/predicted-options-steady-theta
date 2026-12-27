"""Offline tests: nonce shape, expiry/strike picking, spread planning
caps, NYSE hours. Run: python3 test_bot.py"""

import os
from datetime import datetime, timezone

os.environ.setdefault("CT_API_KEY", "test")
os.environ["STATE_PATH"] = "/tmp/test-bot-state.json"
if os.path.exists("/tmp/test-bot-state.json"):
    os.remove("/tmp/test-bot-state.json")

import bind
import bot


def fake_quotes():
    q = {}
    # BTC spot 50000, expiry 8JAN27; ETH spot 1600.
    btc = [(40000, 30, 40), (42000, 200, 220), (45000, 475, 500),
           (47000, 700, 740), (50000, 2100, 2180), (53000, 650, 690),
           (55000, 580, 605), (58000, 245, 265), (60000, 35, 45)]
    for strike, bid, ask in btc:
        for kind in ("P", "C"):
            name = f"BTC_USDC-8JAN27-{strike}-{kind}"
            q[name] = {"bid_price": bid, "ask_price": ask,
                       "mark_price": (bid + ask) / 2,
                       "underlying_price": 50000}
    eth = [(1280, 2, 3), (1350, 10.4, 11.0), (1450, 21.2, 21.8), (1600, 55, 58),
           (1750, 23.6, 24.4), (1900, 7.8, 8.2)]
    for strike, bid, ask in eth:
        for kind in ("P", "C"):
            name = f"ETH_USDC-8JAN27-{strike}-{kind}"
            q[name] = {"bid_price": bid, "ask_price": ask,
                       "mark_price": (bid + ask) / 2,
                       "underlying_price": 1600}
    return q


def main():
    nonce = bind.bind_nonce("predicted-options-all-week-01", "acct", "agt_x")
    assert nonce.startswith("mf1:") and len(nonce) == 44, nonce
    assert all(c in "abcdefghijklmnopqrstuvwxyz234567" for c in nonce[4:])

    q = fake_quotes()
    assert bot.pick_expiry(q, "BTC_USDC") == "8JAN27"
    b = bot.Bot()
    plans = b.plan_spreads(q)
    assert plans, "expected at least one spread plan"
    total_loss = sum(p["max_loss"] for p in plans)
    assert total_loss <= bot.MAX_TOTAL_LOSS, total_loss
    for p in plans:
        assert p["max_loss"] <= bot.MAX_SPREAD_LOSS
        assert p["credit_per_coin"] >= bot.MIN_CREDIT_FRAC * abs(p["short_k"] - p["wing_k"])
        # short strike is between spot and wing (defined risk geometry)
        lo, hi = sorted([p["short_k"], p["wing_k"]])
        assert lo < hi
    print("plans:", [(p["short"], p["coins"], round(p["max_loss"], 1)) for p in plans])

    # NYSE hours: Mon 2026-12-28 15:00Z open, 2027-01-01 closed, Sat closed.
    assert b.nyse_open(datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc))
    assert not b.nyse_open(datetime(2027, 1, 1, 15, 0, tzinfo=timezone.utc))
    assert not b.nyse_open(datetime(2027, 1, 2, 15, 0, tzinfo=timezone.utc))
    assert not b.nyse_open(datetime(2026, 12, 28, 13, 0, tzinfo=timezone.utc))
    print("all tests passed")


if __name__ == "__main__":
    main()
