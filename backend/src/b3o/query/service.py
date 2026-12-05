"""`QueryService` (F0.12): a **única** camada de consulta do lake.

Nasce com `health()` — as outras funções da spec §7 entram em F2/F3 — e com o
mínimo que o `prepare` precisa ler de forma honesta (`lake_calendar`,
`counts_by_date`, `spot_tickers`). A Onda F acrescenta as **leituras tipadas** que
o pipeline de métricas consome: `options_on`, `spot_bars`, `rates_curve`,
`strike_events`, `earnings_rows`, `open_interest_on` e `series_history`. DuckDB é
permitido **aqui e em `store/`**: qualquer outra query no projeto é bug de
arquitetura (teste verde).

Armadilha do DuckDB medida em 22/11/2026: com **mais de um** `read_parquet(?)`
na mesma consulta, o binding posicional entrega a primeira lista de caminhos a
todas as ocorrências (a CTE de `legs` recebia o Parquet do COTAHIST). Quem lê
duas tabelas usa `_fetch_named` com `$nome` — continua parametrizado e sem
caminho em f-string.

Regras que o `health` respeita:

- **a data de referência vem do arquivo** (P-C): `last_session` é a maior data
  presente no lake e `age_sessions` é contado no **calendário do próprio lake**
  — é a distância, em pregões, entre o que o `ingest_state` diz ter carregado e
  o que o lake de fato tem. Relógio não entra aqui; o carimbo de parede
  (`now_wall_clock_informative`) é acrescentado pela CLI, que é a borda;
- **nada de zero silencioso**: todo item que não pôde ser lido vira
  `{"error": {code, message, hint}}` **naquele item**. Zero, lista vazia e
  `None` só aparecem quando são a verdade;
- `counts_by_market` e `last_error` moram no `prepare_state.json` (sidecar):
  o `ingest_state.json` da Onda B é um schema fechado e recusa chave nova —
  ADR-012 registra o desvio e o dia em que ele volta para dentro do state;
- `skipped_lines` vem do `ingest_state` (ADR-007: linha torta se conta).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import math
import os
import re
import threading
import uuid
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path

import duckdb
import yaml

from b3o.config import load_cost_config
from b3o.derive.adjust import CashEvent, ScaleEvent, adjust_bars
from b3o.derive.calendar import business_days, trading_sessions
from b3o.derive.conventions import (
    RATE_SOURCE_PRIORITY,
    SESSIONS_PER_YEAR,
    log_df_interp_or_none,
)
from b3o.derive.corporate_events import dividend_dates, event_factor_series, scale_factors
from b3o.derive.cost import CostBreakdown, CostConfig, CostInput, round_trip_cost
from b3o.derive.dist import implied_div_pv
from b3o.derive.dividends import declared_ahead, dividend_ttm, projected
from b3o.derive.dividends import published_on as _published_on
from b3o.derive.entry_sheet import du as entry_du
from b3o.derive.entry_sheet import (
    entry_price_brl as sheet_entry_price,
)
from b3o.derive.entry_sheet import entry_sheet_values, merge_flags, sheet_cost
from b3o.derive.event_move import event_move_block
from b3o.derive.filters import (
    FilterDefinitionError as _FilterDefinitionError,
)
from b3o.derive.filters import (
    definition_level as _filter_definition_level,
)
from b3o.derive.filters import (
    evaluate as _filter_evaluate,
)
from b3o.derive.filters import (
    needed_groups as _filter_needed_groups,
)
from b3o.derive.filters import (
    paper_context as _filter_paper_context,
)
from b3o.derive.filters import (
    parse_definition as _filter_parse_definition,
)
from b3o.derive.filters import (
    series_context as _filter_series_context,
)
from b3o.derive.iv_site import iv_site
from b3o.derive.liquidity import DAYS_WINDOW, VOLUME_MIN_CENTS, liquidity_tier
from b3o.derive.position import (
    aggregate_greeks,
    derive_kind,
    marked_pnl,
    payoff_snapshot,
    position_flags,
)
from b3o.derive.probability import p_itm_rn
from b3o.derive.realized import (
    DEFAULT_GAP_THRESHOLD,
    SHOCK_SHARE_MIN,
    OhlcBar,
    dominant_day,
    flag_unexplained,
)
from b3o.derive.relative import combine as combine_relative
from b3o.derive.relative import iv_rel_bova
from b3o.derive.sector import code_of_ticker, sector_block, sector_medians
from b3o.derive.sensitivity import SENSITIVITY_THRESHOLD_PTS, iv_forward_sensitivity_pts
from b3o.derive.stats import median_sorted, spread_pct_cents
from b3o.derive.structure import PayoffPoint, StructureLeg, StructureResult, evaluate
from b3o.derive.term_atm import SmileSeries, atm_by_maturity
from b3o.derive.vol_context import (
    earnings_implied,
    earnings_moves,
    iv_vs_rv_forward,
    rv_snapshot,
)
from b3o.derive.vrp import percentile_inclusive
from b3o.fsutil import replace_file
from b3o.ingest.corporate_actions import (
    CASH_KINDS,
    read_corporate_actions,
)
from b3o.ingest.corporate_actions import (
    PART_FILE as CORPORATE_ACTIONS_FILE,
)
from b3o.ingest.corporate_actions import (
    TABLE_DIR as CORPORATE_ACTIONS_DIR,
)
from b3o.ingest.earnings import estimated_date as estimated_earnings_date
from b3o.ingest.errors import SourceError, SourceFailure
from b3o.ingest.parse import KEPT_MARKETS
from b3o.ingest.sector import STALE_DAYS as SECTOR_STALE_DAYS
from b3o.ingest.sector import read_sector_map
from b3o.ingest.sector import read_state as read_sector_state
from b3o.journal import (
    DecisionOpen,
    JournalStore,
    PositionLegRecord,
    PositionOpen,
    PositionRecord,
    PredictionRecord,
    SavedFilterRecord,
)
from b3o.prediction import METRIC_SPECS
from b3o.store.lake import cotahist_partition_path
from b3o.store.state import MODEL_VERSION, IngestState, load_ingest_state
from b3o.store.stock import (
    STOCK_VERSION,
    metrics_stock_state,
    read_fx,
    read_lending,
    read_metrics_stock,
)

log = logging.getLogger(__name__)

PREPARE_STATE_FILE = "prepare_state.json"
"""Sidecar do `prepare` (diagnóstico que o `ingest_state` congelado não aceita)."""

PREPARE_STATE_VERSION = 1

_HINT_DATA_DIR = "confira B3_DATA_DIR (no container é /data) e se o lake já rodou b3o prepare"
_HINT_PREPARE = "rode `b3o prepare` para popular o lake antes de consultar"

LATE_OI_LOOKBACK_SESSIONS = 21
"""Janela da fonte do OI (BDI `limitDate = D-21`): fora dela a sessão não é sondada.

É o `limitDate` medido no F18.0 e o mesmo recorte de `OI_WINDOW_SESSIONS` do
`prepare` (a fonte guarda 20 sessões com dado). A sessão pendente é procurada
**dentro do calendário do lake**, nunca pelo relógio (ADR-105).
"""

IV_ATM_COVERAGE_LOW_PCT = 10.0
"""Piso declarado da cobertura de `iv_atm_30d` por sessão (Fase 0 do plano de cobertura).

**Antes da Fase A (modelo 8, medido em 02/12/2026 nas 729 sessões de 2024–2026):**
`iv_atm_30d` tinha mínimo 5, mediana 31 e máximo 78 papéis por sessão; **74
sessões tinham ≤ 10 papéis** com IV. O penhasco era **7/171 = 4,1 %**
(2026-12-01) contra **57/169 = 33,7 %** no pregão anterior (2026-11-30).
O piso de **10 %** foi declarado sobre essa medição — acima do penhasco com folga
e abaixo da mediana histórica (~18 %) — e **não foi reajustado** depois.

**Depois do modelo 9 (backfill integral, 545 s):** mediana **84**, mínimo **40**
(2025-03-10, 40/150), máximo 127, **zero** sessões com ≤ 10; 01/12 **46/171 =
26,9 %**, 30/11 **111/169 = 65,7 %**, 2025-12-02 **58/164 = 35,4 %**. Nenhuma
sessão histórica aciona a flag hoje; ela continua como guarda para o degrau do
calendário, e quantas sessões caem abaixo é **consequência** da medição, não
critério (P-L).
"""

_POSITION_KEYS = frozenset(
    {"client_position_id", "underlying", "date", "notes", "capital_limit_brl", "legs", "prediction"}
)
_PREDICTION_KEYS = frozenset({"metric", "operator", "value", "horizon_sessions", "evaluate_on"})
_PREDICTION_OPERATORS = frozenset({"<", "<=", ">", ">="})
MAX_PREDICTION_HORIZON_SESSIONS = 252
_JOURNAL_KEYS = frozenset(
    {"client_decision_id", "underlying", "date", "decision_type", "context", "notes", "prediction"}
)
_DECISION_TYPES = frozenset({"no_entry", "entry", "exit", "hold", "watch", "other"})

_FILTER_SAVE_KEYS = frozenset({"name", "definition"})
"""Campos aceitos no corpo de `POST /api/filters` e da tool `filter_save`."""


def _filter_echo(
    context: Mapping[str, object], conditions: Sequence[object]
) -> dict[str, object]:
    """`filter_values`: eco dos campos da definição com o valor **publicado**.

    Data vira ISO e o float já está arredondado (o contexto é construído com
    `rounded_public`); nenhum número é recalculado aqui.
    """
    from b3o.api.serialize import jsonable

    values: dict[str, object] = {}
    for condition in conditions:
        field = str(condition.field)
        values[field] = jsonable(context.get(field))
    return values



def _bad_request(message: str) -> SourceFailure:
    return SourceFailure(
        SourceError(
            code="bad_request",
            message=message,
            hint="confira o contrato docs/contratos/f6.md",
        )
    )


def _body_date(value: object, name: str) -> date | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        raise _bad_request(f"{name} precisa ser uma data, não um datetime")
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        try:
            return dt.date.fromisoformat(value.strip())
        except ValueError as exc:
            raise _bad_request(f"{name} inválido ({value!r}): esperado AAAA-MM-DD") from exc
    raise _bad_request(f"{name} precisa ser texto ISO AAAA-MM-DD ou null")


def _optional_nonnegative(value: object, name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _bad_request(f"{name} precisa ser número ou null")
    try:
        number = float(value)
    except OverflowError as exc:
        raise _bad_request(f"{name} inválido ({value!r})") from exc
    if not math.isfinite(number) or number < 0:
        raise _bad_request(f"{name} inválido ({value!r})")
    return number


def _position_prediction(
    value: object,
    opened_session: date,
    known_sessions: Sequence[date],
) -> PredictionRecord | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise _bad_request("prediction precisa ser um objeto ou null")
    unknown = sorted(str(key) for key in value if str(key) not in _PREDICTION_KEYS)
    if unknown:
        raise _bad_request(f"campos desconhecidos na previsão: {unknown}")
    metric = value.get("metric")
    operator = value.get("operator")
    threshold = value.get("value")
    horizon = value.get("horizon_sessions")
    evaluate_on = _body_date(value.get("evaluate_on"), "evaluate_on")
    if not isinstance(metric, str) or not metric.strip() or "\x00" in metric:
        raise _bad_request("prediction.metric precisa ser texto não vazio, sem NUL")
    metric = metric.strip().lower()
    if len(metric) > 64:
        raise _bad_request("prediction.metric excede 64 caracteres")
    if metric not in METRIC_SPECS:
        raise _bad_request(
            "prediction.metric não suportado: "
            + ", ".join(METRIC_SPECS)
        )
    if not isinstance(operator, str) or operator not in _PREDICTION_OPERATORS:
        raise _bad_request("prediction.operator inválido")
    if isinstance(threshold, bool) or not isinstance(threshold, int | float):
        raise _bad_request("prediction.value precisa ser número")
    if isinstance(threshold, int) and not -(2**63) <= threshold <= 2**63 - 1:
        raise _bad_request("prediction.value inteiro fora do int64")
    try:
        threshold_value = float(threshold)
    except OverflowError as exc:
        raise _bad_request("prediction.value precisa ser finito") from exc
    if not math.isfinite(threshold_value):
        raise _bad_request("prediction.value precisa ser finito")
    if (
        isinstance(horizon, bool)
        or not isinstance(horizon, int)
        or not 0 < horizon <= MAX_PREDICTION_HORIZON_SESSIONS
    ):
        raise _bad_request(
            "prediction.horizon_sessions precisa ser inteiro entre 1 e "
            f"{MAX_PREDICTION_HORIZON_SESSIONS}"
        )
    if evaluate_on is None:
        raise _bad_request("prediction.evaluate_on é obrigatório")
    if evaluate_on <= opened_session:
        raise _bad_request("prediction.evaluate_on precisa ser posterior à abertura")
    sessions = trading_sessions(opened_session, evaluate_on, known_sessions)
    elapsed = business_days(sessions, opened_session, evaluate_on)
    if evaluate_on not in sessions or elapsed != horizon:
        raise _bad_request(
            "prediction.evaluate_on não corresponde ao horizonte_sessions no calendário B3"
        )
    return PredictionRecord(
        position_id=None,
        metric=metric,
        operator=operator,
        value=threshold_value,
        horizon_sessions=horizon,
        evaluate_on=evaluate_on,
        status="pending",
        observed=None,
    )


def _calibration_counts(predictions: Sequence[PredictionRecord]) -> CalibrationCounts:
    counts = Counter(
        prediction.evaluation.status
        for prediction in predictions
        if prediction.evaluation is not None
    )
    reasons = Counter(
        prediction.evaluation.void_reason
        for prediction in predictions
        if prediction.evaluation is not None
        and prediction.evaluation.status == "void"
        and prediction.evaluation.void_reason is not None
    )
    decided = counts["hit"] + counts["miss"]
    return CalibrationCounts(
        n=len(predictions),
        hit=counts["hit"],
        miss=counts["miss"],
        void=counts["void"],
        hit_rate_pct=(100.0 * counts["hit"] / decided if decided else None),
        void_reasons=[
            {"reason": reason, "count": count}
            for reason, count in sorted(reasons.items(), key=lambda item: (-item[1], item[0]))
        ],
    )


def _fmt_optional(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def _client_position_id(value: object) -> str | None:
    """UUID4 opcional do navegador; estável enquanto o rascunho está aberto."""
    if value is None:
        return None
    if not isinstance(value, str) or len(value.strip()) > 36:
        raise _bad_request("client_position_id precisa ser UUID4 ou null")
    try:
        identifier = uuid.UUID(value.strip())
    except (ValueError, AttributeError) as exc:
        raise _bad_request("client_position_id precisa ser UUID4") from exc
    if identifier.version != 4:
        raise _bad_request("client_position_id precisa ser UUID4")
    return str(identifier)


def _client_decision_id(value: object) -> str | None:
    """UUID4 opcional do navegador; estável enquanto o rascunho está aberto."""
    if value is None:
        return None
    if not isinstance(value, str) or len(value.strip()) > 36:
        raise _bad_request("client_decision_id precisa ser UUID4 ou null")
    try:
        identifier = uuid.UUID(value.strip())
    except (ValueError, AttributeError) as exc:
        raise _bad_request("client_decision_id precisa ser UUID4") from exc
    if identifier.version != 4:
        raise _bad_request("client_decision_id precisa ser UUID4")
    return str(identifier)


def _journal_text(value: object, name: str, *, maximum: int, nullable: bool = False) -> str:
    if value is None and nullable:
        return ""
    if not isinstance(value, str) or "\x00" in value or len(value) > maximum:
        raise _bad_request(f"{name} precisa ser texto de até {maximum} caracteres, sem NUL")
    return value


def _request_fingerprint(body: Mapping[str, object]) -> str:
    """Hash do corpo canônico; não guarda notas em claro no evento de abertura."""
    try:
        raw = json.dumps(
            body,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise _bad_request("corpo da posição contém valor não serializável") from exc
    return hashlib.sha256(raw).hexdigest()


def _snapshot_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _position_close_snapshot(
    record: PositionOpen,
) -> tuple[list[PositionMark], float | None, float | None, float | None] | None:
    """Lê marcas/P&L/spot do evento `close`; nunca reaproveita outra sessão."""
    if record.close_event is None:
        return None
    try:
        payload = json.loads(record.close_event.payload_json)
        raw_marks = payload["marks"]
        if not isinstance(raw_marks, list):
            return None
        by_id = {str(item["leg_id"]): item for item in raw_marks if isinstance(item, dict)}
        marks: list[PositionMark] = []
        for leg in record.legs:
            item = by_id.get(leg.id)
            if not isinstance(item, dict) or item.get("ticker") != leg.ticker:
                return None
            raw_flags = item.get("flags", [])
            flags = [str(flag) for flag in raw_flags] if isinstance(raw_flags, list) else []
            marks.append(
                PositionMark(
                    leg_id=leg.id,
                    ticker=leg.ticker,
                    mark_brl=_snapshot_float(item.get("mark_brl")),
                    strike_brl=_snapshot_float(item.get("strike_brl")),
                    iv_pct=_snapshot_float(item.get("iv_pct")),
                    delta=_snapshot_float(item.get("delta")),
                    gamma=_snapshot_float(item.get("gamma")),
                    theta_brl=_snapshot_float(item.get("theta_brl")),
                    vega_brl=_snapshot_float(item.get("vega_brl")),
                    spread_brl=_snapshot_float(item.get("spread_brl")),
                    spread_pct=_snapshot_float(item.get("spread_pct")),
                    one_sided=bool(item.get("one_sided", False)),
                    flags=flags,
                )
            )
        spot = _snapshot_float(payload.get("spot_brl"))
        if spot is not None and spot <= 0.0:
            spot = None
        return (
            marks,
            spot,
            _snapshot_float(payload.get("pnl_brl")),
            _snapshot_float(payload.get("iv_atm_30d")),
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


def _missing_position_marks(record: PositionOpen) -> list[PositionMark]:
    return [
        PositionMark(
            leg_id=leg.id,
            ticker=leg.ticker,
            mark_brl=None,
            strike_brl=None,
            iv_pct=None,
            delta=None,
            gamma=None,
            theta_brl=None,
            vega_brl=None,
            spread_brl=None,
            spread_pct=None,
            one_sided=True,
            flags=["mark_missing"],
        )
        for leg in record.legs
    ]


# --------------------------------------------------------------------------- #
# Sidecar do prepare (D3 + último erro + RSS)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class PrepareState:
    """Retrato do último `prepare` que não cabe no `ingest_state` (schema fechado).

    Todos os campos são de diagnóstico: qualquer um ausente/ilegível degrada para
    `None` no `health` (com erro explícito quando é o caso), nunca para zero.
    """

    counts_by_market: dict[str, dict[str, int]] = field(default_factory=dict)
    """`{ano: {mercado: linhas}}` de **todas** as linhas `01` do arquivo (D3)."""

    universe: tuple[str, ...] = ()
    """Papéis que fecharam o corte de liquidez no último prepare (§6.9)."""

    universe_session: date | None = None
    """Sessão em que o universo foi medido (a última do lake)."""

    last_error: dict[str, str] | None = None
    """Último `{code, message, hint}` que não derrubou o prepare (P-E)."""

    failures: tuple[dict[str, str], ...] = ()
    """Todas as falhas de fonte do último prepare (estágio + erro)."""

    f15_failures: tuple[dict[str, str], ...] = ()
    """Falhas das fontes auxiliares fora do caminho crítico (`corporate_actions`,
    `fx`, `lending` da F15; `trades_bdi` da F18.3).

    Campo separado de `failures` de propósito: uma fonte nova fora do ar não pode
    forçar o `prepare-watch` a reconstruir o ano a cada hora (contrato §9.2). O
    `from_dict` tolera a ausência — sidecar antigo não quebra o `health`.
    """

    rss_peak_mib: float | None = None
    """Pico de RSS do processo no fim do prepare (`ru_maxrss` em MiB)."""

    rates: dict[str, object] | None = None
    """`{refdate, source, nodes}` da curva gravada."""

    open_interest: dict[str, object] | None = None
    """`{with_data, without_data, errors}` da janela do OI."""

    oi_late: dict[str, object] | None = None
    """Última checagem de OI tardio do `prepare-watch` (F18.2, ADR-105).

    `{session, checked_at, page_count, status, errata, last_update, outcome,
    error}`: `session` é a sessão pendente sondada, `status` é o texto do
    capítulo do BDI (informativo, nunca prova) e `outcome` é `imported`,
    `not_published`, `probe_error` ou `metrics_error`. O `health` expõe a sessão
    pendente calculada do lake (`oi_pending_session`) e o texto do status
    (`oi_bdi_status`).
    """

    oi_date: date | None = None
    """Data de OI usada no `days_to_liquidate`."""

    earnings: dict[str, object] | None = None
    """`{actual, estimated, tickers}` do calendário gravado."""

    corporate_actions: dict[str, object] | None = None
    """`{collected_on, rows, errors, unknown_labels}` da coleta de proventos (F15).

    `collected_on` é a data de **parede** da última coleta: o estágio roda no
    máximo 1× por dia (contrato §9.1).
    """

    fx: dict[str, object] | None = None
    """`{rows, points, first, last}` da PTAX gravada (F15.12)."""

    lending: dict[str, object] | None = None
    """`{rows, sessions, rate_rows, errors}` do aluguel gravado (F15.11)."""

    liquidity: dict[str, object] | None = None
    """`{report, universe_count, sessions}` do relatório de liquidez."""

    cotahist: dict[str, object] | None = None
    """`{year, status, etag, sha256, trailer_total, lines}` do último download."""

    duration_seconds: float | None = None
    """Tempo do prepare inteiro (parede)."""

    stages: tuple[dict[str, object], ...] = ()
    """`[{stage, seconds, outcome[, note]}]` na ordem do pipeline (diagnóstico)."""

    http: dict[str, dict[str, object]] | None = None
    """`{fonte: {requests, errors, seconds, max_seconds, statuses}}` do ciclo."""

    shortcut_miss: str | None = None
    """Por que o atalho "nada novo" do watch não valeu neste ciclo (`None` fora do watch)."""

    def to_dict(self) -> dict[str, object]:
        """JSON do sidecar (datas ISO, chaves ordenadas na gravação)."""
        return {
            "version": PREPARE_STATE_VERSION,
            "counts_by_market": {
                year: dict(sorted(markets.items()))
                for year, markets in sorted(self.counts_by_market.items())
            },
            "universe": list(self.universe),
            "universe_session": self.universe_session.isoformat()
            if self.universe_session
            else None,
            "last_error": self.last_error,
            "failures": list(self.failures),
            "f15_failures": list(self.f15_failures),
            "rss_peak_mib": self.rss_peak_mib,
            "rates": self.rates,
            "open_interest": self.open_interest,
            "oi_late": self.oi_late,
            "oi_date": self.oi_date.isoformat() if self.oi_date else None,
            "earnings": self.earnings,
            "corporate_actions": self.corporate_actions,
            "fx": self.fx,
            "lending": self.lending,
            "liquidity": self.liquidity,
            "cotahist": self.cotahist,
            "duration_seconds": self.duration_seconds,
            "stages": list(self.stages),
            "http": self.http,
            "shortcut_miss": self.shortcut_miss,
        }

    @classmethod
    def from_dict(cls, raw: object) -> PrepareState:
        """Leitura tolerante: campo ausente/torto vira default, nunca exceção.

        O sidecar é diagnóstico de um `prepare` anterior — um JSON de versão
        antiga não pode impedir o `health` de responder. O que é *dado* (lake,
        state) continua com validação estrita nos módulos da Onda B.
        """
        if not isinstance(raw, Mapping):
            return cls()
        markets: dict[str, dict[str, int]] = {}
        raw_markets = raw.get("counts_by_market")
        if isinstance(raw_markets, Mapping):
            for year, counts in raw_markets.items():
                if not isinstance(counts, Mapping):
                    continue
                parsed = {
                    str(market): int(value)
                    for market, value in counts.items()
                    if isinstance(value, int) and not isinstance(value, bool)
                }
                markets[str(year)] = parsed
        universe_raw = raw.get("universe")
        universe = (
            tuple(str(item) for item in universe_raw) if isinstance(universe_raw, list) else ()
        )
        return cls(
            counts_by_market=markets,
            universe=universe,
            universe_session=_iso_date(raw.get("universe_session")),
            last_error=_error_mapping(raw.get("last_error")),
            failures=tuple(
                item
                for item in (_error_mapping(entry) for entry in _as_list(raw.get("failures")))
                if item is not None
            ),
            f15_failures=tuple(
                item
                for item in (
                    _error_mapping(entry) for entry in _as_list(raw.get("f15_failures"))
                )
                if item is not None
            ),
            rss_peak_mib=_float_or_none(raw.get("rss_peak_mib")),
            rates=_mapping_or_none(raw.get("rates")),
            open_interest=_mapping_or_none(raw.get("open_interest")),
            oi_late=_mapping_or_none(raw.get("oi_late")),
            oi_date=_iso_date(raw.get("oi_date")),
            earnings=_mapping_or_none(raw.get("earnings")),
            corporate_actions=_mapping_or_none(raw.get("corporate_actions")),
            fx=_mapping_or_none(raw.get("fx")),
            lending=_mapping_or_none(raw.get("lending")),
            liquidity=_mapping_or_none(raw.get("liquidity")),
            cotahist=_mapping_or_none(raw.get("cotahist")),
            duration_seconds=_float_or_none(raw.get("duration_seconds")),
            stages=tuple(item for item in _as_list(raw.get("stages")) if isinstance(item, Mapping)),
            http=_mapping_or_none(raw.get("http")),
            shortcut_miss=raw.get("shortcut_miss")
            if isinstance(raw.get("shortcut_miss"), str)
            else None,
        )


def prepare_state_path(data_dir: Path) -> Path:
    """Caminho do sidecar: `data_dir/prepare_state.json`."""
    return Path(data_dir) / PREPARE_STATE_FILE


def load_prepare_state(data_dir: Path) -> PrepareState:
    """Lê o sidecar; ausente/ilegível devolve o default (o `health` marca a falta)."""
    path = prepare_state_path(data_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return PrepareState()
    except (OSError, ValueError) as exc:
        log.warning("prepare_state ilegível em %s: %s", path, exc)
        return PrepareState()
    return PrepareState.from_dict(raw)


def save_prepare_state(data_dir: Path, state: PrepareState) -> Path:
    """Grava o sidecar de forma atômica (`tmp/` + `fsutil.replace_file`)."""
    root = Path(data_dir)
    path = prepare_state_path(root)
    tmp_dir = root / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / f"prepare_state-{uuid.uuid4().hex[:12]}.json"
    try:
        tmp.write_text(
            json.dumps(state.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        replace_file(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


FILTER_STATE_FILE = "filter_eval_state.json"
"""Sidecar da avaliação de filtros (F19.6), escrito pelo `prepare-watch`.

O `health` lê **daqui**, sem tocar no PostgreSQL (o health não faz rede/DB), e o
`stat` do arquivo entra na chave do cache. O conteúdo é o retrato do último
ciclo: `session`, `evaluated_at` (parede, só diagnóstico), `filters`, `hits`,
`skipped`, `flags` e `saved_fingerprint` (idempotência do ciclo).
"""


def filter_state_path(data_dir: Path) -> Path:
    """Caminho do sidecar: `data_dir/filter_eval_state.json`."""
    return Path(data_dir) / FILTER_STATE_FILE


def load_filter_state(data_dir: Path) -> dict[str, object] | None:
    """Sidecar de filtros; ausente/ilegível devolve `None` (nunca um retrato vazio)."""
    path = filter_state_path(data_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        log.warning("filter_eval_state ilegível em %s: %s", path, exc)
        return None
    return raw if isinstance(raw, dict) else None



# --------------------------------------------------------------------------- #
# Health
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class Health:
    """Saúde do lake, pronta para JSON de uma tela (P-G).

    Campos que podem falhar individualmente são `object`: ou o valor, ou
    `{"error": {code, message, hint}}` — nunca zero/list-vazia silencioso.
    """

    last_session: str | None
    """Maior `refdate` presente no lake (a verdade do dado, P-C)."""

    age_sessions: object
    """Pregões de atraso contra a última sessão **esperada** (D-1, calendário B3)."""

    lake_sessions: object
    """Quantas sessões o lake tem (todas as partições)."""

    lake_years: object
    """Anos com partição no lake."""

    counts_by_date: object
    """Linhas por `refdate` nas últimas 5 sessões (do lake, não do state)."""

    counts_by_market: object
    """`{ano: {mercado: linhas}}` de todas as linhas `01` (D3, sidecar)."""

    discarded_by_market: object
    """Mercados fora do universo (`017`, `021`, `030`…) da última safra (D3)."""

    skipped_lines: object
    """`{width, numeric}` do `ingest_state` (ADR-007)."""

    rate_source: object
    """`{refdate, source, nodes}` do último dia da curva DI (P-M)."""

    rates_sessions: object
    """Quantas sessões **do lake** têm curva (PRE da B3 ou `selic_flat`).

    `0` é a verdade de um lake sem nenhuma curva e não é silêncio: a falta da
    tabela aparece em `rate_source` como `rates_missing` (P-M).
    """

    oi_available_dates: object
    """Datas com posições em aberto gravadas (P-N)."""

    oi_unavailable: object
    """`True` quando a última sessão do lake não tem OI (P-N)."""

    oi_pending_session: object
    """Última sessão **com métrica e sem OI** na janela D-21 (F18.2, ADR-105).

    Calculada do lake (`metrics_underlying` × `open_interest`), nunca do relógio:
    a sessão sai da lista quando o OI entra. `null` quando nenhuma; `{"error": …}`
    quando a leitura falha. É a sessão que o `prepare-watch` sonda no BDI.
    """

    oi_bdi_status: object
    """Status **informativo** do capítulo do BDI para a sessão pendente (F18.2).

    Texto como `Published`/`Republished`/`Publishing` (com `(errata)` quando o
    capítulo marca errata), lido da última checagem do `prepare-watch`. Nunca é
    prova de publicação — a prova é a página 1 da tabela com `pageCount > 0`
    (`docs/contratos/f18.md` §3.1). `null` quando nunca sondou; `{"error": …}`
    quando a sondagem falhou.
    """

    earnings_coverage: object
    """`{universe, mapped, unmapped, dates}` do calendário × universo (§6.14)."""

    universe: object
    """`{session, count, tickers}` do universo medido no último prepare (§6.9)."""

    unexplained_gap: object
    """Overnights de `|r| > 40%` no mercado `010` que nenhum evento do B2 explica.

    Definição fechada (§6.5 + AGENTS): fechamento anterior ≥ R$ 1,00 (piso de
    preço), o papel **negociou na sessão imediatamente anterior do lake**
    (lacuna de negociação não é gap de preço) e o gap do dia não está em
    `strike_events` (qualquer `kind` — `indeterminate` também é evento real).

    `{"count", "sample"}` (amostra de até 20) quando há gap; `None` quando não
    há nenhum, que é o estado saudável (nada a explicar). Sem dado para julgar
    (ano com candidato e sem partição de eventos), o valor é `{"error": …}`.
    """

    last_error: dict[str, str] | None
    """Último erro de fonte que não derrubou o prepare (P-E)."""

    rss_peak_mib: float | None
    """Pico de RSS do último prepare, em MiB (3,7 GiB de RAM no motor)."""

    model_version: int
    """Versão do cálculo das **tabelas derivadas** (`metrics_underlying`/`metrics_series`).

    É a versão que produziu os números que o painel mostra (F3.0). Sem tabela
    derivada, cai para a versão do `ingest_state` — e o campo
    `model_version_source` diz de onde veio.
    """

    ingest_model_version: int
    """O que o `ingest_state` diz (`prepare`) — diagnóstico, não a verdade do cálculo."""

    model_version_mismatch: bool
    """`True` quando o `ingest_state` e as tabelas derivadas discordam (F3.0)."""

    model_version_source: str
    """`"metrics"` (tabelas derivadas) ou `"ingest_state"` (fallback explícito)."""

    model_version_note: str | None
    """Explicação quando há divergência, tabela ausente ou leitura falha."""

    as_of: str | None
    """`updated_at` do `ingest_state` (ISO com offset, P-D)."""

    expected_last_session: str | None = None
    """Última sessão exigível hoje (estritamente antes de hoje, calendário B3)."""

    coverage: object = None
    """Cobertura de métrica da **última sessão** (Fase 0): `QueryService.coverage`.

    `underlying` (`metrics_underlying`: linhas e quantas têm `iv_atm_30d`, `vrp`,
    `forward_30d`, `days_to_liquidate`), `series` (`metrics_series`: linhas e
    `is_liquid`) e `raw_series` (séries distintas de opção no `raw_cotahist`).
    Item sem tabela/linha na sessão vira `{"error": …}`, nunca zero; a flag de
    sessão `iv_atm_coverage_low` compara `iv_atm_30d / rows` com
    `IV_ATM_COVERAGE_LOW_PCT` e anda junto com `iv_atm_coverage_pct`.
    """

    f15: object = None
    """Bloco da F15 (contexto do papel): `metrics_stock`, proventos, aluguel, PTAX
    e agenda macro (contrato §7). `macro_calendar.stale` é recalculado fora do
    cache porque depende do relógio."""

    filters_evaluated_session: str | None = None
    """Sessão da última avaliação de filtros salvos (F19.6), do sidecar.

    `null` + `filters_not_evaluated` quando o sidecar não existe, é ilegível ou é
    de outra sessão que não a última do lake — o `health` nunca deduz avaliação.
    """

    filters: object = None
    """Bloco `{evaluated_session, evaluated_at, saved, hits_last_session, skipped, flags}`
    lido do sidecar `filter_eval_state.json` (sem PostgreSQL)."""

    def to_dict(self) -> dict[str, object]:
        """Serialização JSON (ordem estável, nada de `date` solto)."""
        return {
            "last_session": self.last_session,
            "age_sessions": self.age_sessions,
            "expected_last_session": self.expected_last_session,
            "lake_sessions": self.lake_sessions,
            "lake_years": self.lake_years,
            "counts_by_date": self.counts_by_date,
            "counts_by_market": self.counts_by_market,
            "discarded_by_market": self.discarded_by_market,
            "skipped_lines": self.skipped_lines,
            "rate_source": self.rate_source,
            "rates_sessions": self.rates_sessions,
            "oi_available_dates": self.oi_available_dates,
            "oi_unavailable": self.oi_unavailable,
            "oi_pending_session": self.oi_pending_session,
            "oi_bdi_status": self.oi_bdi_status,
            "earnings_coverage": self.earnings_coverage,
            "universe": self.universe,
            "coverage": self.coverage,
            "unexplained_gap": self.unexplained_gap,
            "last_error": self.last_error,
            "rss_peak_mib": self.rss_peak_mib,
            "model_version": self.model_version,
            "ingest_model_version": self.ingest_model_version,
            "model_version_mismatch": self.model_version_mismatch,
            "model_version_source": self.model_version_source,
            "model_version_note": self.model_version_note,
            "as_of": self.as_of,
            "f15": self.f15,
            "filters_evaluated_session": self.filters_evaluated_session,
            "filters": self.filters,
        }


# --------------------------------------------------------------------------- #
# Leituras tipadas (Onda F) — o pipeline de métricas consome exatamente estas
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class OptionDay:
    """Uma linha de opção do dia, com o papel resolvido pelo ISIN (§4.1/ADR-014).

    Preços e strike em **centavos por ação**, como no lake (`quote_factor` ainda
    **não** aplicado: `mid = (bid+ask)/2 / quote_factor` é conta do F1b).
    """

    refdate: date
    ticker: str
    maturity: date
    """Vencimento do **leg** (a série é `(ticker, maturity)`, nunca o ISIN)."""
    side: str
    """`C`/`P`, do mercado (`070`/`080`) consolidado no leg."""
    style: str | None
    """`A`/`E` consolidado no leg; `None` + flag `style_unknown` quando não resolve."""
    leg_id: str
    leg_index: int
    strike: int
    """Strike do **leg persistido** — autoridade de fronteira (o ajuste é por data)."""
    strike_raw: int
    """Strike do `raw_cotahist` do dia — igual ao do leg, exceto quando divergem (§4.8)."""
    distribution_id: str
    quote_factor: int
    """`FATCOT`: preço por ação = preço ÷ fator (não é sempre 1)."""
    close: int
    avg: int
    best_bid: int
    best_ask: int
    trades: int
    volume: int
    isin_underlying: str
    underlying: str
    underlying_market: str
    """`010` ou `020` — o mercado que forneceu o spot do dia (§6.1)."""
    spot_close: int
    """Fechamento do papel no dia, no mercado de `underlying_market`, em centavos."""


@dataclass(frozen=True, slots=True)
class SpotBar:
    """Uma sessão do subjacente no mercado à vista, em **centavos**.

    `qty` é a **quantidade** negociada em ações (a unidade do `Total de posições`
    do OI) e `volume` é o financeiro em centavos: `volume ≈ qty × avg ÷ FATCOT`
    (o `010`/`020` tem `FATCOT = 1`). `trades` é o número de negócios. Os três
    vêm do mesmo recorte do OHLC e existem para `days_to_liquidate`
    (`Σ OI ÷ média de qty 20d`) e para o volume médio do papel (§6.9).
    """

    refdate: date
    open: int
    high: int
    low: int
    close: int
    market: str
    """`010` (lote padrão) ou `020` (fracionário) — o escolhido do dia."""

    qty: int = 0
    """Ações negociadas no dia (mesma unidade do `total_qty` do OI)."""

    volume: int = 0
    """Volume financeiro em centavos (`volume ≈ qty × avg`; `FATCOT` é 1 no à vista)."""

    trades: int = 0
    """Número de negócios da sessão."""


@dataclass(frozen=True, slots=True)
class StockBar:
    """Barra do papel para a série ajustada da F15 (§4.1), em **centavos**.

    Mesmo recorte do `SpotBar` (`010` → `020` por `(ticker, refdate)`), com `avg`
    e `isin_underlying` a mais: o `avg` entra em `close_vs_avg_pct` (§4.2) e o
    ISIN é a chave para proventos declarados (contrato §1.9 — nunca por prefixo
    de ticker). `volume` é o financeiro em centavos (não reconstituir por
    `qty × avg`); `qty` é a contagem de ações.
    """

    refdate: date
    open: int
    high: int
    low: int
    avg: int
    close: int
    market: str
    qty: int
    volume: int
    isin: str
    """`isin_underlying` da linha à vista — o ISIN do próprio papel."""


@dataclass(frozen=True, slots=True)
class RateNode:
    """Um nó da curva da sessão: `rate_annual` em **% a.a.**, base 252."""

    du: int
    rate_annual: float
    source: str


@dataclass(frozen=True, slots=True)
class EventRow:
    """Uma linha de `strike_events` (evento de ajuste de strike do B2, spec §6.6).

    `delta_strike` é **magnitude** (AGENTS: os 296 proventos de 2026 têm valor
    positivo; o sinal mora em `kind`). É `None` em `scale` e em `indeterminate`
    — o lake não inventa zero, e aqui também não: zero significaria "não mudou".
    """

    underlying: str
    date: date
    kind: str
    delta_strike: int | None
    factor: float | None
    n_series: int
    ambiguous: bool


@dataclass(frozen=True, slots=True)
class EarningsRow:
    """Uma data do calendário da CVM (`actual`) ou estimada (`estimated`)."""

    ticker: str
    ref_period: date
    date: date
    kind: str


@dataclass(frozen=True, slots=True)
class SeriesDay:
    """Um dia de negócio de uma série de opção (liquidez §6.9 e volume 20d)."""

    refdate: date
    ticker: str
    trades: int
    close: int
    best_bid: int
    best_ask: int


@dataclass(frozen=True, slots=True)
class UnderlyingMetricRow:
    """Uma linha de `metrics_underlying` para o backtest (F1b, contrato §4.3).

    Só as colunas que o portão consome: a classe **gravada** (não se recalcula;
    `None` em todo o modelo 10, F18.6), a IV ATM 30d e o `vrp_z_252`
    (aquecimento), mais `vrp`/`rv30` para a prova de look-ahead do z. Unidades do
    contrato: IV/RV em % a.a., VRP em pontos de vol. `model_version` viaja junto
    para o relatório não misturar modelos. `skew_maturity`/`skew_t` dizem qual
    vencimento produziu `rr25` (F18.5).
    """

    refdate: date
    underlying: str
    underlying_market: str
    iv_atm_30d: float | None
    rv30: float | None
    vrp: float | None
    vrp_z_252: float | None
    signal_class: str | None
    model_version: int
    rr25: float | None = None
    """Risco de cauda 25Δ do papel (F15.13 §4.10); `None` nas leituras antigas."""
    rv20: float | None = None
    """RV de 20 pregões (F17.8: `context.changes.rv20_pts` lê esta coluna, não `rv30`)."""
    skew_maturity: date | None = None
    """Vencimento do `rr25`/`bfly25` no modelo 10 (F18.5); `None` nos antigos."""
    skew_t: float | None = None
    """`t` (du/252) do vencimento do skew; `None` nos modelos ≤ 9."""


@dataclass(frozen=True, slots=True)
class FilterHistoryOption:
    """Uma série de opção de uma sessão, já mapeada ao papel (F19.8).

    `mid_cents` é o fechamento por ação em centavos (`metrics_series.mid`), a
    mesma marca do motor; `bid_brl`/`ask_brl`/`volume_brl` vêm do `raw` do dia
    (`0` de oferta ausente já virou `None`) e `quote_factor` é o `FATCOT` da
    linha (informativo: o preço já saiu por ação).
    """

    ticker: str
    underlying: str
    maturity: date
    side: str
    style: str | None
    strike_cents: int
    t: float | None
    mid_cents: float | None
    iv_pct: float | None
    delta: float | None
    is_liquid: bool
    model_version: int
    bid_brl: float | None
    ask_brl: float | None
    volume_brl: float | None
    quote_factor: int


@dataclass(frozen=True, slots=True)
class FilterHistorySpot:
    """Fechamento + book do papel à vista numa sessão (mercado `010` antes de `020`)."""

    close_cents: float
    bid_brl: float | None
    ask_brl: float | None
    volume_brl: float | None
    quote_factor: int


@dataclass(frozen=True, slots=True)
class FilterHistorySession:
    """Leitura de uma sessão do histórico condicional (opções, contagens e spots)."""

    session: date
    options: tuple[FilterHistoryOption, ...]
    counts: dict[str, dict[str, int]]


@dataclass(frozen=True, slots=True)
class FilterHistoryReadings:
    """Bloco de sessões para o histórico condicional (F19.8), uma leitura por tabela."""

    underlying: dict[date, dict[str, dict[str, object]]]
    stock: dict[date, dict[str, dict[str, object]]]
    forwards: dict[date, dict[str, dict[date, float]]]
    spots: dict[date, dict[str, FilterHistorySpot]]


_FILTER_HISTORY_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_FILTER_HISTORY_SHA = re.compile(r"[0-9a-f]{64}")
_FILTER_HISTORY_FILE = re.compile(
    r"filter-history-([A-Za-z0-9_-]{1,64})-([0-9a-f]{64})\.json"
)
"""Nome do JSON gravado: o id do filtro e o sha do pré-registro, nada mais."""


SHOCK_WINDOW_BARS = 30
"""Janela do aviso de pregão dominante: a mesma da `rv30`, que entra no VRP."""

SHOCK_LOOKBACK_EXTRA = 15
"""Sessões a mais lidas para o papel que não negociou em todo pregão da janela."""

FLAG_RV_SHOCK_DAY = "rv_shock_day"
"""Um pregão responde por ≥ 50% da variância de 30 pregões (ADR-035)."""

GAP_MIN_MOVE = 0.40
"""Salto de abertura que vira marca `gap` no gráfico do papel (|razão − 1| ≥ 40%)."""

GAP_PRICE_FLOOR_BRL = 1.0
"""Piso do fechamento anterior para a marca `gap` (`2 ¢ → 3 ¢` é +50% e não é nada)."""


SCREEN_SORTS = (
    "ticker",
    "n_liquid_series",
    "iv_atm_30d",
    "iv_pct_252",
    "vrp_rv20_pts",
    "rr25_pct_252",
    "days_to_liquidate",
)
"""Chaves de ordenação do `screen` (F17.1 + F18.13/ADR-098).

As cinco métricas são **apresentação**: ordenam a tabela que o usuário já vê,
sem score, sem corte "top N" e sem classe (ADR-023/024/098). `p_itm_rn` fica
fora de propósito (ADR-099, contrato f18 §6.2).
"""

SCREEN_METRIC_SORTS = (
    "iv_atm_30d",
    "iv_pct_252",
    "vrp_rv20_pts",
    "rr25_pct_252",
    "days_to_liquidate",
)
"""As cinco métricas novas da F18.13 — explícitas, não `SCREEN_SORTS[2:]`.

`ticker` e `n_liquid_series` ficam de fora porque suas ordens sem `order` são o
contrato da F17.1 (brief e tela de Hoje) e não podem mudar em silêncio se a
tupla de chaves ganhar outro elemento.
"""

SCREEN_ORDERS = ("asc", "desc")
"""Sentidos aceitos por `order` (F18.13): validação estrita, sem normalizar."""

SCREEN_SORT_NOTE = "ordem de apresentação; não é recomendação nem classe de sinal"
"""Texto exato de `meta.sort_note` (contrato f18 §6.1) — não editar."""

ENTRY_SHEET_SORT_NOTE = "ordem de apresentação; não é recomendação nem classe de sinal"
"""Nota fixa da ficha (ADR-106 D4); o texto é o mesmo da ADR-098."""

ENTRY_SHEET_NEUTRAL_SORTS = ("ticker", "maturity")
"""Ordem neutra da ficha: papel ou vencimento, sem nota de apresentação."""

ENTRY_SHEET_METRIC_SORTS = (
    "breakeven_move_pct",
    "breakeven_move_sigma",
    "theta_pct_premium",
    "elasticity",
    "roundtrip_cost_pct",
    "du",
    "delta",
    "iv_pct",
)
"""Chaves de ordem da ficha — `p_itm_rn` fica de fora por decisão (ADR-099)."""

ENTRY_SHEET_SORTS = ENTRY_SHEET_NEUTRAL_SORTS + ENTRY_SHEET_METRIC_SORTS
ENTRY_SHEET_TIERS = ("A", "B", "C")
ENTRY_SHEET_DIRECTIONS = ("bought", "sold")
ENTRY_SHEET_DEFAULT_MAX_ROWS = 20
"""Página da ficha antes do teto de 60 KB da resposta (contrato f19 §3.1)."""


def screen_effective_order(order: str | None) -> str | None:
    """Valida `order` e devolve o valor **efetivo** (ou `None`).

    O contrato f18 §6.1 fixa `order ∈ {asc, desc}`: `ASC`, `Desc` e `" desc "`
    são `400 bad_request` com a lista, não são normalizados. Quem publica o
    valor em `summary.filter.order` usa o que esta função devolve, para nunca
    divergir da ordem aplicada.
    """
    if order is None:
        return None
    if not isinstance(order, str) or order not in SCREEN_ORDERS:
        raise SourceFailure(
            SourceError(
                code="bad_request",
                message=f"order inválido ({order!r})",
                hint=f"use um de {list(SCREEN_ORDERS)}",
            )
        )
    return order

DAYS_WINDOW_TRADES = 5
"""Sessões da soma `trades_5d` (a janela da regra §6.9)."""

TRADES_FIELD_CAP = 99_999
"""Teto do campo `trades` do COTAHIST era 5 dígitos — mas ele **perde o dígito**
dos cem mil (não satura; AGENTS/F18.0). A flag `trades_truncated` agora compara
com `trades_full` do BDI e exige `trades_full ≥ TRADES_TRUNCATED_MIN`."""

TRADES_TRUNCATED_MIN = 100_000
"""Piso de `trades_full` para a flag `trades_truncated` (contrato f18 §3.2)."""

@dataclass(frozen=True, slots=True)
class ScreenRow:
    """Uma linha do painel descritivo (F2d = contrato onda-h §2).

    **Descritivo, não preditivo** (ADR-023/ADR-024): a linha só repete o que o
    lake já calculou. `signal_class` não é lido em lugar nenhum desta onda.

    Unidades: `spot_brl`/`forward_30d` em **R$** (o parquet guarda centavos e a
    conversão acontece aqui, na borda de serialização); IV e RV em **% a.a.**;
    `vrp`/`rr25`/`bfly25`/`ts_slope_30_90` em **pontos de vol**; `iv_rank_252`
    em 0–100; `iv_pct_252` em 0–100; `exp_move_1s_30d` em **fração** do spot.
    """

    underlying: str
    """Ticker do papel (o ISIN resolveu opção→papel, nunca o prefixo do ticker)."""

    status: str
    """`ok` (linha em `metrics_underlying`) ou `excluded`."""

    exclusion: str | None
    """Motivo do §1 do contrato quando `status = "excluded"`."""

    as_of_session: date
    """Sessão de referência do lake (nunca o relógio, P-C)."""

    model_version: int
    """Versão do cálculo que produziu a linha (`metrics_underlying`)."""

    spot_brl: float | None
    iv_atm_30d: float | None
    iv_rank_252: float | None
    iv_pct_252: float | None
    rv20: float | None
    rv30: float | None
    rv60: float | None
    vrp: float | None
    vrp_z_252: float | None
    rr25: float | None
    bfly25: float | None
    ts_slope_30_90: float | None
    exp_move_1s_30d: float | None
    implied_div_yield_30d: float | None
    forward_30d: float | None
    days_to_liquidate: float | None
    rate_source: str | None
    n_series: int
    n_liquid_series: int
    n_expiries: int
    earnings_next_date: date | None
    earnings_next_kind: str | None
    """`actual` (confirmado) ou `estimated` (previsto)."""
    earnings_before_expiry: bool
    flags: list[str]
    """União das flags do papel, em ordem alfabética (não viram nota)."""
    rv_shock_date: date | None = None
    """Pregão que mais pesa na variância de 30 pregões (fechamento-a-fechamento)."""
    rv_shock_share_pct: float | None = None
    """Fração (0–100) da variância de 30 pregões vinda de `rv_shock_date`.

    Calculada na leitura (não é métrica gravada; `model_version` não muda). A
    partir de 50% a linha ganha a flag `rv_shock_day`: RV, VRP e z estão
    dominados por um pregão — o número é real, mas a leitura precisa do contexto
    (ADR-034/035).
    """


@dataclass(frozen=True, slots=True)
class ScreenBundle:
    """`screen()` + o contexto que o relatório precisa e as linhas não carregam.

    `outside_universe` são os papéis **com métrica** na sessão mas fora do corte
    de volume (§1 do contrato): ficam de fora do recorte e o relatório diz isso
    em voz alta, em vez de sumirem.

    `earnings_coverage_start` é a **primeira data** do calendário da CVM no lake.
    Sessão anterior a ela não tem "próximo resultado" (o campo sai `None`), e o
    relatório avisa — em vez de mostrar o primeiro documento conhecido como se
    fosse o próximo (P-N).
    """

    session: date
    model_version: int
    rows: list[ScreenRow]
    outside_universe: list[str]
    earnings_coverage_start: date | None = None
    coverage: dict[str, object] | None = None
    """Cobertura de métrica da sessão (`QueryService.coverage`) — o rodapé do relatório.

    É a **mesma** leitura do `health` (uma consulta por tabela, filtrada pela
    sessão), não uma segunda varredura: o resumo do `screen` e o bloco `coverage`
    do `health` não podem discordar.
    """
    option_map: Mapping[str, str] = field(default_factory=dict)
    """`ticker da opção -> papel` (pelo ISIN) — o vínculo que os blocos do F17 reutilizam."""
    isin_to_ticker: Mapping[str, str] = field(default_factory=dict)
    spot_close_cents: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TickerRow:
    """Uma linha da busca de papel (F5.2): identidade + duas pertences.

    `in_universe` vem do `prepare_state` (o corte de liquidez medido no prepare);
    `has_options` é a presença de série `070`/`080` do papel **na última sessão**
    (resolvida pelo ISIN, nunca pelo prefixo do ticker de opção). São fatos
    distintos: um papel pode ter opção e estar fora do universo, e vice-versa.
    """

    ticker: str
    corp_name: str
    in_universe: bool
    has_options: bool


@dataclass(frozen=True, slots=True)
class TickerSearch:
    """Resultado da busca + o total antes do corte de `max_rows` ( envelopes)."""

    as_of_session: date
    model_version: int
    rows: list[TickerRow]
    total: int


@dataclass(frozen=True, slots=True)
class TermRow:
    """Um vencimento na estrutura a termo do papel (F3.2).

    `iv_atm` é a IV ATM do vencimento por `derive/atm.py` (ADR-114): variância total
    linear em `ln(K/F)` sobre o smile gravado em `metrics_series` e o forward de
    `metrics_term` — a mesma regra que gera `iv_atm_30d`. `atm_ticker`/`atm_side`/
    `atm_strike_brl` são a série de `|Δ|` mais próximo de 0,5 (identificação de
    referência, não a origem do número). `forward_brl`/`forward_method`/`exp_move_1s`
    vêm de `metrics_term` — o forward que o pipeline aceitou e o `1,25 × straddle/spot`
    (§6.10) do strike mais perto dele, em **fração** (ADR-055): o `exp_move_1s` é do
    strike do straddle, **não** do `iv_atm` (achado 6 da auditoria).
    """

    maturity: date
    t: float
    """`t` gravado do vencimento, em dias úteis / 252."""
    iv_atm: float | None
    """% a.a. (ATM de `derive/atm.py`); `None` + flag (`sparse_chain`, `no_forward`,
    `smile_outside_range`, `invalid_tenor`, `invalid_variance`) quando a regra não dá valor."""
    atm_strike_brl: float | None
    atm_ticker: str | None
    """Série de referência de `|Δ|` mais próximo de 0,5 (não é a origem de `iv_atm`)."""
    atm_side: str | None
    forward_brl: float | None
    forward_method: str
    """`crossing` | `ols` | `two_pairs` | `carry` | `none` (o que produziu o forward)."""
    exp_move_1s: float | None
    """Fração do spot (0,06 = 6%)."""
    n_strikes: int
    """Strikes distintos (> 0) com série do papel no dia."""
    n_liquid_strikes: int
    """Strikes distintos com ao menos uma série `is_liquid`."""
    implied_div_pv_brl: float | None = None
    """Dividendo esperado até o vencimento, R$/ação em valor presente: `S − F·DF` (F11.2)."""
    implied_div_yield_pct: float | None = None
    """Dividendo implícito contínuo em % a.a.: `−100·ln(DF·F/S)/T` (F11.2)."""
    flags: list[str] = field(default_factory=list)
    """Flags herdadas de `metrics_term` + as do cálculo (`no_forward`, `no_rates`, …)."""


@dataclass(frozen=True, slots=True)
class SmileRow:
    """Uma série no smile de um vencimento (F3.2), ordenada por `(strike, side)`."""

    strike_brl: float
    iv_pct: float | None
    delta: float | None
    side: str
    is_liquid: bool


@dataclass(frozen=True, slots=True)
class HistoryRow:
    """Uma sessão do histórico do papel (`metrics_underlying`, F3.2)."""

    date: date
    iv_atm_30d: float | None
    rv30: float | None
    vrp: float | None
    vrp_z_252: float | None
    rr25: float | None


@dataclass(frozen=True, slots=True)
class UnderlyingDetail:
    """Leitura de um papel (spec §7: `underlying`), montada só com o que existe."""

    ticker: str
    as_of_session: date
    model_version: int
    in_universe: bool
    """Papel está no recorte de liquidez da sessão (senão `summary` é `None`)."""
    summary: ScreenRow | None
    """A **mesma** linha do `screen_bundle` (sem `signal_class`, que nem existe)."""
    term: list[TermRow]
    smile: list[SmileRow]
    smile_maturity: date | None
    history: list[HistoryRow]
    notes: list[str]
    """Explicações de seção vazia/flag, nunca número inventado."""
    iv_atm_30cd: float | None = None
    """IV ATM a 30 dias **corridos**, % a.a., só para comparar com sites (F12.1)."""
    iv_atm_30cd_flags: list[str] = field(default_factory=list)
    """`no_30cd_bracket` quando não há vencimento com IV dos dois lados de 30 corridos."""
    stock: dict[str, object] | None = None
    """Bloco `stock` da seção `stock` (campos de `metrics_stock` da sessão).

    `None` quando a seção não foi pedida; papel sem linha na sessão devolve o
    bloco com `stock_version: null`, flag `stock_metrics_missing` e campos nulos.
    """
    reading: dict[str, object] | None = None
    """Blocos F17 do `summary` (`fronts`, `vol_clean`, `skew_pct`); `None` sem resumo."""


@dataclass(frozen=True, slots=True)
class ChainRow:
    """Uma série na cadeia do papel (F3.2), preço em **R$ por ação**.

    `iv_pct` em % a.a., `t` em du/252, `theta_brl` em R$/ação por dia útil e
    `vega_brl` em R$/ação por 1 ponto de vol — como gravados em `metrics_series`.
    `mid_brl` é o preço usado na IV (ADR-017: o fechamento); `close_brl` é o
    fechamento do dia dividido pelo `FATCOT` (o mesmo número, exposto nos dois
    nomes que o contrato pede).
    """

    ticker: str
    side: str
    style: str | None
    maturity: date
    strike_brl: float
    t: float
    bid_brl: float | None
    ask_brl: float | None
    mid_brl: float | None
    close_brl: float | None
    iv_pct: float | None
    delta: float | None
    gamma: float | None
    theta_brl: float | None
    vega_brl: float | None
    spread_brl: float | None
    spread_pct: float | None
    is_liquid: bool
    flags: list[str]
    iv_fwd_sensitivity_pts: float | None = None
    """Pontos de IV movidos por 1% de forward (F11.1, ADR-061); calculado na
    leitura, nunca gravado. `None` + flag quando falta delta/vega/forward."""
    iv_site_pct: float | None = None
    """IV no padrão dos sites, `F = S·e^(rT)` sem dividendo (F11.3, ADR-063); só referência."""
    roundtrip_vol_pts: float | None = None
    """Custo de ida e volta em pontos de vol: `spread_brl / vega_brl` (F15.13, §4.9)."""
    volume_brl: float | None = None
    """Financeiro da série na sessão (`raw.volume / 100`, FATCOT já aplicado); `None` + `no_trade` (F17.2)."""
    trades: int | None = None
    """Negócios da série na sessão (COTAHIST); acima de 100 mil pode estar truncado."""
    trades_full: int | None = None
    """Negócios sem truncamento (`trades_bdi`, BDI); `None` + `trades_full_unavailable`."""
    trades_5d: int | None = None
    """Soma de negócios nas 5 sessões do lake que terminam na sessão (0 é contagem real)."""
    oi_qty: int | None = None
    """Posição em aberto da sessão, **na unidade do ativo-objeto (ações)**; `None` + `oi_unavailable`."""
    oi_refdate: date | None = None
    """Data do OI usado (= sessão); `None` junto com `oi_qty`."""
    oi_change_1d_qty: int | None = None
    """`oi_qty` menos o da sessão anterior do lake; `None` + `oi_change_unavailable`."""
    oi_change_5d_qty: int | None = None
    """`oi_qty` menos o de 5 sessões antes; `None` + `oi_change_unavailable`."""
    ex_div_before_expiry: bool | None = None
    """Provento em dinheiro **já declarado** com data ex até o vencimento (sem look-ahead);
    `None` + `corporate_actions_unavailable` sem a tabela."""
    ex_div_amount_brl: float | None = None
    """Soma bruta (JCP bruto) desses proventos; `None` quando `ex_div_before_expiry` não é `true`."""
    flow_flags: list[str] = field(default_factory=list)
    """Flags dos campos F17.2/F18.3 (`no_trade`, `oi_unavailable`, `oi_change_unavailable`,
    `trades_truncated`, `trades_full_unavailable`, `corporate_actions_unavailable`);
    `flags` guarda só o que já existia."""

    p_itm_rn: float | None = None
    """`N(d2)` (call) / `N(−d2)` (put) com F, K, σ e t **gravados** (F18.14, ADR-099).

    Medida neutra ao risco, não é previsão. Adimensional em `[0, 1]`; `F` vem do
    forward gravado de `metrics_term` daquele vencimento (nunca de paridade
    reconstruída na leitura) e `σ = iv_pct/100`. `None` com `no_iv`/`no_forward`
    em `p_itm_rn_flags` quando falta insumo — não entra na lista de `sort`."""

    p_itm_rn_flags: list[str] = field(default_factory=list)
    """Flags só da probabilidade (`no_iv`, `no_forward`); não mexem em `flags`."""

    liquidity_tier: str | None = None
    """Faixa A/B/C calculada na leitura (ADR-110); `null` só com `tier_unavailable`."""
    liquidity_tier_flags: list[str] = field(default_factory=list)
    """Flags do tier, separadas para não alterar a lista `flags` antiga."""


@dataclass(frozen=True, slots=True)
class ChainResult:
    """A cadeia filtrada + o total **antes** do corte de `max_rows`."""

    ticker: str
    as_of_session: date
    model_version: int
    rows: list[ChainRow]
    total: int
    notes: list[str]


@dataclass(frozen=True, slots=True)
class LiquidSeriesRow:
    """Uma série líquida da sessão, ordenada por volume financeiro (F5-E).

    `volume_brl` vem do COTAHIST (`volume / 100`, já com FATCOT); nunca é
    reconstituído. Preço/book/spread seguem o `chain`: bid/ask zero viram `None`
    e o spread percentual usa o meio do book, não o fechamento usado na IV.
    """

    underlying: str
    ticker: str
    side: str
    style: str | None
    strike_brl: float
    maturity: date
    volume_brl: float
    trades: int
    trades_full: int | None = None
    """Negócios sem truncamento (`trades_bdi`, F18.3); `None` + `trades_full_unavailable`."""
    flow_flags: list[str] = field(default_factory=list)
    """Flags de fluxo da F18.3 (`trades_full_unavailable`, `trades_truncated`)."""
    spread_brl: float | None = None
    spread_pct: float | None = None
    iv_pct: float | None = None
    delta: float | None = None
    is_liquid: bool = True
    flags: list[str] = field(default_factory=list)
    liquidity_tier: str | None = None
    """Faixa A/B/C calculada na leitura (ADR-110); `null` só com `tier_unavailable`."""
    liquidity_tier_flags: list[str] = field(default_factory=list)
    """Flags do tier, separadas para não alterar a lista `flags` antiga."""


@dataclass(frozen=True, slots=True)
class LiquidSeriesResult:
    """Top de séries líquidas + total antes do corte (meta honesto)."""

    as_of_session: date
    model_version: int
    rows: list[LiquidSeriesRow]
    total: int
    notes: list[str]


@dataclass(frozen=True, slots=True)
class EntrySheetRow:
    """Uma série da ficha de entrada (F19.1/2), preço em R$ por ação.

    Todos os campos do contrato `f19.md` §3.1 vêm aqui; os de ausência saem
    `None` com a flag em `flags` (ou em `p_itm_rn_flags`/`flow_flags`, para não
    mexer nas listas antigas de `chain`/`series`). `exp_move_1s` é a fração do
    **mesmo vencimento** gravada em `metrics_term`.
    """

    ticker: str
    underlying: str
    side: str
    style: str | None
    maturity: date
    strike_brl: float | None
    t: float | None
    du: int | None
    iv_pct: float | None
    delta: float | None
    theta_brl: float | None
    spot_brl: float | None
    bid_brl: float | None
    ask_brl: float | None
    close_brl: float | None
    exp_move_1s: float | None
    forward_brl: float | None
    entry_price_brl: float | None
    entry_from_close: bool
    breakeven_brl: float | None
    breakeven_move_pct: float | None
    breakeven_move_sigma: float | None
    theta_pct_premium: float | None
    elasticity: float | None
    roundtrip_cost_pct: float | None
    p_itm_rn: float | None
    p_itm_rn_flags: list[str]
    is_liquid: bool
    liquidity_tier: str | None
    oi_qty: int | None
    oi_change_5d_qty: int | None
    trades_5d: int | None
    trades_full: int | None
    events_before_expiry: list[dict[str, object]]
    flags: list[str]
    flow_flags: list[str]


@dataclass(frozen=True, slots=True)
class EntrySheetResult:
    """Ficha filtrada/ordenada, paginada antes do corte de 60 KB."""

    as_of_session: date
    model_version: int
    rows: list[EntrySheetRow]
    total: int
    notes: list[str]
    sort_requested: bool


@dataclass(frozen=True, slots=True)
class FilterView:
    """Uma versão de filtro salvo, pronta para a borda (F19.4, contrato §3.2).

    `active` é **derivado** (é a última versão do nome); `archived_at` existe no
    contrato e fica sempre `None` neste pacote — "arquivar" exigiria `UPDATE`,
    proibido pela ADR-107.
    """

    id: str
    name: str
    version: int
    definition: list[dict[str, object]]
    level: str | None
    created_at: dt.datetime
    archived_at: dt.datetime | None
    active: bool


@dataclass(frozen=True, slots=True)
class FilterMatchResult:
    """Acertos de um filtro numa sessão (F19.5): linhas do `screen` ou da ficha.

    `rows` já sai JSON-ready (`jsonable` + `filter_values`); `total` é o número
    **antes** da página. `counts` publica o denominador honesto (`papers_evaluated`
    /`papers_matched`; `series_evaluated`/`series_matched` no nível série).
    """

    as_of_session: date
    model_version: int
    filter: FilterView
    level: str
    rows: list[dict[str, object]]
    total: int
    counts: dict[str, int]
    notes: list[str]
    flags: list[str]



@dataclass(frozen=True, slots=True)
class PositionMark:
    """Marcação EOD de uma perna de posição (F6); ausência vira `None` + flag."""

    leg_id: str
    ticker: str
    mark_brl: float | None
    strike_brl: float | None
    iv_pct: float | None
    delta: float | None
    gamma: float | None
    theta_brl: float | None
    vega_brl: float | None
    spread_brl: float | None
    spread_pct: float | None
    one_sided: bool
    flags: list[str]


@dataclass(frozen=True, slots=True)
class PositionSummary:
    """Linha da Carteira: posição aberta/fechada com marcação e alertas."""

    id: str
    underlying: str
    kind: str
    status: str
    opened_session: date
    closed_session: date | None
    capital_committed_brl: float | None
    capital_limit_brl: float | None
    pnl_brl: float | None
    pnl_pct: float | None
    pnl_frac: float | None
    delta: float | None
    delta_exposure_brl: float | None
    gamma: float | None
    theta_brl: float | None
    vega_brl: float | None
    days_to_expiry: int | None
    maturity: date | None
    breakeven_brl: list[float]
    flags: list[str]
    notes: str | None


@dataclass(frozen=True, slots=True)
class PositionDetail(PositionSummary):
    """Posição + pernas, marcas, tese e payoff no vencimento."""

    session: date
    model_version: int
    legs: list[dict[str, object]]
    marks: list[PositionMark]
    breakeven_brl: list[float]
    entry_iv_atm_30d: float | None
    current_iv_atm_30d: float | None
    prediction: PredictionRecord | None
    thesis_line: str
    payoff: list[PayoffPoint]


@dataclass(frozen=True, slots=True)
class PortfolioTotals:
    """Agregados das posições abertas; `None` quando alguma marca falta."""

    open_positions: int
    capital_committed_brl: float | None
    pnl_brl: float | None
    pnl_pct: float | None
    pnl_frac: float | None
    delta: float | None
    delta_exposure_brl: float | None
    gamma: float | None
    theta_brl: float | None
    vega_brl: float | None
    flags: list[str]


@dataclass(frozen=True, slots=True)
class Portfolio:
    """Carteira read-only: resumos + totais e total antes do corte."""

    session: date
    model_version: int
    positions: list[PositionSummary]
    total: int
    totals: PortfolioTotals


@dataclass(frozen=True, slots=True)
class BriefDetail:
    """Resumo do dia (F17.9): seções em ordem fixa, só leitura do que já existe."""

    session: date
    model_version: int
    sections: dict[str, object]


@dataclass(frozen=True, slots=True)
class PredictionObservation:
    """Valor observado de uma métrica suportada, já na unidade da previsão."""

    underlying: str
    metric: str
    value: float
    unit: str
    source: str
    model_version: int


@dataclass(frozen=True, slots=True)
class DecisionSummary:
    """Evento de decisão + previsão/desfecho derivado quando existem."""

    id: str
    underlying: str
    session: date
    decision_type: str
    context: str
    notes: str
    position_id: str | None
    created_at: dt.datetime
    as_of_session: date
    model_version: int
    prediction: PredictionRecord | None = None


@dataclass(frozen=True, slots=True)
class JournalPage:
    """Página de decisões; total conta o recorte inteiro antes da paginação."""

    as_of_session: date
    model_version: int
    decisions: list[DecisionSummary]
    total: int


@dataclass(frozen=True, slots=True)
class CalibrationCounts:
    n: int
    hit: int
    miss: int
    void: int
    hit_rate_pct: float | None
    void_reasons: list[dict[str, object]]


@dataclass(frozen=True, slots=True)
class CalibrationGroup(CalibrationCounts):
    metric: str
    unit: str
    horizon_sessions: int


@dataclass(frozen=True, slots=True)
class CalibrationReport:
    """Calibração das previsões do dono, sem classe de sinal ou ranking."""

    as_of_session: date
    model_version: int
    groups: list[CalibrationGroup]
    total: int
    totals: CalibrationCounts


@dataclass(frozen=True, slots=True)
class SeriesPoint:
    """Um dia de uma série (F3.2): preço em R$/ação, IV em % a.a.

    `metrics_series` só tem linha em dia **com negócio**. `session_index` é a
    posição da data no calendário do lake a partir do primeiro ponto do
    histórico devolvido (0, 1, …): saltos no índice são pregões sem negócio.
    `leg_id`/`strike_brl` são os da data — o strike muda no meio da vida
    (armadilha 2), e preço de pernas diferentes não se compara.
    """

    date: date
    close_brl: float | None
    mid_brl: float | None
    iv_pct: float | None
    delta: float | None
    session_index: int | None = None
    leg_id: str | None = None
    strike_brl: float | None = None


@dataclass(frozen=True, slots=True)
class SeriesDetail:
    """Identidade + última linha + histórico de uma série (`ticker`, `maturity`).

    `underlying` é o ativo-objeto resolvido pelo ISIN no dia da última linha;
    nunca é inferido pelo prefixo do ticker da opção.
    """

    underlying: str | None
    ticker: str
    maturity: date
    side: str
    style: str | None
    strike_brl: float
    leg_id: str
    t: float
    is_liquid: bool
    flags: list[str]
    gamma: float | None
    theta_brl: float | None
    vega_brl: float | None
    last: SeriesPoint
    history: list[SeriesPoint]
    as_of_session: date
    model_version: int
    iv_fwd_sensitivity_pts: float | None = None
    """Sensibilidade da IV ao forward na última linha da série (F11.1)."""
    iv_site_pct: float | None = None
    """IV no padrão dos sites na última linha da série (F11.3, ADR-063)."""
    roundtrip_vol_pts: float | None = None
    """Custo de ida e volta em pontos de vol na última linha (F15.13, §4.9)."""
    volume_brl: float | None = None
    """Financeiro da série na sessão (`raw.volume / 100`, FATCOT já aplicado); `None` + `no_trade` (F17.2)."""
    trades: int | None = None
    """Negócios da série na sessão (COTAHIST); acima de 100 mil pode estar truncado."""
    trades_full: int | None = None
    """Negócios sem truncamento (`trades_bdi`, BDI); `None` + `trades_full_unavailable`."""
    trades_5d: int | None = None
    """Soma de negócios nas 5 sessões do lake que terminam na sessão (0 é contagem real)."""
    oi_qty: int | None = None
    """Posição em aberto da sessão, **na unidade do ativo-objeto (ações)**; `None` + `oi_unavailable`."""
    oi_refdate: date | None = None
    """Data do OI usado (= sessão); `None` junto com `oi_qty`."""
    oi_change_1d_qty: int | None = None
    """`oi_qty` menos o da sessão anterior do lake; `None` + `oi_change_unavailable`."""
    oi_change_5d_qty: int | None = None
    """`oi_qty` menos o de 5 sessões antes; `None` + `oi_change_unavailable`."""
    ex_div_before_expiry: bool | None = None
    """Provento em dinheiro **já declarado** com data ex até o vencimento (sem look-ahead);
    `None` + `corporate_actions_unavailable` sem a tabela."""
    ex_div_amount_brl: float | None = None
    """Soma bruta (JCP bruto) desses proventos; `None` quando `ex_div_before_expiry` não é `true`."""
    flow_flags: list[str] = field(default_factory=list)
    """Flags dos campos F17.2/F18.3 (`no_trade`, `oi_unavailable`, `oi_change_unavailable`,
    `trades_truncated`, `trades_full_unavailable`, `corporate_actions_unavailable`);
    `flags` guarda só o que já existia."""

    liquidity_tier: str | None = None
    """Faixa A/B/C calculada na leitura (ADR-110); `null` só com `tier_unavailable`."""
    liquidity_tier_flags: list[str] = field(default_factory=list)
    """Flags do tier, separadas para não alterar a lista `flags` antiga."""


ALL_CONTEXT_SECTIONS: tuple[str, ...] = (
    "price",
    "technical",
    "distribution",
    "market",
    "vol",
    "dividends",
    "events_ahead",
    "options_activity",
    "lending",
    "history_position",
    "changes",
)
"""Seções da tool `context` (contrato F15 §6) pedidas por padrão."""

OPT_IN_CONTEXT_SECTIONS: tuple[str, ...] = ("event_moves", "relative")
"""Seções que só saem quando pedidas por nome (contrato F17 §0.1: o padrão não muda).

`relative` (F19.12/ADR-111) traz `iv_rel_bova_pts`/`iv_rel_bova_pct_252` com
`n_obs_iv_rel_bova` e flags; BOVA11 é o benchmark, nunca IBOV11 (preço em pontos).
"""


@dataclass(frozen=True, slots=True)
class ContextEvent:
    """Um evento datado à frente do papel (F15.13, §6 `events_ahead`)."""

    date: date
    kind: str
    """`earnings` | `dividend` | `jcp` | `income` | `split` | `bonus` | `copom` |
    `fomc` | `ipca` | `payroll` | `expiry`."""
    label: str
    status: str
    """`actual` | `declared` | `estimated` | `macro` | `expiry`."""
    amount_brl: float | None = None
    source: str | None = None


@dataclass(frozen=True, slots=True)
class ContextDetail:
    """Contexto descritivo de um papel numa sessão EOD (F15.13, contrato §6).

    `sections` tem só as seções pedidas; cada valor é um `dict` (ou `None` quando
    a seção inteira não existe — ex.: aluguel sem fonte). `flags` reúne as flags
    de §5 que apareceram; `notes` explica seção nula, nunca inventa número.
    """

    ticker: str
    as_of_session: date
    model_version: int
    stock_version: int | None
    in_universe: bool
    sections: dict[str, object]
    flags: list[str]
    notes: list[str]
    horizon_days: int = 45
    """Horizonte pedido para `events_ahead` (contrato §6); publicado mesmo quando a
    seção não foi pedida, para o consumidor saber qual horizonte a chamada usou."""


@dataclass(frozen=True, slots=True)
class StrikeEventRow:
    """Um evento de ajuste de strike do papel (B2, §6.6)."""

    date: date
    kind: str
    delta_strike: int | None
    factor: float | None
    n_series: int
    ambiguous: bool


@dataclass(frozen=True, slots=True)
class EarningsEventRow:
    """Uma data do calendário da CVM (`actual`) ou estimada (`estimated`)."""

    date: date
    ref_period: date
    kind: str


@dataclass(frozen=True, slots=True)
class EventsDetail:
    """Vencimentos, eventos de strike e resultados de um papel (`events`)."""

    ticker: str
    as_of_session: date
    model_version: int
    maturities: list[date]
    strike_events: list[StrikeEventRow]
    earnings: list[EarningsEventRow]
    next_earnings: EarningsEventRow | None
    notes: list[str]


@dataclass(frozen=True, slots=True)
class PricePoint:
    """Uma sessão do lake na janela do gráfico do papel (mercado `010`).

    `close_brl`/`open_brl` já estão na **escala da última sessão** (fator de
    desdobramento/grupamento do B2 aplicado às barras anteriores ao evento);
    proventos **não** são descontados. `adj_factor` é o multiplicador aplicado
    (1,0 sem evento de escala depois da data). Sessão sem negócio no papel:
    preços `None` e `traded=False` — a lacuna é dado, não zero.
    """

    date: date
    close_brl: float | None
    open_brl: float | None
    adj_factor: float
    traded: bool


@dataclass(frozen=True, slots=True)
class PriceMark:
    """Marca no gráfico do papel: evento do B2, resultado da CVM ou salto sem evento.

    `kind`: `dividend` (`value` = provento por ação em R$, medido no strike),
    `scale` (`value` = fator de preço), `indeterminate` (`value` None),
    `earnings` (`value` None; `detail` = `actual`/`estimated`) e `gap`
    (`value` = razão abertura ÷ fechamento anterior, já na mesma escala).
    """

    date: date
    kind: str
    value: float | None
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class PricesDetail:
    """Fechamentos do papel nas últimas `days` sessões do lake + marcas (`prices`)."""

    ticker: str
    as_of_session: date
    model_version: int
    points: list[PricePoint]
    marks: list[PriceMark]
    flags: list[str]
    notes: list[str]


@dataclass(frozen=True, slots=True)
class StructureLegInput:
    """Uma perna pedida pelo chamador, já normalizada (contrato onda-j §2).

    `quantity` é **número de ações** (inteiro > 0): 1 contrato padrão = `quantity: 100`
    e nada é multiplicado por 100 em lugar nenhum (§0.7). A resolução do papel e o
    preço da sessão acontecem em `QueryService.structure_eval`.
    """

    kind: str
    """`option` | `stock`."""

    ticker: str
    side: str
    """`long` | `short`."""

    quantity: int


@dataclass(frozen=True, slots=True)
class LegExecutability:
    """Executabilidade de **uma** perna resolvida (Fase D) — informativo, não impacto.

    `is_liquid` é o marcador gravado da série (§6.9, `metrics_series`): a perna de
    ação é sempre `True` (o gate é da grade de opções; o que se mede nela é o
    volume). `reason` só existe quando a perna de opção está fora da regra e diz
    **qual** critério falhou (`strike_zero`, `not_in_session`, `few_trades_5d`,
    `no_book`, `wide_spread`, `no_trade_today`); `None` na perna líquida.

    `requested_brl` é o financeiro pedido (`price_brl × quantity`, preço já por
    ação) e `volume_brl` o volume financeiro **da série na sessão**
    (`raw_cotahist.volume / 100`). `size_fits_volume` compara os dois — é **proxy
    de capacidade da sessão, não impacto estimado**: um pedido acima do volume
    negociado no dia não é ordem impossível, é ordem que exige mais de um dia.
    `None` quando a sessão não traz volume para o ticker (`volume_missing`).
    """

    ticker: str
    kind: str
    """`option` | `stock`."""

    is_liquid: bool
    reason: str | None
    quantity_requested: int
    requested_brl: float
    volume_brl: float | None
    size_fits_volume: bool | None
    flags: list[str]


@dataclass(frozen=True, slots=True)
class Executability:
    """Bloco `executability` do `structure_eval` (Fase D) — sempre presente.

    `all_legs_liquid` é `all(leg.is_liquid)` das pernas **resolvidas** e é a mesma
    verdade que a flag `illiquid_leg` de `StructureResult` (uma perna, um lugar).
    `executable` é o veredito do **gate de liquidez**: todas as pernas líquidas e,
    quando a estrutura tem opção, o papel com ao menos uma série líquida na sessão
    (`n_liquid_series > 0`). Estrutura só de ação não depende da grade de opções.

    `size_above_volume` **não** bloqueia (`proxy de volume, não impacto estimado`):
    pedido maior que o volume do dia continua executável ao longo de mais sessões.
    """

    all_legs_liquid: bool
    executable: bool
    n_liquid_series: int
    """Séries do papel com `is_liquid` gravado na sessão (filtro `refdate`)."""
    legs: list[LegExecutability]
    flags: list[str]


@dataclass(frozen=True, slots=True)
class StructureEval:
    """Resultado do `structure_eval` + a sessão e o modelo que o produziram (F4.2).

    `result` é puro (`derive/structure.py`); `notes` explica o que as flags dizem
    (perna ilíquida, cenários indisponíveis e o motivo, `capital_over`) sem virar
    número novo. `model_version` é o das tabelas derivadas — `structure_version`
    viaja dentro de `result` e nunca entra nele (contrato §0.6).

    `cost` é o custo de **ida e volta** da estrutura (Fase C, `derive/cost.py`):
    componentes separados + `total_brl`, sempre presente como objeto — quando a
    tabela não está configurada ou falta book/volume, os componentes são `None`
    com a flag e o total é `None` (nunca zero silencioso). O payoff de `result`
    continua **bruto**; o líquido é `pnl − cost.total_brl` (na borda).

    `executability` é o bloco da Fase D (gate de liquidez por perna + proxy de
    volume): sempre presente no resultado, inclusive quando a estrutura passa.
    """

    underlying: str
    as_of_session: date
    model_version: int
    result: StructureResult
    notes: list[str]
    executability: Executability
    cost: CostBreakdown | None = None


@dataclass(frozen=True, slots=True)
class _ScreenMetrics:
    """Colunas de `metrics_underlying` que o painel lê (uma linha por papel).

    Tipo interno: o painel é descritivo e repassa os valores como estão; nada
    aqui é recalculado (contrato §4). `forward_cents` em centavos, como no lake.
    """

    underlying: str
    spot_cents: float | None
    iv_atm_30d: float | None
    iv_rank_252: float | None
    iv_pct_252: float | None
    rv20: float | None
    rv30: float | None
    rv60: float | None
    vrp: float | None
    vrp_z_252: float | None
    rr25: float | None
    bfly25: float | None
    ts_slope_30_90: float | None
    exp_move_1s_30d: float | None
    implied_div_yield_30d: float | None
    days_to_liquidate: float | None
    forward_cents: float | None
    rate_source: str | None
    flags: tuple[str, ...]
    model_version: int


class QueryService:
    """Leitura do lake: uma classe, um arquivo, nenhuma query fora daqui."""

    def __init__(self, data_dir: Path, database_url: str | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.journal = JournalStore(database_url)
        self._health_lock = threading.Lock()
        self._health_compute_lock = threading.Lock()
        self._health_cache: tuple[tuple[object, ...], Health] | None = None

    # ---------------------------- calendário ---------------------------- #

    def lake_calendar(self, year: int | None = None) -> list[date]:
        """Datas com dado no lake, em ordem — o calendário que o `prepare` usa.

        Sem partição para o ano pedido devolve lista vazia (não é erro: o lake
        pode simplesmente não ter aquele ano); Parquet ilegível continua sendo
        `SourceFailure` do `store`.
        """
        paths = self._partitions(year)
        if not paths:
            return []
        rows = self._fetch("SELECT DISTINCT refdate FROM read_parquet(?) ORDER BY 1", paths)
        return [row[0] for row in rows]

    def counts_by_date(self, year: int | None = None) -> dict[date, int]:
        """Linhas por `refdate` (todas as sessões, ordenadas) das partições do ano."""
        paths = self._partitions(year)
        if not paths:
            return {}
        rows = self._fetch(
            "SELECT refdate, count(*) FROM read_parquet(?) GROUP BY 1 ORDER BY 1", paths
        )
        return {row[0]: int(row[1]) for row in rows}

    def spot_tickers(self, year: int | None = None) -> list[str]:
        """Tickers do mercado à vista (`010`) presentes no lake — base do earnings."""
        paths = self._partitions(year)
        if not paths:
            return []
        rows = self._fetch(
            "SELECT DISTINCT ticker FROM read_parquet(?) WHERE tpmerc = '010' ORDER BY 1",
            paths,
        )
        return [str(row[0]) for row in rows]

    def open_interest_dates(self, year: int | None = None) -> list[date]:
        """Datas com posições em aberto gravadas; vazio se o OI nunca foi baixado."""
        paths = self._oi_partitions(year)
        if not paths:
            return []
        rows = self._fetch("SELECT DISTINCT refdate FROM read_parquet(?) ORDER BY 1", paths)
        return [row[0] for row in rows]

    def trades_bdi_dates(self) -> list[date]:
        """Datas com negócios do BDI gravados (`trades_bdi`); vazio se nunca baixou."""
        paths = self._partitions_for("trades_bdi", None)
        if not paths:
            return []
        rows = self._fetch("SELECT DISTINCT refdate FROM read_parquet(?) ORDER BY 1", paths)
        return [row[0] for row in rows]

    def trades_bdi_on(self, refdate: date) -> dict[str, int]:
        """`{ticker: trades_full}` da sessão (F18.3); vazio quando não há linha no dia.

        Ausência é honesta: o consumidor expõe `trades_full = null` +
        `trades_full_unavailable`. A tabela é lida por partição do **ano** da
        sessão; nenhuma reconstrução de COTAHIST.
        """
        paths = self._partitions_for("trades_bdi", refdate.year)
        if not paths:
            return {}
        rows = self._fetch(
            "SELECT ticker, trades_full FROM read_parquet(?) WHERE refdate = ?",
            paths,
            refdate,
        )
        return {str(ticker): int(trades) for ticker, trades in rows}

    def metrics_last_session(self) -> date | None:
        """Maior `refdate` de `metrics_underlying`; `None` quando a tabela não existe.

        Consulta de agregação (`max`) sobre as partições: não carrega as linhas. É
        a âncora do `oi_pending_session` (uma sessão só entra na fila do OI tardio
        depois de ter métrica — `docs/contratos/f18.md` §3.1).
        """
        paths = self._partitions_for("metrics_underlying", None)
        if not paths:
            return None
        rows = self._fetch("SELECT max(refdate) FROM read_parquet(?)", paths)
        return rows[0][0] if rows and rows[0][0] is not None else None

    def oi_pending_session(
        self,
        sessions: Sequence[date] | None = None,
        *,
        lookback: int = LATE_OI_LOOKBACK_SESSIONS,
    ) -> date | None:
        """Última sessão **com métrica e sem OI** dentro da janela D-21 (F18.2).

        `sessions` é o calendário do lake (por padrão, `lake_calendar()`): a janela
        é o recorte das últimas `lookback` sessões e o relógio não entra. Só conta
        sessão `≤ metrics_last_session` — sessão nova ainda sem métrica não é
        "OI tardio", é sessão que o `prepare` ainda vai calcular. Devolve a mais
        recente da fila (o chamador resolve uma por ciclo) ou `None`.

        Leitura de `open_interest`/`metrics_underlying` quebrada é
        `SourceFailure` — o `health` a converte em `{"error": …}` no item.
        """
        calendar = list(sessions) if sessions is not None else self.lake_calendar()
        if not calendar:
            return None
        last_metrics = self.metrics_last_session()
        if last_metrics is None:
            return None
        known = set(self.open_interest_dates())
        window = [day for day in calendar[-int(lookback) :] if day <= last_metrics]
        for day in reversed(window):
            if day not in known:
                return day
        return None

    def open_interest_totals(self, dates: Iterable[date]) -> dict[date, dict[str, int]]:
        """`{refdate: {ticker: total_qty}}` das datas pedidas (só `total_qty` não nulo).

        `total_qty` é `Total de posições`, na unidade do ativo-objeto (ações): é a
        coluna certa para opção de ação, onde `Contratos em aberto` vem vazio em
        100% das linhas (AGENTS.md, medido no B5).
        """
        wanted = sorted(set(dates))
        if not wanted:
            return {}
        paths = self._oi_partitions(None)
        if not paths:
            return {}
        rows = self._fetch(
            "SELECT refdate, ticker, total_qty FROM read_parquet(?) "
            "WHERE total_qty IS NOT NULL AND refdate IN (SELECT unnest(?::DATE[])) "
            "ORDER BY refdate, ticker",
            paths,
            wanted,
        )
        totals: dict[date, dict[str, int]] = {}
        for refdate, ticker, quantity in rows:
            totals.setdefault(refdate, {})[str(ticker)] = int(quantity)
        return totals

    # ---------------------- leituras tipadas (Onda F) -------------------- #

    def options_on(self, refdate: date) -> list[OptionDay]:
        """Linhas de opção (`070`/`080`) de `refdate`, juntadas ao leg e ao spot.

        Origens e regras:

        - **leg** (`data/legs`) é a autoridade de fronteira: `strike`,
          `distribution_id`, `side`, `style` e `leg_id` vêm dele, não do raw;
          `strike_raw` traz o strike do `raw_cotahist` do dia para o pipeline
          detectar divergência (§4.8: o leg manda, a linha ganha `leg_mismatch`);
        - **papel**: resolvido pelo `isin_underlying` da opção contra a linha à
          vista (`010`, caindo para `020`) do **mesmo dia** — `ticker → underlying`
          não é persistido em lugar nenhum (§4.1); `010` tem precedência;
        - **descarte documentado**: opção cujo `isin_underlying` não casa com
          nenhuma linha `010`/`020` do dia **sai do retorno**. Não se inventa
          papel (o universo é de ações/units/ETFs com spot no dia) e não se
          devolve campo "não resolvido" — o número fica visível no F1b como
          diferença entre linhas de opção do dia e linhas retornadas;
        - `strike <= 0` **não** é filtrado aqui (IBOV órfã): o pipeline filtra e
          conta (§4.5, passo 2);
        - preço em centavos, `quote_factor` sem aplicar; `None` não aparece
          neste tipo — linha de opção sem `maturity` no leg não existe no lake.

        Falha de leitura (partição ausente/corrompida) é `SourceFailure`
        (`lake_missing`/`storage_error`), nunca lista vazia disfarçada.
        """
        raw_paths = self._partitions(refdate.year)
        if not raw_paths:
            raise _missing_lake_failure(self.data_dir)
        leg_paths = self._legs_partitions(refdate.year)
        if not leg_paths:
            raise SourceFailure(
                SourceError(
                    code="lake_missing",
                    message=(
                        f"partição de legs de {refdate.year} não existe em {self.data_dir / 'legs'}"
                    ),
                    hint="rode `b3o prepare` para derivar os legs do ano",
                )
            )
        sql = (
            "WITH options AS ("
            "  SELECT ticker, refdate, maturity, strike, quote_factor, close, avg,"
            "         best_bid, best_ask, trades, volume, isin_underlying"
            "  FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('070', '080') AND isin_underlying <> ''"
            "), legs AS ("
            "  SELECT ticker, refdate, leg_id, leg_index, side, style, strike, distribution_id,"
            "         maturity"
            "  FROM read_parquet($legs)"
            "  WHERE refdate = $day"
            "), spot AS ("
            "  SELECT refdate, ticker, tpmerc, close, isin_underlying,"
            "         CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END AS preference"
            "  FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('010', '020') AND isin_underlying <> ''"
            "), spot_best AS ("
            "  SELECT refdate, ticker, tpmerc, close, isin_underlying FROM ("
            "    SELECT *, row_number() OVER ("
            "      PARTITION BY refdate, isin_underlying ORDER BY preference"
            "    ) AS rn FROM spot"
            "  ) WHERE rn = 1"
            ")"
            " SELECT o.refdate, o.ticker, l.maturity, l.side, l.style, l.leg_id, l.leg_index,"
            "        l.strike, o.strike, l.distribution_id, o.quote_factor, o.close, o.avg,"
            "        o.best_bid, o.best_ask, o.trades, o.volume, o.isin_underlying,"
            "        s.ticker, s.tpmerc, s.close"
            " FROM options o"
            " JOIN legs l ON l.ticker = o.ticker AND l.refdate = o.refdate"
            " LEFT JOIN spot_best s ON s.refdate = o.refdate"
            "                      AND s.isin_underlying = o.isin_underlying"
            " ORDER BY o.ticker, l.maturity, l.leg_index"
        )
        rows = self._fetch_named(
            sql,
            {
                "raw": [str(path) for path in raw_paths],
                "legs": [str(path) for path in leg_paths],
                "day": refdate,
            },
        )
        result: list[OptionDay] = []
        for row in rows:
            if row[18] is None:  # LEFT JOIN sem spot: opção sem papel resolvido sai
                continue
            result.append(
                OptionDay(
                    refdate=row[0],
                    ticker=str(row[1]),
                    maturity=row[2],
                    side=str(row[3]),
                    style=None if row[4] is None else str(row[4]),
                    leg_id=str(row[5]),
                    leg_index=int(row[6]),
                    strike=int(row[7]),
                    strike_raw=int(row[8]),
                    distribution_id=str(row[9]),
                    quote_factor=int(row[10]),
                    close=int(row[11]),
                    avg=int(row[12]),
                    best_bid=int(row[13]),
                    best_ask=int(row[14]),
                    trades=int(row[15]),
                    volume=int(row[16]),
                    isin_underlying=str(row[17]),
                    underlying=str(row[18]),
                    underlying_market=str(row[19]),
                    spot_close=int(row[20]),
                )
            )
        return result

    def spot_bars(self, underlying: str, start: date, end: date) -> list[SpotBar]:
        """OHLC do papel entre `start` e `end` (inclusive), uma barra por sessão.

        Mercado `010` tem precedência sobre `020` quando o papel negociou nos dois
        no mesmo dia (§6.1: nunca somar os dois); `market` diz qual entrou. Sem
        linha no intervalo, lista vazia — ausência de negócio não é erro.
        """
        years = range(start.year, end.year + 1)
        paths = [path for year in years for path in self._partitions(year)]
        if not paths:
            return []
        sql = (
            "SELECT refdate, open, high, low, close, tpmerc, qty, volume, trades FROM ("
            "  SELECT refdate, open, high, low, close, tpmerc, qty, volume, trades,"
            "         row_number() OVER ("
            "           PARTITION BY refdate ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END"
            "         ) AS rn"
            "  FROM read_parquet(?)"
            "  WHERE ticker = ? AND tpmerc IN ('010', '020') AND refdate BETWEEN ? AND ?"
            ") WHERE rn = 1 ORDER BY refdate"
        )
        rows = self._fetch(sql, paths, underlying, start, end)
        return [
            SpotBar(
                refdate=row[0],
                open=int(row[1]),
                high=int(row[2]),
                low=int(row[3]),
                close=int(row[4]),
                market=str(row[5]),
                qty=int(row[6]),
                volume=int(row[7]),
                trades=int(row[8]),
            )
            for row in rows
        ]

    def spot_bars_many(
        self, underlyings: Sequence[str], start: date, end: date
    ) -> dict[str, list[SpotBar]]:
        """`spot_bars` de vários papéis numa consulta só (mesma regra, mesma ordem).

        Equivale a chamar `spot_bars(papel, start, end)` para cada papel: a
        precedência `010` → `020` é por `(ticker, refdate)` e cada lista sai em
        ordem de `refdate`. Existe para o `b3o metrics` não varrer o COTAHIST
        inteiro uma vez por papel (~1,5 s por consulta no bind, medido em
        28/11/2026: ~190 papéis custavam ~5 min antes do 1º bloco). Papel sem
        linha no intervalo volta com lista vazia.
        """
        wanted = sorted({str(ticker) for ticker in underlyings})
        result: dict[str, list[SpotBar]] = {ticker: [] for ticker in wanted}
        if not wanted:
            return result
        years = range(start.year, end.year + 1)
        paths = [path for year in years for path in self._partitions(year)]
        if not paths:
            return result
        sql = (
            "SELECT ticker, refdate, open, high, low, close, tpmerc, qty, volume, trades FROM ("
            "  SELECT ticker, refdate, open, high, low, close, tpmerc, qty, volume, trades,"
            "         row_number() OVER ("
            "           PARTITION BY ticker, refdate"
            "           ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END"
            "         ) AS rn"
            "  FROM read_parquet(?)"
            "  WHERE ticker IN (SELECT unnest(?::VARCHAR[])) AND tpmerc IN ('010', '020')"
            "    AND refdate BETWEEN ? AND ?"
            ") WHERE rn = 1 ORDER BY ticker, refdate"
        )
        for row in self._fetch(sql, paths, wanted, start, end):
            result[str(row[0])].append(
                SpotBar(
                    refdate=row[1],
                    open=int(row[2]),
                    high=int(row[3]),
                    low=int(row[4]),
                    close=int(row[5]),
                    market=str(row[6]),
                    qty=int(row[7]),
                    volume=int(row[8]),
                    trades=int(row[9]),
                )
            )
        return result

    def stock_bars_many(
        self, tickers: Sequence[str], start: date, end: date
    ) -> dict[str, list[StockBar]]:
        """OHLCV + `avg` + ISIN de vários papéis, numa consulta só (F15.2).

        Copia a SQL de `spot_bars_many`: mesma precedência `010` → `020` por
        `(ticker, refdate)`, mesma ordem (`ticker, refdate`) e o mesmo recorte de
        datas. `avg` e `isin_underlying` são as duas colunas a mais. Papel sem
        linha no intervalo volta com lista vazia; `spot_bars_many` não é tocado.
        """
        wanted = sorted({str(ticker) for ticker in tickers})
        result: dict[str, list[StockBar]] = {ticker: [] for ticker in wanted}
        if not wanted:
            return result
        years = range(start.year, end.year + 1)
        paths = [path for year in years for path in self._partitions(year)]
        if not paths:
            return result
        sql = (
            "SELECT ticker, refdate, open, high, low, avg, close, tpmerc, qty, volume, "
            "isin_underlying FROM ("
            "  SELECT ticker, refdate, open, high, low, avg, close, tpmerc, qty, volume,"
            "         isin_underlying,"
            "         row_number() OVER ("
            "           PARTITION BY ticker, refdate"
            "           ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END"
            "         ) AS rn"
            "  FROM read_parquet(?)"
            "  WHERE ticker IN (SELECT unnest(?::VARCHAR[])) AND tpmerc IN ('010', '020')"
            "    AND refdate BETWEEN ? AND ?"
            ") WHERE rn = 1 ORDER BY ticker, refdate"
        )
        for row in self._fetch(sql, paths, wanted, start, end):
            result[str(row[0])].append(
                StockBar(
                    refdate=row[1],
                    open=int(row[2]),
                    high=int(row[3]),
                    low=int(row[4]),
                    avg=int(row[5]),
                    close=int(row[6]),
                    market=str(row[7]),
                    qty=int(row[8]),
                    volume=int(row[9]),
                    isin=str(row[10]),
                )
            )
        return result

    def option_trades_on(self, refdate: date) -> dict[str, int]:
        """`ticker -> trades` das opções (`070`/`080`) de **uma** sessão.

        Mesma regra do `series_history` para a linha do dia: se o lake tiver a
        mesma `(ticker, refdate)` duas vezes, fica a de maior `volume`. É o
        insumo do `Σ trades` de 5 sessões (§6.9) do `b3o metrics`, que guarda
        cada sessão uma vez e soma a janela em memória em vez de reler 5
        sessões por dia. Série sem negócio na sessão não aparece no mapa.
        """
        paths = self._partitions(refdate.year)
        if not paths:
            return {}
        rows = self._fetch(
            "SELECT ticker, trades FROM ("
            "  SELECT ticker, trades,"
            "         row_number() OVER (PARTITION BY ticker, refdate ORDER BY volume DESC) AS rn"
            "  FROM read_parquet(?)"
            "  WHERE tpmerc IN ('070', '080') AND refdate = ?"
            ") WHERE rn = 1",
            paths,
            refdate,
        )
        return {str(ticker): int(trades) for ticker, trades in rows}

    def spot_bars_in_market(
        self, underlying: str, start: date, end: date, market: str
    ) -> list[SpotBar]:
        """OHLC do papel **num mercado só** (`010` ou `020`), entre `start` e `end`.

        O backtest (F1b) usa o mesmo mercado da linha de métrica (`underlying_market`):
        misturar lote padrão com fracionário na mesma série de RV criaria retorno
        artificial de um mercado para o outro. Diferente de `spot_bars`, não há
        preferência nem `row_number` — o mercado é fixo. Sem linha no intervalo,
        lista vazia (ausência de negócio não é erro).
        """
        years = range(start.year, end.year + 1)
        paths = [path for year in years for path in self._partitions(year)]
        if not paths:
            return []
        rows = self._fetch(
            "SELECT refdate, open, high, low, close, tpmerc, qty, volume, trades "
            "FROM read_parquet(?) "
            "WHERE ticker = ? AND tpmerc = ? AND refdate BETWEEN ? AND ? "
            "ORDER BY refdate",
            paths,
            underlying,
            market,
            start,
            end,
        )
        return [
            SpotBar(
                refdate=row[0],
                open=int(row[1]),
                high=int(row[2]),
                low=int(row[3]),
                close=int(row[4]),
                market=str(row[5]),
                qty=int(row[6]),
                volume=int(row[7]),
                trades=int(row[8]),
            )
            for row in rows
        ]

    def rates_curve(self, refdate: date) -> list[RateNode]:
        """Nós da curva da sessão, ordenados por `du`; `[]` quando não há curva.

        `rate_annual` em **% a.a.** em todas as fontes (o F1b divide por 100 no
        `DF`). Lista vazia é a resposta honesta de "esta sessão não tem curva":
        quem consome marca `no_rates` e deixa IV/forward como `None` (§4.4) —
        nunca `DF = 1`.
        """
        paths = self._partitions_for("rates_di", refdate.year)
        if not paths:
            return []
        rows = self._fetch(
            "SELECT du, rate_annual, source FROM read_parquet(?) "
            "WHERE refdate = ? ORDER BY du, source",
            paths,
            refdate,
        )
        return [
            RateNode(du=int(row[0]), rate_annual=float(row[1]), source=str(row[2])) for row in rows
        ]

    def strike_events(self, years: Sequence[int] | None = None) -> list[EventRow]:
        """Todas as linhas de `strike_events` (eventos de ajuste do B2).

        `years` filtra pelo ano da **data do evento**; `None` devolve o histórico
        inteiro. Ano sem partição é "sem evento classificado" (o prepare grava
        partição vazia quando não há ajuste), então a lista pode vir vazia sem
        erro. `delta_strike` é magnitude e `None` em `scale`/`indeterminate`
        (AGENTS: a direção só existe em `kind`).
        """
        paths = self._event_partitions()
        if not paths:
            return []
        rows = self._fetch(
            "SELECT underlying, date, kind, delta_strike, factor, n_series, ambiguous "
            "FROM read_parquet(?) ORDER BY date, underlying",
            paths,
        )
        wanted = None if years is None else {int(year) for year in years}
        result: list[EventRow] = []
        for row in rows:
            if wanted is not None and row[1].year not in wanted:
                continue
            result.append(
                EventRow(
                    underlying=str(row[0]),
                    date=row[1],
                    kind=str(row[2]),
                    delta_strike=None if row[3] is None else int(row[3]),
                    factor=None if row[4] is None else float(row[4]),
                    n_series=int(row[5]),
                    ambiguous=bool(row[6]),
                )
            )
        return result

    def earnings_rows(self, years: Sequence[int] | None = None) -> list[EarningsRow]:
        """Calendário da CVM (`data/earnings/part-0.parquet`), filtrado por ano.

        A tabela é única (ADR-010 item 2: sem `year=`); `years` filtra pelo ano de
        `date` (a data do resultado, não a de referência). Sem tabela gravada,
        lista vazia — e o `health` já acusa `earnings_missing`.
        """
        path = self.data_dir / "earnings" / "part-0.parquet"
        if not path.is_file():
            return []
        rows = self._fetch(
            "SELECT ticker, ref_period, date, kind FROM read_parquet(?) ORDER BY ticker, date",
            [path],
        )
        wanted = None if years is None else {int(year) for year in years}
        return [
            EarningsRow(
                ticker=str(row[0]),
                ref_period=row[1],
                date=row[2],
                kind=str(row[3]),
            )
            for row in rows
            if wanted is None or row[2].year in wanted
        ]

    def earnings_known_at(self, session: date) -> list[EarningsRow]:
        """Calendário de resultados como era **conhecido na sessão** (sem look-ahead).

        Sessão igual à última do lake: a tabela como está. Sessão passada: um `actual` com
        `date > sessão` ainda não era público — vira `estimated` com a data que o `prepare`
        calcularia então (`estimated_date`, a partir do `actual` do ano anterior se já era
        público; sem ele, a linha sai). Estimativa que cairia `<= sessão` sai também.
        """
        rows = self.earnings_rows()
        lake = self.lake_calendar()
        if not lake or session >= lake[-1]:
            return rows
        known = {
            (row.ticker, row.ref_period): row.date
            for row in rows
            if row.kind == "actual" and row.date <= session
        }
        actual_by_ref = {
            (row.ticker, row.ref_period): row.date for row in rows if row.kind == "actual"
        }
        out: list[EarningsRow] = []
        for row in rows:
            if row.kind == "actual" and row.date <= session:
                out.append(row)
                continue
            if row.kind == "actual":
                source = actual_by_ref.get((row.ticker, _previous_year_ref(row.ref_period)))
                if source is None or source > session:
                    continue
                estimated = estimated_earnings_date(row.ref_period, source)
                if estimated > session and (row.ticker, row.ref_period) not in known:
                    out.append(
                        EarningsRow(
                            ticker=row.ticker,
                            ref_period=row.ref_period,
                            date=estimated,
                            kind="estimated",
                        )
                    )
            elif row.date > session:
                out.append(row)
        return sorted(out, key=lambda r: (r.ticker, r.ref_period, r.kind))

    def open_interest_on(self, refdate: date) -> dict[str, int]:
        """`ticker -> total_qty` da sessão (posição na unidade do ativo-objeto).

        `total_qty` é `Total de posições` (coberta + bloqueada + descoberta): a
        coluna certa para opção de ação, onde `Contratos em aberto` vem vazio em
        100% das linhas (AGENTS, medido no B5). Data sem OI devolve `{}` — o
        consumidor marca `oi_unavailable`/`None`, nunca zero (§6.9).
        """
        return self.open_interest_totals([refdate]).get(refdate, {})

    def series_history(
        self, tickers: Sequence[str], end: date, sessions: int
    ) -> dict[str, list[SeriesDay]]:
        """Últimas `sessions` sessões **do calendário do lake** até `end`, por série.

        O corte vem do calendário do próprio lake (`lake_calendar`), não de
        aritmética de calendário: feriado e sessão sem pregão não entram na
        contagem. Devolve uma entrada para **cada** ticker pedido, com lista
        possivelmente vazia (série ausente do recorte ≠ erro).

        Uma linha por `(ticker, refdate)` com `trades`, `close`, `best_bid` e
        `best_ask` (tpmerc `070`/`080`). Se o lake tiver a mesma `(ticker,
        refdate)` duas vezes (dado duplicado), fica a de maior `volume` — o
        volume é a fonte da verdade do negócio (AGENTS).
        """
        wanted = [str(ticker) for ticker in tickers]
        result: dict[str, list[SeriesDay]] = {ticker: [] for ticker in wanted}
        if not wanted or sessions <= 0:
            return result

        calendar_paths = [
            path
            for year in range(self._first_year(end), end.year + 1)
            for path in self._partitions(year)
        ]
        if not calendar_paths:
            return result
        days = [
            row[0]
            for row in self._fetch(
                "SELECT DISTINCT refdate FROM read_parquet(?) WHERE refdate <= ? ORDER BY 1",
                calendar_paths,
                end,
            )
        ]
        window = days[-sessions:]
        if not window:
            return result
        start, stop = window[0], window[-1]
        paths = [
            path for year in range(start.year, stop.year + 1) for path in self._partitions(year)
        ]
        if not paths:
            return result
        rows = self._fetch(
            "SELECT ticker, refdate, trades, close, best_bid, best_ask FROM ("
            "  SELECT ticker, refdate, trades, close, best_bid, best_ask, volume,"
            "         row_number() OVER (PARTITION BY ticker, refdate ORDER BY volume DESC) AS rn"
            "  FROM read_parquet(?)"
            "  WHERE tpmerc IN ('070', '080') AND refdate BETWEEN ? AND ?"
            "    AND ticker IN (SELECT unnest(?::VARCHAR[]))"
            ") WHERE rn = 1 ORDER BY ticker, refdate",
            paths,
            start,
            stop,
            wanted,
        )
        for ticker, refdate, trades, close, best_bid, best_ask in rows:
            result[str(ticker)].append(
                SeriesDay(
                    refdate=refdate,
                    ticker=str(ticker),
                    trades=int(trades),
                    close=int(close),
                    best_bid=int(best_bid),
                    best_ask=int(best_ask),
                )
            )
        return result

    def metrics_underlying_rows(
        self, start: date | None = None, end: date | None = None
    ) -> list[UnderlyingMetricRow]:
        """Linhas de `metrics_underlying` (F1b), ordenadas por `(refdate, underlying)`.

        `start`/`end` filtram o `refdate` (inclusive); `None` = sem corte. Sem
        partição devolve `[]` (o `metrics` nunca rodou — ausência, não erro).
        Parquet ilegível levanta `SourceFailure(storage_error)`. Uma ocorrência
        de `read_parquet(?)` por consulta: o binding posicional é seguro aqui
        (a armadilha do AGENTS é com **duas** tabelas na mesma consulta).
        """
        paths = self._partitions_for("metrics_underlying", None)
        if not paths:
            return []
        sql = (
            "SELECT refdate, underlying, underlying_market, iv_atm_30d, rv30, vrp, "
            "vrp_z_252, signal_class, model_version, rr25, rv20, skew_maturity, skew_t "
            "FROM read_parquet(?)"
        )
        params: list[object] = [[str(path) for path in paths]]
        clauses: list[str] = []
        if start is not None:
            clauses.append("refdate >= ?")
            params.append(start)
        if end is not None:
            clauses.append("refdate <= ?")
            params.append(end)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY refdate, underlying"
        rows = self._fetch(sql, paths, *params[1:])
        return [
            UnderlyingMetricRow(
                refdate=row[0],
                underlying=str(row[1]),
                underlying_market=str(row[2]),
                iv_atm_30d=None if row[3] is None else float(row[3]),
                rv30=None if row[4] is None else float(row[4]),
                vrp=None if row[5] is None else float(row[5]),
                vrp_z_252=None if row[6] is None else float(row[6]),
                signal_class=None if row[7] is None else str(row[7]),
                model_version=int(row[8]),
                rr25=None if row[9] is None else float(row[9]),
                rv20=None if row[10] is None else float(row[10]),
                skew_maturity=row[11],
                skew_t=None if row[12] is None else float(row[12]),
            )
            for row in rows
        ]

    # ----------------------- painel descritivo (F2) ---------------------- #

    def derived_model_version(self) -> int | None:
        """Maior `model_version` gravado em `metrics_underlying` ∪ `metrics_series`.

        É a versão que produziu os números que o painel mostra (F3.0). `None`
        quando nenhuma tabela derivada existe — ausência, não versão 1 inventada.
        As duas tabelas são lidas com parâmetros **nomeados** (a armadilha do
        DuckDB é com duas listas posicionais na mesma consulta).
        """
        underlying = self._partitions_for("metrics_underlying", None)
        series = self._partitions_for("metrics_series", None)
        if not underlying and not series:
            return None
        parts: list[str] = []
        params: dict[str, object] = {}
        if underlying:
            parts.append("SELECT max(model_version) AS version FROM read_parquet($underlying)")
            params["underlying"] = [str(path) for path in underlying]
        if series:
            parts.append("SELECT max(model_version) AS version FROM read_parquet($series)")
            params["series"] = [str(path) for path in series]
        rows = self._fetch_named(" UNION ALL ".join(parts), params)
        versions = [int(row[0]) for row in rows if row[0] is not None]
        return max(versions) if versions else None

    def screen(self, date: date | None = None, max_rows: int | None = None) -> list[ScreenRow]:
        """Uma linha por papel do universo líquido da sessão (contrato onda-h §2).

        **Descritivo** (ADR-024): repete o que o lake já calculou; `signal_class`
        não é lido. A ordem é **alfabética por papel**; `max_rows=None` devolve
        todas e `max_rows=N` as N primeiras (nunca "as melhores"). `max_rows=0`
        é lista vazia **na API** — o CLI traduz `--max-rows 0` para "todas".
        Data sem sessão no lake é `SourceFailure(no_session)` — nunca relatório
        vazio.
        """
        rows = self.screen_bundle(date).rows
        if max_rows is None:
            return list(rows)
        return list(rows[: max(0, int(max_rows))])

    def screen_select(
        self,
        rows: Sequence[ScreenRow],
        has_options: bool | None = None,
        min_liquid_series: int = 0,
        sort: str = "ticker",
        order: str | None = None,
        bundle: ScreenBundle | None = None,
    ) -> list[ScreenRow]:
        """Filtro e ordem do painel (F17.1 + F18.13) — **antes** da paginação.

        `has_options`/`min_liquid_series` filtram como na F17.1. A ordem tem dois
        regimes, para não mudar resposta antiga:

        - sem `order` e com `sort` em (`ticker`, `n_liquid_series`): ordem da
          F17.1 byte a byte (alfabética / `n_liquid_series` desc com desempate
          `n_expiries` desc, `n_series` desc, `underlying` asc);
        - com `order` explícito ou com uma das cinco métricas novas: `null`
          sempre no fim (nos dois sentidos), empate por `underlying` asc. As
          métricas novas sem `order` default `desc` (não existiam antes, logo
          não há resposta antiga a proteger).

        É apresentação (ADR-098): sem score, sem "top N" e sem classe de sinal.
        O valor ordenado é o **publicado**: usa `rounded_public`/`public_difference`
        de `api.serialize`, as mesmas funções de `jsonable`, para a ordem bater
        com o número que a tela mostra. Em particular `vrp_rv20_pts` subtrai as
        componentes já arredondadas (`iv_atm_30d − rv20` publicados), não os
        floats brutos do lake nem o `vrp` gravado com rv30. `rr25_pct_252` vem
        da mesma leitura em lote de `include=skew_pct` (`bundle` obrigatório).
        `order` é estrito (`asc`/`desc`, sem normalizar — contrato f18 §6.1).
        """
        if sort not in SCREEN_SORTS:
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"sort inválido ({sort!r})",
                    hint=(
                        f"use um de {list(SCREEN_SORTS)} "
                        "(ordem de apresentação; sem nota nem classe)"
                    ),
                )
            )
        order = screen_effective_order(order)
        if min_liquid_series < 0:
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"min_liquid_series inválido ({min_liquid_series})",
                    hint="use um inteiro >= 0",
                )
            )
        selected = list(rows)
        if has_options is True:
            selected = [row for row in selected if row.n_expiries > 0]
        elif has_options is False:
            selected = [row for row in selected if row.n_expiries == 0]
        if min_liquid_series > 0:
            selected = [row for row in selected if row.n_liquid_series >= min_liquid_series]

        if order is None and sort in ("ticker", "n_liquid_series"):
            if sort == "n_liquid_series":
                selected.sort(
                    key=lambda row: (
                        -row.n_liquid_series,
                        -row.n_expiries,
                        -row.n_series,
                        row.underlying,
                    )
                )
            return selected

        direction = order or ("desc" if sort in SCREEN_METRIC_SORTS else "asc")
        if sort == "ticker":
            return sorted(selected, key=lambda row: row.underlying, reverse=direction == "desc")

        # Import local para não fechar ciclo no carregamento: `b3o.api` importa
        # a app, que importa `payloads`, que importa este módulo. As funções são
        # as mesmas usadas por `jsonable` — uma só definição de "número publicado".
        from b3o.api.serialize import public_difference, rounded_public

        skew_values: Mapping[str, object] = {}
        if sort == "rr25_pct_252":
            if bundle is None:
                raise SourceFailure(
                    SourceError(
                        code="bad_request",
                        message="sort=rr25_pct_252 exige o bundle da sessão",
                        hint="chame screen_select com bundle=service.screen_bundle(date)",
                    )
                )
            skew_values = self._skew_pct_by_paper(bundle.session, bundle.model_version)

        def metric(row: ScreenRow) -> float | int | None:
            if sort == "n_liquid_series":
                return row.n_liquid_series
            if sort == "vrp_rv20_pts":
                return public_difference(row.iv_atm_30d, row.rv20)
            if sort == "iv_atm_30d":
                return rounded_public(row.iv_atm_30d)
            if sort == "iv_pct_252":
                return rounded_public(row.iv_pct_252)
            if sort == "days_to_liquidate":
                return rounded_public(row.days_to_liquidate)
            block = skew_values.get(row.underlying)
            value = block.get("rr25_pct_252") if isinstance(block, Mapping) else None
            return rounded_public(value)

        with_value = [(metric(row), row) for row in selected]
        present = [(value, row) for value, row in with_value if value is not None]
        absent = [row for value, row in with_value if value is None]
        if direction == "asc":
            present.sort(key=lambda pair: (pair[0], pair[1].underlying))
        else:
            present.sort(key=lambda pair: (-pair[0], pair[1].underlying))
        absent.sort(key=lambda row: row.underlying)
        return [row for _value, row in present] + absent

    def screen_bundle(self, date: date | None = None) -> ScreenBundle:
        """Mesma computação de `screen`, com a sessão e os papéis fora do universo.

        O cabeçalho do relatório precisa de dois fatos que não cabem em
        `ScreenRow`: a sessão (para o nome do arquivo) e a lista de papéis **com
        métrica mas fora do corte de volume** (contrato §1: não entram no recorte
        e isso é dito em voz alta). Calcular isso aqui evita reler a janela de 20
        sessões duas vezes.

        Universo (§6.9, idêntico ao `build_liquidity`): mercado `010` (com `020`
        de fallback no dia em que o papel não tem lote padrão), janela das 20
        sessões do lake que terminam na data, média dividindo pelo número de
        sessões da janela (`len(window)`, até 20 — sessão sem negócio conta zero;
        janela curta no começo do lake divide pelo que existe) e corte de
        `VOLUME_MIN_CENTS` (R$ 5 M em centavos). Medido em 19/11/2026: **289**
        papéis, igual ao `prepare_state.universe`.

        O vínculo opção→papel é **pelo ISIN** (`isin_underlying` da opção contra
        a linha `010`/`020` do mesmo dia), como o pipeline faz: prefixo de
        ticker não identifica papel (PETR3 e PETR4 compartilham prefixo —
        AGENTS, armadilha 1).
        """
        lake = self.lake_calendar()
        if not lake:
            raise _missing_lake_failure(self.data_dir)
        if date is None:
            session = lake[-1]
        else:
            session = date
            if session not in lake:
                raise SourceFailure(
                    SourceError(
                        code="no_session",
                        message=f"sessão {session.isoformat()} não existe no lake",
                        hint=(
                            f"o lake tem {len(lake)} sessão(ões), de "
                            f"{lake[0].isoformat()} a {lake[-1].isoformat()} — use uma "
                            "data desse intervalo ou rode `b3o prepare`"
                        ),
                    )
                )
        window = [day for day in lake if day <= session][-DAYS_WINDOW:]

        volumes = self._screen_volumes(window)
        universe = sorted(
            ticker for ticker, total in volumes.items() if total // len(window) >= VOLUME_MIN_CENTS
        )
        spot_close, isin_to_ticker = self._screen_spots(session)
        option_map = self._screen_option_map(session, isin_to_ticker)
        options_by_paper = Counter(option_map.values())
        series_counts = self._screen_series_counts(session, option_map)
        metrics = self._screen_metrics(session)
        earnings, earnings_coverage_start = self._screen_next_earnings(session)
        model_version = (
            max(row.model_version for row in metrics.values())
            if metrics
            else load_ingest_state(self.data_dir).model_version
        )

        rows: list[ScreenRow] = []
        for paper in universe:
            metric = metrics.get(paper)
            earnings_date, earnings_kind = earnings.get(paper, (None, None))
            base = _screen_base_row(
                paper,
                session=session,
                model_version=model_version,
                spot_brl=spot_close[paper] / 100.0 if paper in spot_close else None,
                earnings=(earnings_date, earnings_kind),
            )
            if paper not in spot_close:
                rows.append(replace(base, exclusion="no_trade"))
                continue
            if options_by_paper.get(paper, 0) == 0:
                rows.append(replace(base, exclusion="no_options"))
                continue
            if metric is None:
                rows.append(replace(base, exclusion="no_metrics"))
                continue
            reason = _screen_empty_metric_reason(metric)
            if reason is not None:
                rows.append(replace(base, exclusion=reason))
                continue
            n_series, n_liquid, n_expiries = series_counts.get(paper, (0, 0, 0))
            rows.append(
                replace(
                    base,
                    status="ok",
                    exclusion=None,
                    spot_brl=(None if metric.spot_cents is None else metric.spot_cents / 100.0),
                    iv_atm_30d=metric.iv_atm_30d,
                    iv_rank_252=metric.iv_rank_252,
                    iv_pct_252=metric.iv_pct_252,
                    rv20=metric.rv20,
                    rv30=metric.rv30,
                    rv60=metric.rv60,
                    vrp=metric.vrp,
                    vrp_z_252=metric.vrp_z_252,
                    rr25=metric.rr25,
                    bfly25=metric.bfly25,
                    ts_slope_30_90=metric.ts_slope_30_90,
                    exp_move_1s_30d=metric.exp_move_1s_30d,
                    implied_div_yield_30d=metric.implied_div_yield_30d,
                    forward_30d=(
                        None if metric.forward_cents is None else metric.forward_cents / 100.0
                    ),
                    days_to_liquidate=metric.days_to_liquidate,
                    rate_source=metric.rate_source,
                    n_series=n_series,
                    n_liquid_series=n_liquid,
                    n_expiries=n_expiries,
                    earnings_before_expiry="earnings_before_expiry" in metric.flags,
                    flags=list(metric.flags),
                )
            )
        rows = self._screen_with_shock(session, rows, isin_to_ticker)
        return ScreenBundle(
            session=session,
            model_version=model_version,
            rows=rows,
            outside_universe=sorted(set(metrics) - set(universe)),
            earnings_coverage_start=earnings_coverage_start,
            coverage=self.coverage(session),
            option_map=option_map,
            isin_to_ticker=isin_to_ticker,
            spot_close_cents=spot_close,
        )

    def search_tickers(self, q: str = "", max_rows: int | None = None) -> TickerSearch:
        """Busca de papel na última sessão (F5.2): `010`/`020` com nome e pertences.

        Filtro case-insensitive: **prefixo primeiro** (ticker ou razão social),
        depois "contém", cada faixa em ordem alfabética por ticker. `q` vazio
        devolve os primeiros alfabéticos. O recorte de `max_rows` é posterior ao
        filtro e `total` declara o tamanho antes dele — o envelope não mente.

        O vínculo opção→papel é pelo ISIN (`_screen_option_map`), a mesma regra
        do `screen`: prefixo de ticker de opção não identifica papel (PETR3 ×
        PETR4 compartilham prefixo — AGENTS, armadilha 1).
        """
        session = self._session(None)
        paths = self._partitions(session.year)
        if not paths:
            raise _missing_lake_failure(self.data_dir)
        rows = self._fetch(
            "SELECT DISTINCT ticker, corp_name FROM read_parquet(?) "
            "WHERE refdate = ? AND tpmerc IN ('010', '020') ORDER BY ticker",
            paths,
            session,
        )
        spots = {str(ticker): str(name or "").strip() for ticker, name in rows}

        _close, isin_to_ticker = self._screen_spots(session)
        option_map = self._screen_option_map(session, isin_to_ticker)
        with_options = set(option_map.values())
        universe = set(load_prepare_state(self.data_dir).universe)

        query = str(q or "").strip().upper()
        matched: list[tuple[int, str, TickerRow]] = []
        for ticker, corp_name in spots.items():
            label = corp_name.upper()
            if not query:
                rank = 0
            elif ticker.startswith(query) or label.startswith(query):
                rank = 0
            elif query in ticker or query in label:
                rank = 1
            else:
                continue
            matched.append(
                (
                    rank,
                    ticker,
                    TickerRow(
                        ticker=ticker,
                        corp_name=corp_name,
                        in_universe=ticker in universe,
                        has_options=ticker in with_options,
                    ),
                )
            )
        matched.sort(key=lambda item: (item[0], item[1]))
        all_rows = [item[2] for item in matched]
        total = len(all_rows)
        limit = max(0, int(max_rows)) if max_rows is not None else None
        return TickerSearch(
            as_of_session=session,
            model_version=self._model_version_for(),
            rows=all_rows[:limit] if limit is not None else all_rows,
            total=total,
        )

    # ---------------------- leituras do F3 (MCP/API) --------------------- #

    def underlying(
        self,
        ticker: str,
        date: date | None = None,
        sections: Sequence[str] = ("summary", "term", "smile", "history", "stock"),
        expiry: date | None = None,
        days: int = 60,
    ) -> UnderlyingDetail:
        """Leitura de um papel em `sections` (`summary`/`term`/`smile`/`history`/`stock`).

        Regras do contrato onda-i §4.1:

        - `summary` é **a mesma linha** de `screen_bundle` (o número do `screen`
          não pode divergir do da tool); papel fora do universo sai sem resumo,
          com nota — não desaparece;
        - `term` seleciona a IV ATM por `|Δ| ≈ 0,5` do que está gravado e lê
          forward/expected move de `metrics_term` (ADR-055); o dividendo
          implícito por vencimento é derivado na leitura (F11.2, ADR-062):
          `S − F·DF` e `−100·ln(DF·F/S)/T`. Nenhuma métrica é gravada;
        - `smile` é uma linha por série com IV, ordenado por `(strike, side)`;
          `expiry=None` escolhe o vencimento de `t` mais próximo de 30/252;
        - `history` vem de `metrics_underlying`, só `date <= as_of_session`;
        - `stock` é o bloco de `metrics_stock` **da linha gravada** da sessão
          (retornos, RSI, ATR, ADX, beta, distâncias de 252 sessões, volume
          relativo e RV fechamento-a-fechamento); papel sem linha → bloco nulo
          com `stock_metrics_missing` e nota, nunca zero.

        Ticker que não é papel à vista nem tem métrica → `ticker_not_found`.
        """
        paper = _clean_ticker(ticker)
        session = self._session(date)
        self._require_underlying(paper)
        wanted = {str(section) for section in sections}
        notes: list[str] = []
        summary: ScreenRow | None = None
        in_universe = paper in load_prepare_state(self.data_dir).universe
        model_version = self.derived_model_version() or MODEL_VERSION

        if "summary" in wanted:
            bundle = self.screen_bundle(session)
            model_version = bundle.model_version
            summary = next((row for row in bundle.rows if row.underlying == paper), None)
            in_universe = summary is not None
            if summary is None:
                if paper in bundle.outside_universe:
                    notes.append(
                        f"{paper} tem métrica na sessão mas está fora do universo de "
                        "liquidez (volume médio 20d < R$ 5 M): não entra no screen"
                    )
                else:
                    notes.append(
                        f"{paper} não está no universo de liquidez da sessão e não tem "
                        "linha em metrics_underlying"
                    )

        rows = (
            self._chain_rows(paper, session) if {"summary", "term", "smile"} & wanted else []
        )
        if {"term", "smile"} & wanted and not rows:
            notes.append(
                "no_options: nenhuma série de opção do papel com métrica nesta sessão "
                "(confira o `chain` e o motivo no `screen`)"
            )

        term: list[TermRow] = []
        if "term" in wanted:
            curve_nodes = _dedup_curve(self.rates_curve(session)) if rows else []
            term = _term_rows(
                rows,
                self._stored_term(paper, session),
                spot_brl=self._spot_brl(paper, session) if rows else None,
                curve=curve_nodes,
                with_implied_div=True,
            )
        if "term" in wanted and rows and not term:
            notes.append("term: nenhum vencimento com série utilizável nesta sessão")

        iv_30cd: float | None = None
        iv_30cd_flags: list[str] = []
        if "summary" in wanted and rows:
            points = term or _term_rows(rows, self._stored_term(paper, session))
            iv_30cd, iv_30cd_flags = _iv_atm_30cd(points, session)

        smile: list[SmileRow] = []
        smile_maturity: date | None = None
        if "smile" in wanted:
            smile_maturity = expiry or _nearest_expiry(rows)
            if smile_maturity is None:
                if rows:
                    notes.append("smile: nenhum vencimento com IV na sessão")
            else:
                available = {row.maturity for row in rows}
                if smile_maturity not in available:
                    raise SourceFailure(
                        SourceError(
                            code="expiry_not_found",
                            message=(
                                f"{paper} não tem série no vencimento "
                                f"{smile_maturity.isoformat()} em "
                                f"{session.isoformat()}"
                            ),
                            hint=(
                                "vencimentos com série: "
                                + _sample_sorted(available)
                                + " — use um deles ou omita `expiry`"
                            ),
                        )
                    )
                smile = _smile_rows(rows, smile_maturity)
                if not smile:
                    notes.append(
                        f"smile: o vencimento {smile_maturity.isoformat()} não tem "
                        "série com IV gravada"
                    )

        history = self._history_rows(paper, session, days) if "history" in wanted else []
        if "history" in wanted and not history:
            notes.append(
                "history: nenhuma linha em metrics_underlying até a sessão "
                "(rode `b3o metrics` se o lake tem a sessão)"
            )

        reading: dict[str, object] | None = None
        if summary is not None:
            reading = self._summary_reading(
                paper, session, summary, rows, term, model_version
            )

        stock: dict[str, object] | None = None
        if "stock" in wanted:
            stock_row = self._stock_row(paper, session)
            stock = _stock_block(stock_row, STOCK_BLOCK_FIELDS)
            if stock_row is None:
                notes.append(
                    f"metrics_stock não tem {paper} em {session.isoformat()}: campos "
                    "do bloco saem nulos; rode `b3o stock-metrics --date`"
                )

        if model_version is None:
            model_version = MODEL_VERSION
        return UnderlyingDetail(
            ticker=paper,
            as_of_session=session,
            model_version=model_version,
            in_universe=in_universe,
            summary=summary,
            term=term,
            smile=smile,
            smile_maturity=smile_maturity,
            history=history,
            notes=notes,
            iv_atm_30cd=iv_30cd,
            iv_atm_30cd_flags=iv_30cd_flags,
            stock=stock,
            reading=reading,
        )

    def chain(
        self,
        ticker: str,
        expiry: date | None = None,
        date: date | None = None,
        delta_range: tuple[float, float] | None = (0.25, 0.75),
        liquidity: str = "strict",
        max_rows: int = 60,
        offset: int = 0,
        include_without_delta: bool = False,
        sort: str = "strike",
    ) -> ChainResult:
        """Cadeia do papel na sessão, uma linha por série (contrato §4.2).

        `liquidity="strict"` usa o `is_liquid` **gravado** (§6.9); `"all"` não
        filtra. `delta_range` aplica a `|Δ|` (puts têm Δ negativo) e `None` não
        filtra; `include_without_delta=True` conserva linhas sem Δ. `expiry`
        desconhecido → `expiry_not_found`. `sort="strike"` preserva a ordem
        `(maturity, strike, side)`; `"liquidity"` ordena por maturity, quantidade
        de pernas líquidas no strike (DECRESCENTE), strike e side. A paginação
        acontece **depois** do filtro e da ordenação.
        """
        paper = _clean_ticker(ticker)
        session = self._session(date)
        self._require_underlying(paper)
        if liquidity not in ("strict", "all"):
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"liquidity inválido ({liquidity!r})",
                    hint="use liquidity=strict (regra §6.9 gravada) ou liquidity=all",
                )
            )
        ordering = str(sort).strip().lower()
        if ordering not in ("strike", "liquidity"):
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"sort inválido ({sort!r})",
                    hint=(
                        "use sort=strike (vencimento, strike, lado) ou sort=liquidity "
                        "(vencimento, pernas líquidas, strike, lado)"
                    ),
                )
            )
        rows = self._chain_rows(paper, session)
        notes: list[str] = []
        filtered = rows
        if not rows:
            notes.append("no_options: nenhuma série do papel com métrica nesta sessão")
        if expiry is not None:
            available = {row.maturity for row in rows}
            if expiry not in available:
                raise SourceFailure(
                    SourceError(
                        code="expiry_not_found",
                        message=(
                            f"{paper} não tem série no vencimento {expiry.isoformat()} "
                            f"em {session.isoformat()}"
                        ),
                        hint="vencimentos com série: " + _sample_sorted(available),
                    )
                )
            filtered = [row for row in filtered if row.maturity == expiry]
        if liquidity == "strict":
            filtered = [row for row in filtered if row.is_liquid]
        if delta_range is not None:
            low, high = delta_range
            filtered = [
                row
                for row in filtered
                if (row.delta is None and include_without_delta)
                or (row.delta is not None and low <= abs(row.delta) <= high)
            ]
        if ordering == "liquidity":
            liquid_sides = Counter(
                (row.maturity, row.strike_brl) for row in filtered if row.is_liquid
            )
            filtered = sorted(
                filtered,
                key=lambda row: (
                    row.maturity,
                    -liquid_sides[(row.maturity, row.strike_brl)],
                    row.strike_brl,
                    row.side,
                ),
            )
        if rows and not filtered:
            notes.append(
                "filtros (liquidez/delta) não deixaram nenhuma série; use "
                "liquidity=all ou amplie delta_range para ver a grade"
            )
        total = len(filtered)
        start = max(0, int(offset))
        limit = max(0, int(max_rows))
        shown = filtered[start : start + limit]
        if shown:
            spot_brl = self._spot_brl(paper, session)
            curve = _dedup_curve(self.rates_curve(session))
            shown = [_with_iv_site(row, spot_brl, curve) for row in shown]
            shown = self._with_flow(shown, paper, session)
            tiered: list[ChainRow] = []
            for row in shown:
                level, tier_flags = _tier_from_reading(
                    is_liquid=row.is_liquid,
                    trades_5d=row.trades_5d,
                    has_both_books=row.bid_brl is not None and row.ask_brl is not None,
                    spread_pct=row.spread_pct,
                )
                tiered.append(
                    replace(row, liquidity_tier=level, liquidity_tier_flags=tier_flags)
                )
            shown = tiered
        return ChainResult(
            ticker=paper,
            as_of_session=session,
            model_version=self.derived_model_version() or MODEL_VERSION,
            rows=shown,
            total=total,
            notes=notes,
        )

    def liquid_series(
        self,
        date: date | None = None,
        limit: int = 20,
    ) -> LiquidSeriesResult:
        """Séries líquidas da sessão por volume financeiro DESC (F5-E v1.1).

        A regra §6.9 é a flag `is_liquid` **gravada** em `metrics_series`; não há
        recálculo nem métrica nova. Volume/trades/book vêm do COTAHIST da sessão,
        e opção→papel é resolvido pelo ISIN do ativo-objeto (nunca pelo prefixo).
        Desempate: `trades DESC`, `ticker ASC`. `total` é contado antes do corte.
        """
        session = self._session(date)
        raw_paths = self._partitions(session.year)
        if not raw_paths:
            raise _missing_lake_failure(self.data_dir)
        metric_paths = self._partitions_for("metrics_series", session.year)
        if not metric_paths or not self._fetch_named(
            "SELECT 1 FROM read_parquet($metrics) WHERE refdate = $day LIMIT 1",
            {"metrics": [str(path) for path in metric_paths], "day": session},
        ):
            raise SourceFailure(
                SourceError(
                    code="metrics_missing",
                    message=f"a sessão {session.isoformat()} não tem metrics_series",
                    hint="rode `b3o metrics --date <sessão>` antes de consultar liquidez",
                )
            )
        version_rows = self._fetch_named(
            "SELECT max(model_version) FROM read_parquet($metrics)",
            {"metrics": [str(path) for path in metric_paths]},
        )
        model_version = (
            int(version_rows[0][0])
            if version_rows and version_rows[0][0] is not None
            else MODEL_VERSION
        )
        sql = (
            "WITH spot AS ("
            "  SELECT ticker, isin_underlying,"
            "         row_number() OVER (PARTITION BY isin_underlying"
            "           ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END) AS rn"
            "  FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('010', '020')"
            "    AND isin_underlying <> ''"
            "), options AS ("
            "  SELECT DISTINCT ticker, isin_underlying FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('070', '080')"
            "    AND isin_underlying <> ''"
            "), mapped AS ("
            "  SELECT s.ticker AS underlying, o.ticker AS option_ticker"
            "  FROM options o JOIN spot s"
            "    ON s.isin_underlying = o.isin_underlying AND s.rn = 1"
            "), bars AS ("
            "  SELECT ticker, best_bid, best_ask, quote_factor, trades, volume,"
            "         row_number() OVER (PARTITION BY ticker"
            "           ORDER BY volume DESC, trades DESC) AS rn"
            "  FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('070', '080')"
            ")"
            " SELECT p.underlying, m.ticker, m.side, m.style, m.strike, m.maturity,"
            "        b.volume, b.trades, b.best_bid, b.best_ask, b.quote_factor,"
            "        m.iv, m.delta, m.is_liquid, m.flags"
            " FROM read_parquet($metrics) m"
            " JOIN mapped p ON p.option_ticker = m.ticker"
            " JOIN bars b ON b.ticker = m.ticker AND b.rn = 1"
            " WHERE m.refdate = $day AND m.model_version = $model_version"
            "   AND m.is_liquid"
            " ORDER BY b.volume DESC, b.trades DESC, m.ticker ASC"
        )
        fetched = self._fetch_named(
            sql,
            {
                "raw": [str(path) for path in raw_paths],
                "metrics": [str(path) for path in metric_paths],
                "day": session,
                "model_version": model_version,
            },
        )
        result: list[LiquidSeriesRow] = []
        trades_map = self.trades_bdi_on(session)
        for row in fetched:
            factor = int(row[10]) if row[10] else 1
            bid = _book_price_brl(row[8], factor)
            ask = _book_price_brl(row[9], factor)
            spread_brl = None
            spread_pct = None
            if bid is not None and ask is not None and bid > 0 and ask > 0:
                spread_brl = ask - bid
                spread_pct = _spread_pct_from_raw(row[8], row[9])
            trades = int(row[7])
            full = trades_map.get(str(row[1]))
            flow_flags: list[str] = []
            if full is None:
                flow_flags.append("trades_full_unavailable")
            elif full >= TRADES_TRUNCATED_MIN and trades != full:
                flow_flags.append("trades_truncated")
            is_liquid = bool(row[13])
            level, tier_flags = _tier_from_reading(
                is_liquid=is_liquid,
                trades_5d=None,  # o atalho A da ADR-110 vale para toda série desta tabela
                has_both_books=bid is not None and ask is not None,
                spread_pct=spread_pct,
            )
            result.append(
                LiquidSeriesRow(
                    underlying=str(row[0]),
                    ticker=str(row[1]),
                    side=str(row[2]),
                    style=None if row[3] is None else str(row[3]),
                    strike_brl=float(row[4]) / 100.0,
                    maturity=row[5],
                    volume_brl=int(row[6]) / 100.0,
                    trades=trades,
                    trades_full=full,
                    flow_flags=flow_flags,
                    spread_brl=spread_brl,
                    spread_pct=spread_pct,
                    iv_pct=None if row[11] is None else float(row[11]),
                    delta=None if row[12] is None else float(row[12]),
                    is_liquid=is_liquid,
                    flags=[str(flag) for flag in (row[14] or ())],
                    liquidity_tier=level,
                    liquidity_tier_flags=tier_flags,
                )
            )
        total = len(result)
        notes = [] if result else ["nenhuma série líquida nesta sessão"]
        return LiquidSeriesResult(
            as_of_session=session,
            model_version=model_version,
            rows=result[: max(0, int(limit))],
            total=total,
            notes=notes,
        )

    # ---------------- ficha de entrada (F19.1–F19.3, ADR-106/110) ------------- #

    @staticmethod
    def _entry_tickers(value: object) -> tuple[str, ...]:
        """`tickers` aceita string com vírgulas ou lista; vazio não é filtro."""
        if value is None:
            return ()
        parts: Sequence[object]
        if isinstance(value, str):
            parts = value.split(",")
        elif isinstance(value, Sequence):
            parts = value
        else:
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"tickers inválido ({value!r})",
                    hint="use uma lista de tickers ou uma string separada por vírgulas",
                )
            )
        return tuple(
            dict.fromkeys(
                _clean_ticker(str(item)) for item in parts if str(item).strip()
            )
        )

    @staticmethod
    def _entry_int(value: object, name: str, *, minimum: int = 0) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"{name} inválido ({value!r})",
                    hint=f"use um inteiro >= {minimum}",
                )
            )
        return value

    @staticmethod
    def _entry_float(value: object, name: str) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"{name} inválido ({value!r})",
                    hint="use um número finito",
                )
            )
        number = float(value)
        if not math.isfinite(number):
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"{name} inválido ({value!r})",
                    hint="use um número finito",
                )
            )
        return number

    def _entry_events(
        self, session: date, papers: set[str], maturities: Sequence[date]
    ) -> tuple[dict[str, list[dict[str, object]]], list[dict[str, object]], list[str]]:
        """Eventos com ``sessão <= data <= vencimento``, em lote.

        resultado (CVM), Copom/FOMC/IPCA (calendário macro) e data ex declarada
        (B3). Sem fonte, a chave sai ``[]`` com ``events_unavailable`` — nunca
        data inventada. O horizonte é o maior vencimento da página de leitura.
        """
        flags: list[str] = []
        macro: list[dict[str, object]] = []
        try:
            raw, problem = self._context_macro()
            if problem:
                flags.append("events_unavailable")
            for item in raw:
                if str(item.get("kind")) in ("copom", "fomc", "ipca"):
                    macro.append(
                        {
                            "date": item["date"],
                            "kind": str(item.get("kind")),
                            "label": str(item.get("label")),
                        }
                    )
        except Exception:
            flags.append("events_unavailable")
        by_paper: dict[str, list[dict[str, object]]] = {paper: [] for paper in papers}
        try:
            for item in self.earnings_known_at(session):
                if item.ticker in by_paper and session <= item.date:
                    by_paper[item.ticker].append(
                        {"date": item.date, "kind": "resultado", "label": "Resultado"}
                    )
        except Exception:
            flags.append("events_unavailable")
        if maturities:
            try:
                horizon = max((day - session).days for day in maturities)
                actions = read_corporate_actions(self.data_dir)
                for event in declared_ahead(actions, as_of=session, horizon_days=horizon):
                    if event.ticker in by_paper and event.kind in CASH_KINDS:
                        by_paper[str(event.ticker)].append(
                            {
                                "date": event.date,
                                "kind": "ex_div",
                                "label": str(event.label),
                            }
                        )
            except Exception:
                flags.append("events_unavailable")

        def clean(items: Sequence[dict[str, object]]) -> list[dict[str, object]]:
            unique: dict[tuple[str, str, str], dict[str, object]] = {}
            for item in items:
                when = item["date"]
                if isinstance(when, date) and when >= session:
                    key = (when.isoformat(), str(item["kind"]), str(item["label"]))
                    unique.setdefault(key, item)
            # A chave é ISO para ordenar/deduplicar; o valor conserva o `date`
            # para o filtro por vencimento e vira ISO só na serialização.
            return [unique[key] for key in sorted(unique)]

        global_events = clean(macro)
        return (
            {paper: clean(items) for paper, items in by_paper.items()},
            global_events,
            sorted(set(flags)),
        )

    def entry_sheets(
        self,
        *,
        date: date | None = None,
        tickers: object = None,
        side: str | None = None,
        direction: str = "bought",
        du_min: int | None = None,
        du_max: int | None = None,
        delta_min: float | None = None,
        delta_max: float | None = None,
        max_breakeven_sigma: float | None = None,
        max_theta_pct: float | None = None,
        tier: str = "B",
        sort: str = "ticker",
        order: str | None = None,
        max_rows: int | None = ENTRY_SHEET_DEFAULT_MAX_ROWS,
        offset: int = 0,
    ) -> EntrySheetResult:
        """Ficha de entrada de **todas** as séries da sessão (contrato f19 §3.1).

        Filtros (`tickers`, `side` C/P, `du_min/max`, banda `|Δ|`,
        `max_breakeven_sigma`, `max_theta_pct`, `tier` máximo) e ordem valem
        **antes** da paginação; `meta.total` é o total filtrado. O default
        `tier=B` inclui A e B (ADR-110). `sort` neutro (`ticker`/`maturity`)
        ou por métrica com nota de apresentação (ADR-106 D4); `p_itm_rn`
        não é chave de ordem (ADR-099). Nada é gravado.
        """
        session = self._session(date)
        wanted = self._entry_tickers(tickers)
        if side is not None:
            side = str(side).strip().upper()
            if side not in ("C", "P"):
                raise SourceFailure(
                    SourceError(
                        code="bad_request",
                        message=f"side inválido ({side!r})",
                        hint="use side=C (call) ou side=P (put)",
                    )
                )
        if direction not in ENTRY_SHEET_DIRECTIONS:
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"direction inválido ({direction!r})",
                    hint="use direction=bought (ask) ou direction=sold (bid)",
                )
            )
        tier = str(tier).strip().upper()
        if tier not in ENTRY_SHEET_TIERS:
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"tier inválido ({tier!r})",
                    hint=f"use um de {list(ENTRY_SHEET_TIERS)} (tier máximo, inclusivo)",
                )
            )
        allowed_tiers = set(ENTRY_SHEET_TIERS[: ENTRY_SHEET_TIERS.index(tier) + 1])
        low_du = self._entry_int(du_min, "du_min")
        high_du = self._entry_int(du_max, "du_max")
        if low_du is not None and high_du is not None and low_du > high_du:
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"du_min ({low_du}) maior que du_max ({high_du})",
                    hint="use du_min <= du_max em dias úteis",
                )
            )
        if (delta_min is None) != (delta_max is None):
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message="delta_min e delta_max devem vir juntos",
                    hint="informe a banda completa sobre |delta| ou nenhuma",
                )
            )
        low_delta = self._entry_float(delta_min, "delta_min")
        high_delta = self._entry_float(delta_max, "delta_max")
        if low_delta is not None and high_delta is not None and not (
            0.0 <= low_delta < high_delta <= 1.0
        ):
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"banda de delta inválida ({low_delta}, {high_delta})",
                    hint="use 0 <= delta_min < delta_max <= 1 sobre |delta|",
                )
            )
        max_sigma = self._entry_float(max_breakeven_sigma, "max_breakeven_sigma")
        max_theta = self._entry_float(max_theta_pct, "max_theta_pct")
        if sort not in ENTRY_SHEET_SORTS:
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"sort inválido ({sort!r})",
                    hint=f"use um de {list(ENTRY_SHEET_SORTS)}",
                )
            )
        effective_order = screen_effective_order(order)
        sort_requested = sort in ENTRY_SHEET_METRIC_SORTS or effective_order is not None
        limit = (
            ENTRY_SHEET_DEFAULT_MAX_ROWS
            if max_rows is None
            else self._entry_int(max_rows, "max_rows", minimum=1)
        )
        limit = min(60, int(limit))
        start = self._entry_int(offset, "offset") or 0
        return self._entry_sheet_result(
            session,
            wanted=wanted,
            side=side,
            direction=direction,
            low_du=low_du,
            high_du=high_du,
            low_delta=low_delta,
            high_delta=high_delta,
            max_sigma=max_sigma,
            max_theta=max_theta,
            allowed_tiers=allowed_tiers,
            sort=sort,
            effective_order=effective_order,
            sort_requested=sort_requested,
            start=start,
            limit=limit,
        )

    def _entry_sheet_result(
        self,
        session: date,
        *,
        wanted: tuple[str, ...],
        side: str | None,
        direction: str,
        low_du: int | None,
        high_du: int | None,
        low_delta: float | None,
        high_delta: float | None,
        max_sigma: float | None,
        max_theta: float | None,
        allowed_tiers: set[str],
        sort: str,
        effective_order: str | None,
        sort_requested: bool,
        start: int,
        limit: int | None,
    ) -> EntrySheetResult:
        """Núcleo da ficha: filtros e ordem **antes** da paginação (F19.1).

        Extraído de `entry_sheets` sem mudar comportamento; `limit=None` devolve
        todas as linhas — os filtros salvos avaliam a grade inteira numa chamada,
        em vez de paginar 60 em 60. A validação de parâmetro continua no chamador.
        """
        raw_paths = self._partitions(session.year)
        if not raw_paths:
            raise _missing_lake_failure(self.data_dir)
        metric_paths = self._partitions_for("metrics_series", session.year)
        if not metric_paths or not self._fetch_named(
            "SELECT 1 FROM read_parquet($metrics) WHERE refdate = $day LIMIT 1",
            {"metrics": [str(path) for path in metric_paths], "day": session},
        ):
            raise SourceFailure(
                SourceError(
                    code="metrics_missing",
                    message=f"a sessão {session.isoformat()} não tem metrics_series",
                    hint="rode `b3o metrics --date <sessão>` antes da ficha",
                )
            )
        version_rows = self._fetch_named(
            "SELECT max(model_version) FROM read_parquet($metrics)",
            {"metrics": [str(path) for path in metric_paths]},
        )
        model_version = (
            int(version_rows[0][0])
            if version_rows and version_rows[0][0] is not None
            else MODEL_VERSION
        )
        sql = (
            "WITH spot AS ("
            "  SELECT ticker, isin_underlying, close,"
            "         row_number() OVER (PARTITION BY isin_underlying"
            "           ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END) AS rn"
            "  FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('010', '020')"
            "    AND isin_underlying <> ''"
            "), options AS ("
            "  SELECT DISTINCT ticker, isin_underlying FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('070', '080')"
            "    AND isin_underlying <> ''"
            "), mapped AS ("
            "  SELECT o.ticker AS option_ticker, s.ticker AS underlying, s.close AS spot_close"
            "  FROM options o JOIN spot s"
            "    ON s.isin_underlying = o.isin_underlying AND s.rn = 1"
            "), bars AS ("
            "  SELECT ticker, best_bid, best_ask, close, quote_factor, volume,"
            "         row_number() OVER (PARTITION BY ticker ORDER BY volume DESC) AS rn"
            "  FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('070', '080')"
            ")"
            " SELECT m.ticker, m.side, m.style, m.maturity, m.strike, m.t, m.iv,"
            "        m.delta, m.theta_brl, m.is_liquid, m.flags,"
            "        b.best_bid, b.best_ask, b.close, b.quote_factor, b.volume,"
            "        p.underlying, p.spot_close"
            " FROM read_parquet($metrics) m"
            " JOIN mapped p ON p.option_ticker = m.ticker"
            " LEFT JOIN bars b ON b.ticker = m.ticker AND b.rn = 1"
            " WHERE m.refdate = $day AND m.model_version = $model_version"
            " ORDER BY p.underlying, m.maturity, m.strike, m.side, m.ticker"
        )
        fetched = self._fetch_named(
            sql,
            {
                "raw": [str(path) for path in raw_paths],
                "metrics": [str(path) for path in metric_paths],
                "day": session,
                "model_version": model_version,
            },
        )
        wanted_set = set(wanted)
        candidates: list[dict[str, object]] = []
        for row in fetched:
            code = str(row[0])
            paper = str(row[16])
            if wanted_set and not ({code, paper} & wanted_set):
                continue
            if side is not None and str(row[1]) != side:
                continue
            t_value = _float_or_none(row[5])
            days = entry_du(t=t_value)
            if low_du is not None and (days is None or days < low_du):
                continue
            if high_du is not None and (days is None or days > high_du):
                continue
            delta = _float_or_none(row[7])
            if low_delta is not None and (
                delta is None or not low_delta <= abs(delta) <= high_delta  # type: ignore[operator]
            ):
                continue
            factor = int(row[14]) if row[14] else 1
            bid = _book_price_brl(row[11], factor)
            ask = _book_price_brl(row[12], factor)
            close = None if row[13] is None else float(row[13]) / factor / 100.0
            # ADR-110: o spread do tier vem dos centavos crus (20% inclusive).
            spread_pct = _spread_pct_from_raw(row[11], row[12])
            candidates.append(
                {
                    "ticker": code,
                    "underlying": paper,
                    "side": str(row[1]),
                    "style": None if row[2] is None else str(row[2]),
                    "maturity": row[3],
                    "strike_brl": _float_or_none(row[4]) / 100.0 if row[4] is not None else None,
                    "t": t_value,
                    "du": days,
                    "iv_pct": _float_or_none(row[6]),
                    "delta": delta,
                    "theta_brl": _float_or_none(row[8]),
                    "is_liquid": bool(row[9]),
                    "flags": [str(flag) for flag in (row[10] or ())],
                    "bid_brl": bid,
                    "ask_brl": ask,
                    "close_brl": close,
                    "volume_brl": None if row[15] is None else float(row[15]) / 100.0,
                    "spot_brl": None if row[17] is None else float(row[17]) / 100.0,
                    "spread_pct": spread_pct,
                }
            )
        if not candidates:
            return EntrySheetResult(
                as_of_session=session,
                model_version=model_version,
                rows=[],
                total=0,
                notes=["nenhuma série da sessão passou nos filtros da ficha"],
                sort_requested=sort_requested,
            )

        # ADR-110: o tier é calculado na leitura, pela implementação compartilhada
        # com chain/series/liquid (F19.11). Duas implementações são proibidas.
        flow = self._flow_fields([str(item["ticker"]) for item in candidates], session)
        papers = {str(item["underlying"]) for item in candidates}
        terms = self._stored_terms_all(session, papers)
        per_paper_events, macro_events, events_flags = self._entry_events(
            session, papers, [item["maturity"] for item in candidates]
        )
        cost_config, cost_problem = _cost_config()
        rows: list[EntrySheetRow] = []
        for item in candidates:
            fields = dict(flow[str(item["ticker"])])
            flow_flags = [str(flag) for flag in fields.pop("flags")]
            is_liquid = bool(item["is_liquid"])
            level, tier_flags = _tier_from_reading(
                is_liquid=is_liquid,
                trades_5d=fields.get("trades_5d"),  # type: ignore[arg-type]
                has_both_books=item["bid_brl"] is not None and item["ask_brl"] is not None,
                spread_pct=item["spread_pct"],  # type: ignore[arg-type]
            )
            if level not in allowed_tiers:
                continue
            saved = terms.get(str(item["underlying"]), {}).get(item["maturity"])
            forward_brl = (
                None
                if saved is None or saved.forward_cents is None
                else float(saved.forward_cents) / 100.0
            )
            exp_move = None if saved is None else saved.exp_move_1s
            price = sheet_entry_price(
                bid_brl=item["bid_brl"],  # type: ignore[arg-type]
                ask_brl=item["ask_brl"],  # type: ignore[arg-type]
                close_brl=item["close_brl"],  # type: ignore[arg-type]
                is_bought=direction == "bought",
            )[0]
            cost = sheet_cost(
                ticker=str(item["ticker"]),
                side=str(item["side"]),
                entry_price_brl=price,
                volume_brl=fields.get("volume_brl"),  # type: ignore[arg-type]
                bid_brl=item["bid_brl"],  # type: ignore[arg-type]
                ask_brl=item["ask_brl"],  # type: ignore[arg-type]
                config=cost_config,
            )
            values = entry_sheet_values(
                side=str(item["side"]),
                direction=direction,
                strike_brl=item["strike_brl"],  # type: ignore[arg-type]
                bid_brl=item["bid_brl"],  # type: ignore[arg-type]
                ask_brl=item["ask_brl"],  # type: ignore[arg-type]
                close_brl=item["close_brl"],  # type: ignore[arg-type]
                spot_brl=item["spot_brl"],  # type: ignore[arg-type]
                theta_brl=item["theta_brl"],  # type: ignore[arg-type]
                delta=item["delta"],  # type: ignore[arg-type]
                iv_pct=item["iv_pct"],  # type: ignore[arg-type]
                t=item["t"],  # type: ignore[arg-type]
                forward_brl=forward_brl,
                exp_move_1s=exp_move,
                cost=cost,
                cost_problem=cost_problem,
            )
            if max_sigma is not None and (
                values.breakeven_move_sigma is None
                or values.breakeven_move_sigma > max_sigma
            ):
                continue
            if max_theta is not None and (
                values.theta_pct_premium is None or values.theta_pct_premium > max_theta
            ):
                continue
            events = [
                event
                for event in [
                    *macro_events,
                    *per_paper_events.get(str(item["underlying"]), []),
                ]
                if isinstance(event["date"], dt.date)
                and session <= event["date"] <= item["maturity"]
            ]
            events.sort(
                key=lambda event: (
                    str(event["date"]),
                    str(event["kind"]),
                    str(event["label"]),
                )
            )
            rows.append(
                EntrySheetRow(
                    ticker=str(item["ticker"]),
                    underlying=str(item["underlying"]),
                    side=str(item["side"]),
                    style=item["style"],  # type: ignore[arg-type]
                    maturity=item["maturity"],  # type: ignore[arg-type]
                    strike_brl=item["strike_brl"],  # type: ignore[arg-type]
                    t=item["t"],  # type: ignore[arg-type]
                    du=values.du,
                    iv_pct=item["iv_pct"],  # type: ignore[arg-type]
                    delta=item["delta"],  # type: ignore[arg-type]
                    theta_brl=item["theta_brl"],  # type: ignore[arg-type]
                    spot_brl=item["spot_brl"],  # type: ignore[arg-type]
                    bid_brl=item["bid_brl"],  # type: ignore[arg-type]
                    ask_brl=item["ask_brl"],  # type: ignore[arg-type]
                    close_brl=item["close_brl"],  # type: ignore[arg-type]
                    exp_move_1s=exp_move,
                    forward_brl=forward_brl,
                    entry_price_brl=values.entry_price_brl,
                    entry_from_close=values.entry_from_close,
                    breakeven_brl=values.breakeven_brl,
                    breakeven_move_pct=values.breakeven_move_pct,
                    breakeven_move_sigma=values.breakeven_move_sigma,
                    theta_pct_premium=values.theta_pct_premium,
                    elasticity=values.elasticity,
                    roundtrip_cost_pct=values.roundtrip_cost_pct,
                    p_itm_rn=values.p_itm_rn,
                    p_itm_rn_flags=list(values.p_itm_rn_flags),
                    is_liquid=is_liquid,
                    liquidity_tier=level,
                    oi_qty=fields.get("oi_qty"),  # type: ignore[arg-type]
                    oi_change_5d_qty=fields.get("oi_change_5d_qty"),  # type: ignore[arg-type]
                    trades_5d=fields.get("trades_5d"),  # type: ignore[arg-type]
                    trades_full=fields.get("trades_full"),  # type: ignore[arg-type]
                    events_before_expiry=events,
                    flags=merge_flags(item["flags"], tier_flags, values.flags, events_flags),  # type: ignore[arg-type]
                    flow_flags=flow_flags,
                )
            )

        if sort in ENTRY_SHEET_METRIC_SORTS:
            from b3o.api.serialize import rounded_public

            def metric(row: EntrySheetRow) -> float | int | None:
                if sort == "du":
                    return row.du
                return rounded_public(getattr(row, sort))

            decorated = [(metric(row), row) for row in rows]
            present = [(value, row) for value, row in decorated if value is not None]
            absent = [row for value, row in decorated if value is None]
            sign = -1.0 if (effective_order or "asc") == "desc" else 1.0
            present.sort(
                key=lambda pair: (
                    sign * float(pair[0]),  # type: ignore[arg-type]
                    pair[1].ticker,
                    pair[1].maturity,
                )
            )
            absent.sort(key=lambda row: (row.ticker, row.maturity))
            rows = [row for _value, row in present] + absent
        elif sort == "maturity":
            rows.sort(
                key=lambda row: (row.maturity, row.underlying, row.ticker),
                reverse=effective_order == "desc",
            )
        else:
            rows.sort(
                key=lambda row: (row.underlying, row.maturity, row.ticker),
                reverse=effective_order == "desc",
            )
        total = len(rows)
        return EntrySheetResult(
            as_of_session=session,
            model_version=model_version,
            rows=rows[start:] if limit is None else rows[start : start + limit],
            total=total,
            notes=[],
            sort_requested=sort_requested,
        )

    # -------------------- filtros salvos (F19.4-F19.6, ADR-107) --------------- #

    def saved_filters(
        self,
        *,
        name: str | None = None,
        history: bool = False,
        max_rows: int = 20,
        offset: int = 0,
    ) -> tuple[list[FilterView], int]:
        """Filtros salvos: a versão ativa de cada nome (`history` traz todas).

        `active` é derivado da ordem (`name ASC, version DESC`: a primeira do
        nome é a última versão), nunca de `archived_at` — o trigger proíbe
        `UPDATE` e a ADR-107 proíbe arquivar.
        """
        records = self.journal.list_filters(name=name, history=history)
        views: list[FilterView] = []
        seen: set[str] = set()
        for record in records:
            active = record.name not in seen
            seen.add(record.name)
            views.append(self._filter_view(record, active=active))
        total = len(views)
        start = max(0, int(offset))
        limit = max(1, int(max_rows))
        return views[start : start + limit], total

    def save_filter(self, body: Mapping[str, object]) -> FilterView:
        """Grava uma versão nova do filtro (append-only); a mesma função do MCP.

        Toda a validação da definição mora em `derive.filters.parse_definition`;
        a rota e a tool **não** duplicam nada. O `POST` só chega aqui depois do
        `require_write_token`.
        """
        if not isinstance(body, Mapping):
            raise _bad_request("corpo do filtro precisa ser um objeto JSON")
        unknown = sorted(str(key) for key in body if str(key) not in _FILTER_SAVE_KEYS)
        if unknown:
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"campos desconhecidos no filtro: {unknown}",
                    hint=f"os campos aceitos são {sorted(_FILTER_SAVE_KEYS)}",
                )
            )
        raw_name = body.get("name")
        if not isinstance(raw_name, str):
            raise _bad_request("name precisa ser texto de 1 a 64 caracteres")
        name = raw_name.strip()
        if not name or len(name) > 64 or "\x00" in name:
            raise _bad_request("name precisa ser texto de 1 a 64 caracteres")
        definition = body.get("definition")
        try:
            conditions = _filter_parse_definition(definition)
        except _FilterDefinitionError as exc:
            raise SourceFailure(
                SourceError(code="bad_request", message=exc.message, hint=exc.hint)
            ) from exc
        _filter_definition_level(conditions)  # nível é função do parse (contrato §4)
        record = self.journal.save_filter(name, definition)
        return self._filter_view(record, active=True)

    def filter_matches(
        self,
        filter_id: str,
        date: date | None = None,
        *,
        direction: str = "bought",
        max_rows: int = 20,
        offset: int = 0,
    ) -> FilterMatchResult:
        """Acertos de um filtro na sessão, paginados (§3.2, nível `underlying`/`series`).

        A sessão vem do lake (`_session`), nunca do relógio; o universo é o do
        `screen_bundle(session)` (o mesmo de `/api/screen?date=`), **nunca**
        `load_prepare_state().universe` (retrato do último prepare — armadilha
        F18.13). Só linhas `status == "ok"` participam.
        """
        session = self._session(date)
        wanted_direction = self._filter_direction(direction)
        record = self.journal.get_filter(filter_id)
        if record is None:
            raise SourceFailure(
                SourceError(
                    code="filter_not_found",
                    message=f"filtro {filter_id!r} não existe",
                    hint="veja os filtros salvos em GET /api/filters",
                )
            )
        result = self.filter_matches_many(
            [record], session, direction=wanted_direction
        )[0]
        start = max(0, int(offset))
        limit = max(1, int(max_rows))
        return replace(result, rows=result.rows[start : start + limit])

    def filter_matches_many(
        self,
        records: Sequence[SavedFilterRecord],
        date: date | None = None,
        *,
        direction: str = "bought",
    ) -> list[FilterMatchResult]:
        """Avalia vários filtros com **uma** leitura de `screen`/`stock`/`skew` (watch).

        Definição gravada que não parseia é isolada (`bad_definition` naquela
        linha); falha de leitura do lake sobe — é global, não de um filtro.
        """
        session = self._session(date)
        wanted_direction = self._filter_direction(direction)
        bad: dict[int, FilterMatchResult] = {}
        parsed: list[tuple[int, SavedFilterRecord, tuple[object, ...]]] = []
        groups: set[str] = set()
        for index, record in enumerate(records):
            try:
                conditions = _filter_parse_definition(record.definition)
            except _FilterDefinitionError as exc:
                bad[index] = self._filter_failure_result(
                    record, session, "bad_definition", exc.message
                )
                continue
            parsed.append((index, record, conditions))
            groups.update(_filter_needed_groups(conditions))  # type: ignore[arg-type]
        if not parsed:
            return [bad[index] for index in range(len(records))]

        bundle, rows, contexts, stock_by, vol_by, skew_by = self._filter_reads(
            session, groups
        )
        papers = [row.underlying for row in rows]
        rows_by_paper = {row.underlying: row for row in rows}
        stock_missing = "stock" in groups and not stock_by
        read_flags: list[str] = []
        if stock_missing:
            read_flags.append("stock_metrics_missing")
        if "vol_clean" in groups:
            blocks = [(vol_by.get(paper) or {}).get("vol_clean") or {} for paper in papers]
            if blocks and all(
                "shock_unavailable" in (block.get("flags") or ()) for block in blocks
            ):
                read_flags.append("shock_unavailable")
        if "skew_pct" in groups and papers and all(
            not (skew_by.get(paper) or {}) for paper in papers
        ):
            read_flags.append("skew_unavailable")

        paper_conditions: dict[int, tuple[object, ...]] = {}
        series_conditions: dict[int, tuple[object, ...]] = {}
        series_papers: set[str] = set()
        for index, _record, conditions in parsed:
            paper_conditions[index] = tuple(
                item for item in conditions if item.group != "entry_sheet"  # type: ignore[attr-defined]
            )
            series_conditions[index] = tuple(
                item for item in conditions if item.group == "entry_sheet"  # type: ignore[attr-defined]
            )
            if series_conditions[index]:
                for paper in papers:
                    context = contexts[paper]
                    if all(
                        _filter_evaluate(item, context)  # type: ignore[arg-type]
                        for item in paper_conditions[index]
                    ):
                        series_papers.add(paper)
        sheet_rows: list[EntrySheetRow] = []
        if series_papers:
            sheet_rows = self._entry_sheet_result(
                session,
                wanted=tuple(sorted(series_papers)),
                side=None,
                direction=wanted_direction,
                low_du=None,
                high_du=None,
                low_delta=None,
                high_delta=None,
                max_sigma=None,
                max_theta=None,
                allowed_tiers=set(ENTRY_SHEET_TIERS),
                sort="ticker",
                effective_order=None,
                sort_requested=False,
                start=0,
                limit=None,
            ).rows

        from b3o.api.serialize import jsonable

        results: dict[int, FilterMatchResult] = dict(bad)
        for index, record, conditions in parsed:
            view = self._filter_view(record, active=True)
            level = _filter_definition_level(conditions)  # type: ignore[arg-type]
            needs_stock = "stock" in _filter_needed_groups(conditions)  # type: ignore[arg-type]
            if needs_stock and stock_missing:
                results[index] = FilterMatchResult(
                    as_of_session=session,
                    model_version=bundle.model_version,
                    filter=view,
                    level=level,
                    rows=[],
                    total=0,
                    counts=(
                        {"papers_evaluated": 0, "papers_matched": 0}
                        if level == "underlying"
                        else {
                            "papers_evaluated": 0,
                            "papers_matched": 0,
                            "series_evaluated": 0,
                            "series_matched": 0,
                        }
                    ),
                    notes=[
                        "metrics_stock ausente na sessão: filtro com campo de papel "
                        "não foi avaliado (ausência não é zero acerto)"
                    ],
                    flags=sorted(set(read_flags)),
                )
                continue
            if level == "underlying":
                matched: list[dict[str, object]] = []
                for paper in papers:
                    context = contexts[paper]
                    if all(
                        _filter_evaluate(item, context)  # type: ignore[arg-type]
                        for item in conditions  # type: ignore[union-attr]
                    ):
                        matched.append(
                            {
                                **jsonable(rows_by_paper[paper]),
                                "filter_values": _filter_echo(context, conditions),  # type: ignore[arg-type]
                            }
                        )
                flags = list(read_flags)
                if not matched:
                    flags.append("no_match")
                results[index] = FilterMatchResult(
                    as_of_session=session,
                    model_version=bundle.model_version,
                    filter=view,
                    level=level,
                    rows=matched,
                    total=len(matched),
                    counts={
                        "papers_evaluated": len(papers),
                        "papers_matched": len(matched),
                    },
                    notes=[],
                    flags=sorted(set(flags)),
                )
                continue

            allowed_papers = {
                paper
                for paper in series_papers
                if all(
                    _filter_evaluate(item, contexts[paper])  # type: ignore[arg-type]
                    for item in paper_conditions[index]
                )
            }
            evaluated_rows = [
                row for row in sheet_rows if row.underlying in allowed_papers
            ]
            matched_rows: list[dict[str, object]] = []
            papers_matched: set[str] = set()
            for row in evaluated_rows:
                context = _filter_series_context(contexts[row.underlying], row)
                if all(
                    _filter_evaluate(item, context)  # type: ignore[arg-type]
                    for item in series_conditions[index]
                ):
                    papers_matched.add(row.underlying)
                    matched_rows.append(
                        {
                            **jsonable(row),
                            "filter_values": _filter_echo(context, conditions),  # type: ignore[arg-type]
                        }
                    )
            matched_rows.sort(
                key=lambda item: (
                    str(item.get("underlying")),
                    str(item.get("ticker")),
                    str(item.get("maturity")),
                )
            )
            flags = list(read_flags)
            if not matched_rows:
                flags.append("no_match")
            results[index] = FilterMatchResult(
                as_of_session=session,
                model_version=bundle.model_version,
                filter=view,
                level=level,
                rows=matched_rows,
                total=len(matched_rows),
                counts={
                    "papers_evaluated": len(papers),
                    "papers_matched": len(papers_matched),
                    "series_evaluated": len(evaluated_rows),
                    "series_matched": len(matched_rows),
                },
                notes=[],
                flags=sorted(set(flags)),
            )
        return [results[index] for index in range(len(records))]

    def _filter_reads(
        self, session: date, groups: Collection[str]
    ) -> tuple[
        ScreenBundle,
        list[ScreenRow],
        dict[str, dict[str, object]],
        dict[str, Mapping[str, object]],
        dict[str, Mapping[str, object]],
        dict[str, dict[str, object]],
    ]:
        """Leituras em lote dos grupos usados (uma de cada, nunca N+1)."""
        bundle = self.screen_bundle(session)
        rows = [row for row in bundle.rows if row.status == "ok"]
        stock_by: dict[str, Mapping[str, object]] = {}
        if "stock" in groups:
            stock_by = {
                str(item["ticker"]): item
                for item in read_metrics_stock(self.data_dir, session=session)
            }
        vol_by: dict[str, Mapping[str, object]] = {}
        if "vol_clean" in groups:
            vol_by = self.screen_readings(bundle, rows, ("vol_clean",))
        skew_by: dict[str, dict[str, object]] = {}
        if "skew_pct" in groups:
            skew_by = self._skew_pct_by_paper(session, bundle.model_version)
        contexts = {
            row.underlying: _filter_paper_context(
                row,
                stock_by.get(row.underlying),
                (vol_by.get(row.underlying) or {}).get("vol_clean"),
                skew_by.get(row.underlying),
            )
            for row in rows
        }
        return bundle, rows, contexts, stock_by, vol_by, skew_by

    @staticmethod
    def _filter_direction(direction: object) -> str:
        value = str(direction).strip().lower()
        if value not in ENTRY_SHEET_DIRECTIONS:
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"direction inválido ({direction!r})",
                    hint="use direction=bought (ask) ou direction=sold (bid)",
                )
            )
        return value

    @staticmethod
    def _filter_view(record: SavedFilterRecord, *, active: bool) -> FilterView:
        return FilterView(
            id=record.id,
            name=record.name,
            version=record.version,
            definition=[dict(item) for item in record.definition],
            level=record.level,
            created_at=record.created_at,
            archived_at=record.archived_at,
            active=active,
        )

    def _filter_failure_result(
        self,
        record: SavedFilterRecord,
        session: date,
        flag: str,
        message: str,
    ) -> FilterMatchResult:
        return FilterMatchResult(
            as_of_session=session,
            model_version=self._model_version_for(),
            filter=self._filter_view(record, active=True),
            level=record.level or "underlying",
            rows=[],
            total=0,
            counts={"papers_evaluated": 0, "papers_matched": 0},
            notes=[message],
            flags=[flag],
        )

    # ------------- histórico condicional do filtro (F19.8) ------------- #

    def filter_history_session(self, session: date) -> FilterHistorySession:
        """Leitura de **uma** sessão para o histórico condicional (F19.8).

        Uma consulta lê `raw_cotahist` (mapeamento opção→papel **por ISIN**,
        fechamento do papel e book/volume da série) e `metrics_series` da sessão.
        Nunca `screen`/`underlying`: a elegibilidade histórica é a da própria
        sessão, não o universo do último `prepare` (armadilha F18.13).

        `n_series`/`n_expiries`/`n_liquid_series` saem da **mesma** regra do
        `screen` (contagem das linhas gravadas de `metrics_series`, `is_liquid`
        incluso), só que por papel e na sessão pedida — sem `screen_bundle`.
        """
        raw_paths = self._partitions(session.year)
        metric_paths = self._partitions_for("metrics_series", session.year)
        if not raw_paths or not metric_paths:
            raise _missing_lake_failure(self.data_dir)
        rows = self._fetch_named(
            "WITH spot_raw AS ("
            "  SELECT ticker, isin_underlying, close, best_bid, best_ask, volume,"
            "         quote_factor,"
            "         row_number() OVER (PARTITION BY isin_underlying"
            "           ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END) AS rn"
            "  FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('010', '020')"
            "    AND isin_underlying <> ''"
            "), spot AS (SELECT * FROM spot_raw WHERE rn = 1),"
            " opt AS ("
            "  SELECT DISTINCT ticker, isin_underlying FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('070', '080')"
            "    AND isin_underlying <> ''"
            "), mapped_raw AS ("
            "  SELECT o.ticker AS option_ticker, s.ticker AS underlying,"
            "         s.close AS spot_close,"
            "         row_number() OVER (PARTITION BY o.ticker ORDER BY s.ticker) AS rn"
            "  FROM opt o JOIN spot s ON s.isin_underlying = o.isin_underlying"
            "), mapped AS (SELECT * FROM mapped_raw WHERE rn = 1),"
            " bars_raw AS ("
            "  SELECT ticker, best_bid, best_ask, volume, quote_factor,"
            "         row_number() OVER (PARTITION BY ticker ORDER BY volume DESC) AS rn"
            "  FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('070', '080')"
            "), bars AS (SELECT * FROM bars_raw WHERE rn = 1)"
            " SELECT m.ticker, p.underlying, m.maturity, m.side, m.style, m.strike,"
            "        m.t, m.mid, m.iv, m.delta, m.is_liquid, m.model_version,"
            "        b.best_bid, b.best_ask, b.volume, b.quote_factor"
            " FROM read_parquet($metrics) m"
            " JOIN mapped p ON p.option_ticker = m.ticker"
            " LEFT JOIN bars b ON b.ticker = m.ticker"
            " WHERE m.refdate = $day"
            " ORDER BY p.underlying, m.maturity, m.side, m.ticker",
            {
                "raw": [str(path) for path in raw_paths],
                "metrics": [str(path) for path in metric_paths],
                "day": session,
            },
        )
        options: list[FilterHistoryOption] = []
        counts: dict[str, dict[str, int]] = {}
        for row in rows:
            factor = int(row[15]) if row[15] else 1
            bid = _book_price_brl(row[12], factor)
            ask = _book_price_brl(row[13], factor)
            option = FilterHistoryOption(
                ticker=str(row[0]),
                underlying=str(row[1]),
                maturity=row[2],
                side=str(row[3]),
                style=None if row[4] is None else str(row[4]),
                strike_cents=int(row[5]),
                t=None if row[6] is None else float(row[6]),
                mid_cents=None if row[7] is None else float(row[7]),
                iv_pct=None if row[8] is None else float(row[8]),
                delta=None if row[9] is None else float(row[9]),
                is_liquid=bool(row[10]),
                model_version=int(row[11]),
                bid_brl=bid,
                ask_brl=ask,
                volume_brl=None if row[14] is None else float(row[14]) / 100.0,
                quote_factor=factor,
            )
            options.append(option)
            bucket = counts.setdefault(
                option.underlying, {"n_series": 0, "n_expiries": 0, "n_liquid_series": 0}
            )
            bucket["n_series"] += 1
            if option.is_liquid:
                bucket["n_liquid_series"] += 1
        expiries: dict[str, set[date]] = {}
        for option in options:
            expiries.setdefault(option.underlying, set()).add(option.maturity)
        for paper, maturities in expiries.items():
            counts[paper]["n_expiries"] = len(maturities)
        return FilterHistorySession(
            session=session,
            options=tuple(options),
            counts=counts,
        )

    def _filter_history_spots(
        self, start: date, end: date
    ) -> dict[date, dict[str, FilterHistorySpot]]:
        """Fechamento + book do papel à vista (`010` antes de `020`) por sessão."""
        raw_paths = self._partitions(None)
        if not raw_paths:
            return {}
        rows = self._fetch(
            "SELECT ticker, refdate, close, best_bid, best_ask, volume, quote_factor"
            " FROM ("
            "  SELECT ticker, refdate, close, best_bid, best_ask, volume, quote_factor,"
            "         row_number() OVER (PARTITION BY ticker, refdate"
            "           ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END) AS rn"
            "  FROM read_parquet(?)"
            "  WHERE tpmerc IN ('010', '020') AND refdate BETWEEN ? AND ?"
            ") WHERE rn = 1 ORDER BY refdate, ticker",
            raw_paths,
            start,
            end,
        )
        result: dict[date, dict[str, FilterHistorySpot]] = {}
        for row in rows:
            factor = int(row[6]) if row[6] else 1
            result.setdefault(row[1], {})[str(row[0])] = FilterHistorySpot(
                close_cents=float(row[2]),
                bid_brl=_book_price_brl(row[3], factor),
                ask_brl=_book_price_brl(row[4], factor),
                volume_brl=None if row[5] is None else float(row[5]) / 100.0,
                quote_factor=factor,
            )
        return result

    def filter_history_month(self, start: date, end: date) -> FilterHistoryReadings:
        """Leituras em bloco do bloco de sessões `[start, end]` (F19.8).

        Uma consulta por tabela (nunca uma por trilha): `metrics_underlying`
        (campos de papel do filtro + `spot`), `metrics_stock` (retornos, RSI e os
        demais campos de papel), `metrics_term` (forward do vencimento, usado só
        como desempate do ATM) e o fechamento/book do papel à vista. O comando
        chama isto uma vez por mês, com o bloco estendido até a saída da última
        sessão do mês.
        """
        underlying_paths = self._partitions_for("metrics_underlying", None)
        stock_paths = self._partitions_for("metrics_stock", None)
        term_paths = self._partitions_for("metrics_term", None)
        underlying: dict[date, dict[str, dict[str, object]]] = {}
        stock: dict[date, dict[str, dict[str, object]]] = {}
        forwards: dict[date, dict[str, dict[date, float]]] = {}
        if underlying_paths:
            for row in self._fetch(
                "SELECT refdate, underlying, spot, iv_atm_30d, iv_pct_252, iv_rank_252,"
                "       rv20, rv30, vrp, days_to_liquidate, forward_30d,"
                "       exp_move_1s_30d, model_version"
                " FROM read_parquet(?) WHERE refdate BETWEEN ? AND ?",
                underlying_paths,
                start,
                end,
            ):
                underlying.setdefault(row[0], {})[str(row[1])] = {
                    "spot": row[2],
                    "iv_atm_30d": row[3],
                    "iv_pct_252": row[4],
                    "iv_rank_252": row[5],
                    "rv20": row[6],
                    "rv30": row[7],
                    "vrp": row[8],
                    "days_to_liquidate": row[9],
                    "forward_30d": row[10],
                    "exp_move_1s_30d": row[11],
                    "model_version": row[12],
                }
        if stock_paths:
            for row in self._fetch(
                "SELECT refdate, ticker, ret_5d_pct, ret_20d_pct, ret_60d_pct,"
                "       ret_252d_pct, rsi14, atr14_pct, adx14, beta_252,"
                "       dist_high_252_pct, dist_low_252_pct, vol_rel_20, rv_cc_30,"
                "       div_yield_ttm_pct, max_drawdown_252_pct, stock_version"
                " FROM read_parquet(?) WHERE refdate BETWEEN ? AND ?",
                stock_paths,
                start,
                end,
            ):
                stock.setdefault(row[0], {})[str(row[1])] = {
                    "ret_5d_pct": row[2],
                    "ret_20d_pct": row[3],
                    "ret_60d_pct": row[4],
                    "ret_252d_pct": row[5],
                    "rsi14": row[6],
                    "atr14_pct": row[7],
                    "adx14": row[8],
                    "beta_252": row[9],
                    "dist_high_252_pct": row[10],
                    "dist_low_252_pct": row[11],
                    "vol_rel_20": row[12],
                    "rv_cc_30": row[13],
                    "div_yield_ttm_pct": row[14],
                    "max_drawdown_252_pct": row[15],
                    "stock_version": row[16],
                }
        if term_paths:
            for row in self._fetch(
                "SELECT refdate, underlying, maturity, forward"
                " FROM read_parquet(?)"
                " WHERE refdate BETWEEN ? AND ? AND forward IS NOT NULL",
                term_paths,
                start,
                end,
            ):
                forwards.setdefault(row[0], {}).setdefault(str(row[1]), {})[
                    row[2]
                ] = float(row[3])
        return FilterHistoryReadings(
            underlying=underlying,
            stock=stock,
            forwards=forwards,
            spots=self._filter_history_spots(start, end),
        )

    def stored_filter_history(
        self, filter_id: str, prereg_sha256: str | None = None
    ) -> tuple[dict[str, object], Path, str]:
        """Lê o JSON **já gravado** por `b3o filter-history` (F19.9).

        Só leitura de arquivo: não roda o comando, não lê o lake e não aceita
        caminho. O nome precisa casar `filter-history-<id>-<sha256>.json` com o
        `id` pedido (regex; nada de `..` ou barra). Mais de um arquivo para o
        mesmo filtro e sem `prereg_sha256` é `ambiguous_filter_history`.
        """
        if not isinstance(filter_id, str) or not filter_id.strip():
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message="filter_id precisa de texto não vazio",
                    hint="use o id do filtro salvo (GET /api/filters)",
                )
            )
        wanted = filter_id.strip()
        if not _FILTER_HISTORY_ID.fullmatch(wanted):
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"filter_id inválido ({filter_id!r})",
                    hint="o id do filtro tem letras, dígitos, '-' e '_' (sem barra nem '..')",
                )
            )
        wanted_sha = None
        if prereg_sha256 is not None:
            text = str(prereg_sha256).strip().lower()
            if not _FILTER_HISTORY_SHA.fullmatch(text):
                raise SourceFailure(
                    SourceError(
                        code="bad_request",
                        message=f"prereg_sha256 inválido ({prereg_sha256!r})",
                        hint="use o sha256 de 64 hex do arquivo de pré-registro",
                    )
                )
            wanted_sha = text
        root = self.data_dir / "out"
        found: list[tuple[str, Path]] = []
        if root.is_dir():
            for path in sorted(root.glob(f"filter-history-{wanted}-*.json")):
                match = _FILTER_HISTORY_FILE.fullmatch(path.name)
                if match is None or match.group(1) != wanted:
                    continue
                if wanted_sha is not None and match.group(2) != wanted_sha:
                    continue
                found.append((match.group(2), path))
        if not found:
            hint = (
                f"rode `b3o filter-history --filter {wanted} --prereg <arquivo>` "
                "e confira data/out"
            )
            if wanted_sha is not None:
                hint = f"nenhum arquivo para {wanted} com o pré-registro {wanted_sha}; " + hint
            raise SourceFailure(
                SourceError(
                    code="filter_history_missing",
                    message=f"não há histórico condicional gravado para o filtro {wanted}",
                    hint=hint,
                )
            )
        if len(found) > 1:
            hashes = ", ".join(sha for sha, _path in found)
            raise SourceFailure(
                SourceError(
                    code="ambiguous_filter_history",
                    message=(
                        f"há {len(found)} históricos gravados para o filtro {wanted}"
                    ),
                    hint=f"informe prereg_sha256 (um de: {hashes})",
                )
            )
        sha, path = found[0]
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise SourceFailure(
                SourceError(
                    code="filter_history_corrupt",
                    message=f"histórico ilegível em {path}: {exc}",
                    hint="o arquivo não é recriado pela tool; rode `b3o filter-history` de novo",
                )
            ) from exc
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SourceFailure(
                SourceError(
                    code="filter_history_corrupt",
                    message=f"JSON inválido em {path}: {exc}",
                    hint="o arquivo não é recortado nem consertado pela tool",
                )
            ) from exc
        if (
            not isinstance(data, dict)
            or data.get("kind") != "filter_history"
            or data.get("schema_version") != 1
        ):
            raise SourceFailure(
                SourceError(
                    code="filter_history_corrupt",
                    message=f"histórico com schema desconhecido em {path}",
                    hint="esperado kind=filter_history e schema_version=1",
                )
            )
        return data, path, hashlib.sha256(raw).hexdigest()

    def series(
        self,
        ticker: str,
        maturity: date,
        days: int = 60,
        date: date | None = None,
    ) -> SeriesDetail:
        """Identidade, última linha e histórico de uma série (contrato §4.3).

        A sessão é a última do lake por default. Com ``date``, ela é o corte
        histórico: somente linhas ``refdate <= date`` entram e
        ``as_of_session`` passa a ser essa sessão. A série é `(ticker, maturity)`;
        ticker inexistente → `ticker_not_found`, vencimento incompatível →
        `maturity_not_found` com amostra, série sem métrica → `metrics_missing`.
        """
        code = _clean_ticker(ticker)
        session = self._session(date)
        paths = self._partitions_for("metrics_series", None)
        rows = (
            self._fetch(
                "SELECT refdate, mid, iv, delta, gamma, theta_brl, vega_brl, is_liquid,"
                " flags, side, style, strike, leg_id, t, model_version"
                " FROM read_parquet(?) WHERE ticker = ? AND maturity = ? AND refdate <= ?"
                " ORDER BY refdate",
                paths,
                code,
                maturity,
                session,
            )
            if paths
            else []
        )
        if not rows:
            self._series_failure(code, maturity, paths)
        last = rows[-1]
        window = rows[-int(days) :] if days > 0 else []
        index_of: dict[date, int] = {}
        if window:
            first = window[0][0]
            years = range(first.year, last[0].year + 1)
            calendar = sorted(
                day for year in years for day in self.lake_calendar(year)
                if first <= day <= last[0]
            )
            index_of = {day: position for position, day in enumerate(calendar)}

        def point(row: tuple) -> SeriesPoint:
            return SeriesPoint(
                date=row[0],
                close_brl=float(row[1]) / 100.0,
                mid_brl=float(row[1]) / 100.0,
                iv_pct=None if row[2] is None else float(row[2]),
                delta=None if row[3] is None else float(row[3]),
                session_index=index_of.get(row[0]),
                leg_id=str(row[12]),
                strike_brl=float(row[11]) / 100.0,
            )

        points = [point(row) for row in window]
        # Sensibilidade da IV ao forward da ÚLTIMA linha (a data dela, não a da
        # sessão: a série pode não ter negociado hoje). Papel/forward/spot saem
        # do próprio dia, pelo ISIN.
        series_day = last[0]
        paper = self._option_papers([code], series_day)[1].get(code)
        saved = self._stored_term(paper, series_day).get(maturity) if paper else None
        series_curve = _dedup_curve(self.rates_curve(series_day))
        sens, sens_flags = _iv_sensitivity(
            None if last[3] is None else float(last[3]),
            None if last[6] is None else float(last[6]),
            None
            if saved is None or saved.forward_cents is None
            else saved.forward_cents / 100.0,
            self._spot_brl(paper, series_day) if paper else None,
            has_iv=last[2] is not None,
            t_value=None if last[13] is None else float(last[13]),
            curve=series_curve,
        )
        site_pct, site_flags = _iv_site_fields(
            price_brl=float(last[1]) / 100.0,
            strike_brl=float(last[11]) / 100.0,
            t_value=float(last[13]),
            side=str(last[9]),
            spot_brl=self._spot_brl(paper, series_day) if paper else None,
            curve=series_curve,
        )
        flags = [str(flag) for flag in (last[8] or ())] + sens_flags + site_flags
        if paper is None:
            flags.append("underlying_unresolved")
        vega = None if last[6] is None else float(last[6])
        roundtrip = self._roundtrip_vol_pts(code, series_day, vega)
        if roundtrip is None and "roundtrip_unavailable" not in flags:
            # §4.9: `spread`/`vega` ausente deixa o campo `null` COM a flag — o
            # silêncio do `None` não é resposta.
            flags.append("roundtrip_unavailable")
        flow = dict(self._flow_fields([code], session)[code])
        div = self._ex_div_by_maturity(paper, session, [maturity])[maturity]
        flow_flags = [*flow.pop("flags"), *div["flags"]]  # type: ignore[misc]
        bid, ask, book_spread_pct = self._series_book(code, series_day)
        is_liquid = bool(last[7])
        tier, tier_flags = _tier_from_reading(
            is_liquid=is_liquid,
            trades_5d=flow.get("trades_5d"),  # type: ignore[arg-type]
            has_both_books=bid is not None and ask is not None,
            spread_pct=book_spread_pct,
        )
        return SeriesDetail(
            underlying=paper,
            ticker=code,
            maturity=maturity,
            side=str(last[9]),
            style=None if last[10] is None else str(last[10]),
            strike_brl=float(last[11]) / 100.0,
            leg_id=str(last[12]),
            t=float(last[13]),
            is_liquid=is_liquid,
            flags=flags,
            gamma=None if last[4] is None else float(last[4]),
            theta_brl=None if last[5] is None else float(last[5]),
            vega_brl=None if last[6] is None else float(last[6]),
            last=point(last),
            history=points,
            as_of_session=session,
            model_version=int(last[14]),
            iv_fwd_sensitivity_pts=sens,
            iv_site_pct=site_pct,
            roundtrip_vol_pts=roundtrip,
            ex_div_before_expiry=div["ex_div_before_expiry"],  # type: ignore[arg-type]
            ex_div_amount_brl=div["ex_div_amount_brl"],  # type: ignore[arg-type]
            flow_flags=flow_flags,
            liquidity_tier=tier,
            liquidity_tier_flags=tier_flags,
            **flow,  # type: ignore[arg-type]
        )

    def context(
        self,
        ticker: str,
        date: date | None = None,
        sections: Sequence[str] = ALL_CONTEXT_SECTIONS,
        horizon_days: int = 45,
    ) -> ContextDetail:
        """Contexto descritivo de um papel numa sessão EOD (contrato F15 §6).

        Lê `metrics_stock`; só §4.5, §4.6.2–3, §4.9, §4.10 e §4.11 são calculados
        aqui. Uma consulta por tabela por chamada, e nenhuma fórmula de opções é
        recalculada. Ticker inexistente → `ticker_not_found`; seção desconhecida
        ou horizonte fora de `[1, 365]` → `bad_request`.
        """
        paper = _clean_ticker(ticker)
        if not paper:
            raise SourceFailure(
                SourceError(code="ticker_not_found", message="ticker vazio", hint="informe o papel")
            )
        wanted = tuple(sections)
        known_sections = ALL_CONTEXT_SECTIONS + OPT_IN_CONTEXT_SECTIONS
        unknown = [name for name in wanted if name not in known_sections]
        if unknown:
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"seção(ões) desconhecida(s): {unknown}",
                    hint=f"use: {', '.join(known_sections)}",
                )
            )
        if not 1 <= horizon_days <= 365:
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"horizon_days={horizon_days} fora de [1, 365]",
                    hint="peça um horizonte em dias corridos entre 1 e 365",
                )
            )

        session = self._session(date)
        self._require_underlying(paper)
        rows = read_metrics_stock(self.data_dir, ticker=paper)
        by_date = {row["refdate"]: row for row in rows}
        row = by_date.get(session)
        state = load_prepare_state(self.data_dir)
        model_version = self._model_versions(load_ingest_state(self.data_dir))[0]
        flags: list[str] = list(row.get("flags") or ()) if row else ["stock_metrics_missing"]
        notes: list[str] = []
        lake = self.lake_calendar()
        if lake and session < lake[-1]:
            flags.append("universe_is_current")
        if row is None:
            notes.append(
                f"metrics_stock não tem {paper} em {session.isoformat()}: seções que "
                "dependem dela saem nulas (rode `b3o stock-metrics --date`)"
            )

        output: dict[str, object] = {}
        if "price" in wanted:
            output["price"] = self._context_levels(row)
        if "technical" in wanted:
            output["technical"] = self._context_technical(row)
        if "distribution" in wanted:
            output["distribution"] = self._context_distribution(row)
        if "market" in wanted:
            output["market"] = self._context_market(row)

        adj = scale_events = cash_events = None
        if any(name in wanted for name in ("vol", "dividends", "event_moves")):
            adj, scale_events, cash_events = self._context_adjusted(paper, session)
        if "vol" in wanted:
            output["vol"] = self._context_vol(
                paper,
                session,
                row,
                adj,
                flags,
                notes,
                horizon_days=horizon_days,
                scale=scale_events,
                cash=cash_events,
            )
        if "dividends" in wanted:
            output["dividends"] = self._context_dividends(
                paper, session, row, adj, scale_events, cash_events, flags, notes
            )
        if "options_activity" in wanted:
            output["options_activity"] = self._context_options(row)
        if "lending" in wanted:
            output["lending"] = self._context_lending(row, flags)
        if "history_position" in wanted:
            output["history_position"] = self._context_history_position(paper, session, rows)
        if "changes" in wanted:
            output["changes"] = self._context_changes(paper, session, by_date, flags)
        if "relative" in wanted:
            # Seção opt-in (F19.12/F19.13): IV do papel menos a do BOVA11 e menos
            # a mediana do setor na mesma sessão (mapa oficial da B3).
            output["relative"] = self._relative_by_paper(
                session, [paper], model_version
            )[paper]
        if "events_ahead" in wanted:
            output["events_ahead"] = self._context_events_ahead(
                paper, session, horizon_days, scale_events, cash_events, notes, flags
            )
        if "event_moves" in wanted:
            ahead = output.get("events_ahead")
            if not isinstance(ahead, dict):
                # só para ler a lista: flags/notas do calendário saem na seção pedida
                ahead = self._context_events_ahead(
                    paper, session, horizon_days, scale_events, cash_events, [], []
                )
            output["event_moves"] = self._context_event_moves(
                paper, session, ahead, adj, flags
            )

        if paper not in state.universe:
            notes.append(
                "papel fora do universo atual do prepare (viés de sobrevivência): o "
                "histórico em metrics_stock só existe se ele estava no universo na carga"
            )
        return ContextDetail(
            ticker=paper,
            as_of_session=session,
            model_version=model_version,
            stock_version=int(row["stock_version"]) if row else None,
            in_universe=paper in state.universe,
            sections=output,
            flags=_unique(flags),
            notes=notes,
            horizon_days=horizon_days,
        )

    def stock_blocks(
        self, session: date, tickers: Sequence[str]
    ) -> dict[str, dict[str, object]]:
        """Bloco `stock` do `screen?include_stock=true`, um por papel pedido.

        **Uma** leitura de `metrics_stock` filtrada pela sessão no DuckDB (269
        linhas), indexada por ticker; o bloco é o recorte `STOCK_SCREEN_FIELDS`
        da linha gravada. Ticker sem linha devolve o bloco nulo com a flag
        `stock_metrics_missing` — a chave não é omitida.
        """
        wanted = list(dict.fromkeys(str(ticker) for ticker in tickers))
        rows = read_metrics_stock(self.data_dir, session=session) if wanted else []
        by_ticker = {str(row["ticker"]): row for row in rows}
        return {
            ticker: _stock_block(by_ticker.get(ticker), STOCK_SCREEN_FIELDS)
            for ticker in wanted
        }

    def _stock_row(self, ticker: str, session: date) -> dict[str, object] | None:
        """Linha de `metrics_stock` do papel na sessão (filtrada no DuckDB)."""
        rows = read_metrics_stock(self.data_dir, ticker=ticker, session=session)
        return rows[0] if rows else None

    def _context_levels(self, row: Mapping[str, object] | None) -> dict[str, object]:
        keys = (
            "close_brl",
            "ret_5d_pct",
            "ret_20d_pct",
            "ret_60d_pct",
            "ret_252d_pct",
            "high_252_brl",
            "low_252_brl",
            "dist_high_252_pct",
            "dist_low_252_pct",
            "sessions_since_high_252",
            "adjust_source",
        )
        return _pick(row, keys)

    def _context_technical(self, row: Mapping[str, object] | None) -> dict[str, object]:
        keys = (
            "dist_sma20_pct",
            "dist_sma50_pct",
            "dist_sma200_pct",
            "sma50_slope_pct",
            "sma200_slope_pct",
            "rsi14",
            "macd_pct",
            "macd_signal_pct",
            "macd_hist_pct",
            "atr14_pct",
            "adx14",
            "plus_di14",
            "minus_di14",
            "bb_pct_b",
            "bb_width_pct",
            "donchian20_high_brl",
            "donchian20_low_brl",
            "donchian55_high_brl",
            "donchian55_low_brl",
            "open_gaps_60",
            "vol_rel_20",
            "up_volume_share_20_pct",
            "close_vs_avg_pct",
        )
        return _pick(row, keys)

    def _context_distribution(self, row: Mapping[str, object] | None) -> dict[str, object]:
        keys = (
            "skew_252",
            "exkurt_252",
            "freq_2sd_252_pct",
            "freq_3sd_252_pct",
            "max_drawdown_252_pct",
            "worst_day_252_pct",
            "best_day_252_pct",
            "overnight_var_share_60_pct",
            "rv_cc_30",
            "rv_cc_ex1_30",
        )
        return _pick(row, keys)

    def _context_market(self, row: Mapping[str, object] | None) -> dict[str, object]:
        keys = (
            "rs_20_pp",
            "rs_60_pp",
            "rs_252_pp",
            "beta_252",
            "corr_252",
            "idio_vol_252",
            "beta_60",
            "beta_fx_252",
            "corr_fx_252",
        )
        return _pick(row, keys)

    def _context_options(self, row: Mapping[str, object] | None) -> dict[str, object]:
        keys = (
            "opt_volume_brl",
            "call_volume_brl",
            "put_volume_brl",
            "put_call_volume_ratio",
            "opt_volume_rel_20",
        )
        return _pick(row, keys)

    def _context_lending(
        self, row: Mapping[str, object] | None, flags: list[str]
    ) -> dict[str, object] | None:
        keys = (
            "lent_qty",
            "lent_days_to_cover",
            "lent_chg_5d_pct",
            "lent_chg_20d_pct",
            "lend_rate_pct",
        )
        values = _pick(row, keys)
        if all(value is None for value in values.values()):
            flags.append("lending_unavailable")
            return None
        return values

    def _context_adjusted(
        self, ticker: str, as_of: date, bars: Sequence[StockBar] | None = None
    ) -> tuple[object, list[ScaleEvent], list[CashEvent]]:
        """Barras ajustadas do papel; `bars` permite ao `brief` ler as barras em lote."""
        if bars is None:
            lake = self.lake_calendar()
            bars = self.stock_bars_many([ticker], lake[0], as_of).get(ticker, [])
        events = self.strike_events()
        factors = scale_factors(events).get(ticker, {})
        scale = [ScaleEvent(day, factor, "strike_events") for day, factor in factors.items()]
        cash = [
            CashEvent(event.date, event.delta_strike / 100.0, event.date, "strike_events")
            for event in events
            if event.underlying == ticker and event.kind == "dividend" and event.delta_strike
        ]
        for action in read_corporate_actions(self.data_dir):
            if action.ticker != ticker or action.ex_date is None:
                continue
            if action.price_factor is not None and action.ex_date not in factors:
                scale.append(ScaleEvent(action.ex_date, action.price_factor, "declared"))
            if action.kind in CASH_KINDS and action.amount_brl is not None:
                published = (
                    action.approved_on or action.last_date_prior or action.ex_date
                )
                cash.append(
                    CashEvent(action.ex_date, action.amount_brl, published, "declared")
                )
        return adjust_bars(bars, scale, cash, as_of=as_of), scale, cash

    def _rv_shock_reading(self, ticker: str, session: date) -> tuple[date | None, float | None]:
        """Pregão dominante da variância de 30 sessões — a **mesma** leitura do painel.

        `rv_shock_date`/`rv_shock_share_pct` não são gravados (nem em
        `metrics_stock` nem em `metrics_underlying`): são calculados na leitura
        (ADR-035). Para o `context` publicar o mesmo número do `/api/screen`, a
        série é montada com as mesmas peças do `_attach_rv_shock` — barras do
        `spot_bars` (`010` antes de `020`), fator de escala do B2 e datas ex de
        provento do mesmo `strike_events`.
        """
        lake = [day for day in self.lake_calendar() if day <= session]
        if len(lake) < SHOCK_WINDOW_BARS:
            return None, None
        span = lake[-(SHOCK_WINDOW_BARS + SHOCK_LOOKBACK_EXTRA) :]
        bars = self.spot_bars(ticker, span[0], span[-1])
        if not bars:
            return None, None
        events = self.strike_events()
        factors = scale_factors(events).get(ticker, {})
        adj = event_factor_series([bar.refdate for bar in bars], factors)
        ohlc = [
            OhlcBar(
                refdate=bar.refdate,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                adj_factor=adj[bar.refdate],
            )
            for bar in bars
        ]
        dominant = dominant_day(
            ohlc,
            SHOCK_WINDOW_BARS,
            ex_div_dates=dividend_dates(events).get(ticker, frozenset()),
        )
        if dominant.share is None:
            return None, None
        return dominant.refdate, 100.0 * dominant.share

    def _context_vol(
        self,
        ticker: str,
        session: date,
        row: Mapping[str, object] | None,
        adj: object,
        flags: list[str],
        notes: list[str],
        *,
        horizon_days: int = 45,
        scale: list[ScaleEvent] | None = None,
        cash: list[CashEvent] | None = None,
    ) -> dict[str, object]:
        underlying_rows = [
            item for item in self.metrics_underlying_rows(end=session) if item.underlying == ticker
        ]
        iv_by_date = {
            item.refdate: item.iv_atm_30d
            for item in underlying_rows
            if item.iv_atm_30d is not None
        }
        forward = iv_vs_rv_forward(iv_by_date, adj, as_of=session)
        flags.extend(forward.flags)
        # §4.5.5: os dois campos de `rv_shock` são **repassados** (mesma leitura do
        # `underlying`/`screen`); `rv_cc_*` vêm da linha de `metrics_stock`.
        shock_date, shock_share_pct = self._rv_shock_reading(ticker, session)
        snapshot = rv_snapshot(
            {
                "rv_cc_30": row.get("rv_cc_30") if row else None,
                "rv_cc_ex1_30": row.get("rv_cc_ex1_30") if row else None,
                "rv_shock_date": shock_date,
                "rv_shock_share_pct": shock_share_pct,
            }
        )
        earnings = [item for item in self.earnings_known_at(session) if item.ticker == ticker]
        moves = earnings_moves(adj, earnings, as_of=session)
        implied = None
        future = [item for item in earnings if item.date > session]
        if future:
            try:
                # só o termo: o default de `underlying` inclui `summary`/`smile`/
                # `history`/`stock`, e o `context` não usa nenhum deles aqui.
                term = self.underlying(ticker, date=session, sections=("term",)).term
                nearest = min(future, key=lambda item: item.date)
                # ADR-113: o MESMO conjunto de eventos e as mesmas sessões de efeito do
                # `event_moves` (o próximo resultado entra mesmo além do horizonte).
                ahead = self._context_events_ahead(
                    ticker, session, horizon_days, scale, cash, [], []
                )
                listed = [
                    entry
                    for entry in (ahead.get("events") or [])  # type: ignore[union-attr]
                    if isinstance(entry, dict) and entry.get("kind") in EVENT_MOVE_KINDS
                ]
                nearest_iso = nearest.date.isoformat()
                if not any(
                    entry.get("kind") == "earnings" and entry.get("date") == nearest_iso
                    for entry in listed
                ):
                    listed.append(
                        {"date": nearest_iso, "kind": "earnings", "status": nearest.kind}
                    )
                lake = self.lake_calendar()
                known = [day for day in lake if day > session]
                effects_all, others = _event_effects(listed, lake, known)
                implied = earnings_implied(
                    term,
                    nearest,
                    as_of=session,
                    effect=_effect_session(nearest.date, "earnings", lake, known),
                    effects_all=effects_all,
                    others=others,
                )
                flags.extend(implied.flags)
            except SourceFailure as exc:
                notes.append(f"earnings_implied indisponível: {exc.code}")
        return {
            "iv_vs_rv_fwd": {
                "n": forward.n,
                "median_pts": forward.median_pts,
                "p25_pts": forward.p25_pts,
                "p75_pts": forward.p75_pts,
                "label": forward.label,
                "flags": list(forward.flags),
            },
            "earnings_moves": {
                "n": moves.n,
                "median_abs_2s_pct": moves.median_abs_2s_pct,
                "rows": [
                    {
                        "date": item.date.isoformat(),
                        "move_2s_pct": item.move_2s_pct,
                    }
                    for item in moves.rows[-8:]
                ],
            },
            "earnings_implied": (
                {
                    "date": implied.date.isoformat() if implied.date else None,
                    "event_variance": implied.event_variance,
                    "implied_event_move_pct": implied.implied_event_move_pct,
                    "implied_2s_move_pct": implied.implied_2s_move_pct,
                    "label": implied.label,
                    "flags": list(implied.flags),
                }
                if implied is not None
                else None
            ),
            "rv_cc_30": snapshot.rv_cc_30,
            "rv_cc_ex1_30": snapshot.rv_cc_ex1_30,
            "rv_shock_date": (
                snapshot.rv_shock_date.isoformat() if snapshot.rv_shock_date else None
            ),
            "rv_shock_share_pct": snapshot.rv_shock_share_pct,
        }

    def _context_dividends(
        self,
        ticker: str,
        session: date,
        row: Mapping[str, object] | None,
        adj: object,
        scale: list[ScaleEvent],
        cash: list[CashEvent],
        flags: list[str],
        notes: list[str],
    ) -> dict[str, object]:
        actions = [item for item in read_corporate_actions(self.data_dir) if item.ticker == ticker]
        ttm = dividend_ttm(
            adj,
            scale,
            cash,
            as_of=session,
            close_brl=row.get("close_brl") if row else None,
        )
        flags.extend(ttm.flags)
        declared = declared_ahead(actions, as_of=session, horizon_days=365)
        estimate = projected(actions, scale, cash, as_of=session, horizon_days=120)
        if not actions:
            notes.append("corporate_actions sem este papel: declarados/projetados vazios")
        return {
            "div_ttm_brl": ttm.div_ttm_brl,
            "div_yield_ttm_pct": ttm.div_yield_ttm_pct,
            "declared": _ahead_items(declared)[:12],
            "projected": _ahead_items(estimate)[:12],
        }

    def _context_events_ahead(
        self,
        ticker: str,
        session: date,
        horizon_days: int,
        scale: list[ScaleEvent] | None,
        cash: list[CashEvent] | None,
        notes: list[str],
        flags: list[str],
    ) -> dict[str, object]:
        limit = session + dt.timedelta(days=horizon_days)
        events: list[ContextEvent] = []
        lake = self.lake_calendar()
        for item in self.earnings_known_at(session):
            if item.ticker == ticker and session < item.date <= limit:
                # §4.5.4: resultado à frente de uma sessão passada era `estimated`
                # naquele dia, mesmo que o lake de hoje já o traga como entregue. A
                # flag tem de sair junto do rótulo (antes ela só aparecia por acaso,
                # via `earnings_implied` da seção `vol` — re-revisão, achado 5).
                status = item.kind
                if status == "estimated" and "earnings_estimated" not in flags:
                    flags.append("earnings_estimated")
                events.append(
                    ContextEvent(
                        date=item.date,
                        kind="earnings",
                        label="Resultado",
                        status=status,
                    )
                )
        actions = [item for item in read_corporate_actions(self.data_dir) if item.ticker == ticker]
        if scale is None or cash is None:
            _, scale, cash = self._context_adjusted(ticker, session)
        for item in declared_ahead(actions, as_of=session, horizon_days=horizon_days):
            events.append(
                ContextEvent(
                    date=item.date,
                    kind=item.kind,
                    label=item.label,
                    status=item.kind_status,
                    amount_brl=item.amount_brl,
                    source=item.source,
                )
            )
        for item in projected(actions, scale, cash, as_of=session, horizon_days=horizon_days):
            events.append(
                ContextEvent(
                    date=item.date,
                    kind=item.kind,
                    label=item.label,
                    status=item.kind_status,
                    amount_brl=item.amount_estimated_brl,
                    source="b3_listed",
                )
            )
        macro, macro_note = self._context_macro()
        if macro_note:
            notes.append(macro_note)
            flags.append("macro_calendar_missing")
        elif not macro:
            # Arquivo existe e é válido, mas a lista está vazia: também é ausência.
            flags.append("macro_calendar_missing")
        valid_until = self._macro_valid_until()
        reference = lake[-1] if lake else session
        # §7.1: a "hoje" do calendário é a última sessão do lake, nunca o relógio.
        if valid_until is not None and valid_until < reference:
            flags.append("macro_calendar_expired")
        elif valid_until is not None and (valid_until - reference).days < 60:
            # §5/§7: o calendário precisa de atualização. Mesma regra do `health`
            # (valid_until − última sessão < 60 dias); é propriedade do arquivo.
            flags.append("macro_calendar_stale")
        for item in macro:
            when = item.get("date")
            if isinstance(when, date) and session < when <= limit:
                events.append(
                    ContextEvent(
                        date=when,
                        kind=str(item.get("kind")),
                        label=str(item.get("label")),
                        status="macro",
                        source=str(item.get("source") or ""),
                    )
                )
        try:
            maturities = {
                row.maturity for row in self._chain_rows(ticker, session)
            }
        except SourceFailure:
            maturities = set()
        for maturity in maturities:
            if session < maturity <= limit:
                events.append(
                    ContextEvent(
                        date=maturity,
                        kind="expiry",
                        label="Vencimento de opção",
                        status="expiry",
                    )
                )
        unique: dict[tuple[date, str, str], ContextEvent] = {}
        for item in events:
            unique.setdefault((item.date, item.kind, item.label), item)
        ordered = sorted(unique.values(), key=lambda item: (item.date, item.kind, item.label))
        return {
            "horizon_days": horizon_days,
            "total": len(ordered),
            "events": [
                {
                    "date": item.date.isoformat(),
                    "kind": item.kind,
                    "label": item.label,
                    "status": item.status,
                    "amount_brl": item.amount_brl,
                    "source": item.source,
                }
                for item in ordered[:60]
            ],
            "truncated": len(ordered) > 60,
        }

    def _context_event_moves(
        self,
        ticker: str,
        session: date,
        ahead: Mapping[str, object],
        adj: object,
        flags: list[str],
        term_rows: Sequence[TermRow] | None = None,
    ) -> dict[str, object]:
        """`event_moves` (F17.6, contrato §6): movimento implícito até cada evento à frente.

        Lê só o que o `underlying.term` já mostra (`iv_atm` por vencimento via
        `_term_rows`) e o fechamento ajustado da F15; nada é gravado. `term_rows`
        (o `brief`, em lote) dispensa reler a cadeia do papel.
        """
        wanted = [
            item
            for item in (ahead.get("events") or [])  # type: ignore[union-attr]
            if isinstance(item, dict) and item.get("kind") in EVENT_MOVE_KINDS
        ]
        if not wanted:
            return {"events": []}
        if term_rows is not None:
            term = list(term_rows)
        else:
            try:
                rows = self._chain_rows(ticker, session)
            except SourceFailure:
                rows = []
            term = _term_rows(rows, self._stored_term(ticker, session)) if rows else []
        lake = self.lake_calendar()
        known = [day for day in lake if day > session]
        history: dict[str, list[date]] = defaultdict(list)
        for item in self.earnings_rows():
            if item.ticker == ticker and item.kind == "actual" and item.date < session:
                history["earnings"].append(item.date)
        macro, _ = self._context_macro()
        for item in macro:
            when = item.get("date")
            kind = str(item.get("kind"))
            if isinstance(when, date) and when < session and kind in EVENT_MOVE_KINDS:
                history[kind].append(when)
        closes: dict[date, float] = {}
        previous_of: dict[date, date] = {}
        if adj is not None:
            dates = list(adj.dates)  # type: ignore[attr-defined]
            values = list(adj.close)  # type: ignore[attr-defined]
            closes = {day: float(value) for day, value in zip(dates, values, strict=True)}
            previous_of = {dates[i]: dates[i - 1] for i in range(1, len(dates))}
        effects_all, others = _event_effects(wanted, lake, known)
        result: list[dict[str, object]] = []
        for item in wanted:
            day = date.fromisoformat(str(item["date"]))
            kind = str(item["kind"])
            effect = _effect_session(day, kind, lake, known)
            block = _event_move_block(term, session, day, kind, effect, effects_all, others)
            past: list[dict[str, object]] = []
            for earlier in sorted(set(history.get(kind, [])), reverse=True):
                moved = _effect_session(earlier, kind, lake, lake)
                before = previous_of.get(moved)
                if before is None or moved not in closes:
                    continue
                if closes[before] <= 0 or closes[moved] <= 0:
                    continue
                past.append(
                    {
                        "date": earlier.isoformat(),
                        "move_pct": 100.0 * abs(math.log(closes[moved] / closes[before])),
                    }
                )
                if len(past) == 8:
                    break
            moves = sorted(float(entry["move_pct"]) for entry in past)  # type: ignore[arg-type]
            median = median_sorted(moves)
            event_flags = list(block.pop("flags"))  # type: ignore[arg-type]
            if kind == "earnings":
                event_flags.append("timing_assumed")
            if len(past) < 3:
                event_flags.append("few_occurrences")
            result.append(
                {
                    "date": day.isoformat(),
                    "kind": kind,
                    "status": item.get("status"),
                    "effect_session": effect.isoformat(),
                    **block,
                    "past": past,
                    "past_median_pct": median,
                    "n_past": len(past),
                    "flags": sorted(set(event_flags)),
                }
            )
        return {"events": result}

    def _context_macro(self) -> tuple[list[dict[str, object]], str | None]:
        path = self._macro_path()
        if not path.is_file():
            return [], "macro_calendar_missing"
        try:
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return [], f"macro_calendar_missing: {exc}"
        if not isinstance(payload, dict):
            return [], "macro_calendar_missing: YAML não é mapa"
        events = payload.get("events")
        if not isinstance(events, list):
            return [], "macro_calendar_missing: sem lista events"
        parsed: list[dict[str, object]] = []
        for item in events:
            if not isinstance(item, dict):
                continue
            when = item.get("date")
            if isinstance(when, str):
                try:
                    when = date.fromisoformat(when)
                except ValueError:
                    continue
            if not isinstance(when, date):
                continue
            parsed.append(
                {
                    "date": when,
                    "kind": str(item.get("kind") or ""),
                    "label": str(item.get("label") or ""),
                    "source": str(item.get("source") or ""),
                }
            )
        return parsed, None

    def _context_history_position(
        self, ticker: str, session: date, rows: list[dict[str, object]]
    ) -> dict[str, object]:
        history = [row for row in rows if row["refdate"] <= session][-252:]
        # Só linhas do `model_version` da sessão (o rank não mistura modelos, regra 6)
        # e `warmup_short` quando hoje existe mas há < 60 observações (regra do
        # `skew_pct` do screen, F17.5).
        session_rows = self.metrics_underlying_rows(start=session, end=session)
        model_version = (
            max(item.model_version for item in session_rows)
            if session_rows
            else load_ingest_state(self.data_dir).model_version
        )
        # Janela = as últimas 252 linhas do papel (a mesma de antes da ADR-116 e dos
        # campos de `metrics_stock` acima); só o filtro de modelo e a flag são novos.
        # Trocar para 252 sessões do calendário mudaria 55 números em 02–03/12/2026
        # (papéis com buraco no histórico) — decisão do dono, não deste achado.
        underlying = [
            item
            for item in self.metrics_underlying_rows(end=session)
            if item.underlying == ticker and item.model_version == model_version
        ][-252:]
        result: dict[str, object] = {}
        for name in ("rsi14", "atr14_pct", "vol_rel_20", "rv_cc_30"):
            values = [row.get(name) for row in history]
            result[f"{name}_pct_252"] = _pct_252(values, values[-1] if values else None)
        flags: list[str] = []
        for name in ("rv30", "vrp", "rr25"):
            values = []
            today_ok = False
            for item in underlying:
                number = _float_or_none(getattr(item, name))
                finite = number is not None and math.isfinite(number)
                if finite:
                    values.append(number)
                today_ok = finite and item.refdate == session  # a última linha decide
            result[f"n_obs_{name}"] = len(values)
            if not values or not today_ok:
                result[f"{name}_pct_252"] = None
            elif len(values) < 60:
                result[f"{name}_pct_252"] = None
                if "warmup_short" not in flags:
                    flags.append("warmup_short")
            else:
                result[f"{name}_pct_252"] = percentile_inclusive(values, window=252, min_obs=60)
        result["flags"] = flags
        return result

    def _context_changes(
        self,
        ticker: str,
        session: date,
        by_date: Mapping[date, Mapping[str, object]],
        flags: list[str],
    ) -> dict[str, object]:
        previous_date = max((day for day in by_date if day < session), default=None)
        previous = by_date.get(previous_date) if previous_date else None
        current = by_date.get(session)
        metrics_prev = {
            item.refdate: item
            for item in self.metrics_underlying_rows(end=session)
            if item.underlying == ticker
        }
        metrics_now = metrics_prev.get(session)
        metrics_before = metrics_prev.get(previous_date) if previous_date else None
        changes: dict[str, object] = {
            "previous_session": previous_date.isoformat() if previous_date else None,
            "close_pct": None,
            "iv_atm_30d_pts": None,
            "rr25_pts": None,
            "rv20_pts": None,
            "vol_rel_20_x": None,
        }
        if current and previous:
            now = current.get("close_brl")
            before = previous.get("close_brl")
            if now is not None and before:
                changes["close_pct"] = 100.0 * (float(now) / float(before) - 1.0)
            if current.get("vol_rel_20") is not None and previous.get("vol_rel_20") is not None:
                # §4.11 pede a DIFERENÇA entre as sessões (em vezes), não a razão
                # entre as duas razões de volume.
                changes["vol_rel_20_x"] = float(current["vol_rel_20"]) - float(
                    previous["vol_rel_20"]
                )
        if metrics_now and metrics_before:
            for name, key in (
                ("iv_atm_30d", "iv_atm_30d_pts"),
                ("rr25", "rr25_pts"),
                ("rv20", "rv20_pts"),
            ):
                now = getattr(metrics_now, name)
                before = getattr(metrics_before, name)
                if now is not None and before is not None:
                    changes[key] = float(now) - float(before)
        new_actions = []
        for action in read_corporate_actions(self.data_dir):
            if action.ticker != ticker or action.approved_on is None:
                continue
            if previous_date is not None and previous_date < action.approved_on <= session:
                new_actions.append(
                    {
                        "kind": action.kind,
                        "label": action.label_raw,
                        "approved_on": action.approved_on.isoformat(),
                    }
                )
        new_events = [
            {"date": event.date.isoformat(), "kind": event.kind}
            for event in self.strike_events()
            if event.underlying == ticker and event.date == session
        ]
        changes["new_corporate_actions"] = new_actions
        changes["new_strike_events"] = new_events
        return changes

    def events(self, ticker: str) -> EventsDetail:
        """Vencimentos, eventos de strike e resultados do papel (contrato §4.4)."""
        paper = _clean_ticker(ticker)
        session = self._session(None)
        self._require_underlying(paper)
        rows = self._chain_rows(paper, session)
        maturities = sorted({row.maturity for row in rows})
        strike_events = [
            StrikeEventRow(
                date=event.date,
                kind=event.kind,
                delta_strike=event.delta_strike,
                factor=event.factor,
                n_series=event.n_series,
                ambiguous=event.ambiguous,
            )
            for event in self.strike_events()
            if event.underlying == paper
        ]
        earnings_all = [
            EarningsEventRow(date=row.date, ref_period=row.ref_period, kind=row.kind)
            for row in self.earnings_known_at(session)
            if row.ticker == paper
        ]
        earnings_all.sort(key=lambda row: (row.date, 0 if row.kind == "actual" else 1))
        next_earnings = next((row for row in earnings_all if row.date >= session), None)
        notes: list[str] = []
        if not maturities:
            notes.append(
                f"maturities: nenhuma série de {paper} com métrica na sessão "
                f"{session.isoformat()}; o calendário e os eventos continuam válidos"
            )
        coverage_start = min((row.date for row in self.earnings_rows()), default=None)
        if not earnings_all:
            notes.append(f"earnings: nenhuma data de resultado para {paper} no calendário da CVM")
        if coverage_start is not None and session < coverage_start:
            notes.append(
                f"calendário da CVM começa em {coverage_start.isoformat()}; a sessão "
                f"{session.isoformat()} é anterior — a ausência não é 'sem resultado'"
            )
        return EventsDetail(
            ticker=paper,
            as_of_session=session,
            model_version=self._model_version_for(),
            maturities=maturities,
            strike_events=strike_events,
            earnings=earnings_all,
            next_earnings=next_earnings,
            notes=notes,
        )

    def prices(self, ticker: str, days: int = 250) -> PricesDetail:
        """Fechamento do papel nas últimas `days` sessões do lake, com marcas.

        - A janela é o **calendário do lake** (sessão sem negócio no papel entra
          com preço `None`, não some do eixo).
        - Desdobramento/grupamento do B2 é aplicado às barras **anteriores** ao
          evento (mesma regra da RV: `event_factor_series`); flag `scale_adjusted`.
        - Provento não é descontado (flag `dividends_not_adjusted`): o preço
          mostrado é o negociado, e a data ex aparece como marca.
        - O B2 só enxerga evento de papel **com opção**: sem nenhuma série de
          opção do ISIN na janela, a flag `no_event_coverage` avisa que um
          desdobramento não teria sido ajustado.
        - Salto de abertura ≥ 40% (para cima ou para baixo) sem evento do B2 no
          dia vira marca `gap`, com piso de R$ 1 e negócio na sessão anterior
          (AGENTS: o limiar sozinho é ruído de centavo e de série parada).
        """
        paper = _clean_ticker(ticker)
        session = self._session(None)
        self._require_underlying(paper)
        calendar: list[date] = []
        first_year = self._first_year(session)
        year = session.year
        # Lê só os anos necessários, do mais recente para trás (~250 sessões/ano).
        while days > 0 and year >= first_year and len(calendar) < days:
            calendar = [d for d in self.lake_calendar(year) if d <= session] + calendar
            year -= 1
        window = calendar[-int(days) :] if days > 0 else []
        notes: list[str] = []
        flags: list[str] = ["dividends_not_adjusted"]
        if not window:
            return PricesDetail(
                ticker=paper,
                as_of_session=session,
                model_version=self._model_version_for(),
                points=[],
                marks=[],
                flags=flags,
                notes=["prices: janela vazia"],
            )
        start, stop = window[0], window[-1]
        paths = [
            path for year in range(start.year, stop.year + 1) for path in self._partitions(year)
        ]
        fetched = self._fetch_named(
            "SELECT refdate, open, close, isin_underlying FROM ("
            "  SELECT refdate, open, close, isin_underlying, row_number() OVER ("
            "    PARTITION BY refdate ORDER BY volume DESC) AS rn"
            "  FROM read_parquet($raw)"
            "  WHERE tpmerc = '010' AND ticker = $ticker AND refdate BETWEEN $start AND $stop"
            ") WHERE rn = 1 ORDER BY refdate",
            {"raw": [str(path) for path in paths], "ticker": paper, "start": start, "stop": stop},
        )
        bars = {row[0]: (int(row[1]), int(row[2])) for row in fetched}
        isins = sorted({str(row[3]) for row in fetched if row[3]})
        if not bars:
            notes.append(f"{paper} não negociou no mercado à vista (010) na janela")

        events = [event for event in self.strike_events() if event.underlying == paper]
        factors = scale_factors(events).get(paper, {})
        adj = event_factor_series(window, factors)
        if any(adj[day] != 1.0 for day in bars):
            flags.append("scale_adjusted")

        has_options = bool(isins) and bool(
            self._fetch_named(
                "SELECT 1 FROM read_parquet($raw) WHERE tpmerc IN ('070', '080')"
                " AND refdate BETWEEN $start AND $stop"
                " AND isin_underlying IN (SELECT unnest($isins::VARCHAR[])) LIMIT 1",
                {
                    "raw": [str(path) for path in paths],
                    "start": start,
                    "stop": stop,
                    "isins": isins,
                },
            )
        )
        if not has_options:
            flags.append("no_event_coverage")
            notes.append(
                f"{paper} não tem opção na janela: o B2 não detecta desdobramento "
                "nem provento deste papel, e um salto pode ser evento sem ajuste"
            )

        points: list[PricePoint] = []
        for day in window:
            bar = bars.get(day)
            factor = adj[day]
            if bar is None:
                points.append(PricePoint(day, None, None, factor, False))
            else:
                points.append(
                    PricePoint(day, bar[1] * factor / 100.0, bar[0] * factor / 100.0, factor, True)
                )

        marks: list[PriceMark] = []
        event_days: set[date] = set()
        for event in events:
            if not start <= event.date <= stop:
                continue
            event_days.add(event.date)
            if event.kind == "dividend":
                value = None if event.delta_strike is None else event.delta_strike / 100.0
            elif event.kind == "scale":
                value = event.factor
            else:
                value = None
            marks.append(PriceMark(event.date, event.kind, value))
        for row in self.earnings_rows():
            if row.ticker == paper and start <= row.date <= stop:
                marks.append(PriceMark(row.date, "earnings", None, row.kind))
        for prev, cur in zip(points, points[1:], strict=False):
            if not (prev.traded and cur.traded) or cur.date in event_days:
                continue
            assert prev.close_brl is not None and cur.open_brl is not None
            if prev.close_brl < GAP_PRICE_FLOOR_BRL or prev.close_brl <= 0:
                continue
            ratio = cur.open_brl / prev.close_brl
            if ratio >= 1.0 + GAP_MIN_MOVE or ratio <= 1.0 - GAP_MIN_MOVE:
                marks.append(PriceMark(cur.date, "gap", ratio))
        marks.sort(key=lambda mark: (mark.date, mark.kind))
        return PricesDetail(
            ticker=paper,
            as_of_session=session,
            model_version=self._model_version_for(),
            points=points,
            marks=marks,
            flags=flags,
            notes=notes,
        )

    # ------------------------ estrutura (F4.2) --------------------------- #

    def structure_eval(
        self,
        legs: Sequence[Mapping[str, object] | StructureLegInput],
        underlying: str | None = None,
        date: date | None = None,
        capital: float | None = None,
        scenarios: bool = True,
        liquid_only: bool = False,
    ) -> StructureEval:
        """Avalia **a estrutura dada** (contrato onda-j §2/§4) — descritivo.

        Não sugere, não compara e não ordena estruturas; nenhum número é calculado
        aqui além da montagem das pernas — payoff, breakeven, capital, gregas e
        cenários vêm de `derive/structure.py` (puro).

        Resolução (toda pelo **ISIN**, nunca pelo prefixo do ticker — armadilha 1):

        - opção → papel da sessão (`raw_cotahist` `070`/`080` → `isin_underlying` →
          linha `010`/`020`, com `010` de precedência); todas as opções têm de cair
          no mesmo papel e no mesmo vencimento;
        - perna de ação só entra com `ticker == papel` resolvido; estrutura só de
          ação é válida e o papel é o próprio ticker;
        - preço da opção = `mid` gravado (ADR-017: o fechamento); faixa = `mid ∓
          spread/2` só quando os **dois** lados do book existem;
        - `t`/`forward` do vencimento saem de `_term_rows` (paridade do F3) e o `df`
          da curva DI da sessão no `du = round(t × 252)` — `du <= 0` é `df = 1`
          (vencimento hoje), nunca o primeiro nó da curva.

        Erros: `bad_legs`/`bad_request` (forma), `no_session`, `ticker_not_found`,
        `metrics_missing`, `expiry_not_found`, `underlying_mismatch`,
        `maturity_mismatch` — sempre `SourceFailure` com dica útil.

        Fase D: o bloco `executability` acompanha **todo** resultado — por perna o
        marcador `is_liquid` (§6.9, gravado), o motivo quando fora da regra e o
        proxy de volume (financeiro pedido × volume da sessão; **não** é impacto
        estimado). `liquid_only=True` transforma o marcador em **gate**: perna de
        opção ilíquida (ou papel sem nenhuma série líquida) vira erro
        `no_executable_legs`, nunca uma estrutura sem aviso. O default `False`
        mantém o contrato antigo (estrutura sai com `illiquid_leg`).
        """
        if not isinstance(liquid_only, bool):
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"liquid_only inválido ({liquid_only!r}): esperado booleano",
                    hint="use liquid_only=true para exigir séries líquidas (§6.9) "
                    "ou omita para avaliar a estrutura com o marcador",
                )
            )
        parsed = _parse_structure_legs(legs)
        capital_brl = _parse_structure_capital(capital)
        if date is not None and not isinstance(date, dt.date):
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"date inválida ({date!r}): esperado um objeto date",
                    hint="use a sessão do lake em ISO AAAA-MM-DD (o `health` diz a última)",
                )
            )
        session = self._session(date)
        paper = self._structure_paper(parsed, underlying, session)
        self._require_underlying(paper)
        rows = self._chain_rows(paper, session)
        by_ticker: dict[str, ChainRow] = {}
        for row in rows:
            by_ticker.setdefault(row.ticker, row)

        maturities: set[date] = set()
        for leg in parsed:
            if leg.kind != "option":
                continue
            row = by_ticker.get(leg.ticker)
            if row is None:
                raise self._structure_option_failure(leg.ticker, paper, session)
            maturities.add(row.maturity)
        if len(maturities) > 1:
            raise SourceFailure(
                SourceError(
                    code="maturity_mismatch",
                    message=(
                        "as opções da estrutura estão em vencimentos diferentes: "
                        + _sample_sorted(maturities)
                    ),
                    hint=(
                        "monte a estrutura com um vencimento só (o payoff no "
                        "vencimento é avaliado num instante único)"
                    ),
                )
            )
        maturity = min(maturities) if maturities else None

        spot = self._spot_brl(paper, session)
        if spot is None or spot <= 0:
            raise SourceFailure(
                SourceError(
                    code="metrics_missing",
                    message=(
                        f"{paper} não tem fechamento à vista em "
                        f"{session.isoformat()} para ancorar a estrutura"
                    ),
                    hint=(
                        "confira se o papel negociou na sessão (mercado 010/020) e "
                        "escolha outra data"
                    ),
                )
            )

        forward_brl: float | None = None
        time_to_expiry: float | None = None
        df: float | None = None
        atm_iv_pct: float | None = None
        curve_nodes: list[tuple[int, float]] = []
        if maturity is not None:
            term_row = next(
                (
                    item
                    for item in _term_rows(rows, self._stored_term(paper, session))
                    if item.maturity == maturity
                ),
                None,
            )
            if term_row is None:
                raise SourceFailure(
                    SourceError(
                        code="expiry_not_found",
                        message=(
                            f"{paper} não tem vencimento {maturity.isoformat()} na "
                            f"estrutura a termo de {session.isoformat()}"
                        ),
                        hint="confira o vencimento da série na `chain` do papel",
                    )
                )
            forward_brl = term_row.forward_brl
            time_to_expiry = term_row.t
            # F18.14 + ADR-114: a IV ATM do vencimento é a de `derive/atm.py` (o mesmo
            # `TermRow.iv_atm` do `term`, calculado na leitura); não existe coluna
            # `metrics_term.iv_atm` e não se usa a série de |Δ|≈0,5 como ATM.
            atm_iv_pct = term_row.iv_atm
            curve = self.rates_curve(session)
            curve_nodes = [(node.du, node.rate_annual) for node in curve]
            df = _structure_df(time_to_expiry, curve_nodes)

        structure_legs: list[StructureLeg] = []
        for leg in parsed:
            if leg.kind == "stock":
                structure_legs.append(
                    StructureLeg(
                        kind="stock",
                        ticker=leg.ticker,
                        side=leg.side,
                        quantity=leg.quantity,
                        price_brl=spot,
                        price_low_brl=None,
                        price_high_brl=None,
                        is_liquid=True,
                        option_side=None,
                        style=None,
                        strike_brl=None,
                        iv_pct=None,
                        delta=None,
                        gamma=None,
                        theta_brl=None,
                        vega_brl=None,
                        maturity=None,
                    )
                )
                continue
            row = by_ticker[leg.ticker]
            if row.mid_brl is None or not math.isfinite(row.mid_brl) or row.mid_brl <= 0:
                raise SourceFailure(
                    SourceError(
                        code="metrics_missing",
                        message=(
                            f"a série {leg.ticker} não tem preço (`mid`) em "
                            f"{session.isoformat()}: sem preço não há prêmio"
                        ),
                        hint=(
                            "confira a `series` da série; zero/ausente é ausência de "
                            "negócio, não preço"
                        ),
                    )
                )
            if row.strike_brl is None or row.strike_brl <= 0:
                raise SourceFailure(
                    SourceError(
                        code="metrics_missing",
                        message=(
                            f"a série {leg.ticker} não tem strike válido em "
                            f"{session.isoformat()} (strike {row.strike_brl!r})"
                        ),
                        hint=(
                            "strike 0 em linha de opção é órfão de ajuste de grade "
                            "(IBOV): a série não serve para payoff"
                        ),
                    )
                )
            price_low: float | None = None
            price_high: float | None = None
            if (
                row.bid_brl is not None
                and row.ask_brl is not None
                and row.bid_brl > 0
                and row.ask_brl > 0
                and row.bid_brl < row.ask_brl
            ):
                # Book cruzado (`ask <= bid`) não é book de dois lados: a faixa fica
                # `None` em vez de sair invertida (medido 1 linha no ano: BOVAV181).
                half_spread = (row.ask_brl - row.bid_brl) / 2.0
                price_low = row.mid_brl - half_spread
                price_high = row.mid_brl + half_spread
            structure_legs.append(
                StructureLeg(
                    kind="option",
                    ticker=leg.ticker,
                    side=leg.side,
                    quantity=leg.quantity,
                    price_brl=row.mid_brl,
                    price_low_brl=price_low,
                    price_high_brl=price_high,
                    is_liquid=row.is_liquid,
                    option_side=row.side,
                    style=row.style,
                    strike_brl=row.strike_brl,
                    iv_pct=row.iv_pct,
                    delta=row.delta,
                    gamma=row.gamma,
                    theta_brl=row.theta_brl,
                    vega_brl=row.vega_brl,
                    maturity=row.maturity,
                    iv_fwd_sensitivity_pts=row.iv_fwd_sensitivity_pts,
                    flags=[flag for flag in row.flags if flag in _SENSITIVITY_FLAGS],
                )
            )

        result = evaluate(
            structure_legs,
            spot_brl=spot,
            forward_brl=forward_brl,
            df=df,
            t=time_to_expiry,
            curve=curve_nodes,
            maturity=maturity,
            capital_brl=capital_brl,
            scenarios=scenarios,
            atm_iv_pct=atm_iv_pct,
        )
        # Book/volume da sessão lido **uma vez** (Fase C e Fase D usam o mesmo):
        # nada de segunda leitura por ticker e nada reconstituído de `qty × avg`.
        books = self._session_books(session, [leg.ticker for leg in structure_legs])
        executability = _structure_executability(
            structure_legs,
            books=books,
            rows=by_ticker,
            n_liquid_series=sum(1 for row in rows if row.is_liquid),
        )
        if liquid_only:
            _require_executable_legs(paper, session, executability)
        cost_config, cost_problem = _cost_config()
        cost = round_trip_cost(
            self._structure_cost_legs(structure_legs, books),
            cost_config,
        )
        return StructureEval(
            underlying=paper,
            as_of_session=session,
            model_version=self.derived_model_version() or MODEL_VERSION,
            result=result,
            notes=(
                _structure_notes(result)
                + _cost_notes(cost, cost_problem)
                + _executability_notes(executability)
            ),
            executability=executability,
            cost=cost,
        )

    def _structure_cost_legs(
        self, legs: Sequence[StructureLeg], books: Mapping[str, _StructureBook]
    ) -> list[CostInput]:
        """Pernas resolvidas → `CostInput` (preço da sessão + book + volume de cada uma).

        O volume financeiro vem do `raw_cotahist` **da sessão**, filtrado por
        `refdate` e pelo punhado de tickers da estrutura (`_session_books`) — nunca
        reconstituído a partir de `qty × avg` (o `volume` do arquivo é a fonte da
        verdade, com o `FATCOT` já aplicado; AGENTS). Sem linha ou sem oferta, o
        campo desce `None` e a flag do custo (`volume_missing`/`no_book`) aparece no
        `CostBreakdown`; nada é inferido. O `books` é o mesmo objeto que a Fase D
        usa — uma leitura por estrutura.
        """
        inputs: list[CostInput] = []
        for leg in legs:
            book = books.get(leg.ticker)
            inputs.append(
                CostInput(
                    ticker=leg.ticker,
                    side=leg.side,
                    quantity=leg.quantity,
                    kind=leg.kind,
                    price_brl=leg.price_brl,
                    bid_brl=None if book is None else book.bid_brl,
                    ask_brl=None if book is None else book.ask_brl,
                    volume_brl=None if book is None else book.volume_brl,
                    quote_factor=1 if book is None else book.quote_factor,
                )
            )
        return inputs

    def _session_books(
        self, session: date, tickers: Sequence[str]
    ) -> dict[str, _StructureBook]:
        """Book de fechamento + volume financeiro de cada ticker na sessão (1 query).

        Lê o `raw_cotahist` do ano **filtrado por `refdate`** e pelos tickers da
        estrutura — não varre o ano. Repete a regra do `_chain_rows`: linha de maior
        volume por ticker, `best_bid`/`best_ask` `<= 0` viram `None` (ausência de
        oferta, não preço zero) e o preço por ação divide pelo `quote_factor`.
        `volume` do arquivo é financeiro em centavos → `volume_brl = volume / 100`.
        `trades` é a contagem do dia (informativa: a regra §6.9 já está gravada em
        `metrics_series`; aqui ela só explica o motivo da perna fora da regra).
        """
        wanted = sorted({ticker for ticker in tickers if ticker})
        if not wanted:
            return {}
        paths = self._partitions(session.year)
        if not paths:
            return {}
        marks = ", ".join("?" for _ in wanted)
        rows = self._fetch(
            "SELECT ticker, best_bid, best_ask, volume, quote_factor, trades,"
            "       row_number() OVER (PARTITION BY ticker ORDER BY volume DESC) AS rn"
            " FROM read_parquet(?)"
            f" WHERE refdate = ? AND ticker IN ({marks})"
            "   AND tpmerc IN ('010', '020', '070', '080')",
            paths,
            session,
            *wanted,
        )
        books: dict[str, _StructureBook] = {}
        for row in rows:
            if int(row[6]) != 1:
                continue
            factor = int(row[4]) if row[4] else 1
            bid = _book_price_brl(row[1], factor)
            ask = _book_price_brl(row[2], factor)
            volume = None if row[3] is None else float(row[3]) / 100.0
            books[str(row[0])] = _StructureBook(
                bid_brl=bid,
                ask_brl=ask,
                volume_brl=volume,
                quote_factor=factor,
                trades=None if row[5] is None else int(row[5]),
            )
        return books

    # --------------------------- diário (F7) ----------------------------- #

    def record_decision(self, body: Mapping[str, object]) -> DecisionSummary:
        """Valida e grava decisão sem posição, com previsão opcional."""
        if not isinstance(body, Mapping):
            raise _bad_request("corpo da decisão precisa ser um objeto")
        unknown = sorted(str(key) for key in body if str(key) not in _JOURNAL_KEYS)
        if unknown:
            raise _bad_request(f"campos desconhecidos na decisão: {unknown}")
        session = self._session(_body_date(body.get("date"), "date"))
        underlying = body.get("underlying")
        if not isinstance(underlying, str) or not underlying.strip() or "\x00" in underlying:
            raise _bad_request("underlying precisa ser texto não vazio, sem NUL")
        underlying = underlying.strip().upper()
        if len(underlying) > 32:
            raise _bad_request("underlying excede 32 caracteres")
        if not self.spot_ticker_exists(underlying, session):
            raise SourceFailure(
                SourceError(
                    code="ticker_not_found",
                    message=f"{underlying} não é papel do mercado à vista na sessão {session}",
                    hint="informe o ticker do ativo-objeto, nunca o ticker da opção",
                )
            )
        decision_type = body.get("decision_type")
        if not isinstance(decision_type, str) or decision_type not in _DECISION_TYPES:
            raise _bad_request("decision_type inválido: " + ", ".join(sorted(_DECISION_TYPES)))
        context = _journal_text(body.get("context", ""), "context", maximum=500)
        notes = _journal_text(body.get("notes", ""), "notes", maximum=4000, nullable=True)
        client_id = _client_decision_id(body.get("client_decision_id"))
        prediction = _position_prediction(
            body.get("prediction"),
            session,
            self.lake_calendar(),
        )
        decision = DecisionOpen(
            id=client_id or str(uuid.uuid4()),
            underlying=underlying,
            session=session,
            decision_type=decision_type,
            context=context,
            notes=notes,
            client_decision_id=client_id,
        )
        stored = self.journal.record_decision(
            decision,
            prediction,
            request_fingerprint=_request_fingerprint(body),
        )
        return self._decision_summary(stored)

    def journal_page(
        self,
        date: date | None = None,
        max_rows: int = 20,
        offset: int = 0,
    ) -> JournalPage:
        """Decisões paginadas, opcionalmente restritas a uma sessão."""
        session = None if date is None else self._session(date)
        decisions, total = self.journal.list_decisions(
            session=session,
            offset=offset,
            limit=max_rows,
        )
        as_of = self._session(None)
        model_version = self._model_version_for()
        return JournalPage(
            as_of_session=as_of,
            model_version=model_version,
            decisions=[
                self._decision_summary(row, as_of_session=as_of, model_version=model_version)
                for row in decisions
            ],
            total=total,
        )

    def journal_decision(self, decision_id: str) -> DecisionSummary:
        """Detalhe de uma decisão; ausente vira erro canônico 404."""
        record = self.journal.get_decision(decision_id)
        if record is None:
            raise SourceFailure(
                SourceError(
                    code="decision_not_found",
                    message=f"decisão {decision_id} não existe no journal",
                    hint="confira o id retornado por POST /api/journal",
                )
            )
        return self._decision_summary(record)

    def journal_calibration(
        self,
        max_rows: int = 20,
        offset: int = 0,
    ) -> CalibrationReport:
        """Agrega previsões avaliadas por métrica + horizonte; void fica separado."""
        if (
            isinstance(max_rows, bool)
            or not isinstance(max_rows, int)
            or not 1 <= max_rows <= 60
        ):
            raise _bad_request("max_rows precisa ser inteiro entre 1 e 60")
        if (
            isinstance(offset, bool)
            or not isinstance(offset, int)
            or not 0 <= offset <= 2**63 - 1
        ):
            raise _bad_request("offset precisa ser inteiro não negativo dentro do int64")
        evaluated = [
            prediction
            for prediction in self.journal.list_predictions()
            if prediction.evaluation is not None
        ]
        grouped: dict[tuple[str, int], list[PredictionRecord]] = defaultdict(list)
        for prediction in evaluated:
            grouped[(prediction.metric, prediction.horizon_sessions)].append(prediction)
        groups: list[CalibrationGroup] = []
        for (metric, horizon), records in sorted(grouped.items()):
            counts = _calibration_counts(records)
            groups.append(
                CalibrationGroup(
                    metric=metric,
                    unit=METRIC_SPECS[metric].unit if metric in METRIC_SPECS else "unknown",
                    horizon_sessions=horizon,
                    n=counts.n,
                    hit=counts.hit,
                    miss=counts.miss,
                    void=counts.void,
                    hit_rate_pct=counts.hit_rate_pct,
                    void_reasons=counts.void_reasons,
                )
            )
        return CalibrationReport(
            as_of_session=self._session(None),
            model_version=self._model_version_for(),
            groups=groups[offset : offset + max_rows],
            total=len(groups),
            totals=_calibration_counts(evaluated),
        )

    def prediction_observations(
        self,
        session: date,
        underlyings: Sequence[str] | None = None,
    ) -> dict[tuple[str, str], PredictionObservation]:
        """Observações EOD das métricas suportadas, já na unidade da previsão.

        IV/VRP/RR vêm de `metrics_underlying`. `spot` usa o fechamento dessa
        linha; para papel sem opção, cai no fechamento `010`/`020` do COTAHIST.
        Nenhum campo ausente vira zero.
        """
        session = self._session(session)
        wanted = (
            None
            if underlyings is None
            else {str(ticker).strip().upper() for ticker in underlyings}
        )
        metrics = self._screen_metrics(session)
        observations: dict[tuple[str, str], PredictionObservation] = {}
        for underlying, row in metrics.items():
            if wanted is not None and underlying not in wanted:
                continue
            values = {
                "iv_atm_30d": row.iv_atm_30d,
                "vrp": row.vrp,
                "rr25": row.rr25,
                "spot": (
                    row.spot_cents
                    if row.spot_cents is not None and row.spot_cents > 0
                    else None
                ),
            }
            for metric, spec in METRIC_SPECS.items():
                raw = values[metric]
                if raw is None:
                    continue
                value = float(raw) * spec.scale
                if math.isfinite(value) and (metric != "spot" or value > 0):
                    observations[(underlying, metric)] = PredictionObservation(
                        underlying=underlying,
                        metric=metric,
                        value=value,
                        unit=spec.unit,
                        source=spec.source,
                        model_version=row.model_version,
                    )
        if wanted is not None:
            fallback_version = self._model_version_for()
            for underlying in sorted(wanted):
                if (underlying, "spot") in observations:
                    continue
                spot = self._spot_brl(underlying, session)
                if spot is not None and math.isfinite(spot) and spot > 0:
                    observations[(underlying, "spot")] = PredictionObservation(
                        underlying=underlying,
                        metric="spot",
                        value=spot,
                        unit=METRIC_SPECS["spot"].unit,
                        source="raw_cotahist",
                        model_version=fallback_version,
                    )
        return observations

    def spot_ticker_exists(self, ticker: str, session: date) -> bool:
        """True se o ticker é ativo-objeto `010`/`020` na sessão (não opção)."""
        paths = self._partitions(session.year)
        if not paths:
            return False
        rows = self._fetch(
            "SELECT 1 FROM read_parquet(?) WHERE refdate = ? AND ticker = ?"
            " AND tpmerc IN ('010', '020') LIMIT 1",
            paths,
            session,
            ticker,
        )
        return bool(rows)

    def _decision_summary(
        self,
        record: DecisionOpen,
        *,
        as_of_session: date | None = None,
        model_version: int | None = None,
    ) -> DecisionSummary:
        return DecisionSummary(
            id=record.id,
            underlying=record.underlying,
            session=record.session,
            decision_type=record.decision_type,
            context=record.context,
            notes=record.notes,
            position_id=record.position_id,
            created_at=record.created_at,
            as_of_session=as_of_session or self._session(None),
            model_version=model_version or self._model_version_for(),
            prediction=record.prediction,
        )

    # --------------------------- posições (F6) ---------------------------- #

    def positions(
        self,
        date: date | None = None,
        max_rows: int = 20,
        offset: int = 0,
    ) -> Portfolio:
        """Posições abertas **na sessão** + agregados, com paginação."""
        session = self._session(date)
        records = [
            row for row in self.journal.list_positions() if self._position_open_at(row, session)
        ]
        known = self.lake_calendar()
        events = self.strike_events()
        details = [self._position_detail(row, session, known, events) for row in records]
        start = max(0, int(offset))
        visible = details[start : start + max(0, int(max_rows))]
        summaries = [self._position_summary(row) for row in visible]
        return Portfolio(
            session=session,
            model_version=self._model_version_for(),
            positions=summaries,
            total=len(details),
            totals=self._portfolio_totals(details),
        )

    # ------------------------------ brief (F17.9) ------------------------------ #

    def brief(self, date: date | None = None, horizon_sessions: int = 10) -> BriefDetail:
        """Resumo do dia numa leitura (F17.9, contrato §9): saúde, carteira, papéis com série
        líquida, agenda do universo e avisos fixos por flag. Tudo em lote, nada gravado.

        A **ordem das seções é fixa** (`health`, `positions`, `liquid`, `agenda`, `notes`) e a
        ordem dos papéis é a do critério `n_liquid_series` do `screen` — nenhuma das duas é
        classificação por mérito. `event_moves` dos papéis cobre só os eventos dentro de
        `horizon_sessions` pregões (a lista de eventos considerados para o intervalo-base é a
        do `context`, 45 dias); a lista `past` fica de fora (o `context` a traz).
        """
        if isinstance(horizon_sessions, bool) or not isinstance(horizon_sessions, int):
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"horizon_sessions inválido ({horizon_sessions!r})",
                    hint="use um inteiro de 1 a 30",
                )
            )
        if not 1 <= horizon_sessions <= 30:
            raise SourceFailure(
                SourceError(
                    code="bad_request",
                    message=f"horizon_sessions fora do intervalo ({horizon_sessions})",
                    hint="use um inteiro de 1 a 30",
                )
            )
        bundle = self.screen_bundle(date)
        session = bundle.session
        lake = self.lake_calendar()
        future = trading_sessions(
            session + timedelta(days=1),
            session + timedelta(days=4 * horizon_sessions + 20),
            known=[day for day in lake if day > session],
        )
        limit = future[horizon_sessions - 1] if len(future) >= horizon_sessions else session
        horizon_days = max((limit - session).days, 1)

        health = self.health().to_dict()
        f15 = health.get("f15")
        macro_health = f15.get("macro_calendar") if isinstance(f15, dict) else None
        oi_dates = health.get("oi_available_dates")
        sections: dict[str, object] = {}
        sections["health"] = {
            "last_session": health.get("last_session"),
            "as_of_session": session.isoformat(),
            "age_sessions": health.get("age_sessions"),
            "model_version": health.get("model_version"),
            "coverage": bundle.coverage,
            "last_error": health.get("last_error"),
            "macro_calendar": macro_health,
            "oi_available": (
                session.isoformat() in oi_dates if isinstance(oi_dates, list) else None
            ),
        }
        sections["positions"] = self._brief_positions(session)

        sections["filters"] = self._brief_filters(session, lake)

        liquid_rows = self.screen_select(
            bundle.rows, has_options=None, min_liquid_series=1, sort="n_liquid_series"
        )
        papers = [row.underlying for row in liquid_rows]
        readings = self.screen_readings(
            bundle, liquid_rows, ("fronts", "vol_clean", "skew_pct", "changes")
        )
        terms, _kinds = self._terms_by_paper(bundle, papers)
        macro, macro_note = self._context_macro()
        earnings_by_paper: dict[str, list[tuple[date, str]]] = defaultdict(list)
        wanted_papers = set(papers)
        for item in self.earnings_known_at(session):
            if item.ticker in wanted_papers and session < item.date <= session + timedelta(days=45):
                earnings_by_paper[item.ticker].append(
                    (item.date, item.kind)
                )
        bars = (
            self.stock_bars_many(papers, lake[0], session) if papers and lake else {}
        )
        liquid: list[dict[str, object]] = []
        for row in liquid_rows:
            reading = readings[row.underlying]
            events: list[dict[str, object]] = []
            for when, status in earnings_by_paper.get(row.underlying, []):
                events.append({"date": when.isoformat(), "kind": "earnings", "status": status})
            for item in macro:
                when = item.get("date")
                kind = str(item.get("kind"))
                if (
                    isinstance(when, dt.date)
                    and session < when <= session + timedelta(days=45)
                    and kind in EVENT_MOVE_KINDS
                ):
                    events.append({"date": when.isoformat(), "kind": kind, "status": "macro"})
            events.sort(key=lambda item: (str(item["date"]), str(item["kind"])))
            moves: list[dict[str, object]] = []
            if events:
                adj, _scale, _cash = self._context_adjusted(
                    row.underlying, session, bars.get(row.underlying, [])
                )
                block = self._context_event_moves(
                    row.underlying,
                    session,
                    {"events": events},
                    adj,
                    [],
                    term_rows=terms.get(row.underlying, []),
                )
                for entry in block.get("events", []):  # type: ignore[union-attr]
                    if dt.date.fromisoformat(str(entry["date"])) <= limit:  # type: ignore[index]
                        # o brief é a versão curta: sem `past`, `t1`/`t2`, `status`, `maturity_1`, `iv1/iv2`
                        # `maturity_2/3` (o `context` traz tudo; ficam as vols a termo e o movimento)
                        compact = {
                            k: v
                            for k, v in entry.items()  # type: ignore[union-attr]
                            if k not in _BRIEF_EVENT_DROP
                        }
                        moves.append(compact)
            skew = reading.get("skew_pct")
            liquid.append(
                {
                    "underlying": row.underlying,
                    "n_liquid_series": row.n_liquid_series,
                    "spot_brl": row.spot_brl,
                    "iv_atm_30d": row.iv_atm_30d,
                    "iv_pct_252": row.iv_pct_252,
                    "rv20": row.rv20,
                    "vol_clean": reading.get("vol_clean"),
                    "rr25": row.rr25,
                    "rr25_pct_252": skew.get("rr25_pct_252") if isinstance(skew, dict) else None,
                    "fronts": _brief_fronts(reading.get("fronts")),
                    "changes": reading.get("changes"),
                    "next_earnings": (
                        None
                        if row.earnings_next_date is None
                        else {
                            "date": row.earnings_next_date.isoformat(),
                            "kind": row.earnings_next_kind,
                        }
                    ),
                    "flags": list(row.flags),
                    "event_moves": moves,
                }
            )
        sections["liquid"] = {
            "order": "n_liquid_series desc, n_expiries desc, n_series desc, underlying asc",
            "rows": liquid,
        }
        sections["agenda"] = self._brief_agenda(
            bundle, session, limit, horizon_days, macro, horizon_sessions
        )
        sections["notes"] = self._brief_notes(bundle, liquid, health, macro_note)
        return BriefDetail(
            session=session,
            model_version=bundle.model_version,
            sections=sections,
        )

    def _brief_positions(self, session: date) -> dict[str, object]:
        """Carteira aberta compacta; falha do journal vira `null` + flag, sem derrubar o brief."""
        try:
            portfolio = self.positions(session, max_rows=200, offset=0)
        except Exception as exc:  # noqa: BLE001 — o journal é PostgreSQL; o brief não depende dele
            log.warning("brief: journal indisponível (%s)", type(exc).__name__)
            return {"totals": None, "open": None, "flags": ["journal_unavailable"]}
        return {
            "totals": asdict(portfolio.totals),
            "open": [
                {
                    "underlying": item.underlying,
                    "kind": item.kind,
                    "pnl_brl": item.pnl_brl,
                    "pnl_pct": item.pnl_pct,
                    "pnl_frac": item.pnl_frac,
                    "days_to_expiry": item.days_to_expiry,
                    "maturity": item.maturity,
                    "flags": list(item.flags),
                }
                for item in portfolio.positions
            ],
            "total": portfolio.total,
            "flags": [],
        }

    def _brief_filters(
        self, session: date, lake: Sequence[date]
    ) -> dict[str, object]:
        """Acertos de filtro da sessão e quantos são novos contra a anterior (F19.6).

        Uma consulta para as duas sessões (não uma por filtro); o nome é
        `matched` — o produto não tem taxa de acerto nem classe (ADR-023/024).
        PostgreSQL fora → `rows: []` + `filters_unavailable` e o brief segue.
        """
        previous = max((day for day in lake if day < session), default=None)
        state = load_filter_state(self.data_dir)
        state_session = None if state is None else state.get("session")
        evaluated = (
            str(state_session)
            if isinstance(state_session, str) and state_session == session.isoformat()
            else None
        )
        try:
            hits = self.journal.filter_hits_in_sessions(
                [session, previous] if previous is not None else [session]
            )
            history = self.journal.list_filters(history=True)
        except Exception as exc:  # noqa: BLE001 — PostgreSQL é externo ao brief
            log.warning("brief: filtros indisponíveis (%s)", type(exc).__name__)
            return {
                "session": session.isoformat(),
                "evaluated_session": evaluated,
                "rows": [],
                "flags": ["filters_unavailable"],
            }
        # Nome/nível de **toda** versão com acerto na sessão: o `filter_hit` é
        # append-only, então a versão antiga pode ter acerto e não estar no
        # sidecar (que só lista as ativas). `active` diz qual é a corrente.
        known: dict[tuple[str, int], dict[str, object]] = {}
        seen_names: set[str] = set()
        for record in history:
            active = record.name not in seen_names
            seen_names.add(record.name)
            known[(record.id, record.version)] = {
                "name": record.name,
                "level": record.level,
                "active": active,
            }
        current = hits.get(session, [])
        before = hits.get(previous, []) if previous is not None else []
        before_subjects: dict[tuple[str, int], set[str]] = defaultdict(set)
        for hit in before:
            before_subjects[(hit.filter_id, hit.filter_version)].add(hit.subject)
        grouped: dict[tuple[str, int], dict[str, object]] = {}
        for hit in current:
            key = (hit.filter_id, hit.filter_version)
            info = known.get(key, {})
            row = grouped.setdefault(
                key,
                {
                    "filter_id": hit.filter_id,
                    "name": info.get("name"),
                    "version": hit.filter_version,
                    "level": info.get("level") or hit.level,
                    "active": bool(info.get("active", False)),
                    "subjects": [],
                    "new_subjects": [],
                },
            )
            if hit.subject not in row["subjects"]:  # type: ignore[operator]
                row["subjects"].append(hit.subject)  # type: ignore[union-attr]
        if state is not None and evaluated is not None:
            stored = state.get("filters")
            for item in stored if isinstance(stored, list) else []:
                if not isinstance(item, Mapping):
                    continue
                key = (str(item.get("id")), int(item.get("version") or 0))
                info = known.get(key, {})
                entry = grouped.setdefault(
                    key,
                    {
                        "filter_id": key[0],
                        "name": item.get("name") or info.get("name"),
                        "version": key[1],
                        "level": item.get("level") or info.get("level"),
                        "active": bool(info.get("active", False)),
                        "subjects": [],
                        "new_subjects": [],
                    },
                )
                if entry.get("name") is None:
                    entry["name"] = item.get("name")
                if entry.get("level") is None:
                    entry["level"] = item.get("level")
        rows: list[dict[str, object]] = []
        for key in sorted(grouped, key=lambda pair: (str(grouped[pair]["name"] or ""), pair[1])):
            item = grouped[key]
            subjects = sorted(str(subject) for subject in item["subjects"])  # type: ignore[union-attr]
            new_subjects = sorted(
                set(subjects) - before_subjects.get(key, set())
            )
            truncated = len(subjects) > 20 or len(new_subjects) > 20
            rows.append(
                {
                    "filter_id": item["filter_id"],
                    "name": item["name"],
                    "version": item["version"],
                    "level": item["level"],
                    "active": item["active"],
                    "matched": len(subjects),
                    "subjects": subjects[:20],
                    "new_since_previous": len(new_subjects),
                    "new_subjects": new_subjects[:20],
                    "truncated": truncated,
                }
            )
        flags: list[str] = []
        if evaluated is None:
            flags.append("filters_not_evaluated")
        return {
            "session": session.isoformat(),
            "previous_session": None if previous is None else previous.isoformat(),
            "evaluated_session": evaluated,
            "rows": rows[:20],
            "flags": flags,
        }

    def _brief_agenda(
        self,
        bundle: ScreenBundle,
        session: date,
        limit: date,
        horizon_days: int,
        macro: Sequence[dict[str, object]],
        horizon_sessions: int,
    ) -> dict[str, object]:
        """Eventos do universo nos próximos `horizon_sessions` pregões (calendário estendido)."""
        universe = {row.underlying for row in bundle.rows}
        grouped: dict[tuple[date, str, str], set[str] | None] = {}

        def add(day: date, kind: str, label: str, tickers: Iterable[str] | None) -> None:
            key = (day, kind, label)
            if tickers is None:
                grouped[key] = None
            elif grouped.get(key, set()) is not None:
                grouped.setdefault(key, set()).update(tickers)  # type: ignore[union-attr]

        paths = self._partitions_for("metrics_series", session.year)
        if paths:
            for (maturity,) in self._fetch(
                "SELECT DISTINCT maturity FROM read_parquet(?) WHERE refdate = ?"
                " AND maturity > ? AND maturity <= ?",
                paths,
                session,
                session,
                limit,
            ):
                add(maturity, "expiry", "Vencimento de opção", None)
        for item in macro:
            when = item.get("date")
            if isinstance(when, dt.date) and session < when <= limit:
                add(when, str(item.get("kind")), str(item.get("label")), None)
        for item in self.earnings_known_at(session):
            if item.ticker in universe and session < item.date <= limit:
                add(item.date, "earnings", "Resultado", [item.ticker])
        for action in read_corporate_actions(self.data_dir):
            if action.ticker not in universe:
                continue
            for event in declared_ahead([action], as_of=session, horizon_days=horizon_days):
                if event.date <= limit:
                    add(event.date, event.kind, event.label, [action.ticker])
        items = [
            {
                "date": key[0].isoformat(),
                "kind": key[1],
                "label": key[2],
                "tickers": None if tickers is None else sorted(tickers),
            }
            for key, tickers in sorted(grouped.items(), key=lambda pair: pair[0])
        ]
        return {
            "horizon_sessions": horizon_sessions,
            "until": limit.isoformat(),
            "items": items,
        }

    def _brief_notes(
        self,
        bundle: ScreenBundle,
        liquid: Sequence[Mapping[str, object]],
        health: Mapping[str, object],
        macro_note: str | None,
    ) -> list[str]:
        """Avisos de texto FIXO por flag/condição; nunca opinião."""
        notes: list[str] = []
        exits: list[str] = []
        shock_dates: Counter[str] = Counter()
        for item in liquid:
            vol = item.get("vol_clean")
            if isinstance(vol, dict) and vol.get("shock_date") is not None:
                out = vol.get("exits_on")
                if isinstance(out, dict) and out.get("rv30"):
                    exits.append(str(out["rv30"]))
                    shock_dates[str(vol["shock_date"])] += 1
        if exits:
            common, how_many = shock_dates.most_common(1)[0]
            notes.append(
                f"A volatilidade realizada de 30 pregões de {len(exits)} dos {len(liquid)} papéis "
                f"com série líquida ainda contém o pregão que mais pesa na variância "
                f"({how_many} deles por {common}); esse pregão sai da janela entre "
                f"{min(exits)} e {max(exits)}. O prêmio de volatilidade desses papéis é lido "
                "com esse contexto."
            )
        screen_shocked = sum(1 for row in bundle.rows if row.status == "ok" and row.rv_shock_date)
        if screen_shocked:
            notes.append(
                f"{screen_shocked} papéis do universo têm um único pregão com 50% ou mais da "
                "variância de 30 pregões (flag rv_shock_day)."
            )
        f15 = health.get("f15")
        macro = f15.get("macro_calendar") if isinstance(f15, dict) else None
        if isinstance(macro, dict) and macro.get("stale"):
            notes.append(
                "O calendário macro está perto do fim da cobertura "
                f"(valid_until {macro.get('valid_until')}); datas depois disso não aparecem na agenda."
            )
        if macro_note:
            notes.append("O calendário macro não foi lido (macro_calendar_missing).")
        oi_dates = health.get("oi_available_dates")
        if isinstance(oi_dates, list) and bundle.session.isoformat() not in oi_dates:
            notes.append(
                "As posições em aberto da sessão ainda não foram publicadas: variação de OI e "
                "dias para liquidar ficam nulos (oi_unavailable)."
            )
        if health.get("last_error"):
            notes.append("A última tentativa de atualização de dados registrou erro (health.last_error).")
        coverage = bundle.coverage
        if isinstance(coverage, dict) and coverage.get("iv_atm_coverage_low"):
            notes.append("A cobertura de IV ATM de 30 dias da sessão está abaixo do piso (iv_atm_coverage_low).")
        return notes

    def position(self, position_id: str, date: date | None = None) -> PositionDetail:
        """Detalhe as-of; fechada usa o snapshot do close, não mistura sessões."""
        record = self.journal.get_position(position_id)
        if record is None:
            raise SourceFailure(
                SourceError(
                    code="position_not_found",
                    message=f"posição {position_id} não existe no journal",
                    hint="confira o id retornado por POST /api/positions",
                )
            )
        requested = self._session(date)
        if requested < record.opened_session:
            raise SourceFailure(
                SourceError(
                    code="position_not_found",
                    message=f"posição {position_id} ainda não existia em {requested.isoformat()}",
                    hint="consulte uma sessão igual ou posterior à abertura",
                )
            )
        session = (
            record.close_event.session
            if record.close_event is not None and requested >= record.close_event.session
            else requested
        )
        return self._position_detail(record, session)

    @staticmethod
    def _position_open_at(record: PositionOpen, session: date) -> bool:
        return record.opened_session <= session and (
            record.close_event is None or record.close_event.session > session
        )

    def open_position(self, body: Mapping[str, object]) -> PositionDetail:
        """Valida as pernas pelo lake e grava abertura append-only."""
        if not isinstance(body, Mapping):
            raise _bad_request("corpo da posição precisa ser um objeto")
        unknown = sorted(str(key) for key in body if str(key) not in _POSITION_KEYS)
        if unknown:
            raise _bad_request(f"campos desconhecidos na posição: {unknown}")
        session = self._session(_body_date(body.get("date"), "date"))
        underlying = body.get("underlying")
        if underlying is not None and (
            not isinstance(underlying, str) or len(underlying.strip()) > 32
        ):
            raise _bad_request("underlying precisa ser texto de até 32 caracteres")
        evaluation = self.structure_eval(
            body.get("legs"),
            underlying=underlying,
            date=session,
            scenarios=False,
        )
        result = evaluation.result
        notes = body.get("notes")
        if notes is None:
            notes = ""
        if not isinstance(notes, str) or len(notes) > 2000 or "\x00" in notes:
            raise _bad_request("notes precisa ser texto de até 2000 caracteres ou null, sem NUL")
        capital_limit = _optional_nonnegative(body.get("capital_limit_brl"), "capital_limit_brl")
        client_position_id = _client_position_id(body.get("client_position_id"))
        fingerprint = _request_fingerprint(body)
        record = PositionRecord(
            id=client_position_id or str(uuid.uuid4()),
            underlying=evaluation.underlying,
            kind=derive_kind(result.legs),
            opened_session=session,
            opened_at=dt.datetime.now(dt.UTC),
            capital_committed_brl=result.capital_committed_brl,
            capital_limit_brl=capital_limit,
            notes=notes,
            entry_iv_atm_30d=self._position_iv(evaluation.underlying, session),
            breakeven_json=json.dumps(result.breakeven_brl, separators=(",", ":")),
        )
        legs = [
            PositionLegRecord(
                position_id="",
                ticker=leg.ticker,
                side=leg.side,
                type=(
                    "stock" if leg.kind == "stock" else "call" if leg.option_side == "C" else "put"
                ),
                maturity=leg.maturity,
                qty=leg.quantity,
                entry_price_brl=leg.price_brl,
                entry_strike_brl=leg.strike_brl,
                entry_iv_pct=leg.iv_pct,
                entry_delta=leg.delta,
            )
            for leg in result.legs
        ]
        prediction = _position_prediction(
            body.get("prediction"),
            session,
            self.lake_calendar(),
        )
        opened = self.journal.open_position(
            record,
            legs,
            prediction,
            request_fingerprint=fingerprint,
        )
        return self.position(opened.id, date=session)

    def close_position(
        self,
        position_id: str,
        body: Mapping[str, object],
    ) -> PositionDetail:
        """Fecha pelo mark EOD e acrescenta evento `close` (sem UPDATE)."""
        if not isinstance(body, Mapping):
            raise _bad_request("corpo do fechamento precisa ser um objeto")
        unknown = sorted(str(key) for key in body if str(key) != "date")
        if unknown:
            raise _bad_request(f"campos desconhecidos no fechamento: {unknown}")
        record = self.journal.get_position(position_id)
        if record is None:
            raise SourceFailure(
                SourceError(
                    code="position_not_found",
                    message=f"posição {position_id} não existe no journal",
                    hint="confira o id retornado por POST /api/positions",
                )
            )
        if record.close_event is not None:
            raise SourceFailure(
                SourceError(
                    code="position_closed",
                    message=f"posição {position_id} já está fechada",
                    hint="não há segunda saída: o journal é append-only",
                )
            )
        session = self._session(_body_date(body.get("date"), "date"))
        if session < record.opened_session:
            raise _bad_request("a sessão de fechamento não pode anteceder a abertura")
        marks, spot = self._position_marks(record, session)
        missing = [
            mark.ticker
            for mark in marks
            if mark.mark_brl is None
            or not math.isfinite(mark.mark_brl)
            or mark.mark_brl <= 0.0
        ]
        if missing:
            raise _bad_request(
                "não é possível fechar sem marca positiva de todas as pernas: "
                + ", ".join(missing)
            )
        pnl = marked_pnl(record.legs, {mark.leg_id: mark for mark in marks})
        self.journal.close_position(
            position_id,
            session,
            {
                "pnl_brl": pnl,
                "spot_brl": spot,
                "iv_atm_30d": self._position_iv(record.underlying, session),
                "marks": [asdict(mark) for mark in marks],
            },
        )
        return self.position(position_id, date=session)

    def _position_marks(
        self,
        record: PositionOpen,
        session: date,
    ) -> tuple[list[PositionMark], float | None]:
        """Marcação EOD por `(ticker, maturity)`; zero bruto não vira preço."""
        rows = self._chain_rows(record.underlying, session)
        by_series = {(row.ticker, row.maturity): row for row in rows}
        raw_spot = self._spot_brl(record.underlying, session)
        spot = (
            raw_spot
            if raw_spot is not None and math.isfinite(raw_spot) and raw_spot > 0.0
            else None
        )
        marks: list[PositionMark] = []
        for leg in record.legs:
            if leg.type == "stock":
                marks.append(
                    PositionMark(
                        leg_id=leg.id,
                        ticker=leg.ticker,
                        mark_brl=spot,
                        strike_brl=None,
                        iv_pct=None,
                        delta=1.0 if spot is not None else None,
                        gamma=0.0 if spot is not None else None,
                        theta_brl=0.0 if spot is not None else None,
                        vega_brl=0.0 if spot is not None else None,
                        spread_brl=None,
                        spread_pct=None,
                        one_sided=False,
                        flags=[] if spot is not None else ["mark_missing"],
                    )
                )
                continue
            row = by_series.get((leg.ticker, leg.maturity))
            expected_side = "C" if leg.type == "call" else "P"
            if row is None or row.side != expected_side:
                marks.append(
                    PositionMark(
                        leg_id=leg.id,
                        ticker=leg.ticker,
                        mark_brl=None,
                        strike_brl=None,
                        iv_pct=None,
                        delta=None,
                        gamma=None,
                        theta_brl=None,
                        vega_brl=None,
                        spread_brl=None,
                        spread_pct=None,
                        one_sided=True,
                        flags=["mark_missing"],
                    )
                )
                continue
            candidates = (row.mid_brl, row.close_brl)
            mark = next(
                (
                    value
                    for value in candidates
                    if value is not None and math.isfinite(value) and value > 0.0
                ),
                None,
            )
            one_sided = row.bid_brl is None or row.ask_brl is None
            flags = list(row.flags)
            if one_sided:
                flags.append("one_sided")
            if mark is None:
                flags.append("mark_missing")
            marks.append(
                PositionMark(
                    leg_id=leg.id,
                    ticker=leg.ticker,
                    mark_brl=mark,
                    strike_brl=(
                        _snapshot_float(row.strike_brl)
                        if _snapshot_float(row.strike_brl) is not None
                        and _snapshot_float(row.strike_brl) > 0.0
                        else None
                    ),
                    iv_pct=_snapshot_float(row.iv_pct),
                    delta=_snapshot_float(row.delta),
                    gamma=_snapshot_float(row.gamma),
                    theta_brl=_snapshot_float(row.theta_brl),
                    vega_brl=_snapshot_float(row.vega_brl),
                    spread_brl=_snapshot_float(row.spread_brl),
                    spread_pct=_snapshot_float(row.spread_pct),
                    one_sided=one_sided,
                    flags=flags,
                )
            )
        return marks, spot

    def _position_detail(
        self,
        record: PositionOpen,
        session: date,
        known_sessions: Sequence[date] | None = None,
        strike_events: Sequence[EventRow] | None = None,
    ) -> PositionDetail:
        """Monta marcação, gregas, alertas, tese e payoff de uma posição."""
        closed_here = record.close_event is not None and record.close_event.session <= session
        snapshot = _position_close_snapshot(record) if closed_here else None
        if closed_here and snapshot is None:
            marks = _missing_position_marks(record)
            spot = None
            pnl = None
            snapshot_iv = None
        elif snapshot is not None:
            marks, spot, pnl, snapshot_iv = snapshot
        else:
            marks, spot = self._position_marks(record, session)
            snapshot_iv = None
            try:
                pnl = marked_pnl(record.legs, {mark.leg_id: mark for mark in marks})
            except ValueError:
                pnl = None
        mark_map = {mark.leg_id: mark for mark in marks}
        greeks = aggregate_greeks(record.legs, mark_map, spot) if spot is not None else None
        if closed_here and snapshot is None:
            pnl = None
        capital = record.capital_committed_brl
        # ADR-116: `pnl_pct` em % (5,0 = 5%); `pnl_frac` é a fração (0,05).
        pnl_frac = pnl / capital if pnl is not None and capital is not None and capital > 0 else None
        pnl_pct = None if pnl_frac is None else 100.0 * pnl_frac
        maturities = [leg.maturity for leg in record.legs if leg.maturity is not None]
        maturity = min(maturities) if maturities else None
        days = None
        if maturity is not None:
            days = 0 if maturity <= session else business_days(
                trading_sessions(session, maturity, known_sessions or self.lake_calendar()),
                session,
                maturity,
            )
        deltas_now = [
            None if leg.type == "stock" else mark_map[leg.id].delta for leg in record.legs
        ]
        deltas_entry = [None if leg.type == "stock" else leg.entry_delta for leg in record.legs]
        current_iv = snapshot_iv if closed_here else self._position_iv(record.underlying, session)
        flags: set[str] = set()
        for mark in marks:
            flags.update(mark.flags)
        if greeks is not None:
            flags.update(greeks.flags)
        else:
            flags.add("mark_missing")
        if closed_here and snapshot is None:
            flags.add("close_snapshot_missing")
        if capital is None:
            flags.add("unbounded_loss")
        flags.update(
            position_flags(
                days,
                deltas_now,
                deltas_entry,
                event_in_window=self._position_event_in_window(
                    record,
                    session,
                    days,
                    known_sessions or self.lake_calendar(),
                    strike_events if strike_events is not None else self.strike_events(),
                ),
                thesis_failed=record.prediction is not None and record.prediction.status == "miss",
                capital_over=record.capital_limit_brl is not None
                and capital is not None
                and capital > record.capital_limit_brl,
            )
        )
        if pnl is None:
            flags.add("mark_missing")
        breakevens: list[float] = []
        payoff: list[PayoffPoint] = []
        if spot is not None:
            try:
                breakevens, payoff = payoff_snapshot(record.legs, mark_map, spot)
            except ValueError:
                flags.add("payoff_unavailable")
        entry_iv = record.entry_iv_atm_30d
        thesis = (
            f"IV ATM 30d {_fmt_optional(entry_iv)} → {_fmt_optional(current_iv)}"
            " · sem previsão vinculada"
        )
        if record.prediction is not None:
            prediction = record.prediction
            thesis = (
                f"IV ATM 30d {_fmt_optional(entry_iv)} → {_fmt_optional(current_iv)}"
                f" · {prediction.metric} {prediction.operator} "
                f"{_fmt_optional(prediction.value)} ({prediction.status}; "
                f"observado {_fmt_optional(prediction.observed)})"
            )
        return PositionDetail(
            id=record.id,
            underlying=record.underlying,
            kind=record.kind,
            status="closed" if closed_here else "open",
            opened_session=record.opened_session,
            closed_session=record.close_event.session if closed_here else None,
            capital_committed_brl=capital,
            capital_limit_brl=record.capital_limit_brl,
            pnl_brl=pnl,
            pnl_pct=pnl_pct,
            pnl_frac=pnl_frac,
            delta=None if greeks is None or not greeks.complete else greeks.delta,
            delta_exposure_brl=(
                None if greeks is None or not greeks.complete else greeks.delta_exposure_brl
            ),
            gamma=None if greeks is None or not greeks.complete else greeks.gamma,
            theta_brl=(None if greeks is None or not greeks.complete else greeks.theta_brl),
            vega_brl=None if greeks is None or not greeks.complete else greeks.vega_brl,
            days_to_expiry=days,
            maturity=maturity,
            breakeven_brl=breakevens,
            flags=sorted(flags),
            notes=record.notes or None,
            session=session,
            model_version=self._model_version_for(),
            legs=[
                {
                    "id": leg.id,
                    "ticker": leg.ticker,
                    "side": leg.side,
                    "type": "option" if leg.type in {"call", "put"} else "stock",
                    "option_side": (
                        None if leg.type == "stock" else "C" if leg.type == "call" else "P"
                    ),
                    "maturity": leg.maturity,
                    "qty": leg.qty,
                    "entry_price_brl": leg.entry_price_brl,
                    "entry_strike_brl": leg.entry_strike_brl,
                    "current_strike_brl": mark_map[leg.id].strike_brl,
                    "entry_iv_pct": leg.entry_iv_pct,
                    "entry_delta": leg.entry_delta,
                }
                for leg in record.legs
            ],
            marks=marks,
            entry_iv_atm_30d=entry_iv,
            current_iv_atm_30d=current_iv,
            prediction=record.prediction,
            thesis_line=thesis,
            payoff=payoff,
        )

    def _position_iv(self, underlying: str, session: date) -> float | None:
        """IV ATM 30d direto da tabela derivada, mesmo fora do universo do screen."""
        metric = self._screen_metrics(session).get(underlying)
        return None if metric is None else metric.iv_atm_30d

    @staticmethod
    def _position_event_in_window(
        record: PositionOpen,
        session: date,
        days_to_expiry: int | None,
        known_sessions: Sequence[date],
        events: Sequence[EventRow],
    ) -> bool:
        if days_to_expiry is not None and 0 <= days_to_expiry <= 5:
            return True
        window = set(trading_sessions(session, session + timedelta(days=15), known_sessions)[:6])
        return any(
            event.underlying == record.underlying
            and event.date in window
            and event.date <= session
            for event in events
        )

    @staticmethod
    def _position_summary(detail: PositionDetail) -> PositionSummary:
        return PositionSummary(
            id=detail.id,
            underlying=detail.underlying,
            kind=detail.kind,
            status=detail.status,
            opened_session=detail.opened_session,
            closed_session=detail.closed_session,
            capital_committed_brl=detail.capital_committed_brl,
            capital_limit_brl=detail.capital_limit_brl,
            pnl_brl=detail.pnl_brl,
            pnl_pct=detail.pnl_pct,
            pnl_frac=detail.pnl_frac,
            delta=detail.delta,
            delta_exposure_brl=detail.delta_exposure_brl,
            gamma=detail.gamma,
            theta_brl=detail.theta_brl,
            vega_brl=detail.vega_brl,
            days_to_expiry=detail.days_to_expiry,
            maturity=detail.maturity,
            breakeven_brl=detail.breakeven_brl,
            flags=detail.flags,
            notes=detail.notes,
        )

    @staticmethod
    def _portfolio_totals(details: Sequence[PositionDetail]) -> PortfolioTotals:
        capitals = [row.capital_committed_brl for row in details]
        capital = (
            None
            if any(value is None for value in capitals)
            else float(sum(float(value) for value in capitals))
        )

        def total(field: str) -> float | None:
            values = [getattr(row, field) for row in details]
            if any(value is None for value in values):
                return None
            return float(sum(float(value) for value in values))

        pnl = total("pnl_brl")
        flags = sorted({flag for row in details for flag in row.flags})
        return PortfolioTotals(
            open_positions=len(details),
            capital_committed_brl=capital,
            pnl_brl=pnl,
            pnl_pct=(
                100.0 * pnl / capital
                if pnl is not None and capital is not None and capital > 0
                else None
            ),
            pnl_frac=(
                pnl / capital
                if pnl is not None and capital is not None and capital > 0
                else None
            ),
            delta=total("delta"),
            delta_exposure_brl=total("delta_exposure_brl"),
            gamma=total("gamma"),
            theta_brl=total("theta_brl"),
            vega_brl=total("vega_brl"),
            flags=flags,
        )

    def _structure_paper(
        self,
        legs: Sequence[StructureLegInput],
        underlying: str | None,
        session: date,
    ) -> str:
        """Papel da estrutura: ISIN das opções (uma só), ou o ticker da ação.

        Todas as opções têm de resolver para o **mesmo** papel; a perna de ação só
        entra com o ticker do papel resolvido. Divergência (entre opções, entre a
        ação e o papel, ou contra `underlying`) é `underlying_mismatch`.
        """
        wanted = _clean_ticker(underlying) if underlying is not None else None
        option_tickers = [leg.ticker for leg in legs if leg.kind == "option"]
        if option_tickers:
            found, papers = self._option_papers(option_tickers, session)
            for ticker in option_tickers:
                if ticker not in found:
                    raise SourceFailure(
                        SourceError(
                            code="ticker_not_found",
                            message=(
                                f"{ticker} não é série de opção (070/080) em {session.isoformat()}"
                            ),
                            hint=(
                                "confira o ticker da série e a sessão; a série "
                                "existe no lake mas pode não ter negociado no dia"
                            ),
                        )
                    )
                if ticker not in papers:
                    raise SourceFailure(
                        SourceError(
                            code="underlying_mismatch",
                            message=(
                                f"não foi possível resolver o papel de {ticker} pelo "
                                f"ISIN em {session.isoformat()}"
                            ),
                            hint=(
                                "o ISIN da série não casa com nenhuma linha 010/020 "
                                "do dia (pode ser ISIN-placeholder de dia ex); "
                                "escolha uma série com papel resolvido"
                            ),
                        )
                    )
            resolved = sorted(set(papers.values()))
            if len(resolved) > 1:
                raise SourceFailure(
                    SourceError(
                        code="underlying_mismatch",
                        message=(
                            "as opções da estrutura são de papéis diferentes: "
                            + ", ".join(resolved)
                        ),
                        hint="a estrutura é de um único papel (opção→papel é pelo ISIN)",
                    )
                )
            paper = resolved[0]
            if wanted is not None and wanted != paper:
                raise SourceFailure(
                    SourceError(
                        code="underlying_mismatch",
                        message=(
                            f"underlying pedido ({wanted}) difere do papel resolvido "
                            f"pelas opções ({paper})"
                        ),
                        hint="ajuste `underlying` ou as séries da estrutura",
                    )
                )
            foreign = sorted({leg.ticker for leg in legs if leg.kind == "stock"} - {paper})
            if foreign:
                raise SourceFailure(
                    SourceError(
                        code="underlying_mismatch",
                        message=(
                            f"perna de ação fora do papel da estrutura ({paper}): "
                            + ", ".join(foreign)
                        ),
                        hint="a perna de ação tem de ser o próprio papel das opções",
                    )
                )
            return paper

        papers = sorted({leg.ticker for leg in legs})
        if len(papers) > 1:
            raise SourceFailure(
                SourceError(
                    code="underlying_mismatch",
                    message=("estrutura só de ação com mais de um papel: " + ", ".join(papers)),
                    hint="a estrutura é de um papel só; separe em duas avaliações",
                )
            )
        paper = papers[0]
        if wanted is not None and wanted != paper:
            raise SourceFailure(
                SourceError(
                    code="underlying_mismatch",
                    message=f"underlying pedido ({wanted}) difere da ação ({paper})",
                    hint="ajuste `underlying` ou o ticker da perna de ação",
                )
            )
        return paper

    def _option_papers(
        self, tickers: Sequence[str], session: date
    ) -> tuple[set[str], dict[str, str]]:
        """`(tickers presentes na sessão, ticker->papel)` — vínculo **pelo ISIN**.

        O ponto de partida é o `raw_cotahist` da sessão (`070`/`080` →
        `isin_underlying`), casado com a linha à vista (`010` antes de `020`) do
        **mesmo dia**, como `_chain_rows`. Opção presente sem papel resolvido sai de
        `papers` (e não de `found`): as duas ausências têm erros diferentes.
        """
        paths = self._partitions(session.year)
        if not paths:
            raise _missing_lake_failure(self.data_dir)
        wanted = [str(ticker) for ticker in tickers]
        sql = (
            "WITH options AS ("
            "  SELECT DISTINCT ticker, isin_underlying FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('070', '080')"
            "    AND isin_underlying <> ''"
            "    AND ticker IN (SELECT unnest($tickers::VARCHAR[]))"
            "), spot AS ("
            "  SELECT ticker, isin_underlying,"
            "         row_number() OVER (PARTITION BY isin_underlying"
            "           ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END) AS rn"
            "  FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('010', '020')"
            "    AND isin_underlying <> ''"
            ")"
            " SELECT o.ticker, s.ticker FROM options o"
            " LEFT JOIN spot s ON s.isin_underlying = o.isin_underlying AND s.rn = 1"
        )
        rows = self._fetch_named(
            sql,
            {
                "raw": [str(path) for path in paths],
                "day": session,
                "tickers": wanted,
            },
        )
        found: set[str] = set()
        papers: dict[str, str] = {}
        for ticker, paper in rows:
            found.add(str(ticker))
            if paper is not None:
                papers[str(ticker)] = str(paper)
        return found, papers

    def _structure_option_failure(self, ticker: str, paper: str, session: date) -> SourceFailure:
        """Ausência da série na cadeia do papel: métrica faltando ou ticker errado."""
        metric_paths = self._partitions_for("metrics_series", session.year)
        has_series = bool(
            metric_paths
            and self._fetch(
                "SELECT 1 FROM read_parquet(?) WHERE ticker = ? AND refdate = ? LIMIT 1",
                metric_paths,
                ticker,
                session,
            )
        )
        if has_series:
            return SourceFailure(
                SourceError(
                    code="metrics_missing",
                    message=(
                        f"a série {ticker} tem linha em metrics_series em "
                        f"{session.isoformat()}, mas não entrou na cadeia de {paper}"
                    ),
                    hint=(
                        "rode `b3o metrics` para a sessão e confira se o ISIN da "
                        "série resolve para o papel no dia"
                    ),
                )
            )
        return SourceFailure(
            SourceError(
                code="ticker_not_found",
                message=(
                    f"{ticker} não é série de opção de {paper} com métrica em {session.isoformat()}"
                ),
                hint=(
                    "confira o ticker/série na `chain` do papel e se a sessão tem "
                    "métricas gravadas (a linha de `metrics_series` é o que dá preço"
                    " e gregas para avaliar)"
                ),
            )
        )

    # --------------------- internos das leituras do F3 -------------------- #

    def _session(self, date: date | None) -> date:
        """Sessão pedida (ou a última do lake); fora do lake → `no_session`."""
        lake = self.lake_calendar()
        if not lake:
            raise _missing_lake_failure(self.data_dir)
        if date is None:
            return lake[-1]
        if date not in lake:
            raise SourceFailure(
                SourceError(
                    code="no_session",
                    message=f"sessão {date.isoformat()} não existe no lake",
                    hint=(
                        f"o lake tem {len(lake)} sessão(ões), de "
                        f"{lake[0].isoformat()} a {lake[-1].isoformat()} — use uma "
                        "data desse intervalo ou rode `b3o prepare`"
                    ),
                )
            )
        return date

    def _require_underlying(self, ticker: str) -> None:
        """Papel existe como `010`/`020` (em qualquer ano) ou em `metrics_underlying`."""
        paths = self._partitions(None)
        if not paths:
            raise _missing_lake_failure(self.data_dir)
        rows = self._fetch(
            "SELECT 1 FROM read_parquet(?) WHERE ticker = ? AND tpmerc IN ('010', '020') LIMIT 1",
            paths,
            ticker,
        )
        if rows:
            return
        metrics = self._partitions_for("metrics_underlying", None)
        if metrics and self._fetch(
            "SELECT 1 FROM read_parquet(?) WHERE underlying = ? LIMIT 1",
            metrics,
            ticker,
        ):
            return
        raise SourceFailure(
            SourceError(
                code="ticker_not_found",
                message=f"{ticker} não é um papel do mercado à vista (010/020) no lake",
                hint=(
                    "confira o ticker (maiúsculas, sem sufixo); para série de opção use "
                    "`series`/`chain` com o ticker da série"
                ),
            )
        )

    def _with_flow(
        self, rows: list[ChainRow], paper: str | None, session: date
    ) -> list[ChainRow]:
        """Acrescenta aos `rows` os campos de fluxo e provento (F17.2), em lote."""
        flow = self._flow_fields([row.ticker for row in rows], session)
        divs = self._ex_div_by_maturity(paper, session, {row.maturity for row in rows})
        enriched: list[ChainRow] = []
        for row in rows:
            fields = dict(flow[row.ticker])
            div = divs[row.maturity]
            extra = [*fields.pop("flags"), *div["flags"]]  # type: ignore[misc]
            enriched.append(
                replace(
                    row,
                    flow_flags=extra,
                    ex_div_before_expiry=div["ex_div_before_expiry"],  # type: ignore[arg-type]
                    ex_div_amount_brl=div["ex_div_amount_brl"],  # type: ignore[arg-type]
                    **fields,  # type: ignore[arg-type]
                )
            )
        return enriched

    # ------------------ fluxo por série e provento (F17.2) ------------------ #

    def _flow_fields(self, tickers: Sequence[str], session: date) -> dict[str, dict[str, object]]:
        """Campos de fluxo da F17.2 por ticker de opção, **em lote** (contrato F17 §2).

        Uma consulta de raw para a janela de 5 sessões do lake que terminam na
        sessão (a linha de maior `volume` por `(ticker, refdate)`, como
        `option_trades_on`) e **uma** de OI para as até três datas necessárias.
        `volume_brl = volume / 100` (FATCOT já aplicado, centavos). OI só da
        **própria** sessão (decisão do dono na F16): outra data não substitui.
        Devolve `{ticker: {campo: valor, "flags": [...]}}` com todas as chaves.
        """
        wanted = sorted({str(ticker) for ticker in tickers})
        if not wanted:
            return {}
        lake = [day for day in self.lake_calendar() if day <= session]
        window = lake[-DAYS_WINDOW_TRADES:]
        paths = [
            path
            for year in sorted({day.year for day in window} or {session.year})
            for path in self._partitions(year)
        ]
        by_day: dict[str, dict[date, tuple[int, int]]] = {}
        if paths and window:
            for ticker, day, trades, volume in self._fetch_named(
                "SELECT ticker, refdate, trades, volume FROM ("
                "  SELECT ticker, refdate, trades, volume,"
                "         row_number() OVER (PARTITION BY ticker, refdate"
                "           ORDER BY volume DESC) AS rn"
                "  FROM read_parquet($raw)"
                "  WHERE tpmerc IN ('070', '080')"
                "    AND ticker IN (SELECT unnest($tickers::VARCHAR[]))"
                "    AND refdate IN (SELECT unnest($days::DATE[]))"
                ") WHERE rn = 1",
                {
                    "raw": [str(path) for path in paths],
                    "tickers": wanted,
                    "days": window,
                },
            ):
                by_day.setdefault(str(ticker), {})[day] = (int(trades), int(volume))

        before_1d = lake[-2] if len(lake) >= 2 else None
        before_5d = lake[-6] if len(lake) >= 6 else None
        oi_dates = [day for day in (session, before_1d, before_5d) if day is not None]
        oi = self.open_interest_totals(oi_dates)
        # F18.3: negócios sem truncamento do BDI (tabela nova, sem model_version).
        # Ausência no dia (fora da janela D-21 ou tabela nunca baixada) é `None` + flag.
        trades_full = self.trades_bdi_on(session)

        result: dict[str, dict[str, object]] = {}
        for ticker in wanted:
            days = by_day.get(ticker, {})
            flags: list[str] = []
            today = days.get(session)
            volume_brl: float | None = None
            trades: int | None = None
            full = trades_full.get(ticker)
            if today is None:
                flags.append("no_trade")
            else:
                trades, volume = today
                volume_brl = volume / 100.0
            if full is None:
                flags.append("trades_full_unavailable")
            elif full >= TRADES_TRUNCATED_MIN and trades is not None and trades != full:
                # O COTAHIST perde o dígito dos cem mil (não satura): a flag agora
                # tem prova, não um teto de 5 dígitos que nunca disparava (F18.0).
                flags.append("trades_truncated")
            oi_now = oi.get(session, {}).get(ticker)
            oi_refdate: date | None = None
            change_1d: int | None = None
            change_5d: int | None = None
            if oi_now is None:
                flags.append("oi_unavailable")
                flags.append("oi_change_unavailable")
            else:
                oi_refdate = session
                prev_1d = None if before_1d is None else oi.get(before_1d, {}).get(ticker)
                prev_5d = None if before_5d is None else oi.get(before_5d, {}).get(ticker)
                change_1d = None if prev_1d is None else oi_now - prev_1d
                change_5d = None if prev_5d is None else oi_now - prev_5d
                if change_1d is None or change_5d is None:
                    flags.append("oi_change_unavailable")
            result[ticker] = {
                "volume_brl": volume_brl,
                "trades": trades,
                "trades_full": full,
                "trades_5d": sum(item[0] for item in days.values()),
                "oi_qty": oi_now,
                "oi_refdate": oi_refdate,
                "oi_change_1d_qty": change_1d,
                "oi_change_5d_qty": change_5d,
                "flags": flags,
            }
        return result

    def _ex_div_by_maturity(
        self, paper: str | None, session: date, maturities: Iterable[date]
    ) -> dict[date, dict[str, object]]:
        """`{vencimento: {ex_div_before_expiry, ex_div_amount_brl, flags}}` do papel.

        Provento em dinheiro (`CASH_KINDS`) **declarado** com `sessão < ex_date <=
        vencimento` e `published_on <= sessão` (`_published_on`; sem as duas datas
        a publicação é tratada como a própria data ex, que cai depois da sessão —
        sem look-ahead). Soma o valor **bruto** (JCP bruto — AGENTS). Tabela
        `corporate_actions` inexistente → `None` + `corporate_actions_unavailable`
        (a ausência de evento é `false`, não indisponibilidade). Papel não
        resolvido → `None` sem flag própria (quem chama já levanta
        `underlying_unresolved`).
        """
        wanted = sorted(set(maturities))
        if paper is None:
            unresolved: dict[str, object] = {
                "ex_div_before_expiry": None, "ex_div_amount_brl": None, "flags": []
            }
            return {maturity: dict(unresolved) for maturity in wanted}
        table = Path(self.data_dir) / CORPORATE_ACTIONS_DIR / CORPORATE_ACTIONS_FILE
        if not table.is_file():
            unavailable: dict[str, object] = {
                "ex_div_before_expiry": None,
                "ex_div_amount_brl": None,
                "flags": ["corporate_actions_unavailable"],
            }
            return {maturity: dict(unavailable) for maturity in wanted}
        events = [
            (action.ex_date, float(action.amount_brl))
            for action in read_corporate_actions(self.data_dir)
            if action.ticker == paper
            and action.kind in CASH_KINDS
            and action.ex_date is not None
            and action.amount_brl is not None
            and action.ex_date > session
            and (_published_on(action) or action.ex_date) <= session
        ]
        result: dict[date, dict[str, object]] = {}
        for maturity in wanted:
            amounts = [value for ex_date, value in events if ex_date <= maturity]
            result[maturity] = {
                "ex_div_before_expiry": bool(amounts),
                "ex_div_amount_brl": sum(amounts) if amounts else None,
                "flags": [],
            }
        return result

    def _chain_rows(self, ticker: str, session: date) -> list[ChainRow]:
        """Séries do papel na sessão: `metrics_series` + book/fechamento do raw.

        O vínculo opção→papel é pelo **ISIN** (armadilha 1 do AGENTS): o mesmo
        prefixo de ticker serve PETR3 e PETR4. Só entram séries com linha em
        `metrics_series` na sessão (a métrica é a fonte de IV/gregas/liquidez).
        """
        raw_paths = self._partitions(session.year)
        if not raw_paths:
            raise _missing_lake_failure(self.data_dir)
        metric_paths = self._partitions_for("metrics_series", session.year)
        if not metric_paths:
            return []
        sql = (
            "WITH spot AS ("
            "  SELECT ticker, isin_underlying,"
            "         row_number() OVER (PARTITION BY isin_underlying"
            "           ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END) AS rn"
            "  FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('010', '020')"
            "    AND isin_underlying <> ''"
            "), options AS ("
            "  SELECT DISTINCT ticker, isin_underlying FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('070', '080')"
            "    AND isin_underlying <> ''"
            "), mapped AS ("
            "  SELECT o.ticker FROM options o JOIN spot s"
            "    ON s.isin_underlying = o.isin_underlying AND s.rn = 1"
            "  WHERE s.ticker = $ticker"
            "), bars AS ("
            "  SELECT ticker, best_bid, best_ask, close, quote_factor,"
            "         row_number() OVER (PARTITION BY ticker ORDER BY volume DESC) AS rn"
            "  FROM read_parquet($raw)"
            "  WHERE refdate = $day AND tpmerc IN ('070', '080')"
            ")"
            " SELECT m.ticker, m.maturity, m.side, m.style, m.strike, m.t, m.mid, m.iv,"
            "        m.delta, m.gamma, m.theta_brl, m.vega_brl, m.is_liquid, m.flags,"
            "        m.model_version, b.best_bid, b.best_ask, b.close, b.quote_factor"
            " FROM read_parquet($metrics) m"
            " JOIN mapped p ON p.ticker = m.ticker"
            " LEFT JOIN bars b ON b.ticker = m.ticker AND b.rn = 1"
            " WHERE m.refdate = $day"
            " ORDER BY m.maturity, m.strike, m.side"
        )
        rows = self._fetch_named(
            sql,
            {
                "raw": [str(path) for path in raw_paths],
                "metrics": [str(path) for path in metric_paths],
                "day": session,
                "ticker": ticker,
            },
        )
        result: list[ChainRow] = []
        stored = self._stored_term(ticker, session) if rows else {}
        spot_brl = self._spot_brl(ticker, session) if rows else None
        # Uma curva por sessão (ADR-116): o DF da sensibilidade sai dela, sem
        # reler `rates_di` por linha.
        sens_curve = _dedup_curve(self.rates_curve(session)) if rows else []
        for row in rows:
            factor = int(row[18]) if row[18] else 1
            saved = stored.get(row[1])
            forward_brl = (
                None
                if saved is None or saved.forward_cents is None
                else saved.forward_cents / 100.0
            )
            sens, sens_flags = _iv_sensitivity(
                None if row[8] is None else float(row[8]),
                None if row[11] is None else float(row[11]),
                forward_brl,
                spot_brl,
                has_iv=row[7] is not None,
                t_value=None if row[5] is None else float(row[5]),
                curve=sens_curve,
            )
            # `best_bid/ask == 0` no lake significa "sem oferta" (é o que a regra
            # §6.9 usa). Expor 0,0 sugere "oferta a zero": ausência vira `None`.
            bid = _book_price_brl(row[15], factor)
            ask = _book_price_brl(row[16], factor)
            close = None if row[17] is None else float(row[17]) / factor / 100.0
            spread_brl = None
            spread_pct = None
            if bid is not None and ask is not None and bid > 0 and ask > 0:
                spread_brl = ask - bid
                # ADR-110: o tier compara o spread exato dos centavos crus
                # (20% inclusive); a conta convertida só alimenta `spread_brl`.
                spread_pct = _spread_pct_from_raw(row[15], row[16])
            roundtrip = None
            if (
                spread_brl is not None
                and row[11] is not None
                and float(row[11]) > 0.0001
            ):
                roundtrip = spread_brl / float(row[11])
            flags = [str(flag) for flag in (row[13] or ())] + sens_flags
            if roundtrip is None:
                # §4.9 vale para a linha da cadeia também: `null` sem a flag é o
                # silêncio que o contrato proíbe (re-revisão, achado 6).
                flags.append("roundtrip_unavailable")
            # F18.14: mesma leitura de `metrics_term` que a sensibilidade usa.
            # Nada de paridade reconstruída nem spot/DF como fallback.
            p_value, p_flags = _p_itm_rn_fields(
                iv_pct=None if row[7] is None else float(row[7]),
                side=str(row[2]),
                strike_brl=float(row[4]) / 100.0,
                t=float(row[5]),
                forward_brl=forward_brl,
            )
            result.append(
                ChainRow(
                    ticker=str(row[0]),
                    side=str(row[2]),
                    style=None if row[3] is None else str(row[3]),
                    maturity=row[1],
                    strike_brl=float(row[4]) / 100.0,
                    t=float(row[5]),
                    bid_brl=bid,
                    ask_brl=ask,
                    mid_brl=float(row[6]) / 100.0,
                    close_brl=close,
                    iv_pct=None if row[7] is None else float(row[7]),
                    delta=None if row[8] is None else float(row[8]),
                    gamma=None if row[9] is None else float(row[9]),
                    theta_brl=None if row[10] is None else float(row[10]),
                    vega_brl=None if row[11] is None else float(row[11]),
                    spread_brl=spread_brl,
                    spread_pct=spread_pct,
                    is_liquid=bool(row[12]),
                    flags=flags,
                    iv_fwd_sensitivity_pts=sens,
                    roundtrip_vol_pts=roundtrip,
                    p_itm_rn=p_value,
                    p_itm_rn_flags=p_flags,
                )
            )
        return result

    def _series_book(
        self, ticker: str, session: date
    ) -> tuple[float | None, float | None, float | None]:
        """`(bid, ask, spread_pct)` por ação da série no dia, com book `0` → `None`.

        A mesma leitura do `_roundtrip_vol_pts`; extraída para o tier (ADR-110)
        reusar o book sem uma segunda consulta e sem reimplementar a regra de
        spread do `_chain_rows`.
        """
        paths = self._partitions(session.year)
        if not paths:
            return None, None, None
        rows = self._fetch(
            "SELECT best_bid, best_ask, quote_factor FROM read_parquet(?) "
            "WHERE refdate = ? AND ticker = ? AND tpmerc IN ('070', '080') "
            "ORDER BY volume DESC LIMIT 1",
            paths,
            session,
            ticker,
        )
        if not rows:
            return None, None, None
        bid_raw, ask_raw, factor_raw = rows[0]
        factor = int(factor_raw) if factor_raw else 1
        bid = _book_price_brl(bid_raw, factor)
        ask = _book_price_brl(ask_raw, factor)
        # Mesma conta exata dos centavos crus do tier (20% inclusive).
        spread_pct = _spread_pct_from_raw(bid_raw, ask_raw)
        return bid, ask, spread_pct

    def _roundtrip_vol_pts(
        self, ticker: str, session: date, vega_brl: float | None
    ) -> float | None:
        """`spread / vega` da última linha (F15.13, §4.9); `None` + flag no payload.

        Usa `_series_book` (a mesma regra de book `<= 0` = ausência); nenhum
        número muda com a extração da leitura.
        """
        if vega_brl is None or vega_brl <= 0.0001:
            return None
        bid, ask, _spread_pct = self._series_book(ticker, session)
        if bid is None or ask is None:
            return None
        return (ask - bid) / vega_brl

    def _spot_brl(self, ticker: str, session: date) -> float | None:
        """Fechamento do papel em R$ (mercado `010` antes de `020`), se houver."""
        paths = self._partitions(session.year)
        if not paths:
            return None
        rows = self._fetch(
            "SELECT close FROM read_parquet(?) WHERE refdate = ? AND ticker = ?"
            " AND tpmerc IN ('010', '020')"
            " ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END LIMIT 1",
            paths,
            session,
            ticker,
        )
        return float(rows[0][0]) / 100.0 if rows else None

    def _history_rows(self, ticker: str, session: date, days: int) -> list[HistoryRow]:
        """Últimas `days` linhas de `metrics_underlying` até a sessão (crescente)."""
        paths = self._partitions_for("metrics_underlying", None)
        if not paths or days <= 0:
            return []
        rows = self._fetch(
            "SELECT refdate, iv_atm_30d, rv30, vrp, vrp_z_252, rr25"
            " FROM read_parquet(?) WHERE underlying = ? AND refdate <= ?"
            " ORDER BY refdate",
            paths,
            ticker,
            session,
        )
        return [
            HistoryRow(
                date=row[0],
                iv_atm_30d=None if row[1] is None else float(row[1]),
                rv30=None if row[2] is None else float(row[2]),
                vrp=None if row[3] is None else float(row[3]),
                vrp_z_252=None if row[4] is None else float(row[4]),
                rr25=None if row[5] is None else float(row[5]),
            )
            for row in rows[-int(days) :]
        ]

    def _model_version_for(self) -> int:
        """Maior versão das tabelas derivadas; sem tabela, a constante do código."""
        return self.derived_model_version() or MODEL_VERSION

    def _series_failure(self, ticker: str, maturity: date, paths: Sequence[Path]) -> None:
        """Classifica a ausência da série: ticker, vencimento ou métrica faltando."""
        any_rows = (
            self._fetch(
                "SELECT DISTINCT maturity FROM read_parquet(?) WHERE ticker = ? ORDER BY maturity",
                list(paths),
                ticker,
            )
            if paths
            else []
        )
        if any_rows:
            available = [row[0] for row in any_rows]
            raise SourceFailure(
                SourceError(
                    code="maturity_not_found",
                    message=(
                        f"{ticker} não tem série no vencimento {maturity.isoformat()} "
                        "em metrics_series"
                    ),
                    hint="vencimentos disponíveis: " + _sample_sorted(set(available)),
                )
            )
        raw_paths = self._partitions(None)
        exists = bool(
            raw_paths
            and self._fetch(
                "SELECT 1 FROM read_parquet(?) WHERE ticker = ?"
                " AND tpmerc IN ('070', '080') LIMIT 1",
                raw_paths,
                ticker,
            )
        )
        if exists:
            raise SourceFailure(
                SourceError(
                    code="metrics_missing",
                    message=(
                        f"a série {ticker} existe no lake, mas não tem linha em "
                        "metrics_series para o vencimento pedido"
                    ),
                    hint="rode `b3o metrics --date <sessão>` (sem métrica não há IV/gregas)",
                )
            )
        raise SourceFailure(
            SourceError(
                code="ticker_not_found",
                message=f"{ticker} não existe como série de opção (070/080) no lake",
                hint="confira o ticker (maiúsculas) e o vencimento; para papel use `chain`",
            )
        )

    def _screen_volumes(self, window: Sequence[date]) -> dict[str, int]:
        """`ticker -> volume financeiro somado` na janela (centavos, `010` antes de `020`)."""
        if not window:
            return {}
        paths = [
            path
            for year in range(window[0].year, window[-1].year + 1)
            for path in self._partitions(year)
        ]
        if not paths:
            raise _missing_lake_failure(self.data_dir)
        rows = self._fetch(
            "WITH bars AS ("
            "  SELECT refdate, ticker, volume,"
            "         row_number() OVER (PARTITION BY refdate, isin_underlying"
            "                            ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END)"
            "           AS rn"
            "  FROM read_parquet(?)"
            "  WHERE tpmerc IN ('010', '020') AND refdate BETWEEN ? AND ?"
            "    AND isin_underlying <> ''"
            ") SELECT ticker, sum(volume) FROM bars WHERE rn = 1 GROUP BY 1",
            paths,
            window[0],
            window[-1],
        )
        return {str(ticker): int(total) for ticker, total in rows}

    # ---------------- blocos de leitura da decisão (F17.3–F17.5) ---------------- #

    def _stored_terms_all(
        self, session: date, papers: Iterable[str]
    ) -> dict[str, dict[date, _StoredTerm]]:
        """`_stored_term` para vários papéis numa leitura só (mesma linha, mesma conversão)."""
        wanted = set(papers)
        paths = self._partitions_for("metrics_term", session.year)
        result: dict[str, dict[date, _StoredTerm]] = {}
        if not paths:
            return result
        rows = self._fetch(
            "SELECT underlying, maturity, forward, forward_method, exp_move_1s, flags"
            " FROM read_parquet(?) WHERE refdate = ?",
            paths,
            session,
        )
        for row in rows:
            paper = str(row[0])
            if paper not in wanted:
                continue
            result.setdefault(paper, {})[row[1]] = _StoredTerm(
                forward_cents=_float_or_none(row[2]),
                forward_method=str(row[3]),
                exp_move_1s=_float_or_none(row[4]),
                flags=tuple(str(flag) for flag in (row[5] or ())),
            )
        return result

    def _fronts_by_paper(
        self, bundle: ScreenBundle, papers: Iterable[str]
    ) -> dict[str, dict[str, object]]:
        """`fronts` em lote (F17.3) sobre o termo de `_terms_by_paper`."""
        terms, kinds = self._terms_by_paper(bundle, papers)
        return {paper: _fronts_block(terms[paper], kinds[paper]) for paper in terms}

    def _terms_by_paper(
        self, bundle: ScreenBundle, papers: Iterable[str]
    ) -> tuple[dict[str, list[TermRow]], dict[str, dict[date, str]]]:
        """Termo (`TermRow`) e tipo de vencimento por papel, em lote: uma leitura de
        `metrics_series`/`metrics_term` da sessão.

        Monta `ChainRow` enxutos (só o que `_term_rows` lê, inclusive as flags da série,
        que decidem o smile da ATM) e chama o **mesmo**
        `_term_rows` do `underlying.term`, então o número é o do `TermRow`.
        """
        session = bundle.session
        wanted = set(papers)
        paths = self._partitions_for("metrics_series", session.year)
        by_paper: dict[str, list[ChainRow]] = defaultdict(list)
        if paths:
            fetched = self._fetch(
                "SELECT ticker, maturity, side, strike, t, iv, delta, is_liquid, flags"
                " FROM read_parquet(?) WHERE refdate = ? ORDER BY maturity, strike, side",
                paths,
                session,
            )
            for ticker, maturity, side, strike, t_value, iv, delta, liquid, series_flags in fetched:
                paper = bundle.option_map.get(str(ticker))
                if paper not in wanted:
                    continue
                by_paper[paper].append(
                    ChainRow(
                        ticker=str(ticker),
                        side=str(side),
                        style=None,
                        maturity=maturity,
                        strike_brl=float(strike) / 100.0,
                        t=float(t_value),
                        bid_brl=None,
                        ask_brl=None,
                        mid_brl=None,  # type: ignore[arg-type]
                        close_brl=None,
                        iv_pct=None if iv is None else float(iv),
                        delta=None if delta is None else float(delta),
                        gamma=None,
                        theta_brl=None,
                        vega_brl=None,
                        spread_brl=None,
                        spread_pct=None,
                        is_liquid=bool(liquid),
                        flags=[str(flag) for flag in (series_flags or ())],
                    )
                )
        stored = self._stored_terms_all(session, by_paper)
        curve = _dedup_curve(self.rates_curve(session)) if by_paper else []
        terms: dict[str, list[TermRow]] = {}
        kinds: dict[str, dict[date, str]] = {}
        for paper in wanted:
            rows = by_paper.get(paper, [])
            spot_cents = bundle.spot_close_cents.get(paper)
            terms[paper] = _term_rows(
                rows,
                stored.get(paper, {}),
                spot_brl=None if spot_cents is None else spot_cents / 100.0,
                curve=curve,
                with_implied_div=True,
            )
            kinds[paper] = _maturity_kinds(rows)
        return terms, kinds

    def _skew_pct_by_paper(
        self, session: date, model_version: int, paper: str | None = None
    ) -> dict[str, dict[str, object]]:
        """`skew_pct` (F17.5): percentil inclusivo dos valores não nulos do modelo corrente
        nas 252 sessões do lake que terminam em `session` (≥ 60 valores)."""
        paths = self._partitions_for("metrics_underlying", None)
        if not paths:
            return {}
        window = [day for day in self.lake_calendar() if day <= session][-252:]
        start = window[0] if window else session
        sql = (
            "SELECT underlying, refdate, rr25, bfly25, ts_slope_30_90"
            " FROM read_parquet(?) WHERE refdate >= ? AND refdate <= ? AND model_version = ?"
        )
        params: list[object] = [start, session, model_version]
        if paper is not None:
            sql += " AND underlying = ?"
            params.append(paper)
        sql += " ORDER BY underlying, refdate"
        history: dict[str, dict[str, list[float]]] = {}
        today_ok: dict[str, dict[str, bool]] = {}
        for underlying, refdate, rr25, bfly25, slope in self._fetch(sql, paths, *params):
            name = str(underlying)
            series = history.setdefault(
                name, {"rr25_pct_252": [], "bfly25_pct_252": [], "ts_slope_pct_252": []}
            )
            flags = today_ok.setdefault(name, {})
            for key, value in (
                ("rr25_pct_252", rr25),
                ("bfly25_pct_252", bfly25),
                ("ts_slope_pct_252", slope),
            ):
                number = _float_or_none(value)
                finite = number is not None and math.isfinite(number)
                if finite:
                    series[key].append(number)  # type: ignore[arg-type]
                flags[key] = finite and refdate == session  # a última linha decide
        return {
            name: _skew_pct_block(series, today_ok.get(name, {}))
            for name, series in history.items()
        }

    def _relative_by_paper(
        self, session: date, papers: Sequence[str], model_version: int
    ) -> dict[str, dict[str, object]]:
        """Bloco `relative` (F19.12/F19.13) em lote, por papel da página.

        **Uma** leitura de `metrics_underlying` nas 252 sessões do lake que
        terminam em `session`, filtrada pelo `model_version` da sessão, serve ao
        BOVA11 (pares `(IV papel, IV BOVA11)` por sessão) e ao setor (mediana da
        **sessão**, com todos os papéis de `metrics_underlying` — nunca a página
        do `screen`). BOVA11 é o único benchmark de índice (IBOV11 está em
        pontos). O setor vem do mapa oficial (`sector_map/part-0.parquet`, uma
        leitura de ~40 KB) e só do mapa: papel sem código é `sector_unmapped`,
        nunca setor derivado de nome/ticker (ADR-111). A mediana inclui o
        próprio papel; `n >= 3` publica.

        Mapa ausente/ilegível não derruba a resposta: `iv_rel_sector_pts` sai
        `null` + `sector_snapshot_unavailable` (o BOVA continua calculado).
        """
        window = [day for day in self.lake_calendar() if day <= session][-252:]
        start = window[0] if window else session
        by_paper: dict[str, dict[date, float | None]] = {}
        for item in self.metrics_underlying_rows(start=start, end=session):
            if item.model_version != model_version:
                continue
            by_paper.setdefault(item.underlying, {})[item.refdate] = _float_or_none(
                item.iv_atm_30d
            )
        bova = by_paper.get("BOVA11", {})
        today = {paper: series.get(session) for paper, series in by_paper.items()}
        try:
            map_rows = read_sector_map(self.data_dir)
        except SourceFailure as exc:
            log.warning("relative: mapa setorial ilegível (%s)", exc.code)
            map_rows = []
        sector_by_code = {row.code: row.setor for row in map_rows}
        snapshots = {row.snapshot_on for row in map_rows if row.snapshot_on is not None}
        snapshot_on = next(iter(snapshots)) if len(snapshots) == 1 else None
        if len(snapshots) > 1:
            log.warning(
                "relative: mapa setorial com %d datas de snapshot distintas; "
                "sector_snapshot_on fica nulo",
                len(snapshots),
            )
        medians = sector_medians(sector_by_code, today)
        codes = sector_by_code.keys()
        result: dict[str, dict[str, object]] = {}
        for paper in papers:
            series = by_paper.get(paper, {})
            pairs = [(series.get(day), bova.get(day)) for day in window]
            result[paper] = combine_relative(
                iv_rel_bova(pairs),
                sector_block(
                    today.get(paper),
                    code_of_ticker(paper, codes),
                    sector_by_code,
                    medians,
                    snapshot_on,
                    map_present=bool(map_rows),
                ),
            )
        return result

    def _summary_reading(
        self,
        paper: str,
        session: date,
        summary: ScreenRow,
        rows: Sequence[ChainRow],
        term: Sequence[TermRow],
        model_version: int,
    ) -> dict[str, object]:
        """Blocos `fronts`/`vol_clean`/`skew_pct` do `underlying.summary` (F17.3–F17.5)."""
        points = list(term)
        if not points and rows:
            points = _term_rows(
                rows,
                self._stored_term(paper, session),
                spot_brl=self._spot_brl(paper, session),
                curve=_dedup_curve(self.rates_curve(session)),
                with_implied_div=True,
            )
        bar_dates: list[date] = []
        if summary.rv_shock_date is not None:
            bar_dates = [
                bar.refdate for bar in self.spot_bars(paper, summary.rv_shock_date, session)
            ]
        events = self.strike_events()
        skew = self._skew_pct_by_paper(session, model_version, paper).get(paper)
        return {
            "fronts": _fronts_block(points, _maturity_kinds(rows)),
            "vol_clean": _vol_clean_block(
                summary,
                session=session,
                bar_dates=bar_dates,
                ex_dates=dividend_dates(events).get(paper, frozenset()),
                lake=self.lake_calendar(),
            ),
            "skew_pct": skew if skew is not None else _skew_pct_block({}, {}),
        }

    def screen_readings(
        self,
        bundle: ScreenBundle,
        page: Sequence[ScreenRow],
        include: Sequence[str],
        meta_out: dict[str, object] | None = None,
    ) -> dict[str, dict[str, object]]:
        """Blocos `include=` (F17.3–F17.5, F17.8) das linhas da **página**, em lote (sem `chain` por papel).

        `changes` (F17.8) compara com a sessão anterior do lake (`_changes_by_paper`).
        Devolve `papel -> {bloco: valor}`.
        """
        papers = [row.underlying for row in page]
        out: dict[str, dict[str, object]] = {paper: {} for paper in papers}
        if "fronts" in include:
            fronts = self._fronts_by_paper(bundle, papers)
            for paper in papers:
                out[paper]["fronts"] = fronts[paper]
        if "vol_clean" in include:
            shocked = [row.underlying for row in page if row.rv_shock_date is not None]
            bars = (
                self._shock_bars_by_paper(bundle.session, shocked, bundle.isin_to_ticker)
                if shocked
                else {}
            )
            dividends = dividend_dates(self.strike_events())
            lake = self.lake_calendar()
            for row in page:
                out[row.underlying]["vol_clean"] = _vol_clean_block(
                    row,
                    session=bundle.session,
                    bar_dates=[bar[0] for bar in bars.get(row.underlying, [])],
                    ex_dates=dividends.get(row.underlying, frozenset()),
                    lake=lake,
                )
        if "skew_pct" in include:
            skew = self._skew_pct_by_paper(bundle.session, bundle.model_version)
            for paper in papers:
                out[paper]["skew_pct"] = skew.get(paper) or _skew_pct_block({}, {})
        if "relative" in include:
            relative = self._relative_by_paper(
                bundle.session, papers, bundle.model_version
            )
            for paper in papers:
                out[paper]["relative"] = relative[paper]
        if "changes" in include:
            unmapped: dict[str, object] = {}
            changes = self._changes_by_paper(bundle, papers, unmapped)
            if meta_out is not None:
                meta_out["oi_unmapped"] = unmapped
            for paper in papers:
                out[paper]["changes"] = changes[paper]
        return out

    def _changes_by_paper(
        self,
        bundle: ScreenBundle,
        papers: Sequence[str],
        unmapped_out: dict[str, object] | None = None,
    ) -> dict[str, dict[str, object]]:
        """Bloco `changes` (F17.8) em lote: sessão do bundle contra a **sessão anterior do lake**.

        Uma leitura de `metrics_underlying`, de `metrics_series` e do OI por sessão para a
        página inteira (nada de chamada por linha). O vínculo série→papel é pelo ISIN do
        objeto (`option_map`; no OI, `_oi_option_map`), nunca pelo prefixo do ticker. Diferença
        com um lado nulo vira `null`; OI ausente num dos dois dias vira `null` + `oi_unavailable`.
        `unmapped_out`, se dado, recebe o OI da sessão sem papel (`tickers`, `qty`).
        """
        session = bundle.session
        previous = max((day for day in self.lake_calendar() if day < session), default=None)
        by_paper = {row.underlying: row for row in bundle.rows}
        empty: dict[str, object] = {
            "previous_session": None if previous is None else previous.isoformat(),
            "iv_atm_30d_pts": None,
            "rr25_pts": None,
            "n_liquid_series_delta": None,
            "oi_total_change_qty": None,
            "flags": ["no_previous_session"],
        }
        if previous is None:
            return {paper: dict(empty, flags=list(empty["flags"])) for paper in papers}  # type: ignore[call-overload]
        before_metrics = self._screen_metrics(previous)
        before_map = self._screen_option_map(previous, bundle.isin_to_ticker)
        before_counts = self._screen_series_counts(previous, before_map)
        oi = self.open_interest_totals([session, previous])
        oi_now, oi_before = oi.get(session, {}), oi.get(previous, {})
        # O OI lista séries que não negociaram no dia (24.954 de 38.434 tickers em 01/12), então
        # o vínculo ticker→papel NÃO pode vir do raw do dia: o mesmo mapa de séries vivas na
        # sessão vale para os dois dias (senão o conjunto muda entre elas e a diferença mente).
        oi_map = self._oi_option_map(session, bundle.isin_to_ticker)
        if unmapped_out is not None:
            unmapped = {t: q for t, q in oi_now.items() if t not in oi_map}
            unmapped_out.update(
                {"tickers": len(unmapped), "qty": sum(unmapped.values()), "session": session.isoformat()}
            )

        def paper_oi(totals: Mapping[str, int]) -> dict[str, int]:
            sums: dict[str, int] = {}
            for ticker, quantity in totals.items():
                paper = oi_map.get(ticker)
                if paper is not None:
                    sums[paper] = sums.get(paper, 0) + quantity
            return sums

        sums_now = paper_oi(oi_now)
        sums_before = paper_oi(oi_before)
        out: dict[str, dict[str, object]] = {}
        for paper in papers:
            row = by_paper.get(paper)
            flags: list[str] = []
            before = before_metrics.get(paper)

            def diff(now: float | None, then: float | None) -> float | None:
                if now is None or then is None:
                    return None
                return float(now) - float(then)

            iv = diff(
                None if row is None else row.iv_atm_30d,
                None if before is None else before.iv_atm_30d,
            )
            rr = diff(
                None if row is None else row.rr25, None if before is None else before.rr25
            )
            counts_before = before_counts.get(paper)
            liquid_delta = (
                None
                if row is None or row.status != "ok" or counts_before is None
                else row.n_liquid_series - counts_before[1]
            )
            oi_change: int | None = None
            if paper in sums_now and paper in sums_before:
                oi_change = sums_now[paper] - sums_before[paper]
            else:
                flags.append("oi_unavailable")
            out[paper] = {
                "previous_session": previous.isoformat(),
                "iv_atm_30d_pts": iv,
                "rr25_pts": rr,
                "n_liquid_series_delta": liquid_delta,
                "oi_total_change_qty": oi_change,
                "flags": flags,
            }
        return out

    def _shock_bars_by_paper(
        self,
        session: date,
        papers: Iterable[str],
        isin_to_ticker: Mapping[str, str],
    ) -> dict[str, list[tuple[date, int, int, int, int]]]:
        """Barras `(data, O, H, L, C)` por papel da janela do dia dominante (uma leitura só)."""
        wanted = set(papers)
        lake = [day for day in self.lake_calendar() if day <= session]
        span = lake[-(SHOCK_WINDOW_BARS + SHOCK_LOOKBACK_EXTRA) :]
        paths = [
            path
            for year in range(span[0].year, span[-1].year + 1)
            for path in self._partitions(year)
        ]
        fetched = self._fetch(
            "WITH bars AS ("
            "  SELECT refdate, isin_underlying, open, high, low, close,"
            "         row_number() OVER (PARTITION BY refdate, isin_underlying"
            "                            ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END)"
            "           AS rn"
            "  FROM read_parquet(?)"
            "  WHERE tpmerc IN ('010', '020') AND refdate BETWEEN ? AND ?"
            "    AND isin_underlying <> ''"
            ") SELECT refdate, isin_underlying, open, high, low, close FROM bars"
            "  WHERE rn = 1 ORDER BY isin_underlying, refdate",
            paths,
            span[0],
            span[-1],
        )
        by_paper: dict[str, list[tuple[date, int, int, int, int]]] = defaultdict(list)
        for refdate, isin, open_, high, low, close in fetched:
            paper = isin_to_ticker.get(str(isin))
            if paper in wanted:
                by_paper[paper].append((refdate, int(open_), int(high), int(low), int(close)))
        return by_paper

    def _screen_with_shock(
        self,
        session: date,
        rows: list[ScreenRow],
        isin_to_ticker: Mapping[str, str],
    ) -> list[ScreenRow]:
        """Preenche `rv_shock_*` e a flag `rv_shock_day` nas linhas `ok` (ADR-035).

        Uma leitura só para o universo inteiro: barras `010` (com `020` no dia
        sem lote padrão, como o `spot_bars`) das sessões do lake que cobrem as
        últimas `SHOCK_WINDOW_BARS` barras de cada papel, casadas pelo ISIN.
        Fator de escala e datas ex do B2 entram como na RV do pipeline.
        """
        ok_papers = {row.underlying for row in rows if row.status == "ok"}
        if not ok_papers:
            return rows
        by_paper = self._shock_bars_by_paper(session, ok_papers, isin_to_ticker)
        events = self.strike_events()
        factors_by_paper = scale_factors(events)
        dividends_by_paper = dividend_dates(events)
        result: list[ScreenRow] = []
        for row in rows:
            bars = by_paper.get(row.underlying)
            if row.status != "ok" or not bars:
                result.append(row)
                continue
            adj = event_factor_series(
                [bar[0] for bar in bars], factors_by_paper.get(row.underlying, {})
            )
            ohlc = [
                OhlcBar(refdate=d, open=o, high=h, low=lo, close=c, adj_factor=adj[d])
                for d, o, h, lo, c in bars
            ]
            dominant = dominant_day(
                ohlc,
                SHOCK_WINDOW_BARS,
                ex_div_dates=dividends_by_paper.get(row.underlying, frozenset()),
            )
            if dominant.share is None:
                result.append(row)
                continue
            flags = list(row.flags)
            if dominant.share >= SHOCK_SHARE_MIN and FLAG_RV_SHOCK_DAY not in flags:
                flags = sorted([*flags, FLAG_RV_SHOCK_DAY])
            result.append(
                replace(
                    row,
                    rv_shock_date=dominant.refdate,
                    rv_shock_share_pct=100.0 * dominant.share,
                    flags=flags,
                )
            )
        return result

    def _screen_spots(self, session: date) -> tuple[dict[str, int], dict[str, str]]:
        """`ticker -> close` e `isin -> ticker` do dia (`010` antes de `020`)."""
        paths = self._partitions(session.year)
        if not paths:
            raise _missing_lake_failure(self.data_dir)
        rows = self._fetch(
            "WITH spot AS ("
            "  SELECT ticker, close, isin_underlying,"
            "         row_number() OVER (PARTITION BY isin_underlying"
            "                            ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END)"
            "           AS rn"
            "  FROM read_parquet(?)"
            "  WHERE refdate = ? AND tpmerc IN ('010', '020')"
            "    AND isin_underlying <> ''"
            ") SELECT ticker, close, isin_underlying FROM spot WHERE rn = 1",
            paths,
            session,
        )
        close_by_ticker = {str(ticker): int(close) for ticker, close, _isin in rows}
        ticker_by_isin = {str(isin): str(ticker) for ticker, _close, isin in rows}
        return close_by_ticker, ticker_by_isin

    def _oi_option_map(
        self, session: date, ticker_by_isin: Mapping[str, str]
    ) -> dict[str, str]:
        """`ticker de OI -> papel` das séries **vivas** na sessão, pelo ISIN do ativo-objeto.

        O OI traz série que não negociou no dia, então o raw do dia não basta: usa-se o raw
        do ano da sessão e do anterior (até a sessão), restrito a `maturity >= sessão` (o
        ticker é reciclado entre anos), com o ISIN da linha mais recente do ticker.
        Nunca prefixo de ticker. Ticker sem linha viva fica fora do mapa.
        """
        paths = [
            path for year in (session.year - 1, session.year) for path in self._partitions(year)
        ]
        if not paths:
            raise _missing_lake_failure(self.data_dir)
        rows = self._fetch(
            "SELECT ticker, arg_max(isin_underlying, refdate) FROM read_parquet(?)"
            " WHERE tpmerc IN ('070', '080') AND isin_underlying <> ''"
            "   AND refdate <= ? AND maturity >= ?"
            " GROUP BY ticker",
            paths,
            session,
            session,
        )
        mapping: dict[str, str] = {}
        for ticker, isin in rows:
            paper = ticker_by_isin.get(str(isin))
            if paper is not None:
                mapping[str(ticker)] = paper
        return mapping

    def _screen_option_map(
        self, session: date, ticker_by_isin: Mapping[str, str]
    ) -> dict[str, str]:
        """`ticker da opção -> papel`, resolvido **pelo ISIN** (nunca pelo prefixo)."""
        paths = self._partitions(session.year)
        if not paths:
            raise _missing_lake_failure(self.data_dir)
        rows = self._fetch(
            "SELECT DISTINCT ticker, isin_underlying FROM read_parquet(?)"
            " WHERE refdate = ? AND tpmerc IN ('070', '080')"
            "   AND isin_underlying <> ''",
            paths,
            session,
        )
        mapping: dict[str, str] = {}
        for ticker, isin in rows:
            paper = ticker_by_isin.get(str(isin))
            if paper is not None:
                mapping[str(ticker)] = paper
        return mapping

    def _screen_series_counts(
        self, session: date, option_map: Mapping[str, str]
    ) -> dict[str, tuple[int, int, int]]:
        """`papel -> (séries, séries líquidas, vencimentos)` de `metrics_series`."""
        paths = self._partitions_for("metrics_series", session.year)
        if not paths:
            return {}
        rows = self._fetch(
            "SELECT ticker, maturity, is_liquid FROM read_parquet(?) WHERE refdate = ?",
            paths,
            session,
        )
        counts: dict[str, list[int]] = {}
        expiries: dict[str, set[date]] = defaultdict(set)
        for ticker, maturity, is_liquid in rows:
            paper = option_map.get(str(ticker))
            if paper is None:
                continue
            bucket = counts.setdefault(paper, [0, 0])
            bucket[0] += 1
            if is_liquid:
                bucket[1] += 1
            expiries[paper].add(maturity)
        return {
            paper: (bucket[0], bucket[1], len(expiries[paper])) for paper, bucket in counts.items()
        }

    def _stored_term(self, paper: str, session: date) -> dict[date, _StoredTerm]:
        """Linhas de `metrics_term` do papel na sessão, por vencimento (ADR-055)."""
        paths = self._partitions_for("metrics_term", session.year)
        if not paths:
            return {}
        rows = self._fetch(
            "SELECT maturity, forward, forward_method, exp_move_1s, flags FROM read_parquet(?)"
            " WHERE refdate = ? AND underlying = ?",
            paths,
            session,
            paper,
        )
        return {
            row[0]: _StoredTerm(
                forward_cents=_float_or_none(row[1]),
                forward_method=str(row[2]),
                exp_move_1s=_float_or_none(row[3]),
                flags=tuple(str(flag) for flag in (row[4] or ())),
            )
            for row in rows
        }

    def _screen_metrics(self, session: date) -> dict[str, _ScreenMetrics]:
        """Linhas de `metrics_underlying` da sessão, indexadas por papel."""
        paths = self._partitions_for("metrics_underlying", session.year)
        if not paths:
            return {}
        rows = self._fetch(
            "SELECT underlying, spot, iv_atm_30d, iv_rank_252, iv_pct_252, rv20, rv30,"
            " rv60, vrp, vrp_z_252, rr25, bfly25, ts_slope_30_90, exp_move_1s_30d,"
            " implied_div_yield_30d, days_to_liquidate, forward_30d, rate_source,"
            " flags, model_version FROM read_parquet(?) WHERE refdate = ?",
            paths,
            session,
        )
        metrics: dict[str, _ScreenMetrics] = {}
        for row in rows:
            metrics[str(row[0])] = _ScreenMetrics(
                underlying=str(row[0]),
                spot_cents=_float_or_none(row[1]),
                iv_atm_30d=_float_or_none(row[2]),
                iv_rank_252=_float_or_none(row[3]),
                iv_pct_252=_float_or_none(row[4]),
                rv20=_float_or_none(row[5]),
                rv30=_float_or_none(row[6]),
                rv60=_float_or_none(row[7]),
                vrp=_float_or_none(row[8]),
                vrp_z_252=_float_or_none(row[9]),
                rr25=_float_or_none(row[10]),
                bfly25=_float_or_none(row[11]),
                ts_slope_30_90=_float_or_none(row[12]),
                exp_move_1s_30d=_float_or_none(row[13]),
                implied_div_yield_30d=_float_or_none(row[14]),
                days_to_liquidate=_float_or_none(row[15]),
                forward_cents=_float_or_none(row[16]),
                rate_source=None if row[17] is None else str(row[17]),
                flags=tuple(str(flag) for flag in (row[18] or ())),
                model_version=int(row[19]),
            )
        return metrics

    def _screen_next_earnings(
        self, session: date
    ) -> tuple[dict[str, tuple[date, str]], date | None]:
        """Próximo resultado **≥ sessão** por papel (`actual` ganha empate de data).

        Devolve também a **primeira data** do calendário no lake. Sessão anterior
        a ela não tem "próximo resultado" que o dado sustente: o mapa sai vazio e
        o relatório avisa, em vez de mostrar o primeiro documento da CVM como se
        fosse o resultado seguinte daquele papel (P-N).
        """
        rows = self.earnings_known_at(session)
        coverage_start = min((row.date for row in self.earnings_rows()), default=None)
        if coverage_start is None or session < coverage_start:
            return {}, coverage_start
        next_by_ticker: dict[str, tuple[tuple[date, int], date, str]] = {}
        for row in rows:
            if row.date < session:
                continue
            key = (row.date, 0 if row.kind == "actual" else 1)
            current = next_by_ticker.get(row.ticker)
            if current is None or key < current[0]:
                next_by_ticker[row.ticker] = (key, row.date, row.kind)
        return (
            {ticker: (value[1], value[2]) for ticker, value in next_by_ticker.items()},
            coverage_start,
        )

    # ------------------------------ health ------------------------------ #

    def coverage(self, refdate: date) -> dict[str, object]:
        """Cobertura de métrica de **uma sessão** (Fase 0): numerador e denominador.

        Três itens, cada um lido só na sessão (`refdate = ?`, partição do ano):

        - `underlying` — linhas de `metrics_underlying` e quantas têm
          `iv_atm_30d`, `vrp`, `forward_30d` e `days_to_liquidate`;
        - `series` — linhas de `metrics_series` e quantas têm `is_liquid`;
        - `raw_series` — séries distintas de opção (`tpmerc in ('070','080')`) no
          `raw_cotahist` da sessão: o denominador da grade do dia.

        Tabela ausente **ou sem linha na sessão** vira `{"error": {code, message,
        hint}}` **naquele item**: sessão sem `metrics_underlying` não é "nenhum
        papel com IV" (zero silencioso). `iv_atm_coverage_pct` é
        `100 × iv_atm_30d / underlying.rows` sem arredondar (a serialização
        arredonda) e `iv_atm_coverage_low` compara com
        `IV_ATM_COVERAGE_LOW_PCT`; sem denominador os dois são `None` e o erro
        está no item `underlying`.
        """
        try:
            counts = self._coverage_underlying(refdate)
        except SourceFailure as exc:
            counts = None
            underlying: object = _error_item(exc)
        else:
            underlying = dict(counts)
        try:
            series: object = self._coverage_series(refdate)
        except SourceFailure as exc:
            series = _error_item(exc)
        try:
            raw_series: object = self._coverage_raw_series(refdate)
        except SourceFailure as exc:
            raw_series = _error_item(exc)
        pct: float | None = None
        low: bool | None = None
        if counts is not None:
            pct = 100.0 * counts["iv_atm_30d"] / counts["rows"]
            low = pct < IV_ATM_COVERAGE_LOW_PCT
        return {
            "session": refdate.isoformat(),
            "underlying": underlying,
            "series": series,
            "raw_series": raw_series,
            "iv_atm_coverage_pct": pct,
            "iv_atm_coverage_low": low,
        }

    def _coverage_underlying(self, refdate: date) -> dict[str, int]:
        """Contagens de `metrics_underlying` na sessão; ausência é `SourceFailure`."""
        table = "metrics_underlying"
        paths = self._partitions_for(table, refdate.year)
        if not paths:
            raise _coverage_missing_failure(refdate, table)
        rows = self._fetch(
            "SELECT count(*), count(iv_atm_30d), count(vrp), count(forward_30d), "
            "count(days_to_liquidate) FROM read_parquet(?) WHERE refdate = ?",
            paths,
            refdate,
        )
        total, iv, vrp, forward, dtl = (int(value) for value in rows[0])
        if total == 0:
            raise _coverage_missing_failure(refdate, table)
        return {
            "rows": total,
            "iv_atm_30d": iv,
            "vrp": vrp,
            "forward_30d": forward,
            "days_to_liquidate": dtl,
        }

    def _coverage_series(self, refdate: date) -> dict[str, int]:
        """Linhas de `metrics_series` na sessão e quantas estão líquidas (§6.9)."""
        table = "metrics_series"
        paths = self._partitions_for(table, refdate.year)
        if not paths:
            raise _coverage_missing_failure(refdate, table)
        rows = self._fetch(
            "SELECT count(*), count(*) FILTER (WHERE is_liquid) "
            "FROM read_parquet(?) WHERE refdate = ?",
            paths,
            refdate,
        )
        total, liquid = (int(value) for value in rows[0])
        if total == 0:
            raise _coverage_missing_failure(refdate, table)
        return {"rows": total, "is_liquid": liquid}

    def _coverage_raw_series(self, refdate: date) -> int:
        """Séries distintas de opção (`070`/`080`) no `raw_cotahist` da sessão.

        `0` só é devolvido quando a sessão **tem** linha no COTAHIST e nenhuma é
        de opção (fato); sessão ausente do raw é `no_session`, nunca `0`.
        """
        paths = self._partitions(refdate.year)
        if not paths:
            raise _missing_lake_failure(self.data_dir)
        rows = self._fetch(
            "SELECT count(*), count(DISTINCT ticker) FILTER (WHERE tpmerc IN ('070', '080')) "
            "FROM read_parquet(?) WHERE refdate = ?",
            paths,
            refdate,
        )
        total, series = (int(value) for value in rows[0])
        if total == 0:
            raise SourceFailure(
                SourceError(
                    code="no_session",
                    message=f"sessão {refdate.isoformat()} não existe no lake",
                    hint=(
                        "a data não está no COTAHIST ingerido: use uma sessão do lake "
                        "ou rode `b3o prepare`"
                    ),
                )
            )
        return series

    def health(self) -> Health:
        """`Health` do lake, recalculado só quando um arquivo que o alimenta mudou.

        Montar o `Health` relê o lake inteiro (13 s no container de teste, 4,5–5 s
        na app, medido em 28/11/2026) e o lake só muda quando o `prepare` ou o
        `metrics` gravam. A chave é o `stat` de arquivos de caminho **fixo** — os
        dois sidecars de estado (o `prepare` grava o `prepare_state.json` no fim,
        depois de todas as escritas) e as partições de métrica e de curva dos anos
        conhecidos; listar diretório no bind 9p custa segundos, `stat` de caminho
        conhecido custa milissegundos. `expected_last_session` depende de hoje e é
        refeito a cada chamada. O conteúdo é o mesmo do cálculo direto.

        O bloco `coverage` entra **dentro** deste cálculo (não é uma segunda
        varredura na borda) e lê `metrics_underlying`/`metrics_series` do ano da
        última sessão e o `raw_cotahist` dela — os três estão na chave.
        """
        expected = _expected_last_session(date.today())
        expected_value = expected.isoformat() if expected else None
        with self._health_lock:
            cached = self._health_cache
        key = self._health_key(cached[1].lake_years if cached else None)
        if cached is not None and cached[0] == key:
            return replace(
                cached[1],
                expected_last_session=expected_value,
            )
        # Um cálculo por vez: chamada concorrente (ou o pré-aquecimento do startup)
        # espera o que já está em andamento e reaproveita o resultado.
        with self._health_compute_lock:
            with self._health_lock:
                cached = self._health_cache
            key = self._health_key(cached[1].lake_years if cached else None)
            if cached is not None and cached[0] == key:
                return replace(
                    cached[1],
                    expected_last_session=expected_value,
                    )
            value = self._health_uncached()
            if isinstance(value.lake_years, list):
                # a chave precisa cobrir os anos que este cálculo enxergou
                key = self._health_key(value.lake_years)
            with self._health_lock:
                self._health_cache = (key, value)
        return replace(
            value,
            expected_last_session=expected_value,
        )

    def _health_key(self, years: object) -> tuple[object, ...]:
        """Impressão digital barata dos arquivos que o `Health` lê (só `stat`)."""
        paths = [self.data_dir / PREPARE_STATE_FILE, self.data_dir / "ingest_state.json"]
        if isinstance(years, list):
            for year in years:
                for table in (
                    "metrics_series",
                    "metrics_underlying",
                    "metrics_term",
                    "rates_di",
                    "metrics_stock",
                    "fx",
                    "lending",
                    "open_interest",
                    "trades_bdi",
                ):
                    paths.append(self.data_dir / table / f"year={year}" / "part-0.parquet")
                # `coverage.raw_series` lê o COTAHIST da sessão: sem este `stat`, um
                # prepare que só trouxe o bruto (métrica incremental falhou) deixaria
                # o bloco cacheado com o denominador velho.
                paths.append(
                    self.data_dir / "raw_cotahist" / f"year={year}" / "part-0.parquet"
                )
        paths.append(self.data_dir / "corporate_actions" / "part-0.parquet")
        # F18.4: agenda no lake (refresh do watch) + semente da imagem (fallback).
        paths.append(self.data_dir / "macro_calendar.yaml")
        paths.append(self.data_dir / "macro_refresh_state.json")
        paths.append(Path(__file__).resolve().parent.parent / "data" / "macro_calendar.yaml")
        # F19.13: o mapa setorial e o estado do refresh entram na chave; sem eles o
        # bloco `f15.sector_map` ficaria velho quando o watch gravasse o mapa sem
        # o `prepare_state` mudar (a mesma armadilha do OI tardio/F18.2).
        paths.append(self.data_dir / "sector_map" / "part-0.parquet")
        paths.append(self.data_dir / "sector_refresh_state.json")
        # F19.6: o sidecar da avaliação de filtros entra na chave; sem ele o bloco
        # `filters`/`filters_evaluated_session` ficaria velho depois do watch.
        paths.append(filter_state_path(self.data_dir))
        key: list[object] = [tuple(years) if isinstance(years, list) else None]
        for path in paths:
            try:
                stat = os.stat(path)
            except OSError:
                key.append((str(path), None))
            else:
                key.append((str(path), stat.st_mtime_ns, stat.st_size))
        return tuple(key)

    def _health_uncached(self) -> Health:
        """Monta o `Health`: cada leitura falha no próprio item, nunca no todo."""
        prepare = load_prepare_state(self.data_dir)

        try:
            state: IngestState | None = load_ingest_state(self.data_dir)
        except SourceFailure as exc:
            log.warning("health: ingest_state ilegível: %s", exc.message)
            state = None
            state_error = exc.error
        else:
            state_error = None

        try:
            paths = self._partitions(None)
            counts = self.counts_by_date(None) if paths else {}
        except SourceFailure as exc:
            counts = {}
            lake_error: dict[str, object] = _error_item(exc)
        else:
            lake_error = {} if paths else _missing_lake_item(self.data_dir)

        sessions = sorted(counts)
        last_session = sessions[-1] if sessions else None
        counts_by_date: object
        if lake_error:
            counts_by_date = lake_error
            lake_sessions: object = lake_error
            lake_years: object = lake_error
            last_session_value: str | None = None
        else:
            counts_by_date = {day.isoformat(): count for day, count in list(counts.items())[-5:]}
            lake_sessions = len(sessions)
            lake_years = self._years()
            last_session_value = last_session.isoformat() if last_session else None

        age_sessions = self._age_sessions(state, sessions, state_error)
        expected = _expected_last_session(date.today())
        counts_by_market, discarded = self._markets(prepare)
        skipped_lines = self._skipped(state, state_error)
        rate_source = self._rate_source()
        rates_sessions = self._rates_sessions(sessions)
        oi_dates, oi_unavailable = self._open_interest(last_session)
        oi_pending = self._oi_pending(sessions)
        oi_bdi_status = self._oi_bdi_status(prepare, oi_pending)
        earnings_coverage = self._earnings_coverage(prepare, last_session)
        unexplained_gap = self._unexplained_gap(sessions)
        model_version, ingest_version, mismatch, source, note = self._model_versions(state)

        coverage: object
        if last_session is None:
            coverage = lake_error or _missing_lake_item(self.data_dir)
        else:
            coverage = self.coverage(last_session)

        filters_evaluated, filters_block = self._filter_health(last_session)

        return Health(
            last_session=last_session_value,
            age_sessions=age_sessions,
            expected_last_session=expected.isoformat() if expected else None,
            lake_sessions=lake_sessions,
            lake_years=lake_years,
            counts_by_date=counts_by_date,
            counts_by_market=counts_by_market,
            discarded_by_market=discarded,
            skipped_lines=skipped_lines,
            rate_source=rate_source,
            rates_sessions=rates_sessions,
            oi_available_dates=oi_dates,
            oi_unavailable=oi_unavailable,
            oi_pending_session=oi_pending,
            oi_bdi_status=oi_bdi_status,
            earnings_coverage=earnings_coverage,
            universe=self._universe(prepare),
            coverage=coverage,
            unexplained_gap=unexplained_gap,
            last_error=prepare.last_error,
            rss_peak_mib=prepare.rss_peak_mib,
            model_version=model_version,
            ingest_model_version=ingest_version,
            model_version_mismatch=mismatch,
            model_version_source=source,
            model_version_note=note,
            as_of=(
                state.updated_at.isoformat()
                if state is not None and state.updated_at is not None
                else None
            ),
            f15=self._f15_health(prepare, last_session, sessions),
            filters_evaluated_session=filters_evaluated,
            filters=filters_block,
        )

    def _filter_health(
        self, last_session: date | None
    ) -> tuple[str | None, dict[str, object] | None]:
        """Bloco `filters` do health, **do sidecar** (sem PostgreSQL, F19.6).

        `null`/`filters_not_evaluated` quando o sidecar não existe, é ilegível ou
        é de outra sessão que não a última do lake. O `health` não faz rede/DB.
        """
        state = load_filter_state(self.data_dir)
        if state is None:
            return None, {
                "evaluated_session": None,
                "evaluated_at": None,
                "saved": 0,
                "hits_last_session": 0,
                "skipped": [],
                "flags": ["filters_not_evaluated"],
            }
        session = state.get("session")
        session_text = str(session) if isinstance(session, str) else None
        evaluated = (
            session_text
            if session_text is not None
            and last_session is not None
            and session_text == last_session.isoformat()
            else None
        )
        flags = sorted({str(flag) for flag in (state.get("flags") or ())})
        if evaluated is None:
            flags = sorted({*flags, "filters_not_evaluated"})
        stored = state.get("filters")
        block: dict[str, object] = {
            "evaluated_session": evaluated,
            "evaluated_at": state.get("evaluated_at"),
            "saved": len(stored) if isinstance(stored, list) else 0,
            "hits_last_session": state.get("hits"),
            "skipped": list(state.get("skipped") or ()),
            "flags": flags,
        }
        return evaluated, block

    def _f15_health(
        self, prepare: PrepareState, last_session: date | None, sessions: Sequence[date]
    ) -> dict[str, object]:
        """Bloco `f15` do health (contrato §7): tabelas novas + agenda macro."""
        last, versions = metrics_stock_state(self.data_dir)
        rows_last = 0
        if last is not None:
            rows_last = sum(
                1 for row in read_metrics_stock(self.data_dir) if row["refdate"] == last
            )
        result: dict[str, object] = {
            "stock_metrics": {
                "last_refdate": last.isoformat() if last else None,
                "rows_last": rows_last,
                "stock_version": max(versions) if versions else None,
                "mismatch": bool(versions) and versions != {STOCK_VERSION},
            }
        }
        actions = read_corporate_actions(self.data_dir)
        result["corporate_actions"] = {
            "rows": len(actions),
            "last_seen_at": max((item.last_seen_at for item in actions), default=None),
            "unmapped": sum(1 for item in actions if item.ticker is None),
        }
        lending = read_lending(self.data_dir)
        result["lending"] = {
            "last_refdate": max(
                (row["refdate"] for row in lending if row.get("refdate")),
                default=None,
            )
        }
        fx = read_fx(self.data_dir)
        result["fx"] = {
            "last_refdate": max(
                (row["refdate"] for row in fx if row.get("refdate")),
                default=None,
            )
        }
        # F18.3: negócios do BDI (sem truncamento). `missing_recent` mostra a
        # lacuna dentro da janela D-21 — ausência de tabela/coluna é visível, não zero.
        trades_dates = self.trades_bdi_dates()
        trades_last = max(trades_dates) if trades_dates else None
        known = set(trades_dates)
        result["trades_bdi"] = {
            "last_refdate": trades_last.isoformat() if trades_last else None,
            "rows_last": len(self.trades_bdi_on(trades_last)) if trades_last else 0,
            "sessions_with_data": len(trades_dates),
            "missing_recent": [
                day.isoformat()
                for day in sessions[-LATE_OI_LOOKBACK_SESSIONS:]
                if day not in known
            ],
        }
        macro, note = self._context_macro()
        if note:
            result["macro_calendar"] = {"error": note}
        else:
            valid_until = self._macro_valid_until()
            # §7.1: a referência é a última sessão do lake, nunca o relógio.
            reference = last_session
            upcoming = (
                [item["date"] for item in macro if reference and item["date"] >= reference]
            )
            by_kind: dict[str, dict[str, object]] = {}
            for item in macro:
                kind = str(item["kind"])
                current = by_kind.get(kind, {}).get("covered_until")
                if current is None or item["date"].isoformat() > current:
                    by_kind[kind] = {"covered_until": item["date"].isoformat()}
            block: dict[str, object] = {
                "valid_until": valid_until.isoformat() if valid_until else None,
                "next_event": min(upcoming).isoformat() if upcoming else None,
                "stale": (
                    None
                    if valid_until is None or reference is None
                    else (valid_until - reference).days < 60
                ),
                "by_kind": dict(sorted(by_kind.items())),
            }
            if valid_until is not None and reference is not None and valid_until < reference:
                block["error"] = {
                    "code": "macro_calendar_expired",
                    "message": (
                        f"valid_until {valid_until.isoformat()} é anterior à sessão "
                        f"{reference.isoformat()}: a agenda macro não cobre mais o presente"
                    ),
                    "hint": (
                        "o prepare-watch atualiza a agenda 1×/dia (IPCA/FOMC); rode "
                        "`python scripts/macro_refresh.py --apply` para atualizar "
                        "agora (o arquivo mora em <data_dir>/macro_calendar.yaml)"
                    ),
                }
            result["macro_calendar"] = block
        result["sector_map"] = self._sector_map_health()
        result["f15_failures"] = list(prepare.f15_failures)
        return result

    def _sector_map_health(self) -> dict[str, object]:
        """Bloco `f15.sector_map` (F19.13, ADR-111): retrato, idade e falha do refresh.

        Lê **só** o lake (`sector_map/part-0.parquet` + `sector_refresh_state.json`)
        — o `health` não faz rede. Mapa ausente é `sector_map_missing` (não erro
        de leitura); `stale` é a idade acima de `STALE_DAYS` (periodicidade
        semanal + folga), aviso e não falha. `snapshot_on` é a data do snapshot da
        classificação (a do download quando existe, senão a da coleta) e
        `snapshot_source` diz qual das duas foi usada.
        """
        state = read_sector_state(self.data_dir)
        attempt_on = state.get("attempt_on")
        snapshot_source = state.get("snapshot_source")
        stored_error = state.get("error")
        try:
            rows = read_sector_map(self.data_dir)
        except SourceFailure as exc:
            return {
                "snapshot_on": None,
                "snapshot_source": _str_or_none(snapshot_source),
                "codes": 0,
                "sectors": 0,
                "fetched_on": None,
                "age_days": None,
                "stale": None,
                "attempt_on": _str_or_none(attempt_on),
                "status": "error",
                "error": exc.to_dict(),
            }
        if not rows:
            return {
                "snapshot_on": None,
                "snapshot_source": _str_or_none(snapshot_source),
                "codes": 0,
                "sectors": 0,
                "fetched_on": None,
                "age_days": None,
                "stale": None,
                "attempt_on": _str_or_none(attempt_on),
                "status": "missing",
                "error": {
                    "code": "sector_map_missing",
                    "message": "nenhum mapa papel→setor no lake (sector_map/part-0.parquet)",
                    "hint": (
                        "o prepare-watch baixa a classificação 1×/semana; para agora: "
                        "`python scripts/sector_refresh.py --apply`"
                    ),
                },
            }
        snapshots = {row.snapshot_on for row in rows if row.snapshot_on is not None}
        snapshot_on = next(iter(snapshots)) if len(snapshots) == 1 else None
        fetched = max(row.fetched_on for row in rows)
        age_days = (date.today() - fetched).days
        return {
            "snapshot_on": snapshot_on.isoformat() if snapshot_on else None,
            "snapshot_source": _str_or_none(snapshot_source),
            "codes": len(rows),
            "sectors": len({row.setor for row in rows}),
            "fetched_on": fetched.isoformat(),
            "age_days": age_days,
            "stale": age_days > SECTOR_STALE_DAYS,
            "attempt_on": _str_or_none(attempt_on),
            "status": _str_or_none(state.get("status")) or "ok",
            "error": stored_error if isinstance(stored_error, dict) else None,
        }

    def _macro_valid_until(self) -> date | None:
        path = self._macro_path()
        try:
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        value = payload.get("valid_until")
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            try:
                return date.fromisoformat(value)
            except ValueError:
                return None
        return None

    def _macro_path(self) -> Path:
        """Agenda macro: a do **lake** quando existe; senão a semente da imagem.

        F18.4: a agenda vive em `<data_dir>/macro_calendar.yaml` (volume do lake) e
        o `prepare-watch` a atualiza 1×/dia; a cópia da imagem é só a semente do
        primeiro uso. Ler a semente quando o lake ainda não tem o arquivo mantém o
        `context`/`health` funcionando antes do primeiro refresh.
        """
        lake = self.data_dir / "macro_calendar.yaml"
        if lake.is_file():
            return lake
        return Path(__file__).resolve().parent.parent / "data" / "macro_calendar.yaml"

    def _model_versions(self, state: IngestState | None) -> tuple[int, int, bool, str, str | None]:
        """`(model_version, ingest_model_version, mismatch, source, note)` (F3.0).

        A verdade do cálculo é a **tabela derivada**: o `ingest_state` é o
        retrato do último `prepare` e pode estar defasado (medido em 23/11/2026:
        `ingest_state` em 1 e `metrics_underlying` em 2). Sem tabela derivada, o
        fallback para o `ingest_state` é explícito em `source`/`note` — nunca um
        `2` que ninguém calculou nem um `1` silencioso.
        """
        ingest = state.model_version if state is not None else MODEL_VERSION
        try:
            derived = self.derived_model_version()
        except SourceFailure as exc:
            return (
                ingest,
                ingest,
                False,
                "ingest_state",
                f"não foi possível ler as tabelas de métrica ({exc.code}): "
                f"{exc.message}; usando o ingest_state",
            )
        if derived is None:
            return (
                ingest,
                ingest,
                False,
                "ingest_state",
                "nenhuma tabela de métrica gravada: a versão é a do ingest_state",
            )
        if derived != ingest:
            return (
                derived,
                ingest,
                True,
                "metrics",
                (
                    f"o ingest_state diz model_version {ingest}, mas as métricas estão "
                    f"em {derived} — o health reporta a versão das métricas"
                ),
            )
        return derived, ingest, False, "metrics", None

    # ----------------------------- internos ----------------------------- #

    def _partitions(self, year: int | None) -> list[Path]:
        """Partições do COTAHIST (um ano ou todos), caminho canônico do `store`."""
        if year is not None:
            path = cotahist_partition_path(self.data_dir, year)
            return [path] if path.is_file() else []
        found: list[Path] = []
        root = self.data_dir / "raw_cotahist"
        if not root.is_dir():
            return []
        for directory in sorted(root.glob("year=*")):
            path = directory / "part-0.parquet"
            if path.is_file():
                found.append(path)
        return found

    def _partitions_for(self, table: str, year: int | None) -> list[Path]:
        """Partições `data/<table>/year=*/part-0.parquet` (um ano ou todos)."""
        root = self.data_dir / table
        if year is not None:
            path = root / f"year={int(year):04d}" / "part-0.parquet"
            return [path] if path.is_file() else []
        if not root.is_dir():
            return []
        return [
            directory / "part-0.parquet"
            for directory in sorted(root.glob("year=*"))
            if (directory / "part-0.parquet").is_file()
        ]

    def _legs_partitions(self, year: int) -> list[Path]:
        """Partições de `legs` do ano (identidade de leg por `(ticker, refdate)`)."""
        return self._partitions_for("legs", year)

    def _event_partitions(self) -> list[Path]:
        """Partições de `strike_events` de todos os anos (tabela pequena)."""
        return self._partitions_for("strike_events", None)

    def _first_year(self, end: date) -> int:
        """Primeiro ano do lake até `end` (ou o próprio `end` se o lake for vazio)."""
        years = [year for year in self._years() if year <= end.year]
        return min(years) if years else end.year

    def _years(self) -> list[int]:
        years: list[int] = []
        root = self.data_dir / "raw_cotahist"
        for directory in sorted(root.glob("year=*")) if root.is_dir() else []:
            try:
                years.append(int(directory.name.split("=", 1)[1]))
            except IndexError, ValueError:
                log.warning("health: partição com nome inesperado ignorada: %s", directory)
        return sorted(years)

    def _oi_partitions(self, year: int | None) -> list[Path]:
        """Partições de `open_interest` do ano (ou de todos os anos)."""
        root = self.data_dir / "open_interest"
        if not root.is_dir():
            return []
        if year is not None:
            path = root / f"year={year:04d}" / "part-0.parquet"
            return [path] if path.is_file() else []
        found: list[Path] = []
        for directory in sorted(root.glob("year=*")):
            path = directory / "part-0.parquet"
            if path.is_file():
                found.append(path)
        return found

    def _fetch(self, sql: str, paths: list[Path], *extra: object) -> list[tuple]:
        """Executa uma consulta DuckDB sobre os Parquets; erro vira `storage_error`."""
        params: list[object] = [[str(path) for path in paths], *extra]
        try:
            with duckdb.connect() as connection:
                return connection.execute(sql, params).fetchall()
        except duckdb.Error as exc:
            raise SourceFailure(
                SourceError(
                    code="storage_error",
                    message=f"falha ao consultar o lake: {exc}",
                    hint=(
                        "partição corrompida ou schema antigo: rode `b3o prepare` de novo; "
                        "se persistir, apague a partição do ano"
                    ),
                )
            ) from exc

    def _fetch_named(self, sql: str, params: Mapping[str, object]) -> list[tuple]:
        """Executa SQL com parâmetros **nomeados** (`$nome`) — inclusive listas de caminho.

        `_fetch` (posicional) basta para uma lista de caminhos por consulta. Quando
        a consulta lê **duas tabelas diferentes** (`read_parquet($raw)` ×
        `read_parquet($legs)`), o binding posicional do DuckDB entrega a primeira
        lista às duas (medido 22/11/2026: a CTE de `legs` recebia o Parquet do
        COTAHIST e falhava em `leg_id`); nomear o parâmetro resolve e continua
        sendo SQL parametrizado — nada de caminho por f-string.
        """
        try:
            with duckdb.connect() as connection:
                return connection.execute(sql, dict(params)).fetchall()
        except duckdb.Error as exc:
            raise SourceFailure(
                SourceError(
                    code="storage_error",
                    message=f"falha ao consultar o lake: {exc}",
                    hint=(
                        "partição corrompida ou schema antigo: rode `b3o prepare` de novo; "
                        "se persistir, apague a partição do ano"
                    ),
                )
            ) from exc

    def _age_sessions(
        self,
        state: IngestState | None,
        sessions: list[date],
        state_error: SourceError | None,
        *,
        today: date | None = None,
    ) -> object:
        """Idade em pregões: quantas sessões o lake está **atrás do esperado**.

        O `last_session` do `ingest_state` é, por construção, a maior data do lake
        — comparar o estado com o próprio lake devolve **0 sempre** (defeito
        achado na revisão do F0: o `health` não acusaria fonte parada). O
        esperado é a última sessão **estritamente antes de hoje** no calendário
        da B3 (dia útil menos feriado, ADR-015), porque o arquivo é **D-1**: a
        sessão de hoje só é exigível amanhã.

        `today` existe para a borda injetar a data (o relógio aqui mede
        defasagem, não é a data de referência do dado — P-C continua valendo).
        Sem `today`, usa o relógio local do processo.
        """
        if state_error is not None:
            return _error_item(state_error)
        if not sessions:
            return _missing_lake_item(self.data_dir)
        if state is None or state.last_session is None:
            return len(sessions)
        reference = today or date.today()
        expected = _expected_last_session(reference)
        if state.last_session >= expected:
            return 0
        behind = [day for day in sessions if state.last_session < day <= expected]
        # Sessões esperadas que nem existem no lake também contam: a idade é a
        # distância no calendário da B3, não o que por acaso foi baixado.
        expected_days = trading_sessions(
            state.last_session + timedelta(days=1), expected, known=tuple(sessions)
        )
        return max(len(behind), len(expected_days))

    def _markets(self, prepare: PrepareState) -> tuple[object, object]:
        """Contagens por mercado (D3): tudo do sidecar, separando os descartados."""
        if not prepare.counts_by_market:
            missing = _error_item(
                SourceError(
                    code="prepare_state_missing",
                    message="prepare_state.json sem counts_by_market",
                    hint=_HINT_PREPARE,
                )
            )
            return missing, None
        latest = max(prepare.counts_by_market)
        markets = prepare.counts_by_market[latest]
        discarded = {
            market: count for market, count in markets.items() if market not in KEPT_MARKETS
        }
        return prepare.counts_by_market, discarded

    def _skipped(self, state: IngestState | None, state_error: SourceError | None) -> object:
        """Linhas puladas do `ingest_state` (ADR-007); estado ausente é erro no item."""
        if state_error is not None:
            return _error_item(state_error)
        if state is None or state.updated_at is None:
            return _error_item(
                SourceError(
                    code="state_missing",
                    message=f"ingest_state.json ausente em {self.data_dir}",
                    hint=_HINT_PREPARE,
                )
            )
        return state.skipped_lines.to_dict()

    def _rates_sessions(self, sessions: list[date]) -> object:
        """Quantas sessões do lake têm curva (`rates_di`), de qualquer fonte.

        `0` sem partição de taxas é a verdade contável — a ausência da tabela é
        reportada em `rate_source` como `rates_missing`, não aqui.
        """
        paths = self._partitions_for("rates_di", None)
        if not paths or not sessions:
            return 0
        try:
            rows = self._fetch("SELECT DISTINCT refdate FROM read_parquet(?)", paths)
        except SourceFailure as exc:
            return _error_item(exc)
        with_curve = {row[0] for row in rows}
        return sum(1 for day in sessions if day in with_curve)

    def _unexplained_gap(self, sessions: list[date]) -> object:
        """Overnights > 40% sem evento do B2, com piso de preço e continuidade.

        Três filtros, todos medidos no lake de 2026 (AGENTS): `|r| > 40%`
        (log, `ln(open/prev_close)`) sozinho dá 428 casos em 312 tickers e
        apenas 3 têm evento; fechamento anterior ≥ R$ 1,00 corta 67 casos de
        centavos (`2 ¢ → 3 ¢` = +40,5%); e exigir barra na sessão anterior **do
        calendário do lake** corta lacuna de negociação (papel parado 3 meses não
        é gap de preço). O que sobra é comparado com `strike_events` do papel por
        data exata: **qualquer** `kind` explica o gap (`indeterminate` também é
        evento real — AGENTS; o `kind` diz a classe, não se houve evento).
        """
        if not sessions:
            return None  # lake ausente/ilegível já é erro nos outros campos
        paths = self._partitions(None)
        sql = (
            "WITH cal AS ("
            "  SELECT refdate, row_number() OVER (ORDER BY refdate) AS idx"
            "  FROM (SELECT DISTINCT refdate FROM read_parquet($raw))"
            "), bars AS ("
            "  SELECT s.ticker AS ticker, s.refdate AS refdate, s.open AS open,"
            "         s.close AS close, s.trades AS trades, c.idx AS idx"
            "  FROM read_parquet($raw) s JOIN cal c ON c.refdate = s.refdate"
            "  WHERE s.tpmerc = '010'"
            "), lagged AS ("
            "  SELECT ticker, refdate, idx, open, trades,"
            "         lag(close) OVER w AS prev_close,"
            "         lag(trades) OVER w AS prev_trades,"
            "         lag(idx) OVER w AS prev_idx"
            "  FROM bars WINDOW w AS (PARTITION BY ticker ORDER BY refdate)"
            ")"
            " SELECT ticker, refdate, ln(open / prev_close) AS overnight"
            " FROM lagged"
            " WHERE prev_close >= 100 AND prev_trades > 0 AND prev_idx = idx - 1"
            "   AND open > 0 AND abs(ln(open / prev_close)) > $threshold"
            " ORDER BY refdate, ticker"
        )
        try:
            rows = self._fetch_named(
                sql,
                {
                    "raw": [str(path) for path in paths],
                    "threshold": DEFAULT_GAP_THRESHOLD,
                },
            )
        except SourceFailure as exc:
            return _error_item(exc)
        if not rows:
            return None

        candidate_years = {row[1].year for row in rows}
        event_years = self._event_years()
        missing = sorted(candidate_years - event_years)
        if missing:
            return _error_item(
                SourceError(
                    code="events_missing",
                    message=(
                        f"ano(s) {missing} têm overnight > 40% mas nenhuma partição de "
                        "strike_events: não dá para separar gap explicado de inexplicado"
                    ),
                    hint=(
                        "rode `b3o prepare` para o ano; sem os eventos do B2 o health "
                        "não julga o gap (e não inventa 'explicado')"
                    ),
                )
            )
        try:
            events = self.strike_events()
        except SourceFailure as exc:
            return _error_item(exc)

        event_dates: dict[str, set[date]] = defaultdict(set)
        for event in events:
            event_dates[event.underlying].add(event.date)

        returns_by_ticker: dict[str, list[tuple[date, float]]] = defaultdict(list)
        for ticker, refdate, overnight in rows:
            returns_by_ticker[str(ticker)].append((refdate, float(overnight)))

        flagged: list[tuple[date, str, float]] = []
        for ticker, returns in returns_by_ticker.items():
            values = dict(returns)
            for day in flag_unexplained(
                returns, event_dates.get(ticker, set()), threshold=DEFAULT_GAP_THRESHOLD
            ):
                flagged.append((day, ticker, values[day]))
        if not flagged:
            return None
        flagged.sort()
        return {
            "count": len(flagged),
            "sample": [
                {"ticker": ticker, "date": day.isoformat(), "overnight": round(value, 6)}
                for day, ticker, value in flagged[:20]
            ],
        }

    def _event_years(self) -> set[int]:
        """Anos com partição de `strike_events` gravada (o prepare grava mesmo vazia)."""
        years = {
            year
            for path in self._partitions_for("strike_events", None)
            if (year := _partition_year(path)) is not None
        }
        return years

    def _rate_source(self) -> object:
        """Último dia da curva DI: `{refdate, source, nodes}` (P-M)."""
        paths = sorted((self.data_dir / "rates_di").glob("year=*/part-0.parquet"))
        if not paths:
            return _error_item(
                SourceError(
                    code="rates_missing",
                    message=f"nenhuma curva DI em {self.data_dir / 'rates_di'}",
                    hint=_HINT_PREPARE,
                )
            )
        try:
            rows = self._fetch(
                "SELECT refdate, source, count(*) FROM read_parquet(?) "
                "GROUP BY 1, 2 ORDER BY refdate DESC LIMIT 1",
                paths,
            )
        except SourceFailure as exc:
            return _error_item(exc)
        if not rows:
            return _error_item(
                SourceError(
                    code="rates_missing",
                    message="partição de taxas existe mas está vazia",
                    hint=_HINT_PREPARE,
                )
            )
        refdate, source, nodes = rows[0]
        return {
            "refdate": refdate.isoformat() if isinstance(refdate, date) else str(refdate),
            "source": str(source),
            "nodes": int(nodes),
        }

    def _open_interest(self, last_session: date | None) -> tuple[object, object]:
        """Datas com OI gravado e a flag `oi_unavailable` da última sessão (P-N)."""
        paths = sorted((self.data_dir / "open_interest").glob("year=*/part-0.parquet"))
        if not paths:
            return (
                _error_item(
                    SourceError(
                        code="oi_missing",
                        message=f"nenhuma posição em aberto em {self.data_dir / 'open_interest'}",
                        hint=_HINT_PREPARE,
                    )
                ),
                True,
            )
        try:
            rows = self._fetch("SELECT DISTINCT refdate FROM read_parquet(?) ORDER BY 1", paths)
        except SourceFailure as exc:
            return _error_item(exc), True
        dates = [row[0] for row in rows]
        available = [day.isoformat() for day in dates]
        unavailable = last_session is None or last_session not in set(dates)
        return available, unavailable

    def _oi_pending(self, sessions: Sequence[date]) -> object:
        """Sessão pendente do OI tardio como ISO, `None` ou `{"error": …}` (F18.2)."""
        try:
            pending = self.oi_pending_session(sessions)
        except SourceFailure as exc:
            return _error_item(exc)
        return pending.isoformat() if pending is not None else None

    @staticmethod
    def _oi_bdi_status(prepare: PrepareState, pending: object) -> object:
        """Texto do status do capítulo do BDI para a **sessão pendente** (nunca prova).

        Lido do sidecar (`prepare_state.oi_late`), que é escrito pelo
        `prepare-watch`: o `health` não faz rede. Só vale para a sessão que está
        na fila agora — status de uma sessão já reparada não descreve a próxima.
        Falha da sondagem vira `{"error": …}` no item; nunca sondado, `null`.
        """
        late = prepare.oi_late
        if not isinstance(late, Mapping):
            return None
        if not isinstance(pending, str) or late.get("session") != pending:
            return None
        error = late.get("status_error")
        if isinstance(error, Mapping):
            return {"error": dict(error)}
        status = late.get("status")
        if status is None:
            return None
        return f"{status} (errata)" if late.get("errata") else str(status)

    def _earnings_coverage(self, prepare: PrepareState, last_session: date | None) -> object:
        """Calendário × universo: quantos papéis do universo têm data mapeada (§6.14)."""
        paths = sorted((self.data_dir / "earnings").glob("*.parquet"))
        if not paths:
            return _error_item(
                SourceError(
                    code="earnings_missing",
                    message=f"nenhum calendário em {self.data_dir / 'earnings'}",
                    hint=_HINT_PREPARE,
                )
            )
        if not prepare.universe:
            return _error_item(
                SourceError(
                    code="universe_missing",
                    message="prepare_state.json sem universo de liquidez",
                    hint=_HINT_PREPARE,
                )
            )
        try:
            rows = self._fetch(
                "SELECT DISTINCT ticker FROM read_parquet(?)",
                paths,
            )
        except SourceFailure as exc:
            return _error_item(exc)
        mapped = {str(row[0]) for row in rows}
        universe = set(prepare.universe)
        missing = sorted(universe - mapped)
        result: dict[str, object] = {
            "universe": len(universe),
            "mapped": len(universe & mapped),
            "unmapped_count": len(missing),
            "unmapped_sample": missing[:10],  # amostra: a lista completa está no sidecar
            "rows": self._earnings_rows(paths),
        }
        tradable = [str(item) for item in self._tradable(prepare)]
        if tradable:
            result["tradable"] = {
                "count": len(tradable),
                "mapped": len(set(tradable) & mapped),
            }
        return result

    def _earnings_rows(self, paths: list[Path]) -> object:
        try:
            rows = self._fetch("SELECT count(*) FROM read_parquet(?)", paths)
        except SourceFailure as exc:
            return _error_item(exc)
        return int(rows[0][0]) if rows else 0

    def _universe(self, prepare: PrepareState) -> object:
        if not prepare.universe:
            return _error_item(
                SourceError(
                    code="universe_missing",
                    message="prepare_state.json sem universo de liquidez",
                    hint=_HINT_PREPARE,
                )
            )
        return {
            "session": prepare.universe_session.isoformat() if prepare.universe_session else None,
            "count": len(prepare.universe),
            "tradable_count": len(self._tradable(prepare)),
        }

    @staticmethod
    def _tradable(prepare: PrepareState) -> tuple[str, ...]:
        """Papéis com ao menos 1 dia de grade líquida (subconjunto de `universe`).

        O corte do universo é só de volume (§6.9), então ele inclui ETF, unit e BDR
        sem opção; este subconjunto é o que tem mercado de opções de verdade e é o
        número que interessa ao funil do F2.
        """
        liquidity = prepare.liquidity or {}
        raw = liquidity.get("tradable")
        if not isinstance(raw, list):
            return ()
        return tuple(str(item) for item in raw)


def _expected_last_session(today: date) -> date | None:
    """Última sessão exigível **estritamente antes de hoje** (calendário B3, ADR-015).

    O COTAHIST do ano corrente vem como D-1: a sessão de hoje só é exigível
    amanhã. Devolve `None` se o calendário não tiver sessão no intervalo (não
    deve acontecer; falha explícita em vez de data inventada).
    """
    limit = today - timedelta(days=1)
    if limit.year < 2000:
        return None
    sessions = trading_sessions(date(limit.year - 1, 12, 1), limit)
    return sessions[-1] if sessions else None


def _pick(row: Mapping[str, object] | None, keys: Sequence[str]) -> dict[str, object]:
    """Seção a partir da linha de `metrics_stock`; linha ausente → tudo `None`."""
    if row is None:
        return {key: None for key in keys}
    return {key: row.get(key) for key in keys}


STOCK_BLOCK_FIELDS: tuple[str, ...] = (
    "adjust_source",
    "ret_5d_pct",
    "ret_20d_pct",
    "ret_60d_pct",
    "ret_252d_pct",
    "rsi14",
    "atr14_pct",
    "adx14",
    "beta_252",
    "dist_high_252_pct",
    "dist_low_252_pct",
    "vol_rel_20",
    "rv_cc_30",
)
"""Campos do bloco `stock` do `underlying` (extensão F15, contrato onda-i §4.1).

Todos vêm da **linha gravada** de `metrics_stock` da sessão — nenhum é
recalculado na leitura; as definições e unidades ficam no contrato F15 §3/§4.
"""

STOCK_SCREEN_FIELDS: tuple[str, ...] = ("ret_20d_pct", "rsi14", "dist_high_252_pct")
"""Recorte do mesmo bloco no `screen?include_stock=true` (uma página de 60)."""


def _stock_block(
    row: Mapping[str, object] | None, keys: Sequence[str]
) -> dict[str, object]:
    """Bloco `stock` a partir da linha de `metrics_stock`.

    Linha ausente na sessão → `stock_version: null`, flag
    `stock_metrics_missing` e todo campo `None` (nunca zero silencioso).
    """
    if row is None:
        block: dict[str, object] = {
            "stock_version": None,
            "flags": ["stock_metrics_missing"],
        }
        block.update({key: None for key in keys})
        return block
    version = row.get("stock_version")
    flags = row.get("flags") or ()
    values: dict[str, object] = {
        "stock_version": int(version) if isinstance(version, int) else None,
        "flags": [str(flag) for flag in flags],
    }
    values.update({key: row.get(key) for key in keys})
    return values


def _ahead_items(events: Sequence[object]) -> list[dict[str, object]]:
    """`AheadEvent` → dict estável para o payload (§4.6.2/§4.6.3)."""
    return [
        {
            "date": item.date.isoformat(),
            "date_kind": item.date_kind,
            "kind": item.kind,
            "kind_status": item.kind_status,
            "label": item.label,
            "amount_brl": item.amount_brl,
            "amount_estimated_brl": item.amount_estimated_brl,
            "price_factor": item.price_factor,
            "basis_ex_date": item.basis_ex_date.isoformat()
            if item.basis_ex_date
            else None,
        }
        for item in events
    ]


def _pct_252(values: Sequence[object], current: object) -> float | None:
    """Posição de `current` na própria série (§4.10): inclusivo, mínimo 60.

    A conta é a de `derive/vrp.percentile_inclusive` (F19.12): a mesma chamada
    que o `iv_rel_bova` usa. Para reproduzir a convenção anterior, o último elemento
    da janela é substituído por `current` (o chamador sempre passa `values[-1]`),
    mantendo ``n`` e a inclusão. Nenhum número publicado muda com o redirecionamento.
    """
    if current is None:
        return None
    series = list(values)
    if series:
        series[-1] = current
    else:
        series = [current]
    return percentile_inclusive(series, window=252, min_obs=60)


def _unique(values: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _missing_lake_item(data_dir: Path) -> dict[str, object]:
    """Erro explícito de lake ausente (nunca "0 sessões" como se fosse verdade)."""
    return _error_item(_missing_lake_failure(data_dir))


def _coverage_missing_failure(refdate: date, table: str) -> SourceFailure:
    """Erro explícito de tabela/sessão ausente na cobertura (nunca `0` de IV)."""
    return SourceFailure(
        SourceError(
            code="metrics_missing",
            message=f"sem {table} para a sessão {refdate.isoformat()}",
            hint=(
                "o `b3o metrics` (ou o prepare) não gravou esta sessão: rode "
                f"`b3o metrics --date {refdate.isoformat()}` e consulte de novo"
            ),
        )
    )


def _missing_lake_failure(data_dir: Path) -> SourceFailure:
    """Mesmo erro de lake ausente, como `SourceFailure` (para `raise`, não para o health)."""
    return SourceFailure(
        SourceError(
            code="lake_missing",
            message=f"nenhuma partição do COTAHIST em {Path(data_dir) / 'raw_cotahist'}",
            hint=_HINT_DATA_DIR,
        )
    )


_GRID_REASONS: tuple[str, ...] = ("no_rates", "no_forward", "sparse_chain", "no_expiry")
"""Motivos de grade do contrato §1, na ordem de precedência.

Só excluem quando a linha de `metrics_underlying` **não diz nada**: nenhum de
`iv_atm_30d`/`rv20`/`rv30`/`rv60`/`vrp` preenchido (`_screen_empty_metric_reason`).
Flag de grade num papel que tem número **não** exclui: `no_forward`/`sparse_chain`
aparecem em 97/65 dos 172 papéis de 19/11/2026 e o contrato mediu **163 `ok`**
nesse dia — excluir por flag reduziria o painel a ~10 papéis e contradiria a
contagem medida. A flag explica a célula `—`, não tira o papel do recorte.
"""


def _screen_empty_metric_reason(metric: _ScreenMetrics) -> str | None:
    """Motivo quando a linha existe mas nenhum número de IV/RV/VRP é legível.

    O contrato §1 manda cair em `no_metrics` nesse caso (há linha no parquet, mas
    nada que o painel possa mostrar); se houver flag de grade, ela é o motivo mais
    informativo e tem precedência.
    """
    readable = (metric.iv_atm_30d, metric.rv20, metric.rv30, metric.rv60, metric.vrp)
    if any(value is not None for value in readable):
        return None
    for reason in _GRID_REASONS:
        if reason in metric.flags:
            return reason
    return "no_metrics"


def _screen_base_row(
    underlying: str,
    *,
    session: date,
    model_version: int,
    spot_brl: float | None,
    earnings: tuple[date | None, str | None],
) -> ScreenRow:
    """Linha `excluded` sem motivo: cada ramo do `screen` só troca o que sabe.

    `spot_brl` existe para papel que negociou no dia mesmo sem métrica (a linha à
    vista é lida no mesmo recorte do universo); `earnings` não é métrica e vale
    para o papel inteiro.
    """
    return ScreenRow(
        underlying=underlying,
        status="excluded",
        exclusion=None,
        as_of_session=session,
        model_version=model_version,
        spot_brl=spot_brl,
        iv_atm_30d=None,
        iv_rank_252=None,
        iv_pct_252=None,
        rv20=None,
        rv30=None,
        rv60=None,
        vrp=None,
        vrp_z_252=None,
        rr25=None,
        bfly25=None,
        ts_slope_30_90=None,
        exp_move_1s_30d=None,
        implied_div_yield_30d=None,
        forward_30d=None,
        days_to_liquidate=None,
        rate_source=None,
        n_series=0,
        n_liquid_series=0,
        n_expiries=0,
        earnings_next_date=earnings[0],
        earnings_next_kind=earnings[1],
        earnings_before_expiry=False,
        flags=[],
    )


def _error_item(exc: BaseException) -> dict[str, object]:
    """`{error: {code, message, hint}}` no formato do projeto, sem traceback."""
    if isinstance(exc, SourceFailure):
        error = exc.error
    elif isinstance(exc, SourceError):
        error = exc
    else:  # pragma: no cover - rede de segurança: nada de traceback vazando
        error = SourceError(
            code="internal_error",
            message=f"{type(exc).__name__}: {exc}",
            hint="erro inesperado no health; confira o log do container",
        )
    return {"error": error.to_dict()}


def _iso_date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _mapping_or_none(value: object) -> dict[str, object] | None:
    if not isinstance(value, Mapping):
        return None
    return {str(key): item for key, item in value.items()}


def _error_mapping(value: object) -> dict[str, str] | None:
    """`{code, message, hint}` e, quando houver, `stage` (entradas de `failures`).

    Sem o `stage` o ler-alterar-gravar do sidecar perdia de qual fonte era cada
    falha: `_shortcut_check` via `previous_failures:None` (o caminho parcial nunca
    valia) e a troca da entrada de uma fonte em `f15_failures` não achava a antiga.
    """
    if not isinstance(value, Mapping):
        return None
    code = value.get("code")
    message = value.get("message")
    hint = value.get("hint")
    if not all(isinstance(part, str) for part in (code, message, hint)):
        return None
    mapping = {"code": str(code), "message": str(message), "hint": str(hint)}
    stage = value.get("stage")
    if isinstance(stage, str):
        return {"stage": stage, **mapping}
    return mapping


def _as_list(value: object) -> Iterable[object]:
    return value if isinstance(value, list) else ()


def _partition_year(path: Path) -> int | None:
    """Ano do diretório `year=YYYY` de uma partição (`None` se o nome não casar)."""
    try:
        return int(Path(path).parent.name.split("=", 1)[1])
    except IndexError, ValueError:
        return None


def _book_price_brl(raw: object, factor: int) -> float | None:
    """Preço por ação (R$) de bid/ask crus em centavos; `None`/`<= 0` (sem oferta) → `None`."""
    if raw is None or int(raw) <= 0:  # type: ignore[call-overload]
        return None
    return float(raw) / factor / 100.0  # type: ignore[arg-type]


def _float_or_none(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _str_or_none(value: object) -> str | None:
    """String não vazia ou `None` (estado JSON pode trazer `null`/número)."""
    if isinstance(value, str) and value:
        return value
    return None


def _spread_pct_from_raw(bid_raw: object, ask_raw: object) -> float | None:
    """Spread em % do mid calculado dos **inteiros crus** do COTAHIST.

    O `quote_factor` cancela na razão; usando os centavos convertidos antes da
    divisão, um book `9/11` dava `20.000000000000004` e caía como C, enquanto a
    regra ADR-110 é `<= 20` **inclusive** (o mesmo número da medição F19.11:
    `ALOSL320` em 02/12 é B). O campo público `spread_pct` continua vindo do
    mesmo book; só a entrada do tier usa a conta exata.
    """
    if bid_raw is None or ask_raw is None:
        return None
    return spread_pct_cents(float(bid_raw), float(ask_raw))


def _tier_from_reading(
    *,
    is_liquid: bool,
    trades_5d: int | None,
    has_both_books: bool,
    spread_pct: float | None,
) -> tuple[str | None, list[str]]:
    """Chama a ÚNICA regra de tier (ADR-110) e aplica a convenção de ausência.

    O módulo `derive/liquidity.py` devolve ``"A"|"B"|"C"`` com flags. Quando
    ``tier_unavailable`` aparece, o campo publicado é ``null`` (nunca um C
    inventado com dado faltando) e a flag vai junto. `is_liquid` é o campo
    gravado, passado sem alteração.
    """
    level, flags = liquidity_tier(
        is_liquid=is_liquid,
        trades_5d=trades_5d,
        has_both_books=has_both_books,
        spread_pct=spread_pct,
    )
    if "tier_unavailable" in flags:
        return None, list(flags)
    return level, list(flags)


# --------------------------------------------------------------------------- #
# Helpers das leituras do F3 (puros, sem I/O)
# --------------------------------------------------------------------------- #

TENOR_30D = 30.0 / 252.0
"""Alvo do `smile`/ATM quando o chamador não escolhe vencimento (spec §6.4)."""


def _clean_ticker(ticker: str) -> str:
    """Ticker normalizado (maiúsculas, sem espaço); vazio é `bad_request`."""
    code = str(ticker).strip().upper()
    if not code:
        raise SourceFailure(
            SourceError(
                code="bad_request",
                message="ticker vazio",
                hint="informe o ticker do papel (ex.: PETR4) ou da série (ex.: PETRL5)",
            )
        )
    return code


def _sample_sorted(values: Iterable[date | str]) -> str:
    """Amostra legível de datas/tickers para a dica de erro (não despeja tudo)."""
    ordered = sorted(values)
    sample = ordered[:8]
    text = ", ".join(item.isoformat() if isinstance(item, date) else str(item) for item in sample)
    remaining = len(ordered) - len(sample)
    return text + (f" (+{remaining})" if remaining else "") if ordered else "nenhum"


def _strike_cents(row: ChainRow) -> int:
    """Strike em centavos inteiros (a chave que reconcilia call e put)."""
    return int(round(row.strike_brl * 100))


def _group_by_strike(rows: Sequence[ChainRow]) -> dict[int, dict[str, ChainRow]]:
    """`strike (¢) -> {lado: linha}` — call e put do mesmo strike no mesmo grupo."""
    grouped: dict[int, dict[str, ChainRow]] = defaultdict(dict)
    for row in rows:
        grouped[_strike_cents(row)][row.side] = row
    return grouped


def _maturity_t(rows: Sequence[ChainRow], maturity: date) -> float:
    """`t` do vencimento (todas as séries do dia carregam o mesmo `t`)."""
    return max((row.t for row in rows if row.maturity == maturity), default=0.0)


def _nearest_expiry(rows: Sequence[ChainRow]) -> date | None:
    """Vencimento com IV de `t` mais próximo de 30/252 (None se não houver IV)."""
    maturities = {row.maturity for row in rows if row.iv_pct is not None}
    if not maturities:
        return None
    return min(maturities, key=lambda maturity: abs(_maturity_t(rows, maturity) - TENOR_30D))


def _atm_row(rows: Sequence[ChainRow], reference: float | None) -> ChainRow | None:
    """Série de referência: `|Δ|` mais próximo de 0,5 (desempate: strike perto do forward/spot).

    Só **identifica** uma série (`atm_ticker`/`atm_side`/`atm_strike_brl`); a IV ATM do
    vencimento é a de `derive/atm.py` (ADR-114) e não sai desta linha.
    """
    candidates = [row for row in rows if row.iv_pct is not None and row.delta is not None]
    if not candidates:
        return None
    anchor = reference if reference is not None and reference > 0 else None

    def key(row: ChainRow) -> tuple[float, float]:
        distance = abs(abs(row.delta or 0.0) - 0.5)  # type: ignore[arg-type]
        tie = abs(row.strike_brl - anchor) if anchor is not None else 0.0
        return (distance, tie)

    return min(candidates, key=key)


def _iv_site_fields(
    *,
    price_brl: float,
    strike_brl: float,
    t_value: float,
    side: str,
    spot_brl: float | None,
    curve: Sequence[tuple[int, float]],
) -> tuple[float | None, list[str]]:
    """`(iv_site_pct, flags)` (F11.3, ADR-063): mesmo fechamento, `F = S/DF` sem dividendo.

    `du = round(t × 252)` e `ln DF` na convenção do pipeline. Vencida (`t <= 0`) →
    `None` sem flag nova (a linha já tem `iv_expired`). Sem spot → `no_spot`; sem
    curva ou `du` além do último nó → `no_rates`; nunca zero.
    """
    du = round(t_value * SESSIONS_PER_YEAR)
    if t_value <= 0.0 or du <= 0:
        return None, []
    if spot_brl is None or spot_brl <= 0.0:
        return None, ["no_spot"]
    log_df = log_df_interp_or_none(du, curve) if curve else None
    if log_df is None:
        return None, ["no_rates"]
    sigma, flag = iv_site(price_brl, spot_brl, strike_brl, t_value, log_df, is_call=side == "C")
    if sigma is None:
        return None, [flag] if flag else []
    return sigma * 100.0, []


def _with_iv_site(
    row: ChainRow, spot_brl: float | None, curve: Sequence[tuple[int, float]]
) -> ChainRow:
    """Cópia da linha com `iv_site_pct` e as flags da IV de referência (F11.3)."""
    pct, flags = _iv_site_fields(
        price_brl=row.mid_brl,
        strike_brl=row.strike_brl,
        t_value=row.t,
        side=row.side,
        spot_brl=spot_brl,
        curve=curve,
    )
    return replace(row, iv_site_pct=pct, flags=[*row.flags, *flags])


def _p_itm_rn_fields(
    *,
    iv_pct: float | None,
    side: str,
    strike_brl: float,
    t: float,
    forward_brl: float | None,
) -> tuple[float | None, list[str]]:
    """`(p, flags)` da série (F18.14): `F` é o **gravado** no termo do vencimento.

    `no_iv` cobre IV ausente/inválida e vencimento no fechamento (`t <= 0`);
    `no_forward` cobre a falta de forward gravado. Um forward de paridade
    rejeitado pelo pipeline continua rejeitado — nunca spot/DF de fallback.
    """
    flags: list[str] = []
    if (
        iv_pct is None
        or not math.isfinite(float(iv_pct))
        or float(iv_pct) <= 0.0
        or not math.isfinite(t)
        or t <= 0.0
    ):
        flags.append("no_iv")
    if forward_brl is None or not math.isfinite(float(forward_brl)) or float(forward_brl) <= 0.0:
        flags.append("no_forward")
    if flags:
        return None, sorted(set(flags))
    try:
        value = p_itm_rn(
            float(forward_brl),
            strike_brl,
            t,
            float(iv_pct) / 100.0,
            is_call=side == "C",
        )
    except ValueError:
        # Domínio da lognormal: entrada gravada inutilizável. Nunca zero mudo.
        return None, ["no_iv"]
    return value, []


_SENSITIVITY_FLAGS = frozenset(
    {"iv_forward_sensitive", "sensitivity_spot_fallback", "sensitivity_unavailable"}
)


def _iv_sensitivity(
    delta: float | None,
    vega_brl: float | None,
    forward_brl: float | None,
    spot_brl: float | None,
    *,
    has_iv: bool,
    t_value: float | None,
    curve: Sequence[tuple[int, float]] | None,
) -> tuple[float | None, list[str]]:
    """`(s, flags)` da sensibilidade da IV ao forward (F11.1, ADR-061, ADR-116).

    Forward de `metrics_term`; sem ele, o spot do papel na sessão, com a flag
    `sensitivity_spot_fallback` (o forward real difere do spot só pelo carry).
    `s = DF·|Δ|·1%·F/vega`; `DF` do vencimento da série (`du = round(t × 252)`,
    `_structure_df`: `du <= 0` é `DF = 1`). Sem curva, sem `t`, sem delta/vega
    válidos ou sem nenhum dos dois preços → `None` + `sensitivity_unavailable`.
    Série sem IV não leva flag: ela já é `null` na IV.
    """
    flags: list[str] = []
    anchor = forward_brl if forward_brl is not None and forward_brl > 0 else None
    if anchor is None and spot_brl is not None and spot_brl > 0:
        anchor = spot_brl
        flags.append("sensitivity_spot_fallback")
    df = None
    if t_value is not None and math.isfinite(t_value) and curve:
        df = _structure_df(t_value, curve)
    pts = iv_forward_sensitivity_pts(delta, vega_brl, anchor, df)
    if pts is None:
        return None, (["sensitivity_unavailable"] if has_iv else [])
    if pts > SENSITIVITY_THRESHOLD_PTS:
        flags.append("iv_forward_sensitive")
    return pts, flags


@dataclass(frozen=True, slots=True)
class _StoredTerm:
    """Linha de `metrics_term`: o forward/straddle que o pipeline usou (ADR-055)."""

    forward_cents: float | None
    forward_method: str
    exp_move_1s: float | None
    flags: tuple[str, ...] = ()


_RATE_SOURCE_PRIORITY = RATE_SOURCE_PRIORITY


def _dedup_curve(nodes: Sequence[RateNode]) -> list[tuple[int, float]]:
    """Nós `(du, % a.a.)` um por `du`, na precedência de fonte do pipeline."""
    chosen: dict[int, tuple[int, str, float]] = {}
    for node in nodes:
        key = (_RATE_SOURCE_PRIORITY.get(node.source, len(_RATE_SOURCE_PRIORITY)), node.source)
        current = chosen.get(node.du)
        if current is None or key < (current[0], current[1]):
            chosen[node.du] = (key[0], key[1], node.rate_annual)
    return [(du, value[2]) for du, value in sorted(chosen.items())]


def _implied_div(
    t_value: float,
    forward_brl: float | None,
    spot_brl: float | None,
    curve: Sequence[tuple[int, float]] | None,
) -> tuple[float | None, float | None, list[str]]:
    """`(R$/ação em VP, % a.a., flags próprias)` do dividendo implícito (F11.2, ADR-062).

    `DF` pela convenção do pipeline (`du = round(t × 252)`, `log_df_interp_or_none`),
    `pv = S − F·DF` e `yield = −100·ln(DF·F/S)/T`, igual a
    `implied_div_yield_pct` do `implied_div_yield_30d`. Qualquer insumo ausente →
    `None` + flag (`expired`, `no_forward`, `no_spot`, `no_rates`); nunca zero.
    """
    du = round(t_value * SESSIONS_PER_YEAR)
    if t_value <= 0.0 or du <= 0:
        return None, None, ["expired"]
    if forward_brl is None or forward_brl <= 0.0:
        return None, None, ["no_forward"]
    if spot_brl is None or spot_brl <= 0.0:
        return None, None, ["no_spot"]
    log_df = log_df_interp_or_none(du, curve) if curve else None
    if log_df is None:
        return None, None, ["no_rates"]
    pv = implied_div_pv(spot_brl, forward_brl, math.exp(log_df))
    if pv is None:
        return None, None, ["no_forward"]
    yield_pct = -100.0 * (log_df + math.log(forward_brl / spot_brl)) / t_value
    return pv, yield_pct, []


_WEEKLY_TICKER = re.compile(r"\dW\d+$")
r"""Marcador de semanal: `W\d+` **depois de dígito** (armadilha 6: `BOVAW170` é put de novembro)."""

_VOL_WINDOWS: tuple[int, ...] = (20, 30, 60)
"""Janelas de RV do pipeline (`RV_WINDOWS`), em barras."""


def _maturity_kinds(rows: Sequence[ChainRow]) -> dict[date, str]:
    r"""`vencimento -> weekly|monthly` por maioria de tickers com `\dW\d+$` (F17.3)."""
    total: Counter[date] = Counter()
    weekly: Counter[date] = Counter()
    for row in rows:
        total[row.maturity] += 1
        if _WEEKLY_TICKER.search(row.ticker):
            weekly[row.maturity] += 1
    return {
        maturity: "weekly" if 2 * weekly[maturity] > count else "monthly"
        for maturity, count in total.items()
    }


def _front_entry(row: TermRow) -> dict[str, object]:
    return {
        "maturity": row.maturity.isoformat(),
        "du": round(row.t * SESSIONS_PER_YEAR),
        "iv_atm_pct": row.iv_atm,
        "atm_ticker": row.atm_ticker,
        "exp_move_1s": row.exp_move_1s,
        "n_liquid_strikes": row.n_liquid_strikes,
        "flags": list(row.flags),
    }


def _fronts_block(term: Sequence[TermRow], kinds: Mapping[date, str]) -> dict[str, object]:
    """Primeiro vencimento real de cada tipo com IV; os anteriores sem IV vão em `skipped` (F17.3).

    Valores copiados do `TermRow` (nada recalculado). Vencimento com `t <= 0` é
    `iv_expired`; sem IV, a primeira flag do `TermRow` ou `no_iv`.
    """
    fronts: dict[str, dict[str, object] | None] = {"weekly": None, "monthly": None}
    skipped: list[dict[str, object]] = []
    for row in sorted(term, key=lambda item: item.maturity):
        kind = kinds.get(row.maturity, "monthly")
        if fronts[kind] is not None:
            continue
        if row.t <= 0:
            reason = "iv_expired"
        elif row.iv_atm is None:
            reason = row.flags[0] if row.flags else "no_iv"
        else:
            fronts[kind] = _front_entry(row)
            continue
        skipped.append({"maturity": row.maturity.isoformat(), "kind": kind, "reason": reason})
    return {"weekly": fronts["weekly"], "monthly": fronts["monthly"], "skipped": skipped}


def _vol_clean_block(
    row: ScreenRow,
    *,
    session: date,
    bar_dates: Sequence[date],
    ex_dates: Collection[date],
    lake: Sequence[date],
) -> dict[str, object]:
    """`vol_clean` (F17.4): quando o dia dominante deixa as janelas de RV (descritivo, ADR-034).

    O Yang-Zhang de janela `W` usa `W − 1` observações (cada barra precisa do
    fechamento da anterior) e **puxa uma barra para trás por data ex** dentro da
    janela. A observação do dia `p` sai quando a contagem de barras não-ex de `p`
    até a sessão chega a `W` — isto é, na sessão `p + (W − 1)` (uma **antes** do
    `p + W` escrito no contrato §4; o contrato conta `W` retornos, o código `W − 1`).
    Barras são as do **papel** (`bar_dates`); sessões futuras vêm do calendário
    estendido (dia útil − feriado) e supõem que o papel negocia em todas.
    """
    shock = row.rv_shock_date
    flags: list[str] = []
    exits: dict[str, str | None] = {f"rv{window}": None for window in _VOL_WINDOWS}
    if shock is None:
        flags.append("shock_unavailable")
    else:
        own = {day for day in bar_dates if shock <= day <= session}
        own.add(shock)
        counted = sum(1 for day in own if day not in ex_dates)
        if any(shock < day <= session and day not in own for day in lake):
            flags.append("rv_window_gaps")
        future = trading_sessions(
            session + timedelta(days=1),
            session + timedelta(days=200),
            known=[day for day in lake if day > session],
        )
        last_lake = lake[-1] if lake else session
        for window in _VOL_WINDOWS:
            remaining = window - counted
            if remaining <= 0:
                if "shock_outside_window" not in flags:
                    flags.append("shock_outside_window")
                continue
            exit_day = future[remaining - 1]
            exits[f"rv{window}"] = exit_day.isoformat()
            if exit_day > last_lake and "calendar_extended" not in flags:
                flags.append("calendar_extended")
    return {
        "vrp_rv20_pts": (
            None
            if row.iv_atm_30d is None or row.rv20 is None
            else row.iv_atm_30d - row.rv20
        ),
        "shock_date": None if shock is None else shock.isoformat(),
        "exits_on": exits,
        "flags": sorted(flags),
    }


_BRIEF_EVENT_DROP: frozenset[str] = frozenset(
    {"past", "t1", "t2", "status", "maturity_1", "maturity_2", "maturity_3", "iv1_pct", "iv2_pct"}
)


def _previous_year_ref(ref: date) -> date:
    return date(ref.year - 1, ref.month, ref.day)


def _brief_fronts(block: object) -> object:
    """`fronts` do brief sem a lista `skipped` (o `screen` a traz)."""
    if not isinstance(block, dict):
        return block
    return {key: value for key, value in block.items() if key != "skipped"}


EVENT_MOVE_KINDS: frozenset[str] = frozenset({"earnings", "copom", "fomc", "ipca"})


def _effect_session(
    day: date, kind: str, lake: Sequence[date], known: Sequence[date]
) -> date:
    """Sessão em que o evento aparece no preço (F17.6 §6.1).

    `ipca`/`fomc`: a própria data (primeira sessão ≥ data); `copom`/`earnings`: a
    sessão seguinte (decisão/balanço depois do fechamento — a hora de `earnings` é
    suposta, flag `timing_assumed`). O calendário é o do lake e, à frente dele,
    "dia útil menos feriado".
    """
    known_all = sorted({*lake, *known})
    sessions = trading_sessions(day, day + timedelta(days=12), known=known_all)
    after = [value for value in sessions if value > day] if kind in {"copom", "earnings"} else [
        value for value in sessions if value >= day
    ]
    return after[0] if after else day


def _event_effects(
    events: Sequence[Mapping[str, object]], lake: Sequence[date], known: Sequence[date]
) -> tuple[list[date], list[tuple[date, str, date]]]:
    """`(effects_all, others)` do `event_moves`: sessões de efeito e `(data, tipo, efeito)`.

    Única fonte para `event_moves` e `vol.earnings_implied` (ADR-113): as duas contas
    recebem exatamente a mesma lista.
    """
    others = [
        (
            date.fromisoformat(str(entry["date"])),
            str(entry["kind"]),
            _effect_session(
                date.fromisoformat(str(entry["date"])), str(entry["kind"]), lake, known
            ),
        )
        for entry in events
    ]
    return sorted(effect for _day, _kind, effect in others), others


def _event_move_block(
    term: Sequence[TermRow],
    session: date,
    event_day: date,
    kind: str,
    effect: date,
    effects_all: Sequence[date] = (),
    others: Sequence[tuple[date, str, date]] = (),
) -> dict[str, object]:
    """Bloco do `event_moves` (F17.6): delega ao helper único `derive/event_move.py`.

    O mesmo helper alimenta `vol.earnings_implied` (ADR-113); a IV de cada vencimento é
    `TermRow.iv_atm`, a ATM de `derive/atm.py` (ADR-114). `session` fica na assinatura
    por compatibilidade (a conta não usa).
    """
    del session
    return event_move_block(term, event_day, kind, effect, effects_all, others)


def _skew_pct_block(
    series: Mapping[str, Sequence[float]], today_ok: Mapping[str, bool]
) -> dict[str, object]:
    """Percentil inclusivo (F17.5, contrato §5) sobre os valores não nulos que a janela de
    252 sessões do lake tem; o chamador já recortou a janela.

    Hoje nulo → `null` sem flag nova; menos de 60 valores → `null` + `warmup_short`.
    Publica `n_obs_rr25`/`n_obs_bfly25`/`n_obs_ts_slope` (valores não nulos da janela).
    """
    block: dict[str, object] = {}
    flags: list[str] = []
    for key, count_key in (
        ("rr25_pct_252", "n_obs_rr25"),
        ("bfly25_pct_252", "n_obs_bfly25"),
        ("ts_slope_pct_252", "n_obs_ts_slope"),
    ):
        values = series.get(key, ())
        block[count_key] = len(values)
        if not values or not today_ok.get(key, False):
            block[key] = None
        elif len(values) < 60:
            block[key] = None
            if "warmup_short" not in flags:
                flags.append("warmup_short")
        else:
            # Mesma conta inclusiva de `_pct_252`, agora pelo helper compartilhado
            # com o IV relativo (`derive/vrp.percentile_inclusive`, F19.12).
            block[key] = percentile_inclusive(values, window=252, min_obs=60)
    block["flags"] = flags
    return block


def _term_rows(
    rows: Sequence[ChainRow],
    stored: Mapping[date, _StoredTerm],
    *,
    spot_brl: float | None = None,
    curve: Sequence[tuple[int, float]] | None = None,
    with_implied_div: bool = False,
) -> list[TermRow]:
    """Estrutura a termo: um `TermRow` por vencimento (contrato onda-i §4.1).

    `forward_brl`, `forward_method` e `exp_move_1s` vêm de `metrics_term` — o
    que o pipeline aceitou e usou (ADR-055); a leitura **não** reconstrói forward.
    Vencimento sem linha gravada sai com forward `None`, método `none` e sem
    expected move. `iv_atm` é a ATM de `derive/atm.py` por vencimento (ADR-114:
    variância total linear em `ln(K/F)`, o mesmo smile e o forward gravado que geram
    o `iv_atm_30d`); sem valor, `None` + a flag de `atm.py` em `flags`. `atm_ticker`/
    `atm_side`/`atm_strike_brl` identificam a série de `|Δ|` mais próximo de 0,5
    (referência; **não** é a origem do `iv_atm`).
    """
    by_maturity: dict[date, list[ChainRow]] = defaultdict(list)
    for row in rows:
        by_maturity[row.maturity].append(row)
    result: list[TermRow] = []
    for maturity in sorted(by_maturity):
        bucket = by_maturity[maturity]
        by_strike = _group_by_strike(bucket)
        saved = stored.get(maturity)
        forward_brl = (
            saved.forward_cents / 100.0
            if saved is not None and saved.forward_cents is not None
            else None
        )
        # `atm` = série de referência (|Δ| ≈ 0,5), só identificação; a IV ATM do
        # vencimento é a de `derive/atm.py` (ADR-114), calculada sobre o mesmo smile
        # que o pipeline usa para o `iv_atm_30d` e o forward gravado.
        atm = _atm_row(bucket, forward_brl)
        expiry_atm = atm_by_maturity(
            [
                SmileSeries(
                    ticker=row.ticker,
                    maturity=maturity,
                    strike_cents=_strike_cents(row),
                    t=row.t,
                    iv_pct=row.iv_pct,
                    flags=tuple(row.flags),
                )
                for row in bucket
            ],
            {maturity: saved.forward_cents if saved is not None else None},
        )[maturity]
        t_value = _maturity_t(bucket, maturity)
        exp_move = saved.exp_move_1s if saved is not None else None
        strikes = {cents for cents in by_strike if cents > 0}
        liquid_strikes = {
            cents for cents in strikes if any(row.is_liquid for row in by_strike[cents].values())
        }
        div_pv: float | None = None
        div_yield: float | None = None
        flags: list[str] = list(saved.flags) if saved is not None else []
        if with_implied_div:
            div_pv, div_yield, own_flags = _implied_div(t_value, forward_brl, spot_brl, curve)
            flags.extend(flag for flag in own_flags if flag not in flags)
        if expiry_atm.atm_iv is None:
            # ATM sem valor: a causa é a flag de `atm.py` — nunca cai na série de |Δ|≈0,5.
            flags.extend(flag for flag in expiry_atm.flags if flag not in flags)
        result.append(
            TermRow(
                maturity=maturity,
                t=t_value,
                iv_atm=expiry_atm.atm_iv,
                atm_strike_brl=None if atm is None else atm.strike_brl,
                atm_ticker=None if atm is None else atm.ticker,
                atm_side=None if atm is None else atm.side,
                forward_brl=forward_brl,
                forward_method=saved.forward_method if saved is not None else "none",
                exp_move_1s=exp_move,
                n_strikes=len(strikes),
                n_liquid_strikes=len(liquid_strikes),
                implied_div_pv_brl=div_pv,
                implied_div_yield_pct=div_yield,
                flags=flags,
            )
        )
    return result


def _iv_atm_30cd(term: Sequence[TermRow], session: date) -> tuple[float | None, list[str]]:
    """IV ATM a 30 dias corridos, só para comparar com sites (F12.1, ADR-067).

    Usa o `iv_atm` por vencimento do `term` (nenhum número novo no lake). Tempo
    em dias corridos/365 (`τ = (vencimento − sessão).dias/365`); variância total
    `iv²·τ` interpolada linear em `τ` entre o último vencimento com `τ ≤ 30/365`
    e o primeiro com `τ > 30/365`; `iv = √(var/τ*)`. Vencimento do próprio dia
    (`τ = 0`) e sem IV ficam de fora; sem os dois lados → `None` + `no_30cd_bracket`.
    """
    target = 30.0 / 365.0
    points = sorted(
        (
            ((row.maturity - session).days / 365.0, float(row.iv_atm) / 100.0)
            for row in term
            if row.iv_atm is not None and (row.maturity - session).days > 0 and row.iv_atm > 0
        ),
        key=lambda point: point[0],
    )
    below = [point for point in points if point[0] <= target]
    above = [point for point in points if point[0] > target]
    if not below or not above:
        return None, ["no_30cd_bracket"]
    tau_lo, iv_lo = below[-1]
    tau_hi, iv_hi = above[0]
    var_lo = iv_lo * iv_lo * tau_lo
    var_hi = iv_hi * iv_hi * tau_hi
    weight = (target - tau_lo) / (tau_hi - tau_lo)
    variance = var_lo + weight * (var_hi - var_lo)
    return 100.0 * math.sqrt(variance / target), []


def _smile_rows(rows: Sequence[ChainRow], maturity: date) -> list[SmileRow]:
    """Uma linha por série com IV no vencimento, na ordem de `(strike, side)`."""
    return [
        SmileRow(
            strike_brl=row.strike_brl,
            iv_pct=row.iv_pct,
            delta=row.delta,
            side=row.side,
            is_liquid=row.is_liquid,
        )
        for row in rows
        if row.maturity == maturity and row.iv_pct is not None and row.strike_brl > 0
    ]


# --------------------------------------------------------------------------- #
# Helpers do structure_eval (F4.2, puros)
# --------------------------------------------------------------------------- #

_STRUCTURE_HINT = (
    "cada perna é {kind: option|stock, ticker, side: long|short, quantity: inteiro > 0 em ações}"
)

MAX_STRUCTURE_LEGS = 60
"""Teto de pernas (contrato §0.5: nenhuma lista da resposta passa de 60)."""


def _bad_legs(message: str) -> SourceFailure:
    """`bad_legs` com a dica única do formato da perna (contrato §2)."""
    return SourceFailure(SourceError(code="bad_legs", message=message, hint=_STRUCTURE_HINT))


def _parse_structure_legs(
    legs: Sequence[Mapping[str, object] | StructureLegInput],
) -> list[StructureLegInput]:
    """Normaliza e valida a forma das pernas (contrato §2) — erro é `bad_legs`."""
    try:
        items = list(legs)
    except TypeError as exc:
        raise _bad_legs("legs precisa ser uma lista de pernas") from exc
    if not items:
        raise _bad_legs("legs está vazio: a estrutura precisa de ao menos uma perna")
    if len(items) > MAX_STRUCTURE_LEGS:
        raise _bad_legs(
            f"legs tem {len(items)} pernas; o teto é {MAX_STRUCTURE_LEGS} "
            "(nenhuma lista da resposta passa de 60)"
        )
    parsed: list[StructureLegInput] = []
    for index, item in enumerate(items, start=1):
        if isinstance(item, StructureLegInput):
            parsed.append(_leg_input(index, item.kind, item.ticker, item.side, item.quantity))
            continue
        if not isinstance(item, Mapping):
            raise _bad_legs(f"perna {index} não é um objeto {{kind, ticker, side, quantity}}")
        parsed.append(
            _leg_input(
                index,
                item.get("kind"),
                item.get("ticker"),
                item.get("side"),
                item.get("quantity"),
            )
        )
    return parsed


def _leg_input(
    index: int, kind: object, ticker: object, side: object, quantity: object
) -> StructureLegInput:
    """Uma perna validada (`kind`/`side` fechados, `quantity` inteiro > 0)."""
    if not isinstance(kind, str) or kind not in ("option", "stock"):
        raise _bad_legs(f"perna {index}: kind inválido ({kind!r}) — use option ou stock")
    if not isinstance(side, str) or side not in ("long", "short"):
        raise _bad_legs(f"perna {index}: side inválido ({side!r}) — use long ou short")
    if (
        isinstance(quantity, bool)
        or not isinstance(quantity, int)
        or not 0 < quantity <= 2**63 - 1
    ):
        raise _bad_legs(
            f"perna {index}: quantity inválido ({quantity!r}) — inteiro de ações > 0 no int64"
        )
    if not isinstance(ticker, str) or not ticker.strip() or "\x00" in ticker:
        raise _bad_legs(f"perna {index}: ticker vazio ou contém NUL")
    if len(ticker.strip()) > 32:
        raise _bad_legs(f"perna {index}: ticker excede 32 caracteres")
    return StructureLegInput(
        kind=kind,
        ticker=ticker.strip().upper(),
        side=side,
        quantity=quantity,
    )


def _parse_structure_capital(capital: object) -> float | None:
    """Capital informado: R$ ≥ 0 e finito (senão `bad_request`)."""
    if capital is None:
        return None
    if isinstance(capital, bool) or not isinstance(capital, int | float):
        raise SourceFailure(
            SourceError(
                code="bad_request",
                message=f"capital inválido ({capital!r})",
                hint="capital é um valor em R$ ≥ 0 (opcional)",
            )
        )
    try:
        value = float(capital)
    except OverflowError as exc:
        raise SourceFailure(
            SourceError(
                code="bad_request",
                message=f"capital inválido ({capital!r})",
                hint="capital é um valor em R$ ≥ 0 (opcional)",
            )
        ) from exc
    if not math.isfinite(value) or value < 0:
        raise SourceFailure(
            SourceError(
                code="bad_request",
                message=f"capital precisa ser finito e ≥ 0: {value!r}",
                hint="capital é um valor em R$ ≥ 0 (opcional)",
            )
        )
    return value


@dataclass(frozen=True, slots=True)
class _StructureBook:
    """Book de fechamento + volume financeiro de um ticker na sessão (custo, Fase C).

    `trades` é a contagem de negócios do dia na linha do COTAHIST (5 dígitos, pode
    truncar acima de 99.999 — AGENTS): serve só para explicar `no_trade_today`,
    nunca para a regra de liquidez (essa é a flag gravada).
    """

    bid_brl: float | None
    ask_brl: float | None
    volume_brl: float | None
    quote_factor: int
    trades: int | None = None


COST_CONFIG_ENV = "B3_CONFIG"
"""Caminho do `config.yaml` que traz o bloco `costs:` (o mesmo da API)."""

_COST_CONFIG_CACHE: dict[tuple[str, int, int], tuple[CostConfig, str | None]] = {}
"""Cache do `costs:` por `(caminho, mtime_ns, tamanho)` — não relê a cada estrutura."""


def _cost_config() -> tuple[CostConfig, str | None]:
    """Tabela de custo do `config.yaml`; ausência/erro vira config vazia + razão.

    O `structure_eval` **não pode** derrubar a consulta porque a tabela de custo
    está ausente ou torta: devolve a config vazia (tudo `None` → `cost_not_configured`
    no breakdown) e a razão em texto para a `notes`. Um YAML inválido é reportado
    como `bad_config` em vez de virar custo zero.
    """
    path = Path(os.environ.get(COST_CONFIG_ENV, "config.yaml"))
    try:
        stat = path.stat()
    except OSError:
        return CostConfig(), f"config.yaml não encontrado em {path}"
    key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    cached = _COST_CONFIG_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        config = load_cost_config(path)
    except SourceFailure as exc:
        result: tuple[CostConfig, str | None] = (CostConfig(), exc.message)
    else:
        result = (config, None)
    if len(_COST_CONFIG_CACHE) > 8:
        _COST_CONFIG_CACHE.clear()
    _COST_CONFIG_CACHE[key] = result
    return result


def _cost_notes(cost: CostBreakdown | None, problem: str | None) -> list[str]:
    """Explica o custo em voz alta (convenção, motivo da ausência), sem número novo."""
    if cost is None:
        return []
    notes: list[str] = []
    if not cost.configured:
        notes.append(
            "cost: tabela de custo não configurada (config.yaml → costs:)"
            + (f" — {problem}" if problem else "")
            + "; custo e P&L líquido ficam null + cost_not_configured"
        )
        return notes
    no_book = [leg.ticker for leg in cost.legs if "no_book" in leg.flags]
    no_volume = [leg.ticker for leg in cost.legs if "volume_missing" in leg.flags]
    if no_book:
        notes.append(
            "cost: "
            + ", ".join(no_book)
            + " sem os dois lados do book na sessão — metade do spread não estimada "
            "(no_book) e o total fica null"
        )
    if no_volume:
        notes.append(
            "cost: sem volume financeiro da sessão em "
            + ", ".join(no_volume)
            + " — slippage não estimado (volume_missing) e o total fica null"
        )
    if cost.total_brl is not None:
        share = (
            f" = {cost.total_pct_of_premium:.4f}% do prêmio bruto de opção "
            f"R$ {cost.premium_brl:.2f}"
            if cost.premium_brl is not None
            else ""
        )
        notes.append(
            f"cost: ida e volta R$ {cost.total_brl:.2f}"
            f" ({cost.crossings} travessias: abertura + encerramento no mesmo "
            "financeiro; spread metade na entrada e metade na saída)"
            + share
            + " — o payoff e o breakeven de `result` são brutos; o líquido é "
            "pnl − custo (o breakeven líquido se lê no `net_payoff`)"
        )
    return notes


def _structure_df(t: float | None, curve: Sequence[tuple[int, float]]) -> float | None:
    """DF do vencimento na sessão (`du = round(t × 252)`); `None` sem curva.

    `du <= 0` (vencimento na própria sessão) é `df = 1`: `log_df_interp_or_none`
    devolve o **primeiro nó** para `du <= 0`, o que aplicaria o desconto de um dia
    que não existe. A armadilha fica fechada aqui (e o `T' = 0` do cenário também
    usa intrínseco com `DF = 1`, nunca a curva).
    """
    if t is None:
        return None
    du = round(t * SESSIONS_PER_YEAR)
    if du <= 0:
        return 1.0
    log_df = log_df_interp_or_none(du, curve)
    return None if log_df is None else math.exp(log_df)


def _structure_executability(
    legs: Sequence[StructureLeg],
    *,
    books: Mapping[str, _StructureBook],
    rows: Mapping[str, ChainRow],
    n_liquid_series: int,
) -> Executability:
    """Bloco `executability` da Fase D a partir das pernas **já resolvidas**.

    Nada é recalculado: `is_liquid` vem da `ChainRow` (§6.9 gravada), o volume e o
    book do mesmo `_session_books` que o custo usa e `n_liquid_series` da contagem
    das linhas do papel na sessão. `size_fits_volume` é **proxy de capacidade da
    sessão** (financeiro pedido × volume financeiro da série); não é impacto, não
    é preço de saída e não bloqueia nada — `liquid_only` só olha o marcador §6.9.
    """
    items: list[LegExecutability] = []
    for leg in legs:
        book = books.get(leg.ticker)
        volume = None if book is None else book.volume_brl
        requested = leg.price_brl * leg.quantity
        fits = None if volume is None else requested <= volume
        flags: list[str] = []
        if fits is False:
            flags.append("size_above_volume")
        if volume is None:
            flags.append("volume_missing")
        items.append(
            LegExecutability(
                ticker=leg.ticker,
                kind=leg.kind,
                is_liquid=leg.is_liquid,
                reason=_executability_reason(leg, rows.get(leg.ticker), book),
                quantity_requested=leg.quantity,
                requested_brl=requested,
                volume_brl=volume,
                size_fits_volume=fits,
                flags=flags,
            )
        )
    all_legs_liquid = all(leg.is_liquid for leg in legs)
    # Só estrutura com opção depende da grade de opções: perna de ação em papel
    # sem série líquida continua executável (o gate é da §6.9, não do volume).
    option_blocked = any(leg.kind == "option" for leg in legs) and n_liquid_series == 0
    flags = []
    if not all_legs_liquid:
        # A mesma condição que a flag `illiquid_leg` de `StructureResult` usa: uma
        # perna, uma verdade (Fase D, "nenhum caminho sem flag").
        flags.append("illiquid_leg")
    if option_blocked:
        flags.append("no_executable_legs")
    if any(item.size_fits_volume is False for item in items):
        flags.append("size_above_volume")
    if any(item.volume_brl is None for item in items):
        flags.append("volume_missing")
    return Executability(
        all_legs_liquid=all_legs_liquid,
        executable=all_legs_liquid and not option_blocked,
        n_liquid_series=n_liquid_series,
        legs=items,
        flags=flags,
    )


def _executability_reason(
    leg: StructureLeg, row: ChainRow | None, book: _StructureBook | None
) -> str | None:
    """Motivo da perna de opção fora da §6.9, na ordem da própria regra.

    O veredito é `ChainRow.is_liquid` (gravado); este texto só **explica** qual
    critério falhou, lendo as flags que o pipeline já gravou (`no_trade_5d`,
    `one_sided`, `wide_spread`) — o limiar de spread e a janela de 5 negócios não
    são recalculados aqui. Devolve `None` na perna líquida e na perna de ação.
    """
    if leg.kind != "option" or leg.is_liquid:
        return None
    if leg.strike_brl is None or leg.strike_brl <= 0.0:
        return "strike_zero"
    if book is None:
        return "not_in_session"
    flags = set() if row is None else set(row.flags)
    if "no_trade_5d" in flags:
        return "few_trades_5d"
    if book.bid_brl is None or book.ask_brl is None or "one_sided" in flags:
        return "no_book"
    if "wide_spread" in flags:
        return "wide_spread"
    if book.trades is not None and book.trades <= 0:
        return "no_trade_today"
    return "illiquid_unknown"


def _require_executable_legs(
    paper: str,
    session: date,
    executability: Executability,
) -> None:
    """Gate da Fase D (`liquid_only=True`): perna de opção fora da §6.9 bloqueia.

    Erro explícito `no_executable_legs` — nunca lista vazia nem estrutura aceita
    em silêncio. Papel sem nenhuma série líquida tem mensagem própria (não é a
    mesma coisa que "a perna pedida não está entre as líquidas").
    """
    blocked = [
        item for item in executability.legs if item.kind == "option" and not item.is_liquid
    ]
    if not blocked:
        if executability.executable:
            return
        raise SourceFailure(
            SourceError(
                code="no_executable_legs",
                message=(
                    f"a estrutura de {paper} em {session.isoformat()} não passa no "
                    "gate de liquidez (§6.9)"
                ),
                hint="confira `executability.legs` (motivo por perna) ou use liquid_only=false",
            )
        )
    if executability.n_liquid_series == 0:
        message = (
            f"{paper} não tem nenhuma série líquida em {session.isoformat()} "
            "(regra §6.9): nenhuma perna de opção é executável"
        )
    else:
        message = (
            "liquid_only=true e a estrutura tem perna de opção fora da regra de "
            "liquidez (§6.9): "
            + ", ".join(f"{item.ticker} ({item.reason})" for item in blocked)
        )
    raise SourceFailure(
        SourceError(
            code="no_executable_legs",
            message=message,
            hint=(
                "use séries com is_liquid=true (`chain` com liquidity=strict) ou "
                "liquid_only=false para ver a estrutura com a flag illiquid_leg"
            ),
        )
    )


def _executability_notes(executability: Executability) -> list[str]:
    """Explica o bloco `executability` em voz alta — sem recalcular nada."""
    notes = [
        "executability: proxy de volume da sessão (financeiro pedido × volume "
        "financeiro da série) — não é impacto estimado"
    ]
    has_options = any(item.kind == "option" for item in executability.legs)
    if has_options and executability.n_liquid_series == 0:
        notes.append(
            "no_executable_legs: o papel não tem nenhuma série líquida na sessão "
            "(n_liquid_series = 0, §6.9)"
        )
    above = [item.ticker for item in executability.legs if item.size_fits_volume is False]
    if above:
        notes.append(
            "size_above_volume: financeiro pedido acima do volume da sessão em "
            + ", ".join(above)
            + " (proxy de capacidade da sessão, não impacto estimado)"
        )
    missing = [item.ticker for item in executability.legs if item.volume_brl is None]
    if missing:
        notes.append(
            "volume_missing: a sessão não traz volume para " + ", ".join(missing)
        )
    return notes


def _structure_notes(result: StructureResult) -> list[str]:
    """Explica em voz alta o que as flags da estrutura dizem (nunca número novo)."""
    notes: list[str] = []
    illiquid = [leg.ticker for leg in result.legs if not leg.is_liquid]
    if illiquid:
        notes.append(
            "illiquid_leg: "
            + ", ".join(illiquid)
            + " entrou mesmo fora da regra de liquidez (§6.9); o preço é o gravado"
        )
    if result.scenarios is None and "scenarios_unavailable" in result.flags:
        reasons: list[str] = []
        if "forward_unavailable" in result.flags:
            reasons.append("forward do vencimento não reconstruído pela paridade")
        if "no_rates" in result.flags:
            reasons.append("curva DI da sessão ausente ou sem o prazo restante")
        if "no_iv" in result.flags:
            missing = [
                leg.ticker for leg in result.legs if leg.kind == "option" and leg.iv_pct is None
            ]
            reasons.append("IV não gravada em " + ", ".join(missing))
        notes.append(
            "scenarios: indisponível — "
            + "; ".join(reasons or ["insumo ausente"])
            + "; o payoff no vencimento continua sendo calculado"
        )
    if (
        result.capital_over
        and result.capital_input_brl is not None
        and result.capital_committed_brl is not None
    ):
        notes.append(
            "capital_over: capital informado R$ "
            f"{result.capital_input_brl:.2f} é menor que o capital comprometido "
            f"R$ {result.capital_committed_brl:.2f}"
        )
    return notes


__all__ = [
    "PREPARE_STATE_FILE",
    "ChainResult",
    "ChainRow",
    "EarningsEventRow",
    "EarningsRow",
    "EventRow",
    "EventsDetail",
    "Executability",
    "FilterHistoryOption",
    "FilterHistoryReadings",
    "FilterHistorySession",
    "FilterHistorySpot",
    "Health",
    "HistoryRow",
    "LegExecutability",
    "OptionDay",
    "PrepareState",
    "QueryService",
    "ALL_CONTEXT_SECTIONS",
    "OPT_IN_CONTEXT_SECTIONS",
    "ContextDetail",
    "ContextEvent",
    "RateNode",
    "ScreenBundle",
    "ScreenRow",
    "SeriesDay",
    "SeriesDetail",
    "SeriesPoint",
    "SmileRow",
    "SpotBar",
    "StrikeEventRow",
    "StructureEval",
    "StructureLegInput",
    "TermRow",
    "UnderlyingDetail",
    "UnderlyingMetricRow",
    "load_prepare_state",
    "prepare_state_path",
    "save_prepare_state",
]
