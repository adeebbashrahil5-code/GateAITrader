import json
import os
from datetime import datetime, timedelta, timezone
import requests

DATA_FILE = os.path.join("data", "paper_portfolio.json")
BINANCE_PRICE_URL = "https://" + "data-api.binance.vision/api/v3/ticker/price"

INITIAL_BALANCE = 150.0     # رأس المال الأساسي
MAX_OPEN_TRADES = 5         # توزيع المحفظة على 5 عملات كحد أقصى
FEE_RATE = 0.001            # عمولة Binance (0.1%)
TAKE_PROFIT_PCT = 0.04      # نقطة تفعيل الوقف المتحرك (+4%)
STOP_LOSS_PCT = 0.025       # وقف خسارة مرن (-2.5%)
TRAILING_DROP_PCT = 0.015   # يبيع إذا ارتد السعر 1.5% من أعلى قمة بعد تفعيل الربح
BREAKEVEN_TRIGGER = 0.02    # يرفع وقف الخسارة لنقطة الدخول بمجرد وصول الربح إلى +2%
COOLDOWN_HOURS = 6          # منع إعادة شراء نفس العملة قبل مرور 6 ساعات من بيعها
MAX_STAGNANT_HOURS = 12     # إغلاق الصفقة الراكدة تلقائياً بعد 12 ساعة

class PaperTrader:
    def __init__(self):
        os.makedirs("data", exist_ok=True)
        self.portfolio = self.load_portfolio()

    def load_portfolio(self):
        if os.path.exists(DATA_FILE):
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if "saved_profits" not in data:
                    data["saved_profits"] = 0.0
                    self.save_portfolio(data)
                return data
        initial_data = {
            "initial_balance": INITIAL_BALANCE,
            "usdt_balance": INITIAL_BALANCE,
            "saved_profits": 0.0,
            "open_positions": {},
            "trade_history": []
        }
        self.save_portfolio(initial_data)
        return initial_data

    def save_portfolio(self, data=None):
        if data is None:
            data = self.portfolio
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4, ensure_ascii=False)

    def get_live_prices(self):
        try:
            res = requests.get(BINANCE_PRICE_URL, timeout=15)
            res.raise_for_status()
            return {item["symbol"]: float(item["price"]) for item in res.json()}
        except Exception as e:
            print("Error fetching Binance live prices:", e)
            return {}

    def is_in_cooldown(self, pair):
        now = datetime.now(timezone.utc)
        clean_pair = pair.replace("_", "")
        for trade in reversed(self.portfolio["trade_history"]):
            if trade.get("pair", "").replace("_", "") == clean_pair:
                try:
                    exit_dt = datetime.strptime(trade["exit_time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                    if now - exit_dt < timedelta(hours=COOLDOWN_HOURS):
                        return True
                except Exception:
                    pass
                break
        return False

    def buy(self, pair, price, reason="AI Signal"):
        if pair in self.portfolio["open_positions"]:
            return False

        if self.is_in_cooldown(pair):
            print(f"[COOLDOWN] Skipping {pair} (traded within last {COOLDOWN_HOURS}h).")
            return False

        open_count = len(self.portfolio["open_positions"])
        if open_count >= MAX_OPEN_TRADES:
            return False

        remaining_slots = MAX_OPEN_TRADES - open_count
        trade_amount = round(self.portfolio["usdt_balance"] / remaining_slots, 2)

        if trade_amount < 5.0:
            return False

        fee = trade_amount * FEE_RATE
        net_usdt = trade_amount - fee
        coins_bought = net_usdt / price

        self.portfolio["usdt_balance"] = round(self.portfolio["usdt_balance"] - trade_amount, 4)
        self.portfolio["open_positions"][pair] = {
            "entry_price": price,
            "highest_price": price,
            "amount_coins": coins_bought,
            "invested_usdt": trade_amount,
            "take_profit": price * (1 + TAKE_PROFIT_PCT),
            "stop_loss": price * (1 - STOP_LOSS_PCT),
            "trailing_active": False,
            "entry_time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            "reason": reason
        }
        self.save_portfolio()
        print(f"[BUY] {pair} @ {price} | Amount: {trade_amount} USDT | {reason}")
        return True

    def check_positions(self):
        if not self.portfolio["open_positions"]:
            print("No open positions currently.")
            return

        prices = self.get_live_prices()
        if not prices:
            return

        to_close = []
        updated = False
        now = datetime.now(timezone.utc)

        for pair, pos in self.portfolio["open_positions"].items():
            lookup_symbol = pair.replace("_", "")
            curr = prices.get(lookup_symbol)
            if not curr:
                continue

            entry = pos["entry_price"]
            highest = pos.get("highest_price", entry)
            pnl_pct = ((curr - entry) / entry) * 100

            if curr > highest:
                pos["highest_price"] = curr
                highest = curr
                updated = True

            if pnl_pct >= (BREAKEVEN_TRIGGER * 100) and pos["stop_loss"] < entry * 1.005:
                pos["stop_loss"] = round(entry * 1.005, 8)
                updated = True
                print(f"[SAFE] {pair} moved Stop Loss to Break-Even (+0.5%)")

            if curr >= pos["take_profit"] and not pos.get("trailing_active", False):
                pos["trailing_active"] = True
                updated = True
                print(f"[TRAILING ON] {pair} reached +4%! Trailing stop activated.")

            if pos.get("trailing_active", False):
                trailing_stop = highest * (1 - TRAILING_DROP_PCT)
                if trailing_stop > pos["stop_loss"]:
                    pos["stop_loss"] = round(trailing_stop, 8)
                    updated = True

            is_stagnant = False
            try:
                entry_dt = datetime.strptime(pos["entry_time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                if (now - entry_dt) >= timedelta(hours=MAX_STAGNANT_HOURS) and pnl_pct < 1.0:
                    is_stagnant = True
            except Exception:
                pass

            if curr <= pos["stop_loss"]:
                reason = "TRAILING PROFIT" if pos.get("trailing_active", False) or curr > entry else "STOP LOSS"
                to_close.append((pair, curr, reason))
            elif is_stagnant:
                to_close.append((pair, curr, "TIME STOP (STAGNANT)"))
            else:
                mode = "TRAILING" if pos.get("trailing_active", False) else "HOLD"
                print(f"[{mode}] {pair} | Entry: {entry} | Current: {curr} | PnL: {pnl_pct:+.2f}% | SL: {pos['stop_loss']}")

        if updated:
            self.save_portfolio()

        for pair, close_price, reason in to_close:
            self.sell(pair, close_price, reason)

    def sell(self, pair, price, reason):
        pos = self.portfolio["open_positions"].pop(pair, None)
        if not pos:
            return
        gross_usdt = pos["amount_coins"] * price
        net_usdt = gross_usdt * (1 - FEE_RATE)
        profit_usdt = net_usdt - pos["invested_usdt"]
        profit_pct = (profit_usdt / pos["invested_usdt"]) * 100

        # عزل الفائدة في الخزنة المستقلة وعدم المتاجرة بها
        if profit_usdt > 0:
            self.portfolio["saved_profits"] = round(self.portfolio["saved_profits"] + profit_usdt, 4)
            self.portfolio["usdt_balance"] = round(self.portfolio["usdt_balance"] + pos["invested_usdt"], 4)
        else:
            self.portfolio["usdt_balance"] = round(self.portfolio["usdt_balance"] + net_usdt, 4)

        self.portfolio["trade_history"].append({
            "pair": pair,
            "entry_price": pos["entry_price"],
            "exit_price": price,
            "invested_usdt": pos["invested_usdt"],
            "returned_usdt": round(net_usdt, 4),
            "profit_usdt": round(profit_usdt, 4),
            "profit_pct": round(profit_pct, 2),
            "entry_time": pos["entry_time"],
            "exit_time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            "reason": reason
        })
        self.save_portfolio()
        print(f"[SELL] {pair} @ {price} | {reason} | Net Profit: {profit_usdt:+.2f} USDT ({profit_pct:+.2f}%)")

    def print_summary(self):
        prices = self.get_live_prices()
        open_val = sum(
            pos["amount_coins"] * prices.get(pair.replace("_", ""), pos["entry_price"])
            for pair, pos in self.portfolio["open_positions"].items()
        )
        saved_profits = self.portfolio.get("saved_profits", 0.0)
        total_eq = self.portfolio["usdt_balance"] + open_val + saved_profits
        total_pnl = total_eq - self.portfolio["initial_balance"]

        print("\n========================================")
        print(" BINANCE PAPER PORTFOLIO SUMMARY")
        print("========================================")
        print(f"Available Cash (Trading) : {self.portfolio['usdt_balance']:.2f} USDT")
        print(f"Open Positions Value     : {open_val:.2f} USDT")
        print(f"Saved Profits (Vault)    : {saved_profits:.2f} USDT")
        print(f"Total Portfolio Value    : {total_eq:.2f} USDT ({total_pnl:+.2f} USDT)")
        print(f"Open Trades              : {len(self.portfolio['open_positions'])} / {MAX_OPEN_TRADES}")
        print(f"Closed Trades            : {len(self.portfolio['trade_history'])}")
        print("========================================\n")
