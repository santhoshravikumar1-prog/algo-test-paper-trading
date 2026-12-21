# Algo Test & Paper Trading

A small free web app to backtest and paper trade the Pine Script strategy
"EMA 9 + VWAP Strategy with ATR Trailing Stop - WIN THE TRADE" on NSE stocks
with 15-minute bars. No real orders are placed. No API key is needed.

## What it does

- **Backtest** - pick a stock and date range. The app runs the strategy and
  shows the trade table (side, entry price and time, exit price and time, qty,
  invested amount, profit) and summary (total profit, win rate, profit factor,
  max drawdown, total invested) plus a price chart with trade markers.
- **Paper Trading** - a virtual account with virtual money. Add stock symbols
  and press **Sync now**. The app runs the strategy on every 15-minute bar
  since the account start date and applies the fills to the account (entries
  at bar close, exits at the trailing stop). It shows open positions, closed
  trades, profit today, invested today, cash and equity.

## The strategy (same logic as the Pine Script)

- Indicators: EMA 9, session VWAP, ATR (Wilder, length 14).
- Buy when EMA 9 crosses above VWAP. Sell (short) when EMA 9 crosses below VWAP.
- One position at a time. A reverse signal closes the position and opens the
  opposite one at the bar close (order size 2000 shares by default).
- Exit: ATR trailing stop with `trail_points = trail_offset = 2 x ATR`.
- Entries fill at bar close (`process_orders_on_close = true`).

Notes on accuracy: the trailing stop is simulated on 15-minute OHLC bars
(activation at ATR x multiplier of profit, then trail ATR x multiplier behind
the best price, gap fills at the bar open). TradingView's broker emulator on
a 15-minute chart uses the same bar data. Intra-bar tick order can differ in
rare cases, so results can differ a little from the TradingView Strategy Tester.

## Data

Free 15-minute data from Yahoo Finance (`yfinance`), NSE symbols with `.NS`
(BSE with `.BO`). Yahoo keeps 15-minute data for about 60 days, so backtests
are limited to the last 55 days. Data can be delayed.

## Run it yourself

```bash
pip install -r requirements.txt
python app.py
```

Open http://localhost:3001 on your computer. On the iPad, use the preview link
in the chat. The paper account is saved in `data/paper.json`.

## Files

- `app.py` - Flask web server and API routes (`/api/backtest`, `/api/paper`).
- `strategy.py` - data fetch, indicators and the backtest engine.
- `templates/index.html` - single page UI (backtest + paper trading tabs).
- `requirements.txt` - Python packages.

## Warning

For learning and testing only. This is not investment advice. Paper trading
uses virtual money. Check every result before you trade with real money.
