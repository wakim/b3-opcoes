"""Negócios por instrumento do BDI (F18.3, contrato §3.2) — sem truncamento.

O COTAHIST grava `trades` em 5 dígitos e **perde o dígito dos cem mil** (não
satura em 99.999): B3SA3 em 27/11/2026 tem **113.724** no BDI e **13.698** no
COTAHIST; BOVA11, **120.834** × 20.793 (medido no F18.0 e reconferido aqui).
A fonte sem truncamento é a tabela `ConsolidatedTradesEquities` do BDI
("Resumo de ações"), janela **D-21**, SLA **08:00 do dia seguinte**.

O que foi medido em 03/12/2026 no arquivo real (não redescubra):

- `POST /bdi/table/export/csv` com `Name=ConsolidatedTradesEquities` aceita
  **intervalo** (`Date`..`FinalDate`): 2 dias = 127.667 linhas em ~15 s; 1 dia =
  64.316 linhas (5,0 MB) em ~5–9 s. O CSV é UTF-8 com BOM, `;`, e o header é
  achado **pelo conteúdo** (`Instrumento financeiro`), nunca por posição — o
  preâmbulo tem descrição + glossário + linha vazia.
- **O header muda com o intervalo**: dia único = 20 colunas, **sem** a data e
  sem `Mkt`; intervalo = 21 colunas, com `Data do negócio` (**`DD/MM/YYYY`**) na
  primeira. O parser aceita os dois e usa a data pedida quando ela não vem.
- `Quantidade de negócios` é contagem por instrumento (`.` de milhar, `-` é
  ausência). A tabela lista **todos** os instrumentos: em 27/11 são 64.315
  tickers únicos e **48.545** com `TradQty` nulo (não negociou). Linha nula é
  ausência, não zero — não entra no lake.
- A página JSON (`POST /bdi/table/{Name}/{D}/{D}/{página}/1000`, corpo `{}`)
  funciona como plano B do export (65 páginas de 1.000 em ~67 s para 27/11) e
  usa `TckrSymb`/`TradQty`. Mesma regra do OI: `0` do JSON vira `None`; no CSV a
  ausência é `-`. Take 2.000/5.000 devolveu corpo não-JSON, como no OI.
- Em 27/11, nenhum ticker tem mais de uma linha (zero duplicados) e os valores
  batem com a referência: B3SA3 **113.724**, BOVA11 **120.834**, PETR4 **93.549**,
  VALE3 **79.462**.

Regra 5: falha explícita. Rede/formato → `SourceError(source_unavailable)` no
resultado; nada de exceção escapando. A tabela é nova e **não** entra em
`metrics_*` (sem `model_version`): `trades` do COTAHIST continua o mesmo campo.
"""

from __future__ import annotations

import logging
import re
import time
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Final

import httpx
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from b3o.fsutil import replace_file
from b3o.ingest.errors import SourceError
from b3o.ingest.fetch import BROWSER_UA

log = logging.getLogger(__name__)

BDI_EXPORT_URL: Final = "https://arquivos.b3.com.br/bdi/table/export/csv"
BDI_TABLE_URL: Final = "https://arquivos.b3.com.br/bdi/table"
TABLE_NAME: Final = "ConsolidatedTradesEquities"

TRADES_TABLE: Final = "trades_bdi"
PARTITION_FILE: Final = "part-0.parquet"
SOURCE: Final = "bdi_consolidated"

TRADES_SCHEMA: Final = pa.schema(
    [
        pa.field("refdate", pa.date32(), nullable=False),
        pa.field("ticker", pa.string(), nullable=False),
        pa.field("trades_full", pa.int64(), nullable=False),
        pa.field("source", pa.string(), nullable=False),
    ]
)

DEFAULT_RETRY_DELAYS: Final = (2.0, 5.0)
JSON_PAGE_SIZE: Final = 1000
MAX_JSON_PAGES: Final = 200

_HEADERS_CSV = {"User-Agent": BROWSER_UA, "Accept": "text/csv, */*"}
_HEADERS_JSON = {"User-Agent": BROWSER_UA, "Accept": "application/json, */*"}

COL_DATE: Final = "data do negocio"
COL_TICKER: Final = "instrumento financeiro"
COL_TRADES: Final = "quantidade de negocios"
JSON_TICKER: Final = "TckrSymb"
JSON_TRADES: Final = "TradQty"

NO_DATA_MARKER: Final = "nenhum resultado"

_INT_GROUPS = re.compile(r"^\d{1,3}(?:\.\d{3})*$|^\d+$")

_HINT_NETWORK = (
    "confira rede/DNS do container e tente de novo; o BDI exige User-Agent de "
    "browser e o CSV do dia tem ~5 MB (use read ≥ 120 s no cliente httpx)"
)
_HINT_FORMAT = (
    "o export do BDI entrou com formato inesperado; a data sem dado devolve o "
    "header + a linha 'Nenhum resultado'. Confira "
    "https://arquivos.b3.com.br/bdi/tabelas antes de confiar no arquivo"
)


@dataclass(frozen=True, slots=True)
class TradesRow:
    """Negócios de um instrumento numa sessão (`trades_full`, sem truncamento)."""

    refdate: date
    ticker: str
    trades_full: int
    source: str = SOURCE


@dataclass(frozen=True, slots=True)
class TradesResult:
    """Resultado de uma coleta (uma ou mais datas).

    `dates_with_data` são as datas que vieram no arquivo; `dates_without_data`
    as pedidas que a fonte respondeu vazias (não erro, P-N). `error` preenchido
    é falha de fonte — nesse caso nenhuma data é marcada como coberta.
    """

    rows: tuple[TradesRow, ...] = ()
    dates_with_data: tuple[date, ...] = ()
    dates_without_data: tuple[date, ...] = ()
    skipped_lines: int = 0
    duplicate_tickers: int = 0
    error: SourceError | None = None
    path: Path | None = None


def fetch_trades_bdi(
    dates: Iterable[date],
    *,
    client: httpx.Client,
    data_dir: Path | None = None,
    retry_delays: Sequence[float] = DEFAULT_RETRY_DELAYS,
) -> TradesResult:
    """Baixa `ConsolidatedTradesEquities` para as datas pedidas e grava a tabela.

    Usa um **intervalo** (min→max) quando há mais de uma data — medido: 2 dias
    são uma resposta só, menor que dois exports. Datas pedidas que não vierem
    no arquivo entram em `dates_without_data` (a mais nova pode publicar depois,
    SLA 08:00 do dia seguinte). Export CSV indisponível → página JSON por data.
    """
    wanted = sorted({day for day in dates})
    if not wanted:
        return TradesResult()
    result = _fetch_csv_range(wanted, client=client, retry_delays=retry_delays)
    if result.error is not None:
        log.warning(
            "trades BDI %s..%s: export CSV indisponível (%s); tentando a página JSON",
            wanted[0],
            wanted[-1],
            result.error.message,
        )
        result = _fetch_json_dates(wanted, client=client)
    if data_dir is not None and result.rows:
        result = _maybe_save(result, data_dir)
    return result


def save_trades_bdi(rows: Iterable[TradesRow], data_dir: Path) -> Path | None:
    """Grava/atualiza as partições por ano, substituindo as linhas dos `refdate`.

    Idempotente por data: chamar duas vezes para o mesmo dia dá o mesmo
    conteúdo; chamar para um dia novo acrescenta. O lote pode ter vários anos
    (a janela D-21 cruza o ano novo). Publicação atômica (`replace_file`).
    """
    batch = tuple(rows)
    if not batch:
        return None
    by_year: dict[int, list[TradesRow]] = {}
    for row in batch:
        by_year.setdefault(row.refdate.year, []).append(row)

    written: Path | None = None
    for year in sorted(by_year):
        year_rows = by_year[year]
        refdates = {row.refdate for row in year_rows}
        target = trades_bdi_path(data_dir, year)
        new = _rows_table(year_rows)
        if target.is_file():
            try:
                old = pq.read_table(target, schema=TRADES_SCHEMA)
                keep = pc.invert(
                    pc.is_in(old.column("refdate"), value_set=pa.array(sorted(refdates)))
                )
                table = pa.concat_tables([old.filter(keep), new])
            except (OSError, pa.ArrowException) as exc:
                raise OSError(
                    f"partição existente ilegível em {target} ({exc}); "
                    f"apague data/{TRADES_TABLE} e rode o prepare de novo"
                ) from exc
        else:
            table = new
        table = table.sort_by([("refdate", "ascending"), ("ticker", "ascending")])
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f"{target.name}.tmp")
        try:
            pq.write_table(table, tmp, compression="snappy")
            stored = pq.read_metadata(tmp).num_rows
            if stored != table.num_rows:
                raise OSError(f"parquet gravado tem {stored} linhas, esperado {table.num_rows}")
            replace_file(tmp, target)
        except OSError:
            tmp.unlink(missing_ok=True)
            raise
        written = target
        log.info("trades_bdi year=%d: %d linha(s) em %s", year, len(year_rows), target)
    return written


def read_trades_bdi(data_dir: Path, years: Iterable[int] | None = None) -> Iterator[TradesRow]:
    """Abre as partições; sem tabela devolve vazio (ausência, não erro)."""
    root = Path(data_dir) / TRADES_TABLE
    if not root.is_dir():
        return
    wanted = None if years is None else {int(year) for year in years}
    paths: list[Path] = []
    for directory in sorted(root.glob("year=*")):
        try:
            year = int(directory.name.split("=", 1)[1])
        except (IndexError, ValueError):
            continue
        if wanted is not None and year not in wanted:
            continue
        paths.extend(sorted(directory.glob("*.parquet")))
    for path in paths:
        for batch in pq.ParquetFile(path).iter_batches(batch_size=100_000):
            data = batch.to_pydict()
            for index in range(batch.num_rows):
                yield TradesRow(
                    refdate=data["refdate"][index],
                    ticker=str(data["ticker"][index]),
                    trades_full=int(data["trades_full"][index]),
                    source=str(data["source"][index]),
                )


def trades_bdi_path(data_dir: Path, year: int) -> Path:
    return Path(data_dir) / TRADES_TABLE / f"year={year}" / PARTITION_FILE


def _fetch_csv_range(
    dates: Sequence[date],
    *,
    client: httpx.Client,
    retry_delays: Sequence[float],
) -> TradesResult:
    """Export CSV do intervalo; nunca levanta por falha de fonte."""
    first, last = dates[0], dates[-1]
    body = {
        "Name": TABLE_NAME,
        "Date": first.isoformat(),
        "FinalDate": last.isoformat(),
        "ClientId": "",
        "Filters": None,
    }
    attempts = 1 + len(retry_delays)
    last_error: SourceError | None = None
    for attempt in range(1, attempts + 1):
        try:
            response = client.post(BDI_EXPORT_URL, json=body, headers=_HEADERS_CSV)
        except httpx.HTTPError as exc:
            last_error = SourceError(
                code="source_unavailable",
                message=(
                    f"falha de rede no export de negócios do BDI "
                    f"({first.isoformat()}..{last.isoformat()}): "
                    f"{type(exc).__name__}: {exc}"
                ),
                hint=_HINT_NETWORK,
            )
        else:
            status = response.status_code
            if status == 200:
                return parse_trades_csv(response.content, dates=dates)
            if status >= 500 or status in (408, 425, 429):
                last_error = SourceError(
                    code="source_unavailable",
                    message=f"HTTP {status} no export de negócios do BDI",
                    hint="a B3 está fora do ar ou limitando; re-tentar mais tarde",
                )
            else:
                return TradesResult(
                    error=SourceError(
                        code="source_unavailable",
                        message=(
                            f"HTTP {status} no export de negócios do BDI "
                            f"({first.isoformat()}..{last.isoformat()})"
                        ),
                        hint=_HINT_FORMAT,
                    )
                )
        if attempt < attempts:
            delay = float(retry_delays[attempt - 1])
            if delay > 0:
                time.sleep(delay)
    return TradesResult(
        error=last_error
        or SourceError(
            code="source_unavailable",
            message="falha desconhecida no export de negócios do BDI",
            hint=_HINT_NETWORK,
        )
    )


def parse_trades_csv(payload: bytes | str, *, dates: Sequence[date]) -> TradesResult:
    """CSV do BDI (dia único ou intervalo) → `TradesResult` (puro)."""
    text = _decode(payload)
    if not text.strip():
        return TradesResult(
            error=SourceError(
                code="source_unavailable",
                message="corpo vazio no export de negócios do BDI",
                hint=_HINT_FORMAT,
            )
        )
    lines = text.splitlines()
    header_at = _find_header(lines)
    if header_at is None:
        preview = next((line.strip() for line in lines if line.strip()), "")[:120]
        return TradesResult(
            error=SourceError(
                code="source_unavailable",
                message=(
                    "header de negócios do BDI não encontrado; "
                    f"início do corpo: {preview!r}"
                ),
                hint=_HINT_FORMAT,
            )
        )

    columns = _column_index(lines[header_at])
    missing = [name for name in (COL_TICKER, COL_TRADES) if name not in columns]
    if missing:
        return TradesResult(
            error=SourceError(
                code="source_unavailable",
                message=(
                    f"coluna(s) {missing} ausente(s) no CSV de negócios do BDI; "
                    f"header: {lines[header_at][:200]!r}"
                ),
                hint=_HINT_FORMAT,
            )
        )

    wanted = set(dates)
    single = dates[0] if len(dates) == 1 else None
    date_col = columns.get(COL_DATE)
    rows: list[TradesRow] = []
    seen: set[tuple[date, str]] = set()
    skipped = 0
    duplicates = 0
    covered: set[date] = set()
    no_data = False
    needed = max(columns[COL_TICKER], columns[COL_TRADES])
    if date_col is not None:
        needed = max(needed, date_col)

    for line in lines[header_at + 1 :]:
        if not line.strip():
            continue
        fields = line.split(";")
        if len(fields) == 1 and _norm(fields[0]) == NO_DATA_MARKER:
            no_data = True
            continue
        if len(fields) <= needed:
            skipped += 1
            log.warning(
                "trades BDI: linha com %d campo(s), esperado ≥ %d; pulada: %r",
                len(fields),
                needed + 1,
                line[:120],
            )
            continue
        if date_col is not None:
            try:
                refdate = _parse_date(fields[date_col])
            except ValueError as exc:
                skipped += 1
                log.warning("trades BDI: data ilegível (%s); linha pulada", exc)
                continue
        else:
            if single is None:
                skipped += 1
                continue
            refdate = single
        if refdate not in wanted:
            continue
        ticker = fields[columns[COL_TICKER]].strip()
        if not ticker:
            skipped += 1
            continue
        try:
            trades = _parse_qty(fields[columns[COL_TRADES]])
        except ValueError as exc:
            skipped += 1
            log.warning("trades BDI %s: %s ilegível (%s); linha pulada", refdate, ticker, exc)
            continue
        key = (refdate, ticker)
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        covered.add(refdate)
        if trades is None:  # instrumento listado sem negócio: ausência, não zero
            continue
        rows.append(TradesRow(refdate=refdate, ticker=ticker, trades_full=trades))

    if not rows and not no_data:
        detail = (
            f"{skipped} linha(s) de dado, todas ilegíveis/puladas"
            if skipped
            else "nenhuma linha de dado nem 'Nenhum resultado'"
        )
        return TradesResult(
            error=SourceError(
                code="source_unavailable",
                message=f"CSV de negócios do BDI com header mas {detail}",
                hint=_HINT_FORMAT,
            ),
            skipped_lines=skipped,
        )
    with_data = tuple(day for day in dates if day in covered)
    without = tuple(day for day in dates if day not in covered)
    log.info(
        "trades BDI %s..%s: %d linha(s)%s",
        dates[0],
        dates[-1],
        len(rows),
        f", {skipped} pulada(s)" if skipped else "",
    )
    return TradesResult(
        rows=tuple(rows),
        dates_with_data=with_data,
        dates_without_data=without,
        skipped_lines=skipped,
        duplicate_tickers=duplicates,
    )


def _fetch_json_dates(
    dates: Sequence[date],
    *,
    client: httpx.Client,
) -> TradesResult:
    """Página JSON por data (plano B do CSV); mesma tabela e mesmo `TradesRow`."""
    rows: list[TradesRow] = []
    with_data: list[date] = []
    without: list[date] = []
    skipped = 0
    duplicates = 0
    for day in dates:
        day_rows, day_skipped, day_dups, error = _fetch_json_day(day, client=client)
        if error is not None:
            return TradesResult(error=error, skipped_lines=skipped)
        skipped += day_skipped
        duplicates += day_dups
        if day_rows:
            with_data.append(day)
            rows.extend(day_rows)
        else:
            without.append(day)
    return TradesResult(
        rows=tuple(rows),
        dates_with_data=tuple(with_data),
        dates_without_data=tuple(without),
        skipped_lines=skipped,
        duplicate_tickers=duplicates,
    )


def _fetch_json_day(
    day: date,
    *,
    client: httpx.Client,
) -> tuple[list[TradesRow], int, int, SourceError | None]:
    day_text = day.isoformat()
    rows: list[TradesRow] = []
    seen: set[str] = set()
    skipped = 0
    duplicates = 0
    indexes: dict[str, int] | None = None
    pages = 0
    page = 1
    while True:
        url = f"{BDI_TABLE_URL}/{TABLE_NAME}/{day_text}/{day_text}/{page}/{JSON_PAGE_SIZE}"
        table, error = _json_page(url, client=client)
        if error is not None:
            return [], skipped, duplicates, error
        if table is None:
            return [], skipped, duplicates, SourceError(
                code="source_unavailable",
                message=f"página JSON de negócios do BDI sem table ({day_text}, pág. {page})",
                hint=_HINT_FORMAT,
            )
        if indexes is None:
            indexes, error = _json_indexes(table)
            if error is not None:
                return [], skipped, duplicates, error
            try:
                pages = int(table.get("pageCount") or 0)
            except (TypeError, ValueError):
                return [], skipped, duplicates, SourceError(
                    code="source_unavailable",
                    message="pageCount ilegível na página JSON de negócios do BDI",
                    hint=_HINT_FORMAT,
                )
            if pages <= 0:
                return [], skipped, duplicates, None
            if pages > MAX_JSON_PAGES:
                return [], skipped, duplicates, SourceError(
                    code="source_unavailable",
                    message=f"pageCount {pages} acima do teto de {MAX_JSON_PAGES} páginas",
                    hint=_HINT_FORMAT,
                )
        values = table.get("values")
        if not isinstance(values, list):
            return [], skipped, duplicates, SourceError(
                code="source_unavailable",
                message=f"página JSON de negócios sem values[] ({day_text}, pág. {page})",
                hint=_HINT_FORMAT,
            )
        for value in values:
            if not isinstance(value, list):
                skipped += 1
                continue
            try:
                ticker = str(value[indexes[JSON_TICKER]]).strip()
                trades = _json_qty(value[indexes[JSON_TRADES]])
            except (IndexError, TypeError, ValueError) as exc:
                skipped += 1
                log.warning("trades BDI %s: linha JSON pulada (%s)", day, exc)
                continue
            if not ticker:
                skipped += 1
                continue
            if ticker in seen:
                duplicates += 1
                continue
            seen.add(ticker)
            if trades is None:
                continue
            rows.append(TradesRow(refdate=day, ticker=ticker, trades_full=trades))
        if page >= pages or not values:
            break
        page += 1
    return rows, skipped, duplicates, None


def _json_page(
    url: str, *, client: httpx.Client
) -> tuple[dict[str, object] | None, SourceError | None]:
    try:
        response = client.post(url, json={}, headers=_HEADERS_JSON)
    except httpx.HTTPError as exc:
        return None, SourceError(
            code="source_unavailable",
            message=f"falha de rede na página JSON de negócios: {type(exc).__name__}: {exc}",
            hint=_HINT_NETWORK,
        )
    if response.status_code != 200:
        return None, SourceError(
            code="source_unavailable",
            message=f"HTTP {response.status_code} na página JSON de negócios do BDI",
            hint=_HINT_FORMAT,
        )
    try:
        payload = response.json()
    except ValueError as exc:
        return None, SourceError(
            code="source_unavailable",
            message=f"página JSON de negócios do BDI não é JSON: {exc}",
            hint=_HINT_FORMAT,
        )
    table = payload.get("table") if isinstance(payload, dict) else None
    if not isinstance(table, dict):
        return None, SourceError(
            code="source_unavailable",
            message="resposta da página JSON de negócios sem objeto table",
            hint=_HINT_FORMAT,
        )
    return table, None


def _json_indexes(table: dict[str, object]) -> tuple[dict[str, int] | None, SourceError | None]:
    columns = table.get("columns")
    if not isinstance(columns, list):
        return None, SourceError(
            code="source_unavailable",
            message="página JSON de negócios sem columns[]",
            hint=_HINT_FORMAT,
        )
    indexes: dict[str, int] = {}
    for index, column in enumerate(columns):
        if isinstance(column, dict) and column.get("name"):
            indexes.setdefault(str(column["name"]), index)
    missing = [name for name in (JSON_TICKER, JSON_TRADES) if name not in indexes]
    if missing:
        return None, SourceError(
            code="source_unavailable",
            message=f"coluna(s) {missing} ausente(s) na página JSON de negócios",
            hint=_HINT_FORMAT,
        )
    return indexes, None


def _json_qty(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"quantidade booleana: {value!r}")
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError(f"quantidade fracionária: {value!r}")
        return int(value) if value >= 0 else None
    raise ValueError(f"quantidade ilegível: {value!r}")


def _parse_qty(text: str) -> int | None:
    """`113.724` → 113724; `-`/vazio → None; decimal ambíguo → `ValueError`."""
    value = text.strip()
    if value in ("", "-"):
        return None
    if not _INT_GROUPS.fullmatch(value):
        raise ValueError(f"quantidade ilegível: {value!r}")
    return int(value.replace(".", ""))


def _parse_date(text: str) -> date:
    value = text.strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"data ilegível: {value!r}")


def _find_header(lines: Sequence[str]) -> int | None:
    for index, line in enumerate(lines):
        if ";" not in line:
            continue
        first = _norm(line.split(";", 1)[0])
        if first in (COL_TICKER, COL_DATE):
            return index
    return None


def _column_index(header: str) -> dict[str, int]:
    columns: dict[str, int] = {}
    for index, name in enumerate(header.split(";")):
        key = _norm(name)
        if key and key not in columns:
            columns[key] = index
    return columns


def _norm(text: str) -> str:
    stripped = unicodedata.normalize("NFKD", text)
    ascii_only = "".join(char for char in stripped if not unicodedata.combining(char))
    return " ".join(ascii_only.casefold().split())


def _decode(payload: bytes | str) -> str:
    if isinstance(payload, str):
        return payload.lstrip("\ufeff")
    try:
        return payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        log.warning("trades BDI: corpo não é UTF-8; decodificando como latin-1")
        return payload.decode("latin-1").lstrip("\ufeff")


def _rows_table(rows: Sequence[TradesRow]) -> pa.Table:
    return pa.Table.from_pydict(
        {
            "refdate": pa.array([row.refdate for row in rows], type=pa.date32()),
            "ticker": pa.array([row.ticker for row in rows], type=pa.string()),
            "trades_full": pa.array([row.trades_full for row in rows], type=pa.int64()),
            "source": pa.array([row.source for row in rows], type=pa.string()),
        },
        schema=TRADES_SCHEMA,
    )


def _maybe_save(result: TradesResult, data_dir: Path) -> TradesResult:
    try:
        path = save_trades_bdi(result.rows, data_dir)
    except OSError as exc:
        return TradesResult(
            rows=result.rows,
            dates_with_data=result.dates_with_data,
            dates_without_data=result.dates_without_data,
            skipped_lines=result.skipped_lines,
            duplicate_tickers=result.duplicate_tickers,
            error=SourceError(
                code="storage_error",
                message=f"negócios obtidos mas não gravados em {data_dir}: {exc}",
                hint="confira espaço/permissão do volume de dados (B3_DATA_DIR)",
            ),
            path=None,
        )
    return TradesResult(
        rows=result.rows,
        dates_with_data=result.dates_with_data,
        dates_without_data=result.dates_without_data,
        skipped_lines=result.skipped_lines,
        duplicate_tickers=result.duplicate_tickers,
        error=None,
        path=path,
    )
