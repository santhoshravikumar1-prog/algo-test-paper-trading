"""Algo paper-trading and backtest app for the EMA 9 + VWAP + ATR trailing stop strategy."""
from __future__ import annotations

import json
import os
import threading
import time as _time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from flask import Flask, jsonify, request, render_template

import strategy as st

IST = ZoneInfo('Asia/Kolkata')
BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, 'data')
PAPER_FILE = os.path.join(DATA_DIR, 'paper.json')
LOCK = threading.Lock()
CACHE: dict = {}
CACHE_TTL = 300  # seconds


def today_ist() -> date:
    return datetime.now(IST).date()


def parse_day(s: str | None, default: date) -> date:
    if not s:
        return default
    return datetime.strptime(s.strip(), '%Y-%m-%d').date()


def get_bars(symbol: str, dfrom: date, dto: date):
    ysym = st.to_yahoo(symbol)
    key = (ysym, dfrom.isoformat(), dto.isoformat())
    now = _time.time()
    hit = CACHE.get(key)
    if hit and now - hit[0] < CACHE_TTL:
        return hit[1]
    df = st.fetch_bars(ysym, dfrom, dto)
    CACHE[key] = (now, df)
    return df


# ---------------------------------------------------------------- paper store
def blank_paper() -> dict:
    return {
        'capital': 10000000.0,
        'qty': 2000,
        'atr_len': 14,
        'atr_mult': 2.0,
        'start_date': today_ist().isoformat(),
        'symbols': [],
        'results': {},
    }


def load_paper() -> dict:
    if os.path.exists(PAPER_FILE):
        try:
            with open(PAPER_FILE) as f:
                return json.load(f)
        except Exception:
            pass
    return blank_paper()


def save_paper(state: dict) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = PAPER_FILE + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, PAPER_FILE)


def paper_summary(state: dict) -> dict:
    today = today_ist().isoformat()
    closed, opened = [], []
    for sym, res in state['results'].items():
        for t in res.get('trades', []):
            t = dict(t)
            t['symbol'] = sym
            (closed if t['closed'] else opened).append(t)
    closed.sort(key=lambda t: t['exit_time'] or '')
    opened.sort(key=lambda t: t['entry_time'] or '')
    realized = round(sum(t['profit'] for t in closed), 2)
    unreal = round(sum(t['profit'] for t in opened), 2)
    invested_open = round(sum(t['invested'] for t in opened), 2)
    realized_today = round(sum(t['profit'] for t in closed if (t['exit_time'] or '').startswith(today)), 2)
    invested_today = round(sum(t['invested'] for t in opened + closed if (t['entry_time'] or '').startswith(today)), 2)
    cap = float(state['capital'])
    return {
        'capital': cap,
        'realized': realized,
        'unrealized': unreal,
        'invested_open': invested_open,
        'cash': round(cap + realized - invested_open, 2),
        'equity': round(cap + realized + unreal, 2),
        'realized_today': realized_today,
        'invested_today': invested_today,
        'closed': list(reversed(closed))[:200],
        'open': list(reversed(opened)),
        'symbols': state['symbols'],
        'updated': state.get('updated'),
        'start_date': state['start_date'],
        'qty': state['qty'],
        'atr_len': state['atr_len'],
        'atr_mult': state['atr_mult'],
    }


# ---------------------------------------------------------------- routes
app = Flask(__name__)


@app.get('/')
def index():
    return render_template('index.html')


@app.get('/api/backtest')
def api_backtest():
    sym = (request.args.get('symbol') or '').strip()
    if not sym:
        return jsonify({'error': 'Enter a stock symbol, for example KIRLFER or NSE:RELIANCE.'}), 400
    dto = parse_day(request.args.get('to'), today_ist())
    dfrom = parse_day(request.args.get('from'), dto - timedelta(days=30))
    if dfrom > dto:
        return jsonify({'error': 'The start date is after the end date.'}), 400
    if (dto - dfrom).days > 55:
        return jsonify({'error': 'Yahoo Finance gives 15-minute data for only 60 days. Keep the range within 55 days.'}), 400
    try:
        atr_len = int(request.args.get('atr_len', 14))
        atr_mult = float(request.args.get('atr_mult', 2))
        qty = int(request.args.get('qty', 2000))
        capital = float(request.args.get('capital', 1000000))
        if atr_len < 1 or atr_mult <= 0 or qty < 1 or capital <= 0:
            raise ValueError
    except ValueError:
        return jsonify({'error': 'Check the settings: ATR length, ATR multiplier, quantity and capital must be positive numbers.'}), 400

    try:
        df = get_bars(sym, dfrom, dto)
    except Exception as e:
        return jsonify({'error': f'Data download failed: {e}'}), 502
    if df.empty:
        return jsonify({'error': f'No 15-minute data found for "{sym}". Try a NSE symbol like KIRLFER or RELIANCE.'}), 404

    # bars inside the range (for the chart)
    view = df[(df.index.date >= dfrom) & (df.index.date <= dto)]
    if view.empty:
        return jsonify({'error': 'No trading bars in this date range. Check the symbol and dates.'}), 404

    trades = st.run_strategy(df, dfrom, dto, atr_len, atr_mult, qty)
    summary = st.summarize(trades)
    bars = [{'t': int(pd_ts.timestamp() * 1000), 'o': round(float(r['open']), 2),
             'h': round(float(r['high']), 2), 'l': round(float(r['low']), 2),
             'c': round(float(r['close']), 2)}
            for pd_ts, r in view.iterrows()]
    return jsonify({
        'symbol': st.display_ticker(sym),
        'from': dfrom.isoformat(), 'to': dto.isoformat(),
        'qty': qty, 'atr_len': atr_len, 'atr_mult': atr_mult,
        'summary': summary, 'trades': trades, 'bars': bars,
    })


@app.get('/api/paper')
def api_paper_get():
    with LOCK:
        state = load_paper()
        return jsonify(paper_summary(state))


@app.post('/api/paper/reset')
def api_paper_reset():
    body = request.get_json(silent=True) or {}
    try:
        capital = float(body.get('capital', 10000000))
        qty = int(body.get('qty', 2000))
        atr_len = int(body.get('atr_len', 14))
        atr_mult = float(body.get('atr_mult', 2))
        if capital <= 0 or qty < 1 or atr_len < 1 or atr_mult <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return jsonify({'error': 'Check the settings: capital, quantity, ATR length and ATR multiplier must be positive numbers.'}), 400
    with LOCK:
        state = blank_paper()
        state.update({'capital': capital, 'qty': qty, 'atr_len': atr_len,
                      'atr_mult': atr_mult, 'start_date': today_ist().isoformat(),
                      'updated': datetime.now(IST).isoformat(timespec='seconds')})
        save_paper(state)
        return jsonify(paper_summary(state))


@app.post('/api/paper/sync')
def api_paper_sync():
    body = request.get_json(silent=True) or {}
    raw = body.get('symbols') or []
    if isinstance(raw, str):
        raw = raw.split(',')
    syms = []
    for s in raw:
        t = st.display_ticker(str(s))
        if t and t not in syms:
            syms.append(t)
    if not syms:
        return jsonify({'error': 'Add at least one stock symbol.'}), 400
    if len(syms) > 12:
        return jsonify({'error': 'Sync up to 12 stocks at a time (Yahoo Finance is slow for big lists).'}), 400

    with LOCK:
        state = load_paper()
        start = parse_day(state['start_date'], today_ist())
        end = today_ist()
        errors = {}
        fresh = not state['results']
        for sym in syms:
            try:
                df = get_bars(sym, start, end)
            except Exception as e:
                errors[sym] = f'data download failed: {e}'
                continue
            if df.empty:
                errors[sym] = 'no data'
                continue
            # A fresh account started before today's market opened (or on a holiday)
            # starts from the latest trading session instead.
            if fresh:
                last_day = df.index[-1].date()
                fresh = False
                if last_day < start:
                    start = last_day
                    state['start_date'] = start.isoformat()
                    df = get_bars(sym, start, end)
            trades = st.run_strategy(df, start, end, state['atr_len'], state['atr_mult'], state['qty'])
            view = df[df.index.date >= start]
            last = float(view.iloc[-1]['close']) if not view.empty else None
            if last is None:
                errors.setdefault(sym, 'no bars since the paper account start date')
            state['results'][sym] = {
                'trades': trades,
                'last_price': round(last, 2) if last else None,
                'last_bar': view.index[-1].isoformat() if not view.empty else None,
            }
            if sym not in state['symbols']:
                state['symbols'].append(sym)
        state['updated'] = datetime.now(IST).isoformat(timespec='seconds')
        save_paper(state)
        out = paper_summary(state)
        out['errors'] = errors
        return jsonify(out)


if __name__ == '__main__':
    port = int(os.environ.get('PORT', '3001'))
    app.run(host='0.0.0.0', port=port, debug=False)
