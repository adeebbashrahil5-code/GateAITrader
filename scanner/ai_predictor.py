import json
import os
from datetime import datetime, timezone
import requests
import pandas as pd
import numpy as np
from sklearn.ensemble import RandomForestClassifier

BINANCE_KLINES_URL = "https://" + "data-api.binance.vision/api/v3/klines"
PORTFOLIO_FILE = os.path.join("data", "paper_portfolio.json")

def load_trade_history():
    """يقرأ سجل الصفقات التاريخي من ملف المحفظة لبناء الذاكرة التراكمية"""
    if not os.path.exists(PORTFOLIO_FILE):
        return []
    try:
        with open(PORTFOLIO_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data.get("trade_history", [])
    except Exception:
        return []

def fetch_historical_candles(pair, interval="1h", limit=600):
    params = {"symbol": pair, "interval": interval, "limit": limit}
    try:
        res = requests.get(BINANCE_KLINES_URL, params=params, timeout=15)
        res.raise_for_status()
        raw = res.json()
        data = []
        for c in raw[:-1]:
            data.append({
                "timestamp": int(c[0]) // 1000,
                "open": float(c[1]),
                "high": float(c[2]),
                "low": float(c[3]),
                "close": float(c[4]),
                "volume": float(c[5])
            })
        return pd.DataFrame(data)
    except Exception:
        return pd.DataFrame()

def build_features(df):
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
    """يحقن تجارب البوت السابقة من ملف JSON داخل بيانات التدريب بوزن مضاعف ليتعلم من أخطائه"""
    clean_pair = pair.replace("_", "").upper()
    pair_trades = [
        t for t in history
        if t.get("pair", "").replace("_", "").upper() == clean_pair and "entry_time" in t
    ]
    if not pair_trades or "timestamp" not in df.columns:
        return df

    df = df.copy()
    injected_count = 0
    for trade in pair_trades:
        try:
            dt = datetime.strptime(trade["entry_time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            entry_ts = int(dt.timestamp())
            past_candles = df[df["timestamp"] <= entry_ts]
            if not past_candles.empty:
                idx = past_candles.index[-1]
                profit = trade.get("profit_usdt", 0)
                actual_win = 1 if profit > 0.1 else 0
                df.at[idx, "target"] = actual_win
                df.at[idx, "sample_weight"] = 12.0
                injected_count += 1
        except Exception:
            continue

    if injected_count > 0:
        print(f"    [AI LEARN] Injected {injected_count} past trades for {clean_pair} into ML training.")
    return df

def calculate_cumulative_memory(pair, history):
    """يحسب الذاكرة التراكمية للعملة ولحالة السوق العامة من آخر الصفقات"""
    if not history:
        return 0.0

    adj = 0.0
    clean_pair = pair.replace("_", "").upper()
    pair_trades = [
        t for t in history
        if t.get("pair", "").replace("_", "").upper() == clean_pair
    ]

    for t in pair_trades:
        reason = t.get("reason", "")
        profit = t.get("profit_usdt", 0)
        profit_pct = t.get("profit_pct", 0)

        if profit > 0.1:
            adj += 3.5
        elif "TIME STOP" in reason:
            adj -= 2.5
        elif profit_pct <= -4.0:
            adj -= 7.0
        else:
            adj -= 4.5

    adj = max(-20.0, min(10.0, adj))

    recent_trades = history[-8:]
    if len(recent_trades) >= 4:
        losses = sum(1 for t in recent_trades if t.get("profit_usdt", 0) <= 0)
        loss_ratio = losses / len(recent_trades)
        if loss_ratio >= 0.75:
            adj -= 8.0
        elif loss_ratio >= 0.60:
            adj -= 4.0

    return round(adj, 1)

def predict_win_probability(pair):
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
        n_estimators=150,
        max_depth=6,
        random_state=42
    )
    model.fit(X, y, sample_weight=weights)

    base_prob = model.predict_proba(latest_row)[0][1] * 100
    memory_adj = calculate_cumulative_memory(pair, history)
    final_prob = max(0.0, min(100.0, round(base_prob + memory_adj, 1)))

    print(f"    [AI MEMORY] {pair} | Base: {base_prob:.1f}% | Cumulative Adj: {memory_adj:+.1f}% -> Final AI: {final_prob}%")

    return final_prob
