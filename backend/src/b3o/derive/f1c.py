"""F1c — teste fora da amostra, pré-registrado (ADR-059) — PURO.

Hipótese (ADR-034 item 3, pré-registrada no ADR-059 **antes** de qualquer dado):
o ``premium_rich`` antecipa RV abaixo da IV quando **não há evento binário
agendado** na janela à frente. Este módulo fixa as constantes do registro, a
regra de elegibilidade, a regra de parada e o veredito. Nada aqui lê o lake:
o carregador (``metrics/f1c.py``) resolve as datas de evento e a RV futura.

Pré-registro (NÃO otimizar — P-L; mudar qualquer número abaixo depois de
2026-11-30 invalida o teste):

- amostra: sessões ``≥ REGISTRATION_START`` cujas ``HORIZON_SESSIONS`` sessões
  seguintes já estão no lake;
- desfecho: ``edge = iv_atm_30d(t) − rv_fwd30(t)``, com ``rv_fwd30`` = Yang-Zhang
  das 30 sessões seguintes (prazo casado com os 30 dias úteis da IV — regra do
  ADR-034 item 5);
- evento na janela: resultado da CVM (``actual``, deslocado para o pregão
  seguinte — folga do ADR-010) em ``(t, t+30]``, ou sessão da lista fechada
  ``MARKET_EVENT_SESSIONS`` em ``(t, t+30]``; papel sem calendário
  (``earnings_unmapped``) sai com motivo, nunca vira "sem evento";
- classe testada: ``premium_rich`` elegível; base: ``none`` elegível nas mesmas
  sessões (mesmo filtro); ``premium_cheap`` **não** é testado;
- critérios: os quatro do F1b sem mudança (``n ≥ 50``, acerto ≥ 55%, mediana de
  ``edge ≥ +1,0``, acerto ≥ base + 5 p.p.) e ``≥ MIN_EPISODES`` episódios
  independentes (sobreposição das janelas);
- regra de parada: ver ``cutoff_session``.

Zero I/O: datetime/statistics/dataclasses/math apenas.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from b3o.derive.signal import NONE, PREMIUM_RICH

REGISTRATION_DATE = date(2026, 11, 28)
"""Data do registro (ADR-059). O lake terminava em 2026-11-27."""

REGISTRATION_START = date(2026, 11, 30)
"""Primeira sessão da amostra: o primeiro pregão depois do registro."""

HORIZON_SESSIONS = 30
"""N do ADR-034 item 5: IV de 30 dias úteis contra a RV das 30 sessões seguintes."""

TESTED_CLASS = PREMIUM_RICH
"""Única classe com veredito. `premium_cheap` não entra (ADR-059)."""

BASE_CLASS = NONE
"""Base de comparação: `none` elegível (mesmo filtro de evento), mesmas sessões."""

N_MIN = 50
"""Observações `premium_rich` elegíveis e válidas exigidas (o `n ≥ 50` do F1b)."""

MIN_EPISODES = 10
"""Episódios independentes exigidos (ADR-059). Episódio = sequência de observações
do MESMO papel em que cada uma dista ≤ `HORIZON_SESSIONS` sessões da anterior; dois
episódios do mesmo papel têm janelas de RV sem sobreposição. É a defesa contra
julgar 50 observações que são, na prática, 3 janelas."""

MIN_SPAN_SESSIONS = 120
"""Sessões de observação (desde `REGISTRATION_START`) exigidas: 4 janelas de 30
pregões sem sobreposição — o julgamento não sai de um aglomerado de semanas."""

DEADLINE_OBS_SESSION = date(2028, 5, 31)
"""Última sessão de observação admitida. Se a regra principal não fechar até aqui,
julga-se com o que houver (e `n`/episódios abaixo do mínimo não passam)."""

HIT_MIN_PCT = 55.0
"""Acerto mínimo, em % (igual ao F1b)."""

MEDIAN_MIN = 1.0
"""Mediana mínima de `edge`, em pontos de vol (igual ao F1b)."""

MARGIN_PP = 5.0
"""Margem mínima sobre a base `none` elegível, em p.p. (igual ao F1b)."""

MARKET_EVENT_SESSIONS: tuple[date, ...] = ()
"""Lista FECHADA de eventos de mercado agendados (sessão afetada), escrita no
registro. Vazia de propósito: não há eleição nacional antes de 2030 (a próxima é
em 2030-10-06, depois do `DEADLINE_OBS_SESSION`); eleição municipal e reunião de
Copom/FOMC ficam fora (ADR-059). Não se acrescenta data depois do registro."""

ELIGIBLE = "eligible"
EXCLUDED_UNMAPPED = "earnings_unmapped"
EXCLUDED_EARNINGS = "earnings_in_window"
EXCLUDED_MARKET_EVENT = "market_event_in_window"
REASONS: tuple[str, ...] = (
    ELIGIBLE,
    EXCLUDED_EARNINGS,
    EXCLUDED_MARKET_EVENT,
    EXCLUDED_UNMAPPED,
)


def eligibility(
    window: Sequence[date],
    *,
    mapped: bool,
    earnings_sessions: frozenset[date] | set[date],
    market_events: Sequence[date] = MARKET_EVENT_SESSIONS,
) -> str:
    """Motivo da observação: `eligible` ou o primeiro motivo de exclusão.

    `window` são as sessões ``(t, t+N]`` do calendário do lake. A ordem dos
    motivos é fixa: sem mapa → resultado na janela → evento de mercado.
    """
    if not mapped:
        return EXCLUDED_UNMAPPED
    window_set = set(window)
    if any(session in window_set for session in earnings_sessions):
        return EXCLUDED_EARNINGS
    if any(session in window_set for session in market_events):
        return EXCLUDED_MARKET_EVENT
    return ELIGIBLE


def count_episodes(tested: Sequence[tuple[str, date]], session_index: dict[date, int]) -> int:
    """Episódios independentes (ver `MIN_EPISODES`) entre as observações `(papel, sessão)`."""
    episodes = 0
    last: dict[str, int] = {}
    for paper, session in sorted(tested):
        position = session_index[session]
        if paper not in last or position - last[paper] > HORIZON_SESSIONS:
            episodes += 1
        last[paper] = position
    return episodes


@dataclass(frozen=True, slots=True)
class Cutoff:
    """Resultado da regra de parada (sem olhar desfecho: só contagens)."""

    session: date | None
    """Última sessão de observação do julgamento (`D*`); `None` = ainda não há."""
    reason: str
    """`n_episodes_span` (regra principal), `deadline` ou `not_ready`."""
    ready: bool
    """`True` quando `D*` existe e a janela dele já amadureceu no lake."""


def cutoff_session(
    observation_sessions: Sequence[date],
    tested: Sequence[tuple[str, date]],
    mature_last: date | None,
) -> Cutoff:
    """Regra de parada do ADR-059 — determinística, independe de quando se roda.

    ``observation_sessions``: sessões do lake ``≥ REGISTRATION_START`` (ordem).
    ``tested``: `(papel, sessão)` dos `premium_rich` elegíveis e válidos em
    sessões **maduras**. ``mature_last``: última sessão cuja janela já fechou.

    ``D*`` é a **primeira** sessão em que, no acumulado até ela, há ``≥ N_MIN``
    observações, ``≥ MIN_EPISODES`` episódios **e** ``≥ MIN_SPAN_SESSIONS``
    sessões de observação. Se isso não acontece até ``DEADLINE_OBS_SESSION``,
    ``D*`` é a última sessão de observação ``≤`` o prazo (julgada quando o lake
    já tiver passado do prazo). O julgamento usa só observações com
    ``refdate ≤ D*`` — rodar mais tarde não muda a amostra.
    """
    admitted = [day for day in observation_sessions if day <= DEADLINE_OBS_SESSION]
    index = {day: position for position, day in enumerate(observation_sessions)}
    by_session: dict[date, list[str]] = {}
    for paper, session in tested:
        by_session.setdefault(session, []).append(paper)
    cumulative = 0
    episodes = 0
    last: dict[str, int] = {}
    for position, session in enumerate(admitted, start=1):
        if mature_last is None or session > mature_last:
            return Cutoff(None, "not_ready", False)
        for paper in sorted(by_session.get(session, ())):
            cumulative += 1
            if paper not in last or index[session] - last[paper] > HORIZON_SESSIONS:
                episodes += 1
            last[paper] = index[session]
        if cumulative >= N_MIN and episodes >= MIN_EPISODES and position >= MIN_SPAN_SESSIONS:
            return Cutoff(session, "n_episodes_span", True)
    # Todas as sessões admitidas já amadureceram e a regra principal não fechou:
    # só se julga pelo prazo quando o lake já passou do `DEADLINE_OBS_SESSION`.
    if admitted and len(admitted) < len(observation_sessions):
        return Cutoff(admitted[-1], "deadline", True)
    return Cutoff(None, "not_ready", False)


@dataclass(frozen=True, slots=True)
class Stats:
    """Estatística de `edge` (pontos de vol) de um conjunto de observações."""

    n: int
    edge_pos_pct: float | None
    median: float | None
    p10: float | None
    p90: float | None


def edge_stats(edges: Sequence[float]) -> Stats:
    """n, % com `edge > 0`, mediana e P10/P90 (interpolação linear, igual ao F1b)."""
    n = len(edges)
    if n == 0:
        return Stats(0, None, None, None, None)
    ordered = sorted(edges)
    return Stats(
        n=n,
        edge_pos_pct=100.0 * sum(1 for value in edges if value > 0.0) / n,
        median=statistics.median(edges),
        p10=_percentile(ordered, 0.10),
        p90=_percentile(ordered, 0.90),
    )


@dataclass(frozen=True, slots=True)
class Criterion:
    """Um critério pré-registrado, com o medido e o veredito mecânico."""

    name: str
    measured: float | None
    required: str
    passed: bool


def verdict(tested: Stats, base: Stats, episodes: int) -> tuple[Criterion, ...]:
    """Os quatro critérios do F1b + episódios independentes (ADR-059)."""
    hit = tested.edge_pos_pct
    base_hit = base.edge_pos_pct
    margin = hit - base_hit if hit is not None and base_hit is not None else None
    return (
        Criterion("n", float(tested.n), f"≥ {N_MIN}", tested.n >= N_MIN),
        Criterion(
            "episódios independentes",
            float(episodes),
            f"≥ {MIN_EPISODES}",
            episodes >= MIN_EPISODES,
        ),
        Criterion("acerto", hit, f"≥ {HIT_MIN_PCT:.0f}%", hit is not None and hit >= HIT_MIN_PCT),
        Criterion(
            "mediana",
            tested.median,
            f"≥ +{MEDIAN_MIN:.1f}",
            tested.median is not None and tested.median >= MEDIAN_MIN,
        ),
        Criterion(
            "margem vs none elegível",
            margin,
            f"≥ +{MARGIN_PP:.0f} p.p.",
            margin is not None and margin >= MARGIN_PP,
        ),
    )


def _percentile(ordered: Sequence[float], q: float) -> float:
    """Percentil por interpolação linear entre ranks vizinhos (convenção do F1b)."""
    position = (len(ordered) - 1) * q
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


__all__ = [
    "BASE_CLASS",
    "DEADLINE_OBS_SESSION",
    "ELIGIBLE",
    "EXCLUDED_EARNINGS",
    "EXCLUDED_MARKET_EVENT",
    "EXCLUDED_UNMAPPED",
    "HIT_MIN_PCT",
    "HORIZON_SESSIONS",
    "MARGIN_PP",
    "MARKET_EVENT_SESSIONS",
    "MEDIAN_MIN",
    "MIN_EPISODES",
    "MIN_SPAN_SESSIONS",
    "N_MIN",
    "REASONS",
    "REGISTRATION_DATE",
    "REGISTRATION_START",
    "TESTED_CLASS",
    "Criterion",
    "Cutoff",
    "Stats",
    "count_episodes",
    "cutoff_session",
    "edge_stats",
    "eligibility",
    "verdict",
]
