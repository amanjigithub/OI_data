import json
import os
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import pandas as pd

from oidata import SYMBOL, fetch_chain, flatten, market_open, refresh_cookies

ROOT = Path(__file__).parent
DATA_FILE = Path(os.environ.get("DATA_FILE", ROOT / f"{SYMBOL}_chain.csv"))
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))
SNAPSHOT_LIMIT = 90
TIMEZONE = ZoneInfo("Asia/Kolkata")
COMPARISON_TOLERANCE_MINUTES = 4


def json_safe(value):
    if pd.isna(value):
        return None
    if hasattr(value, "item"):
        return value.item()
    return value


def expiry_sort_key(value):
    try:
        return datetime.strptime(value, "%d-%b-%Y")
    except ValueError:
        return datetime.max


def compare_oi_snapshots(snapshots, expiry, minutes):
    current = snapshots[-1]
    current_time = datetime.fromisoformat(current["fetched_at"])
    target_time = current_time - timedelta(minutes=minutes)
    candidates = []
    for snapshot in snapshots[:-1]:
        snapshot_time = datetime.fromisoformat(snapshot["fetched_at"])
        if snapshot_time.date() != current_time.date() or snapshot_time > current_time:
            continue
        if any(row.get("expiry") == expiry for row in snapshot["rows"]):
            candidates.append((snapshot_time, snapshot))

    if not candidates:
        return {
            "available": False,
            "requested_minutes": minutes,
            "reason": "not_enough_history",
            "baseline_time": None,
            "actual_minutes": None,
            "rows": [],
        }

    baseline_time, baseline = min(
        candidates,
        key=lambda item: (
            abs((item[0] - target_time).total_seconds()),
            item[0] > target_time,
        ),
    )
    actual_minutes = round((current_time - baseline_time).total_seconds() / 60, 1)
    target_offset = abs((baseline_time - target_time).total_seconds()) / 60
    if target_offset > COMPARISON_TOLERANCE_MINUTES:
        return {
            "available": False,
            "requested_minutes": minutes,
            "reason": "snapshot_gap",
            "baseline_time": baseline["fetched_at"],
            "actual_minutes": actual_minutes,
            "rows": [],
        }

    baseline_rows = {
        row.get("strike"): row for row in baseline["rows"]
        if row.get("expiry") == expiry
    }
    current_rows = {
        row.get("strike"): row for row in current["rows"]
        if row.get("expiry") == expiry
    }
    changes = []
    for strike in sorted(baseline_rows.keys() | current_rows.keys()):
        before = baseline_rows.get(strike, {})
        after = current_rows.get(strike, {})
        changes.append({
            "strike": strike,
            "call_change_oi": (after.get("CE_openInterest") or 0) - (before.get("CE_openInterest") or 0),
            "put_change_oi": (after.get("PE_openInterest") or 0) - (before.get("PE_openInterest") or 0),
        })

    return {
        "available": True,
        "requested_minutes": minutes,
        "reason": None,
        "baseline_time": baseline["fetched_at"],
        "actual_minutes": actual_minutes,
        "rows": changes,
    }


class SnapshotStore:
    def __init__(self):
        self.lock = threading.Lock()
        self.snapshots = deque(maxlen=SNAPSHOT_LIMIT)
        self.last_error = None
        self._load_existing()

    def _load_existing(self):
        if not DATA_FILE.exists():
            return
        try:
            frame = pd.read_csv(DATA_FILE)
            if "fetched_at" not in frame.columns:
                raise ValueError(f"{DATA_FILE.name} is missing the fetched_at column")
            for fetched_at, group in frame.groupby("fetched_at", sort=True):
                rows = [
                    {key: json_safe(value) for key, value in row.items()}
                    for row in group.to_dict(orient="records")
                ]
                self.snapshots.append({"fetched_at": fetched_at, "rows": rows})
        except (OSError, ValueError, pd.errors.ParserError) as error:
            self.last_error = f"Could not load {DATA_FILE.name}: {error}"

    def add(self, frame):
        fetched_at = datetime.now(TIMEZONE).isoformat()
        frame["fetched_at"] = fetched_at
        rows = [
            {key: json_safe(value) for key, value in row.items()}
            for row in frame.to_dict(orient="records")
        ]
        DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(
            DATA_FILE,
            mode="a",
            header=not DATA_FILE.exists(),
            index=False,
        )
        with self.lock:
            self.snapshots.append({"fetched_at": fetched_at, "rows": rows})
            self.last_error = None
        return fetched_at

    def record_error(self, error):
        with self.lock:
            self.last_error = str(error)

    def payload(self, requested_expiry=None):
        with self.lock:
            snapshots = list(self.snapshots)
            last_error = self.last_error

        base = {
            "source": "NSE India",
            "market_open": market_open(),
            "last_error": last_error,
            "expiry_dates": [],
            "selected_expiry": None,
            "last_updated": None,
            "summary": None,
            "rows": [],
            "history": [],
        }
        if not snapshots:
            base["state"] = "waiting"
            return base

        latest = snapshots[-1]
        latest_rows = latest["rows"]
        latest_time = datetime.fromisoformat(latest["fetched_at"])
        session_snapshots = [
            snapshot for snapshot in snapshots
            if datetime.fromisoformat(snapshot["fetched_at"]).date() == latest_time.date()
        ]
        expiry_dates = {
            row.get("expiry") for row in latest_rows if row.get("expiry")
        }
        expiry_dates = sorted(expiry_dates, key=expiry_sort_key)
        if not expiry_dates:
            base["state"] = "waiting"
            base["last_updated"] = latest["fetched_at"]
            return base

        selected_expiry = requested_expiry if requested_expiry in expiry_dates else expiry_dates[0]
        rows = [
            row for row in latest_rows
            if row.get("expiry") == selected_expiry
        ]
        chart_rows = []
        for row in rows:
            chart_rows.append({
                "strike": row.get("strike"),
                "call_oi": row.get("CE_openInterest") or 0,
                "put_oi": row.get("PE_openInterest") or 0,
                "call_change_oi": row.get("CE_changeinOpenInterest") or 0,
                "put_change_oi": row.get("PE_changeinOpenInterest") or 0,
                "call_volume": row.get("CE_totalTradedVolume") or 0,
                "put_volume": row.get("PE_totalTradedVolume") or 0,
                "spot": row.get("CE_underlyingValue") or row.get("PE_underlyingValue"),
            })

        call_oi = sum(row["call_oi"] for row in chart_rows)
        put_oi = sum(row["put_oi"] for row in chart_rows)
        spot = next((row["spot"] for row in chart_rows if row["spot"] is not None), None)

        history = []
        for snapshot in session_snapshots:
            expiry_rows = [
                row for row in snapshot["rows"]
                if row.get("expiry") == selected_expiry
            ]
            if not expiry_rows:
                continue
            calls = sum(row.get("CE_openInterest") or 0 for row in expiry_rows)
            puts = sum(row.get("PE_openInterest") or 0 for row in expiry_rows)
            history.append({
                "time": snapshot["fetched_at"],
                "call_oi": calls,
                "put_oi": puts,
            })

        comparisons = {
            minutes: compare_oi_snapshots(session_snapshots, selected_expiry, minutes)
            for minutes in (5, 15, 30, 60)
        }
        base.update({
            "state": "ready",
            "expiry_dates": expiry_dates,
            "selected_expiry": selected_expiry,
            "last_updated": latest["fetched_at"],
            "summary": {
                "spot": spot,
                "call_oi": call_oi,
                "put_oi": put_oi,
                "pcr": put_oi / call_oi if call_oi else None,
            },
            "rows": chart_rows,
            "history": history,
            "comparisons": comparisons,
        })
        return base


store = SnapshotStore()


def collect_forever():
    cookies_ready = False
    while True:
        if market_open():
            try:
                if not cookies_ready:
                    refresh_cookies()
                    cookies_ready = True
                fetched_at = store.add(flatten(fetch_chain()))
                print(f"Saved NSE snapshot at {fetched_at}", flush=True)
            except Exception as error:
                store.record_error(error)
                print(f"NSE fetch failed: {error}", flush=True)
        time.sleep(120)


class DashboardHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            page = (ROOT / "dashboard.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)
            return
        if parsed.path == "/api/data":
            expiry = parse_qs(parsed.query).get("expiry", [None])[0]
            body = json.dumps(store.payload(expiry), allow_nan=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)

    def log_message(self, format, *args):
        print(f"{self.address_string()} - {format % args}", flush=True)


def main():
    threading.Thread(target=collect_forever, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), DashboardHandler)
    print(f"Dashboard running at http://{HOST}:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping dashboard.", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
