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


def detect_early_breakout_signals(df: pd.DataFrame) -> dict | None:
    """
    Detects early right-side base coils (e.g., CACI Dec 1) and Pocket Pivot
    ignition days (e.g., CACI Dec 2) before a stock clears its full 65-day / 52W pivot.
    """
    if df is None or len(df) < 65:
        return None

    close_s = df["Close"]
    open_s = df["Open"]
    high_s = df["High"]
    low_s = df["Low"]
    vol_s = df["Volume"]

    c0 = float(close_s.iloc[-1])
    o0 = float(open_s.iloc[-1])
    h0 = float(high_s.iloc[-1])
    l0 = float(low_s.iloc[-1])
    v0 = float(vol_s.iloc[-1])
    c_prev = float(close_s.iloc[-2])

    ema21 = float(close_s.ewm(span=21, adjust=False).mean().iloc[-1])
    sma50 = float(close_s.rolling(50).mean().iloc[-1])
    sma200 = float(close_s.rolling(200).mean().iloc[-1]) if len(df) >= 200 else sma50
    vol50_avg = float(vol_s.rolling(50).mean().iloc[-1])

    if not (c0 > sma50 >= sma200):
        return None

    # Overhead swing/base pivot over the past ~3 months (65 trading days)
    pivot_high = float(high_s.tail(65).max())
    pct_to_pivot = ((pivot_high - c0) / c0) * 100.0
    if pct_to_pivot < 0.0 or pct_to_pivot > 10.5:
        return None

    day_range = h0 - l0
    close_pos = ((c0 - l0) / day_range) if day_range > 0 else 0.5
    daily_pct_chg = ((c0 / c_prev) - 1.0) * 100.0

    # --- SIGNAL A: POCKET PIVOT IGNITION (CACI Dec 2 style) ---
    # Up day reclaiming/above 21 EMA, >= +2.5% gain, closing in top 25% of range,
    # with volume > highest down-day volume over prior 10 sessions
    prior_10 = df.iloc[-11:-1]
    down_days = prior_10[prior_10["Close"] < prior_10["Close"].shift(1)]
    max_down_vol_10d = float(down_days["Volume"].max()) if not down_days.empty else 0.0

    is_pocket_pivot = (
        c0 > o0
        and c0 > c_prev
        and c0 > ema21
        and daily_pct_chg >= 2.5
        and close_pos >= 0.75
        and v0 > max_down_vol_10d
    )

    # --- SIGNAL B: 21-EMA RIGHT-SIDE COIL / VDU (CACI Dec 1 style) ---
    # Holding 0% to +3.5% above 21 EMA, tight 3-day range, and 5D volume dry-up (< 85% of 50D avg)
    vol5_avg = float(vol_s.tail(5).mean())
    avg_3d_range_pct = float(((high_s.tail(3) - low_s.tail(3)) / close_s.tail(3)).mean() * 100.0)
    dist_from_ema21_pct = ((c0 - ema21) / ema21) * 100.0

    is_coil = (
        0.0 <= dist_from_ema21_pct <= 3.5
        and vol50_avg > 0
        and vol5_avg < (vol50_avg * 0.85)
        and avg_3d_range_pct <= 3.0
    )

    if not (is_pocket_pivot or is_coil):
        return None

    setup_stage = "🔥 POCKET_PIVOT" if is_pocket_pivot else "🌀 COIL_21EMA"
    setup_type = "POCKET_PIVOT (Ignition)" if is_pocket_pivot else "COIL_21EMA (Early Base)"
    stop_loss = round(min(float(low_s.tail(5).min()) * 0.99, c0 * 0.93), 2)

    return {
        "Setup_Stage": setup_stage,
        "Setup_Type": setup_type,
        "Swing_Pivot": round(pivot_high, 2),
        "Pct_To_Swing_High": round(pct_to_pivot, 2),
        "Stop_Loss": stop_loss,
        "Daily_Chg_Pct": round(daily_pct_chg, 2),
    }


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
    setup_stage: str = "",
) -> int:
    score = 0.0

    # 1. Proximity to Swing High (0 to 35 pts)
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
        score += 8.0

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

    # 3. Volume Dry-Up or Pocket Pivot Ignition Bonus (0 to 20 pts)
    if "POCKET_PIVOT" in setup_stage:
        score += 18.0
    elif vol_ratio_5d <= 0.70:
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

    print(f"Scanning {len(tickers)} Stage 2 candidates for HH/HL, 21-EMA Coils & Pocket Pivots...")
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

        early_sig = detect_early_breakout_signals(df)

        # Standard structural Higher High & Higher Low check
        prior_window = df.iloc[-45:-20]
        recent_window = df.iloc[-20:-2]
        hh_hl_matched = False
        setup_type = ""
        setup_stage = ""
        swing_pivot = 0.0
        pct_to_swing_high = 0.0
        stop_loss = 0.0
        daily_chg_pct = round(((last_close / float(close_s.iloc[-2])) - 1.0) * 100.0, 2)

        if not prior_window.empty and not recent_window.empty:
            prior_swing_high = float(prior_window["High"].max())
            prior_swing_low = float(prior_window["Low"].min())
            recent_swing_high = float(recent_window["High"].max())
            recent_swing_low = float(recent_window["Low"].min())

            has_hh = recent_swing_high > prior_swing_high
            has_hl = recent_swing_low > prior_swing_low and float(low_s.iloc[-5:].min()) >= recent_swing_low * 0.985

            if has_hh and has_hl:
                swing_pivot = round(max(recent_swing_high, float(high_s.iloc[-15:].max())), 2)
                pct_to_swing_high = round(((swing_pivot - last_close) / last_close) * 100.0, 2)
                dist_from_21ema = ((last_close - ema21) / ema21) * 100.0

                if 0.0 <= pct_to_swing_high <= 3.5:
                    setup_type = "BREAKOUT_READY (Swing High)"
                    setup_stage = "🚀 BREAKOUT_READY"
                    stop_loss = round(max(recent_swing_low * 0.99, swing_pivot * 0.925), 2)
                    hh_hl_matched = True
                elif -1.5 <= dist_from_21ema <= 2.5 and pct_to_swing_high <= 8.5:
                    setup_type = "PULLBACK_ENTRY (21 EMA)"
                    setup_stage = "📐 PULLBACK_21EMA"
                    stop_loss = round(max(recent_swing_low * 0.99, swing_pivot * 0.925), 2)
                    hh_hl_matched = True

        # Upgrade stage badge if a Pocket Pivot fired on an HH/HL setup, or capture standalone early base setups
        if early_sig is not None:
            if not hh_hl_matched:
                setup_type = early_sig["Setup_Type"]
                setup_stage = early_sig["Setup_Stage"]
                swing_pivot = early_sig["Swing_Pivot"]
                pct_to_swing_high = early_sig["Pct_To_Swing_High"]
                stop_loss = early_sig["Stop_Loss"]
                daily_chg_pct = early_sig["Daily_Chg_Pct"]
            elif "POCKET_PIVOT" in early_sig["Setup_Stage"]:
                setup_stage = "🔥 POCKET_PIVOT"

        if not hh_hl_matched and early_sig is None:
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
            setup_stage=setup_stage,
        )

        results.append(
            {
                "Ticker": ticker,
                "Company": company,
                "Index": meta.get("Index", "—"),
                "Breakout_Score": readiness_score,
                "Setup_Stage": setup_stage,
                "Setup_Type": setup_type,
                "Close": round(last_close, 2),
                "Daily_Chg_Pct": daily_chg_pct,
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
    print(f"Saved {len(out_df)} ranked HH/HL, 21-EMA Coil & Pocket Pivot setups to {OUTPUT_FILE}.")


if __name__ == "__main__":
    main()