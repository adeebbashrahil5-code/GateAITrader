import requests
import time

BASE_URL = "https://" + "api.gateio.ws/api/v4"

def get_candles(pair, interval="1h", limit=120):
    url = f"{BASE_URL}/spot/candlesticks"
    params = {"currency_pair": pair, "interval": interval, "limit": limit}
    try:
        res = requests.get(url, params=params, timeout=15)
        res.raise_for_status()
        raw = res.json()
        # استبعاد آخر شمعة غير مكتملة
        candles = []
        for c in raw[:-1]:
            candles.append({
                "volume": float(c[1]),
                "close": float(c[2]),
                "high": float(c[3]),
                "low": float(c[4]),
                "open": float(c[5])
            })
        return candles
    except Exception:
        return []

def calc_ema(prices, period):
    if len(prices) < period:
        return []
    k = 2 / (period + 1)
    ema = [sum(prices[:period]) / period]
    for price in prices[period:]:
        ema.append(price * k + ema[-1] * (1 - k))
    return ema

def calc_rsi(prices, period=14):
    if len(prices) <= period:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(prices)):
        diff = prices[i] - prices[i - 1]
        gains.append(max(diff, 0))
        losses.append(max(-diff, 0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))

def analyze_pair(pair):
    candles = get_candles(pair, interval="1h", limit=120)
    if len(candles) < 60:
        return None

    closes = [c["close"] for c in candles]
    volumes = [c["volume"] for c in candles]
    current_price = closes[-1]

    rsi = calc_rsi(closes, 14)
    ema20 = calc_ema(closes, 20)[-1]
    ema50 = calc_ema(closes, 50)[-1]

    # حساب MACD
    ema12_list = calc_ema(closes, 12)
    ema26_list = calc_ema(closes, 26)
    diff_len = len(ema12_list) - len(ema26_list)
    macd_line = [ema12_list[i + diff_len] - ema26_list[i] for i in range(len(ema26_list))]
    signal_line = calc_ema(macd_line, 9)
    macd = macd_line[-1]
    macd_sig = signal_line[-1] if signal_line else 0

    # نسبة الفوليوم وتغير السعر آخر 3 ساعات
    avg_vol = sum(volumes[-20:]) / 20
    vol_ratio = (volumes[-1] / avg_vol) if avg_vol > 0 else 1.0
    change_3h = ((closes[-1] - closes[-4]) / closes[-4]) * 100

    # نظام التقييم الفني (من 100)
    score = 50
    if current_price > ema20 > ema50:
        score += 20
    elif current_price > ema20:
        score += 10
    elif current_price < ema50:
        score -= 15

    if macd > macd_sig:
        score += 15
    else:
        score -= 10

    if 45 <= rsi <= 68:
        score += 15
    elif rsi < 35:
        score += 10  # ارتداد محتمل من تشبع بيعي

    if vol_ratio >= 1.3:
        score += 10

    # فلاتر الحماية من مطاردة الأسعار
    signal = "NEUTRAL"
    if rsi >= 80:
        signal = "OVERBOUGHT"
        score = min(score, 45)
    elif change_3h >= 8.0:
        signal = "RAPID RALLY"
        score = min(score, 50)
    elif rsi > 75:
        signal = "HIGH RISK"
        score = min(score, 55)
    else:
        score = max(0, min(100, score))
        if score >= 80:
            signal = "STRONG BULLISH"
        elif score >= 65:
            signal = "BULLISH"
        elif score <= 40:
            signal = "WEAK"

    return {
        "pair": pair,
        "price": current_price,
        "rsi": round(rsi, 2),
        "change_3h": round(change_3h, 2),
        "tech_score": score,
        "signal": signal
    }

def run_technical_scan(candidates):
    print("📈 [2/4] جاري التحليل الفني للعملات المرشحة...")
    results = []
    for coin in candidates:
        res = analyze_pair(coin["pair"])
        if res:
            results.append(res)
        time.sleep(0.15)  # حماية من حظر Gate.io

    results.sort(key=lambda x: x["tech_score"], reverse=True)
    return results
