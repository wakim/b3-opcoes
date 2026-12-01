"""Série de preço ajustada por escala e provento, sem olhar o futuro (F15.4).

Contrato §4.1 (ADR-078). Módulo **puro**: entra lista de barras brutas e listas
de eventos, sai `AdjustedBars`; sem DuckDB, sem arquivo, sem relógio. A ordem do
algoritmo é a do contrato e não pode ser trocada:

1. barras brutas (centavos na entrada, R$ na saída);
2. `f_e = 1 − D_e / C_raw_prev(e)` com o fechamento **bruto** da última barra
   anterior à data ex, tudo calculado **antes** de aplicar qualquer fator (e com
   o fator de escala do mesmo dia, se houver);
3. provento acima de 30% do preço não é ajustado (`dividend_suspicious`);
4. visibilidade na sessão `as_of`: `ex_date <= as_of` **e** `published_on <= as_of`;
5. série final multiplica cada barra por `Π{eventos com data > t}` — a barra do
   dia do evento já está na escala nova (convenção do `event_factor_series`,
   §4.1 e ADR-078);
6. `K_d` é esse mesmo produto na barra `d`: a constante que converte a série
   final na série "como se via em `d`", pois `preço_adj_d(t) = preço_adj_L(t)/K_d`
   para toda barra `t <= d`;
7. `adjust_source` vem da origem dos proventos **usados**;
8. gap de abertura sem evento na data marca `unexplained_gap`;
9. `qty` é ajustado **só** por escala (sentido oposto ao preço); `volume` não muda.

`delta_strike` do B2 é magnitude (AGENTS): o chamador passa `amount_brl =
delta_strike / 100` em `CashEvent`. Provento declarado e `strike_events` na mesma
data são somados por origem; a soma declarada vence (§4.1).
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

SUSPICIOUS_RATIO = 0.30
"""§4.1.3: acima disso o provento é suspeito e não entra no ajuste."""
GAP_LIMIT = math.log(1.5)
"""§4.1.8: `|ln(O_t / C_{t−1})|` acima disto, sem evento, é gap sem explicação."""
SOURCE_DECLARED = "declared"
SOURCE_STRIKE = "strike_events"


@dataclass(frozen=True, slots=True)
class CashEvent:
    """Provento em dinheiro na escala da data ex (§4.1, R$/ação).

    `published_on` é a data em que o evento era público: `approved_on` quando
    existe, senão `last_date_prior` (declarado) ou a própria data (B2).
    """

    ex_date: date
    amount_brl: float
    published_on: date
    source: str


@dataclass(frozen=True, slots=True)
class ScaleEvent:
    """Fator multiplicador de preço na convenção do B2 (§4.1, sem unidade)."""

    date: date
    price_factor: float
    source: str


@dataclass(frozen=True, slots=True)
class AdjustedBars:
    """Série final vista em `as_of`, em R$ (volume em R$, `qty` em ações).

    `k_by_date` permite reconstruir qualquer sessão antiga sem reajustar a série:
    `preço_em_d(t) = preço_final(t) / k_by_date[d]` para `t <= d`. `cash_factors`
    e `flags_by_date` são auditoria — o primeiro guarda `f_e` por data ex, o
    segundo guarda as flags de cada data (inclusive datas sem barra).
    """

    dates: list[date]
    open: list[float]
    high: list[float]
    low: list[float]
    close: list[float]
    avg: list[float]
    qty: list[float]
    volume_brl: list[float]
    adjust_source: str
    flags_by_date: dict[date, list[str]] = field(default_factory=dict)
    cash_factors: dict[date, float] = field(default_factory=dict)
    k_by_date: dict[date, float] = field(default_factory=dict)


class RawBarLike(Protocol):
    """O que a F15 precisa de uma barra crua (centavos) — §4.1.1."""

    @property
    def refdate(self) -> date: ...

    @property
    def open(self) -> int: ...

    @property
    def high(self) -> int: ...

    @property
    def low(self) -> int: ...

    @property
    def avg(self) -> int: ...

    @property
    def close(self) -> int: ...

    @property
    def qty(self) -> int: ...

    @property
    def volume(self) -> int: ...


def adjust_bars(
    raw_bars: Sequence[RawBarLike | Mapping[str, object]],
    scale_events: Iterable[ScaleEvent],
    cash_events: Iterable[CashEvent],
    *,
    as_of: date,
) -> AdjustedBars:
    """Série ajustada como se via em `as_of` (contrato §4.1, ADR-078).

    Nenhum evento com `ex_date > as_of` ou `published_on > as_of` entra: uma
    sessão antiga não pode conter dado que ainda não era público. O atalho
    `K_d` é válido salvo provento publicado **depois** da data ex — nesse caso a
    flag `adjust_late_publication` manda o pipeline usar o caminho lento.
    """
    bars = sorted(raw_bars, key=lambda bar: _field(bar, "refdate"))
    dates = [_field(bar, "refdate") for bar in bars]
    flags: dict[date, list[str]] = defaultdict(list)

    # (2) Somar proventos por origem e data, escolher a declarada, calcular todos
    # os f_e com o fechamento BRUTO da última barra anterior à data ex.
    by_day: dict[date, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    publication: dict[date, date] = {}
    for event in cash_events:
        if event.ex_date > as_of or event.published_on > as_of:
            continue
        by_day[event.ex_date][event.source] += event.amount_brl
        known = publication.get(event.ex_date)
        if known is None or event.published_on > known:
            publication[event.ex_date] = event.published_on

    scale_by_day: dict[date, float] = defaultdict(lambda: 1.0)
    for event in scale_events:
        if event.date > as_of or event.price_factor <= 0.0 or not math.isfinite(event.price_factor):
            continue
        scale_by_day[event.date] *= event.price_factor

    raw_close = {
        day: int(_field(bar, "close")) for day, bar in zip(dates, bars, strict=True)
    }
    factors: dict[date, float] = {}
    used: list[str] = []
    for day in sorted(by_day):
        declared = by_day[day].get(SOURCE_DECLARED)
        from_b2 = by_day[day].get(SOURCE_STRIKE)
        if declared is not None and from_b2 is not None and abs(declared - from_b2) > 0.01:
            flags[day].append("dividend_source_mismatch")
        amount = declared if declared is not None else from_b2
        if amount is None:
            continue
        previous = next((d for d in reversed(dates) if d < day), None)
        if previous is None or raw_close[previous] <= 0:
            flags[day].append("insufficient_history")
            continue
        # Fechamento bruto em R$ (a entrada está em centavos) na escala do dia ex.
        denominator = float(raw_close[previous]) / 100.0 * scale_by_day.get(day, 1.0)
        ratio = amount / denominator
        if ratio > SUSPICIOUS_RATIO:
            flags[day].append("dividend_suspicious")
            continue
        factor = 1.0 - ratio
        if not math.isfinite(factor):
            flags[day].append("insufficient_history")
            continue
        factors[day] = factor
        if publication.get(day, day) > day:
            flags[day].append("adjust_late_publication")
        used.append(SOURCE_DECLARED if declared is not None else SOURCE_STRIKE)

    sources = set(used)
    if not sources:
        adjust_source = "none"
    elif len(sources) == 1:
        adjust_source = next(iter(sources))
    else:
        adjust_source = "mixed"

    # (5)/(6) Produto por sufixo, na mesma convenção do event_factor_series do B2:
    # a barra no dia do evento já está na escala nova, então recebe só os
    # eventos posteriores. O mesmo produto em `d` é K_d.
    event_days = sorted(set(scale_by_day) | set(factors))
    all_suffix = [1.0] * (len(event_days) + 1)
    scale_suffix = [1.0] * (len(event_days) + 1)
    for index in range(len(event_days) - 1, -1, -1):
        day = event_days[index]
        all_suffix[index] = (
            all_suffix[index + 1] * scale_by_day.get(day, 1.0) * factors.get(day, 1.0)
        )
        scale_suffix[index] = scale_suffix[index + 1] * scale_by_day.get(day, 1.0)

    def multiplier(day: date, table: Sequence[float]) -> float:
        return table[bisect_right(event_days, day)]

    close: list[float] = []
    open_: list[float] = []
    high: list[float] = []
    low: list[float] = []
    avg: list[float] = []
    qty: list[float] = []
    volume: list[float] = []
    k_by_date: dict[date, float] = {}
    previous_close: float | None = None
    for day, bar in zip(dates, bars, strict=True):
        factor = multiplier(day, all_suffix)
        close.append(int(_field(bar, "close")) / 100.0 * factor)
        open_.append(int(_field(bar, "open")) / 100.0 * factor)
        high.append(int(_field(bar, "high")) / 100.0 * factor)
        low.append(int(_field(bar, "low")) / 100.0 * factor)
        avg.append(int(_field(bar, "avg")) / 100.0 * factor)
        volume.append(float(_field(bar, "volume")) / 100.0)
        # (9) A quantidade vai no sentido oposto ao preço, e só por escala.
        qty.append(float(_field(bar, "qty")) / multiplier(day, scale_suffix))
        k_by_date[day] = factor

        # (8) Gap de abertura sem evento na data, sobre preços já ajustados.
        if (
            previous_close is not None
            and previous_close > 0
            and day not in scale_by_day
            and day not in factors
            and abs(math.log(open_[-1] / previous_close)) > GAP_LIMIT
        ):
            flags[day].append("unexplained_gap")
        previous_close = close[-1]

    return AdjustedBars(
        dates=dates,
        open=open_,
        high=high,
        low=low,
        close=close,
        avg=avg,
        qty=qty,
        volume_brl=volume,
        adjust_source=adjust_source,
        flags_by_date=dict(flags),
        cash_factors=factors,
        k_by_date=k_by_date,
    )


def _field(bar: RawBarLike | Mapping[str, object], name: str) -> object:
    if isinstance(bar, Mapping):
        return bar[name]
    return getattr(bar, name)


__all__ = [
    "AdjustedBars",
    "CashEvent",
    "GAP_LIMIT",
    "ScaleEvent",
    "SOURCE_DECLARED",
    "SOURCE_STRIKE",
    "SUSPICIOUS_RATIO",
    "adjust_bars",
]
