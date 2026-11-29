"""Carregador do F1c (ADR-059) — I/O via `QueryService`, regra via `derive/f1c.py`.

Três usos, com o que cada um pode mostrar:

- ``status``: **só contagens** (observações maduras por classe, excluídas por
  motivo, sessões pendentes, data estimada do julgamento). Nunca calcula
  ``edge`` (o valor da RV futura não é guardado nesse modo).
- ``judge``: recusa (``SourceFailure`` com ``code/message/hint``) antes da regra
  de parada; quando permitido, calcula o veredito pré-registrado e devolve o
  relatório (o CLI grava em ``data/out/``, fora do git).
- ``inspect``: uma observação (papel, data) com classe, eventos da janela e
  ``edge`` — **só para datas anteriores a ``REGISTRATION_START``** (teste do
  código sobre dado já visto no F1b; nunca evidência da hipótese).

Mesmas convenções do F1b (``metrics/backtest.py``) para a RV futura: mercado da
linha de métrica, fator de escala nas barras anteriores ao evento, gap de
provento excluído (a janela puxa barras para trás). Só muda o prazo: ``N = 30``.
Nada de ``duckdb`` aqui (regra 3 do AGENTS).
"""

from __future__ import annotations

import json
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from b3o.config import Config
from b3o.derive import f1c
from b3o.derive.calendar import trading_sessions
from b3o.derive.corporate_events import dividend_dates, event_factor_series, scale_factors
from b3o.derive.realized import OhlcBar, yang_zhang_vol
from b3o.derive.signal import PREMIUM_CHEAP
from b3o.ingest.errors import SourceError, SourceFailure
from b3o.query.service import QueryService, SpotBar, UnderlyingMetricRow

RV_LOOKBACK_DAYS = 120
"""Dias corridos lidos antes da data (barra-base + pullback do ex-div), como no F1b."""

PRIOR_RICH_PER_SESSION = 0.41
"""Taxa a priori de `premium_rich` elegíveis por sessão, usada só para estimar a
data do julgamento enquanto não há sessão madura (ADR-059, conta registrada lá)."""

REPORTED_CLASSES = (f1c.TESTED_CLASS, f1c.BASE_CLASS, PREMIUM_CHEAP)
"""Classes contadas no status (o `cheap` só como contagem, sem teste)."""


@dataclass(frozen=True, slots=True)
class F1cObservation:
    """Uma `(papel, sessão)` da amostra, com motivo e (só no judge) o desfecho."""

    underlying: str
    refdate: date
    signal_class: str
    reason: str
    valid: bool
    """A RV futura existe (barra no fim da janela + Yang-Zhang sem falha)."""
    iv_atm_30d: float
    rv_fwd: float | None
    """Só preenchido no modo `judge`/`inspect`; `None` no `status`."""
    model_version: int

    @property
    def edge(self) -> float | None:
        """`iv_atm_30d − rv_fwd30` em pontos de vol."""
        return None if self.rv_fwd is None else self.iv_atm_30d - self.rv_fwd


@dataclass
class Collection:
    """O que o lake diz da amostra F1c até a última sessão (contagens + observações)."""

    start: date
    lake_last: date
    observation_sessions: list[date]
    mature_last: date | None
    rows_seen: int = 0
    dropped_no_z: int = 0
    dropped_no_iv: int = 0
    pending: Counter[str] = field(default_factory=Counter)
    """Linhas com z+IV cuja janela ainda não fechou, por classe."""
    by_class_reason: Counter[tuple[str, str]] = field(default_factory=Counter)
    rv_failed: Counter[str] = field(default_factory=Counter)
    model_versions: set[int] = field(default_factory=set)
    observations: list[F1cObservation] = field(default_factory=list)
    earnings_stale_until: date | None = None
    """Maior `estimated` já vencido (≤ última sessão madura): tabela CVM velha."""


def _fail(code: str, message: str, hint: str) -> SourceFailure:
    return SourceFailure(SourceError(code=code, message=message, hint=hint))


def collect(config: Config, *, start: date, with_outcome: bool) -> Collection:
    """Lê o lake e monta a amostra a partir de `start` (sessões `≥ start`)."""
    service = QueryService(Path(config.data_dir))
    lake = service.lake_calendar()
    if not lake:
        raise _fail(
            "lake_missing",
            f"nenhuma partição do COTAHIST em {Path(config.data_dir) / 'raw_cotahist'}",
            "rode `b3o prepare` antes de `b3o f1c`",
        )
    horizon = f1c.HORIZON_SESSIONS
    sessions = [day for day in lake if day >= start]
    mature_index = len(lake) - 1 - horizon
    mature_last = lake[mature_index] if mature_index >= 0 else None
    if mature_last is not None and mature_last < start:
        mature_last = None
    out = Collection(
        start=start,
        lake_last=lake[-1],
        observation_sessions=sessions,
        mature_last=mature_last,
    )
    if not sessions:
        return out

    rows = service.metrics_underlying_rows(start, lake[-1])
    out.rows_seen = len(rows)
    earnings = service.earnings_rows()
    mapped = {row.ticker for row in earnings}
    earnings_sessions = _earnings_sessions(earnings, lake)
    stale = [row.date for row in earnings if row.kind == "estimated" and row.date <= lake[-1]]
    out.earnings_stale_until = max(stale) if stale else None

    events = service.strike_events()
    scale_by_paper = scale_factors(events)
    dividends_by_paper = dividend_dates(events)
    lake_index = {day: index for index, day in enumerate(lake)}
    bars_cache: dict[tuple[str, str], tuple[list[SpotBar], list[date]]] = {}

    for row in rows:
        if row.vrp_z_252 is None:
            out.dropped_no_z += 1
            continue
        if row.iv_atm_30d is None:
            out.dropped_no_iv += 1
            continue
        out.model_versions.add(row.model_version)
        index = lake_index[row.refdate]
        window = lake[index + 1 : index + 1 + horizon]
        if len(window) < horizon:
            out.pending[row.signal_class] += 1
            continue
        reason = f1c.eligibility(
            window,
            mapped=row.underlying in mapped,
            earnings_sessions=earnings_sessions.get(row.underlying, frozenset()),
        )
        out.by_class_reason[(row.signal_class, reason)] += 1
        rv_value: float | None = None
        valid = False
        if reason == f1c.ELIGIBLE:
            rv_value = _rv_forward(
                row, window[-1], lake, scale_by_paper, dividends_by_paper, bars_cache, service
            )
            valid = rv_value is not None
            if not valid:
                out.rv_failed[row.signal_class] += 1
        out.observations.append(
            F1cObservation(
                underlying=row.underlying,
                refdate=row.refdate,
                signal_class=row.signal_class,
                reason=reason,
                valid=valid,
                iv_atm_30d=row.iv_atm_30d,
                rv_fwd=rv_value if with_outcome else None,
                model_version=row.model_version,
            )
        )
    return out


def _earnings_sessions(earnings: Sequence, lake: Sequence[date]) -> dict[str, frozenset[date]]:
    """`actual` da CVM deslocado para o pregão seguinte do lake (folga do ADR-010)."""
    sessions: dict[str, set[date]] = {}
    for row in earnings:
        if row.kind != "actual":
            continue
        index = bisect_right(lake, row.date)
        if index < len(lake):
            sessions.setdefault(row.ticker, set()).add(lake[index])
    return {ticker: frozenset(days) for ticker, days in sessions.items()}


def _rv_forward(
    row: UnderlyingMetricRow,
    window_end: date,
    lake: Sequence[date],
    scale_by_paper: dict[str, dict[date, float]],
    dividends_by_paper: dict[str, frozenset[date]],
    cache: dict[tuple[str, str], tuple[list[SpotBar], list[date]]],
    service: QueryService,
) -> float | None:
    """Yang-Zhang das `N` sessões seguintes (`window = N + 1` barras); `None` se falha."""
    key = (row.underlying, row.underlying_market)
    cached = cache.get(key)
    if cached is None:
        bars = service.spot_bars_in_market(row.underlying, lake[0], lake[-1], row.underlying_market)
        cached = (bars, [bar.refdate for bar in bars])
        cache[key] = cached
    bars, bar_dates = cached
    lo = row.refdate - timedelta(days=RV_LOOKBACK_DAYS)
    window_bars = bars[bisect_left(bar_dates, lo) : bisect_right(bar_dates, window_end)]
    if not window_bars or window_bars[-1].refdate != window_end:
        return None
    dates = [bar.refdate for bar in window_bars]
    adj = event_factor_series(dates, scale_by_paper.get(row.underlying, {}))
    ohlc = [
        OhlcBar(bar.refdate, bar.open, bar.high, bar.low, bar.close, adj[bar.refdate])
        for bar in window_bars
    ]
    outcome = yang_zhang_vol(
        ohlc,
        f1c.HORIZON_SESSIONS + 1,
        ex_div_dates=dividends_by_paper.get(row.underlying, frozenset()),
    )
    return outcome.value


def _tested(collection: Collection) -> list[tuple[str, date]]:
    """`(papel, sessão)` dos `premium_rich` elegíveis e válidos (só contagem)."""
    return [
        (obs.underlying, obs.refdate)
        for obs in collection.observations
        if obs.signal_class == f1c.TESTED_CLASS and obs.reason == f1c.ELIGIBLE and obs.valid
    ]


def _episodes(collection: Collection) -> int:
    index = {day: i for i, day in enumerate(collection.observation_sessions)}
    return f1c.count_episodes(_tested(collection), index)


def _estimated_judgment(collection: Collection) -> tuple[date, str]:
    """Data estimada em que o `judge` passa a ser permitido (só contagem)."""
    mature_sessions = [
        day
        for day in collection.observation_sessions
        if collection.mature_last is not None and day <= collection.mature_last
    ]
    valid = len(_tested(collection))
    if mature_sessions and valid > 0:
        rate = valid / len(mature_sessions)
        basis = f"taxa medida {rate:.3f}/sessão em {len(mature_sessions)} sessões maduras"
    else:
        rate = PRIOR_RICH_PER_SESSION
        basis = f"taxa a priori {rate:.2f}/sessão (ADR-059; nenhuma sessão madura)"
    needed = max(f1c.N_MIN / rate, f1c.MIN_SPAN_SESSIONS)
    obs_sessions = int(-(-needed // 1))  # teto
    future = trading_sessions(
        collection.start,
        collection.start + timedelta(days=4000),
        collection.observation_sessions,
    )
    target_index = obs_sessions - 1 + f1c.HORIZON_SESSIONS
    cap = list(trading_sessions(collection.start, f1c.DEADLINE_OBS_SESSION, ()))
    deadline_judgment = future[min(len(cap) - 1 + f1c.HORIZON_SESSIONS, len(future) - 1)]
    if target_index >= len(future) or future[target_index] > deadline_judgment:
        return deadline_judgment, basis + " · prazo final (DEADLINE_OBS_SESSION + 30)"
    return future[target_index], basis


def status_lines(config: Config, *, start: date = f1c.REGISTRATION_START) -> list[str]:
    """Resumo de contagens — **sem acerto, sem mediana, sem edge**."""
    collection = collect(config, start=start, with_outcome=False)
    cutoff = f1c.cutoff_session(
        collection.observation_sessions,
        _tested(collection),
        collection.mature_last,
    )
    lines = [
        f"f1c        registro {f1c.REGISTRATION_DATE} · amostra desde {collection.start}"
        + ("" if start == f1c.REGISTRATION_START else "  [START SOBRESCRITO: teste de código]"),
        f"f1c        lake até {collection.lake_last} · sessões de observação "
        f"{len(collection.observation_sessions)} · última madura "
        f"{collection.mature_last or '—'} (janela de {f1c.HORIZON_SESSIONS} sessões)",
        f"f1c        linhas lidas {collection.rows_seen} · sem z {collection.dropped_no_z} · "
        f"sem IV {collection.dropped_no_iv} · model_version "
        f"{','.join(str(v) for v in sorted(collection.model_versions)) or '—'}",
    ]
    reasons = f1c.REASONS
    for label in REPORTED_CLASSES:
        parts = " · ".join(
            f"{reason} {collection.by_class_reason[(label, reason)]}" for reason in reasons
        )
        valid = sum(
            1
            for obs in collection.observations
            if obs.signal_class == label and obs.reason == f1c.ELIGIBLE and obs.valid
        )
        lines.append(
            f"  {label:<14} maduras: {parts} · elegíveis válidas {valid} · "
            f"RV falhou {collection.rv_failed[label]} · pendentes {collection.pending[label]}"
        )
    lines.append(
        f"f1c        regra de parada: {f1c.TESTED_CLASS} elegíveis válidas "
        f"{len(_tested(collection))}/{f1c.N_MIN} · episódios "
        f"{_episodes(collection)}/{f1c.MIN_EPISODES} · sessões de observação "
        f"≥ {f1c.MIN_SPAN_SESSIONS} (prazo {f1c.DEADLINE_OBS_SESSION})"
    )
    if cutoff.ready:
        lines.append(f"f1c        judge PERMITIDO: D* = {cutoff.session} ({cutoff.reason})")
    else:
        when, basis = _estimated_judgment(collection)
        lines.append(f"f1c        judge ainda não permitido · data estimada {when} ({basis})")
    lines.append("f1c        (status não mostra acerto nem mediana — ADR-059)")
    return lines


@dataclass
class Judgment:
    """Veredito do F1c pronto para serializar (Markdown + JSON)."""

    markdown: str
    payload: dict[str, object]
    summary: list[str]


def judge(config: Config) -> Judgment:
    """Julga a hipótese pelo pré-registro; recusa antes da regra de parada."""
    collection = collect(config, start=f1c.REGISTRATION_START, with_outcome=True)
    cutoff = f1c.cutoff_session(
        collection.observation_sessions,
        _tested(collection),
        collection.mature_last,
    )
    if not cutoff.ready or cutoff.session is None:
        raise _fail(
            "f1c_not_ready",
            f"regra de parada não satisfeita: {len(_tested(collection))}/{f1c.N_MIN} "
            f"{f1c.TESTED_CLASS} elegíveis válidas, {_episodes(collection)}/"
            f"{f1c.MIN_EPISODES} episódios; sessões de observação "
            f"{len(collection.observation_sessions)}, "
            f"última madura {collection.mature_last or '—'}",
            "o julgamento só roda quando a regra do ADR-059 fecha; "
            "use `b3o f1c status` (só contagens) até lá",
        )
    sample = [obs for obs in collection.observations if obs.refdate <= cutoff.session]
    versions = sorted({obs.model_version for obs in sample})
    if len(versions) != 1 or versions[0] != config.model_version:
        raise _fail(
            "model_version_mismatch",
            f"amostra com model_version {versions}; config {config.model_version}",
            "recalcule o histórico inteiro (`b3o metrics --backfill`) com o modelo "
            "vigente e rode o judge de novo — nunca misturar modelos (regra 6)",
        )
    if collection.earnings_stale_until is not None:
        raise _fail(
            "earnings_stale",
            f"calendário CVM com `estimated` vencido em {collection.earnings_stale_until}",
            "rode `b3o prepare` (a CVM precisa estar atualizada até o fim da última janela)",
        )

    tested = [
        obs
        for obs in sample
        if obs.signal_class == f1c.TESTED_CLASS and obs.reason == f1c.ELIGIBLE and obs.valid
    ]
    base = [
        obs
        for obs in sample
        if obs.signal_class == f1c.BASE_CLASS and obs.reason == f1c.ELIGIBLE and obs.valid
    ]
    tested_stats = f1c.edge_stats([obs.edge for obs in tested if obs.edge is not None])
    base_stats = f1c.edge_stats([obs.edge for obs in base if obs.edge is not None])
    base_all = [
        obs.edge
        for obs in sample
        if obs.signal_class == f1c.BASE_CLASS and obs.valid and obs.edge is not None
    ]
    session_index = {day: i for i, day in enumerate(collection.observation_sessions)}
    episodes = f1c.count_episodes([(obs.underlying, obs.refdate) for obs in tested], session_index)
    criteria = f1c.verdict(tested_stats, base_stats, episodes)
    passed = all(item.passed for item in criteria)
    blocks = _blocks(tested, collection.observation_sessions)
    payload: dict[str, object] = {
        "adr": "ADR-059",
        "registration_date": f1c.REGISTRATION_DATE.isoformat(),
        "start": f1c.REGISTRATION_START.isoformat(),
        "cutoff_session": cutoff.session.isoformat(),
        "cutoff_reason": cutoff.reason,
        "lake_last": collection.lake_last.isoformat(),
        "model_version": versions[0],
        "horizon_sessions": f1c.HORIZON_SESSIONS,
        "tested": _stats_dict(tested_stats),
        "base_eligible": _stats_dict(base_stats),
        "base_all_descriptive": _stats_dict(f1c.edge_stats(base_all)),
        "criteria": [
            {"name": c.name, "measured": c.measured, "required": c.required, "passed": c.passed}
            for c in criteria
        ],
        "verdict": "PASSA" if passed else "NÃO PASSA",
        "episodes": episodes,
        "distinct_sessions": len({obs.refdate for obs in tested}),
        "distinct_papers": len({obs.underlying for obs in tested}),
        "blocks": blocks,
        "by_class_reason": {
            f"{label}|{reason}": count
            for (label, reason), count in sorted(
                Counter((obs.signal_class, obs.reason) for obs in sample).items()
            )
        },
    }
    summary = [
        f"f1c judge  D* {cutoff.session} ({cutoff.reason}) · mv {versions[0]} · "
        f"{f1c.TESTED_CLASS} n={tested_stats.n} · base none elegível n={base_stats.n}",
        *(
            f"  {c.name}: medido {_fmt(c.measured)} exigido {c.required} → "
            f"{'passa' if c.passed else 'não passa'}"
            for c in criteria
        ),
        f"  veredito: {'PASSA' if passed else 'NÃO PASSA'} "
        "(passar só autoriza o dono a decidir; não libera F2+)",
    ]
    return Judgment(_render(payload), payload, summary)


def _blocks(tested: Sequence[F1cObservation], sessions: Sequence[date]) -> list[dict[str, object]]:
    """Blocos de 30 sessões sem sobreposição (leitura da dependência entre janelas)."""
    index = {day: i for i, day in enumerate(sessions)}
    grouped: dict[int, list[float]] = {}
    for obs in tested:
        if obs.edge is None:
            continue
        grouped.setdefault(index[obs.refdate] // f1c.HORIZON_SESSIONS, []).append(obs.edge)
    out: list[dict[str, object]] = []
    for block, edges in sorted(grouped.items()):
        stats = f1c.edge_stats(edges)
        first = sessions[block * f1c.HORIZON_SESSIONS]
        out.append(
            {
                "block": block,
                "first_session": first.isoformat(),
                "n": stats.n,
                "edge_pos_pct": stats.edge_pos_pct,
                "median": stats.median,
            }
        )
    return out


def _stats_dict(stats: f1c.Stats) -> dict[str, object]:
    return {
        "n": stats.n,
        "edge_pos_pct": stats.edge_pos_pct,
        "median": stats.median,
        "p10": stats.p10,
        "p90": stats.p90,
    }


def _fmt(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _render(payload: dict[str, object]) -> str:
    """Relatório Markdown do julgamento (`data/out/f1c-julgamento.md`, fora do git)."""
    criteria = payload["criteria"]
    assert isinstance(criteria, list)
    lines = [
        "# F1c — julgamento da hipótese pré-registrada (ADR-059)\n",
        f"- Registro: {payload['registration_date']} · amostra de {payload['start']} "
        f"até D* = {payload['cutoff_session']} ({payload['cutoff_reason']})",
        f"- Lake até {payload['lake_last']} · `model_version` {payload['model_version']} · "
        f"horizonte {payload['horizon_sessions']} sessões",
        f"- Sessões distintas com `premium_rich` elegível: {payload['distinct_sessions']} · "
        f"papéis distintos: {payload['distinct_papers']}",
        "",
        "| Critério | Medido | Exigido | Veredito |",
        "|---|---:|---|---|",
    ]
    for item in criteria:
        lines.append(
            f"| {item['name']} | {_fmt(item['measured'])} | {item['required']} | "
            f"{'passa' if item['passed'] else 'não passa'} |"
        )
    lines += [
        f"| **todos** | — | — | **{payload['verdict']}** |",
        "",
        "Passar **não** libera F2+: só autoriza o dono a decidir. Não passar encerra a "
        "hipótese. As janelas de 30 sessões se sobrepõem; a tabela de blocos abaixo é "
        "leitura, não critério.",
        "",
        "```json",
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        "```",
        "",
    ]
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class Inspection:
    """Uma observação examinada (teste do código em dado já visto)."""

    lines: list[str]


def inspect(config: Config, ticker: str, refdate: date) -> Inspection:
    """Uma observação com classe, eventos e `edge` — só antes de `REGISTRATION_START`."""
    if refdate >= f1c.REGISTRATION_START:
        raise _fail(
            "f1c_blind",
            f"{refdate} é da amostra cega do F1c (≥ {f1c.REGISTRATION_START})",
            "inspect só serve para testar o código em dado anterior ao registro",
        )
    service = QueryService(Path(config.data_dir))
    # Só o lake anterior ao registro: a RV futura do inspect não entra na amostra cega.
    lake = [day for day in service.lake_calendar() if day < f1c.REGISTRATION_START]
    if refdate not in lake:
        raise _fail("no_session", f"{refdate} não é sessão do lake", "escolha um pregão")
    index = lake.index(refdate)
    window = lake[index + 1 : index + 1 + f1c.HORIZON_SESSIONS]
    rows = [
        row
        for row in service.metrics_underlying_rows(refdate, refdate)
        if row.underlying == ticker.upper()
    ]
    if not rows:
        raise _fail("not_found", f"{ticker} sem linha em {refdate}", "confira o papel")
    row = rows[0]
    earnings = service.earnings_rows()
    mapped = {item.ticker for item in earnings}
    sessions = _earnings_sessions(earnings, lake).get(row.underlying, frozenset())
    in_window = sorted(day for day in sessions if day in set(window))
    reason = (
        f1c.eligibility(window, mapped=row.underlying in mapped, earnings_sessions=sessions)
        if len(window) == f1c.HORIZON_SESSIONS
        else "pending"
    )
    events = service.strike_events()
    rv = (
        _rv_forward(
            row, window[-1], lake, scale_factors(events), dividend_dates(events), {}, service
        )
        if len(window) == f1c.HORIZON_SESSIONS
        else None
    )
    edge = None if rv is None or row.iv_atm_30d is None else row.iv_atm_30d - rv
    return Inspection(
        [
            "f1c inspect  [TESTE DE CÓDIGO — dado anterior ao registro, não é evidência]",
            f"  {row.underlying} {refdate} classe={row.signal_class} mv={row.model_version} "
            f"mercado={row.underlying_market}",
            f"  janela ({refdate}, {window[-1] if window else '—'}] "
            f"{len(window)} sessões · mapeado={row.underlying in mapped} · "
            f"resultado na janela={[d.isoformat() for d in in_window]} · motivo={reason}",
            f"  iv_atm_30d={row.iv_atm_30d!r} rv_fwd30={rv!r} edge={edge!r}",
        ]
    )


__all__ = [
    "Collection",
    "F1cObservation",
    "Inspection",
    "Judgment",
    "collect",
    "inspect",
    "judge",
    "status_lines",
]
