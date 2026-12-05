import time
from datetime import datetime
import requests
import pandas as pd
from zoneinfo import ZoneInfo

BASE = "https://www.nseindia.in"
SYMBOL = "NIFTY"  # NIFTY, BANKNIFTY, FINNIFTY...
API = f"{BASE}/api/option-chain-v3"
CONTRACT_API = f"{BASE}/api/option-chain-contract-info"
# For stocks use: f"{BASE}/api/option-chain-equities?symbol=RELIANCE"

session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": f"{BASE}/option-chain",
})

def refresh_cookies():
    # NSE rejects API calls that don't carry cookies from a normal page visit
    session.get(BASE, timeout=10)
    session.get(f"{BASE}/option-chain", timeout=10)

def fetch_chain():
    contracts = session.get(CONTRACT_API, params={"symbol": SYMBOL}, timeout=10)
    if contracts.status_code in (401, 403):
        refresh_cookies()
        contracts = session.get(CONTRACT_API, params={"symbol": SYMBOL}, timeout=10)
    contracts.raise_for_status()
    expiry_dates = contracts.json().get("expiryDates", [])
    if not expiry_dates:
        raise RuntimeError(f"NSE returned no expiry dates for {SYMBOL}")

    rows = []
    for expiry in expiry_dates:
        response = session.get(
            API,
            params={"type": "Indices", "symbol": SYMBOL, "expiry": expiry},
            timeout=10,
        )
        if response.status_code in (401, 403):
            refresh_cookies()
            response = session.get(
                API,
                params={"type": "Indices", "symbol": SYMBOL, "expiry": expiry},
                timeout=10,
            )
        response.raise_for_status()
        rows.extend(response.json().get("records", {}).get("data", []))

    return {"records": {"data": rows}}

def flatten(js):
    rows = []
    for item in js["records"]["data"]:
        row = {
            "strike": item["strikePrice"],
            "expiry": item.get("expiryDates") or item.get("expiryDate"),
        }
        for side in ("CE", "PE"):
            if side in item:
                for k, v in item[side].items():
                    row[f"{side}_{k}"] = v
        rows.append(row)
    return pd.DataFrame(rows)

def market_open():
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    return now.weekday() < 5 and (9, 15) <= (now.hour, now.minute) <= (15, 30)

def run_collector():
    refresh_cookies()
    while True:
        if market_open():
            try:
                df = flatten(fetch_chain())
                df["fetched_at"] = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()
                df.to_csv(f"{SYMBOL}_chain.csv", mode="a",
                          header=not pd.io.common.file_exists(f"{SYMBOL}_chain.csv"),
                          index=False)
                print("Saved", len(df), "rows at", df["fetched_at"][0])
            except Exception as e:
                print("Error:", e)
        time.sleep(120)


if __name__ == "__main__":
    run_collector()