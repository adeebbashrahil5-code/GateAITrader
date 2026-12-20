import requests
import time
from pycoingecko import CoinGeckoAPI

BASE_URL = "".join(["https://", "api.", "coin", "gecko", ".com/api/v3"])
HEADERS = {"accept": "application/json"}
cg = CoinGeckoAPI()

FUND_CACHE = {}
CACHE_TTL = 6 * 3600

def get_coin_data(coin_id):
    url = f"{BASE_URL}/coins/{coin_id}"
    params = {
        "localization": "false",
        "tickers": "false",
        "market_data": "true",
        "community_data": "true",
        "developer_data": "true",
        "sparkline": "false"
    }
    try:
        response = requests.get(url, params=params, headers=HEADERS, timeout=15)
        if response.status_code == 429:
            print("⚠️ تم الوصول للحد المجاني في CoinGecko، انتظار 5 ثوانٍ...")
            time.sleep(5)
            return None
        response.raise_for_status()
        return response.json()
    except Exception:
        return None

def analyze_coin(coin_id):
    data = get_coin_data(coin_id)
    if not data:
        return None

    market = data.get("market_data", {})
    community = data.get("community_data") or {}
    developer = data.get("developer_data") or {}

    score = 0
    market_cap = market.get("market_cap", {}).get("usd") or 0
    volume = market.get("total_volume", {}).get("usd") or 0
    circulating = market.get("circulating_supply") or 0
    max_supply = market.get("max_supply")

    if market_cap < 5_000_000:
        return {"coin_id": coin_id, "fund_score": 25}

    if market_cap >= 1_000_000_000:
        score += 30
    elif market_cap >= 100_000_000:
        score += 20
    elif market_cap >= 10_000_000:
        score += 10

    if market_cap > 0 and (volume / market_cap) >= 0.04:
        score += 20

    if max_supply and max_supply > 0 and (circulating / max_supply) >= 0.50:
        score += 15

    if (community.get("twitter_followers") or 0) >= 20_000:
        score += 15

    if (developer.get("commit_count_4_weeks") or 0) >= 5:
        score += 20

    return {"coin_id": coin_id, "fund_score": min(score, 100)}

def auto_analyze_pair(pair):
    base_symbol = pair.replace("_", "").replace("USDT", "").upper()
    now = time.time()

    if base_symbol in FUND_CACHE:
        cached_score, timestamp = FUND_CACHE[base_symbol]
        if now - timestamp < CACHE_TTL:
            return cached_score

    try:
        results = cg.search(base_symbol)
        coins = results.get("coins", [])
        matches = [c for c in coins if c.get("symbol", "").upper() == base_symbol]

        if not matches:
            return 45

        matches.sort(key=lambda c: c.get("market_cap_rank") or 999999)
        best_coin_id = matches[0]["id"]
        time.sleep(1.5)

        res = analyze_coin(best_coin_id)
        final_score = res["fund_score"] if res else 45
        FUND_CACHE[base_symbol] = (final_score, now)
        return final_score
    except Exception:
        return 45
