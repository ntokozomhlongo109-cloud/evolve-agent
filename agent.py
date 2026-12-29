import yfinance as yf
import requests
import json
import os
import pandas as pd
from datetime import datetime, timezone, timedelta

TOPIC = "evolve_ai_alerts_72941"
BALANCE = 585.78
RISK_PCT = 0.01          # 1% risk target
MAX_RISK_PCT = 0.02      # skip if minimum lot risks more than 2%
COOLDOWN_HOURS = 4
STATE_FILE = "state.json"

# Add big news times here in UTC. Format: "2026-12-30 19:00"
# Agent will stay quiet 30 min before and after.
NEWS_BLACKOUT_UTC = [
    "2026-12-30 19:00",  # FOMC minutes
]

# symbol: (yahoo ticker, contract size per 1.0 lot, min lot, inverse_to_dollar)
WATCH = {
    "XAUUSD": ("GC=F", 100, 0.01, True),
    "XAGUSD": ("SI=F", 5000, 0.01, True),
    "EURUSD": ("EURUSD=X", 100000, 0.01, True),
    "GBPUSD": ("GBPUSD=X", 100000, 0.01, True),
    "USDJPY": ("JPY=X", 100000, 0.01, False),
}

def send(title, msg):
    requests.post(
        f"https://ntfy.sh/{TOPIC}",
        data=msg.encode(),
        headers={"Title": title, "Priority": "high", "Tags": "chart_with_upwards_trend"},
        timeout=10,
    )

def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE) as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)

def get_data(ticker):
    df = yf.download(ticker, period="10d", interval="15m", progress=False, auto_adjust=False)
    if df is None or df.empty or len(df) < 220:
        return None
    return df

def indicators(df):
    close = df["Close"].squeeze()
    high = df["High"].squeeze()
    low = df["Low"].squeeze()

    ema50 = close.ewm(span=50, adjust=False).mean()
    ema200 = close.ewm(span=200, adjust=False).mean()

    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    rsi = 100 - (100 / (1 + gain / loss.replace(0, 1e-9)))

    macd = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    macd_hist = macd - macd.ewm(span=9, adjust=False).mean()

    prev_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1/14, adjust=False).mean()

    return close, high, low, ema50, ema200, rsi, macd_hist, atr

def trend_up_down(ticker, label):
    df = get_data(ticker)
    if df is None:
        print(f"WARNING: No {label} data, filter off")
        return None, None
    close, _, _, ema50, ema200, *_ = indicators(df)
    price = float(close.iloc[-1])
    e50 = float(ema50.iloc[-1])
    e200 = float(ema200.iloc[-1])
    up = price > e50 > e200
    down = price < e50 < e200
    print(f"{label}: price={price:.3f} up={up} down={down}")
    return up, down

def in_news_blackout(now):
    for item in NEWS_BLACKOUT_UTC:
        event = datetime.strptime(item, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        if abs((now - event).total_seconds()) <= 30 * 60:
            return True
    return False

now = datetime.now(timezone.utc)

# Session filter: only 05:00 to 20:00 UTC, roughly 07:00 to 22:00 SAST
if not (5 <= now.hour < 20):
    print("Outside trading session UTC", now.hour)
    raise SystemExit

if in_news_blackout(now):
    print("News blackout, no signals")
    raise SystemExit

dxy_up, dxy_down = trend_up_down("DX-Y.NYB", "DXY")
yields_up, yields_down = trend_up_down("^TNX", "US10Y")

state = load_state()

for symbol, (ticker, contract, min_lot, inverse) in WATCH.items():
    last = state.get(symbol)
    if last:
        last_time = datetime.fromisoformat(last)
        if now - last_time < timedelta(hours=COOLDOWN_HOURS):
            print("COOLDOWN", symbol)
            continue

    df = get_data(ticker)
    if df is None:
        print("NO DATA", symbol)
        continue

    close, high, low, ema50, ema200, rsi, hist, atr = indicators(df)

    price = float(close.iloc[-1])
    prev_price = float(close.iloc[-2])
    e50 = float(ema50.iloc[-1])
    prev_e50 = float(ema50.iloc[-2])
    e200 = float(ema200.iloc[-1])
    r = float(rsi.iloc[-1])
    h = float(hist.iloc[-1])
    prev_h = float(hist.iloc[-2])
    a = float(atr.iloc[-1])
    atr_avg = float(atr.rolling(50).mean().iloc[-1])

    # Volatility spike: candles are abnormally huge, stand aside
    if a > atr_avg * 2:
        print("VOLATILITY SPIKE, SKIP", symbol, round(a, 5), round(atr_avg, 5))
        continue

    crossed_up = prev_price <= prev_e50 and price > e50
    crossed_down = prev_price >= prev_e50 and price < e50

    # Support / resistance from last 96 bars, about 24 hours on M15
    resistance = float(high.iloc[-97:-1].max())
    support = float(low.iloc[-97:-1].min())
    room_up = resistance - price
    room_down = price - support

    # Dollar filter
    dollar_ok_buy = True
    dollar_ok_sell = True
    if dxy_up is not None:
        if inverse:
            dollar_ok_buy = not dxy_up
            dollar_ok_sell = not dxy_down
        else:
            dollar_ok_buy = not dxy_down
            dollar_ok_sell = not dxy_up

    # Yield filter, metals only
    yield_ok_buy = True
    yield_ok_sell = True
    if symbol in ("XAUUSD", "XAGUSD") and yields_up is not None:
        yield_ok_buy = not yields_up
        yield_ok_sell = not yields_down

    buy = (
        crossed_up
        and price > e200 and e50 > e200
        and 50 <= r <= 65
        and h > prev_h
        and dollar_ok_buy
        and yield_ok_buy
        and room_up > a * 1.5   # not buying straight into resistance
    )

    sell = (
        crossed_down
        and price < e200 and e50 < e200
        and 35 <= r <= 50
        and h < prev_h
        and dollar_ok_sell
        and yield_ok_sell
        and room_down > a * 1.5  # not selling straight into support
    )

    if not (buy or sell):
        print("WAIT", symbol, round(price, 5), "RSI", round(r),
              "DXYup", dxy_up, "YieldUp", yields_up)
        continue

    sl_dist = a * 1.5
    tp_dist = sl_dist * 2

    risk_target = BALANCE * RISK_PCT
    if symbol == "USDJPY":
        loss_per_lot = sl_dist * contract / price
    else:
        loss_per_lot = sl_dist * contract

    lot = max(min_lot, round((risk_target / loss_per_lot) / 0.01) * 0.01)
    lot = round(lot, 2)
    real_risk = loss_per_lot * lot

    if real_risk > BALANCE * MAX_RISK_PCT:
        print(f"SKIP {symbol}: min lot risks ${real_risk:.2f}, over 2%")
        continue

    direction = "BUY" if buy else "SELL"
    sl = price - sl_dist if buy else price + sl_dist
    tp = price + tp_dist if buy else price - tp_dist

    msg = (
        f"Entry: {price:.5f}\n"
        f"SL: {sl:.5f}\n"
        f"TP: {tp:.5f}\n"
        f"Lot: {lot:.2f}\n"
        f"RSI: {r:.0f} Trend: {'Up' if buy else 'Down'}\n"
        f"DXY: {'Up' if dxy_up else 'Down/Flat'} US10Y: {'Up' if yields_up else 'Down/Flat'}\n"
        f"Real Risk: ${real_risk:.2f} ({real_risk / BALANCE * 100:.1f}%)\n"
        f"Reply to Meta AI with WIN/LOSS"
    )

    send(f"{direction} {symbol}", msg)
    print(direction, symbol, round(price, 5), "lot", lot, "risk", round(real_risk, 2))
    state[symbol] = now.isoformat()

save_state(state) 
