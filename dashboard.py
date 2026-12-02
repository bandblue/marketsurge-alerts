if st.sidebar.button("☁️ Sync Watchlists to GitHub", use_container_width=True):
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
