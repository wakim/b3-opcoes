"""F15.10.3 — prova do atalho `K_d` contra o caminho lento (§4.1.6, §4.12).

Roda no `test`:

    podman compose run --rm test python scripts/f15_slow_path.py            # 2 sessões/papel
    podman compose run --rm test python scripts/f15_slow_path.py --all      # todas
    podman compose run --rm test python scripts/f15_slow_path.py --sessions 4

Para PETR4, VALE3 e ITUB4 (provento) e SBSP3 (escala), escolhe sessões **antigas**
imediatamente anteriores a um evento de ajuste (252 barras de história, logo
todas as colunas definidas), recalcula a linha inteira **pelo caminho lento** —
`adjust_bars(as_of=d)` de novo, `technical_vectors`/`distribution_vectors` de novo,
leitura na posição de `d` e **nenhuma** divisão por `K_d` —, e compara coluna a
coluna com o que está gravado em `metrics_stock` (que usa o atalho). Critério:
`|diff| <= 1e-9` em todas as colunas numéricas; `close_adj_brl` também tem de ser
igual ao `close_brl` da sessão (a coluna existe para provar o ajuste).

O caminho lento aqui é escrito no script, sem `metrics.stock._slow_vectors`: a
prova compara a leitura gravada com a definição do contrato, não com o próprio
atalho. `--all` cobre todas as sessões candidatas e é a medição forte.

Ficam **fora** da comparação as colunas que não passam pelo atalho: `§4.7`
(atividade em opções, lida do raw por sessão) e `§4.8` (aluguel, do BDI) — os dois
caminhos leem exatamente a mesma linha dessas fontes.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from b3o.derive.adjust import adjust_bars
from b3o.derive.corporate_events import scale_factors
from b3o.derive.distribution import distribution_vectors
from b3o.derive.dividends import dividend_ttm
from b3o.derive.technical import technical_vectors
from b3o.metrics.stock import (
    _FIELD_WINDOWS,
    BENCHMARK,
    MARKET_GAP_MIN_PAPERS,
    _b2_cash_events,
    _declared_events,
    _events_for,
    _fx_by_date,
)
from b3o.query.service import QueryService, load_prepare_state
from b3o.store.stock import STOCK_COLUMNS, read_metrics_stock

DATA = Path("/data")
TICKERS = ("PETR4", "VALE3", "ITUB4", "SBSP3")
TOLERANCE = 1e-9
INT_COLUMNS = frozenset({"sessions_since_high_252", "open_gaps_60", "n_bars", "lent_qty"})
TEXT_COLUMNS = frozenset({"refdate", "ticker", "adjust_source", "flags", "stock_version"})
SKIP_COLUMNS = frozenset(
    {
        # §4.7 (raw das opções) e §4.8 (BDI): vêm por sessão de outra tabela e não
        # passam pelo atalho — os dois caminhos leem exatamente a mesma linha.
        "opt_volume_brl",
        "call_volume_brl",
        "put_volume_brl",
        "put_call_volume_ratio",
        "opt_volume_rel_20",
        "lent_qty",
        "lent_days_to_cover",
        "lent_chg_5d_pct",
        "lent_chg_20d_pct",
        "lend_rate_pct",
    }
)
SKIPPED = TEXT_COLUMNS | SKIP_COLUMNS
MIN_INDEX = 252


def _candidate_sessions(adj, event_days: list[date]) -> list[date]:
    """Última barra antes de cada evento de ajuste, com `MIN_INDEX` barras atrás."""
    dates = adj.dates
    result: dict[date, None] = {}
    for event_day in event_days:
        previous = [day for day in dates if day < event_day]
        if not previous:
            continue
        day = previous[-1]
        if dates.index(day) >= MIN_INDEX:
            result.setdefault(day, None)
    return sorted(result)


def _slow_row(
    ticker: str,
    day: date,
    bars: list,
    scale: list,
    cash: list,
    *,
    bench: dict[date, float],
    fx: dict[date, float],
    market_gaps: frozenset[date],
) -> dict[str, object]:
    """Linha da sessão `day` pelo caminho lento (§4.1.6), sem atalho de `K_d`."""
    adj = adjust_bars(bars, scale, cash, as_of=day)
    vectors = technical_vectors(adj)
    vectors.update(distribution_vectors(adj, bench_closes_by_date=bench, fx_by_date=fx))
    index = adj.dates.index(day)
    ttm = dividend_ttm(adj, scale, cash, as_of=day, close_brl=float(bars[index].close) / 100.0)
    row: dict[str, object] = {
        "close_brl": float(bars[index].close) / 100.0,
        "close_adj_brl": adj.close[index],
        "div_ttm_brl": ttm.div_ttm_brl,
        "div_yield_ttm_pct": ttm.div_yield_ttm_pct,
        "n_bars": index + 1,
    }
    for column in STOCK_COLUMNS:
        if column in SKIPPED or column in row:
            continue
        value = vectors.get(column)
        number = None if value is None else float(value[index])
        if number is not None and (number != number or number in (float("inf"), float("-inf"))):
            number = None
        row[column] = number
    # §4.1.8: o mesmo anulamento do pipeline (gap idiossincrático dentro da janela).
    gap_indices = [
        position
        for position, gap_day in enumerate(adj.dates)
        if gap_day not in market_gaps and "unexplained_gap" in adj.flags_by_date.get(gap_day, ())
    ]
    for column, window in _FIELD_WINDOWS.items():
        if row.get(column) is None:
            continue
        if any(0 <= index - gap < window for gap in gap_indices):
            row[column] = None
    return row


def _compare(recorded: dict[str, object], slow: dict[str, object]) -> list[dict[str, object]]:
    """Diff por coluna numérica; `None` de um lado e número do outro é falha explícita."""
    results: list[dict[str, object]] = []
    for column in STOCK_COLUMNS:
        if column in SKIPPED:
            continue
        mine = recorded.get(column)
        theirs = slow.get(column)
        mine_none = mine is None or (isinstance(mine, float) and mine != mine)
        theirs_none = theirs is None
        if mine_none or theirs_none:
            diff = 0.0 if (mine_none and theirs_none) else float("inf")
        else:
            diff = abs(float(mine) - float(theirs))
        results.append(
            {
                "campo": column,
                "gravado": None if mine_none else float(mine),
                "lento": None if theirs_none else float(theirs),
                "diff": diff,
                "inteiro": column in INT_COLUMNS,
            }
        )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sessions", type=int, default=2, help="sessões por papel (padrão 2)")
    parser.add_argument("--all", action="store_true", help="todas as sessões candidatas")
    parser.add_argument("--tickers", default=",".join(TICKERS))
    args = parser.parse_args()
    tickers = tuple(name.strip().upper() for name in args.tickers.split(",") if name.strip())

    service = QueryService(DATA)
    lake = service.lake_calendar()
    end, first = lake[-1], lake[0]
    state = load_prepare_state(DATA)
    universe = [name for name in state.universe if name != BENCHMARK]
    universe.append(BENCHMARK)
    bars_all = service.stock_bars_many(sorted(set(universe)), first, end)
    if BENCHMARK not in bars_all:
        raise SystemExit("IBOV11 sem barra no lake: a prova precisa do benchmark")
    bench = {bar.refdate: bar.close / 100.0 for bar in bars_all[BENCHMARK] if bar.close > 0}
    fx = _fx_by_date(DATA)
    b2_scale = scale_factors(service.strike_events())
    b2_cash = _b2_cash_events(service)
    declared = _declared_events(DATA)
    recorded = {(row["ticker"], row["refdate"]): row for row in read_metrics_stock(DATA)}
    # "Gap de mercado" é propriedade da **sessão do gap**, como no pipeline: conta
    # os papéis cuja série tem a flag **no próprio dia**, não as linhas gravadas com
    # a flag (o pipeline marca `unexplained_gap` também nas linhas contaminadas, e
    # contar essas superestimava "papéis com gap" — re-revisão, R5).
    gap_days_by_paper: dict[str, set[date]] = {}
    for ticker in sorted(set(universe)):
        bars = bars_all.get(ticker) or []
        if not bars:
            continue
        scale, cash = _events_for(ticker, b2_scale=b2_scale, b2_cash=b2_cash, declared=declared)
        adj = adjust_bars(bars, scale, cash, as_of=end)
        gap_days_by_paper[ticker] = {
            day for day in adj.dates if "unexplained_gap" in adj.flags_by_date.get(day, ())
        }
    gap_counts: dict[date, int] = {}
    for days in gap_days_by_paper.values():
        for day in days:
            gap_counts[day] = gap_counts.get(day, 0) + 1
    market_gaps = frozenset(
        day for day, count in gap_counts.items() if count >= MARKET_GAP_MIN_PAPERS
    )

    worst = 0.0
    worst_adj = 0.0
    rows: list[dict[str, object]] = []
    for ticker in tickers:
        bars = bars_all.get(ticker) or []
        if not bars:
            raise SystemExit(f"{ticker} sem barra no lake")
        scale, cash = _events_for(ticker, b2_scale=b2_scale, b2_cash=b2_cash, declared=declared)
        final = adjust_bars(bars, scale, cash, as_of=end)
        event_days = sorted(
            {event.date for event in scale}
            | {event.ex_date for event in cash if event.ex_date <= end}
        )
        candidates = _candidate_sessions(final, event_days)
        if not candidates:
            raise SystemExit(f"{ticker} sem sessão candidata com história mínima")
        chosen = candidates if args.all else candidates[: args.sessions]
        for day in chosen:
            stored = recorded.get((ticker, day))
            if stored is None:
                raise SystemExit(f"{ticker} {day}: linha ausente em metrics_stock")
            slow = _slow_row(
                ticker,
                day,
                bars,
                scale,
                cash,
                bench=bench,
                fx=fx,
                market_gaps=market_gaps,
            )
            comparisons = _compare(stored, slow)
            column_worst = max(comparisons, key=lambda item: item["diff"])
            worst = max(worst, float(column_worst["diff"]))
            close_gap = abs(float(slow["close_brl"]) - float(stored["close_brl"]))
            # Contrato §3.1: `close_adj_brl` existe para provar o ajuste — em `d`
            # nenhum evento posterior é visível, então tem de ser **igual** a
            # `close_brl`. Comparar o `close_adj_brl` gravado com o `close_brl`
            # gravado é a auditoria que faltava (a antiga comparava outra coisa).
            adj_gap = abs(float(stored["close_adj_brl"]) - float(stored["close_brl"]))
            slow_adj_gap = abs(float(slow["close_adj_brl"]) - float(slow["close_brl"]))
            worst_adj = max(worst_adj, adj_gap, slow_adj_gap)
            rows.append(
                {
                    "papel": ticker,
                    "sessao": day.isoformat(),
                    "k_d": final.k_by_date.get(day),
                    "pior_campo": column_worst["campo"],
                    "pior_diff": column_worst["diff"],
                    "close_brl_diff": close_gap,
                    "close_adj_vs_close_brl": adj_gap,
                }
            )
            print(
                f"{ticker:<6} {day} k={final.k_by_date.get(day):.9f} "
                f"pior={column_worst['campo']} {float(column_worst['diff']):.3e}"
            )
            if column_worst["diff"] > TOLERANCE:
                for item in sorted(comparisons, key=lambda entry: entry["diff"], reverse=True)[:5]:
                    print(
                        f"    {item['campo']:<24} gravado={item['gravado']!r:<24} "
                        f"lento={item['lento']!r:<24} diff={item['diff']:.3e}"
                    )

    payload = {
        "sessao_final": end.isoformat(),
        "papeis": list(tickers),
        "sessoes_por_papel": "todas" if args.all else args.sessions,
        "casos": len(rows),
        "pior_diff": worst,
        "pior_close_adj_vs_close_brl": worst_adj,
        "tolerancia": TOLERANCE,
        "ok": worst <= TOLERANCE and worst_adj <= TOLERANCE,
        "detalhe": rows,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
