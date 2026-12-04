"""Histórico condicional de um filtro salvo (F19.7–F19.9) — medição, não sinal.

O comando `b3o filter-history` abre as trilhas que o filtro do dono selecionaria,
com **estruturas fixas** (call ATM ~30 du comprada, put ATM ~30 du comprada e
ação comprada; 100 ações cada), e publica a **distribuição** do P&L líquido de
custo por estrutura e por amostra, lado a lado com a base incondicional. É o
pré-registro `docs/preregistro/f19-exemplo.md` que manda no que é medido: este
módulo lê o bloco de máquina, confere que o filtro do PostgreSQL é **aquele**
(id + versão + definição canônica) e não inventa regra nenhuma.

O que este módulo **não** faz, por contrato (ADR-108):

- não conta acerto, positivos, média, Sharpe nem ordena filtros/estruturas; o
  `metrics()` do motor de P&L não é chamado (ele calcula `hit_rate`, e publicar
  isso seria publicar acerto com outro nome);
- não escolhe filtro, estrutura ou limiar; não ajusta nada depois de ver o
  resultado (P-L);
- não grava no lake nem em `metrics_*`: a saída é um JSON agregado em
  `data/out/` e um arquivo de trilhas para auditoria.

Convenções herdadas (cada uma muda o número):

- P&L em R$ por 100 ações, preço **por ação** (`mid/100` na opção, `close/100`
  na ação), saída na 10ª sessão do calendário do lake depois da entrada;
- o motor é `derive/strategy.daily_pnl`, sem mudar a semântica: custo de **uma
  travessia** em cada ponta (`derive/cost.round_trip_cost.one_way_total_brl`);
- ausência é `null` + void do conjunto fechado do pré-registro, nunca zero.

Memória: as leituras de opção são **uma por sessão**, com um bloco de mês por
tabela (papel/ação/termo/spot) e uma janela deslizante de 11 sessões — nada de
juntar o lake inteiro com `ORDER BY` (a lição da S8 do F18.0).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from b3o.config import Config
from b3o.derive.cost import CostConfig, CostInput, round_trip_cost
from b3o.derive.filters import (
    Condition,
    FilterDefinitionError,
    definition_level,
    paper_context,
    parse_definition,
)
from b3o.derive.filters import (
    matches as filter_matches,
)
from b3o.derive.strategy import (
    LegPath,
    LegPoint,
    LegSpec,
    PositionPath,
    PositionSpec,
    daily_pnl,
    strategy_version,
)
from b3o.fsutil import replace_file, write_json_atomic
from b3o.ingest.corporate_actions import read_corporate_actions
from b3o.ingest.errors import SourceError, SourceFailure
from b3o.query.service import (
    FilterHistoryOption,
    FilterHistoryReadings,
    FilterHistorySession,
    FilterHistorySpot,
    QueryService,
)

HISTORY_SCHEMA_VERSION = 1
HISTORY_KIND = "filter_history"

SESSIONS_PER_YEAR = 252.0
"""Convenção do projeto: `t` em dias úteis / 252."""

ATM_TARGET_T = 30.0 / SESSIONS_PER_YEAR
"""Alvo do vencimento do ATM (~30 dias úteis), como o pré-registro fixa."""

EXIT_SESSIONS = 10
"""Saída na 10ª sessão do lake depois da entrada."""

DEDUP_SESSIONS = 10
"""Cooldown por papel: depois de um hit, `d+1..d+10` ficam de fora."""

SHOCK_DATE = date(2026, 10, 26)
"""Choque real de mercado (ADR-034) — informativo em `n_shock_window`, nunca filtro."""

VOID_CODES: tuple[str, ...] = (
    "exit_beyond_lake",
    "no_maturity_after_exit",
    "no_atm",
    "no_entry_mark",
    "no_spot",
    "cost_missing",
    "event_in_window",
    "maturity_before_exit",
    "no_premium_pct",
)
"""Conjunto fechado do pré-registro §9 (as chaves existem mesmo com 0)."""

UNSUPPORTED_HISTORY_FIELDS: tuple[str, ...] = (
    # Percentis de skew e o dia de choque são calculados na borda a partir da
    # janela de 252 sessões (`screen`/`vol_clean`); reconstruí-los sessão a
    # sessão seria outra implementação, não a mesma regra.
    "rr25_pct_252",
    "bfly25_pct_252",
    "ts_slope_pct_252",
    "shock_date",
)

NOTE_LINES: tuple[str, ...] = (
    "distribuição passada, não é previsão",
    "P&L líquido de custo em R$ por 100 ações (1 contrato é rótulo); "
    "% sobre o financeiro bruto de entrada",
    "entrada e saída no fechamento; custo de config.yaml aplicado nas duas pontas",
    "sem contagem de positivos e sem ordenação de filtros ou estruturas; "
    "a base incondicional está ao lado",
    "trilhas completas em audit.trails_path",
    "n_below_min é aviso de amostra curta, não portão nem supressão",
)


# --------------------------------------------------------------------------- #
# Distribuição (pura) — sem taxa de positivo, sem média, sem "acerto"
# --------------------------------------------------------------------------- #


def percentile_linear(values: Sequence[float], q: float) -> float | None:
    """Percentil com interpolação **linear** (a convenção do F1b/`numpy`).

    É a mesma conta de `derive.strategy._percentile`, reimplementada aqui porque
    a distribuição é do histórico condicional (o motor não ganha campo novo).
    Lista vazia devolve `None` — ausência, nunca 0.
    """
    if not values:
        return None
    if not 0.0 <= q <= 1.0:
        raise ValueError(f"quantil inválido: {q!r}")
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return float(ordered[low])
    fraction = position - low
    return float(ordered[low] + (ordered[high] - ordered[low]) * fraction)


def distribution(values: Sequence[float]) -> dict[str, float | int | None]:
    """`n` + mediana/p25/p75/mín/máx; `n = 0` devolve todos os percentis `null`."""
    if not values:
        return {"n": 0, "median": None, "p25": None, "p75": None, "min": None, "max": None}
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "median": percentile_linear(ordered, 0.5),
        "p25": percentile_linear(ordered, 0.25),
        "p75": percentile_linear(ordered, 0.75),
        "min": float(ordered[0]),
        "max": float(ordered[-1]),
    }


# --------------------------------------------------------------------------- #
# Pré-registro e definição canônica
# --------------------------------------------------------------------------- #


def canonical_definition(definition: object) -> list[dict[str, object]]:
    """Condições ordenadas por `(field, op, valor canônico)` (§2.2 do plano).

    A ordem em que as condições foram gravadas não muda o E; o sha canônico não
    pode depender dela. O valor entra como JSON compacto e ordenado.
    """
    if isinstance(definition, str | bytes) or not isinstance(definition, Sequence):
        raise FilterDefinitionError("definition precisa ser uma lista de condições")
    items = [dict(item) for item in definition]  # type: ignore[arg-type]
    items.sort(
        key=lambda item: (
            str(item.get("field")),
            str(item.get("op")),
            json.dumps(
                item.get("value"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ),
        )
    )
    return items


def definition_sha256(definition: object) -> str:
    """sha256 do `json.dumps` canônico (§2.2), em UTF-8."""
    text = json.dumps(
        canonical_definition(definition),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_prereg(raw: bytes) -> dict[str, object]:
    """Lê o bloco de máquina do pré-registro (JSON após o sentinela)."""
    text = raw.decode("utf-8")
    marker = "<!-- f19-prereg-machine -->"
    index = text.find(marker)
    if index < 0:
        raise SourceFailure(
            SourceError(
                code="prereg_invalid",
                message="pré-registro sem o bloco de máquina (sentinela f19-prereg-machine)",
                hint="use o arquivo commitado em docs/preregistro (não edite depois do run)",
            )
        )
    block = text[index + len(marker) :]
    start = block.find("```json")
    if start < 0:
        raise SourceFailure(
            SourceError(
                code="prereg_invalid",
                message="pré-registro sem bloco ```json depois do sentinela",
                hint="o bloco de máquina é o contrato lido pelo comando",
            )
        )
    start += len("```json")
    end = block.find("```", start)
    if end < 0:
        raise SourceFailure(
            SourceError(
                code="prereg_invalid",
                message="bloco de máquina do pré-registro sem fechamento ```",
                hint="confira o arquivo commitado",
            )
        )
    try:
        data = json.loads(block[start:end])
    except json.JSONDecodeError as exc:
        raise SourceFailure(
            SourceError(
                code="prereg_invalid",
                message=f"bloco de máquina do pré-registro não é JSON: {exc}",
                hint="confira o arquivo commitado",
            )
        ) from exc
    if not isinstance(data, dict):
        raise SourceFailure(
            SourceError(
                code="prereg_invalid",
                message="bloco de máquina do pré-registro não é um objeto",
                hint="confira o arquivo commitado",
            )
        )
    return data


def _prereg_invalid(message: str) -> SourceFailure:
    return SourceFailure(
        SourceError(
            code="prereg_invalid",
            message=f"pré-registro inválido: {message}",
            hint="o bloco de máquina é o contrato lido pelo comando; confira o arquivo commitado",
        )
    )


def _parse_iso(value: object, name: str) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise SourceFailure(
            SourceError(
                code="bad_request",
                message=f"{name} inválido ({value!r})",
                hint="use ISO-8601 com offset, ex.: 2026-12-04T14:42:04-03:00",
            )
        ) from exc
    if parsed.tzinfo is None:
        raise SourceFailure(
            SourceError(
                code="bad_request",
                message=f"{name} sem offset de fuso ({value!r})",
                hint="use ISO-8601 com offset, ex.: 2026-12-04T14:42:04-03:00",
            )
        )
    return parsed


# --------------------------------------------------------------------------- #
# Trilhas e acumuladores
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class Trail:
    """Uma tentativa de trilha (válida ou void), antes da distribuição."""

    paper: str
    entry_day: date
    exit_day: date | None
    ticker: str | None
    maturity: date | None
    strike_brl: float | None
    entry_mark: float | None
    exit_mark: float | None
    gross_pnl: float | None
    entry_cost: float | None
    exit_cost: float | None
    net_pnl: float | None
    gross_premium: float | None
    pnl_pct: float | None
    mark_stale: tuple[str, ...]
    flags: tuple[str, ...]
    event_in_window: bool
    void: str | None


class Tally:
    """Distribuição + voids de um bloco `(amostra, conjunto, estrutura)`."""

    __slots__ = ("brl", "pct", "void", "n_candidates", "n_mark_stale", "n_shock_window")

    def __init__(self) -> None:
        self.brl: list[float] = []
        self.pct: list[float] = []
        self.void: Counter[str] = Counter()
        self.n_candidates = 0
        self.n_mark_stale = 0
        self.n_shock_window = 0

    def add(self, trail: Trail) -> None:
        self.n_candidates += 1
        if trail.void is not None:
            self.void[trail.void] += 1
            return
        if trail.net_pnl is None:  # pragma: no cover — custo ausente já é void
            self.void["cost_missing"] += 1
            return
        self.brl.append(trail.net_pnl)
        if trail.pnl_pct is not None:
            self.pct.append(trail.pnl_pct)
        if trail.mark_stale:
            self.n_mark_stale += 1
        if trail.entry_day < SHOCK_DATE <= (trail.exit_day or trail.entry_day):
            self.n_shock_window += 1

    def merge(self, other: Tally) -> None:
        self.brl.extend(other.brl)
        self.pct.extend(other.pct)
        self.void.update(other.void)
        self.n_candidates += other.n_candidates
        self.n_mark_stale += other.n_mark_stale
        self.n_shock_window += other.n_shock_window

    def as_dict(self, n_min: int) -> dict[str, object]:
        stats = distribution(self.brl)
        pct_stats = distribution(self.pct)
        return {
            "n": stats["n"],
            "n_candidates": self.n_candidates,
            "n_void": sum(self.void.values()),
            "n_below_min": int(stats["n"]) < n_min,
            "pnl_brl": {key: stats[key] for key in ("median", "p25", "p75", "min", "max")},
            "pnl_pct_gross": {
                key: pct_stats[key] for key in ("median", "p25", "p75", "min", "max")
            },
            "n_pct": pct_stats["n"],
            "void": {code: int(self.void.get(code, 0)) for code in VOID_CODES},
            "n_mark_stale": self.n_mark_stale,
            "n_shock_window": self.n_shock_window,
        }


@dataclass(frozen=True, slots=True)
class SampleSpec:
    """Uma amostra fixa do pré-registro (rótulo, papel e datas)."""

    label: str
    role: str
    start: date
    end: date


@dataclass(frozen=True, slots=True)
class StructureSpec:
    """Uma estrutura fixa do pré-registro."""

    id: str
    kind: str
    side: str
    option_side: str | None
    qty: int


@dataclass(frozen=True, slots=True)
class RunResult:
    """O que o comando imprime e grava."""

    payload: dict[str, object]
    summary: list[str]
    path: Path
    trails_path: Path


class _SessionIndex:
    """Índices de uma sessão (papel+lado e ticker+vencimento) para o loop."""

    __slots__ = ("session", "by_paper_side", "by_ticker")

    def __init__(self, session: FilterHistorySession) -> None:
        self.session = session
        self.by_paper_side: dict[tuple[str, str], list[FilterHistoryOption]] = {}
        self.by_ticker: dict[tuple[str, date], FilterHistoryOption] = {}
        for option in session.options:
            self.by_paper_side.setdefault((option.underlying, option.side), []).append(option)
            self.by_ticker[(option.ticker, option.maturity)] = option

    def option(self, ticker: str, maturity: date) -> FilterHistoryOption | None:
        return self.by_ticker.get((ticker, maturity))

    def side(self, paper: str, option_side: str) -> list[FilterHistoryOption]:
        return self.by_paper_side.get((paper, option_side), [])


class _Reader:
    """Leituras do lake com cache de sessão (janela de 11) e bloco de mês."""

    def __init__(self, service: QueryService, sessions: Sequence[date]) -> None:
        self.service = service
        self.sessions = sessions
        self._sessions: dict[date, _SessionIndex] = {}
        self._month_key: tuple[int, int] | None = None
        self.readings = FilterHistoryReadings(
            underlying={}, stock={}, forwards={}, spots={}
        )

    def ensure_month(self, day: date, window_end: date) -> None:
        """Carrega o bloco do mês de `day` cobrindo a janela até `window_end`."""
        key = (day.year, day.month)
        if self._month_key == key:
            return
        first = self._month_first(day)
        last = max(window_end, self._month_last(day))
        self.readings = self.service.filter_history_month(first, last)
        self._month_key = key

    def _month_first(self, day: date) -> date:
        position = bisect_left(self.sessions, day.replace(day=1))
        return self.sessions[max(0, position)]

    def _month_last(self, day: date) -> date:
        if day.month == 12:
            boundary = date(day.year + 1, 1, 1)
        else:
            boundary = date(day.year, day.month + 1, 1)
        position = bisect_left(self.sessions, boundary) - 1
        return self.sessions[max(0, position)]

    def session(self, day: date) -> _SessionIndex:
        cached = self._sessions.get(day)
        if cached is None:
            cached = _SessionIndex(self.service.filter_history_session(day))
            self._sessions[day] = cached
        return cached

    def evict_before(self, day: date) -> None:
        for key in [item for item in self._sessions if item < day]:
            del self._sessions[key]

    def spot(self, day: date, paper: str) -> FilterHistorySpot | None:
        return self.readings.spots.get(day, {}).get(paper)

    def spot_brl(self, day: date, paper: str) -> float | None:
        spot = self.spot(day, paper)
        return None if spot is None else float(spot.close_cents) / 100.0

    def forward_brl(self, day: date, paper: str, maturity: date) -> float | None:
        forward = self.readings.forwards.get(day, {}).get(paper, {}).get(maturity)
        return None if forward is None else float(forward) / 100.0


# --------------------------------------------------------------------------- #
# Comando
# --------------------------------------------------------------------------- #


def run_filter_history(
    config: Config,
    service: QueryService,
    *,
    filter_id: str,
    prereg_path: Path,
    prereg_commit: str | None = None,
    prereg_committed_at: str | None = None,
    trails_dir: Path | None = None,
) -> RunResult:
    """Mede o histórico condicional do filtro pinado pelo pré-registro.

    A ordem é a do §0 do plano e não se inverte: pré-registro → filtro do banco
    (id + versão + definição) → checagens → lake. Nada é gravado antes de todas
    as amostras terminarem.
    """
    prereg_file = Path(prereg_path)
    try:
        raw = prereg_file.read_bytes()
    except OSError as exc:
        raise SourceFailure(
            SourceError(
                code="prereg_missing",
                message=f"não foi possível ler o pré-registro {prereg_file}: {exc}",
                hint="passe --prereg com o arquivo commitado (docs/preregistro/...)",
            )
        ) from exc
    prereg_sha = hashlib.sha256(raw).hexdigest()
    prereg = parse_prereg(raw)

    committed_at = _parse_iso(prereg_committed_at, "--prereg-committed-at")
    if committed_at is not None and committed_at > datetime.now(tz=committed_at.tzinfo):
        raise SourceFailure(
            SourceError(
                code="prereg_commit_in_future",
                message=f"o pré-registro foi declarado em {committed_at.isoformat()}",
                hint="a data do commit não pode ser posterior a agora; "
                "confira --prereg-committed-at",
            )
        )

    filter_block = prereg.get("filter")
    if not isinstance(filter_block, Mapping):
        raise _prereg_invalid("bloco `filter` ausente")
    prereg_id = str(filter_block.get("id", "")).strip()
    if prereg_id != filter_id.strip():
        raise SourceFailure(
            SourceError(
                code="prereg_mismatch",
                message=(
                    f"o pré-registro pinou o filtro {prereg_id or '<vazio>'}, "
                    f"não {filter_id!r}"
                ),
                hint="o pré-registro é a autoridade sobre qual filtro é medido; "
                "use --filter com o id de docs/preregistro",
            )
        )
    try:
        # O bloco commitado traz a versão como string (`"1"`): converter é
        # obrigatório para comparar com `SavedFilterRecord.version` (int).
        prereg_version = int(str(filter_block.get("versao", "")).strip())
    except ValueError as exc:
        raise _prereg_invalid("`filter.versao` não é inteiro") from exc
    prereg_level = str(filter_block.get("level", "")).strip()
    prereg_definition = prereg.get("definition_canonical")
    prereg_sha_definition = str(filter_block.get("definition_sha256", "")).strip()

    record = _load_filter_record(service, filter_id)
    if record.version != prereg_version:
        raise SourceFailure(
            SourceError(
                code="prereg_mismatch",
                message=(
                    f"o pré-registro pinou a versão {prereg_version} do filtro, "
                    f"mas o banco tem a {record.version}"
                ),
                hint="a versão do pré-registro é a autoridade; publique outra versão "
                "do filtro ou use o pré-registro correspondente",
            )
        )
    if record.level != "underlying" or prereg_level != "underlying":
        raise SourceFailure(
            SourceError(
                code="series_level_unsupported",
                message=(
                    "o histórico condicional cobre o nível `underlying`; este filtro é "
                    f"`{record.level or prereg_level or 'desconhecido'}`"
                ),
                hint="filtros de série (campos da ficha) ficam para uma versão própria",
            )
        )

    canonical = canonical_definition(record.definition)
    canonical_sha = definition_sha256(record.definition)
    try:
        expected = canonical_definition(prereg_definition)
    except FilterDefinitionError as exc:
        raise _prereg_invalid(f"`definition_canonical` inválida ({exc.message})") from exc
    if canonical != expected:
        raise SourceFailure(
            SourceError(
                code="filter_definition_mismatch",
                message=(
                    "a definição do filtro no banco não é a do pré-registro: "
                    f"banco sha {canonical_sha[:16]}… contra pré-registro "
                    f"{prereg_sha_definition[:16] or '<vazio>'}…"
                ),
                hint="o histórico mede a definição pinada; publique o filtro de novo "
                "ou use o pré-registro da versão certa",
            )
        )
    if canonical_sha != prereg_sha_definition:
        raise SourceFailure(
            SourceError(
                code="filter_definition_mismatch",
                message=(
                    "sha canônico da definição diverge do pré-registro: "
                    f"{canonical_sha} contra {prereg_sha_definition or '<vazio>'}"
                ),
                hint="recalcule o sha do `definition` lido do banco antes de rodar",
            )
        )
    if committed_at is not None and record.created_at > committed_at:
        raise SourceFailure(
            SourceError(
                code="filter_after_prereg",
                message=(
                    f"o filtro foi criado em {record.created_at.isoformat()}, depois do "
                    f"commit do pré-registro ({committed_at.isoformat()})"
                ),
                hint="o pré-registro tem de ser anterior ao filtro medido",
            )
        )

    try:
        conditions = parse_definition(record.definition)
    except FilterDefinitionError as exc:
        raise SourceFailure(
            SourceError(code="bad_definition", message=exc.message, hint=exc.hint)
        ) from exc
    if definition_level(conditions) == "series":
        raise SourceFailure(
            SourceError(
                code="series_level_unsupported",
                message="o histórico condicional não cobre campos da ficha (nível série)",
                hint="use um filtro de papel (nível underlying)",
            )
        )
    unsupported = sorted(
        {
            condition.field
            for condition in conditions
            if condition.field in UNSUPPORTED_HISTORY_FIELDS
        }
    )
    if unsupported:
        raise SourceFailure(
            SourceError(
                code="field_unavailable_in_history",
                message=f"campo(s) sem leitura histórica por sessão: {unsupported}",
                hint=(
                    "o histórico lê o valor gravado da sessão; percentis de skew e o dia "
                    "de choque são cálculo da borda, não coluna do lake — use um filtro "
                    "com campos de screen/stock/vrp_rv20_pts"
                ),
            )
        )

    samples = _samples(prereg)
    structures = _structures(prereg)
    n_min = int(prereg.get("n_min", 20))

    target = config.data_dir / "out" / f"filter-history-{filter_id}-{prereg_sha}.json"
    if target.exists():
        raise SourceFailure(
            SourceError(
                code="output_exists",
                message=f"o histórico já está gravado em {target}",
                hint="o arquivo não é sobrescrito; apague-o conscientemente para repetir "
                "a medição (a aceitação guarda uma cópia antes)",
            )
        )

    sessions = service.lake_calendar()
    if not sessions:
        raise SourceFailure(
            SourceError(
                code="lake_missing",
                message="o lake não tem sessão",
                hint="rode `b3o prepare` antes de medir",
            )
        )
    windows = _sample_windows(sessions, samples)

    runner = _Runner(
        config=config,
        service=service,
        conditions=conditions,
        samples=samples,
        structures=structures,
        n_min=n_min,
        sessions=sessions,
        windows=windows,
        prereg_sha=prereg_sha,
        prereg_path=prereg_file,
        prereg_commit=prereg_commit,
        prereg_committed_at=(
            committed_at.isoformat() if committed_at is not None else None
        ),
        filter_record=record,
        filter_definition=canonical,
        filter_definition_sha=canonical_sha,
        trails_dir=trails_dir,
    )
    return runner.run()


def _load_filter_record(service: QueryService, filter_id: str) -> Any:
    """Lê o filtro por id no PostgreSQL; banco fora vira `database_unavailable`."""
    try:
        record = service.journal.get_filter(filter_id)
    except SourceFailure as exc:
        raise SourceFailure(
            SourceError(
                code="database_unavailable",
                message=f"não foi possível ler o filtro salvo: {exc.message}",
                hint="suba o `db` (`podman compose up -d db`) e confira DATABASE_URL",
            )
        ) from exc
    except Exception as exc:  # SQLAlchemy/psycopg fora do envelope do store
        raise SourceFailure(
            SourceError(
                code="database_unavailable",
                message=f"não foi possível ler o filtro salvo: {exc}",
                hint="suba o `db` (`podman compose up -d db`) e confira DATABASE_URL",
            )
        ) from exc
    if record is None:
        raise SourceFailure(
            SourceError(
                code="filter_not_found",
                message=f"filtro {filter_id!r} não existe no banco",
                hint="veja os filtros salvos em GET /api/filters",
            )
        )
    return record


def _samples(prereg: Mapping[str, object]) -> list[SampleSpec]:
    raw = prereg.get("samples")
    if not isinstance(raw, Sequence) or not raw:
        raise _prereg_invalid("`samples` ausente")
    result: list[SampleSpec] = []
    for item in raw:
        if not isinstance(item, Mapping):
            raise _prereg_invalid("`samples` com item não-objeto")
        try:
            result.append(
                SampleSpec(
                    label=str(item["label"]),
                    role=str(item["role"]),
                    start=date.fromisoformat(str(item["start"])),
                    end=date.fromisoformat(str(item["end"])),
                )
            )
        except (KeyError, ValueError) as exc:
            raise _prereg_invalid(f"amostra inválida: {item!r}") from exc
    return result


def _structures(prereg: Mapping[str, object]) -> list[StructureSpec]:
    raw = prereg.get("structures")
    if not isinstance(raw, Sequence) or not raw:
        raise _prereg_invalid("`structures` ausente")
    result: list[StructureSpec] = []
    for item in raw:
        if not isinstance(item, Mapping):
            raise _prereg_invalid("`structures` com item não-objeto")
        kind = str(item.get("kind"))
        side = str(item.get("side", "long"))
        option_side = item.get("option_side")
        if kind not in ("option", "stock") or side not in ("long", "short"):
            raise _prereg_invalid(f"estrutura inválida: {item!r}")
        if kind == "option" and option_side not in ("C", "P"):
            raise _prereg_invalid(f"estrutura de opção sem lado C/P: {item!r}")
        result.append(
            StructureSpec(
                id=str(item.get("id")),
                kind=kind,
                side=side,
                option_side=None if option_side is None else str(option_side),
                qty=int(item.get("qty", 100)),
            )
        )
    return result


def _sample_windows(
    sessions: Sequence[date], samples: Sequence[SampleSpec]
) -> dict[str, tuple[int, int]]:
    """Índices `[primeiro, último]` de cada amostra no calendário do lake."""
    windows: dict[str, tuple[int, int]] = {}
    for sample in samples:
        first = bisect_left(sessions, sample.start)
        last = bisect_right(sessions, sample.end) - 1
        if first > last or first >= len(sessions):
            raise SourceFailure(
                SourceError(
                    code="sample_dates_invalid",
                    message=(
                        f"a amostra {sample.label} ({sample.start}..{sample.end}) não tem "
                        "sessão no lake"
                    ),
                    hint=f"o lake vai de {sessions[0]} a {sessions[-1]}",
                )
            )
        windows[sample.label] = (first, last)
    return windows


# --------------------------------------------------------------------------- #
# Execução
# --------------------------------------------------------------------------- #


class _Runner:
    """Loop sessão a sessão: elegibilidade, hits, trilhas e agregados."""

    def __init__(
        self,
        *,
        config: Config,
        service: QueryService,
        conditions: Sequence[Condition],
        samples: Sequence[SampleSpec],
        structures: Sequence[StructureSpec],
        n_min: int,
        sessions: Sequence[date],
        windows: Mapping[str, tuple[int, int]],
        prereg_sha: str,
        prereg_path: Path,
        prereg_commit: str | None,
        prereg_committed_at: str | None,
        filter_record: Any,
        filter_definition: list[dict[str, object]],
        filter_definition_sha: str,
        trails_dir: Path | None,
    ) -> None:
        self.config = config
        self.service = service
        self.conditions = tuple(conditions)
        self.samples = tuple(samples)
        self.structures = tuple(structures)
        self.n_min = n_min
        self.sessions = tuple(sessions)
        self.windows = dict(windows)
        self.prereg_sha = prereg_sha
        self.prereg_path = prereg_path
        self.prereg_commit = prereg_commit
        self.prereg_committed_at = prereg_committed_at
        self.record = filter_record
        self.definition = filter_definition
        self.definition_sha = filter_definition_sha
        self.reader = _Reader(service, sessions)
        self.costs: CostConfig = config.costs
        self.trails_dir = trails_dir

        self.conditional: dict[tuple[str, str], Tally] = {}
        self.base: dict[tuple[str, str, str], Tally] = {}
        self.trails: list[tuple[Any, ...]] = []

        self.hit_papers: dict[str, set[str]] = {sample.label: set() for sample in samples}
        self.eligible_papers: dict[str, set[str]] = {
            sample.label: set() for sample in samples
        }
        self.entries_conditional: Counter[str] = Counter()
        self.entries_base: Counter[str] = Counter()
        self.last_hit: dict[str, int] = {}
        self.base_seen: dict[str, dict[str, int]] = {sample.label: {} for sample in samples}
        self.overlap: Counter[str] = Counter()
        self.exit_beyond_entries: Counter[str] = Counter()
        self.max_exit: date | None = None
        self.model_versions: set[int] = set()
        self.stock_versions: set[int] = set()

        self.events = _event_dates(service, config.data_dir)

    # -- utilidades ------------------------------------------------------- #

    def _sample_of(self, index: int) -> str | None:
        for sample in self.samples:
            first, last = self.windows[sample.label]
            if first <= index <= last:
                return sample.label
        return None

    def _tally(self, sample: str, structure: str) -> Tally:
        key = (sample, structure)
        tally = self.conditional.get(key)
        if tally is None:
            tally = Tally()
            self.conditional[key] = tally
        return tally

    def _base_tally(self, sample: str, structure: str, paper: str) -> Tally:
        key = (sample, structure, paper)
        tally = self.base.get(key)
        if tally is None:
            tally = Tally()
            self.base[key] = tally
        return tally

    def _event_between(self, paper: str, start: date, end: date) -> bool:
        dates = self.events.get(paper)
        if not dates:
            return False
        position = bisect_right(dates, start)
        return position < len(dates) and dates[position] <= end

    # -- laço -------------------------------------------------------------- #

    def run(self) -> RunResult:
        total = len(self.sessions)
        for index, day in enumerate(self.sessions):
            sample = self._sample_of(index)
            if sample is None:
                continue
            exit_index = index + EXIT_SESSIONS
            window_end = self.sessions[min(exit_index, total - 1)]
            self.reader.ensure_month(day, window_end)
            self._process(index, day, sample)
            self.reader.evict_before(day)
        return self._finish()

    def _process(self, index: int, day: date, sample: str) -> None:
        readings = self.reader.readings
        papers = readings.underlying.get(day, {})
        if not papers:
            return
        session = self.reader.session(day)
        exit_index = index + EXIT_SESSIONS
        exit_day = self.sessions[exit_index] if exit_index < len(self.sessions) else None
        window = self.sessions[index : min(exit_index + 1, len(self.sessions))]

        for paper in sorted(papers):
            underlying = papers[paper]
            stock = readings.stock.get(day, {}).get(paper)
            if stock is None:
                continue
            self.model_versions.add(int(underlying.get("model_version") or 0))
            self.stock_versions.add(int(stock.get("stock_version") or 0))
            context = _paper_values(underlying, stock, session.session.counts.get(paper))
            if any(context.get(condition.field) is None for condition in self.conditions):
                continue
            self.eligible_papers[sample].add(paper)
            hit = False
            if filter_matches(self.conditions, context):
                previous = self.last_hit.get(paper)
                if previous is None or index - previous > DEDUP_SESSIONS:
                    self.last_hit[paper] = index
                    self.hit_papers[sample].add(paper)
                    hit = True
            if hit:
                self.entries_conditional[sample] += len(self.structures)
                if exit_day is None:
                    self.exit_beyond_entries[sample] += 1

            for structure in self.structures:
                trail = self._build(
                    paper=paper,
                    entry_day=day,
                    exit_day=exit_day,
                    window=window,
                    session=session,
                    structure=structure,
                    underlying=underlying,
                )
                self._record_base(sample, structure, paper, index, trail)
                if hit:
                    self._record_conditional(sample, structure, trail)

    def _record_base(
        self, sample: str, structure: StructureSpec, paper: str, index: int, trail: Trail
    ) -> None:
        self._base_tally(sample, structure.id, paper).add(trail)
        self.entries_base[sample] += 1
        seen = self.base_seen[sample]
        previous = seen.get(paper)
        if previous is not None and index - previous <= DEDUP_SESSIONS:
            self.overlap[sample] += 1
        seen[paper] = index
        if trail.exit_day is not None and (
            self.max_exit is None or trail.exit_day > self.max_exit
        ):
            self.max_exit = trail.exit_day
        self.trails.append(
            self._trail_tuple(sample, "base_incondicional", structure.id, trail)
        )

    def _record_conditional(
        self, sample: str, structure: StructureSpec, trail: Trail
    ) -> None:
        self._tally(sample, structure.id).add(trail)
        self.trails.append(self._trail_tuple(sample, "conditional", structure.id, trail))

    # -- construção da trilha --------------------------------------------- #

    def _void(self, code: str, **extra: Any) -> Trail:
        return Trail(
            paper=extra.get("paper", ""),
            entry_day=extra.get("entry_day", date.min),
            exit_day=extra.get("exit_day"),
            ticker=extra.get("ticker"),
            maturity=extra.get("maturity"),
            strike_brl=extra.get("strike_brl"),
            entry_mark=extra.get("entry_mark"),
            exit_mark=extra.get("exit_mark"),
            gross_pnl=None,
            entry_cost=None,
            exit_cost=None,
            net_pnl=None,
            gross_premium=None,
            pnl_pct=None,
            mark_stale=(),
            flags=(),
            event_in_window=bool(extra.get("event_in_window", False)),
            void=code,
        )

    def _build(
        self,
        *,
        paper: str,
        entry_day: date,
        exit_day: date | None,
        window: Sequence[date],
        session: _SessionIndex,
        structure: StructureSpec,
        underlying: Mapping[str, object],
    ) -> Trail:
        base = {"paper": paper, "entry_day": entry_day, "exit_day": exit_day}
        if exit_day is None:
            return self._void("exit_beyond_lake", **base)
        if self._event_between(paper, entry_day, exit_day):
            return self._void("event_in_window", event_in_window=True, **base)

        entry_spot = self.reader.spot(entry_day, paper)
        if entry_spot is None:
            return self._void("no_spot", **base)

        if structure.kind == "stock":
            return self._stock_trail(
                paper=paper,
                entry_day=entry_day,
                exit_day=exit_day,
                window=window,
                structure=structure,
                entry_spot=entry_spot,
                base=base,
            )

        option_side = str(structure.option_side)
        option = _select_option(
            session.side(paper, option_side),
            exit_day=exit_day,
            forward=self.reader.forward_brl(entry_day, paper, exit_day),
            spot_brl=float(entry_spot.close_cents) / 100.0,
        )
        if option is None:
            later = [item for item in session.side(paper, option_side) if item.maturity > exit_day]
            return self._void(
                "no_maturity_after_exit" if not later else "no_atm", **base
            )
        if option.maturity <= exit_day:  # pragma: no cover — a seleção já exige >
            return self._void(
                "maturity_before_exit",
                ticker=option.ticker,
                maturity=option.maturity,
                **base,
            )
        if option.mid_cents is None or option.mid_cents <= 0.0:
            return self._void(
                "no_entry_mark", ticker=option.ticker, maturity=option.maturity, **base
            )

        strike_brl = option.strike_cents / 100.0
        entry_mark = option.mid_cents / 100.0
        exit_session = self.reader.session(exit_day)
        exit_option = exit_session.option(option.ticker, option.maturity)
        exit_mark = (
            None
            if exit_option is None or exit_option.mid_cents is None
            else exit_option.mid_cents / 100.0
        )
        entry_cost = self._option_cost(option, entry_mark)
        exit_cost = (
            None
            if exit_option is None
            else self._option_cost(
                exit_option, exit_mark if exit_mark is not None else entry_mark
            )
        )
        extra = {
            "ticker": option.ticker,
            "maturity": option.maturity,
            "strike_brl": strike_brl,
            "entry_mark": entry_mark,
            "exit_mark": exit_mark,
        }
        if entry_cost is None or exit_cost is None:
            return self._void("cost_missing", **extra, **base)

        spec = PositionSpec(
            legs=(
                LegSpec(
                    ticker=option.ticker,
                    kind="option",
                    side=structure.side,
                    qty=structure.qty,
                    quote_factor=option.quote_factor,
                    maturity=option.maturity,
                    style=option.style,
                    option_side=option.side,
                    strike_brl=strike_brl,
                ),
            ),
            underlying=paper,
            session=entry_day,
        )
        points: list[LegPoint] = []
        for day in window:
            row = self.reader.session(day).option(option.ticker, option.maturity)
            points.append(
                LegPoint(
                    session=day,
                    close_brl=(
                        None if row is None or row.mid_cents is None else row.mid_cents / 100.0
                    ),
                    iv_pct=None if row is None else row.iv_pct,
                    delta=None if row is None else row.delta,
                    t=None if row is None else row.t,
                )
            )
        path = PositionPath(
            sessions=tuple(window),
            spot_brl=tuple(self.reader.spot_brl(day, paper) for day in window),
            legs=(LegPath(ticker=option.ticker, points=tuple(points)),),
        )
        return self._measure(spec, path, entry_cost, exit_cost, extra, base)

    def _stock_trail(
        self,
        *,
        paper: str,
        entry_day: date,
        exit_day: date,
        window: Sequence[date],
        structure: StructureSpec,
        entry_spot: FilterHistorySpot,
        base: Mapping[str, Any],
    ) -> Trail:
        entry_mark = float(entry_spot.close_cents) / 100.0
        exit_spot = self.reader.spot(exit_day, paper)
        exit_mark = None if exit_spot is None else float(exit_spot.close_cents) / 100.0
        entry_cost = _stock_cost(entry_spot, entry_mark, self.costs, paper, structure.side)
        exit_cost = (
            None
            if exit_spot is None
            else _stock_cost(
                exit_spot, exit_mark if exit_mark is not None else entry_mark,
                self.costs, paper, structure.side,
            )
        )
        extra = {
            "ticker": paper,
            "maturity": None,
            "strike_brl": None,
            "entry_mark": entry_mark,
            "exit_mark": exit_mark,
        }
        if entry_cost is None or exit_cost is None:
            return self._void("cost_missing", **extra, **base)
        spec = PositionSpec(
            legs=(
                LegSpec(
                    ticker=paper,
                    kind="stock",
                    side=structure.side,
                    qty=structure.qty,
                    quote_factor=entry_spot.quote_factor,
                ),
            ),
            underlying=paper,
            session=entry_day,
        )
        path = PositionPath(
            sessions=tuple(window),
            spot_brl=tuple(self.reader.spot_brl(day, paper) for day in window),
            legs=(),
        )
        return self._measure(spec, path, entry_cost, exit_cost, extra, base)

    def _option_cost(
        self, option: FilterHistoryOption, price_brl: float
    ) -> float | None:
        leg = CostInput(
            ticker=option.ticker,
            side="long",
            quantity=100,
            kind="option",
            price_brl=price_brl,
            bid_brl=option.bid_brl,
            ask_brl=option.ask_brl,
            volume_brl=option.volume_brl,
            quote_factor=option.quote_factor,
        )
        return round_trip_cost([leg], self.costs).one_way_total_brl

    def _measure(
        self,
        spec: PositionSpec,
        path: PositionPath,
        entry_cost: float,
        exit_cost: float,
        extra: Mapping[str, Any],
        base: Mapping[str, Any],
    ) -> Trail:
        """Roda o motor da F16 (uma vez) e completa a trilha com entrada/saída."""
        pnl = daily_pnl(spec, path, cost_entry_brl=entry_cost, cost_exit_brl=exit_cost)
        net = pnl.net_total_brl
        premium = pnl.gross_premium_brl
        if net is None:
            return self._void("cost_missing", **extra, **base)
        if premium is None or premium == 0.0:
            return self._void("no_premium_pct", **extra, **base)
        marks = tuple(row.session.isoformat() for row in pnl.rows if "mark_stale" in row.flags)
        flags = tuple(sorted({flag for row in pnl.rows for flag in row.flags}))
        return Trail(
            paper=str(base["paper"]),
            entry_day=path.sessions[0],
            exit_day=path.sessions[-1],
            ticker=extra.get("ticker"),
            maturity=extra.get("maturity"),
            strike_brl=extra.get("strike_brl"),
            entry_mark=extra.get("entry_mark"),
            exit_mark=extra.get("exit_mark"),
            gross_pnl=pnl.gross_total_brl,
            entry_cost=entry_cost,
            exit_cost=exit_cost,
            net_pnl=net,
            gross_premium=premium,
            pnl_pct=100.0 * net / premium,
            mark_stale=marks,
            flags=flags,
            event_in_window=False,
            void=None,
        )

    # -- fecho ------------------------------------------------------------- #

    def _trail_tuple(
        self, sample: str, set_label: str, structure: str, trail: Trail
    ) -> tuple[Any, ...]:
        return (
            sample,
            set_label,
            structure,
            trail.entry_day,
            trail.exit_day,
            trail.paper,
            trail.ticker,
            trail.maturity,
            trail.strike_brl,
            trail.entry_mark,
            trail.exit_mark,
            trail.gross_pnl,
            trail.entry_cost,
            trail.exit_cost,
            trail.net_pnl,
            trail.gross_premium,
            trail.pnl_pct,
            trail.mark_stale,
            trail.flags,
            trail.event_in_window,
            trail.void,
        )

    def _finish(self) -> RunResult:
        if len(self.model_versions) > 1:
            raise SourceFailure(
                SourceError(
                    code="model_version_mismatch",
                    message=(
                        "as linhas usadas misturam model_version: "
                        f"{sorted(self.model_versions)}"
                    ),
                    hint="o histórico é de um modelo só; rode o backfill do `metrics` "
                    "antes de medir (não se mistura modelo no mesmo número)",
                )
            )
        dev = self.samples[0].label
        dev_hits = set(self.hit_papers.get(dev, set()))
        tally_samples = []
        for sample in self.samples:
            first, last = self.windows[sample.label]
            tally_samples.append(
                {
                    "label": sample.label,
                    "role": sample.role,
                    "start": sample.start.isoformat(),
                    "end": sample.end.isoformat(),
                    "sessions": last - first + 1,
                    "papers_eligible": len(self.eligible_papers[sample.label]),
                    "papers_hit": len(self.hit_papers[sample.label]),
                    "entries_conditional": int(self.entries_conditional[sample.label]),
                    "entries_base": int(self.entries_base[sample.label]),
                }
            )

        results: dict[str, object] = {}
        counts: dict[str, object] = {}
        for sample in self.samples:
            label = sample.label
            block: dict[str, dict[str, object]] = {
                "conditional": {},
                "base_incondicional": {},
                "base_mesmos_papeis": {},
            }
            papers_base: set[str] = set()
            papers_subset: set[str] = set()
            for structure in self.structures:
                tally = self.conditional.get((label, structure.id))
                block["conditional"][structure.id] = (
                    tally if tally is not None else Tally()
                ).as_dict(self.n_min)
                merged_all = Tally()
                merged_subset = Tally()
                for (sample_label, structure_id, paper), base_tally in self.base.items():
                    if sample_label != label or structure_id != structure.id:
                        continue
                    papers_base.add(paper)
                    merged_all.merge(base_tally)
                    if paper in dev_hits:
                        papers_subset.add(paper)
                        merged_subset.merge(base_tally)
                block["base_incondicional"][structure.id] = merged_all.as_dict(self.n_min)
                block["base_mesmos_papeis"][structure.id] = merged_subset.as_dict(
                    self.n_min
                )
            results[label] = block
            counts[label] = {
                "papers_base_all": len(papers_base),
                "papers_base_mesmos_papeis": len(papers_subset),
                "papers_hit_dev": len(dev_hits),
                "papers_hit_2026_only": len(
                    {paper for paper in self.hit_papers[label] if paper not in dev_hits}
                ),
                "base_paper_missing": len(
                    {paper for paper in self.hit_papers[label] if paper not in papers_base}
                ),
                "overlap_trails": int(self.overlap[label]),
            }

        data_through = self.max_exit or self.sessions[-1]
        trails_path, trails_sha, trails_rows = self._write_trails()
        exit_beyond = int(sum(self.exit_beyond_entries.values()))
        model_uniform = len(self.model_versions) == 1
        stock_uniform = len(self.stock_versions) == 1
        model_version = (
            next(iter(self.model_versions))
            if model_uniform
            else max(self.model_versions or {0})
        )
        stock_version = (
            next(iter(self.stock_versions))
            if stock_uniform
            else max(self.stock_versions or {0})
        )

        payload: dict[str, object] = {
            "schema_version": HISTORY_SCHEMA_VERSION,
            "kind": HISTORY_KIND,
            "as_of_session": self.sessions[-1].isoformat(),
            "data_through_session": data_through.isoformat(),
            "model_version": model_version,
            "stock_version": stock_version,
            "strategy_version": strategy_version,
            "filter": {
                "id": self.record.id,
                "nome": self.record.name,
                # A versão publicada é int (o pré-registro a traz como string).
                "versao": int(self.record.version),
                "level": self.record.level,
                "definition": self.definition,
                "definition_sha256": self.definition_sha,
            },
            "prereg": {
                "path": _display_path(self.prereg_path, self.config.data_dir),
                "sha256": self.prereg_sha,
                "commit": self.prereg_commit,
                "committed_at": self.prereg_committed_at,
            },
            "samples": tally_samples,
            "structures": [
                {
                    "id": structure.id,
                    "kind": structure.kind,
                    "option_side": structure.option_side,
                    "side": structure.side,
                    "qty": structure.qty,
                    "basis": "gross_premium",
                }
                for structure in self.structures
            ],
            "results": results,
            "counts": counts,
            "checks": {
                "filter_definition_match": True,
                "prereg_sha256_match": True,
                "prereg_commit_declared": bool(
                    self.prereg_commit and self.prereg_committed_at
                ),
                "samples_fixed": True,
                "model_version_uniform": model_uniform,
                "stock_version_uniform": stock_uniform,
                "exit_beyond_lake": exit_beyond,
                "selection_sha256": self._selection_sha(),
            },
            "audit": {
                "trails_path": _display_path(trails_path, self.config.data_dir),
                "trails_sha256": trails_sha,
                "trails_rows": trails_rows,
            },
            "notes": list(NOTE_LINES),
        }
        # A borda publica o número **arredondado a 6 casas** (a mesma função do
        # `jsonable`): o JSON do produto não guarda ruído de ponto flutuante e a
        # distribuição continua reproduzível pelo recálculo independente.
        from b3o.api.serialize import jsonable

        text = json.dumps(
            jsonable(payload), sort_keys=True, indent=2, ensure_ascii=False
        ) + "\n"
        size = len(text.encode("utf-8"))
        if size > 200_000:
            raise SourceFailure(
                SourceError(
                    code="payload_too_large",
                    message=f"o JSON agregado tem {size} bytes (teto 200 KB)",
                    hint="a distribuição não é truncada; o problema é a quantidade de "
                    "estruturas/amostras",
                )
            )
        target = self.config.data_dir / "out" / (
            f"filter-history-{self.record.id}-{self.prereg_sha}.json"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(target, text)
        summary = _summary_lines(payload, target, trails_path, self.samples, self.structures)
        return RunResult(
            payload=payload, summary=summary, path=target, trails_path=trails_path
        )

    def _selection_sha(self) -> str:
        entries = sorted(
            (
                record[0],
                record[5],
                record[3].isoformat(),
                record[2],
                record[6] or "",
                record[7].isoformat() if record[7] is not None else "",
                round(record[8], 6) if record[8] is not None else None,
            )
            for record in self.trails
            if record[1] == "conditional"
        )
        text = json.dumps(entries, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def _write_trails(self) -> tuple[Path, str, int]:
        day = self.sessions[-1]
        directory = self.trails_dir or (
            self.config.data_dir / "out" / f"f19-c-{day.isoformat()}"
        )
        directory.mkdir(parents=True, exist_ok=True)
        name = f"trails-{self.record.id}-{self.prereg_sha[:16]}.jsonl.gz"
        target = directory / name
        order = sorted(
            self.trails,
            key=lambda item: (item[0], item[2], item[3], item[5], item[6] or ""),
        )
        hasher = hashlib.sha256()
        rows = 0
        tmp = target.with_name(target.name + ".part")
        with tmp.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as stream:
            for item in order:
                line = (
                    json.dumps(_trail_line(item), ensure_ascii=False, separators=(",", ":"))
                    + "\n"
                )
                encoded = line.encode("utf-8")
                hasher.update(encoded)
                stream.write(encoded)
                rows += 1
        replace_file(tmp, target)
        return target, hasher.hexdigest(), rows


def _trail_line(item: tuple[Any, ...]) -> dict[str, object]:
    (
        sample,
        set_label,
        structure,
        entry_day,
        exit_day,
        paper,
        ticker,
        maturity,
        strike_brl,
        entry_mark,
        exit_mark,
        gross_pnl,
        entry_cost,
        exit_cost,
        net_pnl,
        gross_premium,
        pnl_pct,
        mark_stale,
        flags,
        event_in_window,
        void,
    ) = item
    return {
        "sample": sample,
        "set": set_label,
        "structure": structure,
        "paper": paper,
        "entry_date": entry_day.isoformat(),
        "exit_date": None if exit_day is None else exit_day.isoformat(),
        "ticker": ticker,
        "maturity": None if maturity is None else maturity.isoformat(),
        "strike_brl": strike_brl,
        "qty": 100,
        "entry_mark_brl": entry_mark,
        "exit_mark_brl": exit_mark,
        "gross_pnl_brl": gross_pnl,
        "entry_cost_brl": entry_cost,
        "exit_cost_brl": exit_cost,
        "net_pnl_brl": net_pnl,
        "gross_premium_brl": gross_premium,
        "pnl_pct_gross": pnl_pct,
        "mark_stale_sessions": list(mark_stale),
        "flags": list(flags),
        "event_in_window": event_in_window,
        "void": void,
    }


# --------------------------------------------------------------------------- #
# Seleção e medição (funções auxiliares)
# --------------------------------------------------------------------------- #


def _paper_values(
    underlying: Mapping[str, object],
    stock: Mapping[str, object],
    counts: Mapping[str, int] | None,
) -> dict[str, object]:
    """Contexto do papel com os valores **publicados** da sessão (contrato F19 §4).

    Reusa `derive.filters.paper_context` (a mesma função do filtro salvo na
    sessão de hoje): nenhuma condição é avaliada por uma segunda implementação.
    `spot` do lake está em centavos → `spot_brl` em R$; as contagens vêm da
    leitura da sessão (a mesma regra do `screen`).
    """
    counts = counts or {}
    spot = underlying.get("spot")
    screen = SimpleNamespace(
        spot_brl=None if spot is None else float(spot) / 100.0,
        iv_atm_30d=underlying.get("iv_atm_30d"),
        iv_pct_252=underlying.get("iv_pct_252"),
        iv_rank_252=underlying.get("iv_rank_252"),
        rv20=underlying.get("rv20"),
        rv30=underlying.get("rv30"),
        vrp=underlying.get("vrp"),
        n_series=counts.get("n_series", 0),
        n_liquid_series=counts.get("n_liquid_series", 0),
        n_expiries=counts.get("n_expiries", 0),
        days_to_liquidate=underlying.get("days_to_liquidate"),
        forward_30d=underlying.get("forward_30d"),
        exp_move_1s_30d=underlying.get("exp_move_1s_30d"),
    )
    return paper_context(screen, stock)


def _select_option(
    options: Sequence[FilterHistoryOption],
    *,
    exit_day: date,
    forward: float | None,
    spot_brl: float | None,
) -> FilterHistoryOption | None:
    """Vencimento ~30 du e strike de `|Δ|` mais perto de 0,5 (pré-registro §3).

    Só a grade da **sessão de entrada** e o calendário entram: `maturity > exit`,
    `iv`/`delta` gravados e `strike > 0` (órfã de grade não serve). Desempate do
    vencimento pelo mais cedo; do strike por `|K − forward|` (ou spot), K, ticker.
    """
    candidates = [
        item
        for item in options
        if item.maturity > exit_day
        and item.iv_pct is not None
        and item.delta is not None
        and item.strike_cents > 0
    ]
    if not candidates:
        return None
    by_maturity: dict[date, list[FilterHistoryOption]] = {}
    for item in candidates:
        by_maturity.setdefault(item.maturity, []).append(item)
    anchor = forward if forward is not None and forward > 0.0 else spot_brl

    def maturity_key(maturity: date) -> tuple[float, date]:
        t = next(
            (item.t for item in by_maturity[maturity] if item.t is not None),
            ATM_TARGET_T,
        )
        return (abs(float(t) - ATM_TARGET_T), maturity)

    chosen = min(by_maturity, key=maturity_key)

    def strike_key(item: FilterHistoryOption) -> tuple[float, float, float, str]:
        distance = abs(abs(float(item.delta)) - 0.5)
        tie = (
            abs(item.strike_cents / 100.0 - anchor)
            if anchor is not None and anchor > 0.0
            else 0.0
        )
        return (distance, tie, float(item.strike_cents), item.ticker)

    return min(by_maturity[chosen], key=strike_key)


def _stock_cost(
    spot: FilterHistorySpot,
    price_brl: float,
    config: CostConfig,
    paper: str,
    side: str,
) -> float | None:
    leg = CostInput(
        ticker=paper,
        side=side,
        quantity=100,
        kind="stock",
        price_brl=price_brl,
        bid_brl=spot.bid_brl,
        ask_brl=spot.ask_brl,
        volume_brl=spot.volume_brl,
        quote_factor=spot.quote_factor,
    )
    return round_trip_cost([leg], config).one_way_total_brl


def _event_dates(service: QueryService, data_dir: Path) -> dict[str, tuple[date, ...]]:
    """Datas de evento corporativo por papel (B2 + proventos declarados), ordenadas.

    A união é deliberadamente conservadora: `strike_events` data a mudança
    contígua do B2 (AGENTS, armadilha 3) e o declarado traz a data ex; qualquer
    uma dentro de `(d, e]` invalida a trilha (pré-registro §7).
    """
    collected: dict[str, list[date]] = {}
    for event in service.strike_events():
        collected.setdefault(event.underlying, []).append(event.date)
    for action in read_corporate_actions(data_dir):
        if action.ticker and action.ex_date is not None:
            collected.setdefault(action.ticker, []).append(action.ex_date)
    return {paper: tuple(sorted(set(days))) for paper, days in collected.items()}


def _display_path(path: Path, data_dir: Path) -> str:
    """Caminho relativo ao lake com o prefixo `data/` (sem caminho do host)."""
    candidate = Path(path)
    try:
        return "data/" + candidate.relative_to(Path(data_dir)).as_posix()
    except ValueError:
        pass
    parts = candidate.parts
    if "docs" in parts:
        return "/".join(parts[parts.index("docs") :])
    return candidate.as_posix()


def _summary_lines(
    payload: Mapping[str, object],
    target: Path,
    trails: Path,
    samples: Sequence[SampleSpec],
    structures: Sequence[StructureSpec],
) -> list[str]:
    filter_block = payload["filter"]  # type: ignore[index]
    prereg_block = payload["prereg"]  # type: ignore[index]
    lines = [
        f"histórico  filtro {filter_block['id']} v{filter_block['versao']} "
        f"· pré-registro {str(prereg_block['sha256'])[:16]}… "
        f"· sessão {payload['as_of_session']} · modelo {payload['model_version']}",
    ]
    results = payload["results"]  # type: ignore[index]
    for sample in samples:
        block = results[sample.label]
        for structure in structures:
            cond = block["conditional"][structure.id]
            base = block["base_incondicional"][structure.id]
            lines.append(
                f"{sample.label:<9} {structure.id:<13} cond n={cond['n']:<5} "
                f"mediana={_fmt(cond['pnl_brl']['median'])} "
                f"p25={_fmt(cond['pnl_brl']['p25'])} "
                f"p75={_fmt(cond['pnl_brl']['p75'])} "
                f"voids={cond['n_void']:<4} base n={base['n']:<6} "
                f"mediana={_fmt(base['pnl_brl']['median'])}"
            )
    lines.append(f"arquivo    {target}")
    lines.append(f"trilhas    {trails}")
    return lines


def _fmt(value: object) -> str:
    return "null" if value is None else f"{float(value):.2f}"


__all__ = [
    "ATM_TARGET_T",
    "DEDUP_SESSIONS",
    "EXIT_SESSIONS",
    "HISTORY_KIND",
    "HISTORY_SCHEMA_VERSION",
    "NOTE_LINES",
    "SHOCK_DATE",
    "UNSUPPORTED_HISTORY_FIELDS",
    "VOID_CODES",
    "RunResult",
    "Trail",
    "canonical_definition",
    "definition_sha256",
    "distribution",
    "parse_prereg",
    "percentile_linear",
    "run_filter_history",
]
