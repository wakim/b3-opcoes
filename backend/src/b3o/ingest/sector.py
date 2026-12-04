"""Mapa papel→setor da B3 no lake (F19.13, contrato f19 §3.5, ADR-111).

Fonte **oficial**: a SPA de Empresas Listadas da B3, com o XLSX de classificação
setorial em `application/octet-stream`.

    GET https://sistemaswebb3-listados.b3.com.br/listedCompaniesProxy/
        CompanyCall/GetDownloadIndustryClassification/<b64 de {"language":"pt-br"}>

Medido em 03/12/2026 (`data/out/f19-s10-2026-12-02/`): HTTP 200, **16.114
bytes**, SHA-256 `603CE83A3BED23DBC217BCD1EFD03010AB48E6F4A87DB55132172BCD727F598D`,
sem `Last-Modified`; 353 códigos de 4 letras e 11 setores. A coleta automatizada
foi **autorizada pelo dono em 03/12/2026** aceitando o risco dos termos da B3
(ADR-111), com periodicidade **semanal**, 1 tentativa por dia em falha.

O lake guarda **um retrato**, não série:

- `sector_map/part-0.parquet` — uma linha por código, lida pela API;
- `sector_map/raw/classification-AAAA-MM-DD.xlsx` — os bytes originais, só
  quando o SHA-256 muda (auditoria/prova independente);
- `sector_refresh_state.json` — contabilidade do refresh (não lido pela API,
  exceto pelo `health`).

Regras que vêm do dado: o XLSX **não tem data interna** (sem `docProps/`) e o
proxy responde `Last-Modified: null`; logo `snapshot_on` é a data do download
quando ela existir, senão a data do **fetch** (`snapshot_source` diz qual).
Falha de fonte/parse **nunca** apaga o mapa anterior — o arquivo só é
substituído depois de o parse passar na validação; a escrita é atômica com
`.part` no **mesmo diretório** do alvo (`fsutil.replace_file`, lição EXDEV da
F18.4).
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
import zipfile
from dataclasses import dataclass, field
from datetime import date
from email.utils import parsedate_to_datetime
from io import BytesIO
from pathlib import Path
from typing import Final

import httpx
import pyarrow as pa
import pyarrow.parquet as pq

from b3o.derive.sector import ParseReport, SectorRow, parse_classification
from b3o.fsutil import replace_file
from b3o.ingest.errors import SourceError, SourceFailure
from b3o.ingest.fetch import BROWSER_UA

log = logging.getLogger(__name__)

SECTOR_URL: Final = (
    "https://sistemaswebb3-listados.b3.com.br/listedCompaniesProxy/"
    "CompanyCall/GetDownloadIndustryClassification/{payload}"
)
TABLE_DIR: Final = "sector_map"
PART_FILE: Final = "part-0.parquet"
RAW_DIR: Final = "raw"
STATE_FILE: Final = "sector_refresh_state.json"

REFRESH_DAYS: Final = 7
"""A fonte declara atualização semanal; o watch tenta no máximo 1×/dia em falha."""

STALE_DAYS: Final = 10
"""Periodicidade + folga: acima disso o `health` marca `stale` (não é erro)."""

RETRY_DELAYS: Final = (2.0, 5.0)

MIN_CODES: Final = 300
MIN_SECTORS: Final = 10
"""Piso de sanidade do retrato (medido: 353 códigos / 11 setores).

Arquivo menor que isso é download truncado/mudança de formato, não um retrato
novo: vira `bad_data` e o mapa anterior continua valendo. Não é limiar de
métrica nem seleção de dado — é guarda de escrita.
"""

_HEADERS: Final = {"User-Agent": BROWSER_UA, "Accept": "*/*"}

_HINT_NETWORK = (
    "o proxy de Empresas Listadas da B3 exige User-Agent de browser; confira "
    "rede/DNS do container e tente de novo (a autorização de coleta é do dono, ADR-111)"
)
_HINT_PARSE = (
    "o XLSX da classificação setorial mudou de formato; o bruto fica em "
    "sector_map/raw/ e o mapa anterior continua valendo"
)

_SCHEMA: Final = pa.schema(
    [
        pa.field("code", pa.string(), nullable=False),
        pa.field("setor", pa.string(), nullable=False),
        pa.field("subsetor", pa.string(), nullable=True),
        pa.field("segmento", pa.string(), nullable=True),
        pa.field("emissor", pa.string(), nullable=False),
        pa.field("segmento_negociacao", pa.string(), nullable=True),
        pa.field("snapshot_on", pa.date32(), nullable=True),
        pa.field("source", pa.string(), nullable=False),
        pa.field("source_sha256", pa.string(), nullable=False),
        pa.field("fetched_on", pa.date32(), nullable=False),
    ]
)


@dataclass(frozen=True, slots=True)
class MapRow:
    """Uma linha de `sector_map/part-0.parquet` (o `emissor` é só auditoria)."""

    code: str
    setor: str
    subsetor: str | None
    segmento: str | None
    emissor: str
    segmento_negociacao: str | None
    snapshot_on: date | None
    source: str
    source_sha256: str
    fetched_on: date

    def as_sector_row(self) -> SectorRow:
        return SectorRow(
            code=self.code,
            setor=self.setor,
            subsetor=self.subsetor,
            segmento=self.segmento,
            emissor=self.emissor,
            segmento_negociacao=self.segmento_negociacao,
        )


@dataclass(frozen=True, slots=True)
class SectorRefreshResult:
    """Resumo de uma rodada (ou do pulo semanal)."""

    skipped: bool = False
    applied: bool = False
    report: ParseReport | None = None
    snapshot_on: date | None = None
    snapshot_source: str | None = None
    source: dict[str, object] = field(default_factory=dict)
    raw_path: Path | None = None
    map_path: Path | None = None
    state_path: Path | None = None
    error: SourceError | None = None


def classification_url() -> str:
    """URL exata do download (payload = base64 de `{"language":"pt-br"}`)."""
    payload = base64.b64encode(
        json.dumps({"language": "pt-br"}, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    return SECTOR_URL.format(payload=payload)


def map_path(data_dir: Path) -> Path:
    return Path(data_dir) / TABLE_DIR / PART_FILE


def raw_dir(data_dir: Path) -> Path:
    return Path(data_dir) / TABLE_DIR / RAW_DIR


def state_path(data_dir: Path) -> Path:
    return Path(data_dir) / STATE_FILE


def default_client() -> httpx.Client:
    """Cliente do refresh (UA de browser; o proxy devolve 520/404 sem ele)."""
    return httpx.Client(
        timeout=httpx.Timeout(60.0, connect=20.0),
        headers=_HEADERS,
        follow_redirects=True,
    )


def fetch_classification(
    client: httpx.Client, *, retry_delays: tuple[float, ...] = RETRY_DELAYS
) -> tuple[bytes, dict[str, object]]:
    """Baixa o XLSX; devolve `(bytes, evidência)` ou levanta `SourceFailure`."""
    url = classification_url()
    attempts = 1 + len(retry_delays)
    last_error: SourceError | None = None
    for attempt in range(1, attempts + 1):
        try:
            response = client.get(url, headers=_HEADERS)
        except httpx.HTTPError as exc:
            last_error = SourceError(
                code="source_unavailable",
                message=f"falha de rede no proxy da B3 ({type(exc).__name__}: {exc})",
                hint=_HINT_NETWORK,
            )
        else:
            if response.status_code != 200:
                last_error = SourceError(
                    code="source_unavailable",
                    message=f"HTTP {response.status_code} na classificação setorial da B3",
                    hint=_HINT_NETWORK,
                )
            elif not zipfile.is_zipfile(BytesIO(response.content)):
                last_error = SourceError(
                    code="bad_data",
                    message=(
                        "o proxy da B3 respondeu 200 sem ZIP/XLSX "
                        f"({len(response.content)} bytes, "
                        f"content-type {response.headers.get('content-type')!r})"
                    ),
                    hint=_HINT_PARSE,
                )
            else:
                content = response.content
                evidence: dict[str, object] = {
                    "url": url,
                    "http": response.status_code,
                    "bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest().upper(),
                    "content_type": response.headers.get("content-type"),
                    "last_modified": response.headers.get("last-modified"),
                    "date_header": response.headers.get("date"),
                }
                return content, evidence
        if attempt < attempts:
            delay = float(retry_delays[attempt - 1])
            log.warning(
                "setor: tentativa %d/%d falhou (%s); nova em %.0fs",
                attempt,
                attempts,
                last_error.message if last_error else "?",
                delay,
            )
            time.sleep(delay)
    raise SourceFailure(
        last_error
        or SourceError(
            code="source_unavailable",
            message="sem resposta do proxy da B3",
            hint=_HINT_NETWORK,
        )
    )


def refresh_sector_map(
    data_dir: Path,
    *,
    today: date,
    client: httpx.Client,
    apply: bool = True,
    force: bool = False,
) -> SectorRefreshResult:
    """Atualiza o mapa no máximo 1×/semana (1 tentativa por dia de parede).

    `today` é a data de **parede** (exceção declarada, como
    `macro_refresh_state.json` e `corporate_actions.collected_on`) — o mapa não
    depende da sessão do lake. `apply=False` só sonda; `force=True` ignora o
    pulo semanal (script manual). Falha de fonte/parse **não** toca no mapa.
    """
    state = read_state(data_dir)
    target = map_path(data_dir)
    if apply and not force:
        if state.get("attempt_on") == today.isoformat():
            return SectorRefreshResult(
                skipped=True,
                snapshot_on=_date(state.get("snapshot_on")),
                snapshot_source=_text_or_none(state.get("snapshot_source")),
                map_path=target,
                state_path=state_path(data_dir),
            )
        fetched_on = _date(state.get("fetched_on"))
        if target.is_file() and fetched_on is not None:
            if (today - fetched_on).days < REFRESH_DAYS:
                return SectorRefreshResult(
                    skipped=True,
                    snapshot_on=_date(state.get("snapshot_on")),
                    snapshot_source=_text_or_none(state.get("snapshot_source")),
                    map_path=target,
                    state_path=state_path(data_dir),
                )

    try:
        content, evidence = fetch_classification(client)
    except SourceFailure as exc:
        result = SectorRefreshResult(
            source={},
            map_path=target,
            state_path=state_path(data_dir),
            error=exc.error,
        )
        if apply:
            _write_state(data_dir, _state(today, state, result))
        return result

    try:
        report = parse_classification(content)
    except ValueError as exc:
        result = SectorRefreshResult(
            source=evidence,
            map_path=target,
            state_path=state_path(data_dir),
            error=SourceError(code="bad_data", message=str(exc), hint=_HINT_PARSE),
        )
        if apply:
            _write_state(data_dir, _state(today, state, result))
        return result

    if (
        not report.valid
        or report.codes < MIN_CODES
        or report.sectors < MIN_SECTORS
    ):
        result = SectorRefreshResult(
            report=report,
            source=evidence,
            map_path=target,
            state_path=state_path(data_dir),
            error=SourceError(
                code="bad_data",
                message=(
                    "classificação setorial fora da validação: "
                    f"{report.codes} código(s), {report.sectors} setor(es), "
                    f"{len(report.bad_codes)} inválido(s), "
                    f"{len(report.duplicate_codes)} duplicado(s), "
                    f"{len(report.incomplete_blocks)} bloco(s) sem setor, "
                    f"{report.empty_rows} linha(s) vazia(s)"
                ),
                hint=_HINT_PARSE,
            ),
        )
        if apply:
            _write_state(data_dir, _state(today, state, result))
        return result

    snapshot_on, snapshot_source = _snapshot(evidence, today)
    source_sha = str(evidence.get("sha256") or "")
    rows = [
        MapRow(
            code=row.code,
            setor=row.setor,
            subsetor=row.subsetor,
            segmento=row.segmento,
            emissor=row.emissor,
            segmento_negociacao=row.segmento_negociacao,
            snapshot_on=snapshot_on,
            source=str(evidence.get("url") or ""),
            source_sha256=source_sha,
            fetched_on=today,
        )
        for row in report.rows
    ]
    result = SectorRefreshResult(
        report=report,
        snapshot_on=snapshot_on,
        snapshot_source=snapshot_source,
        source=evidence,
        map_path=target,
        state_path=state_path(data_dir),
    )
    if not apply:
        return result

    try:
        raw_path = _archive_raw(data_dir, content, today, source_sha)
        _write_map(rows, data_dir)
    except OSError as exc:
        failed = SectorRefreshResult(
            report=report,
            snapshot_on=snapshot_on,
            snapshot_source=snapshot_source,
            source=evidence,
            map_path=target,
            state_path=state_path(data_dir),
            error=SourceError(
                code="storage_error",
                message=f"mapa setorial não gravado em {target}: {exc}",
                hint="confira espaço/permissão do volume do lake (B3_DATA_DIR)",
            ),
        )
        _write_state(data_dir, _state(today, state, failed))
        return failed

    applied = SectorRefreshResult(
        applied=True,
        report=report,
        snapshot_on=snapshot_on,
        snapshot_source=snapshot_source,
        source=evidence,
        raw_path=raw_path,
        map_path=target,
        state_path=state_path(data_dir),
    )
    _write_state(data_dir, _state(today, state, applied))
    return applied


def read_sector_map(data_dir: Path) -> list[MapRow]:
    """Lê o retrato corrente; ausente → `[]` (ausência, não erro).

    Arquivo ilegível vira `SourceFailure(storage_error)` — quem lê decide entre
    degradar (a API publica `null` + `sector_snapshot_unavailable`) e falhar.
    """
    path = map_path(data_dir)
    if not path.is_file():
        return []
    try:
        table = pq.read_table(path, schema=_SCHEMA)
    except (OSError, ValueError) as exc:
        raise SourceFailure(
            SourceError(
                code="storage_error",
                message=f"mapa setorial ilegível em {path}: {exc}",
                hint="rode `python scripts/sector_refresh.py --apply` para regravar o retrato",
            )
        ) from exc
    rows: list[MapRow] = []
    for item in table.to_pylist():
        rows.append(
            MapRow(
                code=str(item["code"]),
                setor=str(item["setor"]),
                subsetor=item.get("subsetor"),
                segmento=item.get("segmento"),
                emissor=str(item["emissor"]),
                segmento_negociacao=item.get("segmento_negociacao"),
                snapshot_on=item.get("snapshot_on"),
                source=str(item["source"]),
                source_sha256=str(item["source_sha256"]),
                fetched_on=item["fetched_on"],
            )
        )
    return rows


def read_state(data_dir: Path) -> dict[str, object]:
    """Estado do refresh (`fetched_on`, `attempt_on`, contagens); ausente → `{}`."""
    path = state_path(data_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _write_state(data_dir: Path, state: dict[str, object]) -> Path | None:
    """Grava o estado de forma atômica; falha de disco não derruba o ciclo."""
    target = state_path(data_dir)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = target.with_name(target.name + f".part-{time.time_ns()}")
        staging.write_text(
            json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        replace_file(staging, target)
    except OSError as exc:
        log.warning("setor: estado não gravado em %s (%s)", target, exc)
        return None
    return target


def _state(
    today: date, previous: dict[str, object], result: SectorRefreshResult
) -> dict[str, object]:
    """Estado a gravar: sucesso atualiza `fetched_on`; falha só move `attempt_on`."""
    report = result.report
    if result.applied:
        fetched_on: object = today.isoformat()
        snapshot_on: object = result.snapshot_on.isoformat() if result.snapshot_on else None
        snapshot_source: object = result.snapshot_source
        source_sha: object = result.source.get("sha256")
        counts = {
            "codes": report.codes,
            "sectors": report.sectors,
            "subsectors": report.subsectors,
            "segments": report.segments,
            "header_rows": report.header_rows,
            "blocks": report.blocks,
            "bad_codes": len(report.bad_codes),
            "duplicate_codes": len(report.duplicate_codes),
            "incomplete_blocks": len(report.incomplete_blocks),
        }
        status = "ok"
    else:
        fetched_on = previous.get("fetched_on")
        snapshot_on = previous.get("snapshot_on")
        snapshot_source = previous.get("snapshot_source")
        source_sha = previous.get("source_sha256")
        counts = {
            key: previous.get(key)
            for key in (
                "codes",
                "sectors",
                "subsectors",
                "segments",
                "header_rows",
                "blocks",
                "bad_codes",
                "duplicate_codes",
                "incomplete_blocks",
            )
        }
        status = "fail" if result.error is not None else str(previous.get("status") or "ok")
    return {
        "fetched_on": fetched_on,
        "attempt_on": today.isoformat(),
        "status": status,
        "snapshot_on": snapshot_on,
        "snapshot_source": snapshot_source,
        "source_sha256": source_sha,
        **counts,
        "applied": result.applied,
        "skipped": result.skipped,
        "raw": str(result.raw_path) if result.raw_path else previous.get("raw"),
        "source": result.source or previous.get("source") or {},
        "error": result.error.to_dict() if result.error is not None else None,
    }


def _snapshot(
    evidence: dict[str, object], today: date
) -> tuple[date | None, str]:
    """`(data do snapshot, de onde veio)`: `Last-Modified` > data do fetch."""
    raw = evidence.get("last_modified")
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            parsed = None
        if parsed is not None:
            return parsed.date(), "last_modified"
    return today, "fetch_date"


def _archive_raw(
    data_dir: Path,
    content: bytes,
    today: date,
    source_sha: str,
) -> Path | None:
    """Guarda os bytes originais só quando o SHA-256 muda (auditoria/prova)."""
    folder = raw_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"classification-{today.isoformat()}.xlsx"
    if target.is_file() and _sha_of(target) == source_sha:
        return target
    staging = target.with_name(target.name + f".part-{time.time_ns()}")
    staging.write_bytes(content)
    replace_file(staging, target)
    return target


def _sha_of(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest().upper()
    except OSError:
        return ""


def _write_map(rows: list[MapRow], data_dir: Path) -> None:
    """Escrita atômica no diretório do alvo (`.part` + `replace_file`)."""
    target = map_path(data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pylist(
        [
            {
                "code": row.code,
                "setor": row.setor,
                "subsetor": row.subsetor,
                "segmento": row.segmento,
                "emissor": row.emissor,
                "segmento_negociacao": row.segmento_negociacao,
                "snapshot_on": row.snapshot_on,
                "source": row.source,
                "source_sha256": row.source_sha256,
                "fetched_on": row.fetched_on,
            }
            for row in sorted(rows, key=lambda item: item.code)
        ],
        schema=_SCHEMA,
    )
    staging = target.with_name(target.name + f".part-{time.time_ns()}")
    pq.write_table(table, staging, compression="zstd")
    replace_file(staging, target)


def _date(value: object) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _text_or_none(value: object) -> str | None:
    if isinstance(value, str) and value:
        return value
    return None


__all__ = [
    "MapRow",
    "REFRESH_DAYS",
    "STALE_DAYS",
    "SectorRefreshResult",
    "classification_url",
    "default_client",
    "fetch_classification",
    "map_path",
    "read_sector_map",
    "read_state",
    "refresh_sector_map",
    "state_path",
]
