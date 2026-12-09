import json
import os
from datetime import datetime, timezone

import pandas as pd
import requests

TOKEN = os.environ.get("TG_TOKEN", "")
CHAT_ID = os.environ.get("TG_CHAT_ID", "")

TICKER = "XAUUSD=X"
MAX_SIGNALS_PER_DAY = 3
MIN_GAP_MINUTES = 90
SESSION_START_UTC = 7
SESSION_END_UTC = 17
SL_ATR = 1.5
TP_ATR = 3.0
STATE_FILE = "state.json"


def tg_send(text):
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    r = requests.post(url, data={"chat_id": CHAT_ID, "text": text}, timeout=20)
    print("Telegram:", r.status_code, r.text[:200])


def fetch(interval, rng):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{TICKER}"
    r = requests.get(
        url,
        params={"interval": interval, "range": rng},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=20,
    )
    r.raise_for_status()
    res = r.json()["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    df = pd.DataFrame(
        {
            "time": res["timestamp"],
            "open": q["open"],
            "high": q["high"],
            "low": q["low"],
            "close": q["close"],
        }
    ).dropna()
    return df.reset_index(drop=True)


def add_indicators(df):
    df["ema21"] = df["close"].ewm(span=21, adjust=False).mean()
    df["ema50"] = df["close"].ewm(span=50, adjust=False).mean()
    df["ema200"] = df["close"].ewm(span=200, adjust=False).mean()
    delta = df["close"].diff()
    up = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    down = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    df["rsi"] = 100 - 100 / (1 + up / down)
    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - df["close"].shift()).abs(),
            (df["low"] - df["close"].shift()).abs(),
        ],
        axis=1,
    ).max(axis=1)
    df["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    return df


def find_signal():
    h1 = add_indicators(fetch("60m", "1mo"))
    m15 = add_indicators(fetch("15m", "5d"))
    if len(h1) < 210 or len(m15) < 30:
        print("Not enough data")
        return None

    h = h1.iloc[-2]
    c = m15.iloc[-2]
    p = m15.iloc[-3]

    uptrend = h["ema50"] > h["ema200"] and h["close"] > h["ema50"]
    downtrend = h["ema50"] < h["ema200"] and h["close"] < h["ema50"]

    side = None
    if (uptrend and p["low"] <= p["ema21"] and c["close"] > c["ema21"]
            and c["close"] > c["open"] and 40 <= c["rsi"] <= 65):
        side = "BUY"
    elif (downtrend and p["high"] >= p["ema21"] and c["close"] < c["ema21"]
            and c["close"] < c["open"] and 35 <= c["rsi"] <= 60):
        side = "SELL"
    if side is None:
        return None

    entry = float(m15.iloc[-1]["close"])
    atr = float(c["atr"])
    sl_d, tp_d = SL_ATR * atr, TP_ATR * atr
    if side == "BUY":
        sl, tp = entry - sl_d, entry + tp_d
    else:
        sl, tp = entry + sl_d, entry - tp_d
    return side, entry, sl, tp, sl_d, tp_d, int(c["time"])


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


def main():
    if not TOKEN or not CHAT_ID:
        print("Missing TG_TOKEN / TG_CHAT_ID")
        return
    now = datetime.now(timezone.utc)
    state = load_state()

    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        tg_send("✅ Gold signal bot is working.")

    if state.get("date") != str(now.date()):
        state["date"] = str(now.date())
        state["count"] = 0

    in_session = SESSION_START_UTC <= now.hour < SESSION_END_UTC
    gap_ok = (now.timestamp() - state.get("last_ts", 0)) > MIN_GAP_MINUTES * 60

    if in_session and now.weekday() < 5 and gap_ok and state["count"] < MAX_SIGNALS_PER_DAY:
        sig = find_signal()
        if sig and sig[6] != state.get("last_candle"):
            side, entry, sl, tp, sl_d, tp_d, candle = sig
            state["count"] += 1
            state["last_ts"] = now.timestamp()
            state["last_candle"] = candle
            emoji = "🟢" if side == "BUY" else "🔴"
            tg_send(
                f"{emoji} GOLD {side}\n"
                f"Entry (approx): {entry:.2f}\n"
                f"SL: {sl:.2f}  (distance {sl_d:.1f})\n"
                f"TP: {tp:.2f}  (distance {tp_d:.1f})\n"
                f"RR: 1:{TP_ATR / SL_ATR:.0f}\n"
                f"Signal {state['count']}/{MAX_SIGNALS_PER_DAY} today\n\n"
                f"Broker price may differ: use the distances from YOUR entry price.\n"
                f"Risk max 1% of balance."
            )
    save_state(state)


if __name__ == "__main__":
    main()
