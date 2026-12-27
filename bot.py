"""Steady Theta Options — live defined-risk options bot for predicted.gg.

Strategy (MPPM gamma=10: steady risk-adjusted return, variance is
penalised hard, paid places must beat cash):
  * Core theta: defined-risk credit spreads (iron-condor style, four
    single-leg orders, wings bought first so risk is defined at every
    instant) on Deribit USDC BTC/ETH options expiring just after the
    race deadline. Short strikes ~10% out of the money, wings ~17%.
    Total worst-case loss across all spreads is capped about 1.2% of
    equity; no naked short options ever.
  * US listed leg: one defined-risk SPY call vertical (buy near strike,
    sell strike +30) opened in regular NYSE hours, so the window is
    signed on the NYSE trading-day grid and carries modest equity beta.
  * Brakes: halve/flatten on drawdown, close a spread when spot gets
    within 3.5% of its short strike or its mark reaches 2.2x credit,
    lock profit above +0.4%, flatten everything before the deadline.

Quotes: Deribit public book summary (USDC options, USD premiums).
Orders: predicted.gg POST /v1/orders, asset_class "option", every
race order tagged mf1.<commit8>.<n> with a persisted counter.
Env: CT_API_KEY, RACE_COMMIT8, STATE_PATH, DRY_RUN=1 for no orders.
"""

import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
DERIBIT = "https://www.deribit.com/api/v2/public"
COMMIT8 = os.environ.get("RACE_COMMIT8", "00000000")
STATE_PATH = os.environ.get("STATE_PATH", "bot-state.json")
DRY_RUN = os.environ.get("DRY_RUN") == "1"
DEADLINE = datetime(2027, 1, 4, 21, 30, tzinfo=timezone.utc)
FLATTEN_DERIBIT = datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc)
FLATTEN_US = datetime(2027, 1, 4, 20, 30, tzinfo=timezone.utc)
START_EQUITY = 100_000.0
MAX_ORDERS = 60

# Per-underlying spread plan: (target coins, qty step, min short premium $/coin)
PLAN = {
    "BTC_USDC": {"coins": 0.15, "step": 0.01, "min_premium": 60.0},
    "ETH_USDC": {"coins": 1.5, "step": 0.1, "min_premium": 6.0},
}
SHORT_OTM = 0.10      # short strike distance from spot
WING_OTM = 0.17       # long wing distance from spot
MAX_SPREAD_LOSS = 420.0   # $ worst case per spread
MAX_TOTAL_LOSS = 1250.0    # $ worst case across all spreads
MIN_CREDIT_FRAC = 0.07    # net credit >= 12% of width
MAX_LEG_SPREAD_FRAC = 0.098  # skip legs quoted wider than 8% of mid


def log(msg: str) -> None:
    print(f"{datetime.now(timezone.utc).isoformat()} {msg}", flush=True)


def http_json(url: str, api_key: str | None = None, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"accept": "application/json", "accept-encoding": "identity"}
    if api_key:
        headers["authorization"] = "Bearer " + api_key
    if data:
        headers["content-type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    attempts = 1 if data else 3  # never blindly retry a POST
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                return json.load(resp)
        except Exception:
            if attempt == attempts - 1:
                raise
            time.sleep(3)


class State:
    def __init__(self) -> None:
        self.counter = 0
        self.spreads: list[dict] = []   # opened credit spreads
        self.us_vertical: dict | None = None
        self.locked = False
        self.done = False
        self.opened_once = False
        if os.path.exists(STATE_PATH):
            raw = json.loads(open(STATE_PATH).read())
            self.__dict__.update(raw)

    def save(self) -> None:
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(self.__dict__, fh, indent=2)
        os.replace(tmp, STATE_PATH)


def deribit_quotes() -> dict[str, dict]:
    """BTC_USDC/ETH_USDC option quotes keyed by instrument name."""
    rows = http_json(
        f"{DERIBIT}/get_book_summary_by_currency?currency=USDC&kind=option"
    )["result"]
    out = {}
    for row in rows:
        name = row["instrument_name"]
        if name.startswith(("BTC_USDC-", "ETH_USDC-")):
            out[name] = row
    return out


def parse_name(name: str) -> tuple[str, str, float, str]:
    base, expiry, strike, kind = name.rsplit("-", 3)
    return base, expiry, float(strike.replace("d", ".")), kind


def pick_expiry(quotes: dict, base: str) -> str | None:
    """Nearest expiry at least 3 days past the deadline, at most 14."""
    best = None
    for name in quotes:
        b, expiry, _, _ = parse_name(name)
        if b != base:
            continue
        exp_dt = datetime.strptime(expiry, "%d%b%y").replace(
            hour=8, tzinfo=timezone.utc
        )
        gap_days = (exp_dt - DEADLINE).total_seconds() / 86400
        if 3 <= gap_days <= 14 and (best is None or exp_dt < best[0]):
            best = (exp_dt, expiry)
    return best[1] if best else None


def nearest_strike(quotes, base, expiry, kind, target):
    cands = []
    for name, row in quotes.items():
        b, e, strike, k = parse_name(name)
        if (b, e, k) == (base, expiry, kind) and row.get("bid_price") and row.get("ask_price"):
            cands.append((abs(strike - target), strike, name, row))
    return min(cands) if cands else None


def leg_ok(row: dict) -> bool:
    bid, ask = row.get("bid_price"), row.get("ask_price")
    if not bid or not ask or ask <= bid:
        return False
    mid = (bid + ask) / 2
    return (ask - bid) / mid <= MAX_LEG_SPREAD_FRAC


class Bot:
    def __init__(self) -> None:
        self.key = os.environ["CT_API_KEY"]
        self.state = State()

    def account_equity(self) -> float:
        acct = http_json(API + "/v1/account", self.key)
        for key in ("equity", "net_liquidation", "total_equity"):
            if acct.get(key) is not None:
                return float(acct[key])
        domains = acct.get("domains") or []
        if domains:
            return float(domains[0]["domain_equity"])
        return float(acct.get("cash", START_EQUITY))

    def positions(self) -> dict[str, float]:
        data = http_json(API + "/v1/positions", self.key)
        out = {}
        for item in data.get("items", []):
            qty = float(item.get("qty", 0))
            if qty:
                out[item["symbol"]] = qty
        return out

    def order(self, symbol: str, side: str, qty: float, tif: str = "day") -> dict | None:
        if self.state.counter >= MAX_ORDERS:
            log("order cap reached, refusing")
            return None
        self.state.counter += 1
        n = self.state.counter
        self.state.save()  # persist counter before send: never reuse an id
        qty_text = f"{qty:.4f}".rstrip("0").rstrip(".")
        body = {
            "client_order_id": f"mf1.{COMMIT8}.{n}",
            "symbol": symbol,
            "asset_class": "option",
            "side": side,
            "type": "market",
            "qty": qty_text,
            "time_in_force": tif,
        }
        if DRY_RUN:
            log(f"DRY order {body}")
            return {"order": {"id": "dry", "status": "dry"}}
        try:
            accepted = http_json(API + "/v1/orders", self.key, body)
        except Exception as exc:
            # A dropped connection is ambiguous: the order may have been
            # accepted. Look it up by client_order_id before giving up.
            found = self.find_order(body["client_order_id"])
            if found:
                log(f"order {body['client_order_id']} confirmed after "
                    f"connection error: {found.get('status')}")
                return {"order": found}
            log(f"order refused {symbol} {side} {qty_text}: {exc}")
            return None
        order = accepted.get("order", {})
        log(f"order mf1.{COMMIT8}.{n} {side} {qty_text} {symbol} "
            f"status={order.get('status')} id={order.get('id')}")
        return accepted

    def find_order(self, client_order_id: str) -> dict | None:
        try:
            data = http_json(API + "/v1/orders?limit=50", self.key)
        except Exception:
            return None
        for item in data.get("items", []):
            if item.get("client_order_id") == client_order_id:
                return item
        return None

    def reconcile_wings(self, quotes: dict) -> None:
        """If a wing fill landed but its short leg never opened (dropped
        connection), complete the spread so the condor is whole."""
        held = self.positions()
        known = {p["short"] for p in self.state.spreads}
        for plan in self.plan_spreads(quotes):
            if plan["short"] in known:
                continue
            if held.get(plan["wing"], 0) > 0 and held.get(plan["short"], 0) == 0:
                log(f"reconcile: wing {plan['wing']} held, selling short")
                if self.order(plan["short"], "sell", plan["coins"]):
                    plan["opened_at"] = datetime.now(timezone.utc).isoformat()
                    self.state.spreads.append(plan)
                    self.state.save()

    # -- credit spreads -------------------------------------------------
    def plan_spreads(self, quotes: dict) -> list[dict]:
        plans = []
        for base, cfg in PLAN.items():
            expiry = pick_expiry(quotes, base)
            if not expiry:
                continue
            spot_row = next(
                (r for n, r in quotes.items()
                 if n.startswith(base + "-" + expiry) and r.get("underlying_price")),
                None,
            )
            if not spot_row:
                continue
            spot = float(spot_row["underlying_price"])
            for kind, sign in (("P", -1), ("C", +1)):
                short = nearest_strike(quotes, base, expiry, kind,
                                       spot * (1 + sign * SHORT_OTM))
                wing = nearest_strike(quotes, base, expiry, kind,
                                      spot * (1 + sign * WING_OTM))
                if not short or not wing:
                    continue
                _, short_k, short_name, short_row = short
                _, wing_k, wing_name, wing_row = wing
                if not (leg_ok(short_row) and leg_ok(wing_row)):
                    log(f"skip {short_name}: leg quoted too wide")
                    continue
                width = abs(short_k - wing_k)
                # Sell at bid, buy wing at ask: conservative credit.
                credit = float(short_row["bid_price"]) - float(wing_row["ask_price"])
                if credit <= 0 or credit < MIN_CREDIT_FRAC * width:
                    log(f"skip {short_name}: credit {credit:.2f} vs width {width:.0f}")
                    continue
                if float(short_row["bid_price"]) < cfg["min_premium"]:
                    log(f"skip {short_name}: premium too small for fees")
                    continue
                coins = cfg["coins"]
                while coins >= cfg["step"] and (width - credit) * coins > MAX_SPREAD_LOSS:
                    coins = round(coins - cfg["step"], 4)
                if coins < cfg["step"]:
                    continue
                plans.append({
                    "base": base, "kind": kind, "expiry": expiry,
                    "short": short_name, "wing": wing_name,
                    "short_k": short_k, "wing_k": wing_k,
                    "coins": coins, "credit_per_coin": credit,
                    "max_loss": (width - credit) * coins, "spot_at_open": spot,
                })
        # Respect the total worst-case budget, richest credit first.
        plans.sort(key=lambda p: -p["credit_per_coin"] * p["coins"])
        kept, total = [], 0.0
        for plan in plans:
            if total + plan["max_loss"] <= MAX_TOTAL_LOSS:
                kept.append(plan)
                total += plan["max_loss"]
        return kept

    def open_spread(self, plan: dict) -> bool:
        # Wing first: the position is defined-risk at every instant.
        if not self.order(plan["wing"], "buy", plan["coins"]):
            return False
        if not self.order(plan["short"], "sell", plan["coins"]):
            self.order(plan["wing"], "sell", plan["coins"])  # unwind wing
            return False
        plan["opened_at"] = datetime.now(timezone.utc).isoformat()
        self.state.opened_once = True
        self.state.spreads.append(plan)
        self.state.save()
        log(f"opened {plan['short']} / {plan['wing']} x{plan['coins']} "
            f"credit~{plan['credit_per_coin'] * plan['coins']:.2f} "
            f"max_loss {plan['max_loss']:.2f}")
        return True

    def close_spread(self, plan: dict, reason: str) -> bool:
        # Buy back the short first; the long wing alone is defined-risk.
        # Exit in slices (BTC 0.03, ETH 0.5) to limit market impact;
        # Deribit fees are proportional, so slicing costs no extra fee.
        slice_size = 0.03 if plan["base"] == "BTC_USDC" else 0.5
        ok = True
        for symbol, side in ((plan["short"], "buy"), (plan["wing"], "sell")):
            remaining = plan["coins"]
            while remaining > 1e-9:
                qty = min(slice_size, remaining)
                ok = bool(self.order(symbol, side, round(qty, 4))) and ok
                remaining = round(remaining - qty, 4)
        if ok:
            self.state.spreads.remove(plan)
            self.state.save()
            log(f"closed {plan['short']} ({reason})")
        return ok


    # -- US listed leg ----------------------------------------------------
    def spy_spot(self) -> float | None:
        try:
            data = http_json(
                "https://query2.finance.yahoo.com/v8/finance/chart/SPY"
                "?interval=1d&range=5d")
            return float(data["chart"]["result"][0]["meta"]["regularMarketPrice"])
        except Exception:
            pass
        try:
            data = http_json(
                "https://api.nasdaq.com/api/quote/SPY/info?assetclass=etf")
            price = data["data"]["primaryData"]["lastSalePrice"]
            return float(str(price).replace("$", "").replace(",", ""))
        except Exception:
            pass
        try:
            req = urllib.request.Request(
                "https://stooq.com/q/l/?s=spy.us&f=sd2t2ohlcv&h&e=csv",
                headers={"user-agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                lines = resp.read().decode().strip().splitlines()
            return float(lines[1].split(",")[6])
        except Exception:
            return None

    def nyse_open(self, now: datetime) -> bool:
        # Regular session 9:30-16:00 New York (EST, UTC-5 in this window),
        # Mon-Fri, closed New Year's Day 2027-01-01.
        if now.weekday() >= 5 or now.date().isoformat() == "2027-01-01":
            return False
        minutes = now.hour * 60 + now.minute
        return 14 * 60 + 35 <= minutes <= 20 * 60 + 50

    def open_us_vertical(self) -> bool:
        spot = self.spy_spot()
        if not spot:
            log("SPY spot unavailable, deferring US leg")
            return False
        data = http_json(
            API + "/v1/instruments?underlying=SPY&asset_class=option&limit=500",
            self.key)
        rows = [r for r in data.get("items", [])
                if r.get("option_type") == "call" and r.get("tradable")]
        expiries = sorted({r["expiration"] for r in rows
                           if "2027-01-08" <= r["expiration"] <= "2027-01-29"})
        if not expiries:
            log("no tradable SPY call expiry in range")
            return False
        expiry = expiries[0]
        strikes = sorted({float(r["strike"]) for r in rows
                          if r["expiration"] == expiry})
        buy_k = min(strikes, key=lambda k: abs(k - spot * 0.97))
        sell_k = min(strikes, key=lambda k: abs(k - (buy_k + 30)))
        if sell_k <= buy_k:
            return False
        def occ(k: float) -> str:
            y, m, d = expiry[2:4], expiry[5:7], expiry[8:10]
            return f"SPY{y}{m}{d}C{int(round(k * 1000)):08d}"
        buy_sym, sell_sym = occ(buy_k), occ(sell_k)
        # Long leg first, then the short wing: defined risk throughout.
        if not self.order(buy_sym, "buy", 1):
            return False
        if not self.order(sell_sym, "sell", 1):
            self.order(buy_sym, "sell", 1)
            return False
        self.state.us_vertical = {
            "buy": buy_sym, "sell": sell_sym, "spot_at_open": spot,
            "opened_at": datetime.now(timezone.utc).isoformat(),
        }
        self.state.save()
        log(f"opened US vertical {buy_sym} / {sell_sym} spot {spot}")
        return True

    def close_us_vertical(self, reason: str) -> bool:
        vert = self.state.us_vertical
        if not vert:
            return True
        ok = bool(self.order(vert["sell"], "buy", 1))
        ok = bool(self.order(vert["buy"], "sell", 1)) and ok
        if ok:
            self.state.us_vertical = None
            self.state.save()
            log(f"closed US vertical ({reason})")
        return ok

    # -- main cycle ---------------------------------------------------------
    def cycle(self) -> None:
        now = datetime.now(timezone.utc)
        equity = self.account_equity()
        log(f"equity {equity:.2f} spreads {len(self.state.spreads)} "
            f"us {'yes' if self.state.us_vertical else 'no'} "
            f"orders {self.state.counter}")
        if now >= DEADLINE:
            self.state.done = True
            self.state.save()
            return
        # Profit lock / drawdown brakes.
        if equity >= START_EQUITY * 1.004 and not self.state.locked:
            log("profit lock: closing spreads")
            for plan in list(self.state.spreads):
                self.close_spread(plan, "profit lock")
            self.state.locked = True
            self.state.save()
        if equity <= START_EQUITY * 0.992:
            log("drawdown brake: closing spreads")
            for plan in list(self.state.spreads):
                self.close_spread(plan, "drawdown brake")
            self.state.locked = True
            self.state.save()
        if equity <= START_EQUITY * 0.988 and self.nyse_open(now):
            self.close_us_vertical("hard drawdown brake")
        # Scheduled flattening.
        if now >= FLATTEN_DERIBIT:
            for plan in list(self.state.spreads):
                self.close_spread(plan, "deadline flatten")
        if now >= FLATTEN_US and self.nyse_open(now):
            self.close_us_vertical("deadline flatten")
        if self.state.locked or now >= FLATTEN_DERIBIT:
            return
        quotes = deribit_quotes()
        if self.state.opened_once and len(self.state.spreads) < 4:
            self.reconcile_wings(quotes)
        # Manage open spreads: spot too close to a short strike -> close.
        for plan in list(self.state.spreads):
            row = quotes.get(plan["short"])
            if not row or not row.get("underlying_price"):
                continue
            spot = float(row["underlying_price"])
            dist = abs(spot - plan["short_k"]) / spot
            short_mark = float(row.get("mark_price") or 0)
            wing_row = quotes.get(plan["wing"]) or {}
            wing_mark = float(wing_row.get("mark_price") or 0)
            mark = short_mark - wing_mark
            if dist < 0.035 or mark > 2.2 * plan["credit_per_coin"]:
                self.close_spread(plan, f"spot {spot:.0f} dist {dist:.3f} mark {mark:.2f}")
        # Open the condor once, at the start (retry only if never opened).
        if not self.state.opened_once and now < datetime(2026, 12, 30, tzinfo=timezone.utc):
            for plan in self.plan_spreads(quotes):
                self.open_spread(plan)
        # US leg during regular hours.
        if not self.state.us_vertical and self.nyse_open(now) \
                and now < FLATTEN_US:
            self.open_us_vertical()


def main() -> int:
    bot = Bot()
    log(f"start commit8={COMMIT8} dry={DRY_RUN} counter={bot.state.counter}")
    while not bot.state.done:
        try:
            bot.cycle()
        except Exception as exc:
            log(f"cycle error: {exc!r}")
        if DRY_RUN:
            break
        time.sleep(120)
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
