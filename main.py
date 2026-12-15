import time
from datetime import datetime
from scanner.market_scanner import scan_market
from scanner.technical_analyzer import run_technical_scan
from scanner.fundamental_analyzer import auto_analyze_pair
from scanner.ai_predictor import predict_win_probability
from trading.paper_trader import PaperTrader, MAX_OPEN_TRADES

CHECK_INTERVAL_MINUTES = 15

def run_bot_cycle(trader):
    print(f"\n[CYCLE START] {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    # 1. مراقبة الصفقات المفتوحة
    trader.check_positions()

    # 2. البحث عن فرص جديدة إذا توفر مكان في المحفظة
    open_count = len(trader.portfolio["open_positions"])
    if open_count < MAX_OPEN_TRADES:
        candidates = scan_market(limit=25)
        if candidates:
            tech_results = run_technical_scan(candidates)

            bullish_coins = [
                c for c in tech_results
                if c["signal"] in ("STRONG BULLISH", "BULLISH")
            ]

            print(f"[AI & FUNDAMENTAL] Evaluating {len(bullish_coins)} bullish coins...")

            for coin in bullish_coins:
                if len(trader.portfolio["open_positions"]) >= MAX_OPEN_TRADES:
                    break

                pair = coin["pair"]
                if pair in trader.portfolio["open_positions"]:
                    continue

                # تدريب الذكاء الاصطناعي على 600 شمعة للعملة وحساب احتمال الربح
                ai_prob = predict_win_probability(pair)
                fund_score = auto_analyze_pair(pair)

                # المعادلة الذكية الشاملة: 50% فني + 30% ذكاء اصطناعي + 20% أساسي
                final_score = round(
                    (coin["tech_score"] * 0.50) +
                    (ai_prob * 0.30) +
                    (fund_score * 0.20),
                    1
                )

                print(f" -> {pair} | Tech: {coin['tech_score']} | AI Prob: {ai_prob}% | Fund: {fund_score} | Final: {final_score}/100")

                # يشترط موافقة الذكاء الاصطناعي (احتمال >= 55%) وتقييم نهائي >= 65
                if ai_prob >= 60.0 and final_score >= 65.0:
                    reason = f"AI:{ai_prob}% | Score:{final_score}/100"
                    trader.buy(pair, coin["price"], reason=reason)
                else:
                    print(f"    [SKIP] {pair} did not pass AI threshold.")
    else:
        print("[INFO] Portfolio full (5/5). Monitoring open positions...")

    trader.print_summary()

if __name__ == "__main__":
    print("========================================")
    print(" GATE AI TRADER - ML POWERED BOT")
    print("========================================")
    trader = PaperTrader()

    while True:
        try:
            run_bot_cycle(trader)
            print(f"[SLEEP] Next scan in {CHECK_INTERVAL_MINUTES} minutes... (Ctrl+C to stop)")
            time.sleep(CHECK_INTERVAL_MINUTES * 60)
        except KeyboardInterrupt:
            print("\n[STOPPED] Bot stopped safely. All data saved.")
            break
        except Exception as e:
            print("[ERROR] Unexpected issue, retrying in 60s:", e)
            time.sleep(60)
