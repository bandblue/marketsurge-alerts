import io
import os
import subprocess
from datetime import datetime
import numpy as np
import pandas as pd

HISTORY_FILE = "scan_history.csv"

LIST_CONFIGS = [
    {
        "list_name": "HH_HL",
        "file": "marketsurge_hh_hl_setups.csv",
        "score_col": "Breakout_Score",
        "pivot_dist_col": "Pct_To_Swing_High",
        "price_col": "Close",
        "vol_col": "Vol_5D_vs_50D",
    },
    {
        "list_name": "CAN_SLIM",
        "file": "marketsurge_actionable_setups.csv",
        "score_col": "RS_Rating",
        "pivot_dist_col": "Pct_From_Pivot",
        "price_col": "Price",
        "vol_col": "Vol_Ratio",
    },
    {
        "list_name": "BEST_STOCKS",
        "file": "josh_brown_best_stocks.csv",
        "score_col": "Best_Stock_Score",
        "pivot_dist_col": "Pct_From_High",
        "price_col": "Close",
        "vol_col": "Vol_Ratio",
    },
]

HISTORY_COLS = [
    "Scan_Date",
    "List_Name",
    "Ticker",
    "Score",
    "Pct_To_Pivot",
    "Close",
    "Vol_Ratio",
]


def _parse_vol(val) -> float:
    if pd.isna(val):
        return np.nan
    s = str(val).replace("x", "").replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return np.nan


def _extract_rows_from_df(df: pd.DataFrame, scan_date: str, cfg: dict) -> pd.DataFrame:
    if df.empty or "Ticker" not in df.columns:
        return pd.DataFrame(columns=HISTORY_COLS)

    out = pd.DataFrame()
    out["Ticker"] = df["Ticker"].astype(str).str.strip()
    out["Scan_Date"] = scan_date
    out["List_Name"] = cfg["list_name"]

    score_col = cfg["score_col"]
    if score_col in df.columns:
        out["Score"] = pd.to_numeric(df[score_col], errors="coerce")
    elif "RS_Rating" in df.columns:
        out["Score"] = pd.to_numeric(df["RS_Rating"], errors="coerce")
    else:
        out["Score"] = np.nan

    dist_col = cfg["pivot_dist_col"]
    if dist_col in df.columns:
        out["Pct_To_Pivot"] = pd.to_numeric(df[dist_col], errors="coerce")
    elif "Pct_To_Swing_High" in df.columns:
        out["Pct_To_Pivot"] = pd.to_numeric(df["Pct_To_Swing_High"], errors="coerce")
    else:
        out["Pct_To_Pivot"] = np.nan

    price_col = cfg["price_col"]
    if price_col in df.columns:
        out["Close"] = pd.to_numeric(df[price_col], errors="coerce")
    elif "Price" in df.columns:
        out["Close"] = pd.to_numeric(df["Price"], errors="coerce")
    elif "Close" in df.columns:
        out["Close"] = pd.to_numeric(df["Close"], errors="coerce")
    else:
        out["Close"] = np.nan

    vol_col = cfg["vol_col"]
    if vol_col in df.columns:
        out["Vol_Ratio"] = df[vol_col].apply(_parse_vol)
    else:
        out["Vol_Ratio"] = np.nan

    return out[HISTORY_COLS].dropna(subset=["Ticker"])


def backfill_from_git(existing_df: pd.DataFrame) -> pd.DataFrame:
    """Reads historical CSV versions from git log so past scans are immediately available."""
    frames = [existing_df] if not existing_df.empty else []

    for cfg in LIST_CONFIGS:
        fname = cfg["file"]
        try:
            log_out = subprocess.check_output(
                ["git", "log", "--format=%H|%ad", "--date=short", "--", fname],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
        except Exception:
            continue

        if not log_out:
            continue

        seen_dates = set()
        for line in log_out.splitlines():
            parts = line.split("|")
            if len(parts) != 2:
                continue
            commit_hash, commit_date = parts[0].strip(), parts[1].strip()
            if commit_date in seen_dates:
                continue
            seen_dates.add(commit_date)

            try:
                csv_text = subprocess.check_output(
                    ["git", "show", f"{commit_hash}:{fname}"],
                    text=True,
                    stderr=subprocess.DEVNULL,
                )
                df_hist_commit = pd.read_csv(io.StringIO(csv_text))
                extracted = _extract_rows_from_df(df_hist_commit, commit_date, cfg)
                if not extracted.empty:
                    frames.append(extracted)
            except Exception:
                continue

    if not frames:
        return pd.DataFrame(columns=HISTORY_COLS)

    combined = pd.concat(frames, ignore_index=True)
    combined = combined.drop_duplicates(subset=["Scan_Date", "List_Name", "Ticker"], keep="last")
    return combined.sort_values(by=["Scan_Date", "List_Name", "Ticker"]).reset_index(drop=True)


def compute_ticker_metrics(hist_df: pd.DataFrame, list_name: str, current_df: pd.DataFrame) -> pd.DataFrame:
    if current_df.empty or "Ticker" not in current_df.columns:
        return current_df

    sub = hist_df[hist_df["List_Name"] == list_name].copy()
    if sub.empty:
        return current_df

    all_scan_dates = sorted(sub["Scan_Date"].unique())
    date_to_idx = {d: i for i, d in enumerate(all_scan_dates)}

    metrics_rows = []
    for _, row in current_df.iterrows():
        tkr = str(row["Ticker"]).strip()
        t_hist = sub[sub["Ticker"] == tkr].sort_values("Scan_Date")

        if t_hist.empty:
            metrics_rows.append(
                {
                    "Ticker": tkr,
                    "Trend_Status": "🆕 New Today",
                    "Streak_Days": 1,
                    "Days_On_List": 1,
                    "Score_Delta_5D": 0,
                    "Chg_Since_First": "+0.0%",
                    "First_Seen": datetime.now().strftime("%Y-%m-%d"),
                }
            )
            continue

        days_on_list = int(len(t_hist))
        first_seen = str(t_hist["Scan_Date"].iloc[0])

        # Compute unbroken scan-date streak ending at the latest appearance
        idxs = [date_to_idx[d] for d in t_hist["Scan_Date"] if d in date_to_idx]
        streak = 1
        for k in range(len(idxs) - 1, 0, -1):
            if idxs[k] - idxs[k - 1] == 1:
                streak += 1
            else:
                break

        # Price change since first appearance
        first_close = t_hist["Close"].dropna().iloc[0] if not t_hist["Close"].dropna().empty else np.nan
        last_close = t_hist["Close"].dropna().iloc[-1] if not t_hist["Close"].dropna().empty else np.nan
        if pd.notna(first_close) and pd.notna(last_close) and first_close > 0:
            chg_pct = ((last_close - first_close) / first_close) * 100.0
            chg_str = f"{chg_pct:+.1f}%"
        else:
            chg_str = "—"

        # Score delta over up to 5 prior scan appearances
        scores = t_hist["Score"].dropna()
        if len(scores) >= 2:
            lookback_idx = max(0, len(scores) - 5)
            score_delta = int(round(float(scores.iloc[-1] - scores.iloc[lookback_idx])))
        else:
            score_delta = 0

        # Pivot compression check
        dists = t_hist["Pct_To_Pivot"].dropna()
        dist_tightening = (len(dists) >= 2 and float(dists.iloc[-1]) <= float(dists.iloc[0]))
        latest_vol = t_hist["Vol_Ratio"].dropna().iloc[-1] if not t_hist["Vol_Ratio"].dropna().empty else np.nan

        # Classify trajectory
        if days_on_list <= 2:
            if len(scores) > 0 and float(scores.iloc[-1]) >= 82:
                status = "🆕 Fresh Leader"
            else:
                status = "🆕 New Watch"
        elif score_delta >= 5 or (score_delta >= 2 and dist_tightening):
            if pd.notna(latest_vol) and latest_vol <= 0.85:
                status = "🔥 Coiling Tight"
            else:
                status = "📈 Strengthening"
        elif score_delta <= -6:
            status = "📉 Fading"
        else:
            status = "⚖️ Holding Steady"

        metrics_rows.append(
            {
                "Ticker": tkr,
                "Trend_Status": status,
                "Streak_Days": streak,
                "Days_On_List": days_on_list,
                "Score_Delta_5D": score_delta,
                "Chg_Since_First": chg_str,
                "First_Seen": first_seen,
            }
        )

    m_df = pd.DataFrame(metrics_rows)
    drop_existing = [c for c in m_df.columns if c != "Ticker" and c in current_df.columns]
    cleaned = current_df.drop(columns=drop_existing)
    merged = cleaned.merge(m_df, on="Ticker", how="left")

    # Place Trend_Status, Streak_Days, Days_On_List, Score_Delta_5D right after Score / Index
    new_cols = ["Trend_Status", "Streak_Days", "Days_On_List", "Score_Delta_5D", "Chg_Since_First", "First_Seen"]
    anchor_candidates = ["Breakout_Score", "Best_Stock_Score", "RS_Rating", "Index", "Company", "Ticker"]
    insert_after = next((c for c in anchor_candidates if c in merged.columns), "Ticker")

    base_cols = [c for c in merged.columns if c not in new_cols]
    pos = base_cols.index(insert_after) + 1
    final_cols = base_cols[:pos] + new_cols + base_cols[pos:]
    return merged[final_cols]


def main() -> None:
    today_str = datetime.now().strftime("%Y-%m-%d")

    if os.path.exists(HISTORY_FILE) and os.path.getsize(HISTORY_FILE) > 10:
        hist_df = pd.read_csv(HISTORY_FILE)
    else:
        print("Bootstrapping scan_history.csv from Git commit history...")
        hist_df = backfill_from_git(pd.DataFrame(columns=HISTORY_COLS))

    today_frames = [hist_df] if not hist_df.empty else []
    for cfg in LIST_CONFIGS:
        fname = cfg["file"]
        if os.path.exists(fname) and os.path.getsize(fname) > 10:
            df_cur = pd.read_csv(fname)
            extracted = _extract_rows_from_df(df_cur, today_str, cfg)
            if not extracted.empty:
                today_frames.append(extracted)

    if today_frames:
        hist_df = pd.concat(today_frames, ignore_index=True)
        hist_df = hist_df.drop_duplicates(subset=["Scan_Date", "List_Name", "Ticker"], keep="last")
        hist_df = hist_df.sort_values(by=["Scan_Date", "List_Name", "Ticker"]).reset_index(drop=True)
        hist_df.to_csv(HISTORY_FILE, index=False)
        print(f"Updated {HISTORY_FILE} ({len(hist_df)} total historical records across {hist_df['Scan_Date'].nunique()} scan days).")

    for cfg in LIST_CONFIGS:
        fname = cfg["file"]
        if os.path.exists(fname) and os.path.getsize(fname) > 10:
            df_cur = pd.read_csv(fname)
            enriched = compute_ticker_metrics(hist_df, cfg["list_name"], df_cur)
            enriched.to_csv(fname, index=False)
            print(f"Enriched {fname} with persistence & trajectory columns.")


if __name__ == "__main__":
    main()
