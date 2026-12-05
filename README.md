# NIFTY Open Interest Dashboard

The local dashboard fetches NSE India option-chain data, saves snapshots to
`NIFTY_chain.csv`, and plots call/put open interest by strike and over time.

## Run

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python dashboard.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The collector updates
every two minutes during NSE market hours (weekdays, 9:15 a.m.–3:30 p.m. IST).
Keep the process running while using the dashboard.

The strike chart compares current OI with snapshots from 5, 15, 30, or 60
minutes earlier. Since collection runs every two minutes, the chart labels the
actual baseline snapshot time. Comparisons are withheld if there is not enough
same-day history or a snapshot gap makes the baseline more than four minutes
away from the requested interval.
