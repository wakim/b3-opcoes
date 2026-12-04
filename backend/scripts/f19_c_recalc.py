"""Recalculo independente do historico condicional (F19.8) — **sem importar `b3o`**.

Lê o JSON gravado por `b3o filter-history` e o arquivo de trilhas, e refaz, por
fora do pipeline:

1. o P&L de **3 entradas** (uma call, uma put e a ação) — marca de entrada,
   marca de saída, book/volume, os componentes de custo do `derive/cost.py`
   reimplementados a partir do `config.yaml`, P&L bruto, custo total, líquido e
   o `%` sobre o financeiro bruto;
2. a **distribuição** de uma estrutura/amostra (n, mediana, p25, p75, mín, máx)
   a partir de todas as trilhas válidas do bloco, com a mesma interpolação
   linear do F1b.

Tolerância: **1e-9 R$** nos campos da trilha (que guardam `repr` completo) e
**1e-9** no agregado contra o número **publicado** (6 casas), isto é,
`|round(recalculado, 6) − json| ≤ 1e-9`.

Roda no container `test` (`python scripts/f19_c_recalc.py`) e grava
`data/out/f19-c-<data>/recalc.json`. Sai com código 1 se qualquer delta passar
da tolerância.
"""

from __future__ import annotations

import gzip
import json
import math
import sys
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import yaml

DATA = Path("/data")
CONFIG = Path("/app/config.yaml")
TOLERANCE = 1e-9
OUT = DATA / "out" / "f19-c-2026-12-04"

FAILURES: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"[{'OK   ' if ok else 'FALHA'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


def close(label: str, got: float, want: float, tol: float = TOLERANCE) -> float:
    delta = abs(float(got) - float(want))
    check(label, delta <= tol, f"|Δ| = {delta:.3e} (recalc {got!r}, json {want!r})")
    return delta


# --------------------------------------------------------------------------- #
# Leitura
# --------------------------------------------------------------------------- #


def load_report() -> tuple[dict[str, Any], Path]:
    """Acha o JSON oficial (o mais recente que não seja de sonda)."""
    candidates = sorted(
        path
        for path in (DATA / "out").glob("filter-history-*.json")
        if path.stat().st_size > 5_000
    )
    if not candidates:
        raise SystemExit("nenhum filter-history-*.json em /data/out")
    path = candidates[-1]
    return json.loads(path.read_text(encoding="utf-8")), path


def load_trails(report: dict[str, Any]) -> list[dict[str, Any]]:
    relative = str(report["audit"]["trails_path"])
    path = DATA / relative.removeprefix("data/")
    rows: list[dict[str, Any]] = []
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            rows.append(json.loads(line))
    return rows


def load_costs() -> dict[str, Any]:
    raw = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    costs = raw.get("costs") or {}
    return {
        "option": costs["option"],
        "stock": costs["stock"],
        "corretagem": float(costs["corretagem"]["brl_por_contrato"]),
        "fit": float(costs["slippage"]["fit_pct"]),
        "excess": float(costs["slippage"]["excess_pct"]),
    }


class Lake:
    """DuckDB direto (nada de `b3o`): só as linhas que a conferência precisa."""

    def __init__(self) -> None:
        self.con = duckdb.connect()
        self.con.execute("SET memory_limit='900MB'")
        self.con.execute("SET temp_directory='/tmp/duckdb_f19c_recalc'")

    def series(self, ticker: str, day: date, entry: date) -> dict[str, Any] | None:
        row = self.con.execute(
            "SELECT mid, quote_factor, maturity, side FROM read_parquet("
            "'/data/metrics_series/year=*/part-0.parquet')"
            " WHERE ticker = ? AND refdate = ? ORDER BY maturity LIMIT 1",
            [ticker, day],
        ).fetchone()
        if row is None:
            return None
        return {
            "mid_cents": float(row[0]),
            "quote_factor": int(row[1] or 1),
            "maturity": row[2],
            "side": str(row[3]),
        }

    def book(self, ticker: str, day: date) -> dict[str, Any] | None:
        row = self.con.execute(
            "SELECT best_bid, best_ask, volume, quote_factor FROM ("
            "  SELECT best_bid, best_ask, volume, quote_factor,"
            "         row_number() OVER (PARTITION BY ticker ORDER BY volume DESC) AS rn"
            "  FROM read_parquet('/data/raw_cotahist/year=*/part-0.parquet')"
            "  WHERE refdate = ? AND ticker = ? AND tpmerc IN ('070', '080')"
            ") WHERE rn = 1",
            [day, ticker],
        ).fetchone()
        if row is None:
            return None
        return {
            "bid": None if row[0] is None or int(row[0]) <= 0 else float(row[0]),
            "ask": None if row[1] is None or int(row[1]) <= 0 else float(row[1]),
            "volume": None if row[2] is None else float(row[2]),
            "quote_factor": int(row[3] or 1),
        }

    def spot(self, paper: str, day: date) -> dict[str, Any] | None:
        row = self.con.execute(
            "SELECT close, best_bid, best_ask, volume, quote_factor FROM ("
            "  SELECT close, best_bid, best_ask, volume, quote_factor,"
            "         row_number() OVER (PARTITION BY ticker, refdate"
            "           ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END) AS rn"
            "  FROM read_parquet('/data/raw_cotahist/year=*/part-0.parquet')"
            "  WHERE refdate = ? AND ticker = ? AND tpmerc IN ('010', '020')"
            ") WHERE rn = 1",
            [day, paper],
        ).fetchone()
        if row is None:
            return None
        return {
            "close": float(row[0]),
            "bid": None if row[1] is None or int(row[1]) <= 0 else float(row[1]),
            "ask": None if row[2] is None or int(row[2]) <= 0 else float(row[2]),
            "volume": None if row[3] is None else float(row[3]),
            "quote_factor": int(row[4] or 1),
        }


# --------------------------------------------------------------------------- #
# Custo (fórmula do derive/cost.py, escrita de novo a partir do config)
# --------------------------------------------------------------------------- #


def one_way_cost(
    kind: str,
    quote_factor: int,
    price_brl: float,
    bid_cents: float | None,
    ask_cents: float | None,
    volume_cents: float | None,
    costs: dict[str, Any],
    quantity: int = 100,
) -> float | None:
    rates = costs[kind]
    notional = price_brl * quantity
    negociacao = notional * float(rates["negociacao_pct"]) / 100.0
    liquidacao = notional * float(rates["liquidacao_pct"]) / 100.0
    registro = notional * float(rates["registro_pct"]) / 100.0
    corretagem = quantity / 100.0 * costs["corretagem"]
    bid = None if bid_cents is None else bid_cents / quote_factor / 100.0
    ask = None if ask_cents is None else ask_cents / quote_factor / 100.0
    if bid is None or ask is None or bid <= 0.0 or ask <= 0.0 or ask <= bid:
        spread_half = None
    else:
        spread_half = (ask - bid) / 2.0 * quantity
    volume = None if volume_cents is None else volume_cents / 100.0
    if volume is None:
        slippage = None
    else:
        pct = costs["fit"] if notional <= volume else costs["excess"]
        slippage = notional * pct / 100.0
    components = (negociacao, liquidacao, registro, corretagem, spread_half, slippage)
    if any(value is None for value in components):
        return None
    return float(sum(value for value in components if value is not None))


# --------------------------------------------------------------------------- #
# Distribuição
# --------------------------------------------------------------------------- #


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def summary(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {"n": 0, "median": None, "p25": None, "p75": None, "min": None, "max": None}
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "median": percentile(ordered, 0.5),
        "p25": percentile(ordered, 0.25),
        "p75": percentile(ordered, 0.75),
        "min": ordered[0],
        "max": ordered[-1],
    }


def compare_block(label: str, recomputed: dict[str, Any], published: dict[str, Any]) -> None:
    check(f"{label}: n", recomputed["n"] == published["n"],
          f"{recomputed['n']} x {published['n']}")
    for key in ("median", "p25", "p75", "min", "max"):
        want = published["pnl_brl"][key]
        got = recomputed[key]
        if want is None or got is None:
            check(f"{label}.pnl_brl.{key}", want is None and got is None,
                  f"{got!r} x {want!r}")
            continue
        check(
            f"{label}.pnl_brl.{key}",
            abs(round(float(got), 6) - float(want)) <= TOLERANCE,
            f"|Δ| = {abs(round(float(got), 6) - float(want)):.3e}",
        )


# --------------------------------------------------------------------------- #
# Prova
# --------------------------------------------------------------------------- #


def pick(rows: list[dict[str, Any]], structure: str, samples: list[str]) -> dict[str, Any] | None:
    """Primeira trilha válida **condicional** da estrutura (base só como reserva)."""
    for wanted in ("conditional", "base_incondicional"):
        for sample in samples:
            for row in rows:
                if (
                    row["structure"] == structure
                    and row["sample"] == sample
                    and row["set"] == wanted
                    and row["void"] is None
                ):
                    return row
    return None


def main() -> int:
    report, path = load_report()
    trails = load_trails(report)
    costs = load_costs()
    lake = Lake()
    print(f"relatório  {path}")
    print(f"trilhas    {len(trails)} linha(s) · sha {report['audit']['trails_sha256'][:16]}…")
    print(f"modelo     {report['model_version']} · stock {report['stock_version']}")

    checks: list[dict[str, Any]] = []
    for structure, sample_order in (
        ("call_atm_30du", ["2024-2025", "2026"]),
        ("put_atm_30du", ["2026", "2024-2025"]),
        ("stock", ["2026", "2024-2025"]),
    ):
        row = pick(trails, structure, sample_order)
        check(f"trilha válida para {structure}", row is not None)
        if row is None:
            continue
        entry = date.fromisoformat(row["entry_date"])
        exit_day = date.fromisoformat(row["exit_date"])
        entry_spot = lake.spot(row["paper"], entry)
        exit_spot = lake.spot(row["paper"], exit_day)
        entry_mark = None
        exit_mark = None
        entry_cost: float | None = None
        exit_cost: float | None = None
        if structure == "stock":
            entry_mark = entry_spot["close"] / 100.0
            exit_mark = exit_spot["close"] / 100.0
            entry_cost = one_way_cost(
                "stock", entry_spot["quote_factor"], entry_mark, entry_spot["bid"],
                entry_spot["ask"], entry_spot["volume"], costs,
            )
            exit_cost = one_way_cost(
                "stock", exit_spot["quote_factor"], exit_mark, exit_spot["bid"],
                exit_spot["ask"], exit_spot["volume"], costs,
            )
        else:
            entry_series = lake.series(row["ticker"], entry, entry)
            exit_series = lake.series(row["ticker"], exit_day, entry)
            entry_book = lake.book(row["ticker"], entry)
            exit_book = lake.book(row["ticker"], exit_day)
            entry_mark = entry_series["mid_cents"] / 100.0
            exit_mark = exit_series["mid_cents"] / 100.0
            entry_cost = one_way_cost(
                "option", entry_book["quote_factor"], entry_mark, entry_book["bid"],
                entry_book["ask"], entry_book["volume"], costs,
            )
            exit_cost = one_way_cost(
                "option", exit_book["quote_factor"], exit_mark, exit_book["bid"],
                exit_book["ask"], exit_book["volume"], costs,
            )
        gross = (exit_mark - entry_mark) * 100.0
        premium = entry_mark * 100.0
        net = gross - entry_cost - exit_cost
        pct = 100.0 * net / premium
        label = f"{structure} {row['paper']} {row['entry_date']}→{row['exit_date']}"
        close(f"{label}: marca de entrada", entry_mark, row["entry_mark_brl"])
        close(f"{label}: marca de saída", exit_mark, row["exit_mark_brl"])
        close(f"{label}: custo de entrada", entry_cost, row["entry_cost_brl"])
        close(f"{label}: custo de saída", exit_cost, row["exit_cost_brl"])
        close(f"{label}: P&L bruto", gross, row["gross_pnl_brl"])
        close(f"{label}: prêmio bruto", premium, row["gross_premium_brl"])
        close(f"{label}: P&L líquido", net, row["net_pnl_brl"])
        close(f"{label}: % sobre o bruto", pct, row["pnl_pct_gross"])
        checks.append(
            {
                "structure": structure,
                "paper": row["paper"],
                "entry_date": row["entry_date"],
                "exit_date": row["exit_date"],
                "ticker": row["ticker"],
                "entry_mark_brl": entry_mark,
                "exit_mark_brl": exit_mark,
                "entry_cost_brl": entry_cost,
                "exit_cost_brl": exit_cost,
                "gross_pnl_brl": gross,
                "net_pnl_brl": net,
                "gross_premium_brl": premium,
                "pnl_pct_gross": pct,
                "set": row["set"],
                "sample": row["sample"],
            }
        )

    # distribuição por fora: o bloco condicional com mais trilhas válidas e a
    # base da mesma estrutura/amostra (incondicional e mesmos papéis).
    block = max(
        (
            (sample, structure)
            for sample in ("2024-2025", "2026")
            for structure in ("call_atm_30du", "put_atm_30du", "stock")
        ),
        key=lambda item: sum(
            1
            for row in trails
            if row["sample"] == item[0]
            and row["structure"] == item[1]
            and row["set"] == "conditional"
            and row["void"] is None
        ),
    )
    sample, structure = block
    print(f"\ndistribuição conferida: {sample} · {structure} (condicional)")
    conditional = [
        row["net_pnl_brl"]
        for row in trails
        if row["sample"] == sample
        and row["structure"] == structure
        and row["set"] == "conditional"
        and row["void"] is None
    ]
    pct_values = [
        row["pnl_pct_gross"]
        for row in trails
        if row["sample"] == sample
        and row["structure"] == structure
        and row["set"] == "conditional"
        and row["void"] is None
    ]
    published = report["results"][sample]["conditional"][structure]
    compare_block("condicional", summary(conditional), published)
    pct_summary = summary(pct_values)
    for key in ("median", "p25", "p75", "min", "max"):
        want = published["pnl_pct_gross"][key]
        got = pct_summary[key]
        if want is None or got is None:
            check(f"condicional.pnl_pct_gross.{key}", want is None and got is None, "")
        else:
            check(
                f"condicional.pnl_pct_gross.{key}",
                abs(round(float(got), 6) - float(want)) <= TOLERANCE,
                f"|Δ| = {abs(round(float(got), 6) - float(want)):.3e}",
            )

    dev_papers = {
        row["paper"]
        for row in trails
        if row["sample"] == "2024-2025" and row["set"] == "conditional"
    }
    base_all = [
        row["net_pnl_brl"]
        for row in trails
        if row["sample"] == sample
        and row["structure"] == structure
        and row["set"] == "base_incondicional"
        and row["void"] is None
    ]
    base_subset = [
        row["net_pnl_brl"]
        for row in trails
        if row["sample"] == sample
        and row["structure"] == structure
        and row["set"] == "base_incondicional"
        and row["void"] is None
        and row["paper"] in dev_papers
    ]
    compare_block(
        "base_incondicional", summary(base_all),
        report["results"][sample]["base_incondicional"][structure],
    )
    compare_block(
        "base_mesmos_papeis", summary(base_subset),
        report["results"][sample]["base_mesmos_papeis"][structure],
    )

    payload = {
        "report": str(path),
        "prereg_sha256": report["prereg"]["sha256"],
        "model_version": report["model_version"],
        "entries": checks,
        "distribution_block": {"sample": sample, "structure": structure},
        "pass": not FAILURES,
        "failures": FAILURES,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "recalc.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"\n{'PASS' if not FAILURES else 'FAIL'} — {len(FAILURES)} falha(s)")
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    sys.exit(main())
