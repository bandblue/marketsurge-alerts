import os
import numpy as np
import pandas as pd
import yfinance as yf

RANKINGS_FILE = "marketsurge_rankings.csv"
OUTPUT_FILE = "marketsurge_hh_hl_setups.csv"


def compute_wilder_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100.0 - (100.0 / (1.0 + rs))


def score_breakout_readiness(
    pct_to_swing_high: float,
    rs_rating: float,
    blue_dot: bool,
    vol_ratio_5d: float,
    close: float,
    ema21: float,
    sma50: float,
    sma200: float,
    rsi: float,
) -> int:
    score = 0.0

    # 1. Proximity to Swing High (0 to 35 pts) - tighter to overhead pivot scores highest
    dist = max(0.0, pct_to_swing_high)
    if dist <= 1.5:
        score += 35.0
    elif dist <= 3.0:
        score += 30.0
    elif dist <= 5.0:
        score += 22.0
    elif dist <= 8.0:
        score += 14.0
    else:
        score += 6.0

    # 2. Relative Strength Leadership (0 to 30 pts)
    if rs_rating >= 95:
        score += 25.0
    elif rs_rating >= 90:
        score += 21.0
    elif rs_rating >= 85:
        score += 17.0
    elif rs_rating >= 80:
        score += 12.0
    else:
        score += 6.0

    if blue_dot:
        score += 5.0

    # 3. Volume Dry-Up / Seller Exhaustion (0 to 20 pts)
    if vol_ratio_5d <= 0.70:
        score += 20.0
    elif vol_ratio_5d <= 0.85:
        score += 15.0
    elif vol_ratio_5d <= 1.00:
        score += 10.0
    else:
        score += 4.0

    # 4. Trend Stacking & Momentum Zone (0 to 15 pts)
    if close > ema21 > sma50 > sma200:
        score += 9.0
    elif close > sma50 > sma200:
        score += 5.0

    if 55.0 <= rsi <= 72.0:
        score += 6.0
    elif 48.0 <= rsi < 55.0 or 72.0 < rsi <= 78.0:
        score += 3.0

    return int(round(min(score, 100.0)))


def main() -> None:
    if not os.path.exists(RANKINGS_FILE):
        print(f"{RANKINGS_FILE} not found. Run screener.py first.")
        return

    rankings = pd.read_csv(RANKINGS_FILE)
    if rankings.empty:
        print("Rankings file is empty.")
        return

    # Pre-filter to Stage 2 uptrends with solid RS (>= 75) to focus on institutional leaders
    candidates = rankings.copy()
    if "RS_Rating" in candidates.columns:
        candidates = candidates[candidates["RS_Rating"] >= 75]
    if "Stage2_Trend" in candidates.columns:
        candidates = candidates[candidates["Stage2_Trend"] == True]

    tickers = candidates["Ticker"].dropna().astype(str).str.strip().unique().tolist()
    if not tickers:
        print("No candidate tickers passed initial RS/Stage 2 filter.")
        pd.DataFrame().to_csv(OUTPUT_FILE, index=False)
        return

    print(f"Scanning {len(tickers)} Stage 2 candidates for Higher Highs & Higher Lows...")
    hist = yf.download(tickers, period="1y", interval="1d", group_by="ticker", progress=False, threads=True)
    is_multi = isinstance(hist.columns, pd.MultiIndex)

    meta_lookup = candidates.set_index("Ticker").to_dict(orient="index")
    results = []

    for ticker in tickers:
        try:
            df = hist[ticker].dropna(subset=["Close", "High", "Low", "Volume"]) if is_multi else hist.dropna(subset=["Close", "High", "Low", "Volume"])
        except KeyError:
            continue

        if len(df) < 65:
            continue

        close_s = df["Close"]
        high_s = df["High"]
        low_s = df["Low"]
        vol_s = df["Volume"]

        last_close = float(close_s.iloc[-1])
        ema21 = float(close_s.ewm(span=21, adjust=False).mean().iloc[-1])
        sma50 = float(close_s.rolling(50).mean().iloc[-1])
        sma200 = float(close_s.rolling(200).mean().iloc[-1]) if len(df) >= 200 else sma50

        if not (last_close > sma50 and sma50 >= sma200):
            continue

        # Identify two consecutive swing windows (prior 20-45 bars vs recent 5-20 bars)
        prior_window = df.iloc[-45:-20]
        recent_window = df.iloc[-20:-2]
        if prior_window.empty or recent_window.empty:
            continue

        prior_swing_high = float(prior_window["High"].max())
        prior_swing_low = float(prior_window["Low"].min())
        recent_swing_high = float(recent_window["High"].max())
        recent_swing_low = float(recent_window["Low"].min())

        # Structural Higher High & Higher Low confirmation
        has_hh = recent_swing_high > prior_swing_high
        has_hl = recent_swing_low > prior_swing_low and float(low_s.iloc[-5:].min()) >= recent_swing_low * 0.985

        if not (has_hh and has_hl):
            continue

        swing_pivot = round(max(recent_swing_high, float(high_s.iloc[-15:].max())), 2)
        pct_to_swing_high = round(((swing_pivot - last_close) / last_close) * 100.0, 2)
        dist_from_21ema = ((last_close - ema21) / ema21) * 100.0

        # Classify setup type
        if 0.0 <= pct_to_swing_high <= 3.5:
            setup_type = "BREAKOUT_READY (Swing High)"
        elif -1.5 <= dist_from_21ema <= 2.5 and pct_to_swing_high <= 8.5:
            setup_type = "PULLBACK_ENTRY (21 EMA)"
        else:
            continue

        avg_vol_50d = float(vol_s.tail(50).mean())
        avg_vol_5d = float(vol_s.tail(5).mean())
        vol_ratio_5d = round(avg_vol_5d / avg_vol_50d, 2) if avg_vol_50d > 0 else 1.0

        rsi_val = float(compute_wilder_rsi(close_s).iloc[-1])
        meta = meta_lookup.get(ticker, {})
        rs_rating = float(meta.get("RS_Rating", 80))
        blue_dot_raw = meta.get("Blue_Dot", False)
        blue_dot = bool(blue_dot_raw is True or str(blue_dot_raw).upper() in ("TRUE", "🔵 YES", "YES"))
        acc_dist = meta.get("Acc_Dist", "B")
        company = meta.get("Company", ticker)

        readiness_score = score_breakout_readiness(
            pct_to_swing_high=pct_to_swing_high,
            rs_rating=rs_rating,
            blue_dot=blue_dot,
            vol_ratio_5d=vol_ratio_5d,
            close=last_close,
            ema21=ema21,
            sma50=sma50,
            sma200=sma200,
            rsi=rsi_val,
        )

        stop_loss = round(max(recent_swing_low * 0.99, swing_pivot * 0.925), 2)

        results.append(
            {
                "Ticker": ticker,
                "Company": meta.get("Company", ticker),
                "Index": meta.get("Index", "—"),
                "Company": company,
                "Breakout_Score": readiness_score,
                "Setup_Type": setup_type,
                "Close": round(last_close, 2),
                "Swing_Pivot": swing_pivot,
                "Pct_To_Swing_High": pct_to_swing_high,
                "Stop_Loss": stop_loss,
                "RS_Rating": int(round(rs_rating)),
                "Blue_Dot": "🔵 YES" if blue_dot else "No",
                "Acc_Dist": acc_dist,
                "Vol_5D_vs_50D": f"{vol_ratio_5d:.2f}x",
                "RSI_14": round(rsi_val, 1),
            }
        )

    out_df = pd.DataFrame(results)
    if not out_df.empty:
        out_df = out_df.sort_values(
            by=["Breakout_Score", "RS_Rating", "Pct_To_Swing_High"],
            ascending=[False, False, True],
        ).reset_index(drop=True)

    out_df.to_csv(OUTPUT_FILE, index=False)
    print(f"Saved {len(out_df)} ranked Higher High / Higher Low setups to {OUTPUT_FILE}.")


if __name__ == "__main__":
    main()
