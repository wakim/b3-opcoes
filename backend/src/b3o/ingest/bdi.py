"""Publicação do BDI da B3: a página 1 da tabela e o status do capítulo (F18.2).

Contrato: `docs/contratos/f18.md` §3.1 (S1) e ADR-105. O OI da sessão é gravado
pelo `prepare` a partir do CSV do BDI, mas o BDI **publica depois** do COTAHIST:
acertar a sessão antes da publicação é o caminho normal, e o dia fica pendente
(spec §5.5, medido em 02/12/2026). Este módulo é a sonda que o `prepare-watch`
usa para saber se já vale a pena importar — sem exportar o CSV (~2,7 MB) nem
forçar a data pelo calendário.

O que foi **medido** no F18.0 (03/12/2026, `data/out/f18-fontes-2026-12-03.json`):

- `POST https://arquivos.b3.com.br/bdi/table/OpenPositionsEquities/D/D/1/1`
  com corpo `{}` responde JSON com `table.pageCount` = número de linhas da
  sessão (02/12: 38.886; 03/12 ainda `Publishing`: 0). Latência 0,2–0,6 s,
  ~450 KB. **`pageCount > 0` é a prova de que o OI do dia existe.**
- `GET https://arquivos.b3.com.br/bdi/download/status?dateRef=D` responde ~3,5 KB
  com `chapters[]`; o status é **por capítulo** ("Derivativos de bolsa"), não por
  tabela. `Republished` com `errata = true` **não** é ausência: 02/12 tinha
  38.886 linhas nesse estado. Por isso o status é apenas informativo e nunca
  substitui a página 1.
- O capítulo que contém a tabela é achado em `GET /bdi/table/classifications`
  (~69 KB, uma vez por processo): capítulo cujo objeto `tables` tem a chave da
  tabela. O `id` do capítulo no status é numérico e no catálogo é UUID — casar
  por **nome**, nunca por id.

Regra 5 do `AGENTS.md`: falha explícita. Nenhuma função daqui levanta por rede
ou formato: a falha vem em `error` (`source_unavailable`), e o chamador decide
não fazer nada no ciclo (a sessão continua pendente, P-N).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

import httpx

from b3o.ingest.errors import SourceError
from b3o.ingest.fetch import BROWSER_UA

log = logging.getLogger(__name__)

BDI_BASE_URL = "https://arquivos.b3.com.br/bdi"
OPEN_POSITIONS_TABLE = "OpenPositionsEquities"

DEFAULT_RETRY_DELAYS: Sequence[float] = (2.0, 5.0)

_HEADERS = {"User-Agent": BROWSER_UA, "Accept": "application/json, */*"}

_HINT_NETWORK = (
    "confira rede/DNS do container e tente de novo; o BDI exige User-Agent de "
    "browser e o status/página 1 respondem em ~0,2–2 s"
)
_HINT_FORMAT = (
    "o BDI mudou o formato do status/página 1; a data sem dado responde 200 com "
    "pageCount 0, não erro. Confira https://arquivos.b3.com.br/bdi/tabelas"
)
_HINT_STATUS = (
    "erro HTTP no BDI: fonte fora do ar ou URL mudou — confira "
    "https://arquivos.b3.com.br/bdi/tabelas. Não force a data pelo calendário"
)

#: Tabela → capítulo do catálogo, achado uma vez por processo (o catálogo são 69 KB).
_CHAPTER_CACHE: dict[str, str] = {}


@dataclass(frozen=True, slots=True)
class BdiTableProbe:
    """Página 1 da tabela do BDI numa sessão.

    `rows` é o `pageCount` (número de linhas da tabela no dia): `0` é a resposta
    normal de sessão ainda não publicada. `error` preenchido é falha de rede/
    formato — nesse caso `rows` é `None` e nada se conclui sobre o dia.
    """

    refdate: date
    table: str
    http_status: int | None = None
    rows: int | None = None
    version: int | None = None
    limit_date: str | None = None
    error: SourceError | None = None

    @property
    def published(self) -> bool:
        """`True` só quando a página 1 tem linha — a prova de publicação (§3.1)."""
        return self.error is None and (self.rows or 0) > 0


@dataclass(frozen=True, slots=True)
class BdiChapterStatus:
    """Status do capítulo do BDI que contém a tabela (informativo, nunca prova).

    `status` é o `statusNameEn` do capítulo (ex.: `Published`, `Republished`,
    `Publishing`); `errata` e `last_update` vêm junto. Capítulo ausente na
    resposta, catálogo fora do ar ou rede: `status = None` e `error` preenchido.
    """

    refdate: date
    table: str
    chapter: str | None = None
    status: str | None = None
    errata: bool | None = None
    last_update: str | None = None
    error: SourceError | None = None

    def as_text(self) -> str | None:
        """Texto curto para o `health` (`Republished (errata)`), ou `None` sem status."""
        if self.status is None:
            return None
        return f"{self.status} (errata)" if self.errata else self.status


def probe_table_rows(
    date_ref: date,
    *,
    client: httpx.Client,
    table: str = OPEN_POSITIONS_TABLE,
    retry_delays: Sequence[float] = DEFAULT_RETRY_DELAYS,
) -> BdiTableProbe:
    """`pageCount` da tabela em `date_ref`; nunca levanta por falha de fonte."""
    url = f"{BDI_BASE_URL}/table/{table}/{date_ref.isoformat()}/{date_ref.isoformat()}/1/1"
    attempts = 1 + len(retry_delays)
    last_error: SourceError | None = None

    for attempt in range(1, attempts + 1):
        try:
            response = client.post(url, json={}, headers=_HEADERS)
        except httpx.HTTPError as exc:
            last_error = SourceError(
                code="source_unavailable",
                message=(
                    f"falha de rede na página 1 do BDI ({date_ref.isoformat()}): "
                    f"{type(exc).__name__}: {exc}"
                ),
                hint=_HINT_NETWORK,
            )
        else:
            status = response.status_code
            if status == 200:
                return _parse_page(response, date_ref, table)
            if status >= 500 or status in (408, 425, 429):
                last_error = SourceError(
                    code="source_unavailable",
                    message=f"HTTP {status} na página 1 do BDI ({date_ref.isoformat()})",
                    hint="a B3 está fora do ar ou limitando; re-tentar mais tarde",
                )
            else:
                return BdiTableProbe(
                    refdate=date_ref,
                    table=table,
                    http_status=status,
                    error=SourceError(
                        code="source_unavailable",
                        message=f"HTTP {status} na página 1 do BDI ({date_ref.isoformat()})",
                        hint=_HINT_STATUS,
                    ),
                )

        if attempt < attempts:
            delay = float(retry_delays[attempt - 1])
            log.warning(
                "BDI %s: página 1, tentativa %d/%d falhou (%s); nova tentativa em %.1fs",
                date_ref,
                attempt,
                attempts,
                last_error.message if last_error is not None else "?",
                delay,
            )
            if delay > 0:
                time.sleep(delay)

    error = last_error or SourceError(
        code="source_unavailable",
        message=f"falha desconhecida na página 1 do BDI ({date_ref.isoformat()})",
        hint=_HINT_NETWORK,
    )
    log.error(
        "BDI %s: desisti da página 1 após %d tentativa(s): %s",
        date_ref,
        attempts,
        error.message,
    )
    return BdiTableProbe(refdate=date_ref, table=table, error=error)


def chapter_status(
    date_ref: date,
    *,
    client: httpx.Client,
    table: str = OPEN_POSITIONS_TABLE,
    retry_delays: Sequence[float] = DEFAULT_RETRY_DELAYS,
) -> BdiChapterStatus:
    """Status do capítulo da tabela em `date_ref` (texto informativo; nunca prova)."""
    chapter_error, chapter = _chapter_for(table, client=client, retry_delays=retry_delays)
    if chapter is None:
        return BdiChapterStatus(refdate=date_ref, table=table, error=chapter_error)

    url = f"{BDI_BASE_URL}/download/status"
    attempts = 1 + len(retry_delays)
    last_error: SourceError | None = None

    for attempt in range(1, attempts + 1):
        try:
            response = client.get(url, params={"dateRef": date_ref.isoformat()}, headers=_HEADERS)
        except httpx.HTTPError as exc:
            last_error = SourceError(
                code="source_unavailable",
                message=(
                    f"falha de rede no status do BDI ({date_ref.isoformat()}): "
                    f"{type(exc).__name__}: {exc}"
                ),
                hint=_HINT_NETWORK,
            )
        else:
            status = response.status_code
            if status == 200:
                return _parse_status(response, date_ref, table, chapter)
            if status >= 500 or status in (408, 425, 429):
                last_error = SourceError(
                    code="source_unavailable",
                    message=f"HTTP {status} no status do BDI ({date_ref.isoformat()})",
                    hint="a B3 está fora do ar ou limitando; re-tentar mais tarde",
                )
            else:
                return BdiChapterStatus(
                    refdate=date_ref,
                    table=table,
                    chapter=chapter,
                    error=SourceError(
                        code="source_unavailable",
                        message=f"HTTP {status} no status do BDI ({date_ref.isoformat()})",
                        hint=_HINT_STATUS,
                    ),
                )

        if attempt < attempts:
            delay = float(retry_delays[attempt - 1])
            log.warning(
                "BDI %s: status, tentativa %d/%d falhou (%s); nova tentativa em %.1fs",
                date_ref,
                attempt,
                attempts,
                last_error.message if last_error is not None else "?",
                delay,
            )
            if delay > 0:
                time.sleep(delay)

    error = last_error or SourceError(
        code="source_unavailable",
        message=f"falha desconhecida no status do BDI ({date_ref.isoformat()})",
        hint=_HINT_NETWORK,
    )
    log.error(
        "BDI %s: desisti do status após %d tentativa(s): %s",
        date_ref,
        attempts,
        error.message,
    )
    return BdiChapterStatus(refdate=date_ref, table=table, chapter=chapter, error=error)


def _chapter_for(
    table: str,
    *,
    client: httpx.Client,
    retry_delays: Sequence[float],
) -> tuple[SourceError | None, str | None]:
    """Nome do capítulo que contém `table` (catálogo cacheado por processo)."""
    cached = _CHAPTER_CACHE.get(table)
    if cached is not None:
        return None, cached

    url = f"{BDI_BASE_URL}/table/classifications"
    error = SourceError(
        code="source_unavailable",
        message="catálogo do BDI indisponível",
        hint=_HINT_NETWORK,
    )
    attempts = 1 + len(retry_delays)
    for attempt in range(1, attempts + 1):
        try:
            response = client.get(url, headers=_HEADERS)
        except httpx.HTTPError as exc:
            error = SourceError(
                code="source_unavailable",
                message=f"falha de rede no catálogo do BDI: {type(exc).__name__}: {exc}",
                hint=_HINT_NETWORK,
            )
        else:
            if response.status_code != 200:
                error = SourceError(
                    code="source_unavailable",
                    message=f"HTTP {response.status_code} no catálogo do BDI",
                    hint=_HINT_STATUS,
                )
            else:
                try:
                    payload = response.json()
                except ValueError as exc:
                    return (
                        SourceError(
                            code="source_unavailable",
                            message=f"catálogo do BDI não é JSON: {exc}",
                            hint=_HINT_FORMAT,
                        ),
                        None,
                    )
                chapter = _chapter_name(payload, table)
                if chapter is None:
                    return (
                        SourceError(
                            code="source_unavailable",
                            message=f"tabela {table} não aparece em nenhum capítulo do BDI",
                            hint=_HINT_FORMAT,
                        ),
                        None,
                    )
                _CHAPTER_CACHE[table] = chapter
                return None, chapter

        if attempt < attempts:
            delay = float(retry_delays[attempt - 1])
            if delay > 0:
                time.sleep(delay)
    return error, None


def _chapter_name(payload: object, table: str) -> str | None:
    """Primeiro capítulo do catálogo cujo `tables` contém `table`."""
    if not isinstance(payload, list):
        return None
    for chapter in payload:
        if not isinstance(chapter, dict):
            continue
        tables = chapter.get("tables")
        if isinstance(tables, dict) and table in tables:
            name = chapter.get("name")
            return str(name) if name else None
    return None


def _parse_page(response: httpx.Response, date_ref: date, table: str) -> BdiTableProbe:
    """`table.pageCount` da página 1; JSON torto vira erro explícito."""
    try:
        payload = response.json()
    except ValueError as exc:
        return BdiTableProbe(
            refdate=date_ref,
            table=table,
            http_status=response.status_code,
            error=SourceError(
                code="source_unavailable",
                message=f"página 1 do BDI ({date_ref.isoformat()}) não é JSON: {exc}",
                hint=_HINT_FORMAT,
            ),
        )
    block = payload.get("table") if isinstance(payload, dict) else None
    if not isinstance(block, dict) or block.get("pageCount") is None:
        return BdiTableProbe(
            refdate=date_ref,
            table=table,
            http_status=response.status_code,
            error=SourceError(
                code="source_unavailable",
                message=(
                    f"página 1 do BDI ({date_ref.isoformat()}) sem table.pageCount; "
                    "chaves: "
                    f"{sorted(payload) if isinstance(payload, dict) else type(payload).__name__}"
                ),
                hint=_HINT_FORMAT,
            ),
        )
    try:
        rows = int(block["pageCount"])
        version = int(block["version"]) if block.get("version") is not None else None
    except (TypeError, ValueError) as exc:
        return BdiTableProbe(
            refdate=date_ref,
            table=table,
            http_status=response.status_code,
            error=SourceError(
                code="source_unavailable",
                message=f"pageCount/version ilegível na página 1 do BDI: {exc}",
                hint=_HINT_FORMAT,
            ),
        )
    limit_date = block.get("limitDate")
    return BdiTableProbe(
        refdate=date_ref,
        table=table,
        http_status=response.status_code,
        rows=rows,
        version=version,
        limit_date=str(limit_date) if limit_date else None,
    )


def _parse_status(
    response: httpx.Response, date_ref: date, table: str, chapter: str
) -> BdiChapterStatus:
    """Status do capítulo pelo **nome** (id numérico no status × UUID no catálogo)."""
    try:
        payload = response.json()
    except ValueError as exc:
        return BdiChapterStatus(
            refdate=date_ref,
            table=table,
            chapter=chapter,
            error=SourceError(
                code="source_unavailable",
                message=f"status do BDI ({date_ref.isoformat()}) não é JSON: {exc}",
                hint=_HINT_FORMAT,
            ),
        )
    chapters = payload.get("chapters") if isinstance(payload, dict) else None
    if not isinstance(chapters, list):
        return BdiChapterStatus(
            refdate=date_ref,
            table=table,
            chapter=chapter,
            error=SourceError(
                code="source_unavailable",
                message=f"status do BDI ({date_ref.isoformat()}) sem chapters[]",
                hint=_HINT_FORMAT,
            ),
        )
    for item in chapters:
        if isinstance(item, dict) and str(item.get("name")) == chapter:
            status = item.get("statusNameEn") or item.get("statusName")
            errata = item.get("errata")
            last_update = item.get("lastUpdateDate")
            return BdiChapterStatus(
                refdate=date_ref,
                table=table,
                chapter=chapter,
                status=str(status) if status else None,
                errata=bool(errata) if errata is not None else None,
                last_update=str(last_update) if last_update else None,
            )
    return BdiChapterStatus(
        refdate=date_ref,
        table=table,
        chapter=chapter,
        error=SourceError(
            code="source_unavailable",
            message=f"capítulo '{chapter}' ausente no status do BDI ({date_ref.isoformat()})",
            hint=_HINT_FORMAT,
        ),
    )
