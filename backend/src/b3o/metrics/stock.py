"""Cálculo de `metrics_stock` (F15.10, contrato §4.12, ADR-077).

Por papel, **uma vez** por execução: carrega as barras desde a 1ª sessão do lake,
monta a série final ajustada (§4.1.5), calcula os vetores de §4.2–§4.4 e lê a
posição de cada sessão pedida. Os campos `_brl` são divididos por `K_d` (§4.1.6)
— o atalho provado em `scripts/f15_slow_path.py`; os invariantes a escala
(retornos, `_pct`, RSI, ADX, %B, beta, skew, drawdown) não mudam. §4.6.1, §4.7 e
§4.8 são calculados por sessão.

**Exceção ao atalho** (§4.1.6): provento com `published_on > ex_date` (aprovado
depois da data ex, dado torto) faz o `K_d` incluir na sessão `d` um evento que em
`d` ainda não era público. As sessões `d` com `ex_date <= d < published_on` são
recalculadas pelo caminho lento — `adjust_bars(as_of=d)` de novo, vetores de novo,
leitura na posição de `d` e **nenhuma** divisão por `K_d` —, e a linha leva a flag
`adjust_late_publication`. Fora dessas sessões o atalho vale.

Versão própria: `STOCK_VERSION` (não mexe em `model_version`). Mudou fórmula da
F15 → sobe a versão → `b3o stock-metrics --backfill`.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from b3o.config import Config
from b3o.derive.adjust import CashEvent, ScaleEvent, adjust_bars
from b3o.derive.corporate_events import scale_factors
from b3o.derive.distribution import distribution_vectors
from b3o.derive.dividends import dividend_ttm
from b3o.derive.options_activity import options_activity
from b3o.derive.technical import technical_vectors
from b3o.ingest.corporate_actions import CASH_KINDS, read_corporate_actions
from b3o.query.service import QueryService, load_prepare_state
from b3o.store.stock import (
    STOCK_VERSION,
    read_fx,
    read_lending,
    write_metrics_stock,
)

log = logging.getLogger(__name__)

BENCHMARK = "IBOV11"
CASH_KIND_SET = frozenset(CASH_KINDS)
FLAG_INSUFFICIENT_HISTORY = "insufficient_history"
FLAG_BENCHMARK_MISSING = "benchmark_missing"
FLAG_FX_MISSING = "fx_missing"
FLAG_LENDING_UNAVAILABLE = "lending_unavailable"
FLAG_LATE_PUBLICATION = "adjust_late_publication"

#: Janela (em barras) de cada campo derivado — §4.1.8: um `unexplained_gap` dentro da
#: janela anula o campo até a barra sair dela. A janela é a **documentada** no §4.2–§4.4
#: (mínimo de barras do indicador), que é o alcance com que a barra entra no número.
_FIELD_WINDOWS: dict[str, int] = {
    "ret_5d_pct": 6,
    "ret_20d_pct": 21,
    "ret_60d_pct": 61,
    "ret_252d_pct": 253,
    "dist_sma20_pct": 20,
    "dist_sma50_pct": 50,
    "dist_sma200_pct": 200,
    "sma50_slope_pct": 55,
    "sma200_slope_pct": 205,
    "rsi14": 100,
    "macd_pct": 26,
    "macd_signal_pct": 34,
    "macd_hist_pct": 34,
    "atr14_pct": 15,
    "adx14": 28,
    "plus_di14": 28,
    "minus_di14": 28,
    "bb_pct_b": 20,
    "bb_width_pct": 20,
    "high_252_brl": 252,
    "low_252_brl": 252,
    "dist_high_252_pct": 252,
    "dist_low_252_pct": 252,
    "sessions_since_high_252": 252,
    "donchian20_high_brl": 21,
    "donchian20_low_brl": 21,
    "donchian55_high_brl": 56,
    "donchian55_low_brl": 56,
    "open_gaps_60": 61,
    "vol_rel_20": 21,
    "up_volume_share_20_pct": 21,
    "close_vs_avg_pct": 1,
    "rs_20_pp": 21,
    "rs_60_pp": 61,
    "rs_252_pp": 253,
    "skew_252": 253,
    "exkurt_252": 253,
    "freq_2sd_252_pct": 253,
    "freq_3sd_252_pct": 253,
    "max_drawdown_252_pct": 253,
    "worst_day_252_pct": 253,
    "best_day_252_pct": 253,
    "overnight_var_share_60_pct": 61,
    "rv_cc_30": 31,
    "rv_cc_ex1_30": 31,
    "beta_252": 253,
    "corr_252": 253,
    "idio_vol_252": 253,
    "beta_60": 61,
    "beta_fx_252": 253,
    "corr_fx_252": 253,
    "div_ttm_brl": 252,
    "div_yield_ttm_pct": 252,
}
"""§4.1.8: o campo cuja janela contém a barra do gap sai `null` com a mesma flag."""

MARKET_GAP_MIN_PAPERS = 5
"""Papers com `unexplained_gap` na **mesma sessão** a partir dos quais o gap é de mercado.

ADR-084: um salto de abertura sem evento que atinge muitos papéis no mesmo dia é
movimento do mercado (o choque de 2026-10-26 tem **45**). No lake inteiro (medido em
01/12/2026) há **8 sessões** com gap: além de 26/10, **7 sessões com 1 papel cada**
(52 linhas no dia do gap). Nesses dias de mercado o número é real — a flag fica, o
campo **não** é anulado.
"""

#: Colunas `_brl` que a escala divide por `K_d` (tudo o que é nível de preço).
_PRICE_LEVEL_COLUMNS = (
    "high_252_brl",
    "low_252_brl",
    "donchian20_high_brl",
    "donchian20_low_brl",
    "donchian55_high_brl",
    "donchian55_low_brl",
)


@dataclass(frozen=True, slots=True)
class StockSummary:
    """Resumo de uma execução (uma tela, P-G)."""

    dates: int
    rows: int
    tickers: int
    seconds: float
    versions: tuple[int, ...]
    flags: dict[str, int] = field(default_factory=dict)
    write: dict[str, object] | None = None

    def render(self) -> list[str]:
        lines = [
            f"metrics_stock {self.rows} linha(s) · {self.dates} sessão(ões) · "
            f"{self.tickers} papel(es) · {self.seconds:.1f}s · "
            f"stock_version {', '.join(map(str, self.versions)) or '—'}"
        ]
        if self.flags:
            top = ", ".join(f"{name}={count}" for name, count in sorted(self.flags.items()))
            lines.append(f"flags      {top}")
        return lines


def run_stock_metrics(
    config: Config,
    *,
    dates: list[date] | tuple[date, ...],
    backfill: bool,
) -> StockSummary:
    """Calcula e grava `metrics_stock` das sessões pedidas (§4.12)."""
    if not dates:
        raise ValueError("run_stock_metrics sem sessão")
    started = time.perf_counter()
    service = QueryService(config.data_dir)
    lake = service.lake_calendar()
    if not lake:
        raise ValueError("lake sem calendário")
    wanted = sorted({day for day in dates})
    as_of = wanted[-1]
    first = lake[0]

    state = load_prepare_state(config.data_dir)
    universe = [ticker for ticker in state.universe if ticker != BENCHMARK]
    if BENCHMARK not in universe:
        universe.append(BENCHMARK)
    universe = sorted(set(universe))

    bars_by_ticker = service.stock_bars_many(universe, first, as_of)
    bench = {
        bar.refdate: bar.close / 100.0
        for bar in bars_by_ticker.get(BENCHMARK, [])
        if bar.close > 0
    }
    fx = _fx_by_date(config.data_dir)
    lending = _lending_by_ticker(config.data_dir)
    declared = _declared_events(config.data_dir)
    b2_scale = scale_factors(service.strike_events())
    b2_cash = _b2_cash_events(service)

    options_volume = _options_activity_by_session(
        service, _session_window(lake, wanted, 20), universe=universe
    )
    lake_index = {day: index for index, day in enumerate(lake)}

    # Primeira passada (só contagem): datas com `unexplained_gap` por sessão. "Gap
    # de mercado" é propriedade da **sessão** (quantos papéis saltaram no mesmo dia),
    # não do papel, então precisa vir antes das linhas. A série ajustada é
    # **descartada** aqui: guardar `AdjustedBars` dos 271 papéis estourava a memória
    # do container (exit 137 medido em 01/12/2026) — a segunda passada a refaz.
    gap_counts: dict[date, int] = {}
    for ticker in universe:
        bars = bars_by_ticker.get(ticker) or []
        if not bars:
            continue
        scale_events, cash_events = _events_for(
            ticker, b2_scale=b2_scale, b2_cash=b2_cash, declared=declared
        )
        adj = adjust_bars(bars, scale_events, cash_events, as_of=as_of)
        for day in adj.dates:
            if "unexplained_gap" in adj.flags_by_date.get(day, ()):
                gap_counts[day] = gap_counts.get(day, 0) + 1
    market_gaps = {
        day for day, count in gap_counts.items() if count >= MARKET_GAP_MIN_PAPERS
    }
    log.info("unexplained_gap: %d sessões, %d de mercado", len(gap_counts), len(market_gaps))

    rows: list[dict[str, object]] = []
    flag_counts: dict[str, int] = {}
    tickers_done = 0
    for ticker in universe:
        bars = bars_by_ticker.get(ticker) or []
        if not bars:
            continue
        tickers_done += 1
        scale_events, cash_events = _events_for(
            ticker, b2_scale=b2_scale, b2_cash=b2_cash, declared=declared
        )
        adj = adjust_bars(bars, scale_events, cash_events, as_of=as_of)
        gap_days = [
            day for day in adj.dates if "unexplained_gap" in adj.flags_by_date.get(day, ())
        ]
        tech = technical_vectors(adj)
        dist = distribution_vectors(adj, bench_closes_by_date=bench, fx_by_date=fx)
        raw_close = {bar.refdate: bar.close / 100.0 for bar in bars}
        raw_qty = {bar.refdate: float(bar.qty) for bar in bars}
        position = {day: index for index, day in enumerate(adj.dates)}
        lend_rows = lending.get(ticker, [])
        slow_days = _late_publication_days(wanted, cash_events)
        slow_cache: dict[date, tuple[Any, dict[str, Any], int]] = {}
        # §4.1.8: só o gap idiossincrático anula campo; o de mercado fica com a flag.
        gap_indices = [
            position[day]
            for day in gap_days
            if day in position and day not in market_gaps
        ]

        for day in wanted:
            index = position.get(day)
            if index is None:
                continue
            if day in slow_days:
                if day not in slow_cache:
                    slow_cache[day] = _slow_vectors(
                        bars, scale_events, cash_events, day, bench=bench, fx=fx
                    )
                row_adj, row_tech, row_index = slow_cache[day]
                row_dist: dict[str, Any] = {}
            else:
                row_adj, row_tech, row_index, row_dist = adj, tech, index, dist
            row, flags = _row_for(
                ticker=ticker,
                day=day,
                index=row_index,
                adj=row_adj,
                tech=row_tech,
                dist=row_dist,
                raw_close=raw_close,
                raw_qty=raw_qty,
                bench=bench,
                fx=fx,
                lake_index=lake_index,
                lake=lake,
                options_entry=options_volume.get(day) or {},
                lend_rows=lend_rows,
                declared=declared,
                scale_events=scale_events,
                cash_events=cash_events,
                slow_path=day in slow_days,
                gap_indices=gap_indices,
            )
            rows.append(row)
            for name in flags:
                flag_counts[name] = flag_counts.get(name, 0) + 1
        # A barra bruta do papel já não é mais necessária: soltá-la mantém o pico
        # de memória baixo (o backfill inteiro roda em ~5 GiB de VM, ADR-084).
        bars_by_ticker.pop(ticker, None)

    seconds = time.perf_counter() - started
    write = write_metrics_stock(
        rows,
        config.data_dir,
        refdates_replaced=None if backfill else wanted,
    )
    log.info(
        "metrics_stock: %d linhas, %d papéis, %d sessões, %.1fs",
        len(rows),
        tickers_done,
        len(wanted),
        seconds,
    )
    return StockSummary(
        dates=len(wanted),
        rows=len(rows),
        tickers=tickers_done,
        seconds=seconds,
        versions=(STOCK_VERSION,),
        flags=flag_counts,
        write=write,
    )


def _late_publication_days(days: list[date], cash_events: list[CashEvent]) -> set[date]:
    """Sessões que o atalho `K_d` não alcança (§4.1.6): `ex_date <= d < published_on`.

    Provento publicado **depois** da data ex entra no `K_d` da série final mas não
    era público em `d`; entre a data ex e a publicação, a série como se via em `d`
    não tem esse fator, então essas sessões são recalculadas pelo caminho lento.
    """
    result: set[date] = set()
    for event in cash_events:
        if event.published_on > event.ex_date:
            result.update(day for day in days if event.ex_date <= day < event.published_on)
    return result


def _slow_vectors(
    bars: list,
    scale_events: list[ScaleEvent],
    cash_events: list[CashEvent],
    day: date,
    *,
    bench: dict[date, float],
    fx: dict[date, float],
) -> tuple[Any, dict[str, Any], int]:
    """Caminho lento da §4.1.6: série como se via em `day`, vetores e posição de `day`.

    `adjust_bars` não trunca as barras em `as_of` (ele só filtra eventos), então a
    leitura é na posição de `day` — a última barra não serve. O `K_d` dessa série é
    1 por construção (nenhum evento posterior é visível em `day`), logo não há
    divisão de `_brl` a fazer.
    """
    adj = adjust_bars(bars, scale_events, cash_events, as_of=day)
    vectors = technical_vectors(adj)
    vectors.update(distribution_vectors(adj, bench_closes_by_date=bench, fx_by_date=fx))
    return adj, vectors, adj.dates.index(day)


def _row_for(
    *,
    ticker: str,
    day: date,
    index: int,
    adj,
    tech: dict[str, Any],
    dist: dict[str, Any],
    raw_close: dict[date, float],
    raw_qty: dict[date, float],
    bench: dict[date, float],
    fx: dict[date, float],
    lake_index: dict[date, int],
    lake: list[date],
    options_entry: Mapping[str, object],
    lend_rows: list[dict[str, object]],
    declared: list,
    scale_events: list[ScaleEvent],
    cash_events: list[CashEvent],
    slow_path: bool = False,
    gap_indices: Sequence[int] = (),
) -> tuple[dict[str, object], list[str]]:
    k = adj.k_by_date.get(day, 1.0) or 1.0
    flags: list[str] = list(adj.flags_by_date.get(day, []))
    if slow_path:
        flags.append(FLAG_LATE_PUBLICATION)
    close_brl = raw_close.get(day)
    close_adj = adj.close[index] / k if k else None

    def value(name: str) -> float | None:
        raw = tech.get(name, dist.get(name))
        if raw is None:
            return None
        number = float(raw[index])
        return None if number != number or abs(number) == float("inf") else number

    row: dict[str, object] = {
        "refdate": day,
        "ticker": ticker,
        "close_brl": close_brl,
        "close_adj_brl": close_adj,
        "ret_5d_pct": value("ret_5d_pct"),
        "ret_20d_pct": value("ret_20d_pct"),
        "ret_60d_pct": value("ret_60d_pct"),
        "ret_252d_pct": value("ret_252d_pct"),
        "dist_sma20_pct": value("dist_sma20_pct"),
        "dist_sma50_pct": value("dist_sma50_pct"),
        "dist_sma200_pct": value("dist_sma200_pct"),
        "sma50_slope_pct": value("sma50_slope_pct"),
        "sma200_slope_pct": value("sma200_slope_pct"),
        "rsi14": value("rsi14"),
        "macd_pct": value("macd_pct"),
        "macd_signal_pct": value("macd_signal_pct"),
        "macd_hist_pct": value("macd_hist_pct"),
        "atr14_pct": value("atr14_pct"),
        "adx14": value("adx14"),
        "plus_di14": value("plus_di14"),
        "minus_di14": value("minus_di14"),
        "bb_pct_b": value("bb_pct_b"),
        "bb_width_pct": value("bb_width_pct"),
        "dist_high_252_pct": value("dist_high_252_pct"),
        "dist_low_252_pct": value("dist_low_252_pct"),
        "sessions_since_high_252": _int_or_none(value("sessions_since_high_252")),
        "open_gaps_60": _int_or_none(value("open_gaps_60")),
        "vol_rel_20": value("vol_rel_20"),
        "up_volume_share_20_pct": value("up_volume_share_20_pct"),
        "close_vs_avg_pct": value("close_vs_avg_pct"),
        "rs_20_pp": value("rs_20_pp"),
        "rs_60_pp": value("rs_60_pp"),
        "rs_252_pp": value("rs_252_pp"),
        "skew_252": value("skew_252"),
        "exkurt_252": value("exkurt_252"),
        "freq_2sd_252_pct": value("freq_2sd_252_pct"),
        "freq_3sd_252_pct": value("freq_3sd_252_pct"),
        "max_drawdown_252_pct": value("max_drawdown_252_pct"),
        "worst_day_252_pct": value("worst_day_252_pct"),
        "best_day_252_pct": value("best_day_252_pct"),
        "overnight_var_share_60_pct": value("overnight_var_share_60_pct"),
        "rv_cc_30": value("rv_cc_30"),
        "rv_cc_ex1_30": value("rv_cc_ex1_30"),
        "beta_252": value("beta_252"),
        "corr_252": value("corr_252"),
        "idio_vol_252": value("idio_vol_252"),
        "beta_60": value("beta_60"),
        "beta_fx_252": value("beta_fx_252"),
        "corr_fx_252": value("corr_fx_252"),
        "n_bars": index + 1,
        "adjust_source": adj.adjust_source,
        "stock_version": STOCK_VERSION,
    }
    for name in _PRICE_LEVEL_COLUMNS:
        raw = tech.get(name)
        row[name] = None if raw is None else _nan_to_none(float(raw[index]) / k)

    # §4.6.1 — TTM na escala de `d` (o `dividend_ttm` cuida de (e, d]).
    ttm = dividend_ttm(
        adj,
        scale_events,
        cash_events,
        as_of=day,
        close_brl=close_brl,
    )
    row["div_ttm_brl"] = ttm.div_ttm_brl
    row["div_yield_ttm_pct"] = ttm.div_yield_ttm_pct
    flags.extend(ttm.flags)

    # §4.7 — atividade em opções (só papéis do mercado à vista; IBOV11 fora).
    if ticker == BENCHMARK:
        row["opt_volume_brl"] = None
        row["call_volume_brl"] = None
        row["put_volume_brl"] = None
        row["put_call_volume_ratio"] = None
        row["opt_volume_rel_20"] = None
    else:
        activities = options_entry.get("activities") or {}
        activity = activities.get(ticker) if isinstance(activities, dict) else None
        if activity is None:
            # Sessão fora da janela lida: não houve linha de opção para o papel.
            activity = options_activity([], [0.0] * 20, underlying=ticker, refdate=day)
        window_complete = bool(options_entry.get("complete"))
        row["opt_volume_brl"] = activity.opt_volume_brl
        row["call_volume_brl"] = activity.call_volume_brl
        row["put_volume_brl"] = activity.put_volume_brl
        row["put_call_volume_ratio"] = activity.put_call_volume_ratio
        row["opt_volume_rel_20"] = activity.opt_volume_rel_20 if window_complete else None
        flags.extend(activity.flags)
        if not window_complete and FLAG_INSUFFICIENT_HISTORY not in flags:
            flags.append(FLAG_INSUFFICIENT_HISTORY)

    # §4.8 — aluguel (fonte D-21; ausência é `null`, nunca zero).
    lent = _lending_on(lend_rows, day)
    if lent is None:
        row["lent_qty"] = None
        row["lent_days_to_cover"] = None
        row["lent_chg_5d_pct"] = None
        row["lent_chg_20d_pct"] = None
        row["lend_rate_pct"] = None
        if lend_rows:
            flags.append(FLAG_LENDING_UNAVAILABLE)
    else:
        qty = lent.get("lent_qty")
        row["lent_qty"] = qty
        row["lend_rate_pct"] = lent.get("lend_rate_pct")
        row["lent_days_to_cover"] = _days_to_cover(qty, raw_qty, lake, lake_index.get(day))
        row["lent_chg_5d_pct"] = _lending_change(lend_rows, day, 5)
        row["lent_chg_20d_pct"] = _lending_change(lend_rows, day, 20)

    if not bench or day not in bench:
        flags.append(FLAG_BENCHMARK_MISSING)
    if not fx:
        flags.append(FLAG_FX_MISSING)
    if any(row[key] is None for key in ("ret_20d_pct", "rsi14", "atr14_pct", "vol_rel_20")):
        flags.append(FLAG_INSUFFICIENT_HISTORY)
    # §4.2/§5: as três flags de janela saem ANTES do anulamento por gap — o motivo
    # do `null` é do indicador (janela curta, aquecimento, desvio-padrão zero), não
    # do gap; avaliar depois dava `flat_window` falso em 128 de 157 linhas medidas
    # (re-revisão, R1). `window_short` não depende de campo; `warmup_short` olha o
    # RSI publicado e `flat_window` o %B que o indicador produziu.
    n_bars = index + 1
    if n_bars < 252:
        flags.append("window_short")
    if 15 <= n_bars < 100 and row.get("rsi14") is not None:
        flags.append("warmup_short")
    if n_bars >= 20 and row.get("bb_pct_b") is None:
        flags.append("flat_window")

    # §4.1.8: a barra do gap dentro da janela anula o campo, com a mesma flag.
    if gap_indices:
        contaminated = False
        for name, window in _FIELD_WINDOWS.items():
            if row.get(name) is None:
                continue
            if any(0 <= index - gap < window for gap in gap_indices):
                row[name] = None
                contaminated = True
        if contaminated:
            flags.append("unexplained_gap")

    row["flags"] = _unique(flags)
    return row, row["flags"]


def _fx_by_date(data_dir: Path) -> dict[date, float]:
    return {
        row["refdate"]: float(row["value"])
        for row in read_fx(data_dir)
        if row.get("series") == "ptax_sell" and row.get("value") is not None
    }


def _lending_by_ticker(data_dir: Path) -> dict[str, list[dict[str, object]]]:
    result: dict[str, list[dict[str, object]]] = {}
    for row in read_lending(data_dir):
        result.setdefault(str(row["ticker"]), []).append(row)
    for rows in result.values():
        rows.sort(key=lambda r: r["refdate"])  # type: ignore[arg-type]
    return result


def _declared_events(data_dir: Path) -> list:
    """Eventos declarados com papel e data ex — **sem** filtrar por `kind`.

    O §4.1 usa `corporate_actions` como fonte de **escala** (`split`/`bonus`/
    `reverse_split` com `price_factor`, quando o B2 não tem evento) e de
    **provento** (dinheiro); filtrar `kind in CASH_KINDS` aqui matava a fonte de
    escala e deixava o ramo de `price_factor` do `_events_for` como código morto
    (achado da revisão de 01/12/2026). O filtro de dinheiro fica no `_events_for`,
    onde o `CashEvent` é montado.
    """
    return [
        row
        for row in read_corporate_actions(data_dir)
        if row.ticker and row.ex_date is not None
    ]


def _b2_cash_events(service: QueryService) -> dict[str, list[CashEvent]]:
    result: dict[str, list[CashEvent]] = {}
    for event in service.strike_events():
        if event.kind != "dividend" or not event.delta_strike:
            continue
        result.setdefault(event.underlying, []).append(
            CashEvent(
                ex_date=event.date,
                amount_brl=event.delta_strike / 100.0,
                published_on=event.date,
                source="strike_events",
            )
        )
    return result


def _events_for(
    ticker: str,
    *,
    b2_scale: dict[str, dict[date, float]],
    b2_cash: dict[str, list[CashEvent]],
    declared: list,
) -> tuple[list[ScaleEvent], list[CashEvent]]:
    scale: list[ScaleEvent] = [
        ScaleEvent(day, factor, "strike_events") for day, factor in b2_scale.get(ticker, {}).items()
    ]
    scale_days = {event.date for event in scale}
    cash: list[CashEvent] = list(b2_cash.get(ticker, []))

    for action in declared:
        if action.ticker != ticker:
            continue
        if action.price_factor is not None and action.ex_date not in scale_days:
            scale.append(ScaleEvent(action.ex_date, action.price_factor, "declared"))
        if action.kind in CASH_KIND_SET and action.amount_brl is not None:
            published = action.approved_on or action.last_date_prior or action.ex_date
            # A soma declarada vence a do B2 na mesma data; as duas vão para o
            # adjust_bars, que soma por origem e marca `dividend_source_mismatch`.
            cash.append(CashEvent(action.ex_date, action.amount_brl, published, "declared"))
    return scale, cash


def _session_window(lake: list[date], dates: list[date], back: int) -> list[date]:
    """Sessões de `dates` mais até `back` sessões anteriores (para médias)."""
    if not dates:
        return []
    start = max(0, lake.index(dates[0]) - back) if dates[0] in lake else 0
    end = lake.index(dates[-1]) + 1 if dates[-1] in lake else len(lake)
    return lake[start:end]


def _options_activity_by_session(
    service: QueryService, sessions: list[date], *, universe: Sequence[str]
) -> dict[date, dict[str, object]]:
    """Atividade de §4.7 por `(sessão, papel)`, calculada assim que a sessão é lida.

    Guardar as linhas de opção de cada sessão para usá-las depois (12.202 linhas
    por dia × 748 sessões no backfill) estourava a memória do container — exit 137
    medido em 01/12/2026. Aqui a linha de uma sessão entra, vira `OptionsActivity`
    (mesma função da §4.7) e é **descartada**; só o resultado pequeno fica. Os
    totais das 20 sessões anteriores saem da ordem do lake, com a mesma convenção
    de sessão sem negócio = 0 e de sessão indisponível = janela incompleta.
    """
    result: dict[date, dict[str, object]] = {}
    volume_by_session: list[dict[str, float]] = []
    unavailable_by_session: list[bool] = []
    wanted = {ticker for ticker in universe}
    for day in sessions:
        try:
            options = service.options_on(day)
        except Exception as exc:  # noqa: BLE001 - sessão antiga sem leg não derruba o lote
            log.warning("options_on(%s) indisponível: %s", day, exc)
            # Sessão **indisponível** não é sessão sem negócio: sem a marca, a
            # média de 20 contaria 0 e `opt_volume_rel_20` sairia inflado (zero
            # silencioso, §1.3/§4.7).
            volume_by_session.append({})
            unavailable_by_session.append(True)
            result[day] = {"activities": {}, "complete": False}
            continue
        by_ticker: dict[str, list[dict[str, object]]] = {}
        for option in options:
            underlying = option.underlying
            if underlying == BENCHMARK or underlying not in wanted:
                continue
            by_ticker.setdefault(underlying, []).append(
                {
                    "ticker": option.ticker,
                    "side": option.side,
                    "volume": option.volume,
                    "refdate": day,
                    "underlying": underlying,
                }
            )
        # Dedup por (ticker) ficando o maior volume, como a §4.7 manda.
        volume: dict[str, float] = {}
        for underlying, items in by_ticker.items():
            best: dict[str, int] = {}
            for item in items:
                ticker = str(item["ticker"])
                best[ticker] = max(best.get(ticker, 0), int(item["volume"]))
            volume[underlying] = sum(best.values()) / 100.0
        window = volume_by_session[-20:]
        padding = 20 - len(window)
        complete = not any(unavailable_by_session[-20:])
        activities: dict[str, object] = {}
        for ticker in universe:
            totals = [0.0] * padding + [
                float(entry.get(ticker, 0.0)) for entry in window
            ]
            activities[ticker] = options_activity(
                by_ticker.get(ticker, []), totals, underlying=ticker, refdate=day
            )
        result[day] = {"activities": activities, "complete": complete}
        volume_by_session.append(volume)
        unavailable_by_session.append(False)
    return result



def _lending_on(rows: list[dict[str, object]], day: date) -> dict[str, object] | None:
    for row in rows:
        if row["refdate"] == day:
            return row
    return None


def _lending_change(rows: list[dict[str, object]], day: date, lag: int) -> float | None:
    index = next((i for i, row in enumerate(rows) if row["refdate"] == day), None)
    if index is None or index - lag < 0:
        return None
    current = rows[index].get("lent_qty")
    previous = rows[index - lag].get("lent_qty")
    if current is None or previous in (None, 0):
        return None
    return 100.0 * (float(current) / float(previous) - 1.0)


def _days_to_cover(
    lent_qty: object,
    qty: dict[date, float],
    lake: list[date],
    index: int | None,
) -> float | None:
    if lent_qty is None or index is None or index < 0:
        return None
    window = lake[max(0, index - 19) : index + 1]
    if len(window) < 20:
        return None
    total = sum(qty.get(day, 0.0) for day in window)
    average = total / 20.0
    if average <= 0:
        return None
    return float(lent_qty) / average


def _nan_to_none(number: float | None) -> float | None:
    if number is None:
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _int_or_none(number: float | None) -> int | None:
    value = _nan_to_none(number)
    return None if value is None else int(round(value))


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


__all__ = ["STOCK_VERSION", "StockSummary", "run_stock_metrics"]
