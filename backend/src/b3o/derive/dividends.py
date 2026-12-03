"""Proventos do papel: 12 meses, declarados à frente e repetição de calendário (F15.8).

Contrato §4.6 (ADR-078). Módulo **puro**: entra a série de preços, a lista de
eventos de escala e a lista de proventos em dinheiro, sai número e eventos; sem
DuckDB, sem arquivo, sem relógio — `as_of` é sempre parâmetro e é a única
referência de "hoje".

Três leituras, cada uma com a sua função:

1. `dividend_ttm` — §4.6.1: soma, **na escala de `d`**, os proventos visíveis em
   `d` (§4.1.4: `ex_date <= d` **e** `published_on <= d`) cuja `ex_date` cai nas
   últimas **252 barras** do papel. Cada `D_e` é multiplicado pelo produto dos
   fatores de **escala** com data em `(e, d]` — evento de escala na própria data
   ex não entra, porque o valor do provento já está na escala daquele dia (§4.1).
   `div_yield_ttm_pct = 100 · div_ttm_brl / close_brl(d)`.
2. `declared_ahead` — §4.6.2: eventos de `corporate_actions` que já eram públicos
   em `d` (`published_on = approved_on`, ou `last_date_prior` quando nulo) e cuja
   data ex (ou data-com, quando a ex ainda não existe) está em
   `(d, d + horizon_days]`. `kind_status = "declared"`. Nada com
   `published_on > d` sai daqui: em `d` o evento ainda não era do conhecimento de
   ninguém.
3. `projected` — §4.6.3: para cada provento em dinheiro com `ex_date` entre
   `d − 365` e `d − 245` dias corridos, a data estimada é o **mesmo dia da semana
   na mesma semana ISO do ano seguinte** (a lógica de
   `ingest/earnings._next_year_same_weekday`, copiada — nunca importada) e o valor
   é o do ano anterior **na escala de `d`**. Só sai se a data estimada cai em
   `(d, d + 120 dias]` e se não há evento declarado visível em `d` a menos de
   **30 dias** dela. `kind_status = "estimated"` e o rótulo é literalmente
   `"repetição do calendário do ano anterior; não é anúncio"`: repetição de
   calendário é observação do passado, não anúncio da companhia.

Unidades (regra 8 do contrato): `_brl` = reais por ação; `_pct` = porcento
(0–100, não fração). A borda converte centavos → R$ (`/100`) **antes** de chamar
este módulo: `amount_brl` dos eventos e `adj.close` chegam em R$.

Entrada *duck typed*: nada aqui importa `b3o.derive.adjust`, `b3o.ingest.earnings`
ou `b3o.ingest.corporate_actions`. Serve qualquer objeto (ou `Mapping`) com os
nomes de campo do contrato — `dates`/`close` para as barras (§4.1),
`ex_date`/`amount_brl`/`published_on`/`source` para `CashEvent` (§4.1),
`date`/`price_factor` para `ScaleEvent` (§4.1) e as colunas de
`corporate_actions` (§3.2) para os eventos declarados.

Visibilidade e fontes: para a mesma `ex_date`, a **soma dos declarados vence** a
do B2 (`strike_events`) — a mesma prioridade da §4.1 — e a diferença acima de
R$ 0,01 marca `dividend_source_mismatch`. `CashEvent` não carrega `kind`; quando
o objeto de entrada trouxer `kind` (a linha de `corporate_actions`), ele é
preservado, senão o provento projetado sai com `kind = "cash"` (tipo não
informado, nunca inventado).

Falta de história é `null` + `insufficient_history`, **nunca** `0.0` (§4
preâmbulo, regra 3 do contrato). Papel com as 252 barras completas e nenhum
provento no período tem `div_ttm_brl = 0.0` de verdade — isso não é ausência.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Protocol

TTM_BARS = 252
"""§4.6.1: janela do provento acumulado, em **barras** do papel (não dias corridos)."""
PROJECTION_LOOKBACK_DAYS = 365
"""§4.6.3: começo da janela de onde a repetição de calendário é lida, dias corridos."""
PROJECTION_SOURCE_END_DAYS = 245
"""§4.6.3: fim dessa janela — abaixo disto a repetição já estaria a menos de 120 dias."""
PROJECTION_HORIZON_DAYS = 120
"""§4.6.3: teto da projeção, dias corridos a partir de `d`."""
DEFAULT_HORIZON_DAYS = 45
"""§4.6.2 e §6 (`events_ahead`): horizonte padrão dos eventos declarados, dias corridos."""
SUPPRESSION_DAYS = 30
"""§4.6.3: declarado a menos disto da data estimada suprime a projeção, dias corridos."""
MISMATCH_TOLERANCE_BRL = 0.01
"""§4.1: acima de R$ 0,01 de diferença entre declarado e B2 na mesma data, flag."""

STATUS_DECLARED = "declared"
STATUS_ESTIMATED = "estimated"
SOURCE_DECLARED = "declared"
SOURCE_STRIKE = "strike_events"
KIND_CASH = "cash"
PROJECTED_LABEL = "repetição do calendário do ano anterior; não é anúncio"

FLAG_INSUFFICIENT_HISTORY = "insufficient_history"
FLAG_DIVIDEND_SOURCE_MISMATCH = "dividend_source_mismatch"

CASH_KINDS: tuple[str, ...] = ("dividend", "jcp", "income")
"""§3.2: os `kind` que pagam dinheiro; os demais são evento de ação (fator de preço)."""

KIND_LABELS: dict[str, str] = {
    "dividend": "Dividendo",
    "jcp": "JCP",
    "income": "Rendimento",
    "bonus": "Bonificação",
    "split": "Desdobramento",
    "reverse_split": "Grupamento",
    "other": "Outro evento",
}
"""Rótulo canônico por `kind` (§3.2). O texto da fonte fica em `label_raw`."""


# --------------------------------------------------------------------------- #
# Entrada (duck typing — sem acoplamento com ingest/ ou derive/adjust)
# --------------------------------------------------------------------------- #


class BarsLike(Protocol):
    """O que a §4.6.1 precisa de uma série: datas e fechamentos em R$."""

    @property
    def dates(self) -> Sequence[date]: ...

    @property
    def close(self) -> Sequence[float]: ...


class CashLike(Protocol):
    """Provento em dinheiro, na forma de `derive.adjust.CashEvent` (§4.1)."""

    @property
    def ex_date(self) -> date: ...

    @property
    def amount_brl(self) -> float: ...

    @property
    def published_on(self) -> date: ...

    @property
    def source(self) -> str: ...


class ScaleLike(Protocol):
    """Evento de escala, na forma de `derive.adjust.ScaleEvent` (§4.1)."""

    @property
    def date(self) -> date: ...

    @property
    def price_factor(self) -> float: ...


class ActionLike(Protocol):
    """Linha de `corporate_actions` (§3.2) — só os campos que a leitura usa."""

    @property
    def kind(self) -> str: ...

    @property
    def label_raw(self) -> str: ...

    @property
    def approved_on(self) -> date | None: ...

    @property
    def last_date_prior(self) -> date | None: ...

    @property
    def ex_date(self) -> date | None: ...

    @property
    def amount_brl(self) -> float | None: ...

    @property
    def price_factor(self) -> float | None: ...


# --------------------------------------------------------------------------- #
# Saída
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class TtmDividend:
    """Um provento que entrou na janela de 12 meses, com as duas escalas.

    `amount_brl` é o valor como a fonte o publica (escala da data ex, §3.2);
    `amount_as_of_brl` é o mesmo valor na escala de `d`, já multiplicado pelos
    fatores de escala de `(ex_date, d]` — é este que soma em `div_ttm_brl`.
    """

    ex_date: date
    amount_brl: float
    amount_as_of_brl: float
    source: str
    kind: str | None = None


@dataclass(frozen=True, slots=True)
class DividendTTM:
    """§4.6.1 — acumulado de proventos em 12 barras e o seu rendimento.

    `div_ttm_brl`/`div_yield_ttm_pct` são `None` com `insufficient_history` quando
    não há as 252 barras inteiras (ou o fechamento de `d` é inválido); `events`
    fica com o que era visível de qualquer forma, para auditoria. `flags` é
    `tuple` (nunca `list`) para o resultado ser comparável por igualdade.
    """

    div_ttm_brl: float | None
    div_yield_ttm_pct: float | None
    close_brl: float | None
    window_start: date | None
    window_end: date | None
    n_events: int
    events: tuple[TtmDividend, ...]
    flags: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AheadEvent:
    """Um evento de calendário datado à frente (§4.6.2 declarado, §4.6.3 estimado).

    `date` é a data ex; quando ela ainda não existe (§3.2: data-com anterior à 1ª
    sessão do lake, ou nenhuma sessão depois da data-com) `date_kind` diz que a
    data mostrada é a **data-com** (`last_date_prior`) e não uma data ex. Para o
    projetado, `date_kind = "ex_estimated"` e `basis_ex_date` guarda a data ex do
    ano anterior que gerou a repetição.

    Exatamente um dos valores vem preenchido: `amount_brl` (declarado) ou
    `amount_estimated_brl` (estimado). Evento de ação (desdobramento, bonificação,
    grupamento) traz `price_factor` no lugar do valor em dinheiro.
    """

    date: date
    date_kind: str
    kind: str
    kind_status: str
    label: str
    amount_brl: float | None = None
    amount_estimated_brl: float | None = None
    price_factor: float | None = None
    label_raw: str | None = None
    source: str = "b3_listed"
    basis_ex_date: date | None = None
    basis_source: str | None = None


@dataclass(frozen=True, slots=True)
class _CashDay:
    """Um dia ex já consolidado: valor somado por prioridade de fonte (§4.1)."""

    ex_date: date
    amount_brl: float
    source: str
    kind: str | None


# --------------------------------------------------------------------------- #
# §4.6.1 — proventos dos últimos 12 meses, na escala de `d`
# --------------------------------------------------------------------------- #


def dividend_ttm(
    adj: BarsLike | Mapping[str, object],
    scale_events: Iterable[ScaleLike | Mapping[str, object]],
    cash_events: Iterable[CashLike | Mapping[str, object]],
    *,
    as_of: date,
    window: int = TTM_BARS,
    close_brl: float | None = None,
) -> DividendTTM:
    """§4.6.1: proventos das últimas `window` (252) barras, na escala de `as_of`.

    `adj` é a série **como se via em `as_of`** (preço na escala de `d`): o
    `close_brl` do denominador é o fechamento de `d`, não o da série final. Quem
    tem a série final na mão passa `close_brl=` — o pipeline lê o valor já
    dividido por `K_d` (§4.1.6), e é o mesmo número.

    `window` existe só para conferência e prova; o contrato fixa 252 barras.
    """
    dates = _sequence_of_dates(adj, "dates")
    closes = _sequence_of_floats(adj, "close")
    index = _bar_index(dates, as_of)

    if index is None:
        return DividendTTM(
            div_ttm_brl=None,
            div_yield_ttm_pct=None,
            close_brl=None,
            window_start=None,
            window_end=None,
            n_events=0,
            events=(),
            flags=(FLAG_INSUFFICIENT_HISTORY,),
        )

    window_end = dates[index]
    start_index = index - window + 1
    window_start = dates[start_index] if start_index >= 0 else None

    price = close_brl if close_brl is not None else _value_at(closes, index)
    if price is not None and (not math.isfinite(price) or price <= 0.0):
        price = None

    by_day, mismatch = _visible_cash(
        cash_events,
        as_of=as_of,
        first_day=window_start,
        last_day=window_end,
    )

    rows: list[TtmDividend] = []
    for day in sorted(by_day):
        cash = by_day[day]
        factor = _scale_product(scale_events, start=day, end=window_end)
        rows.append(
            TtmDividend(
                ex_date=cash.ex_date,
                amount_brl=cash.amount_brl,
                amount_as_of_brl=cash.amount_brl * factor,
                source=cash.source,
                kind=cash.kind,
            )
        )

    flags: list[str] = []
    if window_start is None:
        flags.append(FLAG_INSUFFICIENT_HISTORY)
    if mismatch:
        flags.append(FLAG_DIVIDEND_SOURCE_MISMATCH)
    if price is None:
        flags.append(FLAG_INSUFFICIENT_HISTORY)

    total: float | None
    if window_start is None:
        total = None
    else:
        # Soma em ordem de data: determinística, independente da ordem da entrada.
        total = 0.0
        for row in rows:
            total += row.amount_as_of_brl

    yield_pct: float | None = None
    if total is not None and price is not None:
        yield_pct = 100.0 * total / price

    return DividendTTM(
        div_ttm_brl=total,
        div_yield_ttm_pct=yield_pct,
        close_brl=price,
        window_start=window_start,
        window_end=window_end,
        n_events=len(rows),
        events=tuple(rows),
        flags=tuple(dict.fromkeys(flags)),
    )


# --------------------------------------------------------------------------- #
# §4.6.2 — declarados à frente
# --------------------------------------------------------------------------- #


def declared_ahead(
    corporate_actions: Iterable[ActionLike | Mapping[str, object]],
    *,
    as_of: date,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
) -> tuple[AheadEvent, ...]:
    """§4.6.2: eventos de `corporate_actions` públicos em `as_of` e ainda à frente.

    `published_on` é `approved_on`; quando ele é nulo, `last_date_prior` (a mesma
    regra da §4.1.4). Evento sem nenhuma das duas datas fica **de fora**: sem data
    de publicação não há como afirmar que era público em `d`, e o contrato proíbe
    look-ahead (regra 4). Evento cuja data ex já passou (`ex_date <= as_of`) também
    não é "à frente" — ele já está no acumulado do §4.6.1.

    A data mostrada é a `ex_date`; se ela é nula (§3.2), mostra a data-com e diz
    isso em `date_kind`. Filtro final: `as_of < data <= as_of + horizon_days`.
    """
    limit = as_of + timedelta(days=max(horizon_days, 0))
    events: list[AheadEvent] = []

    for action in corporate_actions:
        published = _published_on(action)
        if published is None or published > as_of:
            continue

        ex_date = _date_field(action, "ex_date")
        if ex_date is not None and ex_date <= as_of:
            continue

        if ex_date is not None:
            when, date_kind = ex_date, "ex_date"
        else:
            when = _date_field(action, "last_date_prior")
            if when is None:
                continue
            date_kind = "last_date_prior"

        if not (as_of < when <= limit):
            continue

        kind = _text_field(action, "kind") or "other"
        raw = _text_field(action, "label_raw")
        is_cash = kind in CASH_KINDS
        events.append(
            AheadEvent(
                date=when,
                date_kind=date_kind,
                kind=kind,
                kind_status=STATUS_DECLARED,
                label=KIND_LABELS.get(kind, kind),
                amount_brl=_float_field(action, "amount_brl") if is_cash else None,
                price_factor=None if is_cash else _float_field(action, "price_factor"),
                label_raw=raw,
                source=_text_field(action, "source") or "b3_listed",
            )
        )

    events.sort(key=lambda e: (e.date, e.kind, e.label, e.amount_brl or 0.0))
    return tuple(events)


# --------------------------------------------------------------------------- #
# §4.6.3 — repetição do calendário do ano anterior
# --------------------------------------------------------------------------- #


def projected(
    corporate_actions: Iterable[ActionLike | Mapping[str, object]],
    scale_events: Iterable[ScaleLike | Mapping[str, object]],
    cash_events: Iterable[CashLike | Mapping[str, object]],
    *,
    as_of: date,
    horizon_days: int = PROJECTION_HORIZON_DAYS,
) -> tuple[AheadEvent, ...]:
    """§4.6.3: repetição do calendário do ano anterior, marcada como estimativa.

    A fonte são os proventos em dinheiro **visíveis em `as_of`** com `ex_date`
    entre `as_of − 365` e `as_of − 245` dias corridos; a data estimada é
    `_next_year_same_weekday(ex_date)` (mesmo dia da semana na mesma semana ISO,
    copiada de `ingest/earnings.py`) e o valor é o do ano anterior, multiplicado
    pelos fatores de escala de `(ex_date, as_of]` — na escala de `d`, como no
    §4.6.1.

    `horizon_days` **estreita** a janela de 120 dias corridos do contrato
    (`min(horizon_days, 120)`); o default é 120, e não 45, porque o próprio
    §4.6.3 fixa a projeção em 120 dias — quem pede `events_ahead` com horizonte
    menor corta depois. Projeção que cai a menos de 30 dias de um evento
    declarado visível em `d` (comparado pela `ex_date`, ou pela data-com quando
    ela é nula) é **suprimida**: o anúncio já existe e repetir calendário ao lado
    dele seria ruído.
    """
    horizon = min(max(horizon_days, 0), PROJECTION_HORIZON_DAYS)
    if horizon <= 0:
        return ()

    limit = as_of + timedelta(days=horizon)
    source_start = as_of - timedelta(days=PROJECTION_LOOKBACK_DAYS)
    source_end = as_of - timedelta(days=PROJECTION_SOURCE_END_DAYS)

    declared_dates = _declared_dates(corporate_actions, as_of=as_of)
    by_day, _ = _visible_cash(
        cash_events,
        as_of=as_of,
        first_day=source_start,
        last_day=source_end,
    )

    events: list[AheadEvent] = []
    for day in sorted(by_day):
        estimate = _next_year_same_weekday(day)
        if not (as_of < estimate <= limit):
            continue
        if any(abs((known - estimate).days) < SUPPRESSION_DAYS for known in declared_dates):
            continue
        cash = by_day[day]
        factor = _scale_product(scale_events, start=day, end=as_of)
        events.append(
            AheadEvent(
                date=estimate,
                date_kind="ex_estimated",
                kind=cash.kind or KIND_CASH,
                kind_status=STATUS_ESTIMATED,
                label=PROJECTED_LABEL,
                amount_estimated_brl=cash.amount_brl * factor,
                source=cash.source,
                basis_ex_date=day,
                basis_source=cash.source,
            )
        )

    events.sort(key=lambda e: (e.date, e.kind, e.basis_ex_date or e.date))
    return tuple(events)


def _next_year_same_weekday(actual: date) -> date:
    """Mesmo dia da semana, na mesma semana ISO, um ano depois da data `actual`.

    Cópia literal de `b3o.ingest.earnings._next_year_same_weekday` (o módulo puro
    não importa `ingest`). 29/02 cai em 28/02 e a semana ISO manda: o dia da
    semana é preservado, a data do mês pode andar alguns dias.
    """
    try:
        base = actual.replace(year=actual.year + 1)
    except ValueError:  # 29/02
        base = date(actual.year + 1, 2, 28)
    monday = base - timedelta(days=base.weekday())
    return monday + timedelta(days=actual.weekday())


# --------------------------------------------------------------------------- #
# Auxiliares
# --------------------------------------------------------------------------- #


def _visible_cash(
    cash_events: Iterable[CashLike | Mapping[str, object]],
    *,
    as_of: date,
    first_day: date | None,
    last_day: date,
) -> tuple[dict[date, _CashDay], bool]:
    """Proventos visíveis em `as_of` com `ex_date` em `[first_day, last_day]`.

    Visibilidade é a da §4.1.4 (`ex_date <= as_of` e `published_on <= as_of`).
    Para a mesma data ex a soma declarada vence a do B2; as duas ficam separadas
    até o fim só para medir a divergência acima de R$ 0,01.
    """
    ordered = sorted(
        cash_events,
        key=lambda event: (
            _date_field(event, "ex_date") or date.min,
            _text_field(event, "source") or "",
            _float_field(event, "amount_brl") or 0.0,
        ),
    )
    sums: dict[date, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    kinds: dict[date, set[str]] = defaultdict(set)

    for event in ordered:
        ex_date = _date_field(event, "ex_date")
        published = _date_field(event, "published_on")
        amount = _float_field(event, "amount_brl")
        if ex_date is None or published is None or amount is None:
            continue
        if ex_date > as_of or published > as_of:
            continue
        if first_day is not None and ex_date < first_day:
            continue
        if ex_date > last_day:
            continue
        source = _text_field(event, "source") or SOURCE_STRIKE
        sums[ex_date][source] += amount
        kind = _text_field(event, "kind")
        if kind:
            kinds[ex_date].add(kind)

    mismatch = False
    result: dict[date, _CashDay] = {}
    for day in sorted(sums):
        declared = sums[day].get(SOURCE_DECLARED)
        others = {key: value for key, value in sums[day].items() if key != SOURCE_DECLARED}
        from_strike = others.get(SOURCE_STRIKE)
        if (
            declared is not None
            and from_strike is not None
            and abs(declared - from_strike) > MISMATCH_TOLERANCE_BRL
        ):
            mismatch = True
        if declared is not None:
            amount = declared
            source = SOURCE_DECLARED
        elif others:
            amount = 0.0
            for key in sorted(others):
                amount += others[key]
            source = "+".join(sorted(others))
        else:  # pragma: no cover — `sums[day]` sempre tem ao menos uma origem
            continue
        known = kinds.get(day, set())
        result[day] = _CashDay(
            ex_date=day,
            amount_brl=amount,
            source=source,
            kind=next(iter(known)) if len(known) == 1 else (KIND_CASH if known else None),
        )
    return result, mismatch


def _declared_dates(
    corporate_actions: Iterable[ActionLike | Mapping[str, object]],
    *,
    as_of: date,
) -> list[date]:
    """Datas dos eventos declarados visíveis em `as_of` (ex, ou data-com se nula).

    É o conjunto que suprime a projeção do §4.6.3. "Declarado" aqui é qualquer
    `kind`, como no §4.6.2 — a supressão é conservadora de propósito.
    """
    dates: list[date] = []
    for action in corporate_actions:
        published = _published_on(action)
        if published is None or published > as_of:
            continue
        when = _date_field(action, "ex_date") or _date_field(action, "last_date_prior")
        if when is not None:
            dates.append(when)
    return dates


def _scale_product(
    scale_events: Iterable[ScaleLike | Mapping[str, object]],
    *,
    start: date,
    end: date,
) -> float:
    """Produto dos fatores de escala com data em `(start, end]` (§4.6.1/§4.6.3).

    Evento na própria data `start` **não** entra: o valor do provento já está na
    escala daquele dia (§4.1). Fator não finito ou não positivo é descartado —
    escala que não multiplica preço não é escala.
    """
    factors: list[tuple[date, float]] = []
    for event in scale_events:
        day = _date_field(event, "date")
        factor = _float_field(event, "price_factor")
        if day is None or factor is None:
            continue
        if not (start < day <= end):
            continue
        if not math.isfinite(factor) or factor <= 0.0:
            continue
        factors.append((day, factor))
    factors.sort(key=lambda item: item[0])
    product = 1.0
    for _, factor in factors:
        product *= factor
    return product


def _published_on(action: ActionLike | Mapping[str, object]) -> date | None:
    """§4.1.4/§4.6.2: `approved_on`, e `last_date_prior` quando ele é nulo."""
    return _date_field(action, "approved_on") or _date_field(action, "last_date_prior")


published_on = _published_on
"""Nome público de `_published_on` (a consulta o importa sem tocar em privado)."""


def _bar_index(dates: Sequence[date], as_of: date) -> int | None:
    """Índice da última barra com data `<= as_of` (precondição: `dates` crescente)."""
    if not dates:
        return None
    index = bisect_right(dates, as_of) - 1
    return index if index >= 0 else None


def _value_at(values: Sequence[float], index: int) -> float | None:
    if index >= len(values):
        return None
    value = values[index]
    return float(value) if value is not None else None


def _sequence_of_dates(obj: object, name: str) -> list[date]:
    raw = _attr(obj, name)
    if raw is None:
        return []
    return [item for item in raw if isinstance(item, date)]


def _sequence_of_floats(obj: object, name: str) -> list[float]:
    raw = _attr(obj, name)
    if raw is None:
        return []
    return [float(item) for item in raw]


def _attr(obj: object, name: str) -> object | None:
    if isinstance(obj, Mapping):
        return obj.get(name)
    return getattr(obj, name, None)


def _date_field(obj: object, name: str) -> date | None:
    value = _attr(obj, name)
    return value if isinstance(value, date) else None


def _float_field(obj: object, name: str) -> float | None:
    value = _attr(obj, name)
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _text_field(obj: object, name: str) -> str | None:
    value = _attr(obj, name)
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


__all__ = [
    "AheadEvent",
    "CASH_KINDS",
    "DEFAULT_HORIZON_DAYS",
    "DividendTTM",
    "FLAG_DIVIDEND_SOURCE_MISMATCH",
    "FLAG_INSUFFICIENT_HISTORY",
    "KIND_CASH",
    "KIND_LABELS",
    "MISMATCH_TOLERANCE_BRL",
    "PROJECTED_LABEL",
    "PROJECTION_HORIZON_DAYS",
    "PROJECTION_LOOKBACK_DAYS",
    "PROJECTION_SOURCE_END_DAYS",
    "STATUS_DECLARED",
    "STATUS_ESTIMATED",
    "SUPPRESSION_DAYS",
    "TTM_BARS",
    "TtmDividend",
    "declared_ahead",
    "dividend_ttm",
    "projected",
]
