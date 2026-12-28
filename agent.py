import yfinance as yf
import requests

TOPIC = "evolve_ai_alerts_72941"
BALANCE = 585.78

# symbol: (yahoo ticker, SL distance, TP distance, lot)
WATCH = {
    "XAUUSD": ("GC=F", 5.0, 10.0, 0.01),      # Gold
    "XAGUSD": ("SI=F", 0.30, 0.60, 0.01),     # Silver
    "EURUSD": ("EURUSD=X", 0.0030, 0.0060, 0.02),
    "GBPUSD": ("GBPUSD=X", 0.0030, 0.0060, 0.02),
    "USDJPY": ("JPY=X", 0.30, 0.60, 0.02),
}

def send(title, msg):
    requests.post(f"https://ntfy.sh/{TOPIC}",
        data=msg.encode(),
        headers={"Title": title, "Priority": "high", "Tags": "chart_with_upwards_trend"})

for symbol, (ticker, sl_dist, tp_dist, lot) in WATCH.items():
    df = yf.download(ticker, period="5d", interval="15m", progress=False)
    if df.empty or len(df) < 60:
        continue
    close = df["Close"].squeeze()
    ema50 = close.ewm(span=50).mean()
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = -delta.clip(upper=0).rolling(14).mean()
    rsi = 100 - (100 / (1 + gain / loss))

    price, ema, r = float(close.iloc[-1]), float(ema50.iloc[-1]), float(rsi.iloc[-1])
    prev_price, prev_ema = float(close.iloc[-2]), float(ema50.iloc[-2])

    # Only alert on a fresh cross, so you don't get spammed every 15 min
    crossed_up = prev_price <= prev_ema and price > ema
    crossed_down = prev_price >= prev_ema and price < ema

    if crossed_up and r < 55:
        send(f"BUY {symbol}",
             f"Entry: {price:.5f}\nSL: {price-sl_dist:.5f}\nTP: {price+tp_dist:.5f}\nLot: {lot}\nRSI: {r:.0f} Trend: Up\nRisk: ${BALANCE*0.01:.2f}\nReply to Meta AI with WIN/LOSS")
        print("BUY", symbol, price)
    elif crossed_down and r > 45:
        send(f"SELL {symbol}",
             f"Entry: {price:.5f}\nSL: {price+sl_dist:.5f}\nTP: {price-tp_dist:.5f}\nLot: {lot}\nRSI: {r:.0f} Trend: Down\nRisk: ${BALANCE*0.01:.2f}\nReply to Meta AI with WIN/LOSS")
        print("SELL", symbol, price)
    else:
        print("WAIT", symbol, round(price,5), "RSI", round(r))
