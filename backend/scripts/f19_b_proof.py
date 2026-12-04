"""Prova independente do Pacote B (F19.4–F19.6) — **não importa `b3o`**.

Duas provas num script:

1. **Consulta à mão do filtro de exemplo** (`ret_20d_pct < -15`, `rsi14 < 35`,
   `n_liquid_series >= 3`) refeita a partir do Parquet, com a mesma semântica do
   `manual_query.py` desta pasta: universo do `screen` (mercado `010`/`020` por
   ISIN, janela de 20 sessões, corte de R$ 5 M em centavos) e vínculo
   opção→papel pelo ISIN. Compara com `manual_query.json` (universo, papéis
   considerados e acertos).

2. **Recálculo independente de `rsi14` e `ret_20d_pct`** de três papéis em
   2026-12-02, com `adjust_bars` **reimplementado** (escala + provento, a
   declarada vencendo a do B2, `f = 1 − D/C_prev·escala`, descarte acima de 30%)
   e sem usar `close_adj_brl` (V4 do veredito de fórmulas): a série é encadeada
   barra a barra, não lida do fechamento ajustado gravado.

Critério: `|Δ| <= 1e-9` nos dois campos, nos três papéis. Grava
`/data/out/f19-b-2026-12-04/proof.json`.

Uso: `podman compose run --rm test python scripts/f19_b_proof.py`
"""

from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path

import duckdb

DATA = Path("/data")
OUT = Path("/data/out/f19-b-2026-12-04/proof.json")
MANUAL = Path("/data/out/f19-b-2026-12-04/manual_query.json")
DAY = date(2026, 12, 2)
WINDOW = 20
VOLUME_MIN_CENTS = 500_000_000
TOLERANCE = 1e-9
CASH_KINDS = {"dividend", "jcp", "income"}
SUSPICIOUS_RATIO = 0.30
SOURCES = ("declared", "strike_events")


def q(connection: duckdb.DuckDBPyConnection, sql: str, params: list[object] | None = None):
    return connection.execute(sql, params or []).fetchall()


def table_paths(table: str) -> list[str]:
    return sorted(str(path) for path in (DATA / table).glob("*/part-0.parquet")) + sorted(
        str(path) for path in (DATA / table).glob("part-0.parquet")
    )


# --------------------------------------------------------------------------- #
# 1. Consulta à mão do filtro de exemplo
# --------------------------------------------------------------------------- #


def manual_filter(connection: duckdb.DuckDBPyConnection) -> dict[str, object]:
    raw = sorted(str(path) for path in (DATA / "raw_cotahist").glob("year=*/*.parquet"))
    series = sorted(str(path) for path in (DATA / "metrics_series").glob("year=*/*.parquet"))
    stock = sorted(str(path) for path in (DATA / "metrics_stock").glob("year=*/*.parquet"))
    underlying = sorted(
        str(path) for path in (DATA / "metrics_underlying").glob("year=*/*.parquet")
    )
    window = [
        row[0]
        for row in q(
            connection,
            "SELECT DISTINCT refdate FROM read_parquet(?) WHERE refdate <= ?"
            " ORDER BY 1 DESC LIMIT ?",
            [raw, DAY, WINDOW],
        )
    ]
    start, end = min(window), max(window)
    volumes = q(
        connection,
        "WITH bars AS ("
        "  SELECT refdate, ticker, volume,"
        "         row_number() OVER (PARTITION BY refdate, isin_underlying"
        "           ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END) AS rn"
        "  FROM read_parquet(?)"
        "  WHERE tpmerc IN ('010', '020') AND refdate BETWEEN ? AND ?"
        "    AND isin_underlying <> ''"
        ") SELECT ticker, sum(volume) FROM bars WHERE rn = 1 GROUP BY 1",
        [raw, start, end],
    )
    universe = sorted(
        ticker for ticker, total in volumes if int(total) // len(window) >= VOLUME_MIN_CENTS
    )
    spot = q(
        connection,
        "WITH spot AS ("
        "  SELECT ticker, close, isin_underlying,"
        "         row_number() OVER (PARTITION BY isin_underlying"
        "           ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END) AS rn"
        "  FROM read_parquet(?) WHERE refdate = ? AND tpmerc IN ('010', '020')"
        "    AND isin_underlying <> ''"
        ") SELECT ticker, close, isin_underlying FROM spot WHERE rn = 1",
        [raw, DAY],
    )
    close_by_ticker = {str(ticker): int(close) for ticker, close, _ in spot}
    ticker_by_isin = {str(isin): str(ticker) for ticker, _close, isin in spot}
    option_map: dict[str, str] = {}
    for ticker, isin in q(
        connection,
        "SELECT DISTINCT ticker, isin_underlying FROM read_parquet(?)"
        " WHERE refdate = ? AND tpmerc IN ('070', '080') AND isin_underlying <> ''",
        [raw, DAY],
    ):
        paper = ticker_by_isin.get(str(isin))
        if paper is not None:
            option_map[str(ticker)] = paper
    counts: dict[str, list[int]] = {}
    for ticker, is_liquid in q(
        connection,
        "SELECT ticker, is_liquid FROM read_parquet(?) WHERE refdate = ?",
        [series, DAY],
    ):
        paper = option_map.get(str(ticker))
        if paper is None:
            continue
        bucket = counts.setdefault(paper, [0, 0])
        bucket[0] += 1
        if is_liquid:
            bucket[1] += 1
    metric_rows = {
        str(paper): (iv, rv20, rv30, rv60, vrp)
        for paper, iv, rv20, rv30, rv60, vrp in q(
            connection,
            "SELECT underlying, iv_atm_30d, rv20, rv30, rv60, vrp"
            " FROM read_parquet(?) WHERE refdate = ?",
            [underlying, DAY],
        )
    }
    stock_rows = {
        str(paper): (ret_20d, rsi14)
        for paper, ret_20d, rsi14 in q(
            connection,
            "SELECT ticker, ret_20d_pct, rsi14 FROM read_parquet(?) WHERE refdate = ?",
            [stock, DAY],
        )
    }
    matched: list[dict[str, object]] = []
    considered = 0
    for paper in universe:
        if paper not in close_by_ticker:
            continue
        metric = metric_rows.get(paper)
        if metric is None or not any(value is not None for value in metric):
            continue
        n_series, n_liquid = counts.get(paper, [0, 0])
        if n_series == 0:
            continue
        considered += 1
        values = stock_rows.get(paper)
        ret_20d, rsi14 = values if values is not None else (None, None)
        if (
            ret_20d is not None
            and rsi14 is not None
            and float(ret_20d) < -15.0
            and float(rsi14) < 35.0
            and n_liquid >= 3
        ):
            matched.append(
                {
                    "underlying": paper,
                    "ret_20d_pct": float(ret_20d),
                    "rsi14": float(rsi14),
                    "n_liquid_series": n_liquid,
                }
            )
    return {
        "session": DAY.isoformat(),
        "window": {"start": str(start), "end": str(end), "sessions": len(window)},
        "universe_count": len(universe),
        "considered_count": considered,
        "matched_count": len(matched),
        "matched": sorted(matched, key=lambda item: str(item["underlying"])),
    }


# --------------------------------------------------------------------------- #
# 2. adjust_bars reimplementado (ADR-078) e as duas fórmulas
# --------------------------------------------------------------------------- #


def raw_bars(connection: duckdb.DuckDBPyConnection, ticker: str, start: date, end: date):
    rows = q(
        connection,
        "SELECT refdate, ticker, open, high, low, close, avg, qty, volume, tpmerc"
        " FROM read_parquet(?) WHERE ticker = ? AND tpmerc IN ('010', '020')"
        " AND refdate BETWEEN ? AND ?",
        [
            sorted(str(path) for path in (DATA / "raw_cotahist").glob("year=*/*.parquet")),
            ticker,
            start,
            end,
        ],
    )
    best: dict[date, tuple] = {}
    for row in rows:
        day = row[0]
        current = best.get(day)
        if current is None or (row[9] == "010" and current[9] != "010"):
            best[day] = row
    return [best[day] for day in sorted(best)]


def events_for(
    connection: duckdb.DuckDBPyConnection, ticker: str
) -> tuple[dict[date, float], list[tuple[date, float, date, str]], dict[str, int]]:
    """(escala por dia, proventos [(data ex, R$, publicado em, origem)], contagens)."""
    scale: dict[date, float] = {}
    cash: list[tuple[date, float, date, str]] = []
    counts = {"strike_scale": 0, "strike_cash": 0, "declared_scale": 0, "declared_cash": 0}
    for day, kind, delta, factor in q(
        connection,
        "SELECT date, kind, delta_strike, factor FROM read_parquet(?) WHERE underlying = ?"
        " ORDER BY date",
        [sorted(str(path) for path in (DATA / "strike_events").glob("year=*/*.parquet")), ticker],
    ):
        if kind == "scale" and factor is not None:
            scale[day] = scale.get(day, 1.0) * float(factor)
            counts["strike_scale"] += 1
        elif kind == "dividend" and delta:
            cash.append((day, float(delta) / 100.0, day, "strike_events"))
            counts["strike_cash"] += 1
    scale_days = set(scale)
    declared = q(
        connection,
        "SELECT ex_date, kind, amount_brl, price_factor, approved_on, last_date_prior"
        " FROM read_parquet(?) WHERE ticker = ? AND ex_date IS NOT NULL ORDER BY ex_date",
        [str(DATA / "corporate_actions" / "part-0.parquet"), ticker],
    )
    for ex_date, kind, amount, price_factor, approved_on, prior in declared:
        if price_factor is not None and ex_date not in scale_days:
            scale[ex_date] = scale.get(ex_date, 1.0) * float(price_factor)
            counts["declared_scale"] += 1
        if kind in CASH_KINDS and amount is not None:
            published = approved_on or prior or ex_date
            cash.append((ex_date, float(amount), published, "declared"))
            counts["declared_cash"] += 1
    return scale, cash, counts


def adjusted_closes(
    bars: list[tuple],
    scale: dict[date, float],
    cash: list[tuple[date, float, date, str]],
    as_of: date,
) -> tuple[list[date], list[float], dict[str, object]]:
    dates = [row[0] for row in bars]
    raw_close = {row[0]: int(row[5]) for row in bars}
    by_day: dict[date, dict[str, float]] = {}
    publication: dict[date, date] = {}
    for ex_date, amount, published, source in cash:
        if ex_date > as_of or published > as_of:
            continue
        by_day.setdefault(ex_date, {})
        by_day[ex_date][source] = by_day[ex_date].get(source, 0.0) + amount
        known = publication.get(ex_date)
        if known is None or published > known:
            publication[ex_date] = published
    scale_by_day = {
        day: factor for day, factor in scale.items() if day <= as_of and factor > 0.0
    }
    factors: dict[date, float] = {}
    mismatches: list[str] = []
    suspicious: list[str] = []
    used: list[str] = []
    for day in sorted(by_day):
        declared_amount = by_day[day].get("declared")
        b2_amount = by_day[day].get("strike_events")
        if (
            declared_amount is not None
            and b2_amount is not None
            and abs(declared_amount - b2_amount) > 0.01
        ):
            mismatches.append(day.isoformat())
        amount = declared_amount if declared_amount is not None else b2_amount
        if amount is None:
            continue
        previous = next((item for item in reversed(dates) if item < day), None)
        if previous is None or raw_close[previous] <= 0:
            continue
        denominator = float(raw_close[previous]) / 100.0 * scale_by_day.get(day, 1.0)
        ratio = amount / denominator
        if ratio > SUSPICIOUS_RATIO:
            suspicious.append(day.isoformat())
            continue
        factors[day] = 1.0 - ratio
        used.append("declared" if declared_amount is not None else "strike_events")
    event_days = sorted(set(scale_by_day) | set(factors))
    suffix = [1.0] * (len(event_days) + 1)
    for index in range(len(event_days) - 1, -1, -1):
        day = event_days[index]
        suffix[index] = (
            suffix[index + 1] * scale_by_day.get(day, 1.0) * factors.get(day, 1.0)
        )

    import bisect

    closes: list[float] = []
    applied: dict[str, float] = {}
    for day, bar in zip(dates, bars, strict=True):
        multiplier = suffix[bisect.bisect_right(event_days, day)]
        closes.append(int(bar[5]) / 100.0 * multiplier)
        if multiplier != 1.0:
            applied[day.isoformat()] = multiplier
    source = (
        "none"
        if not used
        else (used[0] if len(set(used)) == 1 else "mixed")
    )
    return dates, closes, {
        "adjust_source": source,
        "cash_factors": {day.isoformat(): value for day, value in sorted(factors.items())},
        "scale_by_day": {day.isoformat(): value for day, value in sorted(scale_by_day.items())},
        "applied_multiplier": applied,
        "dividend_source_mismatch": mismatches,
        "dividend_suspicious": suspicious,
    }


def returns_pct(close: list[float], window: int) -> list[float | None]:
    out: list[float | None] = [None] * len(close)
    for index in range(window, len(close)):
        current, earlier = close[index], close[index - window]
        if math.isfinite(current) and math.isfinite(earlier) and earlier > 0.0:
            out[index] = 100.0 * (current / earlier - 1.0)
    return out


def rsi(close: list[float], period: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(close)
    if len(close) < period + 1:
        return out
    change = [close[index] - close[index - 1] for index in range(1, len(close))]
    gains = [max(value, 0.0) for value in change]
    losses = [max(-value, 0.0) for value in change]
    # Wilder com semente = média simples dos `period` primeiros (technical._smoothed).
    average_gain = sum(gains[:period]) / period
    average_loss = sum(losses[:period]) / period
    alpha = 1.0 / period
    for offset in range(len(change)):
        if offset >= period:
            average_gain += alpha * (gains[offset] - average_gain)
            average_loss += alpha * (losses[offset] - average_loss)
        if offset < period - 1:
            continue
        if average_loss > 0.0:
            value = 100.0 - 100.0 / (1.0 + average_gain / average_loss)
        elif average_gain > 0.0:
            value = 100.0
        else:
            value = 50.0
        out[offset + 1] = value
    return out


def main() -> int:
    connection = duckdb.connect()
    report: dict[str, object] = {"session": DAY.isoformat(), "checks": [], "papers": []}

    manual = manual_filter(connection)
    baseline = json.loads(MANUAL.read_text(encoding="utf-8"))
    manual_ok = (
        manual["universe_count"] == baseline["universe_count"]
        and manual["considered_count"] == baseline["considered_count"]
        and manual["matched_count"] == baseline["matched_count"]
        and [item["underlying"] for item in manual["matched"]]
        == [item["underlying"] for item in baseline["matched"]]
        and all(
            abs(float(a["ret_20d_pct"]) - float(b["ret_20d_pct"])) <= TOLERANCE
            and abs(float(a["rsi14"]) - float(b["rsi14"])) <= TOLERANCE
            and a["n_liquid_series"] == b["n_liquid_series"]
            for a, b in zip(manual["matched"], baseline["matched"], strict=True)
        )
    )
    report["manual_query"] = {"computed": manual, "baseline": baseline}
    report["checks"].append(
        {
            "label": "consulta à mão reproduz universidade/papéis/acertos",
            "pass": manual_ok,
            "detail": (
                f"universo {manual['universe_count']} × {baseline['universe_count']}; "
                f"considerados {manual['considered_count']} × {baseline['considered_count']}; "
                f"acertos {manual['matched_count']} × {baseline['matched_count']}"
            ),
        }
    )

    start = q(
        connection,
        "SELECT min(refdate) FROM read_parquet(?)",
        [sorted(str(path) for path in (DATA / "raw_cotahist").glob("year=*/*.parquet"))],
    )[0][0]
    stock_paths = sorted(str(path) for path in (DATA / "metrics_stock").glob("year=*/*.parquet"))
    none_paper = q(
        connection,
        "SELECT ticker FROM read_parquet(?) WHERE refdate = ? AND adjust_source = 'none'"
        " AND ret_20d_pct IS NOT NULL AND rsi14 IS NOT NULL ORDER BY ticker LIMIT 1",
        [stock_paths, DAY],
    )
    if not none_paper:
        report["checks"].append(
            {"label": "papel com adjust_source=none encontrado", "pass": False, "detail": ""}
        )
        OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 1
    papers = ["PETR4", "SBSP3", str(none_paper[0][0])]

    for ticker in papers:
        lake_row = q(
            connection,
            "SELECT ret_20d_pct, rsi14, adjust_source, flags, n_bars FROM read_parquet(?)"
            " WHERE refdate = ? AND ticker = ?",
            [stock_paths, DAY, ticker],
        )
        if not lake_row:
            report["papers"].append({"ticker": ticker, "pass": False, "detail": "sem linha no lake"})
            continue
        lake_ret, lake_rsi, lake_source, lake_flags, lake_bars = lake_row[0]
        bars = raw_bars(connection, ticker, start, DAY)
        scale, cash, counts = events_for(connection, ticker)
        dates, closes, detail = adjusted_closes(bars, scale, cash, DAY)
        if DAY not in dates:
            report["papers"].append(
                {"ticker": ticker, "pass": False, "detail": "papel sem barra na sessão"}
            )
            continue
        index = dates.index(DAY)
        ret = returns_pct(closes, 20)[index]
        rsi_values = rsi(closes)
        rsi_value = rsi_values[index]
        delta_ret = None if ret is None or lake_ret is None else abs(float(ret) - float(lake_ret))
        delta_rsi = None if rsi_value is None or lake_rsi is None else abs(float(rsi_value) - float(lake_rsi))
        passed = (
            delta_ret is not None
            and delta_rsi is not None
            and delta_ret <= TOLERANCE
            and delta_rsi <= TOLERANCE
            and detail["adjust_source"] == lake_source
        )
        report["papers"].append(
            {
                "ticker": ticker,
                "n_bars_raw": len(bars),
                "n_bars_lake": lake_bars,
                "events": counts,
                "scale_by_day": detail["scale_by_day"],
                "cash_factors": detail["cash_factors"],
                "dividend_source_mismatch": detail["dividend_source_mismatch"],
                "dividend_suspicious": detail["dividend_suspicious"],
                "adjust_source": {"recomputed": detail["adjust_source"], "lake": lake_source},
                "ret_20d_pct": {"lake": lake_ret, "recomputed": ret, "abs_delta": delta_ret},
                "rsi14": {"lake": lake_rsi, "recomputed": rsi_value, "abs_delta": delta_rsi},
                "flags": list(lake_flags or ()),
                "pass": passed,
            }
        )
        report["checks"].append(
            {
                "label": f"{ticker}: rsi14 e ret_20d_pct |Δ| <= 1e-9",
                "pass": passed,
                "detail": f"ret {delta_ret:.3e} · rsi {delta_rsi:.3e} · fonte {detail['adjust_source']}",
            }
        )

    report["pass"] = all(bool(item["pass"]) for item in report["checks"]) and all(
        bool(item.get("pass")) for item in report["papers"]
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for item in report["checks"]:
        print(f"[{'PASS' if item['pass'] else 'FAIL'}] {item['label']} — {item['detail']}")
    print(f"RESULT={'PASS' if report['pass'] else 'FAIL'}")
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
