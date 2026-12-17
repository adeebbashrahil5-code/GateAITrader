import streamlit as st
import pandas as pd
import requests
import json
import os
from datetime import datetime

st.set_page_config(
    page_title="Binance AI Trader Dashboard",
    page_icon="📈",
    layout="wide"
)

st.markdown("""
<style>
    .stMetric {
        background-color: #161b22;
        padding: 15px;
        border-radius: 10px;
        border: 1px solid #30363d;
    }
</style>
""", unsafe_allow_html=True)

PORTFOLIO_PATH = "data/paper_portfolio.json"
BINANCE_PRICE_URL = "https://" + "data-api.binance.vision/api/v3/ticker/price"

def load_portfolio():
    if not os.path.exists(PORTFOLIO_PATH):
        return None
    with open(PORTFOLIO_PATH, "r", encoding="utf-8") as f:
        return json.load(f)

@st.cache_data(ttl=15)
def get_live_prices():
    try:
        res = requests.get(BINANCE_PRICE_URL, timeout=10)
        res.raise_for_status()
        data = res.json()
        return {item["symbol"]: float(item["price"]) for item in data}
    except Exception:
        return {}

st.title("🤖 لوحة تحكم بوت التداول الذكي — Binance AI")
st.caption("متابعة حية للمحفظة، الوقف المتحرك، وخزينة الأرباح المعزولة")

if st.button("🔄 تحديث الأسعار والبيانات الآن"):
    st.cache_data.clear()
    st.rerun()

portfolio = load_portfolio()

if not portfolio:
    st.error("لم يتم العثور على ملف المحفظة data/paper_portfolio.json")
    st.stop()

live_prices = get_live_prices()

initial_balance = float(portfolio.get("initial_balance", 150.0))
usdt_balance = max(0.0, float(portfolio.get("usdt_balance", 0.0)))
saved_profits = float(portfolio.get("saved_profits", 0.0))
open_positions = portfolio.get("open_positions", {})
trade_history = portfolio.get("trade_history", [])

# حساب قيمة الصفقات المفتوحة والأرباح العائمة
open_value = 0.0
open_rows = []

for symbol, pos in open_positions.items():
    clean_sym = symbol.replace("_", "")
    entry_price = float(pos.get("entry_price", 0))
    amount = float(pos.get("amount_coins", 0))
    invested = float(pos.get("invested_usdt", 0))
    stop_loss = float(pos.get("stop_loss", 0))
    take_profit = float(pos.get("take_profit", 0))
    trailing = pos.get("trailing_active", False)
    reason = pos.get("reason", "")

    curr_price = live_prices.get(clean_sym, entry_price)
    curr_val = amount * curr_price
    open_value += curr_val

    pnl_usdt = curr_val - invested
    pnl_pct = ((curr_price - entry_price) / entry_price * 100) if entry_price > 0 else 0.0

    open_rows.append({
        "العملة": clean_sym,
        "سعر الدخول": f"{entry_price:.6g}",
        "السعر الحالي (حي)": f"{curr_price:.6g}",
        "المبلغ المستثمر ($)": round(invested, 2),
        "القيمة الحالية ($)": round(curr_val, 2),
        "الربح/الخسارة ($)": round(pnl_usdt, 2),
        "النسبة (%)": f"{pnl_pct:+.2f}%",
        "وقف الخسارة": f"{stop_loss:.6g}",
        "الوقف المتحرك": "🟢 مفعّل (ربح مضمون)" if trailing else "⚪ بانتظار +4%",
        "تقييم الذكاء": reason
    })

total_equity = usdt_balance + open_value
net_total_pnl = total_equity - initial_balance
net_total_pct = (net_total_pnl / initial_balance * 100) if initial_balance > 0 else 0.0

# حساب إحصائيات السجل
total_trades = len(trade_history)
winning_trades = sum(1 for t in trade_history if float(t.get("profit_usdt", 0)) > 0)
win_rate = (winning_trades / total_trades * 100) if total_trades > 0 else 0.0

# البطاقات الرئيسية
col1, col2, col3, col4, col5 = st.columns(5)
col1.metric("رأس المال الأساسي", f"${initial_balance:.2f}")
col2.metric("إجمالي المحفظة الحالية", f"${total_equity:.2f}", f"{net_total_pnl:+.2f}$ ({net_total_pct:+.2f}%)")
col3.metric("خزينة الأرباح المعزولة 🔒", f"${saved_profits:.2f}")
col4.metric("الكاش المتاح للتداول", f"${usdt_balance:.2f}")
col5.metric("نسبة الصفقات الرابحة", f"{win_rate:.1f}%", f"{winning_trades} من {total_trades} صفقة")

st.divider()

# الصفقات المفتوحة حالياً
st.subheader(f"📊 الصفقات المفتوحة حالياً ({len(open_rows)} / 5)")
if open_rows:
    df_open = pd.DataFrame(open_rows)
    st.dataframe(df_open, use_container_width=True, hide_index=True)
else:
    st.info("لا توجد صفقات مفتوحة حالياً؛ البوت يبحث عن فرص جديدة في Binance.")

st.divider()

# الرسم البياني وسجل الصفقات المغلقة
st.subheader("📈 منحنى نمو الأرباح وسجل الصفقات المغلقة")

if trade_history:
    hist_df = pd.DataFrame(trade_history)
    hist_df["profit_usdt"] = hist_df["profit_usdt"].astype(float)
    hist_df["الربح التراكمي ($)"] = hist_df["profit_usdt"].cumsum()
    hist_df["رقم الصفقة"] = range(1, len(hist_df) + 1)

    st.line_chart(hist_df.set_index("رقم الصفقة")["الربح التراكمي ($)"])

    display_cols = []
    rename_map = {
        "pair": "العملة",
        "entry_price": "سعر الدخول",
        "exit_price": "سعر الخروج",
        "profit_usdt": "صافي الربح ($)",
        "profit_pct": "النسبة (%)",
        "reason": "سبب الإغلاق",
        "exit_time": "وقت الإغلاق"
    }
    for col in rename_map:
        if col in hist_df.columns:
            display_cols.append(col)

    df_show = hist_df[display_cols].rename(columns=rename_map).iloc[::-1]
    st.dataframe(df_show, use_container_width=True, hide_index=True)
else:
    st.info("لا توجد صفقات مغلقة في السجل حتى الآن.")
