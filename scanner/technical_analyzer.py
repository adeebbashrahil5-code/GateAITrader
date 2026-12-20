import requests
import numpy as np

BINANCE_KLINES_URL = "".join(["https://", "data-api.", "bin", "ance", ".vision/api/v3/klines"])

def get_candles(pair, interval="15m", limit=100):
    params = {"symbol": pair, "interval": interval, "limit": limit}
    try:
        res = requests.get(BINANCE_KLINES_URL, params=params, timeout=15)
        res.raise_for_status()
        raw = res.json()
        closes = [float(c[4]) for c in raw]
        highs = [float(c[2]) for c in raw]
        lows = [float(c[3]) for c in raw]
        volumes = [float(c[5]) for c in raw]
        return closes, highs, lows, volumes
    except Exception:
        return [], [], [], []

def compute_ema(prices, period):
    if len(prices) < period:
        return prices[-1]
    multiplier = 2 / (period + 1)
    ema = sum(prices[:period]) / period
    for price in prices[period:]:
        ema = (price - ema) * multiplier + ema
    return ema

def compute_rsi(prices, period=14):
    if len(prices) <= period:
        return 50.0
    deltas = np.diff(prices)
    gains = np.where(deltas > 0, deltas, 0)
    losses = np.where(deltas < 0, -deltas, 0)
    avg_gain = np.mean(gains[-period:])
    avg_loss = np.mean(losses[-period:])
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))

def analyze_pair(pair):
    # 1. فحص الإطار القصير (15 دقيقة) لنقطة الدخول
    closes, highs, lows, volumes = get_candles(pair, interval="15m", limit=100)
    if len(closes) < 50:
        return None

    # 2. فحص الإطار الأكبر (1 ساعة) لتأكيد الاتجاه العام للعملة نفسها
    closes_1h, _, _, _ = get_candles(pair, interval="1h", limit=60)
    if len(closes_1h) < 30:
        return None

    current_price = closes[-1]
    ema_9 = compute_ema(closes, 9)
    ema_21 = compute_ema(closes, 21)
    ema_50 = compute_ema(closes, 50)
    rsi = compute_rsi(closes, 14)

    ema_21_1h = compute_ema(closes_1h, 21)
    ema_50_1h = compute_ema(closes_1h, 50)
    rsi_1h = compute_rsi(closes_1h, 14)

    avg_vol = np.mean(volumes[-20:-1]) if len(volumes) > 20 else np.mean(volumes)
    curr_vol = volumes[-1]
    vol_spike = (curr_vol / avg_vol) if avg_vol > 0 else 1.0

    score = 50
    reasons = []

    # تقييم اتجاه الـ 15 دقيقة
    if current_price > ema_9 > ema_21 > ema_50:
        score += 18
        reasons.append("Strong 15m EMA Uptrend")
    elif current_price > ema_21:
        score += 8
        reasons.append("Above 15m EMA21")
    else:
        score -= 15

    # تقييم اتجاه الساعة (Multi-Timeframe Confirmation)
    if current_price > ema_21_1h > ema_50_1h and 48 <= rsi_1h <= 72:
        score += 15
        reasons.append("1h Trend Confirmed")
    elif current_price < ema_21_1h:
        score -= 15
        reasons.append("Weak 1h Trend")

    # تقييم الزخم والسيولة
    if 45 <= rsi <= 68:
        score += 12
        reasons.append(f"Healthy RSI ({rsi:.1f})")
    elif rsi > 75:
        score -= 20
        reasons.append(f"Overbought RSI ({rsi:.1f})")
    elif rsi < 35:
        score += 5
        reasons.append(f"Oversold Bounce ({rsi:.1f})")

    if vol_spike >= 1.5:
        score += 12
        reasons.append(f"Volume Spike ({vol_spike:.1f}x)")

    signal = "HOLD"
    if score >= 75:
        signal = "STRONG BULLISH"
    elif score >= 65:
        signal = "BULLISH"
    elif score <= 40:
        signal = "BEARISH"

    return {
        "pair": pair,
        "price": current_price,
        "rsi": round(rsi, 2),
        "ema9": round(ema_9, 6),
        "ema21": round(ema_21, 6),
        "vol_spike": round(vol_spike, 2),
        "score": score,
        "tech_score": score,
        "signal": signal,
        "reasons": reasons
    }

def run_technical_scan(candidates):
    """يفحص قائمة العملات المرشحة من ماسح السوق ويعيد نتائج التحليل الفني"""
    results = []
    for item in candidates:
        pair = item["pair"] if isinstance(item, dict) else item
        analysis = analyze_pair(pair)
        if analysis:
            if isinstance(item, dict):
                analysis["base"] = item.get("base", pair.replace("USDT", ""))
                analysis["change_pct"] = item.get("change_pct", 0)
                analysis["vol_usdt"] = item.get("vol_usdt", 0)
            results.append(analysis)
    results.sort(key=lambda x: x["tech_score"], reverse=True)
    return results
