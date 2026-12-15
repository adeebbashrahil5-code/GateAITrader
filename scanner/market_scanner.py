import requests

BASE_URL = "https://" + "api.gateio.ws/api/v4"
MIN_VOLUME = 100_000  # الحد الأدنى للسيولة 100 ألف دولار

def scan_market(limit=25):
    print("🔍 [1/4] جاري مسح أسواق Gate.io...")
    try:
        markets_res = requests.get(f"{BASE_URL}/spot/currency_pairs", timeout=20)
        markets_res.raise_for_status()

        tickers_res = requests.get(f"{BASE_URL}/spot/tickers", timeout=20)
        tickers_res.raise_for_status()

        markets = markets_res.json()
        tickers = tickers_res.json()

        # استبعاد العملات المستقرة والرافعة المالية
        excluded = {"USDC_USDT", "FDUSD_USDT", "TUSD_USDT", "DAI_USDT", "USDD_USDT", "PYUSD_USDT"}

        eligible = {
            m["id"]
            for m in markets
            if m.get("quote") == "USDT"
            and m.get("trade_status") == "tradable"
            and not m.get("st_tag", False)
            and m["id"] not in excluded
            and not any(tag in m["id"] for tag in ["3L", "3S", "5L", "5S", "BEAR", "BULL"])
        }

        candidates = []
        for t in tickers:
            pair = t.get("currency_pair")
            if pair not in eligible:
                continue

            try:
                price = float(t["last"])
                volume = float(t["quote_volume"])
                change = float(t["change_percentage"])
                bid = float(t["highest_bid"])
                ask = float(t["lowest_ask"])

                if price <= 0 or volume < MIN_VOLUME or bid <= 0 or ask <= 0 or ask < bid:
                    continue

                spread = ((ask - bid) / ask) * 100
                if spread > 0.5:  # تجاهل العملات ذات الفارق السعري الكبير
                    continue

                candidates.append({
                    "pair": pair,
                    "price": price,
                    "volume": volume,
                    "change": change,
                    "spread": spread
                })
            except (ValueError, KeyError, TypeError):
                continue

        candidates.sort(key=lambda c: c["volume"], reverse=True)
        print(f"✅ تم العثور على {len(candidates)} سوقاً نشطاً. سيتم تحليل أفضل {limit} عملة فنياً.")
        return candidates[:limit]

    except Exception as e:
        print("❌ خطأ في ماسح السوق:", e)
        return []
