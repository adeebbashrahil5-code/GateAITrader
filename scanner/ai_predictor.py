import requests
import pandas as pd
import numpy as np
from sklearn.ensemble import RandomForestClassifier

BASE_URL = "https://" + "api.gateio.ws/api/v4"

def fetch_historical_candles(pair, interval="1h", limit=600):
    """يسحب 600 شمعة تاريخية لتدريب الذكاء الاصطناعي على سلوك العملة"""
    url = f"{BASE_URL}/spot/candlesticks"
    params = {"currency_pair": pair, "interval": interval, "limit": limit}
    try:
        res = requests.get(url, params=params, timeout=15)
        res.raise_for_status()
        raw = res.json()
        # استبعاد الشمعة الحالية غير المكتملة
        data = []
        for c in raw[:-1]:
            data.append({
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
    """يستخرج الأنماط والمؤشرات الرياضية من الشموع ليتعلم منها الذكاء الاصطناعي"""
    df = df.copy()
    
    # 1. نسب التغير السعري
    df["ret_1h"] = df["close"].pct_change(1)
    df["ret_3h"] = df["close"].pct_change(3)
    df["ret_6h"] = df["close"].pct_change(6)
    
    # 2. المتوسطات المتحركة والانحراف عنها
    df["ema10"] = df["close"].ewm(span=10, adjust=False).mean()
    df["ema30"] = df["close"].ewm(span=30, adjust=False).mean()
    df["dist_ema10"] = (df["close"] - df["ema10"]) / df["ema10"]
    df["dist_ema30"] = (df["close"] - df["ema30"]) / df["ema30"]
    
    # 3. مؤشر RSI
    delta = df["close"].diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = -delta.clip(upper=0).rolling(14).mean()
    rs = gain / loss.replace(0, np.nan)
    df["rsi"] = 100 - (100 / (1 + rs))
    
    # 4. التذبذب وحجم التداول
    df["volatility"] = (df["high"] - df["low"]) / df["close"]
    df["vol_ratio"] = df["volume"] / df["volume"].rolling(20).mean()
    
    # الهدف التعليمي: هل ارتفع السعر بنسبة 1.5% على الأقل خلال الساعات الـ 4 القادمة؟
    future_max = df["high"].shift(-4).rolling(4, min_periods=1).max()
    df["target"] = ((future_max - df["close"]) / df["close"] >= 0.015).astype(int)
    
    return df

def predict_win_probability(pair):
    """
    يدرب نموذج Random Forest AI على تاريخ العملة
    ويعيد نسبة احتمال نجاح الصفقة من 0% إلى 100%
    """
    df = fetch_historical_candles(pair, interval="1h", limit=600)
    if len(df) < 150:
        return 50.0  # قيمة محايدة إذا كانت العملة جديدة جداً

    df = build_features(df)
    features = [
        "ret_1h", "ret_3h", "ret_6h",
        "dist_ema10", "dist_ema30",
        "rsi", "volatility", "vol_ratio"
    ]

    # فصل بيانات التدريب (الماضي المكتمل) عن الشمعة الحالية
    train_df = df.iloc[:-5].dropna(subset=features + ["target"])
    latest_row = df.iloc[-1:][features].fillna(0)

    if len(train_df) < 100 or train_df["target"].nunique() < 2:
        return 50.0

    X = train_df[features]
    y = train_df["target"]

    # بناء وتدريب نموذج الذكاء الاصطناعي
    model = RandomForestClassifier(
        n_estimators=100,
        max_depth=6,
        random_state=42
    )
    model.fit(X, y)

    # حساب احتمالية الصعود للشمعة الحالية
    prob_up = model.predict_proba(latest_row)[0][1] * 100
    return round(prob_up, 1)
