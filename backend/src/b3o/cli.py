"""CLI b3o — `prepare` (pipeline one-shot), `health` (saúde do lake) e `rates`.

Contrato: `docs/contratos/onda-c.md` §3 e §5. O `prepare` costura as ondas A e B
num fluxo reproduzível:

```
config → client → COTAHIST → validate → parse (contando por mercado, D3) → lake
       → legs + strike_events → rates → earnings → OI → liquidez → relatório
       → metrics das sessões novas (incremental) → ingest_state → resumo de uma tela (P-G)
```

`prepare --year` de um ano fechado é **honesto** (§4.4): a partição daquele ano é
reconstruída, mas `last_session` continua sendo a maior data do lake inteiro e
`counts_by_date`/`counts_by_market` são mesclados — preparar 2025 depois de 2026
não apaga o retrato de 2026. Identidade do arquivo (`etag`/`sha256`/`trailer`/
`skipped_lines`) só é gravada quando o ano preparado é o mais novo do lake.

`rates --backfill`: preenche a Selic plana (`ingest/selic.py`, uma chamada ao SGS
11) nas sessões do lake sem curva; a curva PRE da B3 tem precedência.

Regras que este arquivo respeita:

- **cada fonte falha independente** (spec §4): sem rates/earnings/OI o prepare
  SEGUE e o `health` acusa (P-E/P-M/P-N). Só "sem COTAHIST **e** sem lake" sai
  não-zero;
- **o client httpx nasce aqui** (D2): `httpx.Timeout(connect=10, read=120)` +
  `BROWSER_UA` + `follow_redirects` — `read=120` porque o servidor de OI estoura
  leitura com 60 s (medido no B5). O timeout é afirmado no teste;
- **D3**: o parse conta as linhas `01` **por mercado** — inclusive os mercados
  descartados (`017`, `021`, `030`…), que o parser filtra antes de entregar. A
  contagem vem de uma passada barata sobre os bytes do zip e vai para o
  `prepare_state.json`; ADR-007 sem contagem é silêncio disfarçado;
- **a data de referência vem do arquivo** (P-C): a sessão e o ano de referência
  saem do COTAHIST/lake. O relógio só escolhe **qual arquivo anual** baixar,
  carimba `updated_at` e agenda o `--watch` (exceção ADR-010, marcada no código);
- **escrita atômica**: legs, strike_events e o relatório passam por
  `tmp/` + `fsutil.replace_file` (bind do Windows nega `os.replace` sobre
  arquivo existente);
- `--watch`: roda ao iniciar e a cada `--interval` minutos (default 60); o ciclo
  pula a reconstrução quando o COTAHIST responde 304 e o lake já é desse arquivo.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import resource
import subprocess
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import typer

from b3o.config import Config, load_config
from b3o.derive.filters import (
    FilterDefinitionError,
    needed_groups,
    parse_definition,
)
from b3o.derive.legs import build_legs
from b3o.derive.liquidity import (
    DAYS_WINDOW,
    TRADES_WINDOW,
    build_liquidity,
    render_report,
)
from b3o.derive.screen import aggregate as aggregate_screen
from b3o.derive.screen import render_markdown as render_screen_markdown
from b3o.derive.screen import render_summary as render_screen_summary
from b3o.derive.strike_events import classify_strike_events
from b3o.fsutil import replace_file
from b3o.ingest.bdi import BdiChapterStatus, chapter_status, probe_table_rows
from b3o.ingest.corporate_actions import (
    TABLE_DIR as CA_TABLE_DIR,
)
from b3o.ingest.corporate_actions import (
    CACollected,
    collect_corporate_actions,
    finalize_corporate_actions,
)
from b3o.ingest.earnings import (
    EarningsFetchResult,
    build_earnings,
    fetch_earnings,
    write_earnings,
)
from b3o.ingest.errors import SourceError, SourceFailure
from b3o.ingest.fetch import BROWSER_UA, FetchResult, fetch_cotahist
from b3o.ingest.fx import fetch_fx
from b3o.ingest.lending import fetch_lending
from b3o.ingest.macro import refresh_macro_calendar
from b3o.ingest.open_interest import fetch_open_interest, fetch_open_interest_window
from b3o.ingest.parse import KEPT_MARKETS, CotahistRow, iter_cotahist
from b3o.ingest.rates import fetch_rates_di
from b3o.ingest.sector import refresh_sector_map
from b3o.ingest.selic import backfill_selic_flat
from b3o.ingest.trades_bdi import fetch_trades_bdi
from b3o.ingest.validate import ValidationReport, validate_cotahist
from b3o.journal import FilterHitRecord, SavedFilterRecord
from b3o.journal_eval import evaluate_predictions
from b3o.metrics.backtest import run_backtest
from b3o.metrics.filter_history import run_filter_history
from b3o.metrics.pipeline import run_metrics
from b3o.metrics.stock import STOCK_VERSION, run_stock_metrics
from b3o.query.service import (
    PrepareState,
    QueryService,
    filter_state_path,
    load_filter_state,
    load_prepare_state,
    save_prepare_state,
)
from b3o.store.lake import read_cotahist_years, write_cotahist_year
from b3o.store.state import load_ingest_state, skipped_lines_from_report, update_ingest_state
from b3o.store.stock import metrics_stock_state, read_lending
from b3o.timing import (
    StageClock,
    TimingTransport,
    http_stats,
    merge_http_stats,
    source_deadline,
)

app = typer.Typer(
    help="Opções B3 — dados EOD públicos da B3, cálculo em Python, decisão no humano.",
    no_args_is_help=True,
)

# --------------------------------------------------------------------------- #
# Constantes
# --------------------------------------------------------------------------- #

CONNECT_TIMEOUT_S = 10.0
"""Timeout de conexão (D2)."""

READ_TIMEOUT_S = 120.0
"""Timeout de leitura (D2): o servidor de OI estoura 60 s e já deu 170 s sob carga."""

DEFAULT_CONFIG_PATH = Path("config.yaml")
"""`config.yaml` na raiz (montado em `/app/config.yaml` na imagem)."""

WATCH_INTERVAL_MINUTES = 60
"""Intervalo do `prepare --watch`: roda ao iniciar e a cada hora (decisão do dono,
23/11/2026). O ciclo sem arquivo novo é barato: 304 + lake já construído = pula."""

OI_WINDOW_SESSIONS = 10
"""Quantas sessões recentes do lake entram na janela do OI (a fonte guarda 20)."""

TRADES_BDI_SESSIONS = 21
"""Janela da fonte de negócios do BDI (`limitDate = D-21`, F18.3)."""

TRADES_BDI_CHUNK = 5
"""Sessões por export de negócios (o export aceita intervalo; 5 dias ~25 MB)."""

LIQUIDITY_SESSIONS = DAYS_WINDOW + TRADES_WINDOW
"""Recorte lido do lake para a liquidez: 20 sessões + a janela de 5 dos negócios."""

PARTITION_BATCH_ROWS = 50_000
"""Linhas por lote na escrita Parquet de legs/strike_events."""

try:  # imagem sem tzdata: BRT é offset fixo −03:00 desde 2019
    _TZ: Any = ZoneInfo("America/Sao_Paulo")
except ZoneInfoNotFoundError:  # pragma: no cover - só em imagem mínima sem tzdata
    _TZ = timezone(timedelta(hours=-3))


# --------------------------------------------------------------------------- #
# Client httpx (D2)
# --------------------------------------------------------------------------- #


def build_client(*, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    """Client de borda: UA de browser, timeout de leitura longo e redirects.

    `read=120` não é folga: o export do OI (3 MB) já estourou 60 s e até 170 s
    sob carga (medido no B5); o retry dos módulos cobre o resto. Abaixar isso é
    bug, não otimização. O que limita o pior caso é o prazo TOTAL por fonte
    (`SOURCE_DEADLINE_S`, aplicado pelo `TimingTransport`): sem ele uma data de
    OI travada custava 6 × 120 s + 14 s = 734 s (medido 05/12/2026). O transporte
    também mede requisições por fonte e limita a 2 conexões simultâneas por host.
    """
    return httpx.Client(
        headers={
            "User-Agent": BROWSER_UA,
            "Accept": "text/csv, application/zip, application/json, */*",
        },
        timeout=httpx.Timeout(
            connect=CONNECT_TIMEOUT_S,
            read=READ_TIMEOUT_S,
            write=READ_TIMEOUT_S,
            pool=CONNECT_TIMEOUT_S,
        ),
        follow_redirects=True,
        # Instrumentação (diagnóstico do prepare): conta requisições/tempo por fonte.
        transport=TimingTransport(transport or httpx.HTTPTransport()),
    )


def _now() -> datetime:
    """Instante de parede: só carimbo (`updated_at`) e agenda do watch (ADR-010).

    # carimbo de download/prepare (excecao ADR-010) — a data de REFERENCIA
    # continua vindo do arquivo (P-C); nada aqui decide que dia é "hoje" no dado
    """
    return datetime.now(_TZ)


def _shortcut_check(
    config: Config, fetch: FetchResult, service: QueryService
) -> tuple[date | None, str | None]:
    """`(sessão, None)` quando o ciclo não tem nada a fazer; senão `(None, motivo)`.

    O motivo vai para o `prepare_state.shortcut_miss`: é o que explica por que um
    ciclo com COTAHIST 304 refez o caminho completo.

    Nada a fazer = o COTAHIST respondeu 304 **e** o lake foi construído com este
    mesmo arquivo (sha256) e o mesmo `model_version` **e** o último prepare não
    deixou fonte com falha (senão o watch nunca re-tentaria rates/OI/earnings) **e**
    `metrics_underlying` já cobre a última sessão do lake.
    """
    if fetch.status != "not_modified" or fetch.sha256 is None:
        return None, f"cotahist_{fetch.status}"
    try:
        state = load_ingest_state(config.data_dir)
        previous = load_prepare_state(config.data_dir)
    except SourceFailure:
        return None, "state_unreadable"
    if state.sha256 != fetch.sha256:
        return None, "sha256_changed"
    if state.last_session is None:
        return None, "no_last_session"
    if state.model_version != config.model_version:
        return None, "model_version_changed"
    if previous.failures:
        stages = ",".join(sorted({str(item.get("stage")) for item in previous.failures}))
        return None, f"previous_failures:{stages}"
    try:
        rows = service.metrics_underlying_rows(start=state.last_session)
    except SourceFailure:
        return None, "metrics_unreadable"
    if not any(row.refdate >= state.last_session for row in rows):
        return None, "metrics_behind"
    # F15 (§9.3): sem linha de `metrics_stock` na última sessão o watch nunca
    # calcularia a sessão nova — o atalho só vale com as duas tabelas em dia.
    last_stock, _versions = metrics_stock_state(config.data_dir)
    if last_stock is None or last_stock < state.last_session:
        return None, "metrics_stock_behind"
    try:
        pending = service.journal.pending_predictions(state.last_session)
    except SourceFailure:
        return None, "journal_unreadable"
    if pending:
        return None, "pending_predictions"
    return state.last_session, None


# --------------------------------------------------------------------------- #
# Prepare
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class StageFailure:
    """Falha de uma fonte/estágio que **não** derrubou o prepare (P-E)."""

    stage: str
    error: SourceError

    def to_dict(self) -> dict[str, str]:
        """`{stage, code, message, hint}` para o sidecar e o health."""
        return {"stage": self.stage, **self.error.to_dict()}


@dataclass(slots=True)
class PrepareResult:
    """Resultado do prepare: código de saída, resumo de uma tela e artefatos."""

    exit_code: int
    lines: list[str] = field(default_factory=list)
    failures: list[StageFailure] = field(default_factory=list)
    report_path: Path | None = None
    universe_count: int = 0
    background: _CABackground | None = None
    """Coleta de proventos que ainda pode estar rodando (`wait()` no `prepare` avulso)."""
    started: float = 0.0
    """`perf_counter` do início do ciclo (o fim do processo se mede a partir dele)."""
    ready_seconds: float | None = None
    """Duração até "dado pronto": métricas, stock, filtros, diário e sidecar gravados."""


def run_prepare(
    config: Config,
    *,
    client_factory: Callable[[], httpx.Client] = build_client,
    year: int | None = None,
    now: datetime | None = None,
    skip_unchanged: bool = False,
) -> PrepareResult:
    """Executa o pipeline inteiro uma vez; nunca levanta por fonte indisponível.

    `client_factory` e `now` existem para o teste: com `httpx.MockTransport` o
    pipeline roda ponta a ponta sem rede, e o `now` injetado mantém o teste longe
    do relógio de parede na parte que pode ser determinística.

    Concorrência (medição de 05/12/2026, `data/out/prepare-perf-2026-12-05.md`):
    as fontes de rede independentes rodam em `_Job` (pool de threads) enquanto a
    thread principal reescreve o COTAHIST e deriva legs/eventos. Earnings (só o
    download) e setor começam logo depois do COTAHIST 304/200;
    rates, OI, negócios, agenda, PTAX e aluguel começam depois do calendário. A parte
    de cada fonte que lê o lake (montar o calendário de resultados, resolver ISIN dos
    proventos) roda na thread principal depois da reescrita. Liquidez → métricas →
    OI tardio → stock → filtros → diário continuam em série, e as linhas do resumo
    saem na mesma ordem de antes (a principal junta cada `_Job` na ordem antiga).

    Proventos (`_CABackground`) ficam FORA do caminho crítico: a coleta (258
    emissores × 1 s) roda em thread e client próprios e termina sozinha — o finalize
    (ISIN/`ex_date` pelo lake + merge) espera a reescrita do `raw_cotahist` deste
    ciclo e grava o resultado no `prepare_state` sob `_STATE_LOCK`. A principal
    nunca espera por ela; métricas/stock usam a tabela `corporate_actions` já
    gravada (coleta anterior). O `prepare` avulso espera no fim (`background.wait()`),
    o watch não.
    """
    started = time.perf_counter()
    stamp = now or _now()
    reference_year = int(year if year is not None else stamp.year)
    data_dir = config.data_dir
    failures: list[StageFailure] = []
    f15_failures: list[StageFailure] = []
    lines: list[str] = []
    report_path: Path | None = None
    universe: list[str] = []
    counts_by_market: dict[str, int] = {}
    counts_by_date: dict[date, int] = {}
    validation: ValidationReport | None = None
    fetch: FetchResult | None = None
    rates_summary: dict[str, object] | None = None
    oi_summary: dict[str, object] | None = None
    earnings_summary: dict[str, object] | None = None
    corporate_actions_summary: dict[str, object] | None = None
    fx_summary: dict[str, object] | None = None
    lending_summary: dict[str, object] | None = None
    legs_summary: dict[str, object] | None = None
    events_summary: dict[str, object] | None = None
    liquidity_summary: dict[str, object] | None = None
    oi_map: dict[date, dict[str, int]] = {}
    oi_late_summary: dict[str, object] | None = None
    shortcut_miss: str | None = None

    client = client_factory()
    clock = StageClock()
    raw_ready = threading.Event()
    ca_bg: _CABackground | None = None
    ca_note: str | None = None
    ca_stage_index: int | None = None
    pool = ThreadPoolExecutor(max_workers=NETWORK_WORKERS, thread_name_prefix="prepare-net")
    jobs: list[_Job] = []

    def submit(name: str, action: Callable[[], Any]) -> _Job:
        job = _Job(pool, client, name, SOURCE_DEADLINE_S[name], action)
        jobs.append(job)
        return job

    try:
        # 1-2. COTAHIST: download condicional, validação e reconstrução do ano.
        fetch = fetch_cotahist(
            reference_year,
            data_dir / "raw",
            config.cotahist_base_url,
            client=client,
        )
        # Virada de ano: o arquivo do ano corrente pode ainda não existir (404).
        # Só no modo automático (sem --year) e SÓ em 404 — nunca em erro de rede/5xx,
        # que devem falhar/re-tentar normalmente. Com --year explícito não há fallback.
        if (
            year is None
            and fetch.status == "error"
            and fetch.error is not None
            and fetch.error.code == "source_not_found"
        ):
            fallback_year = reference_year - 1
            lines.append(
                f"cotahist   ano {reference_year} sem arquivo (404); "
                f"usando o ano anterior {fallback_year}"
            )
            reference_year = fallback_year
            fetch = fetch_cotahist(
                reference_year,
                data_dir / "raw",
                config.cotahist_base_url,
                client=client,
            )
        clock.mark("cotahist_fetch", ok=fetch.status != "error")
        if skip_unchanged and year is None:
            check_service = QueryService(data_dir)
            current, shortcut_miss = _shortcut_check(config, fetch, check_service)
            clock.mark("shortcut_check", note=shortcut_miss)
            if current is not None:
                return _run_shortcut(config, check_service, current, client, stamp, started)
            partial = _partial_session(config, fetch, shortcut_miss)
            if partial is not None:
                return _run_partial(
                    config,
                    check_service,
                    partial,
                    reference_year,
                    client,
                    stamp,
                    started,
                    clock,
                    shortcut_miss,
                )

        # Fontes que não dependem do calendário do lake começam assim que o arquivo
        # passou na validação (ou não veio): rodam junto com a reescrita do ano.
        previous_state = load_prepare_state(data_dir)
        ca_universe = list(previous_state.universe)
        last_ca = (previous_state.corporate_actions or {}).get("collected_on")
        early: dict[str, _Job] = {}

        def start_early() -> None:
            nonlocal ca_bg, ca_note
            early["earnings"] = submit(
                "earnings", lambda: _fetch_earnings(data_dir, reference_year, client)
            )
            # 7b. Proventos declarados (F15.3): no máximo 1× por dia de parede e
            #     nunca duas coletas ao mesmo tempo; falha vai para `f15_failures`
            #     (contrato §9.1/§9.2). Universo do `prepare_state` anterior
            #     (§3/§9.1): o deste ciclo só sai da liquidez.
            if not ca_universe:
                ca_note = "no_universe"
            elif last_ca == stamp.date().isoformat():
                ca_note = "collected_today"
            else:
                ca_bg, ca_note = _CABackground.start(
                    data_dir, ca_universe, client_factory, stamp, raw_ready
                )
            early["sector"] = submit("sector", lambda: _refresh_sector(config, client, stamp))

        if fetch.status == "error":
            start_early()
            raw_ready.set()  # sem reescrita: o finalize lê o lake como está
            failures.append(StageFailure("cotahist", fetch.error))
            lines.append(
                f"cotahist   FALHOU ({fetch.error.code}): {fetch.error.message}"
            )
        else:
            # Uma passada valida e conta os mercados (D3); outra parseia e grava.
            validation = validate_cotahist(fetch.path)
            clock.mark("cotahist_validate", ok=validation.ok)
            if not validation.ok:
                detail = "; ".join(error.message for error in validation.errors)
                if not detail:
                    detail = (
                        f"header_ok={validation.header_ok} "
                        f"count_match={validation.count_match} "
                        f"(trailer={validation.trailer_total}, "
                        f"linhas={validation.line_count})"
                    )
                lines.append(f"cotahist   INVÁLIDO: {detail}")
                lines.append(
                    "prepare abortado: arquivo estruturalmente inválido não entra no lake "
                    f"(linhas tortas puladas: {validation.bad_width_count} de largura, "
                    f"{validation.bad_numeric_count} de numérico)"
                )
                return PrepareResult(
                    exit_code=1,
                    lines=lines,
                    failures=failures,
                )

            start_early()
            counts_by_market = dict(validation.counts_by_market)
            by_date: Counter[date] = Counter()
            # `_RAW_LOCK`: o finalize de uma coleta do ciclo anterior (watch) não lê
            # o `raw_cotahist` no meio desta reescrita.
            with _RAW_LOCK:
                stats = write_cotahist_year(
                    _count_dates(iter_cotahist(fetch.path), by_date),
                    reference_year,
                    data_dir,
                )
            raw_ready.set()
            counts_by_date = dict(by_date)
            clock.mark("cotahist_write")
            lines.append(_cotahist_line(fetch, validation, stats, counts_by_market))

        # 3. Calendário do lake: a sessão de referência vem daqui (P-C).
        service = QueryService(data_dir)
        try:
            sessions = service.lake_calendar(reference_year)
        except SourceFailure as exc:
            failures.append(StageFailure("lake", exc.error))
            sessions = []
        if not sessions:
            lines.append(
                f"lake       vazio para {reference_year}: sem COTAHIST utilizável não há o "
                "que derivar (exit 1)"
            )
            return PrepareResult(
                exit_code=1, lines=lines, failures=failures, background=ca_bg, started=started
            )
        last_session = sessions[-1]

        # O retrato do estado é do LAKE INTEIRO, não do ano preparado (§4.4): a
        # maior data de todas as partições é o que `age_sessions` compara.
        try:
            lake_sessions = service.lake_calendar()
        except SourceFailure as exc:
            failures.append(StageFailure("lake", exc.error))
            lake_sessions = sessions
        lake_last = lake_sessions[-1] if lake_sessions else last_session
        clock.mark("lake_calendar")

        # Fontes que dependem do calendário (todas escrevem a própria tabela).
        rates_job = submit(
            "rates", lambda: fetch_rates_di(last_session, client=client, data_dir=data_dir)
        )
        oi_job = submit(
            "open_interest",
            lambda: _load_open_interest(data_dir, service, sessions, client),
        )
        trades_job = submit(
            "trades_bdi", lambda: _load_trades_bdi(data_dir, service, lake_sessions, client)
        )
        macro_job = submit("macro", lambda: _refresh_macro(config, lake_sessions, client, stamp))
        fx_job = submit("fx", lambda: _load_fx(data_dir, lake_sessions, client))
        lending_job = submit("lending", lambda: _load_lending(data_dir, lake_sessions, client))

        # 4-5. Legs e eventos de strike (B2, puros) persistidos no padrão do lake.
        legs_summary, legs_error = _stage(
            "legs", lambda: _write_legs(data_dir, reference_year)
        )
        if legs_error is not None:
            failures.append(legs_error)
            lines.append(f"legs       FALHOU: {legs_error.error.message}")
        else:
            lines.append(_legs_line(legs_summary or {}))
        clock.mark("legs", ok=legs_error is None)

        events_summary, events_error = _stage(
            "strike_events", lambda: _write_strike_events(data_dir, reference_year)
        )
        if events_error is not None:
            failures.append(events_error)
            lines.append(f"eventos    FALHOU: {events_error.error.message}")
        else:
            lines.append(_events_line(events_summary or {}))
        clock.mark("strike_events", ok=events_error is None)

        # 6. Curva DI da última sessão do lake (P-M: fallback e rate_source).
        try:
            rates = rates_job.result()
        except SourceFailure as exc:
            failures.append(StageFailure("rates", exc.error))
            lines.append(f"rates      FALHOU: {exc.message}")
        else:
            if rates.error is not None:
                failures.append(StageFailure("rates", rates.error))
                lines.append(f"rates      FALHOU: {rates.error.message}")
            else:
                rates_summary = {
                    "refdate": last_session.isoformat(),
                    "source": rates.source_final,
                    "nodes": len(rates.points),
                }
                lines.append(
                    f"rates      {rates.source_final} · {len(rates.points)} nós "
                    f"({last_session.isoformat()})"
                )
        clock.job(rates_job, ok=rates_summary is not None)

        # 7. Calendário de resultados: ITR/DFP/FCA do ano corrente E do anterior
        #    (o DFP corrente é quase vazio; sem o anterior não há actual 31-12). O
        #    download já rodou em paralelo; a montagem lê o lake (reescrito acima).
        earnings_summary, earnings_error = _stage(
            "earnings",
            lambda: _load_earnings(
                data_dir,
                service,
                reference_year,
                last_session,
                client,
                fetched=early["earnings"].result(),
            ),
        )
        if earnings_error is not None:
            failures.append(earnings_error)
            lines.append(f"earnings   FALHOU: {earnings_error.error.message}")
        else:
            lines.append(_earnings_line(earnings_summary or {}))
        clock.job(early["earnings"], ok=earnings_error is None)

        # 7b. Proventos: fora do caminho crítico (`_CABackground`). A principal não
        #     espera; o resultado (`collected_on`, contagens, falha) chega ao
        #     `prepare_state` quando a coleta termina. A entrada de `stages` é
        #     completada na gravação do sidecar (running/ok/failed).
        if ca_universe:
            if ca_bg is None:
                lines.append(_CA_SKIP_LINES.get(ca_note or "", f"proventos  pulado ({ca_note})"))
                clock.add("corporate_actions", 0.0, ok=None, note=ca_note)
            else:
                lines.append(
                    "proventos  coleta em segundo plano (o resultado entra no "
                    "prepare_state quando terminar)"
                )
                ca_stage_index = len(clock.stages)
                clock.add("corporate_actions", 0.0, ok=None)

        # 8. OI: última janela do lake que cabe na janela de 20 sessões da fonte.
        oi_map, oi_summary, oi_error = _job_result(
            oi_job, "open_interest", lambda error: ({}, {"errors": 1}, error)
        )
        if oi_error is not None:
            failures.append(oi_error)
            lines.append(f"oi         FALHOU: {oi_error.error.message}")
        else:
            lines.append(_oi_line(oi_summary or {}))
        clock.job(oi_job, ok=oi_error is None)

        # 8a. Negócios do BDI sem truncamento (F18.3): tabela nova, sem métrica.
        _trades_summary, trades_error, trades_lines = _job_result(
            trades_job,
            "trades_bdi",
            lambda error: ({}, error, [f"negócios   FALHOU: {error.error.message}"]),
        )
        if trades_error is not None:
            f15_failures.append(trades_error)
        lines.extend(trades_lines)
        clock.job(trades_job, ok=trades_error is None)

        # 8a2. Agenda macro no lake (F18.4): IPCA/FOMC, no máximo 1× por dia.
        _macro_summary, macro_error, macro_lines = _job_result(
            macro_job,
            "macro_refresh",
            lambda error: (None, error, [f"agenda     FALHOU: {error.error.message}"]),
        )
        if macro_error is not None:
            f15_failures.append(macro_error)
        lines.extend(macro_lines)
        clock.job(macro_job, ok=macro_error is None)

        # 8a3. Mapa papel→setor da B3 (F19.13): retrato semanal, 1 tentativa por dia
        #      de parede em falha. Fonte auxiliar: falha vai para `f15_failures` e o
        #      mapa anterior continua valendo (nunca derruba o prepare).
        _sector_summary, sector_error, sector_lines = _job_result(
            early["sector"],
            "sector_map",
            lambda error: (None, error, [f"setor      FALHOU: {error.error.message}"]),
        )
        if sector_error is not None:
            f15_failures.append(sector_error)
        lines.extend(sector_lines)
        clock.job(early["sector"], ok=sector_error is None)

        # 8b. PTAX (F15.12): uma chamada ao SGS para o intervalo do lake; falha
        #     vai para `f15_failures`, não derruba o prepare nem força o rebuild.
        fx_summary, fx_error = _stage("fx", fx_job.result)
        if fx_error is not None:
            f15_failures.append(fx_error)
            lines.append(f"ptax       FALHOU: {fx_error.error.message}")
        else:
            summary = fx_summary or {}
            lines.append(
                f"ptax       {summary.get('rows', 0)} sessão(ões) · "
                f"{summary.get('points', 0)} ponto(s) do SGS · "
                f"{summary.get('first')}→{summary.get('last')}"
            )
        clock.job(fx_job, ok=fx_error is None)

        # 8c. Aluguel (F15.11): só as sessões da janela D-21 que faltam.
        lending_summary, lending_error = _stage("lending", lending_job.result)
        if lending_error is not None:
            f15_failures.append(lending_error)
            lines.append(f"aluguel    FALHOU: {lending_error.error.message}")
        else:
            summary = lending_summary or {}
            lines.append(
                f"aluguel    {summary.get('rows', 0)} papel(is) em "
                f"{summary.get('sessions', 0)} sessão(ões) · "
                f"{summary.get('rate_rows', 0)} com taxa"
            )
        clock.job(lending_job, ok=lending_error is None)

        # 9. Liquidez do papel (F0.11) + relatório com data (P-T).
        liquidity_summary, liquidity_error = _stage(
            "liquidity",
            lambda: _build_and_write_liquidity(
                data_dir, reference_year, sessions, oi_map
            ),
        )
        if liquidity_error is not None:
            failures.append(liquidity_error)
            lines.append(f"liquidez   FALHOU: {liquidity_error.error.message}")
        else:
            summary = liquidity_summary or {}
            universe_raw = summary.get("universe")
            universe = (
                [str(item) for item in universe_raw]
                if isinstance(universe_raw, list)
                else []
            )
            path_value = summary.get("report")
            report_path = Path(path_value) if isinstance(path_value, str) else None
            lines.append(
                f"liquidez   {len(universe)} papel(is) no universo (volume ≥ R$ 5 M) · "
                f"{summary.get('tradable_count', 0)} com grade líquida · "
                f"{summary.get('liquid_days', 0)} dia(s) líquido(s) somados · "
                f"OI de {summary.get('oi_date') or 'nenhuma data'}"
            )
            if report_path is not None:
                lines.append(f"relatório  {report_path}")
        clock.mark("liquidity", ok=liquidity_error is None)

        # 9b-9c. Métricas, OI tardio, contexto, filtros e diário (em série).
        tail = _derived_tail(
            config, service, lake_sessions, last_session, lake_last, client, stamp, clock
        )
        failures.extend(tail.failures)
        lines.extend(tail.lines)
        oi_late_summary = tail.oi_late

        # 10. ingest_state + sidecar de diagnóstico (D3, último erro, RSS).
        try:
            _update_state(
                data_dir,
                stamp,
                fetch=fetch,
                validation=validation,
                counts_by_date=counts_by_date,
                last_session=lake_last,
                model_version=config.model_version,
                prepared_year=reference_year,
            )
        except SourceFailure as exc:
            failures.append(StageFailure("ingest_state", exc.error))
            lines.append(f"estado     FALHOU: {exc.message}")
        clock.mark("ingest_state")

        rss_mib = _rss_peak_mib()
        duration = time.perf_counter() - started
        # `_STATE_LOCK` do load ao save: a coleta de proventos (deste ciclo ou de um
        # anterior, no watch) grava o resultado dela no mesmo arquivo. Os campos de
        # proventos vêm do disco — quem os mantém é a coleta, não o ciclo.
        with _STATE_LOCK:
            previous_state = load_prepare_state(data_dir)
            # preparar um ano fechado não pode apagar o retrato do ano mais novo
            counts_by_market_sidecar = dict(previous_state.counts_by_market)
            if counts_by_market:
                counts_by_market_sidecar[str(reference_year)] = counts_by_market
            universe_sidecar = tuple(universe)
            universe_session_sidecar = lake_last
            if reference_year < lake_last.year and previous_state.universe:
                universe_sidecar = previous_state.universe
                universe_session_sidecar = previous_state.universe_session
            if ca_universe:
                corporate_actions_summary = previous_state.corporate_actions
            stages = list(clock.stages)
            http = http_stats(client)
            if ca_bg is not None and ca_stage_index is not None:
                ca_entry, ca_http = ca_bg.snapshot()
                stages[ca_stage_index] = ca_entry
                http = merge_http_stats(http, ca_http)
            ca_f15 = [
                dict(item)
                for item in previous_state.f15_failures
                if item.get("stage") == "corporate_actions" and ca_universe
            ]
            prepare_state = PrepareState(
                counts_by_market=counts_by_market_sidecar,
                universe=universe_sidecar,
                universe_session=universe_session_sidecar,
                last_error=failures[-1].error.to_dict() if failures else None,
                failures=tuple(failure.to_dict() for failure in failures),
                f15_failures=(
                    *ca_f15,
                    *(failure.to_dict() for failure in f15_failures),
                ),
                rss_peak_mib=rss_mib,
                rates=rates_summary,
                open_interest=oi_summary,
                oi_late=oi_late_summary,
                oi_date=max(oi_map) if oi_map else None,
                earnings=earnings_summary,
                corporate_actions=corporate_actions_summary,
                fx=fx_summary,
                lending=lending_summary,
                liquidity=liquidity_summary,
                cotahist=_cotahist_summary(fetch, validation, reference_year),
                duration_seconds=round(duration, 1),
                stages=tuple(stages),
                http=http,
                shortcut_miss=shortcut_miss,
            )
            try:
                save_prepare_state(data_dir, prepare_state)
            except OSError as exc:  # diagnóstico não derruba o prepare
                lines.append(f"sidecar    não gravado ({exc}); o health fica sem contagens")

        lines.insert(
            0,
            f"prepare {last_session.isoformat()}"
            + (f" · lake até {lake_last.isoformat()}" if lake_last != last_session else "")
            + f" · {duration:.1f}s · "
            f"rss pico {rss_mib:.0f} MiB · "
            f"{len(failures)} falha(s) de fonte",
        )
        return PrepareResult(
            exit_code=0,
            lines=lines,
            failures=failures,
            report_path=report_path,
            universe_count=len(universe),
            background=ca_bg,
            started=started,
            ready_seconds=round(duration, 1),
        )
    finally:
        # Retorno antecipado (arquivo inválido, lake vazio) não espera fonte lenta:
        # os jobs que ainda não começaram são cancelados; os em voo terminam no
        # prazo deles antes de o client fechar. A coleta de proventos tem client
        # próprio e segue; sem reescrita do raw (abortou antes) o finalize lê o
        # lake como está — o `os.replace` da partição é atômico.
        raw_ready.set()
        pool.shutdown(wait=True, cancel_futures=True)
        client.close()


NETWORK_WORKERS = 6
"""Threads das fontes de rede do `prepare` (I/O: o GIL é solto na espera)."""

SOURCE_DEADLINE_S: dict[str, float] = {
    "rates": 120.0,
    "earnings": 180.0,
    "corporate_actions": 600.0,
    "open_interest": 300.0,
    "oi_late": 300.0,
    "trades_bdi": 180.0,
    "macro": 90.0,
    "sector": 90.0,
    "fx": 90.0,
    "lending": 180.0,
}
"""Prazo total (parede) por fonte, valendo para todas as requisições e retries dela.

O `read=120` do client continua por requisição (o export do OI já levou 170 s);
o prazo corta o pior caso de uma fonte travada: o OI ia a 6 × 120 s + 14 s = 734 s
(medido 05/12/2026) e agora para em 300 s. Fontes de uma ou duas requisições
pequenas ficam em 90 s; as de várias requisições (CVM: 6 zips; aluguel: até 21
sessões × 2 tabelas; negócios: blocos de 25 MB) em 180 s; proventos (~258 chamadas
com 1 s de intervalo ≈ 290 s no normal) em 600 s, além de desistir após 3 falhas
seguidas (`MAX_CONSECUTIVE_FAILURES`)."""

PARTIAL_REASONS = frozenset({"metrics_behind", "metrics_stock_behind", "pending_predictions"})
"""Motivos do `shortcut_miss` em que o lake bruto está em dia (mesmo sha, mesmo modelo)
e só falta o que vem depois dele: o ciclo roda o caminho parcial, sem reescrever o ano."""

RETRYABLE_STAGES = frozenset(
    {"rates", "open_interest", "earnings", "metrics", "stock_metrics", "filters", "journal_eval"}
)
"""Falhas do prepare anterior que o caminho parcial re-tenta sem reconstruir o ano.

Falha em `legs`, `strike_events`, `liquidity`, `lake`, `ingest_state` ou `cotahist`
continua forçando o caminho completo (o derivado do ano pode estar incompleto)."""


class _Job:
    """Uma fonte de rede rodando no pool, com prazo e tempo próprios.

    `result()` devolve o valor (ou relança a exceção, como a chamada direta faria)
    e mede quanto a thread principal esperou por ele.
    """

    def __init__(
        self,
        pool: ThreadPoolExecutor,
        client: httpx.Client,
        name: str,
        deadline_s: float,
        action: Callable[[], Any],
    ) -> None:
        self.name = name
        self.seconds: float | None = None
        self.waited = 0.0

        def run() -> Any:
            began = time.perf_counter()
            try:
                with source_deadline(client, deadline_s):
                    return action()
            finally:
                self.seconds = time.perf_counter() - began

        self.future: Future[Any] = pool.submit(run)

    def result(self) -> Any:
        began = time.perf_counter()
        try:
            return self.future.result()
        finally:
            self.waited += time.perf_counter() - began


_STATE_LOCK = threading.RLock()
"""Serializa o ler-alterar-gravar do `prepare_state.json` NESTE processo.

Escrevem nele: o fim de cada ciclo (completo/parcial), o atalho (`_record_aux_failure`,
`_save_oi_late_state`) e a coleta de proventos ao terminar (`_CABackground`), que
pode cair no meio do ciclo seguinte do watch. Cada um relê o arquivo sob o lock
e só troca os próprios campos — nenhum sobrescreve o que o outro gravou."""

_RAW_LOCK = threading.Lock()
"""Reescrita do `raw_cotahist` × finalize dos proventos (que lê ISIN/sessões dele)."""

_CA_LOCK = threading.Lock()
_CA_RUNNING: _CABackground | None = None

CA_LOCK_FILE = ".collect.lock"
"""`flock` em `corporate_actions/`: uma coleta (rede + finalize) por vez entre
processos (`prepare` avulso × `prepare-watch`). Solto quando o processo morre."""

_CA_SKIP_LINES = {
    "collected_today": "proventos  já coletados hoje (1× por dia de parede)",
    "previous_running": (
        "proventos  a coleta do ciclo anterior ainda roda; nenhuma nova neste ciclo"
    ),
    "other_process": "proventos  coleta em andamento em outro processo; nenhuma nova",
}


class _CABackground:
    """Coleta de proventos fora do caminho crítico (thread e client próprios).

    1. rede (`collect_corporate_actions`, 258 emissores × `sleep(1.0)`), em
       paralelo com o resto do ciclo e, no watch, com o ciclo seguinte;
    2. espera a reescrita do `raw_cotahist` do ciclo que a iniciou (`raw_ready`);
    3. finalize (ISIN/`ex_date` pelo lake + merge + escrita) sob `_RAW_LOCK`;
    4. publica no `prepare_state` sob `_STATE_LOCK`: `corporate_actions`
       (`collected_on`, contagens — `None` em falha, como antes), a entrada
       `corporate_actions` de `f15_failures`, a de `stages` e o `http` dela.

    Uma por processo (`_CA_RUNNING`) e uma entre processos (`flock`). A thread
    não é daemon: o interpretador espera por ela antes de sair (não se perde).
    """

    def __init__(
        self,
        data_dir: Path,
        universe: list[str],
        client: httpx.Client,
        stamp: datetime,
        raw_ready: threading.Event,
        lock_handle: Any,
    ) -> None:
        self._data_dir = data_dir
        self._universe = universe
        self._client = client
        self._stamp = stamp
        self._raw_ready = raw_ready
        self._lock_handle = lock_handle
        self._began = time.perf_counter()
        self.started_at = _now().isoformat(timespec="seconds")
        self.summary: dict[str, object] | None = None
        self.failure: StageFailure | None = None
        self.entry: dict[str, object] | None = None
        self.http: dict[str, dict[str, object]] | None = None
        self.line = ""
        self.published = False
        self.done = threading.Event()
        self._timings: dict[str, float] = {}
        self._thread = threading.Thread(target=self._run, name="prepare-ca", daemon=False)

    @classmethod
    def start(
        cls,
        data_dir: Path,
        universe: list[str],
        client_factory: Callable[[], httpx.Client],
        stamp: datetime,
        raw_ready: threading.Event,
    ) -> tuple[_CABackground | None, str | None]:
        """Inicia a coleta, ou `(None, motivo)` quando outra ainda roda."""
        global _CA_RUNNING
        with _CA_LOCK:
            if _CA_RUNNING is not None and not _CA_RUNNING.done.is_set():
                return None, "previous_running"
            handle = _try_ca_lock(data_dir)
            if handle is None:
                return None, "other_process"
            try:
                job = cls(data_dir, universe, client_factory(), stamp, raw_ready, handle)
                job._thread.start()
            except BaseException:
                handle.close()
                raise
            _CA_RUNNING = job
            return job, None

    def wait(self) -> float:
        """Espera a coleta terminar (e publicar); devolve quanto esperou."""
        began = time.perf_counter()
        self.done.wait()
        return time.perf_counter() - began

    def snapshot(self) -> tuple[dict[str, object], dict[str, dict[str, object]] | None]:
        """Entrada de `stages` e `http` para o sidecar do ciclo (chame sob `_STATE_LOCK`)."""
        with _STATE_LOCK:
            if self.published and self.entry is not None:
                return dict(self.entry), self.http
            return self._entry("running"), None

    def _entry(self, outcome: str) -> dict[str, object]:
        entry: dict[str, object] = {
            "stage": "corporate_actions",
            "seconds": round(time.perf_counter() - self._began, 2),
            "outcome": outcome,
            # a principal nunca bloqueia nela antes do "dado pronto"
            "waited": 0.0,
            "parallel": True,
            "background": True,
            "started_at": self.started_at,
        }
        entry.update({key: round(value, 2) for key, value in self._timings.items()})
        return entry

    def _run(self) -> None:
        log = logging.getLogger(__name__)
        try:
            try:
                began = time.perf_counter()
                with source_deadline(self._client, SOURCE_DEADLINE_S["corporate_actions"]):
                    collected = _collect_corporate_actions(self._universe, self._client)
                self._timings["collect_s"] = time.perf_counter() - began
                began = time.perf_counter()
                self._raw_ready.wait()
                with _RAW_LOCK:
                    self._timings["raw_wait_s"] = time.perf_counter() - began
                    began = time.perf_counter()
                    self.summary, self.failure = _stage(
                        "corporate_actions",
                        lambda: _load_corporate_actions(
                            self._data_dir,
                            self._universe,
                            self._client,
                            self._stamp,
                            collected=collected,
                        ),
                    )
                    self._timings["finalize_s"] = time.perf_counter() - began
            except Exception as exc:  # noqa: BLE001 — thread de fundo: vira falha explícita
                log.exception("proventos: coleta em segundo plano falhou")
                self.summary = None
                self.failure = StageFailure(
                    "corporate_actions",
                    SourceError(
                        code="internal_error",
                        message=f"proventos: {type(exc).__name__}: {exc}",
                        hint="bug: veja o log do prepare; a coleta roda de novo no "
                        "próximo caminho completo",
                    ),
                )
            self.http = http_stats(self._client)
            self.line = _ca_line(self.summary, self.failure)
            self._publish()
            log.info("%s (%.1fs)", self.line, time.perf_counter() - self._began)
        finally:
            self._client.close()
            self._lock_handle.close()  # solta o flock
            self.done.set()

    def _publish(self) -> None:
        entry = self._entry("failed" if self.failure is not None else "ok")
        with _STATE_LOCK:
            state = load_prepare_state(self._data_dir)
            if state.cotahist is None and not state.universe:
                logging.getLogger(__name__).warning(
                    "proventos: prepare_state ausente/ilegível; resultado não registrado"
                )
            else:
                f15 = [
                    item for item in state.f15_failures if item.get("stage") != "corporate_actions"
                ]
                if self.failure is not None:
                    f15.insert(0, self.failure.to_dict())
                stages = list(state.stages)
                index = next(
                    (
                        i
                        for i, item in enumerate(stages)
                        if item.get("stage") == "corporate_actions"
                    ),
                    None,
                )
                if index is None:
                    stages.append(entry)
                else:
                    stages[index] = entry
                try:
                    save_prepare_state(
                        self._data_dir,
                        replace(
                            state,
                            corporate_actions=self.summary,
                            f15_failures=tuple(f15),
                            stages=tuple(stages),
                            http=merge_http_stats(state.http, self.http),
                        ),
                    )
                except OSError as exc:  # diagnóstico não derruba o serviço
                    logging.getLogger(__name__).warning(
                        "proventos: sidecar não gravado (%s)", exc
                    )
            self.entry = entry
            self.published = True


def _try_ca_lock(data_dir: Path) -> Any:
    """`flock` exclusivo e não bloqueante da coleta; `None` se outro processo tem."""
    path = Path(data_dir) / CA_TABLE_DIR / CA_LOCK_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


def _ca_in_flight() -> bool:
    with _CA_LOCK:
        return _CA_RUNNING is not None and not _CA_RUNNING.done.is_set()


def _ca_line(summary: Mapping[str, object] | None, failure: StageFailure | None) -> str:
    if failure is not None:
        return f"proventos  FALHOU: {failure.error.message}"
    summary = summary or {}
    labels = summary.get("unknown_labels")
    return (
        f"proventos  {summary.get('rows', 0)} evento(s) declarado(s) · "
        f"{summary.get('isin_unmapped', 0)} ISIN sem par · "
        f"{len(labels) if isinstance(labels, Mapping) else 0} rótulo(s) novo(s)"
        + (
            f" · {summary.get('skipped_issuers')} emissor(es) não tentados"
            if summary.get("skipped_issuers")
            else ""
        )
    )


def _job_result(
    job: _Job, stage: str, on_failure: Callable[[StageFailure], Any]
) -> Any:
    """Resultado de uma fonte que devolve tupla; `SourceFailure` vira a tupla de falha.

    Antes, um `SourceFailure` fora do tratamento interno da fonte (ex.: leitura do
    lake dentro de `_load_trades_bdi`) derrubava o prepare inteiro; agora vira
    falha daquela fonte. Exceção que não é de fonte continua subindo (bug).
    """
    try:
        return job.result()
    except SourceFailure as exc:
        return on_failure(StageFailure(stage, exc.error))


@dataclass(slots=True)
class _TailResult:
    lines: list[str] = field(default_factory=list)
    failures: list[StageFailure] = field(default_factory=list)
    oi_late: dict[str, object] | None = None


def _derived_tail(
    config: Config,
    service: QueryService,
    lake_sessions: list[date],
    rates_session: date,
    lake_last: date,
    client: httpx.Client,
    stamp: datetime,
    clock: StageClock,
) -> _TailResult:
    """9b-9c em série: métricas → OI tardio → contexto → filtros → diário.

    Compartilhado pelo caminho completo e pelo parcial (mesma ordem, mesmas linhas).
    """
    out = _TailResult()
    lines = out.lines

    # 9b. Métricas (F1) das sessões do lake que ainda não têm `metrics_*`:
    #     sem isto o watch atualiza o bruto e a tela continua no dia anterior.
    metrics_summary, metrics_error = _stage(
        "metrics",
        lambda: _run_pending_metrics(config, service, lake_sessions, rates_session, client),
    )
    if metrics_error is not None:
        out.failures.append(metrics_error)
        lines.append(f"metrics    FALHOU: {metrics_error.error.message}")
    else:
        lines.extend(_metrics_lines(metrics_summary or {}))
    clock.mark("metrics", ok=metrics_error is None)

    # 9b2. OI tardio (F18.2): a sessão que já tem métrica e não tem OI pode
    #      ter sido publicada no BDI depois do prepare. Uma sessão por ciclo;
    #      falha aqui não derruba o prepare nem força o rebuild do ano.
    with source_deadline(client, SOURCE_DEADLINE_S["oi_late"]):
        out.oi_late, late_lines = _late_open_interest(
            config, service, lake_sessions, client, stamp
        )
    lines.extend(late_lines)
    clock.mark(
        "oi_late",
        ok=None
        if out.oi_late is None
        else out.oi_late.get("outcome") in ("imported", "not_published"),
    )

    if metrics_error is not None:
        return out

    # 9d. Contexto do papel (F15.10): só com 9b verde. Falha de cálculo vai
    #     para `failures` (não é fonte externa nova).
    stock_summary, stock_error = _stage(
        "stock_metrics",
        lambda: _run_pending_stock_metrics(config, lake_sessions),
    )
    if stock_error is not None:
        out.failures.append(stock_error)
        lines.append(f"stock      FALHOU: {stock_error.error.message}")
    else:
        lines.extend(_stock_metrics_lines(stock_summary or {}))
    clock.mark("stock_metrics", ok=stock_error is None)

    # 9e. Filtros salvos (F19.6): avalia e grava `filter_hit`. Só roda com
    #     métricas verdes; falha global do PostgreSQL vira StageFailure e
    #     filtro individual inválido é isolado no sidecar (não derruba).
    filters_summary, filters_error = _stage(
        "filters", lambda: _evaluate_filters(config, service, lake_last)
    )
    if filters_error is not None:
        out.failures.append(filters_error)
        lines.append(f"filtros    FALHOU: {filters_error.error.message}")
    else:
        lines.extend(_filters_line(filters_summary or {}))
    clock.mark("filters", ok=filters_error is None)

    # 9c. Diário (F7): avalia no primeiro pregão posterior a `evaluate_on`.
    #     Só roda com métricas verdes; falha global do lago não vira `void`.
    journal_summary, journal_error = _stage(
        "journal_eval",
        lambda: evaluate_predictions(service, as_of=lake_last).to_dict(),
    )
    if journal_error is not None:
        out.failures.append(journal_error)
        lines.append(f"diário     FALHOU: {journal_error.error.message}")
    else:
        summary = journal_summary or {}
        lines.append(
            f"diário     {summary.get('evaluated', 0)} avaliação(ões) · "
            f"hit {summary.get('hit', 0)} / miss {summary.get('miss', 0)} / "
            f"void {summary.get('void', 0)} · pending {summary.get('pending', 0)}"
        )
    clock.mark("journal_eval", ok=journal_error is None)
    return out


def _aux_refresh(
    config: Config,
    service: QueryService,
    client: httpx.Client,
    stamp: datetime,
    clock: StageClock,
) -> tuple[list[str], dict[str, StageFailure | None]]:
    """Negócios, agenda e setor no ciclo que não reconstrói o ano (atalho e parcial)."""
    data_dir = config.data_dir
    lines: list[str] = []
    # F18.3: a primeira carga de negócios do BDI é grande (~21 sessões); no
    # atalho ela só roda quando ainda falta sessão.
    with source_deadline(client, SOURCE_DEADLINE_S["trades_bdi"]):
        try:
            _trades, trades_error, trades_lines = _load_trades_bdi(
                data_dir, service, None, client, quiet=True
            )
        except SourceFailure as exc:
            trades_error = StageFailure("trades_bdi", exc.error)
            trades_lines = [f"negócios   FALHOU: {exc.message}"]
    lines.extend(trades_lines)
    clock.mark("trades_bdi", ok=trades_error is None)
    with source_deadline(client, SOURCE_DEADLINE_S["macro"]):
        _macro, macro_error, macro_lines = _refresh_macro(
            config, service.lake_calendar(), client, stamp, quiet=True
        )
    lines.extend(macro_lines)
    clock.mark("macro", ok=macro_error is None)
    # F19.13: o mapa setorial também é atualizado fora do caminho completo (é o
    # caminho normal do watch). O pulo semanal é local — só lê o sidecar.
    with source_deadline(client, SOURCE_DEADLINE_S["sector"]):
        _sector, sector_error, sector_lines = _refresh_sector(config, client, stamp)
    lines.extend(sector_lines)
    clock.mark("sector", ok=sector_error is None)
    return lines, {
        "trades_bdi": trades_error,
        "macro_refresh": macro_error,
        "sector_map": sector_error,
    }


def _run_shortcut(
    config: Config,
    service: QueryService,
    current: date,
    client: httpx.Client,
    stamp: datetime,
    started: float,
) -> PrepareResult:
    """Ciclo "nada novo": só OI tardio, fontes auxiliares e filtros (sem sidecar novo)."""
    data_dir = config.data_dir
    clock = StageClock()
    lines = [
        f"prepare    nada novo: COTAHIST 304 e lake/métricas já em "
        f"{current.isoformat()} ({time.perf_counter() - started:.1f}s)"
    ]
    # F18.2: o OI publica depois do COTAHIST e o atalho acima é o caminho normal
    # do ciclo — a sessão com métrica e sem OI é sondada mesmo sem arquivo novo.
    with source_deadline(client, SOURCE_DEADLINE_S["oi_late"]):
        oi_late_summary, late_lines = _late_open_interest(config, service, None, client, stamp)
    lines.extend(late_lines)
    aux_lines, aux_errors = _aux_refresh(config, service, client, stamp, clock)
    lines.extend(aux_lines)
    # F19.6: o atalho também avalia os filtros — sem este gancho um watch que
    # responde 304 o dia inteiro nunca gravaria `filter_hit`.
    filters_summary, filters_error = _stage(
        "filters",
        lambda: _evaluate_filters(config, service, current),
    )
    if filters_error is not None:
        lines.append(f"filtros    FALHOU: {filters_error.error.message}")
    else:
        lines.extend(_filters_line(filters_summary or {}))
    if oi_late_summary is not None:
        _save_oi_late_state(data_dir, oi_late_summary)
    for stage, error in aux_errors.items():
        _record_aux_failure(data_dir, stage, error)
    return PrepareResult(exit_code=0, lines=lines)


def _partial_session(
    config: Config, fetch: FetchResult, miss: str | None
) -> date | None:
    """Última sessão do lake quando o ciclo pode rodar o caminho parcial; senão `None`.

    Parcial = o COTAHIST não mudou (304, mesmo sha e modelo — `_shortcut_check` já
    conferiu esses antes de chegar aos motivos abaixo) e o que falta é derivado
    (métricas/contexto atrás, previsão pendente) ou fonte re-tentável que falhou.
    """
    if miss is None or fetch.status != "not_modified" or fetch.sha256 is None:
        return None
    if miss.startswith("previous_failures:"):
        stages = {stage for stage in miss.split(":", 1)[1].split(",") if stage}
        if not stages or not stages <= RETRYABLE_STAGES:
            return None
    elif miss not in PARTIAL_REASONS:
        return None
    try:
        state = load_ingest_state(config.data_dir)
    except SourceFailure:
        return None
    return state.last_session


def _run_partial(
    config: Config,
    service: QueryService,
    session: date,
    reference_year: int,
    client: httpx.Client,
    stamp: datetime,
    started: float,
    clock: StageClock,
    miss: str | None,
) -> PrepareResult:
    """Caminho parcial: re-tenta as fontes que falharam e calcula o derivado pendente.

    Não reescreve COTAHIST, legs nem eventos (o sha do arquivo é o mesmo do lake).
    Antes, `metrics_stock` atrás ou uma falha de rates/OI/earnings fazia o watch
    refazer o ano inteiro a cada hora (608,8 s em 05/12/2026).
    """
    data_dir = config.data_dir
    previous = load_prepare_state(data_dir)
    failed = {str(item.get("stage")) for item in previous.failures}
    lines: list[str] = []
    failures: list[StageFailure] = []

    sessions = service.lake_calendar(reference_year) or [session]
    lake_sessions = service.lake_calendar() or sessions
    last_session = sessions[-1]
    lake_last = lake_sessions[-1]

    rates_summary = previous.rates
    if "rates" in failed:
        try:
            with source_deadline(client, SOURCE_DEADLINE_S["rates"]):
                rates = fetch_rates_di(last_session, client=client, data_dir=data_dir)
        except SourceFailure as exc:
            failures.append(StageFailure("rates", exc.error))
            lines.append(f"rates      FALHOU: {exc.message}")
        else:
            if rates.error is not None:
                failures.append(StageFailure("rates", rates.error))
                lines.append(f"rates      FALHOU: {rates.error.message}")
            else:
                rates_summary = {
                    "refdate": last_session.isoformat(),
                    "source": rates.source_final,
                    "nodes": len(rates.points),
                }
                lines.append(
                    f"rates      {rates.source_final} · {len(rates.points)} nós "
                    f"({last_session.isoformat()}) — re-tentativa"
                )
        clock.mark("rates", ok=not any(f.stage == "rates" for f in failures))

    earnings_summary = previous.earnings
    if "earnings" in failed:
        with source_deadline(client, SOURCE_DEADLINE_S["earnings"]):
            summary, error = _stage(
                "earnings",
                lambda: _load_earnings(data_dir, service, reference_year, last_session, client),
            )
        if error is not None:
            failures.append(error)
            lines.append(f"earnings   FALHOU: {error.error.message}")
        else:
            earnings_summary = summary
            lines.append(_earnings_line(summary or {}) + " — re-tentativa")
        clock.mark("earnings", ok=error is None)

    oi_summary = previous.open_interest
    oi_date = previous.oi_date
    liquidity_summary = previous.liquidity
    universe = previous.universe
    universe_session = previous.universe_session
    if "open_interest" in failed:
        with source_deadline(client, SOURCE_DEADLINE_S["open_interest"]):
            try:
                oi_map, oi_summary, oi_error = _load_open_interest(
                    data_dir, service, sessions, client
                )
            except SourceFailure as exc:
                oi_map, oi_error = {}, StageFailure("open_interest", exc.error)
        clock.mark("open_interest", ok=oi_error is None)
        if oi_error is not None:
            failures.append(oi_error)
            lines.append(f"oi         FALHOU: {oi_error.error.message}")
        else:
            lines.append(_oi_line(oi_summary or {}) + " — re-tentativa")
            oi_date = max(oi_map) if oi_map else None
            # O OI entra na liquidez (dias para liquidar): refaz o relatório.
            summary, error = _stage(
                "liquidity",
                lambda: _build_and_write_liquidity(
                    data_dir, reference_year, sessions, oi_map
                ),
            )
            if error is not None:
                failures.append(error)
                lines.append(f"liquidez   FALHOU: {error.error.message}")
            else:
                liquidity_summary = summary
                raw = (summary or {}).get("universe")
                universe = tuple(str(item) for item in raw) if isinstance(raw, list) else ()
                universe_session = lake_last
                lines.append(
                    f"liquidez   {len(universe)} papel(is) no universo · "
                    f"OI de {(summary or {}).get('oi_date') or 'nenhuma data'}"
                )
            clock.mark("liquidity", ok=error is None)

    tail = _derived_tail(
        config, service, lake_sessions, last_session, lake_last, client, stamp, clock
    )
    failures.extend(tail.failures)
    lines.extend(tail.lines)
    aux_lines, aux_errors = _aux_refresh(config, service, client, stamp, clock)
    lines.extend(aux_lines)

    rss_mib = _rss_peak_mib()
    duration = time.perf_counter() - started
    # Relê sob `_STATE_LOCK`: uma coleta de proventos de um ciclo anterior pode ter
    # gravado o resultado dela durante este ciclo (watch).
    with _STATE_LOCK:
        current = load_prepare_state(data_dir)
        f15 = [item for item in current.f15_failures if item.get("stage") not in aux_errors]
        f15.extend(error.to_dict() for error in aux_errors.values() if error is not None)
        stages = list(clock.stages)
        if _ca_in_flight():  # a coleta que ainda roda continua visível no health
            stages.extend(
                item
                for item in current.stages
                if item.get("stage") == "corporate_actions" and item.get("outcome") == "running"
            )
        state = replace(
            current,
            failures=tuple(failure.to_dict() for failure in failures),
            last_error=failures[-1].error.to_dict() if failures else None,
            f15_failures=tuple(f15),
            rates=rates_summary,
            earnings=earnings_summary,
            open_interest=oi_summary,
            oi_date=oi_date,
            liquidity=liquidity_summary,
            universe=tuple(universe),
            universe_session=universe_session,
            oi_late=tail.oi_late if tail.oi_late is not None else current.oi_late,
            rss_peak_mib=rss_mib,
            duration_seconds=round(duration, 1),
            stages=tuple(stages),
            http=http_stats(client),
            shortcut_miss=miss,
        )
        try:
            save_prepare_state(data_dir, state)
        except OSError as exc:  # diagnóstico não derruba o prepare
            lines.append(f"sidecar    não gravado ({exc}); o health fica sem contagens")
    lines.insert(
        0,
        f"prepare {lake_last.isoformat()} · parcial ({miss}): COTAHIST 304, lake bruto "
        f"em dia · {duration:.1f}s · rss pico {rss_mib:.0f} MiB · "
        f"{len(failures)} falha(s) de fonte",
    )
    return PrepareResult(exit_code=0, lines=lines, failures=failures)


def _stage(
    name: str, action: Callable[[], dict[str, object]]
) -> tuple[dict[str, object] | None, StageFailure | None]:
    """Executa um estágio derivado; falha vira `StageFailure`, nunca exceção."""
    try:
        return action(), None
    except SourceFailure as exc:
        return None, StageFailure(name, exc.error)
    except ValueError as exc:  # contrato de função (ex.: kind inválido)
        return None, StageFailure(
            name,
            SourceError(
                code="bad_data",
                message=f"{name}: valor inesperado no dado: {exc}",
                hint="rode `b3o prepare` de novo; se persistir, é bug de contrato",
            ),
        )


def _cotahist_line(
    fetch: FetchResult,
    validation: ValidationReport,
    stats: Any,
    counts_by_market: Mapping[str, int],
) -> str:
    """Linha do resumo do COTAHIST: status, linhas, trailer e descartados por mercado."""
    skipped = validation.bad_width_count + validation.bad_numeric_count
    discarded = {
        market: count for market, count in counts_by_market.items() if market not in KEPT_MARKETS
    }
    status = "304 not modified" if fetch.status == "not_modified" else "baixado"
    parts = [
        f"cotahist   {status} · {stats.rows} linhas no lake · trailer "
        f"{validation.trailer_total} ({'ok' if validation.count_match else 'divergente'})",
    ]
    if discarded:
        detail = ", ".join(f"{market}={count}" for market, count in sorted(discarded.items()))
        parts.append(f"descartados por mercado: {detail}")
    if skipped:
        parts.append(
            f"puladas: largura={validation.bad_width_count} "
            f"numérico={validation.bad_numeric_count}"
        )
    return " · ".join(parts)


def _legs_line(summary: Mapping[str, object]) -> str:
    return (
        f"legs       {summary.get('rows', 0)} linha(s) · "
        f"{summary.get('series', 0)} série(s) · {summary.get('legs', 0)} leg(s)"
    )


def _events_line(summary: Mapping[str, object]) -> str:
    by_kind = summary.get("by_kind") or {}
    detail = ", ".join(f"{kind}={count}" for kind, count in sorted(by_kind.items()))
    return (
        f"eventos    {summary.get('rows', 0)} evento(s) de strike"
        + (f" ({detail})" if detail else "")
    )


def _earnings_line(summary: Mapping[str, object]) -> str:
    return (
        f"earnings   {summary.get('rows', 0)} data(s) · "
        f"{summary.get('actual', 0)} actual / {summary.get('estimated', 0)} estimated · "
        f"{summary.get('tickers', 0)} papel(éis)"
    )


def _oi_line(summary: Mapping[str, object]) -> str:
    return (
        f"oi         {summary.get('with_data', 0)} data(s) com dado · "
        f"{summary.get('without_data', 0)} sem dado · "
        f"{summary.get('errors', 0)} erro(s)"
    )


# --------------------------------------------------------------------------- #
# Estágios do prepare
# --------------------------------------------------------------------------- #


def _count_dates(rows: Iterable[CotahistRow], by_date: Counter[date]) -> Iterator[CotahistRow]:
    """Repassa as linhas contando por `refdate` (o trailer conta registros, não datas)."""
    for row in rows:
        by_date[row.refdate] += 1
        yield row


LEGS_SCHEMA = pa.schema(
    [
        pa.field("leg_id", pa.string(), nullable=False),
        pa.field("ticker", pa.string(), nullable=False),
        pa.field("maturity", pa.date32(), nullable=False),
        pa.field("side", pa.string(), nullable=False),
        pa.field("style", pa.string(), nullable=True),
        pa.field("refdate", pa.date32(), nullable=False),
        pa.field("leg_index", pa.int32(), nullable=False),
        pa.field("strike", pa.int64(), nullable=False),
        pa.field("distribution_id", pa.string(), nullable=False),
        pa.field("flags", pa.list_(pa.string()), nullable=False),
    ]
)
"""Schema de `data/legs/year=YYYY/part-0.parquet` (espelha `derive.legs.LegRow`)."""

STRIKE_EVENTS_SCHEMA = pa.schema(
    [
        pa.field("underlying", pa.string(), nullable=False),
        pa.field("date", pa.date32(), nullable=False),
        pa.field("kind", pa.string(), nullable=False),
        pa.field("delta_strike", pa.int64(), nullable=True),
        pa.field("factor", pa.float64(), nullable=True),
        pa.field("n_series", pa.int32(), nullable=False),
        pa.field("ambiguous", pa.bool_(), nullable=False),
    ]
)
"""Schema de `data/strike_events/year=YYYY/part-0.parquet`."""


def _write_legs(data_dir: Path, year: int) -> dict[str, object]:
    """Grava a tabela de legs do ano em streaming, contando séries e legs sem set."""
    target = data_dir / "legs" / f"year={year:04d}" / "part-0.parquet"
    counters = {"rows": 0, "series": 0, "legs": 0}
    state: dict[str, object] = {"series": None, "leg": None}

    def batches() -> Iterator[list[dict[str, object]]]:
        batch: list[dict[str, object]] = []
        for leg in build_legs(read_cotahist_years(data_dir, [year])):
            key = (leg.ticker, leg.maturity)
            if key != state["series"]:
                counters["series"] += 1
                state["series"] = key
            leg_key = (key, leg.leg_index)
            if leg_key != state["leg"]:
                counters["legs"] += 1
                state["leg"] = leg_key
            counters["rows"] += 1
            batch.append(
                {
                    "leg_id": leg.leg_id,
                    "ticker": leg.ticker,
                    "maturity": leg.maturity,
                    "side": leg.side,
                    "style": leg.style,
                    "refdate": leg.refdate,
                    "leg_index": leg.leg_index,
                    "strike": leg.strike,
                    "distribution_id": leg.distribution_id,
                    "flags": list(leg.flags),
                }
            )
            if len(batch) >= PARTITION_BATCH_ROWS:
                yield batch
                batch = []
        if batch:
            yield batch

    written = _write_batches(target, LEGS_SCHEMA, batches())
    return {
        "rows": written,
        "series": counters["series"],
        "legs": counters["legs"],
        "path": str(target),
    }


def _write_strike_events(data_dir: Path, year: int) -> dict[str, object]:
    """Grava os eventos de ajuste de strike do ano (classificação do §6.6).

    Lê o lake de novo (13,7 s) de propósito: alimentar legs e eventos com uma
    leitura só deixava os dois acumuladores vivos juntos e subia o pico de RSS de
    ~1,98 para ~2,45 GiB (medido 05/12/2026), sem ganho de parede — com a rede em
    paralelo o caminho crítico é a coleta de proventos, não a CPU.
    """
    target = data_dir / "strike_events" / f"year={year:04d}" / "part-0.parquet"
    events = classify_strike_events(read_cotahist_years(data_dir, [year]))
    by_kind = Counter(event.kind for event in events)
    payload = [
        {
            "underlying": event.underlying,
            "date": event.date,
            "kind": event.kind,
            "delta_strike": event.delta_strike,
            "factor": event.factor,
            "n_series": event.n_series,
            "ambiguous": event.ambiguous,
        }
        for event in events
    ]
    # Zero eventos é a verdade de um ano sem ajuste de strike: partição vazia vale.
    rows = _write_batches(target, STRIKE_EVENTS_SCHEMA, _chunks(payload), allow_empty=True)
    return {"rows": rows, "by_kind": dict(sorted(by_kind.items())), "path": str(target)}


def _chunks(payload: list[dict[str, object]]) -> Iterator[list[dict[str, object]]]:
    """Fatia uma lista já materializada em lotes de escrita."""
    for start in range(0, len(payload), PARTITION_BATCH_ROWS):
        yield payload[start : start + PARTITION_BATCH_ROWS]


def _write_batches(
    target: Path,
    schema: pa.Schema,
    batches: Iterable[list[dict[str, object]]],
    *,
    allow_empty: bool = False,
) -> int:
    """Escreve lotes num Parquet e publica com `fsutil.replace_file` (padrão B1).

    `store/lake.py` só expõe o escritor do COTAHIST, então a escrita das tabelas
    derivadas mora aqui (registrado no relatório do C1): mesma disciplina —
    staging em `data_dir/tmp/`, contagem conferida, troca atômica, sem sobra.

    `allow_empty=True` só para tabela cujo vazio é a verdade (eventos de ajuste
    de um ano sem ajuste): partição de legs vazia continua sendo erro, porque
    significaria que o lake perdeu as opções.
    """
    root = target.parents[2]
    tmp_dir = root / "tmp" / f"partition-{uuid.uuid4().hex[:12]}"
    tmp_path = tmp_dir / "part-0.parquet"
    written = 0
    try:
        tmp_dir.mkdir(parents=True)
        with open(tmp_path, "wb") as handle:
            with pq.ParquetWriter(handle, schema, compression="snappy") as writer:
                for batch in batches:
                    writer.write_batch(pa.RecordBatch.from_pylist(batch, schema=schema))
                    written += len(batch)
        if written == 0 and not allow_empty:
            raise SourceFailure(
                SourceError(
                    code="bad_data",
                    message=f"nenhuma linha para {target}; a partição vazia apagaria o dado bom",
                    hint="confira o recorte do lake (a escrita é abortada de propósito)",
                )
            )
        stored = pq.ParquetFile(tmp_path).metadata.num_rows
        if stored != written:
            raise SourceFailure(
                SourceError(
                    code="bad_data",
                    message=f"Parquet de {target} com {stored} linhas, consumidas {written}",
                    hint="escrita truncada: disco cheio ou falha do pyarrow; partição intacta",
                )
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        replace_file(tmp_path, target)
    except OSError as exc:
        raise SourceFailure(
            SourceError(
                code="storage_error",
                message=f"falha de disco ao gravar {target}: {exc}",
                hint="confira espaço/permissão do volume de dados do container (B3_DATA_DIR)",
            )
        ) from exc
    finally:
        _remove_tree(tmp_dir)
    return written


def _remove_tree(path: Path) -> None:
    """Remove o staging best-effort (sem mascarar o erro original)."""
    for child in path.glob("*"):
        try:
            child.unlink()
        except OSError:  # pragma: no cover - limpeza best-effort
            pass
    try:
        path.rmdir()
    except OSError:  # pragma: no cover - limpeza best-effort
        pass


def _load_earnings(
    data_dir: Path,
    service: QueryService,
    year: int,
    last_session: date,
    client: httpx.Client,
    fetched: EarningsFetchResult | None = None,
) -> dict[str, object]:
    """Baixa ITR/DFP/FCA do ano corrente **e do anterior** e grava o calendário.

    `fetched` vem pronto quando o download rodou em paralelo com a reescrita do
    lake (ele só toca `data/cvm`); a montagem lê o lake e fica depois dela.
    """
    if fetched is None:
        fetched = _fetch_earnings(data_dir, year, client)
    if fetched.failures:
        first = fetched.errors[0]
        raise SourceFailure(
            SourceError(
                code=first.code,
                message=(
                    f"{len(fetched.failures)} download(s) da CVM falharam; "
                    f"primeiro: {first.message}"
                ),
                hint=first.hint,
            )
        )
    tickers = service.spot_tickers(year)
    rows = build_earnings(
        fetched.paths("itr"),
        fetched.paths("dfp"),
        fetched.paths("fca"),
        tickers,
        last_session,
    )
    if rows:
        write_earnings(rows, data_dir)
    actual = sum(1 for row in rows if row.kind == "actual")
    return {
        "rows": len(rows),
        "actual": actual,
        "estimated": len(rows) - actual,
        "tickers": len({row.ticker for row in rows}),
        "years": [year - 1, year],
    }


def _fetch_earnings(data_dir: Path, year: int, client: httpx.Client) -> EarningsFetchResult:
    """Só a rede do calendário de resultados (cache `data/cvm`; não lê o lake)."""
    return fetch_earnings((year, year - 1), data_dir / "cvm", client=client)


def _collect_corporate_actions(universe: list[str], client: httpx.Client) -> CACollected:
    """Só a rede dos proventos (pode rodar junto com a reescrita do lake)."""
    issuers = sorted({ticker[:4] for ticker in universe if ticker != "IBOV11"})
    return collect_corporate_actions(issuers, client=client)


def _load_corporate_actions(
    data_dir: Path,
    universe: list[str],
    client: httpx.Client,
    stamp: datetime,
    collected: CACollected | None = None,
) -> dict[str, object]:
    """Coleta proventos declarados dos emissores do universo (F15.3).

    A resolução de ISIN/`ex_date` lê o COTAHIST do lake: com `collected` vindo da
    fase de rede em paralelo, esta parte roda depois da reescrita do ano.
    """
    if collected is None:
        collected = _collect_corporate_actions(universe, client)
    result = finalize_corporate_actions(collected, data_dir)
    if result.errors and not result.rows:
        first = result.errors[0]
        raise SourceFailure(
            SourceError(
                code=first.code,
                message=f"{len(result.errors)} emissor(es) falharam; primeiro: {first.message}",
                hint=first.hint,
            )
        )
    return {
        "collected_on": stamp.date().isoformat(),
        "rows": len(result.rows),
        "errors": len(result.errors),
        "skipped_issuers": result.skipped,
        "unknown_labels": result.unknown_labels,
        "isin_unmapped": result.isin_unmapped,
        "unknown_factor_convention": result.unknown_factor_convention,
    }


def _load_fx(
    data_dir: Path,
    lake_sessions: list[date],
    client: httpx.Client,
) -> dict[str, object]:
    """Baixa a PTAX do intervalo inteiro do lake (uma chamada ao SGS)."""
    result = fetch_fx(lake_sessions, client=client, data_dir=data_dir)
    if result.errors:
        first = result.errors[0]
        raise SourceFailure(
            SourceError(code=first.code, message=first.message, hint=first.hint)
        )
    return {
        "rows": result.rows,
        "points": result.points,
        "first": result.first.isoformat() if result.first else None,
        "last": result.last.isoformat() if result.last else None,
    }


def _load_lending(
    data_dir: Path,
    lake_sessions: list[date],
    client: httpx.Client,
) -> dict[str, object]:
    """Baixa as sessões da janela D-21 que ainda não estão em `lending`."""
    done = {row["refdate"] for row in read_lending(data_dir) if row.get("refdate")}
    window = lake_sessions[-21:]
    pending = [day for day in window if day not in done]
    if not pending:
        return {"rows": 0, "sessions": 0, "rate_rows": 0, "errors": 0}
    rows = 0
    rate_rows = 0
    errors = 0
    for day in pending:
        result = fetch_lending(day, client=client, data_dir=data_dir)
        rows += result.rows
        rate_rows += result.balances
        errors += len(result.errors)
        if result.errors and not result.rows:
            first = result.errors[0]
            raise SourceFailure(
                SourceError(code=first.code, message=first.message, hint=first.hint)
            )
    return {
        "rows": rows,
        "sessions": len(pending),
        "rate_rows": rate_rows,
        "errors": errors,
    }


def _load_open_interest(
    data_dir: Path,
    service: QueryService,
    sessions: list[date],
    client: httpx.Client,
) -> tuple[dict[date, dict[str, int]], dict[str, object], StageFailure | None]:
    """Baixa a janela de OI que falta, lê a partição e devolve `{data: {ticker: total_qty}}`.

    A fonte guarda 20 sessões; o prepare pede as últimas 10 do lake. Data já
    gravada não é re-baixada (o OI do dia não muda), exceto a mais recente, que
    pode ter sido publicada depois do último prepare. Data sem dado publicado fica
    simplesmente sem OI (`oi_unavailable`) — P-N, não é erro.
    """
    wanted = sessions[-OI_WINDOW_SESSIONS:]
    try:
        existing = set(service.open_interest_dates())
    except SourceFailure:
        existing = set()  # nunca baixado: baixa a janela toda
    to_fetch = [day for day in wanted if day not in existing or day == wanted[-1]]

    errors: list[SourceError] = []
    with_data: list[date] = []
    without_data: list[date] = []
    if to_fetch:
        window = fetch_open_interest_window(to_fetch, client=client, data_dir=data_dir)
        errors.extend(window.errors)
        with_data = list(window.dates_with_data)
        without_data = list(window.dates_without_data)

    try:
        oi_map = service.open_interest_totals(wanted)
    except SourceFailure as exc:
        # A leitura da partição falhou: engolir silenciosamente viraria "sem OI"
        # (zero mentiroso no health). Registra o erro e deixa o mapa vazio — o
        # consumidor ainda cai em oi_unavailable, mas a falha aparece no sidecar.
        errors.append(exc.error)
        oi_map = {}

    summary = {
        "requested": [day.isoformat() for day in sorted(set(wanted))],
        "fetched": [day.isoformat() for day in to_fetch],
        "with_data": len(with_data),
        "without_data": len(without_data),
        "errors": len(errors),
        "dates": [day.isoformat() for day in sorted(oi_map)],
    }
    error = StageFailure("open_interest", errors[0]) if errors else None
    return oi_map, summary, error


def _load_trades_bdi(
    data_dir: Path,
    service: QueryService,
    sessions: list[date] | None,
    client: httpx.Client,
    *,
    quiet: bool = False,
) -> tuple[dict[str, object], StageFailure | None, list[str]]:
    """Negócios sem truncamento do BDI (`trades_bdi`, F18.3, contrato §3.2).

    Preenche as sessões da janela D-21 que ainda não têm linha, em blocos de até
    `TRADES_BDI_CHUNK` sessões **do calendário** (o export aceita intervalo; um
    bloco não atravessa uma lacuna grande da lista de faltantes — datas esparsas
    viram blocos próprios). A primeira carga pega as 21 sessões disponíveis; daí
    em diante só a sessão nova falta. Falha fica em `f15_failures` (fonte
    auxiliar): não derruba o prepare nem força o rebuild do ano.
    """
    calendar = list(sessions) if sessions is not None else service.lake_calendar()
    window = calendar[-TRADES_BDI_SESSIONS:]
    known = set(service.trades_bdi_dates())
    missing = [day for day in window if day not in known]
    summary: dict[str, object] = {
        "window": len(window),
        "missing": len(missing),
        "fetched": [],
        "with_data": 0,
        "without_data": 0,
        "rows": 0,
    }
    if not missing:
        line = (
            []
            if quiet
            else [
                f"negócios   em dia ({len(known & set(window))} sessão(ões) do BDI "
                f"na janela de {len(window)})"
            ]
        )
        return summary, None, line

    index = {day: position for position, day in enumerate(calendar)}
    chunks: list[list[date]] = []
    current: list[date] = []
    for day in missing:
        if current and index[day] - index[current[-1]] > TRADES_BDI_CHUNK:
            chunks.append(current)
            current = []
        current.append(day)
    if current:
        chunks.append(current)

    rows = 0
    with_data = 0
    without_data = 0
    fetched: list[str] = []
    for chunk in chunks:
        result = fetch_trades_bdi(chunk, client=client, data_dir=data_dir)
        if result.error is not None:
            summary["fetched"] = fetched
            summary["rows"] = rows
            return summary, StageFailure("trades_bdi", result.error), [
                f"negócios   FALHOU: {result.error.message}"
            ]
        rows += len(result.rows)
        with_data += len(result.dates_with_data)
        without_data += len(result.dates_without_data)
        fetched.extend(day.isoformat() for day in result.dates_with_data)

    summary.update(
        {
            "fetched": fetched,
            "with_data": with_data,
            "without_data": without_data,
            "rows": rows,
        }
    )
    detail = f"negócios   {with_data} sessão(ões) do BDI · {rows} ticker(s)"
    if without_data:
        detail += f" · {without_data} sem dado (fica pendente)"
    return summary, None, [detail]


def _late_open_interest(
    config: Config,
    service: QueryService,
    sessions: list[date] | None,
    client: httpx.Client,
    stamp: datetime,
) -> tuple[dict[str, object] | None, list[str]]:
    """Sessão com métrica e sem OI: sonda o BDI e, se publicado, importa e recalcula.

    F18.2 (`docs/contratos/f18.md` §3.1, ADR-105). Uma sessão por ciclo — a mais
    recente da fila —, sempre dentro da janela D-21 e **nunca** por data forçada
    do calendário: a sessão é a que o lake diz ter métrica e não ter OI.

    `pageCount > 0` é a única prova de publicação (o status do capítulo é
    informativo e `Republished` não é ausência). Publicado → importa pelo **mesmo
    importador do prepare** (`fetch_open_interest`) e roda `metrics --date` **uma
    vez**; o recálculo é idempotente e só o que depende do OI muda (F16).
    `pageCount = 0`, `Nenhum resultado` ou falha de rede → nada muda no ciclo e a
    sessão continua pendente (P-N) — falha aqui não entra em `failures` porque
    não pode forçar o watch a reconstruir o ano a cada hora.

    Devolve o resumo da checagem (vai para o sidecar e para o `health`) e as
    linhas de log do ciclo (a prova do reparo automático).
    """
    try:
        pending = service.oi_pending_session(sessions)
    except SourceFailure as exc:
        return None, [f"oi tardio  não avaliado: {exc.code}: {exc.message}"]
    if pending is None:
        return None, []

    status: BdiChapterStatus = chapter_status(pending, client=client)
    probe = probe_table_rows(pending, client=client)
    summary: dict[str, object] = {
        "session": pending.isoformat(),
        "checked_at": stamp.isoformat(timespec="seconds"),
        "page_count": probe.rows,
        "status": status.status,
        "errata": status.errata,
        "last_update": status.last_update,
        "outcome": None,
        "error": probe.error.to_dict() if probe.error is not None else None,
        "status_error": status.error.to_dict() if status.error is not None else None,
    }
    where = pending.isoformat()

    if probe.error is not None:
        summary["outcome"] = "probe_error"
        return summary, [
            f"oi tardio  {where}: sondagem falhou ({probe.error.code}): "
            f"{probe.error.message} — sessão pendente"
        ]
    if not probe.published:
        summary["outcome"] = "not_published"
        label = status.as_text() or "status indisponível"
        return summary, [
            f"oi tardio  {where}: BDI sem dado publicado (status {label}) — sessão pendente"
        ]

    result = fetch_open_interest(pending, client=client, data_dir=config.data_dir)
    if result.error is not None or not result.available:
        error = result.error
        summary["outcome"] = "import_error"
        summary["error"] = (
            error.to_dict()
            if error is not None
            else {
                "code": "oi_unavailable",
                "message": f"página 1 do BDI com {probe.rows} linha(s) e o CSV sem dado",
                "hint": "confira o export em https://arquivos.b3.com.br/bdi/tabelas",
            }
        )
        detail = error.message if error is not None else "export sem linhas"
        return summary, [f"oi tardio  {where}: OI publicado mas a importação falhou: {detail}"]

    # Regra 6 do AGENTS: não gravar sessão de outro modelo no histórico.
    try:
        versions = {
            row.model_version
            for row in service.metrics_underlying_rows(start=pending, end=pending)
        }
    except SourceFailure as exc:
        summary["outcome"] = "metrics_error"
        summary["error"] = exc.error.to_dict()
        return summary, [
            f"oi tardio  {where}: OI importado, mas a versão do modelo não pôde ser "
            f"conferida: {exc.code}: {exc.message}"
        ]
    if versions and versions != {config.model_version}:
        summary["outcome"] = "model_version_mismatch"
        return summary, [
            f"oi tardio  {where}: OI importado, mas metrics não recalculada "
            f"(model_version {sorted(versions)} no lake × {config.model_version} no "
            "config) — rode `b3o metrics --backfill`"
        ]

    try:
        metrics = run_metrics(config, dates=[pending], backfill=False)
    except SourceFailure as exc:
        summary["outcome"] = "metrics_error"
        summary["error"] = exc.error.to_dict()
        return summary, [
            f"oi tardio  {where}: OI importado, mas o recálculo de metrics falhou: "
            f"{exc.code}: {exc.message}"
        ]

    summary["outcome"] = "imported"
    summary["metrics_series"] = metrics.series
    summary["metrics_underlying"] = metrics.underlyings
    label = status.as_text() or "status indisponível"
    return summary, [
        f"oi tardio  {where}: BDI publicado ({probe.rows} linha(s), status {label}) — "
        f"OI importado ({len(result.rows)} série(s)) e metrics recalculada "
        f"({metrics.underlyings} papel(is))"
    ]


def _refresh_macro(
    config: Config,
    sessions: list[date],
    client: httpx.Client,
    stamp: datetime,
    *,
    quiet: bool = False,
) -> tuple[dict[str, object] | None, StageFailure | None, list[str]]:
    """Agenda macro do lake: IPCA/FOMC, no máximo 1×/dia (F18.4, contrato §3.3).

    O YAML vive em `<data_dir>/macro_calendar.yaml` (semente da imagem copiada na
    primeira vez) e o refresh **só acrescenta** datas lidas de fonte oficial. O
    estado `macro_refresh_state.json` marca o dia: os ciclos seguintes não fazem
    rede. Falha é auxiliar (`f15_failures`), nunca derruba o prepare; a agenda que
    estava continua valendo.
    """
    if not sessions:
        return None, None, []
    try:
        result = refresh_macro_calendar(
            config.data_dir,
            today=stamp.date(),
            session=sessions[-1],
            lake_start=sessions[0],
            client=client,
        )
    except (OSError, ValueError) as exc:
        failure = StageFailure(
            "macro_refresh",
            SourceError(
                code="storage_error",
                message=f"agenda macro não atualizada: {exc}",
                hint="confira o volume do lake (B3_DATA_DIR) e a semente da imagem",
            ),
        )
        return None, failure, [f"agenda     FALHOU: {exc}"]

    summary: dict[str, object] = {
        "skipped": result.skipped,
        "applied": result.applied,
        "added": [{"date": day.isoformat(), "kind": kind} for day, kind in result.added],
        "valid_until": result.valid_until.isoformat() if result.valid_until else None,
        "sources": result.sources,
    }
    if result.skipped:
        return summary, None, [] if quiet else ["agenda     já atualizada hoje"]
    if result.error is not None:
        return summary, StageFailure("macro_refresh", result.error), [
            f"agenda     FALHOU: {result.error.message}"
        ]
    ipca = (result.sources.get("ibge") or {}).get("status", "?")
    fomc = (result.sources.get("fed") or {}).get("status", "?")
    valid = result.valid_until.isoformat() if result.valid_until else "—"
    line = (
        f"agenda     {len(result.added)} data(s) nova(s) · IPCA {ipca} · FOMC {fomc} · "
        f"valid_until {valid}"
    )
    return summary, None, [line]


def _refresh_sector(
    config: Config,
    client: httpx.Client,
    stamp: datetime,
) -> tuple[dict[str, object] | None, StageFailure | None, list[str]]:
    """Mapa papel→setor da B3: retrato semanal, no máximo 1 tentativa/dia (F19.13).

    Roda nos **dois** caminhos do watch (atalho "nada novo" e prepare normal): o
    atalho é o caminho comum de um lake que responde 304 por dias, e sem o gancho
    ali a classificação nunca seria buscada (lição da F18.4). O pulo é local
    (`sector_refresh_state.json`, ~1 KB) — semanal por `fetched_on`, com no
    máximo uma tentativa por dia de parede. Falha é auxiliar (`f15_failures`),
    nunca derruba o prepare nem apaga o mapa anterior; a fonte é oficial e a
    coleta foi autorizada pelo dono em 03/12/2026 (ADR-111).

    A linha `setor ...` sai **também** no pulo: é a prova de que o gancho rodou
    no ciclo que responde 304 (o caminho normal do watch).
    """
    try:
        result = refresh_sector_map(
            config.data_dir, today=stamp.date(), client=client
        )
    except (OSError, ValueError) as exc:
        failure = StageFailure(
            "sector_map",
            SourceError(
                code="storage_error",
                message=f"mapa setorial não atualizado: {exc}",
                hint="confira o volume do lake (B3_DATA_DIR) e rode scripts/sector_refresh.py",
            ),
        )
        return None, failure, [f"setor      FALHOU: {exc}"]

    report = result.report
    summary: dict[str, object] = {
        "skipped": result.skipped,
        "applied": result.applied,
        "snapshot_on": result.snapshot_on.isoformat() if result.snapshot_on else None,
        "snapshot_source": result.snapshot_source,
        "codes": report.codes if report else 0,
        "sectors": report.sectors if report else 0,
        "source": result.source,
    }
    if result.skipped:
        snapshot = summary["snapshot_on"] or "—"
        return summary, None, [f"setor      mapa já atualizado (snapshot {snapshot})"]
    if result.error is not None:
        return summary, StageFailure("sector_map", result.error), [
            f"setor      FALHOU: {result.error.message}"
        ]
    sha = str(result.source.get("sha256") or "")[:8]
    snapshot = summary["snapshot_on"] or "—"
    line = (
        f"setor      {summary['codes']} códigos · {summary['sectors']} setores · "
        f"snapshot {snapshot} · sha {sha}"
    )
    if report is not None and (report.header_rows or report.blocks):
        line += f" · {report.blocks} bloco(s) · {report.header_rows} cabeçalho(s)"
    return summary, None, [line]


def _filters_fingerprint(records: Iterable[SavedFilterRecord]) -> str:
    """Impressão digital dos filtros ativos: id, versão e carimbo de criação."""
    parts = sorted(
        f"{record.id}|{record.version}|{record.created_at.isoformat()}"
        for record in records
    )
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def _save_filter_state(data_dir: Path, state: Mapping[str, object]) -> Path:
    """Grava o sidecar da avaliação de filtros (`filter_eval_state.json`)."""
    target = filter_state_path(data_dir)
    _write_text_atomic(
        target,
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    return target


def _filters_line(summary: Mapping[str, object]) -> list[str]:
    """Linha do resumo do estágio `filtros` (formato fixo do contrato §7.1)."""
    session = summary.get("session") or "—"
    saved = int(summary.get("filters") or 0)
    if not saved:
        return [f"filtros    nenhum filtro salvo · sessão {session}"]
    if summary.get("cached"):
        return [
            f"filtros    {saved} filtro(s) · já avaliados nesta sessão · sessão {session}"
        ]
    inserted = int(summary.get("inserted") or 0)
    line = (
        f"filtros    {saved} filtro(s) · {inserted} linha(s) em filter_hit · "
        f"sessão {session}"
    )
    skipped = summary.get("skipped") or []
    if isinstance(skipped, list) and skipped:
        line += f" · {len(skipped)} pulado(s)"
    return [line]


def _evaluate_filters(
    config: Config, service: QueryService, session: date
) -> dict[str, object]:
    """Avalia os filtros salvos na sessão e grava `filter_hit` (F19.6, ADR-107).

    Idempotente por dois caminhos: o sidecar (sessão + `saved_fingerprint` + sem
    falhas) evita repagar `screen_bundle` no ciclo de hora em hora, e o índice
    único + `ON CONFLICT DO NOTHING` do `filter_hit` evita linha repetida quando
    o filtro muda (a versão nova entra, a antiga não é apagada).

    Filtro que não parseia ou que depende de `metrics_stock` ausente é **pulado
    e registrado** no sidecar — nunca vira "zero acertos", e não derruba o
    prepare (só falha global do PostgreSQL vira `StageFailure`).
    """
    records = service.journal.list_filters()
    data_dir = config.data_dir
    summary: dict[str, object] = {
        "session": session.isoformat(),
        "filters": len(records),
        "hits": 0,
        "inserted": 0,
        "skipped": [],
        "cached": False,
    }
    if not records:
        _save_filter_state(
            data_dir,
            {
                "session": session.isoformat(),
                "evaluated_at": _now().isoformat(),
                "filters": [],
                "hits": 0,
                "inserted": 0,
                "skipped": [],
                "flags": [],
                "failures": [],
                "saved_fingerprint": _filters_fingerprint([]),
            },
        )
        return summary
    fingerprint = _filters_fingerprint(records)
    state = load_filter_state(data_dir)
    if (
        state is not None
        and state.get("session") == session.isoformat()
        and state.get("saved_fingerprint") == fingerprint
        and not state.get("failures")
    ):
        summary["cached"] = True
        summary["hits"] = state.get("hits") or 0
        summary["skipped"] = list(state.get("skipped") or [])
        return summary

    last_stock, _versions = metrics_stock_state(data_dir)
    stock_missing = last_stock is None or last_stock < session
    skipped: list[dict[str, object]] = []
    usable = []
    for record in records:
        try:
            conditions = parse_definition(record.definition)
        except FilterDefinitionError as exc:
            skipped.append(
                {
                    "id": record.id,
                    "name": record.name,
                    "version": record.version,
                    "reason": "bad_definition",
                    "message": exc.message,
                }
            )
            continue
        if stock_missing and "stock" in needed_groups(conditions):
            skipped.append(
                {
                    "id": record.id,
                    "name": record.name,
                    "version": record.version,
                    "reason": "stock_metrics_missing",
                }
            )
            continue
        usable.append(record)

    results = service.filter_matches_many(usable, session, direction="bought")
    matched_by_filter: list[dict[str, object]] = []
    hits: list[FilterHitRecord] = []
    flags: set[str] = set()
    for result in results:
        matched_by_filter.append(
            {
                "id": result.filter.id,
                "name": result.filter.name,
                "version": result.filter.version,
                "level": result.level,
                "matched": result.total,
            }
        )
        # `no_match` é resposta do `matches`, não disponibilidade: no sidecar ele
        # viraria ruído no `health` (todo filtro sem acerto no dia o acenderia).
        flags.update(flag for flag in result.flags if flag != "no_match")
        for row in result.rows:
            underlying = str(row["underlying"])
            if result.level == "underlying":
                hits.append(
                    FilterHitRecord(
                        filter_id=result.filter.id,
                        filter_version=result.filter.version,
                        session=session,
                        level="underlying",
                        underlying=underlying,
                        subject=underlying,
                    )
                )
                continue
            ticker = str(row["ticker"])
            maturity = date.fromisoformat(str(row["maturity"]))
            hits.append(
                FilterHitRecord(
                    filter_id=result.filter.id,
                    filter_version=result.filter.version,
                    session=session,
                    level="series",
                    underlying=underlying,
                    series_ticker=ticker,
                    maturity=maturity,
                    subject=f"{ticker}|{maturity.isoformat()}",
                )
            )
    inserted = service.journal.record_filter_hits(hits)[1]
    _save_filter_state(
        data_dir,
        {
            "session": session.isoformat(),
            "evaluated_at": _now().isoformat(),
            "filters": matched_by_filter,
            "hits": len(hits),
            "inserted": inserted,
            "skipped": skipped,
            "flags": sorted(flags),
            "failures": [],
            "saved_fingerprint": fingerprint,
        },
    )
    summary["hits"] = len(hits)
    summary["inserted"] = inserted
    summary["skipped"] = skipped
    summary["flags"] = sorted(flags)
    return summary


def _record_aux_failure(data_dir: Path, stage: str, failure: StageFailure | None) -> None:
    """Atualiza um estágio auxiliar em `f15_failures` no ciclo que pula a reconstrução.

    O atalho do watch não monta o `PrepareState` inteiro; sem isto uma falha da
    fonte auxiliar (`trades_bdi`, `macro_refresh`) não apareceria no `health`.
    Remove a entrada antiga do estágio e grava a atual — ou nenhuma, quando ele
    voltou a funcionar. As outras fontes de `f15_failures` são preservadas.
    """
    with _STATE_LOCK:
        previous = load_prepare_state(data_dir)
        if previous.cotahist is None and not previous.universe:
            return
        rest = tuple(item for item in previous.f15_failures if item.get("stage") != stage)
        wanted = rest if failure is None else (*rest, failure.to_dict())
        if tuple(previous.f15_failures) == wanted:
            return
        try:
            save_prepare_state(data_dir, replace(previous, f15_failures=wanted))
        except OSError as exc:  # diagnóstico não derruba o serviço
            logging.getLogger(__name__).warning(
                "%s: sidecar não gravado (%s); o health fica sem a falha", stage, exc
            )


def _save_oi_late_state(data_dir: Path, summary: dict[str, object]) -> None:
    """Grava o resumo do OI tardio no sidecar sem reescrever o resto do ciclo.

    O ciclo que pula a reconstrução (COTAHIST 304) não monta o `PrepareState`
    inteiro; sem isto o `health` não teria o `oi_bdi_status` (informativo) da
    checagem. Só grava quando o conteúdo informativo mudou — o sidecar está na
    chave do cache do `health` e não pode ser reescrito à toa a cada hora.
    """
    with _STATE_LOCK:
        previous = load_prepare_state(data_dir)
        if _oi_late_signature(previous.oi_late) == _oi_late_signature(summary):
            return
        if previous.cotahist is None and not previous.universe:
            # Sidecar ausente/ilegível (o `load_prepare_state` devolve o default):
            # reescrever aqui apagaria o diagnóstico de contagens do último prepare.
            logging.getLogger(__name__).warning(
                "oi tardio: prepare_state ausente/ilegível; status do BDI não registrado"
            )
            return
        try:
            save_prepare_state(data_dir, replace(previous, oi_late=summary))
        except OSError as exc:  # diagnóstico não derruba o serviço
            logging.getLogger(__name__).warning(
                "oi tardio: sidecar não gravado (%s); o health fica sem o status do BDI", exc
            )


def _oi_late_signature(summary: object) -> tuple[object, ...] | None:
    """Campos informativos do resumo (sem `checked_at`), para evitar reescrita."""
    if not isinstance(summary, Mapping):
        return None
    keys = ("session", "status", "errata", "last_update", "outcome", "page_count")
    error = summary.get("error")
    status_error = summary.get("status_error")
    return (
        *[summary.get(key) for key in keys],
        error.get("code") if isinstance(error, Mapping) else error,
        status_error.get("code") if isinstance(status_error, Mapping) else status_error,
    )


def _build_and_write_liquidity(
    data_dir: Path,
    year: int,
    sessions: list[date],
    oi_map: Mapping[date, Mapping[str, int]],
) -> dict[str, object]:
    """Lê o recorte recente do lake, calcula a liquidez e escreve o relatório (P-T)."""
    window = sessions[-LIQUIDITY_SESSIONS:]
    cutoff = window[0]
    # Filtro no Parquet (row groups por `refdate`): 25 sessões, não o ano inteiro.
    recorte = read_cotahist_years(data_dir, [year], start=cutoff)
    rows = build_liquidity(recorte, oi_map)
    last_session = sessions[-1]
    report = render_report(
        rows,
        last_session=last_session,
        first_session=cutoff,
        sessions=len(window),
        oi_date=max(oi_map) if oi_map else None,
    )
    target = data_dir / "out" / f"relatorio-liquidez-{last_session.isoformat()}.md"
    _write_text_atomic(target, report)
    universe = [row.underlying for row in rows if row.in_universe]
    tradable = [row.underlying for row in rows if row.liquid_days_20d > 0]
    return {
        "report": str(target),
        "universe": universe,
        "universe_count": len(universe),
        "tradable": tradable,
        "tradable_count": len(tradable),
        "sessions": len(window),
        "papeis": len(rows),
        "liquid_days": sum(row.liquid_days_20d for row in rows),
        "oi_date": max(oi_map).isoformat() if oi_map else None,
    }


def _run_pending_metrics(
    config: Config,
    service: QueryService,
    lake_sessions: list[date],
    rates_session: date,
    client: httpx.Client,
) -> dict[str, object]:
    """Calcula `metrics_*` só das sessões do lake posteriores à última já calculada.

    Incremental de propósito: o backfill inteiro custa ~26 min e é decisão
    explícita (`b3o metrics --backfill`). Recusa — com falha explícita, que o
    `health` acusa — quando `metrics_*` nunca rodou ou quando o histórico tem
    outro `model_version`: gravar o dia novo num histórico de outro modelo
    misturaria modelos no rank (regra 6 do AGENTS).
    """
    rows = service.metrics_underlying_rows()
    if not rows:
        raise SourceFailure(
            SourceError(
                code="metrics_missing",
                message="metrics_underlying vazio: o prepare só calcula sessões novas",
                hint="rode `b3o metrics --backfill` uma vez (~26 min para 3 anos)",
            )
        )
    versions = {row.model_version for row in rows}
    if versions != {config.model_version}:
        raise SourceFailure(
            SourceError(
                code="model_version_mismatch",
                message=(
                    f"histórico com model_version {sorted(versions)} e config com "
                    f"{config.model_version}: o dia novo misturaria modelos"
                ),
                hint="rode `b3o metrics --backfill` para recalcular o histórico inteiro",
            )
        )
    last_done = max(row.refdate for row in rows)
    pending = [day for day in lake_sessions if day > last_done]
    if not pending:
        return {"last_done": last_done.isoformat(), "pending": 0}

    # A curva da última sessão já veio no estágio de rates; sessões de recuperação
    # (o watch perdeu dias) sem curva buscam a sua — sem ela a IV sai `no_rates`.
    rate_errors: list[str] = []
    for day in pending:
        if day == rates_session or service.rates_curve(day):
            continue
        try:
            result = fetch_rates_di(day, client=client, data_dir=config.data_dir)
        except SourceFailure as exc:
            rate_errors.append(f"{day.isoformat()}: {exc.message}")
            continue
        if result.error is not None:
            rate_errors.append(f"{day.isoformat()}: {result.error.message}")

    summary = run_metrics(config, dates=pending, backfill=True)
    return {
        "last_done": last_done.isoformat(),
        "pending": len(pending),
        "render": summary.render(),
        "rate_errors": rate_errors,
    }


def _run_pending_stock_metrics(
    config: Config,
    lake_sessions: list[date],
) -> dict[str, object]:
    """Calcula `metrics_stock` só das sessões posteriores à última já gravada.

    Mesma regra do `_run_pending_metrics` (contrato §9.4): tabela vazia →
    `stock_metrics_missing`; versão diferente → `stock_version_mismatch`; senão
    calcula as sessões `> max(refdate)`. O incremental faz **merge** por data (não
    substitui a partição), então o histórico anterior é preservado.
    """
    last_done, versions = metrics_stock_state(config.data_dir)
    if last_done is None:
        raise SourceFailure(
            SourceError(
                code="stock_metrics_missing",
                message="metrics_stock vazio: o prepare só calcula sessões novas",
                hint="rode `b3o stock-metrics --backfill` uma vez",
            )
        )
    if versions != {STOCK_VERSION}:
        raise SourceFailure(
            SourceError(
                code="stock_version_mismatch",
                message=(
                    f"metrics_stock com stock_version {sorted(versions)} e código com "
                    f"{STOCK_VERSION}: o dia novo misturaria versões"
                ),
                hint="rode `b3o stock-metrics --backfill` para recalcular o histórico",
            )
        )
    pending = [day for day in lake_sessions if day > last_done]
    if not pending:
        return {"last_done": last_done.isoformat(), "pending": 0}
    summary = run_stock_metrics(config, dates=pending, backfill=False)
    return {
        "last_done": last_done.isoformat(),
        "pending": len(pending),
        "render": summary.render(),
    }


def _stock_metrics_lines(summary: Mapping[str, object]) -> list[str]:
    if not summary.get("pending"):
        return [
            f"stock      em dia (última sessão calculada {summary.get('last_done')})"
        ]
    rendered = summary.get("render")
    return [str(line) for line in rendered] if isinstance(rendered, list) else []


def _metrics_lines(summary: Mapping[str, object]) -> list[str]:
    """Resumo do estágio de métricas no formato de uma tela (P-G)."""
    if not summary.get("pending"):
        return [f"metrics    em dia (última sessão calculada {summary.get('last_done')})"]
    rendered = summary.get("render")
    # a 1ª linha do render já começa com "metrics"; as demais (flags/erros) recuam
    lines = (
        [str(line) if i == 0 else f"           {line}" for i, line in enumerate(rendered)]
        if isinstance(rendered, list)
        else []
    )
    rate_errors = summary.get("rate_errors")
    if isinstance(rate_errors, list) and rate_errors:
        lines.append(f"metrics    curva DI indisponível em {len(rate_errors)} sessão(ões)")
    return lines


def _write_text_atomic(target: Path, text: str) -> None:
    """Texto atômico: staging no MESMO diretório do alvo e `fsutil.replace_file`.

    O staging em `data_dir/tmp/` morava no volume nomeado (`/data`) enquanto os
    relatórios vão para `/data/out`, que é bind mount separado (ADR-072): o
    `os.replace` entre os dois virava `EXDEV` (Invalid cross-device link) e
    derrubava o `prepare` inteiro no estágio de liquidez — antes das métricas, o
    que deixava a tela sem número. O temporário fica no diretório do alvo para
    garantir o mesmo sistema de arquivos; no bind do Windows o replace sobre
    arquivo existente ainda usa o fallback (unlink + rename) do `replace_file`.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}-{uuid.uuid4().hex[:12]}.part")
    try:
        tmp.write_text(text, encoding="utf-8")
        replace_file(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _update_state(
    data_dir: Path,
    stamp: datetime,
    *,
    fetch: FetchResult | None,
    validation: ValidationReport | None,
    counts_by_date: Mapping[date, int],
    last_session: date,
    model_version: int,
    prepared_year: int,
) -> None:
    """Atualiza `ingest_state.json` com o que este prepare viu (P-C/ADR-007).

    **`prepare --year` honesto (§4.4):**

    - `last_session` é a **maior data do lake inteiro** (todos os anos), não a do
      ano preparado — preparar 2025 depois de 2026 não pode rejuvenescer o state;
    - `counts_by_date` é **mesclado**: as datas de `prepared_year` são
      substituídas (a partição do ano é reconstruída, então data que sumiu do
      arquivo tem que sumir da contagem) e as dos outros anos ficam intactas;
    - `trailer_total`/`etag`/`last_modified`/`sha256`/`skipped_lines` descrevem
      **o arquivo do ano preparado** e só são gravados quando ele é o mais novo
      do lake (`prepared_year >= last_session.year`); caso contrário, o retrato
      do arquivo corrente ficaria apontando para um ano fechado.
    """
    current = load_ingest_state(data_dir)
    changes: dict[str, object] = {
        "updated_at": stamp,
        "last_session": last_session,
        "model_version": model_version,
    }
    if prepared_year >= last_session.year:
        if fetch is not None and fetch.status != "error":
            changes.update(
                etag=fetch.etag,
                last_modified=fetch.last_modified,
                sha256=fetch.sha256,
            )
        if validation is not None:
            changes.update(
                trailer_total=validation.trailer_total,
                skipped_lines=skipped_lines_from_report(validation),
            )
    merged = {
        day: count for day, count in current.counts_by_date.items() if day.year != prepared_year
    }
    merged.update(counts_by_date)
    if merged:
        changes["counts_by_date"] = merged
        changes["replace_counts"] = True
    update_ingest_state(data_dir, **changes)  # type: ignore[arg-type]



def _cotahist_summary(
    fetch: FetchResult | None, validation: ValidationReport | None, year: int
) -> dict[str, object] | None:
    """`{year, status, etag, sha256, trailer_total, lines}` para o sidecar."""
    if fetch is None:
        return None
    return {
        "year": year,
        "status": fetch.status,
        "etag": fetch.etag,
        "sha256": fetch.sha256,
        "trailer_total": validation.trailer_total if validation is not None else None,
        "lines": validation.line_count if validation is not None else None,
    }


def _rss_peak_mib() -> float:
    """Pico de RSS do processo em MiB (`ru_maxrss` é KiB no Linux)."""
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(usage / 1024.0, 1)


# --------------------------------------------------------------------------- #
# Log
# --------------------------------------------------------------------------- #


class _JsonFormatter(logging.Formatter):
    """Log em JSON, uma linha por evento (P-F)."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, _TZ).isoformat(timespec="seconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str) -> None:
    """Configura o logging da borda (JSON; nível do `config.yaml`)."""
    handler = logging.StreamHandler()
    handler.setFormatter(_JsonFormatter())
    logging.basicConfig(level=level.upper(), handlers=[handler], force=True)


# --------------------------------------------------------------------------- #
# Comandos
# --------------------------------------------------------------------------- #


@app.callback()
def root() -> None:
    """b3o — Opções B3.

    Toda métrica é calculada em Python sobre dados EOD; nenhum número nasce de LLM.
    A data de referência vem sempre do arquivo baixado, nunca do relógio.
    """


@app.command()
def prepare(
    config: Annotated[
        Path, typer.Option("--config", help="caminho do config.yaml (chaves planas, P-B)")
    ] = DEFAULT_CONFIG_PATH,
    year: Annotated[
        int | None,
        typer.Option("--year", help="ano do COTAHIST (default: ano corrente do calendário)"),
    ] = None,
    watch: Annotated[
        bool,
        typer.Option(
            "--watch",
            help="roda agora e repete a cada --interval minutos; pula se nada mudou",
        ),
    ] = False,
    interval: Annotated[
        int,
        typer.Option("--interval", min=1, help="minutos entre ciclos do --watch"),
    ] = WATCH_INTERVAL_MINUTES,
) -> None:
    """Baixa as fontes, valida, reconstrói o lake e deriva o essencial."""
    if not watch:
        raise typer.Exit(code=_run_once(config, year, wait_background=True))

    while True:
        # um ciclo que explode não pode matar o watch: registra e tenta de novo
        try:
            code = _run_once(config, year, skip_unchanged=True)
        except Exception:  # noqa: BLE001 — borda do laço de serviço
            logging.getLogger(__name__).exception("prepare-watch: ciclo falhou")
            code = 1
        typer.echo(
            f"prepare-watch: exit {code}; próxima verificação em {interval} min "
            f"({(_now() + timedelta(minutes=interval)).isoformat(timespec='minutes')})"
        )
        time.sleep(interval * 60)


def _run_once(
    config_path: Path,
    year: int | None,
    *,
    skip_unchanged: bool = False,
    wait_background: bool = False,
) -> int:
    """Um ciclo do prepare; devolve o código de saída (0 = ok).

    `wait_background` (o `prepare` avulso): depois do resumo — dado já gravado —
    espera a coleta de proventos e imprime o resultado dela e o tempo até o fim.
    O watch não espera: o ciclo seguinte vê a coleta em andamento e não abre outra.
    """
    try:
        config = load_config(config_path)
    except SourceFailure as exc:
        typer.secho(f"config     {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        return 1
    configure_logging(config.log_level)
    result = run_prepare(config, year=year, skip_unchanged=skip_unchanged)
    for line in result.lines:
        typer.echo(line)
    if result.failures:
        typer.echo("")
        typer.echo("fontes com falha (o prepare seguiu; o health acusa):")
        for failure in result.failures:
            typer.echo(
                f"  - {failure.stage}: {failure.error.code} — {failure.error.message}"
            )
            typer.echo(f"    dica: {failure.error.hint}")
    job = result.background
    if wait_background and job is not None:
        ready = result.ready_seconds
        typer.echo("")
        typer.echo(
            "proventos  dado pronto"
            + (f" em {ready:.1f}s" if ready is not None else "")
            + "; esperando a coleta de proventos terminar…"
        )
        waited = job.wait()
        typer.echo(job.line)
        typer.echo(
            f"prepare    fim em {time.perf_counter() - result.started:.1f}s "
            f"(dado pronto em {ready if ready is not None else '?'}s; "
            f"{waited:.1f}s esperando a coleta depois disso)"
        )
    return result.exit_code


@app.command()
def evaluate(
    config: Annotated[
        Path, typer.Option("--config", help="caminho do config.yaml (chaves planas, P-B)")
    ] = DEFAULT_CONFIG_PATH,
    session: Annotated[
        str | None,
        typer.Option("--date", help="sessão limite do lote (default: última do lake)"),
    ] = None,
) -> None:
    """Avalia previsões pendentes no primeiro pregão posterior a `evaluate_on`."""
    try:
        settings = load_config(config)
    except SourceFailure as exc:
        typer.secho(f"config     {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc
    cutoff = None
    if session is not None:
        try:
            cutoff = date.fromisoformat(session)
        except ValueError as exc:
            typer.secho("diário     --date inválido: use AAAA-MM-DD", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1) from exc
    configure_logging(settings.log_level)
    try:
        result = evaluate_predictions(QueryService(settings.data_dir), as_of=cutoff)
    except SourceFailure as exc:
        typer.secho(f"diário     {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(json.dumps(result.to_dict(), ensure_ascii=False, sort_keys=True))


@app.command()
def health(
    config: Annotated[
        Path, typer.Option("--config", help="caminho do config.yaml (chaves planas, P-B)")
    ] = DEFAULT_CONFIG_PATH,
) -> None:
    """Saúde do lake: última sessão, idade, contagens, fontes, último erro."""
    try:
        settings = load_config(config)
    except SourceFailure as exc:
        typer.secho(f"config     {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc

    payload = QueryService(settings.data_dir).health().to_dict()
    # relógio só como carimbo informativo na borda (ADR-010); a idade vem do lake
    payload["now_wall_clock_informative"] = _now().isoformat(timespec="seconds")
    typer.echo(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


@app.command()
def rates(
    backfill: Annotated[
        bool,
        typer.Option(
            "--backfill",
            help="preenche a Selic plana em toda sessão do lake que não tem curva",
        ),
    ] = False,
    config: Annotated[
        Path, typer.Option("--config", help="caminho do config.yaml (chaves planas, P-B)")
    ] = DEFAULT_CONFIG_PATH,
) -> None:
    """Preenche o histórico de taxa com a Selic plana do SGS 11 (uma chamada)."""
    if not backfill:
        typer.echo("rates: use --backfill (o lote é o único modo; a curva PRE vem do prepare)")
        raise typer.Exit(code=2)

    try:
        settings = load_config(config)
    except SourceFailure as exc:
        typer.secho(f"config     {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc
    configure_logging(settings.log_level)

    service = QueryService(settings.data_dir)
    try:
        sessions = service.lake_calendar()
    except SourceFailure as exc:
        typer.secho(f"lake       {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc
    if not sessions:
        typer.echo(f"rates      lake vazio em {settings.data_dir}; rode `b3o prepare` antes")
        raise typer.Exit(code=1)

    client = build_client()
    try:
        summary = backfill_selic_flat(sessions, client=client, data_dir=settings.data_dir)
    except SourceFailure as exc:
        typer.secho(f"rates      {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        client.close()

    used = sorted({float(value) for value in summary["selic_pct"].values()})  # type: ignore[union-attr]
    if len(used) > 1:
        several = f"{used[0]:.6f}-{used[-1]:.6f}% a.d."
    elif used:
        several = f"{used[0]:.6f}% a.d."
    else:
        several = ""
    detail = (
        f"{len(used)} valor(es), {several}"
        if used
        else "nada gravado (todas as sessões já têm curva)"
    )
    typer.echo(
        f"rates      {summary['source']} · {summary['sessions']} sessão(ões) no lake · "
        f"{summary['written']} gravada(s) · {summary['skipped_existing']} já com curva · "
        f"Selic {detail}"
    )
    errors = summary["errors"]
    if errors:
        typer.echo(f"           {len(errors)} erro(s): {errors}")  # type: ignore[arg-type]
        raise typer.Exit(code=1)


@app.command()
def metrics(
    config: Annotated[
        Path, typer.Option("--config", help="caminho do config.yaml (chaves planas, P-B)")
    ] = DEFAULT_CONFIG_PATH,
    date_: Annotated[
        date | None,
        typer.Option("--date", help="recalcula só esta sessão (merge na partição)"),
    ] = None,
    backfill: Annotated[
        bool,
        typer.Option("--backfill", help="recalcula o intervalo do lake em ordem crescente"),
    ] = False,
    from_: Annotated[
        date | None, typer.Option("--from", help="primeira sessão do --backfill")
    ] = None,
    to: Annotated[
        date | None, typer.Option("--to", help="última sessão do --backfill")
    ] = None,
) -> None:
    """Calcula `metrics_series` e `metrics_underlying` (IV, gregas, ATM, VRP, classe).

    `--date AAAA-MM-DD` recalcula **só** aquela sessão e faz merge na partição;
    `--backfill` percorre o intervalo em ordem crescente (a janela de 252 sessões
    do z/percentil usa só o passado). Resumo de uma tela (P-G); exit ≠ 0 só em
    falha estrutural (sem lake, partição ausente, data sem sessão).
    """
    try:
        settings = load_config(config)
    except SourceFailure as exc:
        typer.secho(f"config     {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc
    configure_logging(settings.log_level)

    if date_ is None and not backfill:
        typer.echo("metrics: use --date AAAA-MM-DD ou --backfill [--from/--to]")
        raise typer.Exit(code=2)

    service = QueryService(settings.data_dir)
    try:
        lake = service.lake_calendar()
    except SourceFailure as exc:
        typer.secho(f"lake       {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc
    if not lake:
        typer.echo(
            f"metrics    lake vazio em {settings.data_dir}; rode `b3o prepare` antes"
        )
        raise typer.Exit(code=1)

    if date_ is not None:
        dates: list[date] = [date_]
    else:
        start = from_ or lake[0]
        end = to or lake[-1]
        dates = [day for day in lake if start <= day <= end]
        if not dates:
            typer.echo(
                f"metrics    nenhuma sessão do lake no intervalo {start}→{end} "
                f"(lake: {lake[0]}→{lake[-1]})"
            )
            raise typer.Exit(code=1)

    try:
        summary = run_metrics(settings, dates=dates, backfill=backfill)
    except SourceFailure as exc:
        typer.secho(f"metrics    {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc

    for line in summary.render():
        typer.echo(line)
    if summary.series_sha256:
        typer.echo(
            f"partição   metrics_series sha256 {summary.series_sha256[:12]}… · "
            f"metrics_underlying sha256 {summary.underlying_sha256[:12]}…"
        )
    if summary.term_sha256:
        typer.echo(
            f"partição   metrics_term {summary.terms} vencimento(s) · "
            f"sha256 {summary.term_sha256[:12]}…"
        )


@app.command()
def stock_metrics(
    config: Annotated[
        Path, typer.Option("--config", help="caminho do config.yaml (chaves planas, P-B)")
    ] = DEFAULT_CONFIG_PATH,
    date_: Annotated[
        date | None,
        typer.Option("--date", help="recalcula só esta sessão (merge na partição)"),
    ] = None,
    backfill: Annotated[
        bool,
        typer.Option("--backfill", help="recalcula o intervalo do lake em ordem crescente"),
    ] = False,
    from_: Annotated[
        date | None, typer.Option("--from", help="primeira sessão do --backfill")
    ] = None,
    to: Annotated[
        date | None, typer.Option("--to", help="última sessão do --backfill")
    ] = None,
) -> None:
    """Calcula `metrics_stock` (F15): preço ajustado, indicadores, beta, proventos.

    `--date` recalcula **só** aquela sessão e faz merge; `--backfill` percorre o
    intervalo inteiro (com o `prepare-watch` parado). `STOCK_VERSION` é própria
    da F15 e não mexe em `model_version`. Exit ≠ 0 só em falha estrutural.
    """
    try:
        settings = load_config(config)
    except SourceFailure as exc:
        typer.secho(f"config     {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc
    configure_logging(settings.log_level)

    if date_ is None and not backfill:
        typer.echo("stock-metrics: use --date AAAA-MM-DD ou --backfill [--from/--to]")
        raise typer.Exit(code=2)

    service = QueryService(settings.data_dir)
    try:
        lake = service.lake_calendar()
    except SourceFailure as exc:
        typer.secho(f"lake       {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc
    if not lake:
        typer.echo("stock-metrics: lake vazio; rode `b3o prepare` antes")
        raise typer.Exit(code=1)

    if date_ is not None:
        dates: list[date] = [date_]
    else:
        start = from_ or lake[0]
        end = to or lake[-1]
        dates = [day for day in lake if start <= day <= end]
        if not dates:
            typer.echo(
                f"stock-metrics: nenhuma sessão do lake em {start}→{end} "
                f"(lake: {lake[0]}→{lake[-1]})"
            )
            raise typer.Exit(code=1)

    try:
        summary = run_stock_metrics(settings, dates=dates, backfill=backfill)
    except SourceFailure as exc:
        typer.secho(
            f"stock      {exc.code}: {exc.message}", fg=typer.colors.RED, err=True
        )
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc

    for line in summary.render():
        typer.echo(line)
    write = summary.write or {}
    if write.get("path"):
        typer.echo(f"partição   {write.get('path')} · {write.get('rows')} linha(s)")


@app.command()
def screen(
    config: Annotated[
        Path, typer.Option("--config", help="caminho do config.yaml (chaves planas, P-B)")
    ] = DEFAULT_CONFIG_PATH,
    date_: Annotated[
        date | None,
        typer.Option("--date", help="sessão do lake (default: a última do lake)"),
    ] = None,
    max_rows: Annotated[
        int,
        typer.Option(
            "--max-rows",
            help="linhas na tabela do terminal (0 = todas; default 20)",
        ),
    ] = 20,
) -> None:
    """Painel descritivo do universo líquido (F2): tabela, fichas e relatório.

    Lê o que o `b3o metrics` já gravou (`metrics_underlying`/`metrics_series`),
    a liquidez por volume e o calendário de resultados; **não** calcula métrica
    nem lê `signal_class` (ADR-024). A ordem é alfabética e o terminal mostra as
    primeiras `--max-rows` linhas; o relatório `data/out/screen-AAAA-MM-DD.md`
    é sempre completo. Data sem sessão no lake sai com erro explícito (exit 1).
    """
    try:
        settings = load_config(config)
    except SourceFailure as exc:
        typer.secho(f"config     {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc
    configure_logging(settings.log_level)

    if max_rows < 0:
        typer.echo("screen: --max-rows precisa ser >= 0 (0 = todas)")
        raise typer.Exit(code=2)

    service = QueryService(settings.data_dir)
    try:
        bundle = service.screen_bundle(date_)
    except SourceFailure as exc:
        typer.secho(f"screen     {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc

    summary = aggregate_screen(
        bundle.rows,
        session=bundle.session,
        model_version=bundle.model_version,
        outside_universe=bundle.outside_universe,
        earnings_coverage_start=bundle.earnings_coverage_start,
        coverage=bundle.coverage,
    )
    for line in render_screen_summary(
        summary, bundle.rows, max_rows=None if max_rows == 0 else max_rows
    ):
        typer.echo(line)

    target = settings.data_dir / "out" / f"screen-{bundle.session.isoformat()}.md"
    _write_text_atomic(target, render_screen_markdown(summary, bundle.rows))
    typer.echo(f"relatório  {target}")


@app.command()
def backtest(
    config: Annotated[
        Path, typer.Option("--config", help="caminho do config.yaml (chaves planas, P-B)")
    ] = DEFAULT_CONFIG_PATH,
    from_: Annotated[
        date | None, typer.Option("--from", help="primeira sessão do período")
    ] = None,
    to: Annotated[
        date | None, typer.Option("--to", help="última sessão do período")
    ] = None,
) -> None:
    """Backtest das classes de sinal (F1b, o portão): `edge = iv_atm_30d − rv_fwd20`.

    Lê `metrics_underlying` (classe gravada, sem recalcular), resolve a RV das 20
    sessões seguintes e agrega por classe/papel/recorte. Imprime o resumo de uma
    tela e grava `data/out/backtest.md`. Os critérios do portão são pré-registrados
    (contrato onda-fg §2): o comando preenche o veredito, **não decide** seguir/parar.
    """
    try:
        settings = load_config(config)
    except SourceFailure as exc:
        typer.secho(f"config     {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc
    configure_logging(settings.log_level)

    try:
        run = run_backtest(settings, start=from_, end=to, commit=_resolve_commit())
    except SourceFailure as exc:
        typer.secho(f"backtest   {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc

    for line in run.summary:
        typer.echo(line)
    target = settings.data_dir / "out" / "backtest.md"
    _write_text_atomic(target, run.markdown)
    typer.echo(f"relatório  {target}")


@app.command()
def filter_history(
    config: Annotated[
        Path, typer.Option("--config", help="caminho do config.yaml (chaves planas, P-B)")
    ] = DEFAULT_CONFIG_PATH,
    filter_id: Annotated[
        str, typer.Option("--filter", help="id do filtro salvo (GET /api/filters)")
    ] = ...,
    prereg: Annotated[
        Path,
        typer.Option("--prereg", help="arquivo de pré-registro commitado (bloco de máquina)"),
    ] = ...,
    prereg_commit: Annotated[
        str | None,
        typer.Option("--prereg-commit", help="sha do commit do pré-registro (prova no aceite)"),
    ] = None,
    prereg_committed_at: Annotated[
        str | None,
        typer.Option(
            "--prereg-committed-at",
            help="data ISO do commit do pré-registro (não pode ser futura)",
        ),
    ] = None,
    trails_dir: Annotated[
        Path | None,
        typer.Option(
            "--trails-dir",
            help="diretório das trilhas (default: <data>/out/f19-c-<última sessão>)",
        ),
    ] = None,
) -> None:
    """Histórico condicional do filtro: distribuição passada, não previsão (F19.7–F19.9).

    Lê o filtro do PostgreSQL por **id + versão do pré-registro**, confere a
    definição canônica e mede as três estruturas fixas em 2024-2025 (desenvolvimento)
    e 2026, com a base incondicional ao lado. Não conta acerto, não ordena filtros
    nem estruturas e não grava no lake: o JSON agregado vai para `data/out/` e as
    trilhas completas para o diretório de auditoria.
    """
    try:
        settings = load_config(config)
    except SourceFailure as exc:
        typer.secho(f"config     {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc
    configure_logging(settings.log_level)

    try:
        service = QueryService(settings.data_dir)
        result = run_filter_history(
            settings,
            service,
            filter_id=filter_id,
            prereg_path=prereg,
            prereg_commit=prereg_commit,
            prereg_committed_at=prereg_committed_at,
            trails_dir=trails_dir,
        )
    except SourceFailure as exc:
        typer.secho(
            f"histórico  {exc.code}: {exc.message}", fg=typer.colors.RED, err=True
        )
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc

    for line in result.summary:
        typer.echo(line)


@app.command()
def struct(
    config: Annotated[
        Path, typer.Option("--config", help="caminho do config.yaml (chaves planas, P-B)")
    ] = DEFAULT_CONFIG_PATH,
    underlying: Annotated[
        str | None,
        typer.Option("--underlying", help="ticker do papel (omitido: sai das opções)"),
    ] = None,
    date_: Annotated[
        date | None,
        typer.Option("--date", help="sessão do lake (default: a última do lake)"),
    ] = None,
    leg: Annotated[
        list[str] | None,
        typer.Option(
            "--leg",
            help="perna como kind:ticker:side:quantity (repita por perna; "
            "quantity em ações, ex.: option:PETRL44:short:100)",
        ),
    ] = None,
    capital: Annotated[
        float | None,
        typer.Option("--capital", help="orçamento em R$ (opcional; não é margem)"),
    ] = None,
    scenarios: Annotated[
        bool,
        typer.Option("--scenarios/--no-scenarios", help="grade de cenários (default: sim)"),
    ] = True,
    liquid_only: Annotated[
        bool,
        typer.Option(
            "--liquid-only/--no-liquid-only",
            help="gate de liquidez §6.9 (default: só informa; com --liquid-only "
            "perna de opção ilíquida é erro no_executable_legs)",
        ),
    ] = False,
    json_out: Annotated[
        bool, typer.Option("--json", help="imprime o envelope JSON em vez do resumo")
    ] = False,
) -> None:
    """Avalia a estrutura dada (F4): payoff, breakevens, capital, gregas e cenários.

    **Cálculo, não gravação**: não cria posição nem journal (F6). Não sugere,
    compara nem ordena estruturas (ADR-023/024/028) — só devolve os números da
    estrutura especificada, com a sessão e o `model_version`. Usa o **mesmo**
    `payloads.structure_payload` do HTTP/MCP, então o número não divergência
    entre bordas. Data sem sessão e perna inválida saem com erro explícito (exit 1).

    Fase D: o bloco `executability` sai em **todo** resultado (liquidez por perna,
    motivo quando fora da §6.9, financeiro pedido × volume da sessão — proxy de
    volume, não impacto estimado). `--liquid-only` transforma o marcador em gate.
    """
    try:
        settings = load_config(config)
    except SourceFailure as exc:
        typer.secho(f"config     {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc
    configure_logging(settings.log_level)

    from b3o.api import payloads

    service = QueryService(settings.data_dir)
    try:
        body = {
            "underlying": underlying,
            "date": date_.isoformat() if date_ is not None else None,
            "legs": _cli_legs(leg),
            "capital": capital,
            "scenarios": scenarios,
            "liquid_only": liquid_only,
        }
        result = payloads.structure_payload(service, body)
    except SourceFailure as exc:
        typer.secho(f"struct     {exc.code}: {exc.message}", fg=typer.colors.RED, err=True)
        typer.secho(f"           dica: {exc.hint}", err=True)
        raise typer.Exit(code=1) from exc
    except ValueError as exc:
        typer.secho(f"struct     bad_legs: {exc}", fg=typer.colors.RED, err=True)
        typer.secho(
            "           dica: cada --leg é kind:ticker:side:quantity "
            "(quantity em ações)",
            err=True,
        )
        raise typer.Exit(code=1) from exc

    if json_out:
        typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
        return
    for line in _render_structure(result, requested=scenarios):
        typer.echo(line)


def _cli_legs(raw: list[str] | None) -> list[dict[str, object]]:
    """`--leg kind:ticker:side:quantity` → lista de pernas do contrato §2."""
    legs: list[dict[str, object]] = []
    for index, item in enumerate(raw or [], start=1):
        parts = [part.strip() for part in item.split(":")]
        if len(parts) != 4:
            raise ValueError(
                f"--leg {index} inválida ({item!r}): use kind:ticker:side:quantity"
            )
        kind, ticker, side, quantity = parts
        try:
            amount = int(quantity)
        except ValueError as exc:
            raise ValueError(
                f"--leg {index} com quantity não inteira ({quantity!r})"
            ) from exc
        legs.append(
            {"kind": kind, "ticker": ticker, "side": side, "quantity": amount}
        )
    return legs


def _fmt_number(value: object, digits: int = 2) -> str:
    """Número no padrão do `screen` (milhar com espaço, decimal com vírgula)."""
    if value is None:
        return "—"
    return f"{float(value):,.{digits}f}".replace(",", " ").replace(".", ",")


def _fmt_brl(value: object) -> str:
    """R$ com duas casas; ausência é `—` (nunca zero silencioso)."""
    return "—" if value is None else "R$ " + _fmt_number(value, 2)


def _render_structure(payload: Mapping[str, Any], *, requested: bool = True) -> list[str]:
    """Resumo de uma tela do `b3o struct` (P-G) — só formata, não calcula."""
    data = payload["data"]
    lines = [
        f"estrutura  {data['underlying']} · sessão {payload['as_of_session']} · "
        f"model_version {payload['model_version']} · structure {data['structure_version']}",
        "",
        "pernas",
    ]
    for item in data["legs"]:
        lines.append(
            f"  {item['kind']:<6} {item['ticker']:<10} {item['side']:<5}"
            f" {item['quantity']:>6} × {_fmt_number(item['price_brl'])}"
            f" = {_fmt_brl(item['premium_brl'])}"
        )
    execution = data.get("executability")
    if execution:
        lines += ["", "executabilidade"]
        for item in execution.get("legs", []):
            if item.get("is_liquid"):
                liquidity = "líquida"
            else:
                liquidity = f"ilíquida ({item.get('reason') or 'sem motivo'})"
            if item.get("size_fits_volume") is None:
                size = "sem volume na sessão"
            elif item["size_fits_volume"]:
                size = "cabe"
            else:
                size = "ACIMA do volume"
            lines.append(
                f"  {item['kind']:<6} {item['ticker']:<10} {liquidity:<28}"
                f" pedido {_fmt_brl(item['requested_brl']):>15}"
                f" · volume {_fmt_brl(item['volume_brl']):>15} · {size}"
            )
        verdict = "sim" if execution.get("executable") else "NÃO"
        lines.append(
            f"  séries líquidas do papel  {execution.get('n_liquid_series', 0)}"
            f" · executável: {verdict}"
            " · proxy de volume da sessão, não impacto estimado"
        )
        lines.append(
            "  flags                    "
            + (", ".join(execution.get("flags") or []) or "—")
        )
    breakevens = ", ".join(_fmt_brl(value) for value in data["breakeven_brl"])
    band = (
        ""
        if data["net_premium_low_brl"] is None
        else f" (faixa {_fmt_brl(data['net_premium_low_brl'])} a "
        f"{_fmt_brl(data['net_premium_high_brl'])})"
    )
    lines += [
        "",
        "resultado",
        f"  prêmio líquido   {_fmt_brl(data['net_premium_brl'])}{band}"
        + (" (débito)" if data["net_premium_brl"] > 0 else " (crédito)"),
        f"  breakevens       {breakevens or '—'}",
        f"  perda máxima     {_fmt_brl(data['max_loss_brl'])}"
        + (" (ilimitada)" if data["max_loss_brl"] is None else ""),
        f"  ganho máximo     {_fmt_brl(data['max_gain_brl'])}"
        + (" (ilimitado)" if data["max_gain_brl"] is None else ""),
        f"  capital          {_fmt_brl(data['capital_committed_brl'])} comprometido"
        + (
            f" · informado {_fmt_brl(data['capital_input_brl'])}"
            + (" · ACIMA do orçamento" if data["capital_over"] else "")
            if data["capital_input_brl"] is not None
            else ""
        ),
        f"  gregas           Δ {_fmt_number(data['delta'], 4)} · "
        f"Γ {_fmt_number(data['gamma'], 6)} · "
        f"Θ {_fmt_number(data['theta_brl'], 4)}/dia · "
        f"ν {_fmt_number(data['vega_brl'], 4)}/vol",
    ]
    payoff = data["payoff"]
    if payoff:
        lowest = min(point["pnl_brl"] for point in payoff)
        highest = max(point["pnl_brl"] for point in payoff)
        lines.append(
            f"  payoff           {len(payoff)} pontos · P&L de {_fmt_brl(lowest)} "
            f"a {_fmt_brl(highest)}"
        )
    if data["scenarios"] is None:
        lines.append(
            "  cenários         — (não calculado: --no-scenarios)"
            if not requested
            else "  cenários         — (indisponível; ver flags)"
        )
    else:
        lines.append(
            f"  cenários         {len(data['scenarios'])} pontos "
            "(5 spots × 3 IV × 3 dias)"
        )
    lines.append(f"  flags            {', '.join(data['flags']) if data['flags'] else '—'}")
    if data["forward_brl"] is not None:
        lines.append(
            f"  vencimento       {data['maturity']} · forward {_fmt_brl(data['forward_brl'])}"
            f" · df {_fmt_number(data['df'], 6)} · t {_fmt_number(data['t'], 6)}"
        )
    for note in data.get("notes") or []:
        lines.append(f"  nota             {note}")
    return lines


def _resolve_commit() -> str | None:
    """Commit curto do HEAD, se o git estiver disponível (no container geralmente não)."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    value = result.stdout.strip()
    return value if result.returncode == 0 and value else None


def main() -> None:
    """Entry point (console script)."""
    app()
