"""Vol em contexto: implícita de ontem contra a realizada que veio depois (F15.7, §4.5).

Módulo **puro** (contrato §1.1): entra dado já calculado, sai leitura; sem DuckDB, sem
arquivo, sem relógio. As três leituras do contrato §4.5:

1. `iv_vs_rv_forward` — para cada sessão `s` das últimas 252 com IV ATM 30d não nula,
   compara essa IV com a vol realizada dos 30 pregões **seguintes** (`rv_fwd(s)`) e
   resume a diferença em mediana e quartis, em pontos de vol (`_pts`).
2. `earnings_moves` — movimento de 2 pregões em volta da data do resultado,
   `100·(C_{E+1}/C_{E−1} − 1)`, em porcento (`_pct`).
3. `earnings_implied` — variância do evento embutida nos preços das opções entre dois
   vencimentos que cercam o resultado, na mesma unidade do item 2 (`_pct`).

**O que este módulo nunca devolve**: fração de positivos, contagem de ocorrências ou
"taxa" de qualquer coisa. Esse número é exatamente o teste que o portão F1b falsificou
(ADR-022/023/024; AGENTS.md, "Portão F1b") e a leitura daqui é descritiva: as janelas já
fecharam, nada aqui decide operação. O rótulo obrigatório viaja junto do número
(`LABEL_IV_VS_RV`, `LABEL_EVENT_MOVE`) para que o consumidor não o apresente como outra
coisa.

Sem look-ahead (contrato §4.5.4): a série é truncada em `as_of` antes de qualquer conta, e
um resultado com `E > as_of` é sempre `estimated` (+ flag `earnings_estimated`), mesmo que
a tabela de hoje já o traga como `actual` — em `as_of` ele ainda não tinha sido entregue.

Unidades (contrato §1.8): `_pct` = porcento (0–100, **não** fração); `_pts` = pontos de vol
(pontos percentuais de IV); `t` = dias úteis / 252. `iv_by_date` e `iv_atm` chegam em
% a.a., como `metrics_underlying.iv_atm_30d`; preço chega em **R$** (a conversão de
centavos é da borda, `/100`) e só entra como razão.

RV aqui é **fechamento a fechamento** (§4.5.1), não o Yang-Zhang do `rv30`: o que se
compara com a IV é o retorno que o preço de fato fez. O §4.5.5 manda **repassar**
`rv_cc_30`, `rv_cc_ex1_30`, `rv_shock_date` e `rv_shock_share_pct` que o `underlying` já
expõe, sem recalcular — é o que `rv_snapshot` faz.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol

import numpy as np

from b3o.derive.event_move import event_move_detail

SESSIONS_PER_YEAR = 252
"""Base de anualização (AGENTS.md: `T` em dias úteis / 252; contrato §4.5.1)."""

IV_WINDOW = 252
"""Sessões olhadas para trás no §4.5.1 — a janela de 252 do `iv_rank_252`."""

FORWARD_WINDOW = 30
"""Retornos fechamento-a-fechamento usados no `rv_fwd(s)` (contrato §4.5.1)."""

MIN_SESSIONS = 60
"""Abaixo disto o §4.5.1 devolve só `n` + `insufficient_history`."""

RECENT_EARNINGS = 8
"""Resultados listados no §4.5.2 (os mais recentes, no máximo)."""

ACTUAL_KIND = "actual"
"""`kind` de um resultado entregue (`store/earnings`)."""

ESTIMATED_KIND = "estimated"
"""`kind` de uma data estimada — é o que vale para todo `E > as_of` (§4.5.4)."""

LABEL_IV_VS_RV = (
    "descritivo: janelas já fechadas; o mesmo teste como sinal não passou (ADR-023)"
)
"""Rótulo obrigatório do §4.5.1 — literal do contrato, não traduzir nem encurtar."""

LABEL_EVENT_MOVE = "movimento implícito (1 desvio) nos preços das opções, não previsão"
"""Rótulo obrigatório do §4.5.3 — literal do contrato."""

INSUFFICIENT_HISTORY = "insufficient_history"
"""Menos de `MIN_SESSIONS` sessões utilizáveis no §4.5.1 (contrato §5)."""

NO_EVENT_VARIANCE = "no_event_variance"
"""§4.5.3: `var_evento <= 0` — os dois vencimentos não separam o evento."""

NO_EVENT_BRACKET = "no_event_bracket"
"""§4.5.3: não há um vencimento com IV antes **e** outro depois do resultado."""

EARNINGS_ESTIMATED = "earnings_estimated"
"""§4.5.4: a data à frente é estimada em `as_of`, nunca um fato já entregue."""

HALF_PI_FACTOR = math.sqrt(2.0 / math.pi)
"""`√(2/π)` — E|X| de uma normal centrada, usado nos dois movimentos do §4.5.3."""

RETURNS_PER_YEAR = math.sqrt(SESSIONS_PER_YEAR)
"""`√252` da anualização da RV do §4.5.1."""


class _Bars(Protocol):
    """Série ajustada como o chamador entrega (`AdjustedBars` do F15.4, R$).

    Este módulo usa `dates` e `close`; `open`/`high`/`low`/`avg`/`qty`/`volume_brl`
    completam o `Protocol` para que o type checker recuse um objeto incompatível. Não
    há import de `b3o.derive.adjust` — o acoplamento é por duck typing (contrato §1.1).
    """

    dates: Sequence[date]
    open: Sequence[float]
    high: Sequence[float]
    low: Sequence[float]
    close: Sequence[float]
    avg: Sequence[float]
    qty: Sequence[float]
    volume_brl: Sequence[float]


@dataclass(frozen=True, slots=True)
class IvVsRvForward:
    """Resumo da diferença `IV(s) − rv_fwd(s)` das últimas 252 sessões (§4.5.1).

    Tudo em **pontos de vol**: `30.0` significa IV 30% a.a. contra RV 30% a.a. Não
    existe campo de quantas vezes a IV ficou acima da RV — de propósito (§4.5.1,
    ADR-023).
    """

    n: int
    """Sessões `s` que entraram: IV não nula **e** 30 pregões fechados depois de `s`."""

    median_pts: float | None
    """Mediana de `IV(s) − rv_fwd(s)`, em pontos de vol; `None` se `n < 60`."""

    p25_pts: float | None
    """Primeiro quartil da mesma distribuição, em pontos de vol (contrato §4.5.1)."""

    p75_pts: float | None
    """Terceiro quartil da mesma distribuição, em pontos de vol (contrato §4.5.1)."""

    flags: tuple[str, ...]
    """`insufficient_history` quando `n < 60`; vazio no caso completo (§5)."""

    label: str = LABEL_IV_VS_RV
    """Rótulo obrigatório do §4.5.1, literal."""

    used_dates: tuple[date, ...] = ()
    """As sessões `s` efetivamente usadas, em ordem crescente — auditoria."""

    open_window_dates: tuple[date, ...] = ()
    """Sessões com IV mas com menos de 30 barras até `as_of` (§4.5.1: nunca entram)."""

    unusable_dates: tuple[date, ...] = ()
    """Sessões cuja janela tocaria preço ≤ 0 na série ajustada — não deveria ocorrer."""


@dataclass(frozen=True, slots=True)
class EarningsMove:
    """Um resultado passado e o movimento de 2 pregões em volta dele (§4.5.2)."""

    ticker: str | None
    """Papel do registro, como veio — este módulo não filtra por ticker."""

    date: date
    """Data do resultado (`E`), que estava entregue em `as_of`."""

    kind: str
    """`actual` — só resultado entregue entra no §4.5.2."""

    before_date: date | None
    """`E−1`: última barra **antes** de `E`; `None` se o papel não tem barra anterior."""

    after_date: date | None
    """`E+1`: primeira barra **depois** de `E`; `None` se não há barra depois em `as_of`."""

    move_2s_pct: float | None
    """`100·(C_{E+1}/C_{E−1} − 1)` em porcento; `None` se faltou uma das barras."""


@dataclass(frozen=True, slots=True)
class EarningsMoves:
    """Últimos resultados com o movimento de 2 pregões e a mediana em absoluto (§4.5.2)."""

    n: int
    """Resultados listados (no máximo `RECENT_EARNINGS`)."""

    n_moves: int
    """Quantos desses têm `move_2s_pct` calculado (barra dos dois lados presente)."""

    median_abs_2s_pct: float | None
    """Mediana de `|move_2s_pct|` em porcento; `None` quando nenhum movimento saiu."""

    rows: tuple[EarningsMove, ...]
    """Os resultados listados, em ordem crescente de data."""

    flags: tuple[str, ...]
    """Reservado às flags do §5; o §4.5.2 não acrescenta nenhuma hoje."""


@dataclass(frozen=True, slots=True)
class EarningsImplied:
    """Variância do evento embutida nas opções e os dois movimentos do §4.5.3.

    `event_variance` é adimensional (variância de log-retorno acumulada até o
    vencimento longo); os dois `_pct` já estão em porcento de preço, na mesma base do
    `move_2s_pct` do §4.5.2.
    """

    date: date | None
    """Data do resultado à frente (`E > as_of`); `None` sem resultado no calendário."""

    kind: str | None
    """`estimated` sempre que há data à frente (§4.5.4); `None` sem evento."""

    maturity1: date | None
    """Vencimento **antes** de `E` que entrou na conta (o mais próximo de `E`)."""

    maturity2: date | None
    """Vencimento **depois** de `E` que entrou na conta (o mais próximo de `E`)."""

    t1: float | None
    """`t` do vencimento curto, em dias úteis / 252 (`TermRow.t`)."""

    t2: float | None
    """`t` do vencimento longo, em dias úteis / 252 (`TermRow.t`)."""

    iv1_pct: float | None
    """IV ATM do vencimento curto, % a.a. (`TermRow.iv_atm`)."""

    iv2_pct: float | None
    """IV ATM do vencimento longo, % a.a. (`TermRow.iv_atm`)."""

    event_variance: float | None
    """Variância em excesso do `event_moves` (ADR-113), adimensional; `None` sem vol de base."""

    implied_event_move_pct: float | None
    """`implied_move_pct` do `event_moves` (1 desvio, em %): `100·√(excesso)`."""

    implied_2s_move_pct: float | None
    """`100·√(excesso + 2·σ_base²/252)` — excesso mais 2 pregões da vol de base, 1 desvio."""

    flags: tuple[str, ...]
    """`earnings_estimated` + as do `event_moves` (`no_event_bracket`, `no_base_interval`,
    `no_excess_variance`, `shared_bracket`)."""

    label: str = LABEL_EVENT_MOVE
    """Rótulo obrigatório do §4.5.3, literal: não é previsão."""


@dataclass(frozen=True, slots=True)
class RvSnapshot:
    """Os campos de RV que o `underlying` já calcula, repassados sem conta (§4.5.5)."""

    rv_cc_30: float | None
    """`rv_cc_30` do `metrics_stock`/`underlying`, % a.a. base 252 (§4.3)."""

    rv_cc_ex1_30: float | None
    """O mesmo sem o retorno de maior `|r|` da janela, % a.a. (§4.3)."""

    rv_shock_date: date | None
    """Pregão que domina a variância de 30 (ADR-035); `None` quando não há."""

    rv_shock_share_pct: float | None
    """Fração 0–100 da variância de 30 vinda de `rv_shock_date` (§4.5.5, ADR-035)."""


def iv_vs_rv_forward(
    iv_by_date: Mapping[date, float | None],
    adj: _Bars,
    *,
    as_of: date,
) -> IvVsRvForward:
    """§4.5.1 — IV ATM 30d de cada sessão `s` contra a RV dos 30 pregões **seguintes**.

    `iv_by_date` mapeia `date → iv_atm_30d` em **% a.a.** (0–100, não fração); valor
    `None` (ou data ausente) tira a sessão, nunca vira zero. `adj` é a série ajustada
    (R$, `dates` crescentes) e `as_of` é a sessão lida — a série é truncada nela antes
    de qualquer conta (§4.5.4).

    Para cada `s` das últimas `IV_WINDOW` barras com IV não nula **e** 30 barras do papel
    em `(s, as_of]`:

        rv_fwd(s) = 100·√252·std(r, ddof=1),  r = ln(C_t/C_{t−1}),
        diff(s)   = iv_atm_30d(s) − rv_fwd(s)      (pontos de vol)

    com os **30 primeiros** retornos depois de `s` — nunca os 30 maiores, nunca uma
    janela que atravesse `as_of`. Saída: `n`, `median_pts`, `p25_pts`, `p75_pts`
    (quartis da distribuição de `diff`, interpolação linear; **não** é o percentil-rank
    inclusivo do `iv_pct_252`) e o rótulo `LABEL_IV_VS_RV`. `n < 60` → os três campos
    `None` + `insufficient_history`.

    **Não há fração de positivos.** Quantas vezes a IV terminou acima da RV que veio
    depois é a taxa que o portão F1b falsificou (ADR-023); o número não existe aqui por
    contrato, não por esquecimento. Sessão com janela aberta (menos de 30 barras depois
    de `s` até `as_of`) fica de fora e aparece em `open_window_dates`.
    """
    dates, closes = _bars_until(adj, as_of)
    returns = _log_returns(closes)
    start = max(0, len(dates) - IV_WINDOW)

    diffs: list[float] = []
    used: list[date] = []
    open_window: list[date] = []
    unusable: list[date] = []

    for position in range(start, len(dates)):
        session = dates[position]
        iv = _as_float(iv_by_date.get(session))
        if iv is None:
            continue
        first = position + 1
        last = position + FORWARD_WINDOW
        if last >= len(dates):
            # Menos de 30 barras depois de `s` até `as_of`: janela ainda aberta.
            open_window.append(session)
            continue
        window = returns[first : last + 1]
        if not bool(np.all(np.isfinite(window))):
            unusable.append(session)
            continue
        rv_forward = 100.0 * RETURNS_PER_YEAR * float(np.std(window, ddof=1))
        diffs.append(iv - rv_forward)
        used.append(session)

    base = {
        "n": len(diffs),
        "used_dates": tuple(used),
        "open_window_dates": tuple(open_window),
        "unusable_dates": tuple(unusable),
    }
    if len(diffs) < MIN_SESSIONS:
        return IvVsRvForward(
            median_pts=None,
            p25_pts=None,
            p75_pts=None,
            flags=(INSUFFICIENT_HISTORY,),
            **base,
        )

    p25, median, p75 = np.percentile(np.asarray(diffs, dtype=np.float64), [25.0, 50.0, 75.0])
    return IvVsRvForward(
        median_pts=float(median),
        p25_pts=float(p25),
        p75_pts=float(p75),
        flags=(),
        **base,
    )


def earnings_moves(
    adj: _Bars,
    earnings: Iterable[object],
    *,
    as_of: date,
) -> EarningsMoves:
    """§4.5.2 — movimento de 2 pregões em volta de cada resultado já entregue.

    Para cada registro com `kind == "actual"` e data `E <= as_of` (só o que era público
    em `as_of`, §4.5.4):

        move_2s_pct = 100·(C_{E+1}/C_{E−1} − 1)

    onde `E−1` é a última barra **antes** de `E` e `E+1` a primeira **depois** — cobre
    divulgação antes da abertura e depois do fechamento sem escolher um lado. Barra
    faltando (papel sem negócio, `E` na última sessão) → `move_2s_pct = None`, e a linha
    continua na lista. Saída: os últimos `RECENT_EARNINGS` resultados em ordem crescente,
    `median_abs_2s_pct` em porcento (mediana de `|move|`, `None` se nenhum movimento
    saiu) e `n`/`n_moves`.

    `earnings` é qualquer iterável de objetos/mapas com `ticker`, `date` e `kind` — o
    módulo não filtra por ticker (o chamador já passou o papel) e não recalcula data; um
    `estimated` nunca entra, mesmo com data passada, porque não é o que o preço reagiu.
    """
    dates, closes = _bars_until(adj, as_of)
    picked: dict[date, EarningsMove] = {}

    for record in earnings:
        if _field(record, "kind") != ACTUAL_KIND:
            continue
        day = _as_date(_field(record, "date"))
        if day is None or day > as_of or day in picked:
            # Duas entregas no mesmo dia são um movimento só — a mediana não conta duas
            # vezes o mesmo preço.
            continue
        before = bisect_left(dates, day) - 1
        after = bisect_right(dates, day)
        close_before = closes[before] if before >= 0 else None
        close_after = closes[after] if after < len(dates) else None
        move: float | None = None
        if close_before is not None and close_after is not None:
            if close_before > 0.0 and close_after > 0.0:
                move = 100.0 * (close_after / close_before - 1.0)
        ticker = _field(record, "ticker")
        picked[day] = EarningsMove(
            ticker=None if ticker is None else str(ticker),
            date=day,
            kind=ACTUAL_KIND,
            before_date=dates[before] if before >= 0 else None,
            after_date=dates[after] if after < len(dates) else None,
            move_2s_pct=move,
        )

    rows = sorted(picked.values(), key=lambda row: row.date)[-RECENT_EARNINGS:]
    moves = [row.move_2s_pct for row in rows if row.move_2s_pct is not None]
    median_abs = float(np.median(np.abs(np.asarray(moves, dtype=np.float64)))) if moves else None
    return EarningsMoves(
        n=len(rows),
        n_moves=len(moves),
        median_abs_2s_pct=median_abs,
        rows=tuple(rows),
        flags=(),
    )


def earnings_implied(
    term_rows: Iterable[object],
    earnings_next: object | None,
    *,
    as_of: date,
    effect: date | None = None,
    effects_all: Sequence[date] = (),
    others: Sequence[tuple[date, str, date]] = (),
) -> EarningsImplied:
    """§4.5.3 (ADR-113) — o movimento implícito do resultado é **o do `event_moves`**.

    Repassa a conta de `derive/event_move.py` (ADR-095 revista: excesso de variância
    contra a vol a termo do intervalo seguinte, **1 desvio**), com as mesmas flags de
    ausência (`no_event_bracket`, `no_base_interval`, `no_excess_variance`,
    `shared_bracket`). Mesmo evento, mesma entrada → mesmo número nos dois campos.
    `term_rows` são os `TermRow` da leitura do termo (`maturity`, `t`, `iv_atm` — a ATM
    de `derive/atm.py`, ADR-114). `effect`/`effects_all`/`others` são os do chamador
    para o `event_moves` (sessão de efeito do resultado = sessão seguinte; ver
    `QueryService._effect_session`); sem `effect`, a sessão seguinte a `E` em dia
    útil simples (só para uso fora do `QueryService`).

    Campos: `event_variance` = variância em excesso (adimensional; só existe com a vol
    de base e pode vir ≤ 0 junto de `no_excess_variance`); `implied_event_move_pct` = o
    `implied_move_pct` do `event_moves`; `implied_2s_move_pct` =
    `100·√(event_variance + 2·σ_base²/252)` — o mesmo excesso somado a 2 pregões da vol
    de base, em 1 desvio (antes: `√(2/π)` e `σ1`). Ausentes quando o movimento é `None`.
    Rótulo `LABEL_EVENT_MOVE`: é o que os preços das opções já cobram, **não** uma
    previsão do que vai acontecer.

    §4.5.4: todo resultado à frente é `estimated` + `earnings_estimated`, ainda que o
    lake de hoje o tenha como `actual` — em `as_of` ele não tinha sido entregue.
    """
    day = None if earnings_next is None else _as_date(_field(earnings_next, "date"))
    if day is None or day <= as_of:
        return EarningsImplied(
            date=day,
            kind=None,
            maturity1=None,
            maturity2=None,
            t1=None,
            t2=None,
            iv1_pct=None,
            iv2_pct=None,
            event_variance=None,
            implied_event_move_pct=None,
            implied_2s_move_pct=None,
            flags=(),
        )

    usable = [row for row in term_rows if _as_float(_field(row, "iv_atm")) is not None]
    block, excess = event_move_detail(
        usable,
        day,
        "earnings",
        effect if effect is not None else day + timedelta(days=1),
        effects_all,
        others,
    )
    flags: list[str] = [EARNINGS_ESTIMATED]
    flags.extend(str(flag) for flag in block["flags"])  # type: ignore[union-attr]
    move = _as_float(block["implied_move_pct"])
    base_vol = _as_float(block["base_vol_pct"])
    two_sessions = (
        100.0 * math.sqrt(excess + 2.0 * (base_vol / 100.0) ** 2 / SESSIONS_PER_YEAR)
        if move is not None and excess is not None and base_vol is not None
        else None
    )
    return EarningsImplied(
        date=day,
        kind=ESTIMATED_KIND,
        maturity1=_as_date(block["maturity_1"]),
        maturity2=_as_date(block["maturity_2"]),
        t1=_as_float(block["t1"]),
        t2=_as_float(block["t2"]),
        iv1_pct=_as_float(block["iv1_pct"]),
        iv2_pct=_as_float(block["iv2_pct"]),
        event_variance=excess,
        implied_event_move_pct=move,
        implied_2s_move_pct=two_sessions,
        flags=tuple(dict.fromkeys(flags)),
    )


def rv_snapshot(source: object | None) -> RvSnapshot:
    """§4.5.5 — repassa a RV de 30 do `underlying` sem recalcular nada aqui.

    Os quatro campos já existem na linha do papel (`metrics_stock`/`underlying`:
    `rv_cc_30` e `rv_cc_ex1_30` em % a.a. base 252, `rv_shock_date` e
    `rv_shock_share_pct` em porcento 0–100, ADR-035) e o §4.5.5 pede para **repassar**,
    não para refazer. O que faltar sai `None` — ausência honesta, nunca zero.
    """
    if source is None:
        return RvSnapshot(None, None, None, None)
    return RvSnapshot(
        rv_cc_30=_as_float(_field(source, "rv_cc_30")),
        rv_cc_ex1_30=_as_float(_field(source, "rv_cc_ex1_30")),
        rv_shock_date=_as_date(_field(source, "rv_shock_date")),
        rv_shock_share_pct=_as_float(_field(source, "rv_shock_share_pct")),
    )


def _bars_until(adj: _Bars, as_of: date) -> tuple[list[date], list[float]]:
    """Barras até `as_of` inclusive, em ordem — o corte do §4.5.4, feito uma vez."""
    dates = [day for day in adj.dates if day <= as_of]
    closes = [float(value) for day, value in zip(adj.dates, adj.close, strict=True) if day <= as_of]
    return dates, closes


def _log_returns(closes: Sequence[float]) -> np.ndarray:
    """`r_t = ln(C_t/C_{t−1})` por barra, `nan` na primeira e onde o preço é ≤ 0."""
    values = np.asarray(closes, dtype=np.float64)
    output = np.full(values.size, np.nan, dtype=np.float64)
    if values.size < 2:
        return output
    previous = values[:-1]
    current = values[1:]
    valid = (previous > 0.0) & (current > 0.0)
    output[1:][valid] = np.log(current[valid] / previous[valid])
    return output


def _field(record: object, name: str) -> object:
    """Lê `name` de um mapa ou de um objeto — o chamador pode passar dataclass ou dict."""
    if isinstance(record, Mapping):
        return record.get(name)
    return getattr(record, name, None)


def _as_float(value: object) -> float | None:
    """Número finito ou `None`; `None`/texto vazio/`nan`/`inf` não viram zero."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _as_date(value: object) -> date | None:
    """`date` (ou ISO-8601) → `date`; qualquer outra coisa é ausência, não hoje."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


__all__ = [
    "ACTUAL_KIND",
    "EARNINGS_ESTIMATED",
    "ESTIMATED_KIND",
    "EarningsImplied",
    "EarningsMove",
    "EarningsMoves",
    "FORWARD_WINDOW",
    "HALF_PI_FACTOR",
    "INSUFFICIENT_HISTORY",
    "IV_WINDOW",
    "IvVsRvForward",
    "LABEL_EVENT_MOVE",
    "LABEL_IV_VS_RV",
    "MIN_SESSIONS",
    "NO_EVENT_BRACKET",
    "NO_EVENT_VARIANCE",
    "RECENT_EARNINGS",
    "RETURNS_PER_YEAR",
    "RvSnapshot",
    "SESSIONS_PER_YEAR",
    "earnings_implied",
    "earnings_moves",
    "iv_vs_rv_forward",
    "rv_snapshot",
]
