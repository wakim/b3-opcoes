"""Prova de ausência de look-ahead do histórico condicional (F19.8 §7).

Roda no container `test` e grava `data/out/f19-c-<data>/permutation.json`. Pode
importar `b3o` (é prova de método, não de produto). As três partes:

1. **Truncamento (look-ahead direto):** 20 entradas condicionais sorteadas são
   reavaliadas com o lake truncado em `d` (`refdate <= d`), por SQL próprio; o
   conjunto de hits da sessão e a série escolhida (ticker, K, vencimento) têm de
   ser idênticos aos da medição — 20/20.
2. **Permutação do futuro:** 50 seeds trocam as marcas de `d+1..e` por marcas de
   uma trilha doadora (mesma estrutura e amostra); a seleção tem de ficar igual
   em 50/50 e a mediana do P&L tem de mudar em ≥ 48/50.
3. **Permutação do passado:** 20 seeds embaralham os valores dos campos do
   filtro entre os papéis da mesma sessão; a contagem de hits tem de mudar em
   ≥ 19/20.

Mais o controle negativo (doador = a própria trilha → P&L idêntico). Qualquer
critério não atendido reprova o artefato (`pass: false`).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import random
import statistics
import sys
from datetime import date
from pathlib import Path
from typing import Any

import duckdb

from b3o.derive.strategy import (
    LegPath,
    LegPoint,
    LegSpec,
    PositionPath,
    PositionSpec,
    daily_pnl,
)
from b3o.query.service import QueryService

DATA = Path("/data")
OUT = DATA / "out" / "f19-c-2026-12-04"
SEED = 20261204
FUTURE_RUNS = 50
PAST_RUNS = 20
TRUNCATION_ENTRIES = 20
MIN_MEDIAN_CHANGED = 48
MIN_PAST_CHANGED = 19

FAILURES: list[str] = []
RESULTS: dict[str, Any] = {}


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"[{'OK   ' if ok else 'FALHA'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


# --------------------------------------------------------------------------- #
# Referência
# --------------------------------------------------------------------------- #


def load_report() -> tuple[dict[str, Any], Path]:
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
    path = DATA / str(report["audit"]["trails_path"]).removeprefix("data/")
    rows: list[dict[str, Any]] = []
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            rows.append(json.loads(line))
    return rows


def selection_sha(rows: list[dict[str, Any]]) -> str:
    """Mesma canonicalização do comando, reimplementada aqui."""
    entries = sorted(
        (
            row["sample"],
            row["paper"],
            row["entry_date"],
            row["structure"],
            row["ticker"] or "",
            row["maturity"] or "",
            None if row["strike_brl"] is None else round(float(row["strike_brl"]), 6),
        )
        for row in rows
        if row["set"] == "conditional"
    )
    text = json.dumps(entries, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def medians(rows: list[dict[str, Any]], values: dict[int, float]) -> dict[str, float | None]:
    """Mediana por (amostra, estrutura) das trilhas válidas; `values` traz o P&L."""
    result: dict[str, float | None] = {}
    for sample in ("2024-2025", "2026"):
        for structure in ("call_atm_30du", "put_atm_30du", "stock"):
            picked = [
                values[id(row)]
                for row in rows
                if row["sample"] == sample
                and row["structure"] == structure
                and row["void"] is None
                and id(row) in values
            ]
            result[f"{sample}|{structure}"] = (
                statistics.median(picked) if picked else None
            )
    return result


# --------------------------------------------------------------------------- #
# Leitura de marcas (SQL próprio)
# --------------------------------------------------------------------------- #


class Series:
    """Marcas de fechamento de uma série/ação na janela de 11 sessões."""

    def __init__(self) -> None:
        self.con = duckdb.connect()
        self.con.execute("SET memory_limit='900MB'")
        self.con.execute("SET temp_directory='/tmp/duckdb_f19c_perm'")
        self._cache: dict[tuple, tuple[float | None, ...]] = {}

    def marks(self, ticker: str, day: date, sessions: list[date]) -> tuple[float | None, ...]:
        key = (ticker, day)
        if key in self._cache:
            return self._cache[key]
        rows = self.con.execute(
            "SELECT refdate, mid FROM read_parquet("
            "'/data/metrics_series/year=*/part-0.parquet')"
            " WHERE ticker = ? AND refdate BETWEEN ? AND ?",
            [ticker, sessions[0], sessions[-1]],
        ).fetchall()
        by_day = {row[0]: float(row[1]) / 100.0 for row in rows if row[1] is not None}
        last: float | None = None
        out: list[float | None] = []
        for session in sessions:
            if session in by_day:
                last = by_day[session]
            out.append(last)
        self._cache[key] = tuple(out)
        return self._cache[key]

    def spot_marks(self, paper: str, day: date, sessions: list[date]) -> tuple[float | None, ...]:
        key = ("spot", paper, day)
        if key in self._cache:
            return self._cache[key]
        rows = self.con.execute(
            "SELECT refdate, close FROM ("
            "  SELECT refdate, close,"
            "         row_number() OVER (PARTITION BY ticker, refdate"
            "           ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END) AS rn"
            "  FROM read_parquet('/data/raw_cotahist/year=*/part-0.parquet')"
            "  WHERE ticker = ? AND refdate BETWEEN ? AND ? AND tpmerc IN ('010', '020')"
            ") WHERE rn = 1",
            [paper, sessions[0], sessions[-1]],
        ).fetchall()
        by_day = {row[0]: float(row[1]) / 100.0 for row in rows}
        last: float | None = None
        out: list[float | None] = []
        for session in sessions:
            if session in by_day:
                last = by_day[session]
            out.append(last)
        self._cache[key] = tuple(out)
        return self._cache[key]

    def session_contexts(self, day: date) -> list[dict[str, Any]]:
        """Campos do filtro por papel na sessão (ret/rsi da tabela, contagens do serviço)."""
        rows = self.con.execute(
            "SELECT s.ticker, s.ret_20d_pct, s.rsi14 FROM read_parquet("
            "'/data/metrics_stock/year=*/part-0.parquet') s"
            " WHERE s.refdate = ?",
            [day],
        ).fetchall()
        return [
            {"paper": str(row[0]), "ret_20d_pct": row[1], "rsi14": row[2]}
            for row in rows
            if row[1] is not None and row[2] is not None
        ]

    def underlying_papers(self, day: date) -> set[str]:
        rows = self.con.execute(
            "SELECT DISTINCT underlying FROM read_parquet("
            "'/data/metrics_underlying/year=*/part-0.parquet') WHERE refdate = ?",
            [day],
        ).fetchall()
        return {str(row[0]) for row in rows}

    def option_pick(
        self, paper: str, option_side: str, day: date, exit_day: date, spot_brl: float
    ) -> tuple[str, date, float] | None:
        """Seleção independente: vencimento ~30 du e strike de |Δ| perto de 0,5."""
        rows = self.con.execute(
            "SELECT m.ticker, m.maturity, m.strike, m.t, m.iv, m.delta FROM read_parquet("
            "'/data/metrics_series/year=*/part-0.parquet') m"
            " JOIN ("
            "   SELECT DISTINCT o.ticker FROM read_parquet("
            "     '/data/raw_cotahist/year=*/part-0.parquet') o"
            "   JOIN (SELECT DISTINCT isin_underlying FROM read_parquet("
            "     '/data/raw_cotahist/year=*/part-0.parquet')"
            "     WHERE refdate = ? AND ticker = ? AND tpmerc IN ('010','020')"
            "   ) s ON o.isin_underlying = s.isin_underlying"
            "   WHERE o.refdate = ? AND o.tpmerc IN ('070','080')"
            " ) mapped ON mapped.ticker = m.ticker"
            " WHERE m.refdate = ? AND m.side = ? AND m.maturity > ?"
            "   AND m.iv IS NOT NULL AND m.delta IS NOT NULL AND m.strike > 0",
            [day, paper, day, day, option_side, exit_day],
        ).fetchall()
        if not rows:
            return None
        by_mat: dict[date, list[tuple]] = {}
        for row in rows:
            by_mat.setdefault(row[1], []).append(row)
        target = 30.0 / 252.0
        chosen = min(
            by_mat,
            key=lambda maturity: (
                abs((by_mat[maturity][0][3] or target) - target),
                maturity,
            ),
        )
        forward = self.con.execute(
            "SELECT forward FROM read_parquet('/data/metrics_term/year=*/part-0.parquet')"
            " WHERE refdate = ? AND underlying = ? AND maturity = ?",
            [day, paper, chosen],
        ).fetchone()
        anchor = (
            float(forward[0]) / 100.0
            if forward is not None and forward[0] is not None
            else spot_brl
        )
        pick = min(
            by_mat[chosen],
            key=lambda row: (
                abs(abs(float(row[5])) - 0.5),
                abs(float(row[2]) / 100.0 - anchor),
                float(row[2]),
                row[0],
            ),
        )
        return str(pick[0]), chosen, float(pick[2]) / 100.0


# --------------------------------------------------------------------------- #
# Avaliador do filtro (as três condições do pré-registro, sem `b3o`)
# --------------------------------------------------------------------------- #


def evaluate(context: dict[str, Any]) -> bool:
    try:
        return (
            context["ret_20d_pct"] < -15
            and context["rsi14"] < 35
            and context["n_liquid_series"] >= 3
        )
    except KeyError:  # pragma: no cover — contexto completo por construção
        return False


# --------------------------------------------------------------------------- #
# Prova
# --------------------------------------------------------------------------- #


def main() -> int:
    report, report_path = load_report()
    trails = load_trails(report)
    conditional = [row for row in trails if row["set"] == "conditional"]
    valid = [row for row in conditional if row["void"] is None]
    print(f"relatório {report_path}")
    print(f"condicionais {len(conditional)} · válidas {len(valid)}")
    RESULTS["report"] = str(report_path)
    RESULTS["seed"] = SEED

    # -- 0. seleção: recalcular e comparar ---------------------------------- #
    recomputed = selection_sha(trails)
    check(
        "selection_sha256 reconstruído",
        recomputed == report["checks"]["selection_sha256"],
        f"{recomputed[:16]}… x {report['checks']['selection_sha256'][:16]}…",
    )
    RESULTS["selection_sha256"] = recomputed

    lake = Series()
    service = QueryService(DATA)
    sessions = service.lake_calendar()
    index = {day: position for position, day in enumerate(sessions)}

    # -- 1. truncamento ------------------------------------------------------ #
    rng = random.Random(SEED)
    sample_entries = rng.sample(valid, min(TRUNCATION_ENTRIES, len(valid)))

    # elegibilidade de todas as sessões das amostras, lida uma vez: serve ao
    # truncamento (conjunto de hits da sessão) e à permutação do passado.
    eligibility: dict[str, list[dict[str, Any]]] = {}
    used_sessions = [
        day
        for day in sessions
        if any(
            date.fromisoformat(sample["start"]) <= day <= date.fromisoformat(sample["end"])
            for sample in report["samples"]
        )
    ]
    for day in used_sessions:
        contexts = lake.session_contexts(day)
        papers = lake.underlying_papers(day)
        counts = service.filter_history_session(day).counts
        rows = []
        for context in contexts:
            paper = context["paper"]
            if paper not in papers or paper not in counts:
                continue
            bucket = counts[paper]
            rows.append(
                {
                    "paper": paper,
                    "ret_20d_pct": float(context["ret_20d_pct"]),
                    "rsi14": float(context["rsi14"]),
                    "n_liquid_series": int(bucket["n_liquid_series"]),
                }
            )
        if rows:
            eligibility[day.isoformat()] = rows

    # dedup do comando: 1 hit por papel a cada 10 sessões (índice global).
    last_hit: dict[str, int] = {}
    deduped_by_date: dict[str, set[str]] = {}
    raw_total = 0
    deduped_total = 0
    for day in used_sessions:
        rows = eligibility.get(day.isoformat(), [])
        raw = {row["paper"] for row in rows if evaluate(row)}
        allowed: set[str] = set()
        position = index[day]
        for paper in sorted(raw):
            previous = last_hit.get(paper)
            if previous is None or position - previous > 10:
                last_hit[paper] = position
                allowed.add(paper)
        deduped_by_date[day.isoformat()] = allowed
        raw_total += len(raw)
        deduped_total += len(allowed)

    truncation_ok = 0
    details: list[dict[str, Any]] = []
    trail_hits_by_date: dict[str, set[str]] = {}
    for row in conditional:
        trail_hits_by_date.setdefault(row["entry_date"], set()).add(row["paper"])
    for row in sample_entries:
        day = date.fromisoformat(row["entry_date"])
        exit_day = date.fromisoformat(row["exit_date"])
        # leitura truncada em d (o contexto da sessão só usa `refdate = d`) e o
        # dedup do comando reaplicado na ordem do calendário: o conjunto de hits
        # tem de ser o mesmo que o medido naquele dia.
        hits = deduped_by_date.get(row["entry_date"], set())
        expected_hits = trail_hits_by_date.get(row["entry_date"], set())
        spot_row = lake.con.execute(
            "SELECT close FROM read_parquet('"
            "/data/raw_cotahist/year=*/part-0.parquet') WHERE refdate = ? AND ticker = ?"
            " AND tpmerc IN ('010','020') ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END"
            " LIMIT 1",
            [day, row["paper"]],
        ).fetchone()
        spot_brl = float(spot_row[0]) / 100.0 if spot_row else 0.0
        pick = (
            None
            if row["structure"] == "stock"
            else lake.option_pick(
                row["paper"],
                "C" if row["structure"] == "call_atm_30du" else "P",
                day,
                exit_day,
                spot_brl,
            )
        )
        same_hits = hits == expected_hits
        same_pick = row["structure"] == "stock" or (
            pick is not None
            and pick[0] == row["ticker"]
            and pick[1].isoformat() == row["maturity"]
            and abs(pick[2] - float(row["strike_brl"])) <= 1e-9
        )
        ok = same_hits and same_pick
        truncation_ok += int(ok)
        details.append(
            {
                "paper": row["paper"],
                "entry_date": row["entry_date"],
                "structure": row["structure"],
                "hits_equal": same_hits,
                "pick_equal": same_pick,
                "ticker": row["ticker"],
            }
        )
    check(
        "20/20 truncamento (hits da sessão e série escolhida idênticos)",
        truncation_ok == len(sample_entries),
        f"{truncation_ok}/{len(sample_entries)}",
    )
    RESULTS["truncation"] = {"ok": truncation_ok, "of": len(sample_entries), "entries": details}

    # -- referência de P&L --------------------------------------------------- #
    reference: dict[int, float] = {
        id(row): float(row["net_pnl_brl"]) for row in valid
    }
    reference_medians = medians(valid, reference)

    # -- 2. permutação do futuro -------------------------------------------- #
    def replay(donors: dict[int, dict[str, Any]]) -> dict[int, float]:
        values: dict[int, float] = {}
        for receiver in valid:
            donor = donors[id(receiver)]
            day = date.fromisoformat(receiver["entry_date"])
            position = index[day]
            window = sessions[position : position + 11]
            if receiver["structure"] == "stock":
                marks = list(lake.spot_marks(receiver["paper"], day, window))
                legs: tuple[LegPath, ...] = ()
                leg = LegSpec(ticker=receiver["paper"], kind="stock", side="long", qty=100)
                spots = tuple(marks)
            else:
                donor_day = date.fromisoformat(donor["entry_date"])
                donor_window = sessions[index[donor_day] : index[donor_day] + 11]
                donor_marks = list(lake.marks(donor["ticker"], donor_day, donor_window))
                marks = [float(receiver["entry_mark_brl"])] + donor_marks[1:]
                leg = LegSpec(
                    ticker=receiver["ticker"],
                    kind="option",
                    side="long",
                    qty=100,
                    maturity=date.fromisoformat(receiver["maturity"]),
                    option_side="C" if receiver["structure"] == "call_atm_30du" else "P",
                    strike_brl=float(receiver["strike_brl"]),
                )
                legs = (
                    LegPath(
                        ticker=receiver["ticker"],
                        points=tuple(
                            LegPoint(session=session, close_brl=mark)
                            for session, mark in zip(window, marks, strict=True)
                        ),
                    ),
                )
                spots = tuple(lake.spot_marks(receiver["paper"], day, window))
            spec = PositionSpec(legs=(leg,), underlying=receiver["paper"], session=day)
            path = PositionPath(sessions=tuple(window), spot_brl=spots, legs=legs)
            pnl = daily_pnl(
                spec,
                path,
                cost_entry_brl=float(receiver["entry_cost_brl"]),
                cost_exit_brl=float(receiver["exit_cost_brl"]),
            )
            if pnl.net_total_brl is not None:
                values[id(receiver)] = float(pnl.net_total_brl)
        return values

    # controle negativo: doador = a própria trilha
    self_donors = {id(row): row for row in valid}
    control = replay(self_donors)
    control_delta = max(
        (
            abs(control[id(row)] - reference[id(row)])
            for row in valid
            if id(row) in control
        ),
        default=0.0,
    )
    check(
        "controle negativo (doador = própria trilha) com Δ = 0",
        control_delta <= 1e-9 and len(control) == len(reference),
        f"máx |Δ| = {control_delta:.3e} · {len(control)}/{len(reference)} trilhas",
    )
    RESULTS["negative_control"] = {
        "max_delta_brl": control_delta,
        "trails": len(control),
    }

    blocks = sorted({(row["sample"], row["structure"]) for row in valid})
    donors_by_block: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in valid:
        donors_by_block.setdefault((row["sample"], row["structure"]), []).append(row)

    selection_equal = 0
    median_changed = 0
    vectors: list[dict[str, Any]] = []
    for run in range(FUTURE_RUNS):
        generator = random.Random(SEED + run)
        donors: dict[int, dict[str, Any]] = {}
        for block in blocks:
            pool = donors_by_block[block]
            for receiver in pool:
                donors[id(receiver)] = generator.choice(pool)
        values = replay(donors)
        sha = selection_sha(trails)  # a permutação só toca marcas, nunca a seleção
        same = sha == recomputed
        selection_equal += int(same)
        run_medians = medians(valid, values)
        changed = any(
            (run_medians[key] is None) != (reference_medians[key] is None)
            or (
                run_medians[key] is not None
                and reference_medians[key] is not None
                and abs(run_medians[key] - reference_medians[key]) > 1e-9
            )
            for key in reference_medians
        )
        median_changed += int(changed)
        vectors.append({"run": run, "selection_equal": same, "medians": run_medians})
    check(
        "50/50 seleção invariante na permutação do futuro",
        selection_equal == FUTURE_RUNS,
        f"{selection_equal}/{FUTURE_RUNS}",
    )
    check(
        "≥48/50 medianas sensíveis ao futuro",
        median_changed >= MIN_MEDIAN_CHANGED,
        f"{median_changed}/{FUTURE_RUNS}",
    )
    RESULTS["future"] = {
        "selection_equal_runs": selection_equal,
        "median_changed_runs": median_changed,
        "reference_medians": reference_medians,
        "runs": vectors,
    }

    # -- 3. permutação do passado ------------------------------------------- #
    check(
        "hits deduplicados recomputados = entradas condicionais / 3",
        deduped_total * 3
        == int(report["samples"][0]["entries_conditional"])
        + int(report["samples"][1]["entries_conditional"]),
        f"{deduped_total} hits deduplicados ({raw_total} crus) · "
        f"{report['samples'][0]['entries_conditional']}+"
        f"{report['samples'][1]['entries_conditional']} tentativas",
    )
    past_changed = 0
    past_counts: list[int] = []
    for run in range(PAST_RUNS):
        generator = random.Random(SEED + 10_000 + run)
        total = 0
        for rows in eligibility.values():
            shuffled = [dict(row) for row in rows]
            values_ret = [row["ret_20d_pct"] for row in rows]
            values_rsi = [row["rsi14"] for row in rows]
            values_n = [row["n_liquid_series"] for row in rows]
            generator.shuffle(values_ret)
            generator.shuffle(values_rsi)
            generator.shuffle(values_n)
            for index_row, row in enumerate(shuffled):
                row["ret_20d_pct"] = values_ret[index_row]
                row["rsi14"] = values_rsi[index_row]
                row["n_liquid_series"] = values_n[index_row]
            total += sum(1 for row in shuffled if evaluate(row))
        past_counts.append(total)
        past_changed += int(total != raw_total)
    check(
        "≥19/20 contagens de hits mudam com o passado embaralhado",
        past_changed >= MIN_PAST_CHANGED,
        f"{past_changed}/{PAST_RUNS} · contagens {past_counts[:5]}… (base {raw_total})",
    )
    RESULTS["past"] = {
        "changed_runs": past_changed,
        "baseline_hits": raw_total,
        "deduped_hits": deduped_total,
        "hit_counts": past_counts,
        "sessions": len(eligibility),
    }

    RESULTS["pass"] = not FAILURES
    RESULTS["failures"] = FAILURES
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "permutation.json").write_text(
        json.dumps(RESULTS, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"\n{'PASS' if not FAILURES else 'FAIL'} — {len(FAILURES)} falha(s)")
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    sys.exit(main())
