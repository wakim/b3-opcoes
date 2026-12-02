"""Escrita/leitura das tabelas da F15: `metrics_stock`, `fx` e `lending` (§3, ADR-077).

Mesmo mecanismo de `store/metrics.py` (partição `year=AAAA/part-0.parquet`, merge
por `refdate`, escrita atômica **no diretório do alvo**), sem importar os privados
dele — o schema é fechado e validado aqui. Unidades: preço em R$ (as tabelas da
F15 já saem convertidas), `_pct` em 0–100, `_pp` em pontos percentuais, `_pts` em
pontos de vol; `flags` é `list<string>` e `stock_version` é a versão da F15.
"""

from __future__ import annotations

import time
import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from b3o.fsutil import replace_file
from b3o.ingest.errors import SourceError, SourceFailure

STOCK_VERSION = 4
"""Versão das métricas da F15 (contrato §3, ADR-077); `metrics/stock.py` reexporta.

Histórico: **1** = primeira versão (01/12/2026); **2** = invariância à escala do
`adx14`/`±DI` e do `open_gaps_60` (empates de preço resolvidos por tolerância
relativa — ver `derive/technical.py`) + caminho lento do `adjust_late_publication`
(`metrics/stock.py`); **3** = escala declarada de volta à série (`split`/`bonus` de
`corporate_actions`, fonte (b) do §4.1) + anulação dos campos cuja janela contém a
barra de `unexplained_gap` (§4.1.8, ADR-084); **4** = as flags de janela
(`window_short`/`warmup_short`/`flat_window`) são decididas **antes** do anulamento
por gap, para a flag dizer o motivo certo do `null` (ADR-086). Subir a versão exige
`b3o stock-metrics --backfill`.
"""

METRICS_STOCK_TABLE = "metrics_stock"
FX_TABLE = "fx"
LENDING_TABLE = "lending"
PARTITION_FILE = "part-0.parquet"


@dataclass(frozen=True, slots=True)
class _Column:
    """Tipo lógico + nulidade (mesma ideia do `store/metrics.py`, copiada)."""

    kind: str
    nullable: bool = False


def _schema(spec: Mapping[str, _Column]) -> pa.Schema:
    types = {
        "date": pa.date32(),
        "str": pa.string(),
        "int": pa.int64(),
        "float": pa.float64(),
        "bool": pa.bool_(),
        "str_list": pa.list_(pa.string()),
    }
    return pa.schema(
        [
            pa.field(name, types[column.kind], nullable=column.nullable)
            for name, column in spec.items()
        ]
    )


OPT = True

STOCK_COLUMNS: list[str] = [
    "refdate",
    "ticker",
    "close_brl",
    "close_adj_brl",
    "ret_5d_pct",
    "ret_20d_pct",
    "ret_60d_pct",
    "ret_252d_pct",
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
    "high_252_brl",
    "low_252_brl",
    "dist_high_252_pct",
    "dist_low_252_pct",
    "sessions_since_high_252",
    "donchian20_high_brl",
    "donchian20_low_brl",
    "donchian55_high_brl",
    "donchian55_low_brl",
    "open_gaps_60",
    "vol_rel_20",
    "up_volume_share_20_pct",
    "close_vs_avg_pct",
    "rs_20_pp",
    "rs_60_pp",
    "rs_252_pp",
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
    "beta_252",
    "corr_252",
    "idio_vol_252",
    "beta_60",
    "beta_fx_252",
    "corr_fx_252",
    "div_ttm_brl",
    "div_yield_ttm_pct",
    "opt_volume_brl",
    "call_volume_brl",
    "put_volume_brl",
    "put_call_volume_ratio",
    "opt_volume_rel_20",
    "lent_qty",
    "lent_days_to_cover",
    "lent_chg_5d_pct",
    "lent_chg_20d_pct",
    "lend_rate_pct",
    "n_bars",
    "adjust_source",
    "flags",
    "stock_version",
]
"""Ordem canônica de `metrics_stock` (contrato F15 §3.1)."""

_FLOAT_COLUMNS: frozenset[str] = frozenset(
    {
        "close_brl",
        "close_adj_brl",
        "ret_5d_pct",
        "ret_20d_pct",
        "ret_60d_pct",
        "ret_252d_pct",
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
        "high_252_brl",
        "low_252_brl",
        "dist_high_252_pct",
        "dist_low_252_pct",
        "donchian20_high_brl",
        "donchian20_low_brl",
        "donchian55_high_brl",
        "donchian55_low_brl",
        "vol_rel_20",
        "up_volume_share_20_pct",
        "close_vs_avg_pct",
        "rs_20_pp",
        "rs_60_pp",
        "rs_252_pp",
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
        "beta_252",
        "corr_252",
        "idio_vol_252",
        "beta_60",
        "beta_fx_252",
        "corr_fx_252",
        "div_ttm_brl",
        "div_yield_ttm_pct",
        "opt_volume_brl",
        "call_volume_brl",
        "put_volume_brl",
        "put_call_volume_ratio",
        "opt_volume_rel_20",
        "lent_qty",
        "lent_days_to_cover",
        "lent_chg_5d_pct",
        "lent_chg_20d_pct",
        "lend_rate_pct",
    }
)

STOCK_SPEC: dict[str, _Column] = {}
for _name in STOCK_COLUMNS:
    if _name in {"refdate"}:
        STOCK_SPEC[_name] = _Column("date")
    elif _name == "ticker":
        STOCK_SPEC[_name] = _Column("str")
    elif _name in {"sessions_since_high_252", "open_gaps_60"}:
        STOCK_SPEC[_name] = _Column("int", nullable=OPT)
    elif _name == "n_bars":
        STOCK_SPEC[_name] = _Column("int")
    elif _name == "adjust_source":
        STOCK_SPEC[_name] = _Column("str")
    elif _name == "flags":
        STOCK_SPEC[_name] = _Column("str_list")
    elif _name == "stock_version":
        STOCK_SPEC[_name] = _Column("int")
    elif _name in _FLOAT_COLUMNS:
        STOCK_SPEC[_name] = _Column("float", nullable=OPT)
    else:  # pragma: no cover - guarda contra coluna nova sem tipo
        raise RuntimeError(f"coluna de metrics_stock sem tipo: {_name}")
STOCK_SCHEMA = _schema(STOCK_SPEC)

FX_COLUMNS = ["refdate", "series", "value", "source"]
FX_SPEC = {
    "refdate": _Column("date"),
    "series": _Column("str"),
    "value": _Column("float"),
    "source": _Column("str"),
}
FX_SCHEMA = _schema(FX_SPEC)

LENDING_COLUMNS = [
    "refdate",
    "ticker",
    "lent_qty",
    "lent_price_brl",
    "lent_value_brl",
    "lend_rate_pct",
]
LENDING_SPEC = {
    "refdate": _Column("date"),
    "ticker": _Column("str"),
    "lent_qty": _Column("float", nullable=OPT),
    "lent_price_brl": _Column("float", nullable=OPT),
    "lent_value_brl": _Column("float", nullable=OPT),
    "lend_rate_pct": _Column("float", nullable=OPT),
}
LENDING_SCHEMA = _schema(LENDING_SPEC)


def metrics_stock_path(data_dir: Path, year: int) -> Path:
    return Path(data_dir) / METRICS_STOCK_TABLE / f"year={int(year):04d}" / PARTITION_FILE


def fx_path(data_dir: Path, year: int) -> Path:
    return Path(data_dir) / FX_TABLE / f"year={int(year):04d}" / PARTITION_FILE


def lending_path(data_dir: Path, year: int) -> Path:
    return Path(data_dir) / LENDING_TABLE / f"year={int(year):04d}" / PARTITION_FILE


def write_metrics_stock(
    rows: Iterable[Mapping[str, object]],
    data_dir: Path,
    *,
    refdates_replaced: Collection[date] | None = None,
) -> dict[str, object]:
    """Grava `metrics_stock` (merge pelas datas pedidas ou partição inteira)."""
    return _write(
        rows,
        data_dir,
        table=METRICS_STOCK_TABLE,
        columns=STOCK_COLUMNS,
        spec=STOCK_SPEC,
        schema=STOCK_SCHEMA,
        sort_keys=[("refdate", "ascending"), ("ticker", "ascending")],
        path_for=metrics_stock_path,
        merge_days=None if refdates_replaced is None else frozenset(refdates_replaced),
    )


def write_fx(
    rows: Iterable[Mapping[str, object]],
    data_dir: Path,
    *,
    refdates_replaced: Collection[date] | None = None,
) -> dict[str, object]:
    return _write(
        rows,
        data_dir,
        table=FX_TABLE,
        columns=FX_COLUMNS,
        spec=FX_SPEC,
        schema=FX_SCHEMA,
        sort_keys=[("refdate", "ascending"), ("series", "ascending")],
        path_for=fx_path,
        merge_days=None if refdates_replaced is None else frozenset(refdates_replaced),
    )


def write_lending(
    rows: Iterable[Mapping[str, object]],
    data_dir: Path,
    *,
    refdates_replaced: Collection[date] | None = None,
) -> dict[str, object]:
    return _write(
        rows,
        data_dir,
        table=LENDING_TABLE,
        columns=LENDING_COLUMNS,
        spec=LENDING_SPEC,
        schema=LENDING_SCHEMA,
        sort_keys=[("refdate", "ascending"), ("ticker", "ascending")],
        path_for=lending_path,
        merge_days=None if refdates_replaced is None else frozenset(refdates_replaced),
    )


def read_metrics_stock(
    data_dir: Path,
    *,
    year: int | None = None,
    ticker: str | None = None,
    session: date | None = None,
) -> list[dict[str, object]]:
    """Linhas de `metrics_stock`; `ticker` e `session` filtram **no DuckDB**.

    A tabela tem 177 k linhas (728 sessões × 271 papéis) e **269** papéis na
    sessão: filtrar em Python a cada chamada de `context` custava ~3 s por
    requisição, e o `screen` com `include_stock` leria a tabela inteira para
    usar no máximo 60 linhas. Com `ticker` e/ou `session` o Parquet é lido com
    `WHERE ticker = ?` / `WHERE refdate = ?` (combináveis; sem eles o
    comportamento é o de sempre: a partição/ano inteiro).
    """
    if ticker is None and session is None:
        return _read_table(Path(data_dir) / METRICS_STOCK_TABLE, year=year)
    root = Path(data_dir) / METRICS_STOCK_TABLE
    paths = (
        [root / f"year={year:04d}" / PARTITION_FILE]
        if year is not None
        else sorted(root.glob("year=*/part-0.parquet"))
    )
    existing = [str(path) for path in paths if path.is_file()]
    if not existing:
        return []
    clauses: list[str] = []
    params: list[object] = []
    if ticker is not None:
        clauses.append("ticker = ?")
        params.append(ticker)
    if session is not None:
        clauses.append("refdate = ?")
        params.append(session)
    sql = "SELECT * FROM read_parquet(?)"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY refdate, ticker"
    con = duckdb.connect()
    try:
        cursor = con.execute(sql, [existing, *params])
        names = [item[0] for item in cursor.description]
        return [dict(zip(names, item, strict=True)) for item in cursor.fetchall()]
    finally:
        con.close()


def metrics_stock_state(data_dir: Path) -> tuple[date | None, set[int]]:
    """`(max(refdate), {stock_version})` da tabela, sem carregar as linhas.

    Tabela vazia devolve `(None, set())`; é o que permite ao incremental recusar
    com `stock_metrics_missing` em vez de fingir que está em dia.
    """
    paths = sorted((Path(data_dir) / METRICS_STOCK_TABLE).glob("year=*/part-0.parquet"))
    if not paths:
        return None, set()
    con = duckdb.connect()
    try:
        row = con.execute(
            "SELECT max(refdate), list(DISTINCT stock_version) FROM read_parquet(?)",
            [[str(path) for path in paths]],
        ).fetchone()
    finally:
        con.close()
    last = row[0] if row else None
    versions = {int(value) for value in (row[1] or [])} if row else set()
    return last, versions


def read_fx(data_dir: Path, *, year: int | None = None) -> list[dict[str, object]]:
    return _read_table(Path(data_dir) / FX_TABLE, year=year)


def read_lending(data_dir: Path, *, year: int | None = None) -> list[dict[str, object]]:
    return _read_table(Path(data_dir) / LENDING_TABLE, year=year)


def _write(
    rows: Iterable[Mapping[str, object]],
    data_dir: Path,
    *,
    table: str,
    columns: Sequence[str],
    spec: Mapping[str, _Column],
    schema: pa.Schema,
    sort_keys: list[tuple[str, str]],
    path_for,
    merge_days: frozenset[date] | None,
) -> dict[str, object]:
    started = time.perf_counter()
    payload = _validated(rows, table=table, columns=columns, spec=spec)
    by_year: dict[int, list[dict[str, object]]] = defaultdict(list)
    for row in payload:
        by_year[row["refdate"].year].append(row)  # type: ignore[union-attr]

    written_rows = 0
    last_path: Path | None = None
    for year in sorted(by_year):
        target = path_for(Path(data_dir), year)
        written_rows += _publish(
            by_year[year],
            target,
            schema=schema,
            sort_keys=sort_keys,
            merge_days=merge_days,
        )
        last_path = target
    if last_path is None:
        raise _bad_row(table, "nenhuma linha para gravar")
    return {
        "table": table,
        "rows": written_rows,
        "path": str(last_path),
        "seconds": time.perf_counter() - started,
    }


def _publish(
    rows: list[dict[str, object]],
    target: Path,
    *,
    schema: pa.Schema,
    sort_keys: list[tuple[str, str]],
    merge_days: frozenset[date] | None,
) -> int:
    new = pa.Table.from_pylist(rows, schema=schema)
    if merge_days and target.is_file():
        _check_schema(target, schema)
        # `schema=` explícito: sem ele o pyarrow entrega o campo filho da lista de
        # `flags` com o nome que o arquivo tem (`element`) e o concat herda esse
        # nome — a partição saía com bytes diferentes do backfill sem nenhum valor
        # diferente (armadilha registrada no AGENTS: sha256 não prova valor).
        existing = pq.read_table(target, schema=schema)
        keep = pc.invert(pc.is_in(existing["refdate"], value_set=pa.array(sorted(merge_days))))
        table = pa.concat_tables([existing.filter(keep), new])
    else:
        table = new
    table = table.sort_by(sort_keys)
    staging = target.with_name(target.name + f".part-{uuid.uuid4().hex[:12]}")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        pq.write_table(table, staging, compression="zstd")
        expected = pq.read_metadata(staging).num_rows
        if expected != table.num_rows:
            raise SourceFailure(
                SourceError(
                    code="bad_data",
                    message=(
                        f"Parquet de {target} com {expected} linhas, "
                        f"esperadas {table.num_rows}"
                    ),
                    hint="escrita truncada: disco cheio ou falha do pyarrow; partição intacta",
                )
            )
        replace_file(staging, target)
    except OSError as exc:
        raise SourceFailure(
            SourceError(
                code="storage_error",
                message=f"{target} não gravado: {exc}",
                hint="confira espaço/permissão do volume de dados (B3_DATA_DIR, /data)",
            )
        ) from exc
    finally:
        staging.unlink(missing_ok=True)
    return table.num_rows


def _check_schema(path: Path, schema: pa.Schema) -> None:
    existing = pq.read_schema(path)
    if existing != schema:
        raise SourceFailure(
            SourceError(
                code="bad_data",
                message=f"schema de {path} difere do contrato F15 §3",
                hint="rode `b3o stock-metrics --backfill` para regravar a tabela",
            )
        )


def _read_table(root: Path, *, year: int | None) -> list[dict[str, object]]:
    if year is not None:
        paths = [root / f"year={year:04d}" / PARTITION_FILE]
    else:
        paths = sorted(root.glob("year=*/part-0.parquet"))
    rows: list[dict[str, object]] = []
    for path in paths:
        if path.is_file():
            rows.extend(pq.read_table(path).to_pylist())
    return rows


def _validated(
    rows: Iterable[Mapping[str, object]],
    *,
    table: str,
    columns: Sequence[str],
    spec: Mapping[str, _Column],
) -> list[dict[str, object]]:
    payload: list[dict[str, object]] = []
    for index, row in enumerate(rows):
        missing = [name for name in columns if name not in row]
        extra = [name for name in row if name not in columns]
        if missing or extra:
            raise _bad_row(
                table,
                f"linha {index}: faltando {missing}, sobrando {extra}",
                hint="as colunas são o contrato F15 §3; não acrescente campo ad hoc",
            )
        for name, column in spec.items():
            value = row[name]
            if value is None:
                if not column.nullable:
                    raise _bad_row(table, f"linha {index}: `{name}` nulo mas obrigatório")
                continue
            if column.kind == "date" and not isinstance(value, date):
                raise _bad_row(table, f"linha {index}: `{name}` não é date")
            if column.kind == "str" and not isinstance(value, str):
                raise _bad_row(table, f"linha {index}: `{name}` não é str")
            if column.kind == "int" and (isinstance(value, bool) or not isinstance(value, int)):
                raise _bad_row(table, f"linha {index}: `{name}` não é int")
            if column.kind == "float" and (
                isinstance(value, bool) or not isinstance(value, (int, float))
            ):
                raise _bad_row(table, f"linha {index}: `{name}` não é número")
            if column.kind == "str_list" and not isinstance(value, list):
                raise _bad_row(table, f"linha {index}: `{name}` não é lista")
        payload.append(dict(row))
    return payload


def _bad_row(table: str, message: str, *, hint: str | None = None) -> SourceFailure:
    return SourceFailure(
        SourceError(
            code="bad_data",
            message=f"{table}: {message}",
            hint=hint or "confira o contrato F15 §3 e a unidade de cada campo",
        )
    )


__all__ = [
    "FX_COLUMNS",
    "LENDING_COLUMNS",
    "STOCK_COLUMNS",
    "read_fx",
    "read_lending",
    "read_metrics_stock",
    "write_fx",
    "write_lending",
    "write_metrics_stock",
]
