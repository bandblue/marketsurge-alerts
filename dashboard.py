import os
import sys
import base64
import subprocess
from datetime import datetime
import requests
import numpy as np
import pandas as pd
import yfinance as yf
import streamlit as st
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from google import genai
from google.genai import types

st.set_page_config(page_title="AI MarketSurge & Best Stocks Terminal", layout="wide")
st.title("📈 AI MarketSurge & Best Stocks Terminal")

GITHUB_RAW_BASE = "https://raw.githubusercontent.com/bandblue/marketsurge-alerts/main"
SYNC_FILES = [
    "marketsurge_rankings.csv",
    "marketsurge_actionable_setups.csv",
    "marketsurge_hh_hl_setups.csv",
    "josh_brown_best_stocks.csv",
    "scan_history.csv",
]


def sync_from_github_if_newer():
    """Pulls the latest cloud-scanned CSVs from GitHub on startup so local matches cloud."""
    for fname in SYNC_FILES:
        try:
            r = requests.get(f"{GITHUB_RAW_BASE}/{fname}", timeout=8)
            if r.status_code == 200 and len(r.content) > 20:
                with open(fname, "wb") as f:
                    f.write(r.content)
        except Exception:
            pass


if "initial_cloud_pull_done" not in st.session_state:
    sync_from_github_if_newer()
    st.session_state["initial_cloud_pull_done"] = True


# --- MARKET DIRECTION ("M" IN CAN SLIM) ---
@st.cache_data(ttl=900)
def get_market_pulse():
    status_data = {}
    for idx in ["SPY", "QQQ"]:
        df = yf.Ticker(idx).history(period="6mo").dropna(subset=["Close"])
        close = float(df["Close"].iloc[-1])
        ema21 = float(df["Close"].ewm(span=21).mean().iloc[-1])
        sma50 = float(df["Close"].rolling(50).mean().iloc[-1])
        status_data[idx] = {
            "close": round(close, 2),
            "above_21": close > ema21,
            "above_50": close > sma50,
        }
    return status_data


pulse = get_market_pulse()
spy_ok = pulse["SPY"]["above_21"] and pulse["SPY"]["above_50"]
qqq_ok = pulse["QQQ"]["above_21"] and pulse["QQQ"]["above_50"]
above_50s = pulse["SPY"]["above_50"] and pulse["QQQ"]["above_50"]

if spy_ok and qqq_ok:
    st.success(
        f"**Market Pulse (M): CONFIRMED UPTREND** — "
        f"SPY (${pulse['SPY']['close']}) & QQQ (${pulse['QQQ']['close']}) are both trading above their 21-day EMA and 50-day SMA. Normal breakout buying is favored."
    )
elif above_50s:
    st.warning(
        f"**Market Pulse (M): UPTREND UNDER PRESSURE** — "
        f"SPY (${pulse['SPY']['close']}) & QQQ (${pulse['QQQ']['close']}) are holding above their 50-day SMA but testing short-term 21-day EMA support. Be selective with new buys."
    )
else:
    st.error(
        f"**Market Pulse (M): MARKET IN CORRECTION** — "
        f"SPY (${pulse['SPY']['close']}) or QQQ (${pulse['QQQ']['close']}) has broken below its 50-day SMA. Protect capital and wait for a Follow-Through Day."
    )


# --- SIDEBAR: ONE-CLICK DATA REFRESH, GITHUB SYNC & CHART TIMEFRAME ---
st.sidebar.header("🔄 Market Data Controls")

if os.path.exists("marketsurge_actionable_setups.csv"):
    last_mod = datetime.fromtimestamp(os.path.getmtime("marketsurge_actionable_setups.csv"))
    st.sidebar.caption(f"Last synced: {last_mod.strftime('%b %d, %Y at %I:%M %p')}")

if st.sidebar.button("⬇️ Pull Latest Watchlists from GitHub", width="stretch"):
    sync_from_github_if_newer()
    st.rerun()

if st.sidebar.button("🔄 Refresh All Screeners Locally", type="primary", width="stretch"):
    with st.sidebar.status("Running full 4-step market scan...", expanded=True) as status:
        steps = [
            ("1/4 RS & Technical Screener (`screener.py`)", "screener.py"),
            ("2/4 Base Pattern & EPS Scanner (`base_and_eps_scanner.py`)", "base_and_eps_scanner.py"),
            ("3/4 Higher High / Higher Low (`hh_hl_screener.py`)", "hh_hl_screener.py"),
            ("4/4 Josh Brown Best Stocks (`best_stocks_screener.py`)", "best_stocks_screener.py"),
            ("5/5 Historical Persistence Tracker (history_tracker.py)", "history_tracker.py"),
        ]
        for label, script in steps:
            if not os.path.exists(script):
                continue
            st.write(f"Running {label}...")
            res = subprocess.run([sys.executable, script], capture_output=True, text=True)
            if res.returncode != 0:
                status.update(label=f"Error in {script}", state="error")
                st.sidebar.error(res.stderr)
                st.stop()

        status.update(label="All scans complete! Reloading dashboard...", state="complete")
        st.rerun()

if st.sidebar.button("☁️ Sync Watchlists to GitHub", width="stretch"):
    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not gh_token:
        st.sidebar.error("GITHUB_TOKEN not found in environment variables.")
    else:
        with st.sidebar.status("Uploading all watchlists to GitHub cloud...", expanded=True) as sync_status:
            headers = {
                "Authorization": f"Bearer {gh_token}",
                "Accept": "application/vnd.github+json",
            }
            uploaded = 0
            for fname in SYNC_FILES:
                if not os.path.exists(fname):
                    continue
                api_url = f"https://api.github.com/repos/bandblue/marketsurge-alerts/contents/{fname}"
                get_resp = requests.get(api_url, headers=headers, timeout=15)
                sha = get_resp.json().get("sha") if get_resp.status_code == 200 else None

                with open(fname, "rb") as f:
                    encoded_csv = base64.b64encode(f.read()).decode("utf-8")

                payload = {
                    "message": f"Sync {fname} ({datetime.now().strftime('%Y-%m-%d %H:%M')})",
                    "content": encoded_csv,
                    "branch": "main",
                }
                if sha:
                    payload["sha"] = sha

                put_resp = requests.put(api_url, headers=headers, json=payload, timeout=15)
                if put_resp.status_code in (200, 201):
                    uploaded += 1
                else:
                    st.sidebar.error(f"Failed {fname}: {put_resp.status_code}")

            sync_status.update(label=f"Synced {uploaded} watchlist files to GitHub!", state="complete")

st.sidebar.header("📅 Chart Time Horizon")
TIMEFRAME_OPTIONS = ["5day", "10day", "1M", "3M", "6M", "1Y", "YTD"]
selected_timeframe = st.sidebar.radio(
    "Select Chart Timeframe (All Tabs):",
    options=TIMEFRAME_OPTIONS,
    index=5,
    horizontal=True,
    key="global_chart_timeframe",
)


def slice_by_timeframe(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    """Slices a daily OHLC DataFrame to the selected lookback horizon."""
    if df.empty:
        return df
    if tf == "YTD":
        current_year = df.index[-1].year
        ytd_slice = df[df.index.year == current_year]
        return ytd_slice.copy() if not ytd_slice.empty else df.tail(252).copy()
    bars_map = {
        "5day": 5,
        "10day": 10,
        "1M": 21,
        "3M": 63,
        "6M": 130,
        "1Y": 252,
    }
    return df.tail(bars_map.get(tf, 252)).copy()


# --- LOAD SAVED CSVs SAFELY ---
def prioritize_columns(df, priority_cols):
    if df is None or df.empty:
        return df
    ordered = [c for c in priority_cols if c in df.columns]
    remaining = [c for c in df.columns if c not in ordered]
    return df[ordered + remaining]


def order_display_df(df):
    if df is None or df.empty:
        return df
    # Primary columns stay upfront in exact order; history columns follow right after
    priority = [
        "Ticker", "Company", "Name", "Index",
        "Breakout_Score", "Best_Stock_Score", "RS_Rating", "Setup_Stage",
        "Pattern", "Base_Type", "Swing_Pivot", "Pivot_Price", "Pivot_Buy",
        "Pct_To_Swing_High", "Pct_From_Pivot", "Pct_From_High",
        "Stop_Loss", "Stop_Loss_7.5Pct", "Vol_5D_vs_50D", "Vol_Ratio",
        "EPS_Growth", "Close", "Price",
        "Trend_Status", "Streak_Days", "Days_On_List", "Score_Delta_5D", "Chg_Since_First", "First_Seen_Date",
    ]
    ordered = [c for c in priority if c in df.columns]
    remaining = [c for c in df.columns if c not in ordered]
    return df[ordered + remaining]


def load_csv_safe(fname: str) -> pd.DataFrame:
    if os.path.exists(fname) and os.path.getsize(fname) > 5:
        try:
            return pd.read_csv(fname)
        except Exception:
            return pd.DataFrame()
    return pd.DataFrame()


def attach_history_columns(df: pd.DataFrame, hist_df: pd.DataFrame, list_name: str = None) -> pd.DataFrame:
    """Computes and attaches Trend_Status, Streak_Days, Days_On_List, Score_Delta_5D & Chg_Since_First from scan_history.csv."""
    if df is None or df.empty or hist_df is None or hist_df.empty:
        return df
    if "Ticker" not in df.columns or "Ticker" not in hist_df.columns:
        return df

    sub_hist = hist_df.copy()
    if list_name and "List_Name" in sub_hist.columns:
        filtered_hist = sub_hist[sub_hist["List_Name"] == list_name]
        if not filtered_hist.empty:
            sub_hist = filtered_hist

    if "Scan_Date" not in sub_hist.columns:
        return df

    sub_hist = sub_hist.sort_values("Scan_Date").drop_duplicates(subset=["Ticker", "Scan_Date"], keep="last")
    all_dates = sorted(sub_hist["Scan_Date"].dropna().unique())
    latest_date = all_dates[-1] if all_dates else None

    records = []
    for ticker, grp in sub_hist.groupby("Ticker"):
        grp = grp.sort_values("Scan_Date")
        days_on_list = len(grp)
        first_date = grp["Scan_Date"].iloc[0]

        t_dates = set(grp["Scan_Date"])
        streak = 0
        for d in reversed(all_dates):
            if d in t_dates:
                streak += 1
            else:
                break

        scores = pd.to_numeric(grp["Score"], errors="coerce").dropna()
        score_delta_5d = round(float(scores.iloc[-1] - scores.iloc[max(0, len(scores) - 5)]), 1) if len(scores) >= 2 else 0.0

        prices = pd.to_numeric(grp["Price"], errors="coerce").dropna() if "Price" in grp.columns else pd.Series(dtype=float)
        chg_since_first = (
            round(((float(prices.iloc[-1]) / float(prices.iloc[0])) - 1.0) * 100.0, 1)
            if len(prices) >= 2 and float(prices.iloc[0]) > 0
            else 0.0
        )

        if days_on_list == 1 and grp["Scan_Date"].iloc[-1] == latest_date:
            trend = "🆕 NEW"
        elif score_delta_5d >= 3 or chg_since_first >= 3.0:
            trend = "🔥 HEATING UP"
        elif score_delta_5d <= -3 or chg_since_first <= -3.0:
            trend = "❄️ COOLING"
        else:
            trend = "➡️ STEADY"

        records.append({
            "Ticker": ticker,
            "Trend_Status": trend,
            "Streak_Days": streak,
            "Days_On_List": days_on_list,
            "Score_Delta_5D": score_delta_5d,
            "Chg_Since_First": chg_since_first,
            "First_Seen_Date": first_date,
        })

    if not records:
        return df

    metrics_df = pd.DataFrame(records)
    drop_existing = [c for c in metrics_df.columns if c != "Ticker" and c in df.columns]
    base_df = df.drop(columns=drop_existing) if drop_existing else df
    return base_df.merge(metrics_df, on="Ticker", how="left")


df_all = load_csv_safe("marketsurge_rankings.csv")
df_history = load_csv_safe("scan_history.csv")

df_setups = load_csv_safe("marketsurge_actionable_setups.csv")
df_setups = attach_history_columns(df_setups, df_history, list_name="CANSLIM")
df_setups = prioritize_columns(df_setups, ["Ticker", "Company", "Name", "RS_Rating", "Pattern", "Base_Type", "Pivot_Price", "Pivot_Buy", "Pct_From_Pivot", "Vol_Ratio", "EPS_Growth", "Trend_Status", "Streak_Days", "Days_On_List", "Score_Delta_5D", "Chg_Since_First", "First_Seen_Date"])

df_hh_hl = load_csv_safe("marketsurge_hh_hl_setups.csv")
df_hh_hl = attach_history_columns(df_hh_hl, df_history, list_name="HH_HL")
df_hh_hl = prioritize_columns(df_hh_hl, ["Ticker", "Company", "Name", "Breakout_Score", "Setup_Stage", "Swing_Pivot", "Pct_To_Swing_High", "Stop_Loss", "Vol_5D_vs_50D", "RS_Rating", "Trend_Status", "Streak_Days", "Days_On_List", "Score_Delta_5D", "Chg_Since_First", "First_Seen_Date"])

df_best = load_csv_safe("josh_brown_best_stocks.csv")
df_best = attach_history_columns(df_best, df_history, list_name="BEST_STOCKS")
df_best = prioritize_columns(df_best, ["Ticker", "Company", "Name", "Best_Stock_Score", "RS_Rating", "Close", "Pct_From_High", "Vol_Ratio", "EPS_Growth", "Trend_Status", "Streak_Days", "Days_On_List", "Score_Delta_5D", "Chg_Since_First", "First_Seen_Date"])


def render_setup_trajectory(symbol: str):
    if df_history.empty or "Ticker" not in df_history.columns:
        return
    sub = df_history[df_history["Ticker"] == symbol].copy()
    if sub.empty:
        st.caption("No multi-day scan history logged for this ticker yet.")
        return

    sub = sub.sort_values("Scan_Date").drop_duplicates(subset=["Scan_Date"], keep="last")
    sub["Score"] = pd.to_numeric(sub["Score"], errors="coerce")
    sub = sub.dropna(subset=["Score"])
    if sub.empty:
        return

    fig_t = make_subplots(specs=[[{"secondary_y": True}]])
    fig_t.add_trace(
        go.Bar(x=sub["Scan_Date"], y=sub["Score"], name="Setup / RS Score", marker_color="#2563EB", opacity=0.75),
        secondary_y=False,
    )

    if "Pct_To_Pivot" in sub.columns and pd.to_numeric(sub["Pct_To_Pivot"], errors="coerce").notna().any():
        piv_series = pd.to_numeric(sub["Pct_To_Pivot"], errors="coerce")
        fig_t.add_trace(
            go.Scatter(x=sub["Scan_Date"], y=piv_series, name="% Dist to Pivot", mode="lines+markers", line=dict(color="#EA580C", width=2.5)),
            secondary_y=True,
        )
        fig_t.update_yaxes(title_text="% to Pivot", showgrid=False, secondary_y=True)
    elif "Price" in sub.columns and pd.to_numeric(sub["Price"], errors="coerce").notna().any():
        price_series = pd.to_numeric(sub["Price"], errors="coerce")
        fig_t.add_trace(
            go.Scatter(x=sub["Scan_Date"], y=price_series, name="Close Price ($)", mode="lines+markers", line=dict(color="#F97316", width=2.5)),
            secondary_y=True,
        )
        fig_t.update_yaxes(title_text="Price ($)", showgrid=False, secondary_y=True)

    fig_t.update_layout(
        title=f"{symbol} — Scan Trajectory ({len(sub)} Scan Days Logged)",
        height=240,
        template="plotly_dark",
        margin=dict(l=10, r=10, t=38, b=10),
        legend=dict(orientation="h", y=1.15, x=0),
    )
    fig_t.update_yaxes(title_text="Score", range=[0, 105], secondary_y=False)
    st.plotly_chart(fig_t, width="stretch")


# --- UNIFIED 5-PANE CAN SLIM CHART & RISK CALCULATOR ---
def render_compound_tear_sheet(symbol: str, source_df: pd.DataFrame, timeframe_label: str = "1Y", key_prefix: str = "cs"):
    hist = yf.Ticker(symbol).history(period="2y").dropna(subset=["Close"])
    spy_hist = yf.Ticker("SPY").history(period="2y").dropna(subset=["Close"])
    if hist.empty:
        st.warning(f"No historical price data found for `{symbol}`.")
        return

    hist.index = hist.index.tz_localize(None).normalize()
    if not spy_hist.empty:
        spy_hist.index = spy_hist.index.tz_localize(None).normalize()
        hist["RS_Line"] = (hist["Close"] / spy_hist["Close"].reindex(hist.index).ffill()) * 100
    else:
        hist["RS_Line"] = 100.0

    hist["SMA_21"] = hist["Close"].ewm(span=21).mean()
    hist["SMA_50"] = hist["Close"].rolling(50).mean()
    hist["Vol_50_Avg"] = hist["Volume"].rolling(50).mean()

    price_dir = np.sign(hist["Close"].diff()).fillna(0)
    hist["OBV"] = (price_dir * hist["Volume"]).cumsum()
    hist["OBV_EMA20"] = hist["OBV"].ewm(span=20, adjust=False).mean()

    delta = hist["Close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    hist["RSI_14"] = 100 - (100 / (1 + rs))

    ema12 = hist["Close"].ewm(span=12, adjust=False).mean()
    ema26 = hist["Close"].ewm(span=26, adjust=False).mean()
    hist["MACD"] = ema12 - ema26
    hist["MACD_Signal"] = hist["MACD"].ewm(span=9, adjust=False).mean()
    hist["MACD_Hist"] = hist["MACD"] - hist["MACD_Signal"]

    plot_df = slice_by_timeframe(hist, timeframe_label)
    row_match = (
        source_df[source_df["Ticker"] == symbol]
        if (source_df is not None and not source_df.empty and "Ticker" in source_df.columns)
        else pd.DataFrame()
    )

    col_chart, col_right = st.columns([2.2, 1])

    with col_chart:
        st.subheader(f"📊 {symbol} Multi-Pane Chart ({timeframe_label}): Price, Volume, OBV, RSI & MACD")
        fig = make_subplots(
            rows=5, cols=1, shared_xaxes=True, vertical_spacing=0.025,
            row_heights=[0.44, 0.13, 0.14, 0.14, 0.15],
            specs=[
                [{"secondary_y": True}],
                [{"secondary_y": False}],
                [{"secondary_y": False}],
                [{"secondary_y": False}],
                [{"secondary_y": False}],
            ],
        )

        fig.add_trace(
            go.Candlestick(
                x=plot_df.index, open=plot_df["Open"], high=plot_df["High"],
                low=plot_df["Low"], close=plot_df["Close"], name=symbol
            ),
            row=1, col=1, secondary_y=False
        )
        fig.add_trace(
            go.Scatter(x=plot_df.index, y=plot_df["SMA_21"], line=dict(color="#00b4d8", width=1.2), name="21-Day EMA"),
            row=1, col=1, secondary_y=False
        )
        fig.add_trace(
            go.Scatter(x=plot_df.index, y=plot_df["SMA_50"], line=dict(color="#e63946", width=1.5), name="50-Day SMA"),
            row=1, col=1, secondary_y=False
        )
        fig.add_trace(
            go.Scatter(
                x=plot_df.index, y=plot_df["RS_Line"],
                line=dict(color="#3b82f6", width=2.2),
                name="RS Line vs SPY"
            ),
            row=1, col=1, secondary_y=True
        )

        vol_colors = ["#22c55e" if c >= o else "#ef4444" for c, o in zip(plot_df["Close"], plot_df["Open"])]
        fig.add_trace(
            go.Bar(x=plot_df.index, y=plot_df["Volume"], marker_color=vol_colors, opacity=0.75, name="Volume"),
            row=2, col=1
        )
        fig.add_trace(
            go.Scatter(x=plot_df.index, y=plot_df["Vol_50_Avg"], line=dict(color="#eab308", width=1.4), name="50D Vol Avg"),
            row=2, col=1
        )

        fig.add_trace(
            go.Scatter(x=plot_df.index, y=plot_df["OBV"], line=dict(color="#10b981", width=1.8), name="OBV"),
            row=3, col=1
        )
        fig.add_trace(
            go.Scatter(x=plot_df.index, y=plot_df["OBV_EMA20"], line=dict(color="#94a3b8", width=1.1, dash="dot"), name="OBV 20 EMA"),
            row=3, col=1
        )

        fig.add_trace(
            go.Scatter(x=plot_df.index, y=plot_df["RSI_14"], line=dict(color="#c084fc", width=1.7), name="RSI (14)"),
            row=4, col=1
        )
        fig.add_hline(y=70, line_dash="dash", line_color="#ef4444", line_width=1, row=4, col=1)
        fig.add_hline(y=30, line_dash="dash", line_color="#22c55e", line_width=1, row=4, col=1)

        hist_colors = ["#22c55e" if val >= 0 else "#ef4444" for val in plot_df["MACD_Hist"]]
        fig.add_trace(
            go.Bar(x=plot_df.index, y=plot_df["MACD_Hist"], marker_color=hist_colors, opacity=0.5, name="MACD Hist"),
            row=5, col=1
        )
        fig.add_trace(
            go.Scatter(x=plot_df.index, y=plot_df["MACD"], line=dict(color="#38bdf8", width=1.6), name="MACD (12,26)"),
            row=5, col=1
        )
        fig.add_trace(
            go.Scatter(x=plot_df.index, y=plot_df["MACD_Signal"], line=dict(color="#f97316", width=1.6), name="Signal (9)"),
            row=5, col=1
        )

        last_close_val = float(plot_df["Close"].dropna().iloc[-1]) if not plot_df["Close"].dropna().empty else 100.0
        default_entry = last_close_val
        default_stop = round(default_entry * 0.925, 2)

        if not row_match.empty:
            r0 = row_match.iloc[0]
            if "Pivot_Buy" in r0 and pd.notna(r0["Pivot_Buy"]):
                pivot = float(r0["Pivot_Buy"])
                buy_max = float(r0.get("Buy_Zone_Max", round(pivot * 1.05, 2)))
                stop_loss = float(r0.get("Stop_Loss_7.5Pct", round(pivot * 0.925, 2)))
                default_entry = pivot
                default_stop = stop_loss
                fig.add_hrect(y0=pivot, y1=buy_max, fillcolor="green", opacity=0.15, line_width=0, annotation_text="5% Buy Zone", row=1, col=1, secondary_y=False)
                fig.add_hline(y=pivot, line_dash="dash", line_color="green", annotation_text=f"Pivot: ${pivot}", row=1, col=1, secondary_y=False)
                fig.add_hline(y=stop_loss, line_dash="dot", line_color="red", annotation_text=f"7.5% Stop: ${stop_loss}", row=1, col=1, secondary_y=False)
            elif "Swing_Pivot" in r0 and pd.notna(r0["Swing_Pivot"]):
                pivot = float(r0["Swing_Pivot"])
                default_entry = pivot
                fig.add_hline(y=pivot, line_dash="dash", line_color="green", annotation_text=f"Swing Pivot: ${pivot}", row=1, col=1, secondary_y=False)
                if "Stop_Loss" in r0 and pd.notna(r0["Stop_Loss"]):
                    default_stop = float(r0["Stop_Loss"])
                    fig.add_hline(y=default_stop, line_dash="dot", line_color="red", annotation_text=f"Stop: ${default_stop}", row=1, col=1, secondary_y=False)
            elif "52W_High" in r0 and pd.notna(r0["52W_High"]):
                pivot = float(r0["52W_High"])
                fig.add_hline(y=pivot, line_dash="dash", line_color="green", annotation_text=f"52W High: ${pivot}", row=1, col=1, secondary_y=False)
                if "SMA_50_Stop" in r0 and pd.notna(r0["SMA_50_Stop"]):
                    default_stop = float(r0["SMA_50_Stop"])
                    fig.add_hline(y=default_stop, line_dash="dot", line_color="red", annotation_text=f"50D Stop: ${default_stop}", row=1, col=1, secondary_y=False)

        x_tick_fmt = "%b %d" if timeframe_label in ("5day", "10day", "1M") else "%b '%y"

        fig.update_layout(
            height=980,
            xaxis_rangeslider_visible=False,
            xaxis2_rangeslider_visible=False,
            xaxis3_rangeslider_visible=False,
            xaxis4_rangeslider_visible=False,
            xaxis5_rangeslider_visible=False,
            template="plotly_dark",
            margin=dict(l=10, r=10, t=25, b=10)
        )
        fig.update_yaxes(title_text="Price ($)", row=1, col=1, secondary_y=False)
        fig.update_yaxes(title_text="RS Line", showgrid=False, row=1, col=1, secondary_y=True)
        fig.update_yaxes(title_text="Vol", row=2, col=1)
        fig.update_yaxes(title_text="OBV", row=3, col=1)
        fig.update_yaxes(title_text="RSI", range=[0, 100], row=4, col=1)
        fig.update_yaxes(title_text="MACD", row=5, col=1)
        fig.update_xaxes(tickformat=x_tick_fmt)
        st.plotly_chart(fig, width="stretch", key=f"{key_prefix}_chart_{symbol}")

    with col_right:
        st.subheader("🧮 Position Size & Risk Calculator")
        with st.container(border=True):
            st.caption(f"Auto-loaded for **{symbol}**")
            acct_size = st.number_input("Account Size ($)", min_value=1000.0, value=100000.0, step=5000.0, format="%.2f", key=f"{key_prefix}_acct_{symbol}")
            risk_pct = st.slider("Max Account Risk per Trade (%)", min_value=0.25, max_value=3.0, value=1.0, step=0.25, key=f"{key_prefix}_risk_{symbol}")

            c1, c2 = st.columns(2)
            entry_price = c1.number_input("Entry / Pivot ($)", min_value=0.01, value=float(round(default_entry, 2)), step=0.50, format="%.2f", key=f"{key_prefix}_entry_{symbol}")
            stop_price = c2.number_input("Stop-Loss ($)", min_value=0.01, value=float(round(default_stop, 2)), step=0.50, format="%.2f", key=f"{key_prefix}_stop_{symbol}")

            risk_per_share = entry_price - stop_price
            if pd.isna(risk_per_share) or risk_per_share <= 0:
                st.error("Stop-Loss must be lower than Entry Price.")
            else:
                max_dollar_risk = acct_size * (risk_pct / 100.0)
                shares_to_buy = int(max_dollar_risk // risk_per_share)
                position_cost = shares_to_buy * entry_price
                portfolio_wt = (position_cost / acct_size) * 100
                stop_pct_actual = (risk_per_share / entry_price) * 100
                target_20_price = entry_price * 1.20
                est_20_gain = shares_to_buy * (target_20_price - entry_price)

                m1, m2 = st.columns(2)
                m1.metric("Shares to Buy", f"{shares_to_buy:,}")
                m2.metric("Position Cost", f"${position_cost:,.2f}", f"{portfolio_wt:.1f}% of Acct")

                m3, m4 = st.columns(2)
                m3.metric("Max Dollar Risk", f"-${shares_to_buy * risk_per_share:,.2f}", f"-{stop_pct_actual:.1f}% Stop")
                m4.metric("+20% Target Gain", f"+${est_20_gain:,.2f}", f"${target_20_price:,.2f}")

        st.divider()
        render_setup_trajectory(symbol)


# ==============================================================================
# MAIN 3-TAB TERMINAL
# ==============================================================================
tab_best, tab_canslim, tab_hh_hl = st.tabs([
    "🏆 Josh Brown Best Stocks",
    "🎯 CAN SLIM Base Setups",
    "📈 Higher Highs & Higher Lows",
])

# ------------------------------------------------------------------------------
# TAB 1: JOSH BROWN BEST STOCKS IN THE MARKET (WATCHLIST TOP + CHART BOTTOM)
# ------------------------------------------------------------------------------
with tab_best:
    st.subheader("🏆 Best Stocks in the Market — Institutional Trend & Tear Sheet")

    wl_head, wl_f1, wl_f2, wl_f3 = st.columns([1.8, 1.2, 1.1, 1.1])
    wl_head.markdown("### 📋 `josh_brown_best_stocks.csv` Watchlist")
    zone_filter = wl_f1.selectbox(
        "Entry Zone Filter:",
        ["All Zones", "BREAKOUT_ZONE", "PULLBACK_SUPPORT", "TRENDING_UP"],
        key="jb_zone_filter",
    )
    custom_ticker = wl_f2.text_input(
        "Lookup Any Ticker (e.g. A, BIIB):",
        value="",
        key="jb_custom_ticker",
    ).strip().upper()
    filter_table_to_selected = wl_f3.checkbox(
        "Filter table to selected row",
        value=False,
        key="jb_filter_table_to_selected",
    )
    st.caption("Click the selection box on the left of any stock row below to update the chart below.")

    default_ticker = (
        str(df_best["Ticker"].iloc[0])
        if (not df_best.empty and "Ticker" in df_best.columns)
        else "SN"
    )
    table_clicked_ticker = None

    if df_best.empty:
        st.info("No rows in `josh_brown_best_stocks.csv` yet. Run **MarketSurge Daily Pre-Market Scan** in GitHub Actions or click **Pull Latest Watchlists from GitHub**.")
    else:
        filtered_best = df_best.copy()
        if zone_filter != "All Zones" and "Entry_Zone" in filtered_best.columns:
            filtered_best = filtered_best[filtered_best["Entry_Zone"].str.contains(zone_filter, na=False)]
        filtered_best = filtered_best.reset_index(drop=True)

        prev_sel = st.session_state.get("jb_watchlist_table", {}).get("selection", {}).get("rows", [])
        if filter_table_to_selected and prev_sel and prev_sel[0] < len(filtered_best):
            table_clicked_ticker = str(filtered_best.iloc[prev_sel[0]]["Ticker"])
            display_best_df = filtered_best.iloc[[prev_sel[0]]].reset_index(drop=True)
        else:
            display_best_df = filtered_best

        best_table_event = st.dataframe(
            order_display_df(display_best_df),
            width="stretch",
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key="jb_watchlist_table",
        )
        selected_rows = best_table_event.selection.rows if best_table_event else []
        if selected_rows and "Ticker" in display_best_df.columns:
            table_clicked_ticker = str(display_best_df.iloc[selected_rows[0]]["Ticker"])

        b_exp1, b_exp2 = st.columns([1, 2])
        jb_fidelity_csv = display_best_df[["Ticker"]].rename(columns={"Ticker": "Symbol"}).to_csv(index=False)
        b_exp1.download_button(
            label="📥 Download Best Stocks CSV (Fidelity)",
            data=jb_fidelity_csv,
            file_name="JoshBrown_BestStocks.csv",
            mime="text/csv",
            width="stretch",
        )
        b_exp2.text_input(
            "Copy & paste Best Stocks tickers into Fidelity Watch List:",
            value=", ".join(display_best_df["Ticker"].tolist()),
            key="jb_copy_tickers",
        )

    st.divider()
    active_best_ticker = table_clicked_ticker or custom_ticker or default_ticker
    render_compound_tear_sheet(active_best_ticker, df_best, timeframe_label=selected_timeframe, key_prefix="jb")


# ------------------------------------------------------------------------------
# TAB 2: CAN SLIM BASE SETUPS (CLICK-TO-CHART + 5-PANE CHART + AI ANALYST)
# ------------------------------------------------------------------------------
with tab_canslim:
    st.sidebar.divider()
    st.sidebar.header("CAN SLIM Screener Filters")
    min_rs = st.sidebar.slider("Minimum RS Rating", 1, 99, 85)
    blue_dot_only = st.sidebar.checkbox("🔵 Blue Dot Only (RS Line at 52W High)", value=False)
    macd_filter = st.sidebar.multiselect(
        "MACD Signal",
        ["Bullish", "Turning Up", "Bearish"],
        default=["Bullish", "Turning Up", "Bearish"],
    )
    stage2_only = st.sidebar.checkbox("Stage 2 Uptrend Only (Price > 50SMA > 200SMA)", value=True)
    acc_filter = st.sidebar.multiselect("Acc/Dist Grade", ["A", "B", "C", "D", "E"], default=["A", "B", "C"])

    # --- Actionable Setup Filters ---
    bases_only = st.sidebar.checkbox("Real Bases Only (Drop Extended)", value=False)
    max_pivot_dist = st.sidebar.slider("Max % Below Pivot", 0.0, 20.0, 20.0, step=0.5)
    min_eps_yoy = st.sidebar.number_input("Min EPS YoY % (-100 = ignore)", value=-100.0, step=5.0)
    min_sales_yoy = st.sidebar.number_input("Min Sales YoY % (-100 = ignore)", value=-100.0, step=5.0)

    if df_all.empty or df_setups.empty:
        st.warning("No CAN SLIM scan files found yet. Click **Pull Latest Watchlists from GitHub** in the sidebar.")
    else:
        filtered_df = df_all[
            (df_all["RS_Rating"] >= min_rs) &
            (df_all["Acc_Dist"].isin(acc_filter))
        ]
        if stage2_only:
            filtered_df = filtered_df[filtered_df["Stage2_Trend"] == True]
        if blue_dot_only and "Blue_Dot" in filtered_df.columns:
            filtered_df = filtered_df[filtered_df["Blue_Dot"] == True]

        display_setups = df_setups.copy()
        if "RS_Rating" in display_setups.columns:
            display_setups = display_setups[display_setups["RS_Rating"] >= min_rs]
        if "Acc_Dist" in display_setups.columns and acc_filter:
            display_setups = display_setups[display_setups["Acc_Dist"].isin(acc_filter)]
        if blue_dot_only and "Blue_Dot" in display_setups.columns:
            display_setups = display_setups[display_setups["Blue_Dot"] == "🔵 YES"]
        if macd_filter and "MACD_Signal" in display_setups.columns:
            pattern_str = "|".join(macd_filter)
            display_setups = display_setups[display_setups["MACD_Signal"].astype(str).str.contains(pattern_str, na=False)]
        if bases_only and "Pattern" in display_setups.columns:
            display_setups = display_setups[~display_setups["Pattern"].astype(str).str.contains("Extended", na=False)]
        if max_pivot_dist < 20.0 and "Pct_From_Pivot" in display_setups.columns:
            display_setups = display_setups[pd.to_numeric(display_setups["Pct_From_Pivot"], errors="coerce") >= -max_pivot_dist]
        if min_eps_yoy > -100.0 and "EPS_YoY_Pct" in display_setups.columns:
            display_setups = display_setups[pd.to_numeric(display_setups["EPS_YoY_Pct"], errors="coerce") >= min_eps_yoy]
        if min_sales_yoy > -100.0 and "Sales_YoY_Pct" in display_setups.columns:
            display_setups = display_setups[pd.to_numeric(display_setups["Sales_YoY_Pct"], errors="coerce") >= min_sales_yoy]

        display_setups = display_setups.reset_index(drop=True)

        st.subheader("🎯 Actionable Base Setups (Stage 2 + RS ≥ 85 + ATR% ≥ 1.2%) *(Click any row to filter chart below)*")
        cs_table_event = st.dataframe(
            order_display_df(display_setups),
            width="stretch",
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key="cs_watchlist_table",
        )
        cs_selected_rows = cs_table_event.selection.rows if cs_table_event else []
        cs_clicked_ticker = (
            str(display_setups.iloc[cs_selected_rows[0]]["Ticker"])
            if (cs_selected_rows and "Ticker" in display_setups.columns)
            else None
        )

        if not display_setups.empty:
            c_exp1, c_exp2 = st.columns([1, 2])
            fidelity_csv = display_setups[["Ticker"]].rename(columns={"Ticker": "Symbol"}).to_csv(index=False)
            c_exp1.download_button(
                label="📥 Download Fidelity Watchlist CSV",
                data=fidelity_csv,
                file_name="MarketSurge_Breakouts.csv",
                mime="text/csv",
                width="stretch",
            )
            ticker_list_str = ", ".join(display_setups["Ticker"].tolist())
            c_exp2.text_input("Or copy & paste tickers into Fidelity Watch List:", value=ticker_list_str)
        st.divider()

        col_chart, col_right = st.columns([2.2, 1])

        with col_chart:
            st.subheader(f"📊 Multi-Pane Chart ({selected_timeframe}): Price, Volume, OBV, RSI & MACD")
            source_df = display_setups if not display_setups.empty else df_all
            ticker_options = source_df["Ticker"].tolist()
            name_lookup = dict(zip(df_all["Ticker"], df_all["Company"])) if "Company" in df_all.columns else {}

            dropdown_ticker = st.selectbox(
                "Or Choose Stock From Dropdown:",
                ticker_options,
                format_func=lambda t: f"{t} — {name_lookup.get(t, t)}",
            )
            selected_ticker = cs_clicked_ticker if cs_clicked_ticker else dropdown_ticker

            hist = yf.Ticker(selected_ticker).history(period="2y").dropna(subset=["Close"])
            spy_hist = yf.Ticker("SPY").history(period="2y").dropna(subset=["Close"])

            hist.index = hist.index.tz_localize(None).normalize()
            spy_hist.index = spy_hist.index.tz_localize(None).normalize()

            hist["SMA_21"] = hist["Close"].ewm(span=21).mean()
            hist["SMA_50"] = hist["Close"].rolling(50).mean()
            hist["RS_Line"] = (hist["Close"] / spy_hist["Close"].reindex(hist.index).ffill()) * 100
            hist["Vol_50_Avg"] = hist["Volume"].rolling(50).mean()

            price_dir = np.sign(hist["Close"].diff()).fillna(0)
            hist["OBV"] = (price_dir * hist["Volume"]).cumsum()
            hist["OBV_EMA20"] = hist["OBV"].ewm(span=20, adjust=False).mean()

            delta = hist["Close"].diff()
            gain = delta.clip(lower=0).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
            loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
            rs = gain / loss.replace(0, np.nan)
            hist["RSI_14"] = 100 - (100 / (1 + rs))

            ema12 = hist["Close"].ewm(span=12, adjust=False).mean()
            ema26 = hist["Close"].ewm(span=26, adjust=False).mean()
            hist["MACD"] = ema12 - ema26
            hist["MACD_Signal"] = hist["MACD"].ewm(span=9, adjust=False).mean()
            hist["MACD_Hist"] = hist["MACD"] - hist["MACD_Signal"]

            plot_df = slice_by_timeframe(hist, selected_timeframe)
            setup_row = df_setups[df_setups["Ticker"] == selected_ticker]

            fig = make_subplots(
                rows=5, cols=1, shared_xaxes=True, vertical_spacing=0.025,
                row_heights=[0.44, 0.13, 0.14, 0.14, 0.15],
                specs=[
                    [{"secondary_y": True}],
                    [{"secondary_y": False}],
                    [{"secondary_y": False}],
                    [{"secondary_y": False}],
                    [{"secondary_y": False}],
                ],
            )

            fig.add_trace(
                go.Candlestick(
                    x=plot_df.index, open=plot_df["Open"], high=plot_df["High"],
                    low=plot_df["Low"], close=plot_df["Close"], name=selected_ticker
                ),
                row=1, col=1, secondary_y=False
            )
            fig.add_trace(
                go.Scatter(x=plot_df.index, y=plot_df["SMA_21"], line=dict(color="#00b4d8", width=1.2), name="21-Day EMA"),
                row=1, col=1, secondary_y=False
            )
            fig.add_trace(
                go.Scatter(x=plot_df.index, y=plot_df["SMA_50"], line=dict(color="#e63946", width=1.5), name="50-Day SMA"),
                row=1, col=1, secondary_y=False
            )
            fig.add_trace(
                go.Scatter(
                    x=plot_df.index, y=plot_df["RS_Line"],
                    line=dict(color="#3b82f6", width=2.2),
                    name="RS Line vs SPY"
                ),
                row=1, col=1, secondary_y=True
            )

            vol_colors = ["#22c55e" if c >= o else "#ef4444" for c, o in zip(plot_df["Close"], plot_df["Open"])]
            fig.add_trace(
                go.Bar(x=plot_df.index, y=plot_df["Volume"], marker_color=vol_colors, opacity=0.75, name="Volume"),
                row=2, col=1
            )
            fig.add_trace(
                go.Scatter(x=plot_df.index, y=plot_df["Vol_50_Avg"], line=dict(color="#eab308", width=1.4), name="50D Vol Avg"),
                row=2, col=1
            )

            fig.add_trace(
                go.Scatter(x=plot_df.index, y=plot_df["OBV"], line=dict(color="#10b981", width=1.8), name="OBV"),
                row=3, col=1
            )
            fig.add_trace(
                go.Scatter(x=plot_df.index, y=plot_df["OBV_EMA20"], line=dict(color="#94a3b8", width=1.1, dash="dot"), name="OBV 20 EMA"),
                row=3, col=1
            )

            fig.add_trace(
                go.Scatter(x=plot_df.index, y=plot_df["RSI_14"], line=dict(color="#c084fc", width=1.7), name="RSI (14)"),
                row=4, col=1
            )
            fig.add_hline(y=70, line_dash="dash", line_color="#ef4444", line_width=1, row=4, col=1)
            fig.add_hline(y=30, line_dash="dash", line_color="#22c55e", line_width=1, row=4, col=1)

            hist_colors = ["#22c55e" if val >= 0 else "#ef4444" for val in plot_df["MACD_Hist"]]
            fig.add_trace(
                go.Bar(x=plot_df.index, y=plot_df["MACD_Hist"], marker_color=hist_colors, opacity=0.5, name="MACD Hist"),
                row=5, col=1
            )
            fig.add_trace(
                go.Scatter(x=plot_df.index, y=plot_df["MACD"], line=dict(color="#38bdf8", width=1.6), name="MACD (12,26)"),
                row=5, col=1
            )
            fig.add_trace(
                go.Scatter(x=plot_df.index, y=plot_df["MACD_Signal"], line=dict(color="#f97316", width=1.6), name="Signal (9)"),
                row=5, col=1
            )

            last_close_cs = float(plot_df["Close"].dropna().iloc[-1]) if not plot_df["Close"].dropna().empty else 100.0
            default_entry = last_close_cs
            default_stop = round(default_entry * 0.925, 2)

            if not setup_row.empty and pd.notna(setup_row.iloc[0]["Pivot_Buy"]):
                pivot = float(setup_row.iloc[0]["Pivot_Buy"])
                buy_max = float(setup_row.iloc[0]["Buy_Zone_Max"])
                stop_loss = float(setup_row.iloc[0]["Stop_Loss_7.5Pct"])
                default_entry = pivot
                default_stop = stop_loss

                fig.add_hrect(y0=pivot, y1=buy_max, fillcolor="green", opacity=0.15, line_width=0, annotation_text="5% Buy Zone", row=1, col=1, secondary_y=False)
                fig.add_hline(y=pivot, line_dash="dash", line_color="green", annotation_text=f"Pivot: ${pivot}", row=1, col=1, secondary_y=False)
                fig.add_hline(y=stop_loss, line_dash="dot", line_color="red", annotation_text=f"7.5% Stop: ${stop_loss}", row=1, col=1, secondary_y=False)

            x_tick_fmt_cs = "%b %d" if selected_timeframe in ("5day", "10day", "1M") else "%b '%y"

            fig.update_layout(
                height=980,
                xaxis_rangeslider_visible=False,
                xaxis2_rangeslider_visible=False,
                xaxis3_rangeslider_visible=False,
                xaxis4_rangeslider_visible=False,
                xaxis5_rangeslider_visible=False,
                template="plotly_dark",
                margin=dict(l=10, r=10, t=25, b=10)
            )
            fig.update_yaxes(title_text="Price ($)", row=1, col=1, secondary_y=False)
            fig.update_yaxes(title_text="RS Line", showgrid=False, row=1, col=1, secondary_y=True)
            fig.update_yaxes(title_text="Vol", row=2, col=1)
            fig.update_yaxes(title_text="OBV", row=3, col=1)
            fig.update_yaxes(title_text="RSI", range=[0, 100], row=4, col=1)
            fig.update_yaxes(title_text="MACD", row=5, col=1)
            fig.update_xaxes(tickformat=x_tick_fmt_cs)
            st.plotly_chart(fig, width="stretch", key=f"cs_main_chart_{selected_ticker}")

        with col_right:
            st.subheader("🧮 Position Size & Risk Calculator")
            with st.container(border=True):
                st.caption(f"Auto-loaded for **{selected_ticker}** (7.5% CAN SLIM Stop Rule)")
                acct_size = st.number_input("Account Size ($)", min_value=1000.0, value=100000.0, step=5000.0, format="%.2f", key=f"cs_acct_{selected_ticker}")
                risk_pct = st.slider("Max Account Risk per Trade (%)", min_value=0.25, max_value=3.0, value=1.0, step=0.25, key=f"cs_risk_{selected_ticker}")

                c1, c2 = st.columns(2)
                entry_price = c1.number_input("Entry / Pivot ($)", min_value=0.01, value=float(round(default_entry, 2)), step=0.50, format="%.2f", key=f"cs_entry_{selected_ticker}")
                stop_price = c2.number_input("Stop-Loss ($)", min_value=0.01, value=float(round(default_stop, 2)), step=0.50, format="%.2f", key=f"cs_stop_{selected_ticker}")

                risk_per_share = entry_price - stop_price
                if pd.isna(risk_per_share) or risk_per_share <= 0:
                    st.error("Stop-Loss must be lower than Entry Price.")
                else:
                    max_dollar_risk = acct_size * (risk_pct / 100.0)
                    shares_to_buy = int(max_dollar_risk // risk_per_share)
                    position_cost = shares_to_buy * entry_price
                    portfolio_wt = (position_cost / acct_size) * 100
                    stop_pct_actual = (risk_per_share / entry_price) * 100
                    target_20_price = entry_price * 1.20
                    est_20_gain = shares_to_buy * (target_20_price - entry_price)

                    m1, m2 = st.columns(2)
                    m1.metric("Shares to Buy", f"{shares_to_buy:,}")
                    m2.metric("Position Cost", f"${position_cost:,.2f}", f"{portfolio_wt:.1f}% of Acct")

                    m3, m4 = st.columns(2)
                    m3.metric("Max Dollar Risk", f"-${shares_to_buy * risk_per_share:,.2f}", f"-{stop_pct_actual:.1f}% Stop")
                    m4.metric("+20% Target Gain", f"+${est_20_gain:,.2f}", f"${target_20_price:,.2f}")

            st.divider()

            st.subheader("🤖 Gemini CAN SLIM Assistant")
            latest_rsi = round(float(plot_df["RSI_14"].iloc[-1]), 1)
            obv_rising = float(plot_df["OBV"].iloc[-1]) > float(plot_df["OBV_EMA20"].iloc[-1])
            obv_trend_str = "Rising above 20D EMA" if obv_rising else "Below 20D EMA"

            user_q = st.text_area(
                "Ask about your watchlist or selected stock:",
                value=f"Analyze {selected_ticker}'s setup, Blue Dot RS status, OBV ({obv_trend_str}), RSI ({latest_rsi}), MACD momentum, EPS growth, and exact buy/stop levels."
            )
            if st.button("Ask AI Analyst", type="primary"):
                gemini_key = os.environ.get("GEMINI_API_KEY")
                if not gemini_key:
                    st.error("GEMINI_API_KEY not found in environment variables.")
                else:
                    with st.spinner("Analyzing watchlist & chart data..."):
                        client = genai.Client(api_key=gemini_key, http_options=types.HttpOptions(timeout=15000))
                        context_csv = df_setups.to_csv(index=False)
                        prompt = (
                            f"You are an IBD MarketSurge portfolio analyst. Here is today's screened CAN SLIM setup table:\n"
                            f"{context_csv}\n\nSelected ticker live technicals: {selected_ticker} | RSI(14): {latest_rsi} | OBV: {obv_trend_str}.\n"
                            f"User question: {user_q}\n"
                            f"Give a concise, actionable CAN SLIM assessment citing exact RS, Blue Dot status, OBV & RSI readings, "
                            f"MACD momentum, EPS/Sales YoY %, Acc/Dist grade, pivot price, 5% buy zone, and 7.5% stop-loss."
                        )
                        for m in ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]:
                            try:
                                resp = client.models.generate_content(model=m, contents=prompt)
                                st.markdown(resp.text)
                                break
                            except Exception:
                                continue

        with st.expander("📋 View Full Ranked Watchlist"):
            st.dataframe(order_display_df(filtered_df), width="stretch", hide_index=True)


# ------------------------------------------------------------------------------
# TAB 3: HIGHER HIGHS & HIGHER LOWS (CLICK-TO-CHART + BROAD-MARKET TABLE)
# ------------------------------------------------------------------------------
# ------------------------------------------------------------------------------
# TAB 3: HIGHER HIGHS & HIGHER LOWS (CLICK-TO-CHART + BROAD-MARKET TABLE)
# ------------------------------------------------------------------------------
with tab_hh_hl:
    st.subheader("📈 Broad-Market Higher Highs & Higher Lows (`marketsurge_hh_hl_setups.csv`)")
    if df_hh_hl.empty:
        st.info("No Higher High / Higher Low setups loaded yet. Click **Pull Latest Watchlists from GitHub** in the sidebar.")
    else:
        hh_filter = st.radio(
            "Filter by Setup Type:",
            [
                "All Setups",
                "POCKET_PIVOT (Ignition)",
                "COIL_21EMA (Early Base)",
                "PULLBACK_ENTRY (21 EMA)",
                "BREAKOUT_READY (Swing High)",
            ],
            horizontal=True,
        )

        # --- HH/HL Filter Row ---
        f_col1, f_col2, f_col3 = st.columns(3)
        with f_col1:
            min_hh_score = st.slider("Min Breakout Score", 0, 100, 0, key="hh_min_score")
        with f_col2:
            max_swing_dist = st.slider("Max % Below Swing High", 0.0, 20.0, 20.0, step=0.5, key="hh_max_dist")
        with f_col3:
            hh_trend_filter = st.multiselect(
                "Trend Status",
                ["🔥 HEATING UP", "🆕 NEW", "➡️ STEADY", "❄️ COOLING"],
                default=["🔥 HEATING UP", "🆕 NEW", "➡️ STEADY", "❄️ COOLING"],
                key="hh_trend_filter",
            )

        disp_hh = df_hh_hl.copy()
        if "Index" not in disp_hh.columns and not df_all.empty and "Index" in df_all.columns:
            disp_hh["Index"] = disp_hh["Ticker"].map(dict(zip(df_all["Ticker"], df_all["Index"]))).fillna("—")
        pcols = ["Ticker", "Company", "Index", "Breakout_Score", "Setup_Stage", "Swing_Pivot", "Pct_To_Swing_High", "Stop_Loss", "Vol_5D_vs_50D", "Trend_Status", "Streak_Days", "Days_On_List", "Score_Delta_5D", "Chg_Since_First", "First_Seen_Date"]
        disp_hh = disp_hh[[c for c in pcols if c in disp_hh.columns] + [c for c in disp_hh.columns if c not in pcols]]

        # Apply Setup Type radio filter
        if hh_filter != "All Setups" and "Setup_Type" in disp_hh.columns:
            disp_hh = disp_hh[disp_hh["Setup_Type"] == hh_filter]
        # Apply Min Breakout Score filter
        if min_hh_score > 0 and "Breakout_Score" in disp_hh.columns:
            disp_hh = disp_hh[pd.to_numeric(disp_hh["Breakout_Score"], errors="coerce") >= min_hh_score]
        # Apply Max % Below Swing High filter
        if max_swing_dist < 20.0 and "Pct_To_Swing_High" in disp_hh.columns:
            disp_hh = disp_hh[pd.to_numeric(disp_hh["Pct_To_Swing_High"], errors="coerce").abs()<= max_swing_dist]
        # Apply Trend Status filter
        if hh_trend_filter and "Trend_Status" in disp_hh.columns:
            disp_hh = disp_hh[disp_hh["Trend_Status"].isin(hh_trend_filter)]

        disp_hh = disp_hh.reset_index(drop=True)

        st.caption("Click the selection box on the left of any row to update the chart below.")
        hh_table_event = st.dataframe(
            order_display_df(disp_hh),
            width="stretch",
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key="hh_watchlist_table",
        )
        hh_selected_rows = hh_table_event.selection.rows if hh_table_event else []

        hh_exp1, hh_exp2 = st.columns([1, 2])
        hh_csv = disp_hh[["Ticker"]].rename(columns={"Ticker": "Symbol"}).to_csv(index=False)
        hh_exp1.download_button(
            label="📥 Download HH/HL Watchlist CSV (Fidelity)",
            data=hh_csv,
            file_name="HH_HL_Setups.csv",
            mime="text/csv",
            width="stretch",
        )
        hh_exp2.text_input(
    "Copy & paste HH/HL tickers into Fidelity Watch List:",
    value=", ".join(disp_hh["Ticker"].tolist()),
    key=f"hh_copy_tickers_{len(disp_hh)}_{min_hh_score}_{max_swing_dist}",
)

        if not disp_hh.empty and "Ticker" in disp_hh.columns:
            st.divider()
            active_hh_ticker = (
                str(disp_hh.iloc[hh_selected_rows[0]]["Ticker"])
                if hh_selected_rows
                else str(disp_hh.iloc[0]["Ticker"])
            )
            render_compound_tear_sheet(active_hh_ticker, disp_hh, timeframe_label=selected_timeframe, key_prefix="hh")