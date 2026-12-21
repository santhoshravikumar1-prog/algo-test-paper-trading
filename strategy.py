"""EMA 9 + VWAP strategy with ATR trailing stop (from the user's Pine Script).

Backtest engine on 15-minute bars, plus data fetching from Yahoo Finance (free).
This is a Python translation of the Pine Script strategy "EMA 9 + VWAP Strategy
with ATR Trailing Stop - WIN THE TRADE".
"""
from __future__ import annotations

from datetime import date, datetime, time as dtime
import pandas as pd
import numpy as np

IST = 'Asia/Kolkata'
WARMUP_DAYS = 25


# ---------------------------------------------------------------- data fetch
def to_yahoo(symbol: str) -> str:
    """Map NSE:RELIANCE / RELIANCE / RELIANCE.NS -> RELIANCE.NS (NSE default)."""
    s = symbol.strip().upper()
    if ':' in s:
        ex, t = s.split(':', 1)
        if ex in ('NSE', 'NSI', 'NS'):
            return t + '.NS'
        if ex in ('BSE', 'BSE_IN', 'BO'):
            return t + '.BO'
        return t
    if s.endswith('.NS') or s.endswith('.BO'):
        return s
    return s + '.NS'


def display_ticker(symbol: str) -> str:
    s = symbol.strip().upper()
    if ':' in s:
        s = s.split(':', 1)[1]
    return s.replace('.NS', '').replace('.BO', '')


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    df = df.copy()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    need = {'open', 'high', 'low', 'close', 'volume'}
    if not need.issubset({str(c).lower() for c in df.columns}):
        return pd.DataFrame()
    df.columns = [str(c).lower() for c in df.columns]
    df = df[['open', 'high', 'low', 'close', 'volume']].apply(pd.to_numeric, errors='coerce').dropna()
    idx = df.index
    if getattr(idx, 'tz', None) is None:
        idx = idx.tz_localize('UTC')
    idx = idx.tz_convert(IST)
    df.index = idx
    # regular session bars only (09:15 .. 15:30 IST)
    tm = df.index.time
    df = df[(tm >= dtime(9, 15)) & (tm <= dtime(15, 30))]
    return df.sort_index()


def fetch_bars(yahoo_symbol: str, date_from: date, date_to: date) -> pd.DataFrame:
    """15m bars with warmup before date_from. Yahoo keeps 15m data for 60 days."""
    import yfinance as yf
    start = pd.Timestamp(date_from) - pd.Timedelta(days=WARMUP_DAYS)
    end = pd.Timestamp(date_to) + pd.Timedelta(days=1)
    raw = yf.download(yahoo_symbol, start=start.strftime('%Y-%m-%d'),
                      end=end.strftime('%Y-%m-%d'), interval='15m',
                      auto_adjust=False, progress=False, prepost=False)
    df = normalize(raw)
    if df.empty:
        return df
    try:
        df.attrs['name'] = yahoo_symbol
    except Exception:
        pass
    return df


# ---------------------------------------------------------------- indicators
def add_indicators(df: pd.DataFrame, atr_len: int = 14) -> pd.DataFrame:
    out = df.copy()
    out['ema'] = out['close'].ewm(span=9, adjust=False).mean()
    # session VWAP (reset each trading day), typical price = (h+l+c)/3
    tp = (out['high'] + out['low'] + out['close']) / 3.0
    day = pd.Series(out.index.date, index=out.index)
    pv = (tp * out['volume']).groupby(day).cumsum()
    vv = out['volume'].groupby(day).cumsum()
    out['vwap'] = (pv / vv.replace(0, np.nan)).ffill()
    # ATR with Wilder smoothing (same as Pine ta.atr)
    prev_close = out['close'].shift(1)
    tr = pd.concat([
        out['high'] - out['low'],
        (out['high'] - prev_close).abs(),
        (out['low'] - prev_close).abs(),
    ], axis=1).max(axis=1)
    out['atr'] = tr.ewm(alpha=1.0 / atr_len, adjust=False).mean()
    return out


# ---------------------------------------------------------------- backtest
def _iso(ts) -> str:
    return pd.Timestamp(ts).tz_convert(IST).isoformat() if pd.Timestamp(ts).tz is not None \
        else pd.Timestamp(ts).tz_localize(IST).isoformat()


def run_strategy(df: pd.DataFrame, start_date: date, end_date: date,
                 atr_len: int = 14, atr_mult: float = 2.0, qty: int = 2000) -> list[dict]:
    """Run the strategy on 15m bars. Entries fill at bar close (process_orders_on_close).

    Trailing stop: activates at ATR*mult of profit, then trails ATR*mult behind
    the best price. Fills use the stop price (or the bar open on a gap).
    """
    if df.empty:
        return []
    d = add_indicators(df, atr_len)
    d = d.dropna(subset=['ema', 'vwap', 'atr'])
    if d.empty:
        return []

    trades: list[dict] = []
    pos = None

    def open_pos(side, i, ts, price, atr):
        pts = float(atr) * atr_mult
        return {
            'side': side, 'entry_time': _iso(ts), 'entry': float(price),
            'entry_idx': i, 'pts': pts, 'off': pts,
            'active': False, 'extreme': float(price), 'qty': int(qty),
            'exit_time': None, 'exit': None, 'closed': False, 'reason': None,
        }

    def close_pos(p, ts, price, reason):
        p['exit_time'] = _iso(ts)
        p['exit'] = float(price)
        p['closed'] = True
        p['reason'] = reason
        sign = 1.0 if p['side'] == 'buy' else -1.0
        p['invested'] = round(p['entry'] * p['qty'], 2)
        p['profit'] = round((p['exit'] - p['entry']) * p['qty'] * sign, 2)
        p['pnl_pct'] = round((p['exit'] - p['entry']) / p['entry'] * 100 * sign, 2)
        trades.append(p)

    n = len(d)
    for i in range(1, n):
        ts = d.index[i]
        bar = d.iloc[i]
        day = ts.date()
        if day > end_date:
            break

        # ---- 1) trailing stop check inside the bar
        if pos is not None and i > pos['entry_idx']:
            o, h, l = float(bar['open']), float(bar['high']), float(bar['low'])
            if pos['side'] == 'buy':
                if not pos['active'] and h >= pos['entry'] + pos['pts']:
                    pos['active'] = True
                    pos['extreme'] = h
                if pos['active']:
                    pos['extreme'] = max(pos['extreme'], h)
                    stop = pos['extreme'] - pos['off']
                    if l <= stop:
                        price = o if o <= stop else stop
                        close_pos(pos, ts, price, 'trail stop')
                        pos = None
            else:
                if not pos['active'] and l <= pos['entry'] - pos['pts']:
                    pos['active'] = True
                    pos['extreme'] = l
                if pos['active']:
                    pos['extreme'] = min(pos['extreme'], l)
                    stop = pos['extreme'] + pos['off']
                    if h >= stop:
                        price = o if o >= stop else stop
                        close_pos(pos, ts, price, 'trail stop')
                        pos = None

        if day < start_date:
            continue

        # ---- 2) entry / reversal signals at bar close
        prev = d.iloc[i - 1]
        long_sig = prev['ema'] <= prev['vwap'] and bar['ema'] > bar['vwap']
        short_sig = prev['ema'] >= prev['vwap'] and bar['ema'] < bar['vwap']
        if not (long_sig or short_sig):
            continue

        want = 'buy' if long_sig else 'sell'
        if pos is not None:
            if pos['side'] == want:
                continue  # already in this direction (no pyramiding)
            close_pos(pos, ts, float(bar['close']), 'reversal')
            pos = None
        pos = open_pos(want, i, ts, float(bar['close']), float(bar['atr']))

    # open position at the end -> mark to last close (not counted as closed)
    if pos is not None:
        last_ts = d.index[-1]
        lc = float(d.iloc[-1]['close'])
        pos['exit_time'] = None
        pos['exit'] = lc
        pos['closed'] = False
        pos['reason'] = 'open'
        sign = 1.0 if pos['side'] == 'buy' else -1.0
        pos['invested'] = round(pos['entry'] * pos['qty'], 2)
        pos['profit'] = round((lc - pos['entry']) * pos['qty'] * sign, 2)
        pos['pnl_pct'] = round((lc - pos['entry']) / pos['entry'] * 100 * sign, 2)
        trades.append(pos)

    return trades


def summarize(trades: list[dict], bars: pd.DataFrame | None = None) -> dict:
    closed = [t for t in trades if t['closed']]
    opened = trades
    profit = round(sum(t['profit'] for t in closed), 2)
    wins = [t for t in closed if t['profit'] > 0]
    losses = [t for t in closed if t['profit'] <= 0]
    gross_win = sum(t['profit'] for t in wins)
    gross_loss = abs(sum(t['profit'] for t in losses))
    invested = round(sum(t['invested'] for t in opened), 2)
    # equity curve on closed trades + max drawdown
    eq = 0.0
    peak = 0.0
    max_dd = 0.0
    for t in closed:
        eq += t['profit']
        peak = max(peak, eq)
        max_dd = max(max_dd, peak - eq)
    return {
        'trades_closed': len(closed),
        'trades_open': len(opened) - len(closed),
        'total_invested': invested,
        'total_profit': profit,
        'win_rate': round(len(wins) / len(closed) * 100, 1) if closed else 0.0,
        'profit_factor': round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
        'avg_profit': round(profit / len(closed), 2) if closed else 0.0,
        'max_drawdown': round(max_dd, 2),
    }
