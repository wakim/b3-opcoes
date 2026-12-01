"""F15.15 — recálculo independente de `metrics_stock` (NÃO importa `b3o`).

Roda no `test`:

    podman compose run --rm test python scripts/f15_recalc.py

Lê os Parquet com DuckDB e reimplementa do zero, para PETR4, VALE3 e ITUB4 na
última sessão: ajuste por escala + provento (mesma regra de soma por data ex e
de visibilidade), RSI14, ATR14, ADX14, %B de Bollinger, beta_252 contra IBOV11,
skew_252, drawdown de 252 e yield TTM. Compara com `metrics_stock` e imprime
`campo | papel | nosso | recalculado | diff`. Critério: `|diff| <= 1e-6`.
"""

from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path

import duckdb
import numpy as np

DATA_DIR = Path("/data")
TICKERS = ("PETR4", "VALE3", "ITUB4")
BENCH = "IBOV11"
TOLERANCE = 1e-6


def _raw(con: duckdb.DuckDBPyConnection, ticker: str, start: date, end: date):
    paths = [
        str(path)
        for path in sorted((DATA_DIR / "raw_cotahist").glob("year=*/part-0.parquet"))
    ]
    rows = con.execute(
        "SELECT refdate, open, high, low, close, qty, volume, isin_underlying FROM ("
        "  SELECT refdate, open, high, low, close, qty, volume, isin_underlying,"
        "         row_number() OVER (PARTITION BY refdate ORDER BY"
        "           CASE WHEN tpmerc='010' THEN 0 ELSE 1 END) rn"
        "  FROM read_parquet(?) WHERE ticker=? AND tpmerc IN ('010','020')"
        "    AND refdate BETWEEN ? AND ?"
        ") WHERE rn=1 ORDER BY refdate",
        [paths, ticker, start, end],
    ).fetchall()
    return rows


def _events(con: duckdb.DuckDBPyConnection, ticker: str, end: date):
    scale: dict[date, float] = {}
    events = con.execute(
        "SELECT underlying, date, kind, delta_strike, factor FROM read_parquet(?)",
        [[str(p) for p in sorted((DATA_DIR / "strike_events").glob("year=*/part-0.parquet"))]],
    ).fetchall()
    cash: dict[date, float] = {}
    for underlying, when, kind, delta, factor in events:
        if underlying != ticker or when > end:
            continue
        if kind == "scale" and factor:
            scale[when] = float(factor)
        elif kind == "dividend" and delta:
            cash[when] = float(delta) / 100.0
    declared = con.execute(
        "SELECT ticker, kind, ex_date, amount_brl, approved_on, last_date_prior, price_factor,"
        " first_seen_at, last_seen_at, isin, label_raw, source FROM read_parquet(?)",
        [str(DATA_DIR / "corporate_actions" / "part-0.parquet")],
    ).fetchall()
    declared_cash: dict[date, float] = {}
    for row in declared:
        (
            tk,
            kind,
            ex_date,
            amount,
            approved,
            last_prior,
            price_factor,
            _f,
            _l,
            _i,
            _lr,
            _s,
        ) = row
        if tk != ticker or ex_date is None or ex_date > end:
            continue
        published = approved or last_prior or ex_date
        if published > end:
            continue
        if kind in ("dividend", "jcp", "income") and amount is not None:
            declared_cash[ex_date] = declared_cash.get(ex_date, 0.0) + float(amount)
    for when, amount in declared_cash.items():
        cash[when] = amount
    return scale, cash


def _adjust(rows, scale: dict[date, float], cash: dict[date, float], as_of: date):
    dates = [row[0] for row in rows]
    close_raw = [row[4] for row in rows]
    factors: dict[date, float] = {}
    for when, amount in cash.items():
        previous = next((d for d in reversed(dates) if d < when), None)
        if previous is None:
            continue
        previous_close = close_raw[dates.index(previous)] / 100.0
        denominator = previous_close * scale.get(when, 1.0)
        if denominator <= 0:
            continue
        ratio = amount / denominator
        if ratio > 0.30:
            continue
        factors[when] = 1.0 - ratio
    event_days = sorted(set(scale) | set(factors))
    # produto dos eventos POSTERIORES à barra (a barra do evento já está nova)
    adjusted = []
    for row in rows:
        factor = 1.0
        for day in event_days:
            if day > row[0]:
                factor *= scale.get(day, 1.0) * factors.get(day, 1.0)
        adjusted.append(
            (
                row[0],
                row[1] / 100.0 * factor,
                row[2] / 100.0 * factor,
                row[3] / 100.0 * factor,
                row[4] / 100.0 * factor,
            )
        )
    return adjusted


def _wilder(values: np.ndarray, period: int) -> np.ndarray:
    """Wilder com semente = média simples do primeiro bloco de `period` valores finitos.

    O `nan` estrutural do início (o DX do ADX só existe depois de 2·period barras)
    não pode envenenar a semente: é a mesma regra do módulo do projeto.
    """
    result = np.full(len(values), np.nan)
    finite = np.isfinite(values).astype(np.int64)
    if len(values) < period:
        return result
    counts = np.convolve(finite, np.ones(period, dtype=np.int64), mode="valid")
    hits = np.flatnonzero(counts == period)
    if hits.size == 0:
        return result
    start = int(hits[0])
    result[start + period - 1] = values[start : start + period].mean()
    alpha = 1.0 / period
    for index in range(start + period, len(values)):
        result[index] = result[index - 1] + alpha * (values[index] - result[index - 1])
    return result


def _ema(values: np.ndarray, period: int) -> np.ndarray:
    result = np.full(len(values), np.nan)
    if len(values) < period:
        return result
    result[period - 1] = values[:period].mean()
    alpha = 2.0 / (period + 1)
    for index in range(period, len(values)):
        result[index] = result[index - 1] + alpha * (values[index] - result[index - 1])
    return result


def _sma(values: np.ndarray, period: int) -> np.ndarray:
    result = np.full(len(values), np.nan)
    for index in range(period - 1, len(values)):
        result[index] = values[index - period + 1 : index + 1].mean()
    return result


def _rolling_std(values: np.ndarray, period: int, ddof: int = 0) -> np.ndarray:
    result = np.full(len(values), np.nan)
    for index in range(period - 1, len(values)):
        result[index] = values[index - period + 1 : index + 1].std(ddof=ddof)
    return result


def _indicators(adj, bench_close: dict[date, float]):
    dates = [row[0] for row in adj]
    high = np.array([row[2] for row in adj])
    low = np.array([row[3] for row in adj])
    close = np.array([row[4] for row in adj])
    out = {}

    gains = np.maximum(np.diff(close), 0.0)
    losses = np.maximum(-np.diff(close), 0.0)
    gain = _wilder(gains, 14)
    loss = _wilder(losses, 14)
    with np.errstate(divide="ignore", invalid="ignore"):
        rsi = 100.0 - 100.0 / (1.0 + gain / loss)
    out["rsi14"] = rsi[-1]

    true_range = np.maximum.reduce(
        [
            high - low,
            np.abs(high - np.roll(close, 1)),
            np.abs(low - np.roll(close, 1)),
        ]
    )
    true_range[0] = high[0] - low[0]
    atr = _wilder(true_range, 14)
    out["atr14_pct"] = 100.0 * atr[-1] / close[-1]

    plus_dm = np.zeros(len(close))
    minus_dm = np.zeros(len(close))
    for index in range(1, len(close)):
        up = high[index] - high[index - 1]
        down = low[index - 1] - low[index]
        # Empate de preço (diferença relativa <= 1e-12) vale 0 nos dois DMs: a
        # comparação estrita decidiria o empate pelo último bit da escala.
        if abs(up - down) <= 1e-12 * max(abs(up), abs(down)):
            continue
        plus_dm[index] = up if (up > down and up > 0) else 0.0
        minus_dm[index] = down if (down > up and down > 0) else 0.0
    tr_s = _wilder(true_range, 14)
    plus_s = _wilder(plus_dm, 14)
    minus_s = _wilder(minus_dm, 14)
    with np.errstate(divide="ignore", invalid="ignore"):
        plus_di = 100.0 * plus_s / tr_s
        minus_di = 100.0 * minus_s / tr_s
        dx = 100.0 * np.abs(plus_di - minus_di) / (plus_di + minus_di)
    adx = _wilder(dx, 14)
    out["adx14"] = adx[-1]

    sma20 = _sma(close, 20)
    std20 = _rolling_std(close, 20, ddof=0)
    lower = sma20 - 2.0 * std20
    out["bb_pct_b"] = (close[-1] - lower[-1]) / (4.0 * std20[-1])

    returns = np.diff(np.log(close))[-252:]
    out["skew_252"] = float(
        ((returns - returns.mean()) ** 3).mean() / (returns.var(ddof=0) ** 1.5)
    )

    window = close[-253:]
    running = np.maximum.accumulate(window)
    out["max_drawdown_252_pct"] = float(100.0 * np.min(window / running - 1.0))

    # §4.4: primeiro a INTERSEÇÃO de datas, depois os retornos (o IBOV11 é esparso;
    # parear retornos prontos de cada lado daria outro número).
    common = [day for day in dates if day in bench_close]
    close_by_date = dict(zip(dates, close, strict=True))
    pairs = [
        (
            math.log(close_by_date[common[index]] / close_by_date[common[index - 1]]),
            math.log(bench_close[common[index]] / bench_close[common[index - 1]]),
        )
        for index in range(1, len(common))
    ]
    pairs = pairs[-252:]
    stock = np.array([pair[0] for pair in pairs])
    market = np.array([pair[1] for pair in pairs])
    out["beta_252"] = float(np.cov(stock, market, ddof=1)[0, 1] / np.var(market, ddof=1))
    return out, dates, close


def _ttm_yield(adj, scale, cash, as_of: date, close_brl: float):
    dates = [row[0] for row in adj]
    index = dates.index(as_of)
    start = dates[max(0, index - 251)]
    total = 0.0
    for when, amount in cash.items():
        if when < start or when > as_of:
            continue
        factor = 1.0
        for day, value in scale.items():
            if when < day <= as_of:
                factor *= value
        total += amount * factor
    return {"div_ttm_brl": total, "div_yield_ttm_pct": 100.0 * total / close_brl}


def main() -> int:
    con = duckdb.connect()
    last = con.execute(
        "SELECT max(refdate) FROM read_parquet(?)",
        [[str(p) for p in sorted((DATA_DIR / "raw_cotahist").glob("year=*/part-0.parquet"))]],
    ).fetchone()[0]
    start = date(last.year - 2, 1, 1)
    bench_rows = _raw(con, BENCH, start, last)
    bench_close = {row[0]: row[4] / 100.0 for row in bench_rows}

    cursor = con.execute(
        "SELECT * FROM read_parquet(?) WHERE refdate=?",
        [
            [str(p) for p in sorted((DATA_DIR / "metrics_stock").glob("year=*/part-0.parquet"))],
            last,
        ],
    )
    names = [item[0] for item in cursor.description]
    ours = {
        row[names.index("ticker")]: dict(zip(names, row, strict=True))
        for row in cursor.fetchall()
    }

    results = []
    for ticker in TICKERS:
        rows = _raw(con, ticker, start, last)
        scale, cash = _events(con, ticker, last)
        adj = _adjust(rows, scale, cash, last)
        indicators, dates, close = _indicators(adj, bench_close)
        ttm = _ttm_yield(adj, scale, cash, last, close[-1])
        field_values = {**indicators, **ttm}
        row = ours.get(ticker)
        for field, value in field_values.items():
            mine = None if row is None else row.get(field)
            diff = (
                None
                if mine is None or value is None or (isinstance(mine, float) and math.isnan(mine))
                else abs(float(mine) - float(value))
            )
            results.append(
                {
                    "campo": field,
                    "papel": ticker,
                    "nosso": None if mine is None else float(mine),
                    "recalculado": float(value),
                    "diff": diff,
                }
            )

    worst = max((item["diff"] for item in results if item["diff"] is not None), default=0.0)
    for item in results:
        print(
            f"{item['campo']:<24} {item['papel']:<6} "
            f"nosso={item['nosso']!s:<22} recalc={item['recalculado']!s:<22} "
            f"diff={item['diff']}"
        )
    print(json.dumps({"sessao": last.isoformat(), "pior_diff": worst, "tolerancia": TOLERANCE}))
    return 0 if worst <= TOLERANCE else 1


if __name__ == "__main__":
    raise SystemExit(main())
