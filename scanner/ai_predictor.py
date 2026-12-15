import json
import os
from datetime import datetime, timezone
import requests
import pandas as pd
import numpy as np
from sklearn.ensemble import RandomForestClassifier

BASE_URL = "https://" + "api.gateio.ws/api/v4"
PORTFOLIO_FILE = os.path.join("data", "paper_portfolio.json")


def load_trade_history():
    """يقرأ سجل الصفقات السابقة من ملف paper_portfolio.json ليتعلم منه"""
    if not os.path.exists(PORTFOLIO_FILE):
        return []
    try:
        with open(PORTFOLIO_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data.get("trade_history", [])
    except Exception:
        return []


def fetch_historical_candles(pair, interval="1h", limit=600):
    """يسحب 600 شمعة تاريخية مع التوقيت لتدريب الذكاء الاصطناعي"""
    url = f"{BASE_URL}/spot/candlesticks"
    params = {"currency_pair": pair, "interval": interval, "limit": limit}
    try:
        res = requests.get(url, params=params, timeout=15)
        res.raise_for_status()
        raw = res.json()
        data = []
        for c in raw[:-1]:
            data.append({
                "timestamp": int(c[0]),
                "volume": float(c[1]),
                "close": float(c[2]),
                "high": float(c[3]),
                "low": float(c[4]),
                "open": float(c[5])
            })
        return pd.DataFrame(data)
    except Exception:
        return pd.DataFrame()


def build_features(df):
    """يستخرج المؤشرات والأنماط الرياضية من الشموع"""
    df = df.copy()

    df["ret_1h"] = df["close"].pct_change(1)
    df["ret_3h"] = df["close"].pct_change(3)
    df["ret_6h"] = df["close"].pct_change(6)

    df["ema10"] = df["close"].ewm(span=10, adjust=False).mean()
    df["ema30"] = df["close"].ewm(span=30, adjust=False).mean()
    df["dist_ema10"] = (df["close"] - df["ema10"]) / df["ema10"]
    df["dist_ema30"] = (df["close"] - df["ema30"]) / df["ema30"]

    delta = df["close"].diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = -delta.clip(upper=0).rolling(14).mean()
    rs = gain / loss.replace(0, np.nan)
    df["rsi"] = 100 - (100 / (1 + rs))

    df["volatility"] = (df["high"] - df["low"]) / df["close"]
    df["vol_ratio"] = df["volume"] / df["volume"].rolling(20).mean()

    future_max = df["high"].shift(-4).rolling(4, min_periods=1).max()
    df["target"] = ((future_max - df["close"]) / df["close"] >= 0.015).astype(int)
    df["sample_weight"] = 1.0

    return df


def inject_past_experiences(df, pair, history):
    """
    يدمج صفقات البوت السابقة لنفس العملة في بيانات التدريب بوزن مضاعف (5x)
    ليتعلم النموذج من أخطائه وأرباحه الحقيقية
    """
    pair_trades = [t for t in history if t.get("pair") == pair and "entry_time" in t]
    if not pair_trades or "timestamp" not in df.columns:
        return df

    df = df.copy()
    for trade in pair_trades:
        try:
            dt = datetime.strptime(trade["entry_time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            entry_ts = int(dt.timestamp())
            # البحث عن أقرب شمعة قبل لحظة الدخول
            past_candles = df[df["timestamp"] <= entry_ts]
            if not past_candles.empty:
                idx = past_candles.index[-1]
                actual_win = 1 if trade.get("profit_usdt", 0) > 0 else 0
                df.at[idx, "target"] = actual_win
                df.at[idx, "sample_weight"] = 5.0  # وزن تعليمي مضاعف لتجربة البوت الحقيقية
        except Exception:
            continue
    return df


def calculate_memory_adjustment(pair, history):
    """يحسب تعديل الثقة بناءً على سمعة العملة وآخر 5 صفقات للبوت"""
    if not history:
        return 0.0

    adj = 0.0

    # 1. تقييم سجل العملة نفسها في المحفظة
    pair_trades = [t for t in history if t.get("pair") == pair]
    for t in pair_trades:
        reason = t.get("reason", "")
        profit = t.get("profit_usdt", 0)
        if profit > 0:
            adj += 3.0
        elif "TIME STOP" in reason:
            adj -= 3.0
        else:
            adj -= 4.0

    # حصر تأثير سجل العملة بين -12% و +9%
    adj = max(-12.0, min(9.0, adj))

    # 2. تقييم حالة السوق من آخر 5 صفقات مغلقة عموماً
    recent_5 = history[-5:]
    if len(recent_5) >= 3:
        losses = sum(1 for t in recent_5 if t.get("profit_usdt", 0) <= 0)
        if losses >= 4:
            adj -= 6.0  # السوق صعب جداً حالياً -> تشديد الشروط
        elif losses == 3:
            adj -= 3.0  # حذر إضافي

    return round(adj, 1)


def predict_win_probability(pair):
    """
    يدرب نموذج الذكاء الاصطناعي على تاريخ السوق + ذاكرة أخطاء البوت من JSON
    """
    df = fetch_historical_candles(pair, interval="1h", limit=600)
    if len(df) < 150:
        return 50.0

    history = load_trade_history()
    df = build_features(df)
    df = inject_past_experiences(df, pair, history)

    features = [
        "ret_1h", "ret_3h", "ret_6h",
        "dist_ema10", "dist_ema30",
        "rsi", "volatility", "vol_ratio"
    ]

    train_df = df.iloc[:-5].dropna(subset=features + ["target"])
    latest_row = df.iloc[-1:][features].fillna(0)

    if len(train_df) < 100 or train_df["target"].nunique() < 2:
        return 50.0

    X = train_df[features]
    y = train_df["target"]
    weights = train_df["sample_weight"]

    model = RandomForestClassifier(
        n_estimators=120,
        max_depth=6,
        random_state=42
    )
    model.fit(X, y, sample_weight=weights)

    base_prob = model.predict_proba(latest_row)[0][1] * 100
    memory_adj = calculate_memory_adjustment(pair, history)
    final_prob = max(0.0, min(100.0, round(base_prob + memory_adj, 1)))

    if memory_adj != 0.0:
        print(f"    [AI MEMORY] {pair} | Base: {base_prob:.1f}% | History Adj: {memory_adj:+.1f}% -> Final AI: {final_prob}%")

    return final_prob
