import json
import math
import os
import time
from datetime import datetime, timedelta, timezone
from binance.client import Client
from binance.exceptions import BinanceAPIException



DATA_FILE = os.path.join("data", "paper_portfolio.json")

MAX_OPEN_TRADES = 4
TAKE_PROFIT_PCT = 0.04
STOP_LOSS_PCT = 0.025
TRAILING_DROP_PCT = 0.015
BREAKEVEN_TRIGGER = 0.02
COOLDOWN_HOURS = 6
MAX_STAGNANT_HOURS = 12
MIN_TRADE_USDT = 11.0


class BinanceLiveTrader:
    def __init__(self):
        os.makedirs("data", exist_ok=True)
        api_key = os.environ.get("BINANCE_API_KEY", "").strip()
        secret_key = os.environ.get("BINANCE_SECRET_KEY", "").strip()

        if not api_key or not secret_key:
            raise ValueError("Missing BINANCE_API_KEY or BINANCE_SECRET_KEY in environment variables.")

        self.client = Client(api_key, secret_key)
        self.client.timestamp_offset = self.client.get_server_time()['serverTime'] - int(time.time() * 1000)
        self.symbol_filters = {}
        self.portfolio = self.load_portfolio()
        self.sync_usdt_balance()

    def load_portfolio(self):
        if os.path.exists(DATA_FILE):
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if "saved_profits" not in data:
                    data["saved_profits"] = 0.0
                return data
        initial_data = {
            "initial_balance": 0.0,
            "usdt_balance": 0.0,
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

    def get_real_usdt_balance(self):
        try:
            bal = self.client.get_asset_balance(asset="USDT")
            return float(bal["free"]) if bal else 0.0
        except BinanceAPIException as e:
            print(f"[BINANCE ERROR] Failed to fetch USDT balance: {e.message}")
            return 0.0

    def sync_usdt_balance(self):
        real_free_usdt = self.get_real_usdt_balance()
        saved_profits = self.portfolio.get("saved_profits", 0.0)
        tradable_usdt = max(0.0, round(real_free_usdt - saved_profits, 4))
        self.portfolio["usdt_balance"] = tradable_usdt

        if self.portfolio.get("initial_balance", 0.0) == 0.0 and real_free_usdt > 0 and not self.portfolio["open_positions"]:
            self.portfolio["initial_balance"] = round(real_free_usdt, 2)

        self.save_portfolio()
        return tradable_usdt

    def get_live_prices(self):
        try:
            tickers = self.client.get_all_tickers()
            return {item["symbol"]: float(item["price"]) for item in tickers}
        except Exception as e:
            print("[BINANCE ERROR] Failed to fetch live prices:", e)
            return {}

    def get_symbol_rules(self, symbol):
        if symbol not in self.symbol_filters:
            info = self.client.get_symbol_info(symbol)
            rules = {"stepSize": 0.0001, "tickSize": 0.0001}
            for f in info["filters"]:
                if f["filterType"] == "LOT_SIZE":
                    rules["stepSize"] = float(f["stepSize"])
                elif f["filterType"] == "PRICE_FILTER":
                    rules["tickSize"] = float(f["tickSize"])
            self.symbol_filters[symbol] = rules
        return self.symbol_filters[symbol]

    def format_value(self, value, step):
        precision = int(round(-math.log(step, 10), 0))
        formatted = math.floor(value / step) * step
        return round(formatted, precision) if precision > 0 else int(formatted)

    def place_server_stoploss(self, symbol, qty, stop_price):
        try:
            rules = self.get_symbol_rules(symbol)
            clean_qty = self.format_value(qty, rules["stepSize"])
            clean_stop = self.format_value(stop_price, rules["tickSize"])
            clean_limit = self.format_value(stop_price * 0.995, rules["tickSize"])

            if clean_qty <= 0 or (clean_qty * clean_limit) < 10.0:
                return None

            order = self.client.create_order(
                symbol=symbol,
                side=Client.SIDE_SELL,
                type=Client.ORDER_TYPE_STOP_LOSS_LIMIT,
                timeInForce=Client.TIME_IN_FORCE_GTC,
                quantity=clean_qty,
                price=str(clean_limit),
                stopPrice=str(clean_stop)
            )
            print(f"[SERVER SL SET] {symbol} StopPrice: {clean_stop}")
            return order.get("orderId")
        except BinanceAPIException as e:
            print(f"[WARN] Could not set server SL for {symbol}: {e.message}")
            return None

    def cancel_open_orders(self, symbol):
        try:
            open_orders = self.client.get_open_orders(symbol=symbol)
            for o in open_orders:
                self.client.cancel_order(symbol=symbol, orderId=o["orderId"])
        except Exception:
            pass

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
        symbol = pair.replace("_", "").upper()
        if symbol in self.portfolio["open_positions"]:
            return False

        if self.is_in_cooldown(symbol):
            print(f"[COOLDOWN] Skipping {symbol} (traded within last {COOLDOWN_HOURS}h).")
            return False

        open_count = len(self.portfolio["open_positions"])
        if open_count >= MAX_OPEN_TRADES:
            return False

        tradable_usdt = self.sync_usdt_balance()
        if tradable_usdt < MIN_TRADE_USDT:
            print(f"[WAITING DEPOSIT] Tradable USDT is {tradable_usdt:.2f} (Min required: {MIN_TRADE_USDT} USDT).")
            return False

        remaining_slots = MAX_OPEN_TRADES - open_count
        trade_amount = round(tradable_usdt / remaining_slots, 2)
        if trade_amount < MIN_TRADE_USDT:
            trade_amount = round(tradable_usdt, 2)

        rules = self.get_symbol_rules(symbol)
        clean_qty = self.format_value(trade_amount / price, rules["stepSize"])

        if clean_qty <= 0 or (clean_qty * price) < 10.0:
            return False

        try:
            print(f"[SENDING REAL BUY] {symbol} | Qty: {clean_qty} | Est: ~{trade_amount} USDT...")
            order = self.client.order_market_buy(symbol=symbol, quantity=clean_qty)

            executed_qty = float(order.get("executedQty", clean_qty))
            cummulative_quote = float(order.get("cummulativeQuoteQty", trade_amount))
            actual_entry_price = (cummulative_quote / executed_qty) if executed_qty > 0 else price

            base_asset = symbol[:-4]
            for fill in order.get("fills", []):
                if fill.get("commissionAsset") == base_asset:
                    executed_qty -= float(fill.get("commission", 0))

            stop_loss_price = round(actual_entry_price * (1 - STOP_LOSS_PCT), 8)
            sl_order_id = self.place_server_stoploss(symbol, executed_qty, stop_loss_price)

            self.portfolio["open_positions"][symbol] = {
                "entry_price": round(actual_entry_price, 8),
                "highest_price": round(actual_entry_price, 8),
                "amount_coins": executed_qty,
                "invested_usdt": round(cummulative_quote, 4),
                "take_profit": round(actual_entry_price * (1 + TAKE_PROFIT_PCT), 8),
                "stop_loss": stop_loss_price,
                "sl_order_id": sl_order_id,
                "trailing_active": False,
                "entry_time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                "reason": reason
            }
            self.sync_usdt_balance()
            print(f"[REAL BUY EXECUTED] {symbol} @ {actual_entry_price:.6f} | Spent: {cummulative_quote:.2f} USDT")
            return True

        except BinanceAPIException as e:
            print(f"[BINANCE BUY FAILED] {symbol}: {e.message}")
            return False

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

        for symbol, pos in list(self.portfolio["open_positions"].items()):
            base_asset = symbol[:-4]
            try:
                asset_bal = self.client.get_asset_balance(asset=base_asset)
                free_bal = float(asset_bal["free"]) if asset_bal else 0.0
                locked_bal = float(asset_bal["locked"]) if asset_bal else 0.0
                total_coin_bal = free_bal + locked_bal

                if (total_coin_bal * prices.get(symbol, pos["entry_price"])) < 3.0:
                    exit_p = pos["stop_loss"]
                    returned_usdt = pos["amount_coins"] * exit_p
                    profit_usdt = returned_usdt - pos["invested_usdt"]
                    profit_pct = (profit_usdt / pos["invested_usdt"]) * 100
                    reason = "SERVER TRAILING SL" if exit_p > pos["entry_price"] else "SERVER STOP LOSS"

                    if profit_usdt > 0:
                        self.portfolio["saved_profits"] = round(self.portfolio["saved_profits"] + profit_usdt, 4)

                    self.portfolio["open_positions"].pop(symbol, None)
                    self.portfolio["trade_history"].append({
                        "pair": symbol,
                        "entry_price": pos["entry_price"],
                        "exit_price": exit_p,
                        "invested_usdt": pos["invested_usdt"],
                        "returned_usdt": round(returned_usdt, 4),
                        "profit_usdt": round(profit_usdt, 4),
                        "profit_pct": round(profit_pct, 2),
                        "entry_time": pos["entry_time"],
                        "exit_time": now.strftime("%Y-%m-%d %H:%M:%S"),
                        "reason": reason
                    })
                    updated = True
                    print(f"[AUTO-CLOSED BY BINANCE] {symbol} | {reason} | Net: {profit_usdt:+.2f} USDT")
                    continue
            except Exception:
                pass
            curr = prices.get(symbol)
            if not curr:
                continue

            entry = pos["entry_price"]
            highest = pos.get("highest_price", entry)
            pnl_pct = ((curr - entry) / entry) * 100
            sl_changed = False

            if curr > highest:
                pos["highest_price"] = curr
                highest = curr
                updated = True

            if pnl_pct >= (BREAKEVEN_TRIGGER * 100) and pos["stop_loss"] < entry * 1.005:
                pos["stop_loss"] = round(entry * 1.005, 8)
                updated = True
                sl_changed = True
                print(f"[SAFE] {symbol} moved Stop Loss to Break-Even (+0.5%)")

            if curr >= pos["take_profit"] and not pos.get("trailing_active", False):
                pos["trailing_active"] = True
                updated = True
                print(f"[TRAILING ON] {symbol} reached +4%! Trailing stop activated.")

            if pos.get("trailing_active", False):
                trailing_stop = highest * (1 - TRAILING_DROP_PCT)
                if trailing_stop > pos["stop_loss"]:
                    pos["stop_loss"] = round(trailing_stop, 8)
                    updated = True
                    sl_changed = True

            if sl_changed:
                self.cancel_open_orders(symbol)
                self.place_server_stoploss(symbol, pos["amount_coins"], pos["stop_loss"])

            is_stagnant = False
            try:
                entry_dt = datetime.strptime(pos["entry_time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                if (now - entry_dt) >= timedelta(hours=MAX_STAGNANT_HOURS) and pnl_pct < 1.0:
                    is_stagnant = True
            except Exception:
                pass

            if curr <= pos["stop_loss"]:
                reason = "TRAILING PROFIT" if pos.get("trailing_active", False) or curr > entry else "STOP LOSS"
                to_close.append((symbol, curr, reason))
            elif is_stagnant:
                to_close.append((symbol, curr, "TIME STOP (STAGNANT)"))
            else:
                mode = "TRAILING" if pos.get("trailing_active", False) else "HOLD"
                print(f"[{mode}] {symbol} | Entry: {entry} | Current: {curr} | PnL: {pnl_pct:+.2f}% | SL: {pos['stop_loss']}")

        if updated:
            self.save_portfolio()

        for symbol, close_price, reason in to_close:
            self.sell(symbol, close_price, reason)

    def sell(self, symbol, price, reason):
        pos = self.portfolio["open_positions"].get(symbol)
        if not pos:
            return

        self.cancel_open_orders(symbol)

        base_asset = symbol[:-4]
        try:
            asset_bal = self.client.get_asset_balance(asset=base_asset)
            actual_free = float(asset_bal["free"]) if asset_bal else 0.0
            rules = self.get_symbol_rules(symbol)
            clean_qty = self.format_value(min(pos["amount_coins"], actual_free), rules["stepSize"])

            if clean_qty <= 0:
                self.portfolio["open_positions"].pop(symbol, None)
                self.save_portfolio()
                return

            print(f"[SENDING REAL SELL] {symbol} | Qty: {clean_qty} | Reason: {reason}...")
            order = self.client.order_market_sell(symbol=symbol, quantity=clean_qty)

            executed_qty = float(order.get("executedQty", clean_qty))
            returned_usdt = float(order.get("cummulativeQuoteQty", clean_qty * price))
            actual_exit_price = (returned_usdt / executed_qty) if executed_qty > 0 else price

            profit_usdt = returned_usdt - pos["invested_usdt"]
            profit_pct = (profit_usdt / pos["invested_usdt"]) * 100

            if profit_usdt > 0:
                self.portfolio["saved_profits"] = round(self.portfolio["saved_profits"] + profit_usdt, 4)

            self.portfolio["open_positions"].pop(symbol, None)
            self.portfolio["trade_history"].append({
                "pair": symbol,
                "entry_price": pos["entry_price"],
                "exit_price": round(actual_exit_price, 8),
                "invested_usdt": pos["invested_usdt"],
                "returned_usdt": round(returned_usdt, 4),
                "profit_usdt": round(profit_usdt, 4),
                "profit_pct": round(profit_pct, 2),
                "entry_time": pos["entry_time"],
                "exit_time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                "reason": reason
            })
            self.sync_usdt_balance()
            print(f"[REAL SELL EXECUTED] {symbol} @ {actual_exit_price:.6f} | {reason} | Net: {profit_usdt:+.2f} USDT ({profit_pct:+.2f}%)")

        except BinanceAPIException as e:
            print(f"[BINANCE SELL FAILED] {symbol}: {e.message}")

    def print_summary(self):
        tradable_usdt = self.sync_usdt_balance()
        prices = self.get_live_prices()
        open_val = sum(
            pos["amount_coins"] * prices.get(symbol, pos["entry_price"])
            for symbol, pos in self.portfolio["open_positions"].items()
        )
        saved_profits = self.portfolio.get("saved_profits", 0.0)
        total_eq = tradable_usdt + open_val + saved_profits
        initial = self.portfolio.get("initial_balance", 0.0)
        total_pnl = (total_eq - initial) if initial > 0 else 0.0

        print("\n========================================")
        print(" BINANCE LIVE PORTFOLIO SUMMARY")
        print("========================================")
        print(f"Tradable Cash (Spot)     : {tradable_usdt:.2f} USDT")
        print(f"Open Positions Value     : {open_val:.2f} USDT")
        print(f"Saved Profits (Vault)    : {saved_profits:.2f} USDT")
        print(f"Total Portfolio Value    : {total_eq:.2f} USDT ({total_pnl:+.2f} USDT)")
        print(f"Open Trades              : {len(self.portfolio['open_positions'])} / {MAX_OPEN_TRADES}")
        print(f"Closed Trades            : {len(self.portfolio['trade_history'])}")
        print("========================================\n")
