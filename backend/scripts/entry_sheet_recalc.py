"""Recálculo **independente** da ficha de entrada (F19.1–F19.3).

Não importa `b3o`: lê os Parquet com DuckDB parametrizado, refaz
``breakeven_move_sigma`` e ``theta_pct_premium`` em PETRA456, PETRL14 e VALEL1
e compara (a) com os valores **sem arredondar** despejados pela QueryService
(`f19_a_raw_dump.py`) e (b) com o que a HTTP publica (6 casas).

Uso, na raiz::

    podman compose run --rm test python /app/scripts/entry_sheet_recalc.py

Evidência: ``/data/out/f19-a-2026-12-03/recalc.json`` (bind ``./data/out``).
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

import duckdb

SESSION = "2026-12-02"
YEAR = 2026
TARGETS = ("PETRA456", "PETRL14", "VALEL1")
TOLERANCE = 1e-9
OUT_DIR = Path("/data/out/f19-a-2026-12-03")


def parquets(table: str) -> list[str]:
    root = Path(os.environ.get("B3_DATA_DIR", "/data"))
    paths = sorted((root / table).glob(f"year={YEAR}/*.parquet"))
    if not paths:
        raise SystemExit(f"sem partição {table} para {YEAR} em {root}")
    return [str(path) for path in paths]


def from_lake() -> dict[str, dict[str, object]]:
    con = duckdb.connect()
    sql = """
    WITH spot AS (
      SELECT ticker, isin_underlying, close,
             row_number() OVER (PARTITION BY isin_underlying
               ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END) AS rn
      FROM read_parquet($raw)
      WHERE refdate = $day AND tpmerc IN ('010', '020') AND isin_underlying <> ''
    ), options AS (
      SELECT DISTINCT ticker, isin_underlying FROM read_parquet($raw)
      WHERE refdate = $day AND tpmerc IN ('070', '080') AND isin_underlying <> ''
    ), mapped AS (
      SELECT o.ticker AS option_ticker, s.ticker AS underlying, s.close AS spot_close
      FROM options o JOIN spot s
        ON s.isin_underlying = o.isin_underlying AND s.rn = 1
    ), bars AS (
      SELECT ticker, best_bid, best_ask, close, quote_factor,
             row_number() OVER (PARTITION BY ticker ORDER BY volume DESC) AS rn
      FROM read_parquet($raw)
      WHERE refdate = $day AND tpmerc IN ('070', '080')
    )
    SELECT m.ticker, m.side, m.strike, m.theta_brl, m.maturity,
           b.best_ask, b.best_bid, b.close, b.quote_factor, p.spot_close,
           t.exp_move_1s
    FROM read_parquet($metrics) m
    JOIN mapped p ON p.option_ticker = m.ticker
    LEFT JOIN bars b ON b.ticker = m.ticker AND b.rn = 1
    LEFT JOIN read_parquet($term) t
      ON t.refdate = $day AND t.underlying = p.underlying AND t.maturity = m.maturity
    WHERE m.refdate = $day
      AND m.ticker IN (SELECT unnest($targets::VARCHAR[]))
    ORDER BY m.ticker
    """
    rows = con.execute(
        sql,
        {
            "raw": parquets("raw_cotahist"),
            "metrics": parquets("metrics_series"),
            "term": parquets("metrics_term"),
            "day": SESSION,
            "targets": list(TARGETS),
        },
    ).fetchall()
    result: dict[str, dict[str, object]] = {}
    for row in rows:
        ticker, side, strike, theta, maturity, ask, bid, close, factor, spot_close, exp_move = row
        factor = int(factor) if factor else 1
        # ADR-106: ask de quem compra; book 0 no lake é ausência -> close.
        ask_brl = None if ask is None or int(ask) <= 0 else float(ask) / factor / 100.0
        close_brl = None if close is None else float(close) / factor / 100.0
        entry = ask_brl if ask_brl is not None else close_brl
        strike_brl = float(strike) / 100.0
        spot = None if spot_close is None else float(spot_close) / 100.0
        breakeven = (
            strike_brl + entry if str(side) == "C" else strike_brl - entry
        )
        move_pct = 100.0 * (breakeven / spot - 1.0)
        sigma = abs(move_pct / 100.0) / float(exp_move)
        theta_pct = 100.0 * float(theta) / entry
        result[str(ticker)] = {
            "maturity": str(maturity),
            "side": str(side),
            "entry_price_brl": entry,
            "spot_brl": spot,
            "strike_brl": strike_brl,
            "exp_move_1s": float(exp_move),
            "theta_brl": float(theta),
            "breakeven_brl": breakeven,
            "breakeven_move_pct": move_pct,
            "breakeven_move_sigma": sigma,
            "theta_pct_premium": theta_pct,
        }
    return result


def from_api() -> dict[str, dict[str, object]]:
    base = os.environ.get("B3_HTTP_URL", "http://app:8083").rstrip("/")
    url = (
        f"{base}/api/entry-sheets?date={SESSION}"
        f"&tickers={','.join(TARGETS)}&max_rows=60"
    )
    with urllib.request.urlopen(url, timeout=180) as response:
        payload = json.load(response)
    return {row["ticker"]: row for row in payload["data"]["rows"]}


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    independent = from_lake()
    published = from_api()
    raw = json.loads((OUT_DIR / "raw-service.json").read_text(encoding="utf-8"))["rows"]
    checks: list[dict[str, object]] = []
    ok = True
    for ticker in TARGETS:
        if ticker not in independent or ticker not in published or ticker not in raw:
            ok = False
            checks.append({"ticker": ticker, "error": "série ausente numa das fontes"})
            continue
        for field in ("breakeven_move_sigma", "theta_pct_premium"):
            mine = float(independent[ticker][field])
            service_value = float(raw[ticker][field])
            api_value = float(published[ticker][field])
            delta_raw = abs(mine - service_value)
            delta_public = abs(round(mine, 6) - api_value)
            passed = delta_raw <= TOLERANCE and delta_public == 0.0
            ok = ok and passed
            checks.append(
                {
                    "ticker": ticker,
                    "field": field,
                    "independent": mine,
                    "service_raw": service_value,
                    "api_published": api_value,
                    "delta_raw": delta_raw,
                    "delta_published": delta_public,
                    "pass": passed,
                }
            )
    report = {
        "session": SESSION,
        "series": list(TARGETS),
        "tolerance_raw": TOLERANCE,
        "formula_breakeven_move_sigma": (
            "abs((100*(K+P)/S-1)/100)/exp_move_1s do mesmo vencimento"
        ),
        "formula_theta_pct_premium": "100*theta_brl/entry_price_brl (theta por dia útil)",
        "checks": checks,
        "pass": ok,
    }
    (OUT_DIR / "recalc.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for item in checks:
        print(
            f"[{'PASS' if item.get('pass') else 'FAIL'}] "
            f"{item['ticker']} {item['field']} "
            f"independente={item.get('independent')!r} "
            f"service={item.get('service_raw')!r} "
            f"|delta|={item.get('delta_raw')!r} "
            f"publicado={item.get('api_published')!r}"
        )
    print(f"RESULT={'PASS' if ok else 'FAIL'} — {len(checks)} comparações")


if __name__ == "__main__":
    main()
