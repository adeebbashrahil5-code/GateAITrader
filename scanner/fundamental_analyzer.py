import requests
import time
from pycoingecko import CoinGeckoAPI

BASE_URL = "https://api." + "https://coingecko.com"
HEADERS = {"accept": "application/json"}
cg = CoinGeckoAPI()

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
        response = requests.get(url, params=params, headers=HEADERS, timeout=20)
        if response.status_code == 429:
            print("⚠️ تم الوصول للحد المجاني في CoinGecko، انتظار 10 ثوانٍ...")
            time.sleep(10)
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

    if market_cap >= 1_000_000_000:
        score += 25
    elif market_cap >= 100_000_000:
        score += 20
    elif market_cap >= 10_000_000:
        score += 10

    if market_cap > 0 and (volume / market_cap) >= 0.03:
        score += 15

    if max_supply and max_supply > 0 and (circulating / max_supply) >= 0.50:
        score += 15

    if (community.get("twitter_followers") or 0) >= 20_000:
        score += 15

    if (developer.get("commit_count_4_weeks") or 0) >= 10:
        score += 20

    if len((data.get("description", {}).get("en") or "").strip()) >= 200:
        score += 10

    return {"coin_id": coin_id, "fund_score": min(score, 100)}

def auto_analyze_pair(pair):
    base_symbol = pair.split("_")[0].upper()
    try:
        results = cg.search(base_symbol)
        coins = results.get("coins", [])
        matches = [c for c in coins if c.get("symbol", "").upper() == base_symbol]

        if not matches:
            return 50  # درجة محايدة إذا لم تتوفر بيانات CoinGecko

        matches.sort(key=lambda c: c.get("market_cap_rank") or 999999)
        best_coin_id = matches[0]["id"]
        time.sleep(2.5)

        res = analyze_coin(best_coin_id)
        return res["fund_score"] if res else 50
    except Exception:
        return 50
