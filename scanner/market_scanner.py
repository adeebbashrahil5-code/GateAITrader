import requests

BINANCE_TICKER_URL = "https://" + "data-api.binance.vision/api/v3/ticker/24hr"

EXCLUDED_BASES = {
    "USDC", "FDUSD", "TUSD", "BUSD", "USDP", "DAI", "USD1", "USDE", "USDY",
    "EUR", "EURI", "AEUR", "PAXG", "XAUT", "WBTC", "WETH", "STETH", "BNSOL"
}

def scan_market(limit=20, min_volume_usdt=8000000):
    """يمسح أزواج USDT ذات السيولة العالية في Binance ويتجنب العملات المتضخمة"""
    try:
        res = requests.get(BINANCE_TICKER_URL, timeout=15)
        res.raise_for_status()
        tickers = res.json()
    except Exception as e:
        print("Error fetching Binance tickers:", e)
        return []

    candidates = []
    for item in tickers:
        symbol = item.get("symbol", "")
        if not symbol.endswith("USDT"):
            continue

        base = symbol[:-4]
        if base in EXCLUDED_BASES:
            continue

        try:
            vol_usdt = float(item.get("quoteVolume", 0))
            change_pct = float(item.get("priceChangePercent", 0))
            last_price = float(item.get("lastPrice", 0))

            if vol_usdt >= min_volume_usdt and last_price > 0 and 1.5 <= change_pct <= 15.0:
                candidates.append({
                    "pair": symbol,
                    "base": base,
                    "last": last_price,
                    "change_pct": change_pct,
                    "vol_usdt": vol_usdt
                })
        except (ValueError, TypeError):
            continue

    candidates.sort(key=lambda x: (x["vol_usdt"], x["change_pct"]), reverse=True)
    return candidates[:limit]
