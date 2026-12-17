import io
import os
import time
import numpy as np
import pandas as pd
import requests
import yfinance as yf

MIN_MARKET_CAP = 10_000_000_000     # $10B+ institutional market cap
MIN_DOLLAR_VOL_50D = 50_000_000     # $50M+ average daily dollar volume
MIN_ATR_PCT = 1.2                   # Exclude buyout-pinned stocks
MAX_PCT_OFF_52W_HIGH = 10.0         # Within 10% of 52-week high
RSI_MIN = 50.0
RSI_CONSTRUCTIVE_MAX = 72.0         # Standard Josh Brown constructive RSI ceiling
RSI_MAX = 85.0                      # Extended ceiling to capture post-earnings breakouts
MAX_FUNDAMENTAL_CHECKS = 140        # Expanded to capture leaders like BIIB and MTD
BATCH_SIZE = 200


def get_institutional_universe() -> pd.DataFrame:
    """Fetches S&P 500 and S&P MidCap 400 constituents (~900 stocks)."""
    headers = {"User-Agent": "Mozilla/5.0"}
    sources = [
        ("S&P 500", "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", "Symbol", "Security", "GICS Sector"),
        ("S&P 400", "https://en.wikipedia.org/wiki/List_of_S%26P_400_companies", "Symbol", "Security", "GICS Sector"),
    ]
    frames = []
    for index_name, url, sym_col, name_col, sec_col in sources:
        try:
            resp = requests.get(url, headers=headers, timeout=15)
            resp.raise_for_status()
            tables = pd.read_html(io.StringIO(resp.text))
            cols = [c for c in [sym_col, name_col, sec_col] if c in tables[0].columns]
            df_idx = tables[0][cols].copy()
            rename_map = {sym_col: "Ticker", name_col: "Company"}
            if sec_col in df_idx.columns:
                rename_map[sec_col] = "Sector"
            df_idx = df_idx.rename(columns=rename_map)
            if "Sector" not in df_idx.columns:
                df_idx["Sector"] = "—"
            df_idx["Index"] = index_name
            df_idx["Ticker"] = df_idx["Ticker"].astype(str).str.strip().str.replace(".", "-", regex=False)
            frames.append(df_idx)
        except Exception as e:
            print(f"Warning: Could not fetch {index_name}: {e}")

    if frames:
        return pd.concat(frames, ignore_index=True).drop_duplicates(subset=["Ticker"])
    raise RuntimeError("Unable to load S&P 500 / 400 universe.")


def evaluate_technical(df: pd.DataFrame, spy_6m_ret: float, spy_12m_ret: float) -> dict | None:
    df = df.dropna(subset=["Close", "High", "Low", "Volume"])
    if len(df) < 252:
        return None

    close = df["Close"]
    high = df["High"]
    low = df["Low"]
    open_p = df["Open"] if "Open" in df.columns else close
    volume = df["Volume"]

    last_close = float(close.iloc[-1])
    avg_vol_50d = float(volume.tail(50).mean())
    dollar_vol_50d = last_close * avg_vol_50d
    if dollar_vol_50d < MIN_DOLLAR_VOL_50D:
        return None

    # 1. Moving Averages & Slopes (Price > 50 SMA > 200 SMA, both MAs rising)
    sma50_series = close.rolling(50).mean()
    sma200_series = close.rolling(200).mean()
    sma50 = float(sma50_series.iloc[-1])
    sma200 = float(sma200_series.iloc[-1])
    sma50_prev = float(sma50_series.iloc[-10])
    sma200_prev = float(sma200_series.iloc[-20])

    if not (last_close > sma50 > sma200 and sma50 > sma50_prev and sma200 > sma200_prev):
        return None

    # 2. 52-Week High Proximity (Within 10%)
    high_52w = float(high.tail(252).max())
    pct_off_high = ((high_52w - last_close) / high_52w) * 100.0
    if pct_off_high > MAX_PCT_OFF_52W_HIGH:
        return None

    # 3. 14-Day Wilder ATR%
    prev_close = close.shift(1)
    tr = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    atr14 = float(tr.ewm(alpha=1 / 14, adjust=False).mean().iloc[-1])
    atr_pct = round((atr14 / last_close) * 100.0, 2)
    if atr_pct < MIN_ATR_PCT:
        return None

    # 4. Constructive-to-Post-Earnings RSI (50 - 85)
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs_val = gain / loss.replace(0, np.nan)
    rsi14 = float((100.0 - (100.0 / (1.0 + rs_val))).iloc[-1])
    if not (RSI_MIN <= rsi14 <= RSI_MAX):
        return None

    # Detect recent 10-day gap/volume catalyst signature (used alongside earnings date check)
    recent_gaps = ((open_p.tail(10) - prev_close.tail(10)) / prev_close.tail(10)) * 100.0
    recent_vol_ratio = volume.tail(10) / avg_vol_50d
    has_catalyst_gap = bool(((recent_gaps >= 2.5) & (recent_vol_ratio >= 1.5)).any())

    # 5. Relative Outperformance vs SPY
    ret_3m = ((last_close / float(close.iloc[-63])) - 1.0) * 100.0
    ret_6m = ((last_close / float(close.iloc[-126])) - 1.0) * 100.0
    ret_12m = ((last_close / float(close.iloc[-252])) - 1.0) * 100.0
    if not ((ret_6m > spy_6m_ret or ret_12m > spy_12m_ret) and ret_6m > 0 and ret_12m > 0):
        return None

    pct_above_50d = round(((last_close - sma50) / sma50) * 100.0, 2)
    if pct_off_high <= 3.0:
        entry_zone = "BREAKOUT_ZONE (Near 52W High)"
    elif pct_above_50d <= 4.0:
        entry_zone = "PULLBACK_SUPPORT (Near 50D SMA)"
    else:
        entry_zone = "TRENDING_UP"

    return {
        "Entry_Zone": entry_zone,
        "Price": round(last_close, 2),
        "52W_High": round(high_52w, 2),
        "Pct_Off_52W_High": round(-pct_off_high, 2),
        "SMA_50_Stop": round(sma50, 2),
        "Pct_Above_50D": pct_above_50d,
        "SMA_200": round(sma200, 2),
        "Dollar_Vol_M": round(dollar_vol_50d / 1e6, 1),
        "RSI_14": round(rsi14, 1),
        "_has_catalyst_gap": has_catalyst_gap,
        "ATR_Pct": atr_pct,
        "Ret_3M_Pct": round(ret_3m, 1),
        "Ret_6M_Pct": round(ret_6m, 1),
        "Ret_12M_Pct": round(ret_12m, 1),
    }


def classify_rsi_status(ticker_obj: yf.Ticker, rsi14: float, has_catalyst_gap: bool) -> str:
    """Labels RSI > 72 as POST_EARNINGS_RSI if earnings occurred within 14 calendar days or a gap-volume surge occurred."""
    if rsi14 <= RSI_CONSTRUCTIVE_MAX:
        return "CONSTRUCTIVE (50-72)"

    recent_earnings = False
    try:
        ed = ticker_obj.get_earnings_dates(limit=4)
        if ed is not None and not ed.empty:
            now_ts = pd.Timestamp.now(tz=ed.index.tz)
            past_dates = ed.index[ed.index <= now_ts]
            if len(past_dates) > 0:
                days_since = (now_ts - past_dates[0]).days
                if 0 <= days_since <= 14:
                    recent_earnings = True
    except Exception:
        pass

    if recent_earnings or has_catalyst_gap:
        return "POST_EARNINGS_RSI (>72)"
    return "ELEVATED_NON_EARNINGS (>72)"


def check_fundamentals(symbol: str, rsi14: float, has_catalyst_gap: bool, cached_ms: dict | None = None) -> dict | None:
    """
    Uses fast_info for market cap, cached MarketSurge CSV or quarterly_income_stmt
    (with dropna() and t.info fallback) for Rev/EPS YoY growth, and flags M&A distortions.
    """
    try:
        t = yf.Ticker(symbol)

        mkt_cap = None
        try:
            mkt_cap = t.fast_info.get("marketCap") or t.fast_info.get("market_cap")
        except Exception:
            pass

        if mkt_cap is not None and mkt_cap < MIN_MARKET_CAP:
            return None

        rsi_status = classify_rsi_status(t, rsi14, has_catalyst_gap)

        rev_pct = cached_ms.get("Sales_YoY_Pct") if cached_ms else None
        eps_pct = cached_ms.get("EPS_YoY_Pct") if cached_ms else None
        if pd.isna(rev_pct):
            rev_pct = None
        if pd.isna(eps_pct):
            eps_pct = None

        # 1. Primary: quarterly_income_stmt with per-row dropna()
        if rev_pct is None or eps_pct is None:
            time.sleep(0.35)
            q_inc = t.quarterly_income_stmt
            if q_inc is not None and not q_inc.empty:
                if rev_pct is None:
                    rev_row = next((r for r in ["Total Revenue", "Operating Revenue"] if r in q_inc.index), None)
                    if rev_row:
                        r_vals = q_inc.loc[rev_row].dropna()
                        if len(r_vals) >= 5 and r_vals.iloc[4] > 0:
                            rev_pct = round(((float(r_vals.iloc[0]) - float(r_vals.iloc[4])) / abs(float(r_vals.iloc[4]))) * 100.0, 1)
                if eps_pct is None:
                    eps_row = next((r for r in ["Diluted EPS", "Basic EPS"] if r in q_inc.index), None)
                    if eps_row:
                        e_vals = q_inc.loc[eps_row].dropna()
                        if len(e_vals) >= 5 and e_vals.iloc[4] != 0:
                            eps_pct = round(((float(e_vals.iloc[0]) - float(e_vals.iloc[4])) / abs(float(e_vals.iloc[4]))) * 100.0, 1)

        # 2. Fallback: Yahoo .info dict if quarterly_income_stmt still missed Rev or EPS
        if rev_pct is None or eps_pct is None:
            try:
                info = t.info or {}
                if rev_pct is None:
                    rg = info.get("revenueGrowth")
                    if rg is not None and not pd.isna(rg):
                        rev_pct = round(float(rg) * 100.0, 1)
                if eps_pct is None:
                    for key in ("earningsQuarterlyGrowth", "earningsGrowth"):
                        eg = info.get(key)
                        if eg is not None and not pd.isna(eg):
                            eps_pct = round(float(eg) * 100.0, 1)
                            break
            except Exception:
                pass

        has_rev_growth = rev_pct is not None and rev_pct > 0.0
        has_eps_growth = eps_pct is not None and eps_pct >= 10.0

        # Flag potential M&A or GAAP distortion (e.g., high reported rev jump with missing/negative EPS)
        if rev_pct is not None and rev_pct >= 60.0 and (eps_pct is None or eps_pct < 0.0):
            growth_quality = "⚠️ M&A / GAAP CHECK"
        else:
            growth_quality = "OK"

        if rev_pct is None and eps_pct is None:
            return {
                "Mkt_Cap_B": round(mkt_cap / 1e9, 1) if mkt_cap else None,
                "Rev_YoY_Pct": None,
                "EPS_YoY_Pct": None,
                "Growth_Quality": growth_quality,
                "RSI_Status": rsi_status,
            }

        if not (has_rev_growth or has_eps_growth):
            return None

        return {
            "Mkt_Cap_B": round(mkt_cap / 1e9, 1) if mkt_cap else None,
            "Rev_YoY_Pct": round(float(rev_pct), 1) if rev_pct is not None else None,
            "EPS_YoY_Pct": round(float(eps_pct), 1) if eps_pct is not None else None,
            "Growth_Quality": growth_quality,
            "RSI_Status": rsi_status,
        }
    except Exception:
        return None

        return {
            "Mkt_Cap_B": round(mkt_cap / 1e9, 1) if mkt_cap else None,
            "Rev_YoY_Pct": round(float(rev_pct), 1) if rev_pct is not None else None,
            "EPS_YoY_Pct": round(float(eps_pct), 1) if eps_pct is not None else None,
            "RSI_Status": rsi_status,
        }
    except Exception:
        return None


def main():
    universe = get_institutional_universe()
    tickers = universe["Ticker"].tolist()
    meta_map = universe.set_index("Ticker").to_dict("index")

    cached_ms_map = {}
    if os.path.exists("marketsurge_actionable_setups.csv"):
        df_ms = pd.read_csv("marketsurge_actionable_setups.csv")
        if not df_ms.empty and "Ticker" in df_ms.columns:
            cached_ms_map = df_ms.set_index("Ticker").to_dict("index")

    spy_df = yf.download("SPY", period="15mo", interval="1d", progress=False)
    if isinstance(spy_df.columns, pd.MultiIndex):
        spy_df.columns = spy_df.columns.get_level_values(0)
    spy_close = spy_df["Close"].dropna() if (not spy_df.empty and "Close" in spy_df.columns) else pd.Series(dtype=float)
    spy_6m = ((float(spy_close.iloc[-1]) / float(spy_close.iloc[-126])) - 1.0) * 100.0 if len(spy_close) >= 126 else 0.0
    spy_12m = ((float(spy_close.iloc[-1]) / float(spy_close.iloc[-252])) - 1.0) * 100.0 if len(spy_close) >= 252 else 0.0
    if pd.isna(spy_6m): spy_6m = 0.0
    if pd.isna(spy_12m): spy_12m = 0.0
    print(f"Benchmark SPY returns — 6M: {spy_6m:+.1f}%, 12M: {spy_12m:+.1f}%")
    print(f"Scanning {len(tickers)} institutional stocks (S&P 500 + 400)...\n")

    tech_candidates = []
    for i in range(0, len(tickers), BATCH_SIZE):
        batch = tickers[i : i + BATCH_SIZE]
        data = yf.download(batch, period="15mo", interval="1d", group_by="ticker", progress=False, threads=True)
        if data.empty:
            continue

        for ticker in batch:
            try:
                t_df = data[ticker] if len(batch) > 1 else data
            except KeyError:
                continue
            tech = evaluate_technical(t_df, spy_6m, spy_12m)
            if tech:
                tech_candidates.append((ticker, tech))

    tech_candidates.sort(key=lambda x: (x[1]["Ret_6M_Pct"] + x[1]["Ret_12M_Pct"]), reverse=True)
    top_candidates = tech_candidates[:MAX_FUNDAMENTAL_CHECKS]
    print(f"{len(tech_candidates)} stocks passed technical hurdles; checking top {len(top_candidates)} for fundamental growth...\n")

    rows = []
    for ticker, tech in top_candidates:
        has_gap = tech.pop("_has_catalyst_gap", False)
        fund = check_fundamentals(ticker, tech["RSI_14"], has_gap, cached_ms_map.get(ticker))
        if not fund:
            continue

        u_info = meta_map.get(ticker, {})
        rev_score_val = max(fund["Rev_YoY_Pct"] or 0.0, 0.0)
        eps_score_val = max(fund["EPS_YoY_Pct"] or 0.0, 0.0)

        score = round(
            min(tech["Ret_6M_Pct"], 80.0) * 0.4
            + min(tech["Ret_12M_Pct"], 120.0) * 0.3
            + min(rev_score_val, 50.0) * 0.4
            + min(eps_score_val, 60.0) * 0.3,
            1,
        )
        rows.append({
            "Ticker": ticker,
            "Company": u_info.get("Company", ticker),
            "Sector": u_info.get("Sector", "—"),
            "Best_Stock_Score": score,
            **fund,
            **tech,
        })

    df_out = pd.DataFrame(rows)
    if not df_out.empty:
        df_out = df_out.sort_values("Best_Stock_Score", ascending=False)

    df_out.to_csv("josh_brown_best_stocks.csv", index=False)
    print(f"Saved {len(df_out)} 'Best Stocks in the Market' candidates to josh_brown_best_stocks.csv.")


if __name__ == "__main__":
    main()
