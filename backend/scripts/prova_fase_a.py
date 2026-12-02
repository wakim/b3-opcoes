"""Prova da Fase A (bracket de 30d): copia as particoes de 2026 e compara antes/depois.

`pre` copia `metrics_series`, `metrics_underlying` e `metrics_term` de 2026 para
`/tmp/prova-A/` e mede a sessao de referencia (01/12) e a anterior (30/11).
`post` mede de novo e compara **por valor** (nunca por sha256) contra a copia,
restringindo as tres tabelas aos papeis que ja tinham `iv_atm_30d` nao-nulo.

Roda no container `test`: `python /app/scripts/prova_fase_a.py pre|post`.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

import duckdb

DATA = Path("/data")
COPY = Path(os.environ.get("PROVA_A_DIR", "/tmp/prova-A"))
TABLES = ("metrics_series", "metrics_underlying", "metrics_term")
DAY = "2026-12-01"
PREV = "2026-11-30"

UND_NUM = (
    "spot",
    "iv_atm_30d",
    "iv_rank_252",
    "iv_pct_252",
    "rv20",
    "rv30",
    "rv60",
    "vrp",
    "vrp_z_252",
    "rr25",
    "bfly25",
    "ts_slope_30_90",
    "exp_move_1s_30d",
    "implied_div_yield_30d",
    "days_to_liquidate",
    "forward_30d",
)
SER_NUM = (
    "strike",
    "t",
    "mid",
    "iv",
    "delta",
    "gamma",
    "theta_brl",
    "theta_pct",
    "vega_brl",
    "rho",
    "iv_pct_252",
    "is_liquid",
)
TERM_NUM = ("t", "forward", "straddle_strike", "straddle", "exp_move_1s")


def raw_path() -> Path:
    return DATA / "raw_cotahist" / "year=2026" / "part-0.parquet"


def partition(table: str) -> Path:
    return DATA / table / "year=2026" / "part-0.parquet"


def copy_partitions() -> None:
    COPY.mkdir(parents=True, exist_ok=True)
    for table in TABLES:
        target = COPY / f"{table}.parquet"
        shutil.copy2(partition(table), target)
        print(f"copiado {partition(table)} -> {target} ({target.stat().st_size} B)")


def query(con: duckdb.DuckDBPyConnection, sql: str) -> list[tuple]:
    return con.execute(sql).fetchall()


def flag_counts(con: duckdb.DuckDBPyConnection, path: Path, day: str) -> list[tuple]:
    return query(
        con,
        f"""
        select f, count(*) n from (
          select unnest(flags) f from read_parquet('{path}')
          where refdate = date '{day}'
        ) group by 1 order by 2 desc, 1
        """,
    )


def measure(con: duckdb.DuckDBPyConnection, table: str, path: Path, day: str, label: str) -> None:
    if table == "metrics_underlying":
        row = query(
            con,
            f"""
            select count(*) n,
                   count(*) filter (where iv_atm_30d is not null) iv,
                   count(*) filter (where vrp is not null) vrp,
                   count(*) filter (where forward_30d is not null) fwd,
                   count(*) filter (where exp_move_1s_30d is not null) em,
                   count(*) filter (where days_to_liquidate is not null) dtl,
                   count(*) filter (where iv_rank_252 is not null) rank,
                   count(*) filter (where ts_slope_30_90 is not null) slope
            from read_parquet('{path}') where refdate = date '{day}'
            """,
        )[0]
        print(
            f"[{label}] underlying {day}: linhas {row[0]} | iv {row[1]} | vrp {row[2]} | "
            f"forward_30d {row[3]} | exp_move {row[4]} | dtl {row[5]} | rank {row[6]} | "
            f"slope {row[7]}"
        )
    elif table == "metrics_term":
        row = query(
            con,
            f"""
            select count(*) n,
                   count(*) filter (where forward is not null) fwd,
                   count(*) filter (where exp_move_1s is not null) em
            from read_parquet('{path}') where refdate = date '{day}'
            """,
        )[0]
        methods = query(
            con,
            f"""
            select forward_method, count(*) n from read_parquet('{path}')
            where refdate = date '{day}' group by 1 order by 2 desc, 1
            """,
        )
        print(
            f"[{label}] term {day}: linhas {row[0]} | com forward {row[1]} | "
            f"com exp_move {row[2]} | metodos {methods}"
        )
    else:
        row = query(
            con,
            f"""
            select count(*) n,
                   count(*) filter (where iv is not null) iv,
                   count(*) filter (where is_liquid) liq
            from read_parquet('{path}') where refdate = date '{day}'
            """,
        )[0]
        print(f"[{label}] series {day}: linhas {row[0]} | com IV {row[1]} | is_liquid {row[2]}")
    print(f"[{label}] {table} flags {day}: {flag_counts(con, path, day)}")


def ticker_papers(con: duckdb.DuckDBPyConnection, day: str) -> dict[str, str]:
    """`ticker de opcao -> papel` da sessao (o papel e o ticker `010` do mesmo ISIN)."""
    rows = query(
        con,
        f"""
        with spot as (
          select isin_underlying, min(ticker) paper
          from read_parquet('{raw_path()}')
          where refdate = date '{day}' and tpmerc = '010'
          group by 1
        )
        select distinct r.ticker, s.paper
        from read_parquet('{raw_path()}') r
        join spot s on r.isin_underlying = s.isin_underlying
        where r.refdate = date '{day}' and r.tpmerc in ('070', '080')
        """,
    )
    return {ticker: paper for ticker, paper in rows}


def rows_by_key(
    con: duckdb.DuckDBPyConnection,
    path: Path,
    table: str,
    day: str,
    keys: tuple[str, ...],
    nums: tuple[str, ...],
    keep: Callable[[dict[str, object]], bool],
) -> dict[tuple, dict[str, object]]:
    names = keys + nums + ("flags", "model_version")
    if table == "metrics_term":
        names = names + ("forward_method",)
    rows = query(
        con,
        f"select {', '.join(names)} from read_parquet('{path}') "
        f"where refdate = date '{day}'",
    )
    out: dict[tuple, dict[str, object]] = {}
    for row in rows:
        record = dict(zip(names, row, strict=True))
        if not keep(record):
            continue
        out[tuple(record[key] for key in keys)] = record
    return out


def compare(
    con: duckdb.DuckDBPyConnection,
    table: str,
    keys: tuple[str, ...],
    nums: tuple[str, ...],
    keep: Callable[[dict[str, object]], bool],
    day: str = DAY,
) -> None:
    old = rows_by_key(con, COPY / f"{table}.parquet", table, day, keys, nums, keep)
    new = rows_by_key(con, partition(table), table, day, keys, nums, keep)
    missing = sorted(set(old) - set(new))
    extra = sorted(set(new) - set(old))
    changed: dict[str, list[tuple[tuple, object, object]]] = {name: [] for name in nums}
    flags_changed: list[tuple[tuple, object, object]] = []
    method_changed: list[tuple[tuple, object, object]] = []
    for key in sorted(set(old) & set(new)):
        for name in nums:
            if old[key][name] != new[key][name]:
                changed[name].append((key, old[key][name], new[key][name]))
        if old[key]["flags"] != new[key]["flags"]:
            flags_changed.append((key, old[key]["flags"], new[key]["flags"]))
        if table == "metrics_term" and old[key]["forward_method"] != new[key]["forward_method"]:
            method_changed.append((key, old[key]["forward_method"], new[key]["forward_method"]))
    print(f"\n== valor por chave {table} (papeis que JA tinham iv_atm_30d em {day}) ==")
    print(
        f"linhas velhas {len(old)} | novas {len(new)} | so na velha {len(missing)} | "
        f"so na nova {len(extra)}"
    )
    total = 0
    for name in nums:
        total += len(changed[name])
        print(f"  {name}: {len(changed[name])} diferenca(s)")
        for key, before, after in changed[name][:10]:
            print(f"    {key} {before!r} -> {after!r}")
    print(f"TOTAL de valores diferentes (colunas numericas): {total}")
    print(f"flags diferentes: {len(flags_changed)}")
    for key, before, after in flags_changed[:20]:
        print(f"    {key} {tuple(before)} -> {tuple(after)}")
    if table == "metrics_term":
        print(f"forward_method diferente: {len(method_changed)}")
        for key, before, after in method_changed[:20]:
            print(f"    {key} {before} -> {after}")
    if missing:
        print(f"  so na velha: {missing[:20]}")
    if extra:
        print(f"  so na nova: {extra[:20]}")


def new_papers(
    con: duckdb.DuckDBPyConnection, iv_before: set[str]
) -> list[tuple[str, float, float | None, float | None, list[str]]]:
    rows = query(
        con,
        f"""
        select underlying, iv_atm_30d, forward_30d, exp_move_1s_30d, flags
        from read_parquet('{partition('metrics_underlying')}')
        where refdate = date '{DAY}' and iv_atm_30d is not null
        order by underlying
        """,
    )
    got = [(u, iv, fwd, em, flags) for u, iv, fwd, em, flags in rows if u not in iv_before]
    print(f"\n== papeis que GANHARAM iv_atm_30d em {DAY}: {len(got)} ==")
    for underlying, iv, fwd, em, flags in got[:30]:
        print(f"  {underlying} iv {iv:.6f} forward_30d {fwd} exp_move {em} flags {tuple(flags)}")
    return got


def term_of(con: duckdb.DuckDBPyConnection, papers: list[str]) -> None:
    for underlying in papers:
        rows = query(
            con,
            f"""
            select maturity, t, forward, forward_method, exp_move_1s, flags
            from read_parquet('{partition('metrics_term')}')
            where refdate = date '{DAY}' and underlying = '{underlying}'
            order by maturity
            """,
        )
        print(f"\n  -- term {underlying} ({DAY})")
        for maturity, t, fwd, method, em, flags in rows:
            shown = "-" if fwd is None else f"{fwd:10.4f}"
            print(
                f"     {maturity} t={t:.6f} F={shown} m={method:<9} "
                f"em={'-' if em is None else f'{em:.4f}'} {tuple(flags)}"
            )


def two_pair_check(con: duckdb.DuckDBPyConnection) -> None:
    """Confere por fora o carry dos forwards aceitos com 2 pares (guarda A1)."""
    from datetime import date as _date

    from b3o.derive.conventions import log_df_interp_or_none
    from b3o.query.service import QueryService

    day = _date.fromisoformat(DAY)
    service = QueryService(Path("/data"))
    chosen: dict[int, tuple[int, float, str]] = {}
    for node in service.rates_curve(day):
        current = chosen.get(node.du)
        if current is None or node.source == "b3_reference":
            chosen[node.du] = (node.du, node.rate_annual, node.source)
    curve = [(du, value[1]) for du, value in sorted(chosen.items())]
    print(f"curva {DAY}: {len(curve)} nos ({sorted({v[2] for v in chosen.values()})})")
    rows = query(
        con,
        f"""
        select t.underlying, t.maturity, t.t, t.forward, u.spot
        from read_parquet('{partition('metrics_term')}') t
        join read_parquet('{partition('metrics_underlying')}') u
          on t.refdate = u.refdate and t.underlying = u.underlying
        where t.refdate = date '{DAY}' and t.forward_method = 'two_pairs'
        """,
    )
    import math

    for underlying, maturity, t, forward, spot in rows:
        du = round(t * 252)
        log_df = log_df_interp_or_none(du, curve)
        implied = math.log(forward / spot) / t
        curve_carry = -log_df / t
        print(
            f"  {underlying} {maturity} t={t:.6f} du={du} F={forward:.6f} S={spot:.2f} "
            f"carry_implicito={implied:.6f} carry_curva={curve_carry:.6f} "
            f"desvio={abs(implied - curve_carry):.6f} a.a."
        )


def cases(con: duckdb.DuckDBPyConnection, papers: list[str]) -> None:
    """Termo dos papeis pedidos, com strikes com IV por vencimento (as duas pontas)."""
    paper_of = ticker_papers(con, DAY)
    series = query(
        con,
        f"""
        select ticker, maturity, strike, iv from read_parquet('{partition('metrics_series')}')
        where refdate = date '{DAY}' and iv is not null
        """,
    )
    strikes: dict[tuple[str, object], int] = {}
    for ticker, maturity, strike, _iv in series:
        paper = paper_of.get(ticker)
        if paper is None:
            continue
        key = (paper, maturity)
        strikes.setdefault(key, set()).add(strike)  # type: ignore[union-attr]
    target = 30 / 252
    for underlying in papers:
        row = query(
            con,
            f"""
            select iv_atm_30d, spot, flags from read_parquet('{partition('metrics_underlying')}')
            where refdate = date '{DAY}' and underlying = '{underlying}'
            """,
        )[0]
        print(f"\n== {underlying}: iv_atm_30d={row[0]} spot={row[1]} flags={tuple(row[2])}")
        rows = query(
            con,
            f"""
            select maturity, t, forward, forward_method, flags
            from read_parquet('{partition('metrics_term')}')
            where refdate = date '{DAY}' and underlying = '{underlying}' order by maturity
            """,
        )
        for maturity, t, fwd, method, flags in rows:
            n_strikes = len(strikes.get((underlying, maturity), ()))
            side = "frente" if t <= target else "tras"
            print(
                f"   {maturity} t={t:.6f} F={'-' if fwd is None else f'{fwd:9.2f}'} "
                f"m={method:<9} strikes_com_iv={n_strikes:>3} {side} {tuple(flags)}"
            )


def remaining(con: duckdb.DuckDBPyConnection) -> None:
    """Por que os papeis sem IV continuam sem: frente/tras do bracket existem?"""
    paper_of = ticker_papers(con, DAY)
    series = query(
        con,
        f"""
        select ticker, maturity, strike from read_parquet('{partition('metrics_series')}')
        where refdate = date '{DAY}' and iv is not null
        """,
    )
    strikes: dict[tuple[str, object], set] = {}
    for ticker, maturity, strike in series:
        paper = paper_of.get(ticker)
        if paper is None:
            continue
        strikes.setdefault((paper, maturity), set()).add(strike)
    t_by: dict[tuple[str, object], float] = {}
    for underlying, maturity, t in query(
        con,
        f"""
        select underlying, maturity, t from read_parquet('{partition('metrics_term')}')
        where refdate = date '{DAY}'
        """,
    ):
        t_by[(underlying, maturity)] = t
    no_iv = [
        underlying
        for (underlying,) in query(
            con,
            f"""
            select underlying from read_parquet('{partition('metrics_underlying')}')
            where refdate = date '{DAY}' and iv_atm_30d is null order by underlying
            """,
        )
    ]
    target = 30 / 252
    counts = {"sem_frente": 0, "sem_tras": 0, "sem_nenhuma_ponta": 0, "bracket_existe": 0}
    examples: dict[str, list[str]] = {key: [] for key in counts}
    for underlying in no_iv:
        front = back = False
        for (paper, maturity), found in strikes.items():
            if paper != underlying or len(found) < 3:
                continue
            t = t_by.get((paper, maturity))
            if t is None or t <= 0:
                continue
            if t <= target:
                front = True
            if t >= target:
                back = True
        if front and back:
            key = "bracket_existe"
        elif not front and not back:
            key = "sem_nenhuma_ponta"
        elif not front:
            key = "sem_frente"
        else:
            key = "sem_tras"
        counts[key] += 1
        if len(examples[key]) < 8:
            examples[key].append(underlying)
    print(
        f"\n== dos {len(no_iv)} papeis SEM iv_atm_30d: {counts} "
        f"(>= 3 strikes com IV em cada ponta de 30/252)"
    )
    for key, names in examples.items():
        print(f"   {key}: {names}")


def prev_report(con: duckdb.DuckDBPyConnection) -> None:
    """Mesma comparacao por valor, para a sessao anterior (30/11)."""
    iv_before = {
        underlying
        for (underlying,) in query(
            con,
            f"""
            select underlying from read_parquet('{COPY / 'metrics_underlying.parquet'}')
            where refdate = date '{PREV}' and iv_atm_30d is not null
            """,
        )
    }
    row = query(
        con,
        f"""
        select count(*) n, count(*) filter (where iv_atm_30d is not null) iv
        from read_parquet('{partition('metrics_underlying')}')
        where refdate = date '{PREV}'
        """,
    )[0]
    print(f"papeis com iv_atm_30d ANTES em {PREV}: {len(iv_before)} | DEPOIS: {row[1]}")
    paper_of = ticker_papers(con, PREV)

    def keep_underlying(record: dict[str, object]) -> bool:
        return record["underlying"] in iv_before

    def keep_series(record: dict[str, object]) -> bool:
        return paper_of.get(str(record["ticker"])) in iv_before

    compare(
        con, "metrics_underlying", ("refdate", "underlying"), UND_NUM, keep_underlying, PREV
    )
    compare(con, "metrics_series", ("refdate", "ticker"), SER_NUM, keep_series, PREV)
    compare(
        con,
        "metrics_term",
        ("refdate", "underlying", "maturity"),
        TERM_NUM,
        keep_underlying,
        PREV,
    )


def integrity(con: duckdb.DuckDBPyConnection) -> None:
    """Merge preservou a particao? E as flags combinam com o metodo gravado?"""
    print("== totais da particao 2026 (velha = copia, nova = lake) ==")
    for table in TABLES:
        old = query(
            con,
            f"select count(*), count(distinct refdate) from read_parquet('"
            f"{COPY / f'{table}.parquet'}')",
        )[0]
        new = query(
            con,
            f"select count(*), count(distinct refdate) from read_parquet('"
            f"{partition(table)}')",
        )[0]
        print(f"  {table}: velha {old} | nova {new} | igual {old == new}")
    checks = {
        "term outlier com forward": (
            "metrics_term",
            "list_contains(flags, 'forward_outlier') and forward is not null",
        ),
        "term carry sem forward_from_carry": (
            "metrics_term",
            "forward_method = 'carry' and not list_contains(flags, 'forward_from_carry')",
        ),
        "term two_pairs sem forward_two_pairs": (
            "metrics_term",
            "forward_method = 'two_pairs' and not list_contains(flags, 'forward_two_pairs')",
        ),
        "term carry com forward_outlier": (
            "metrics_term",
            "forward_method = 'carry' and list_contains(flags, 'forward_outlier')",
        ),
        "underlying iv com no_forward": (
            "metrics_underlying",
            "iv_atm_30d is not null and list_contains(flags, 'no_forward')",
        ),
        "underlying carry sem iv": (
            "metrics_underlying",
            "list_contains(flags, 'forward_from_carry') and iv_atm_30d is null",
        ),
    }
    print("== combinacoes que nao podem existir ==")
    for label, (table, predicate) in checks.items():
        count = query(
            con,
            f"select count(*) from read_parquet('{partition(table)}') "
            f"where refdate = date '{DAY}' and {predicate}",
        )[0][0]
        print(f"  {label}: {count}")
    versions = query(
        con,
        f"""
        select model_version, count(*) from read_parquet('{partition('metrics_underlying')}')
        where refdate in (date '{DAY}', date '{PREV}') group by 1 order by 1
        """,
    )
    print(f"== model_version das sessoes recalculadas: {versions}")


def before_cases(con: duckdb.DuckDBPyConnection, papers: list[str]) -> None:
    """Termo de ANTES (copia) para comparar a referencia do skew."""
    paper_of = ticker_papers(con, DAY)
    series = query(
        con,
        f"""
        select ticker, maturity, strike from read_parquet('{COPY / 'metrics_series.parquet'}')
        where refdate = date '{DAY}' and iv is not null
        """,
    )
    strikes: dict[tuple[str, object], set] = {}
    for ticker, maturity, strike in series:
        paper = paper_of.get(ticker)
        if paper is None:
            continue
        strikes.setdefault((paper, maturity), set()).add(strike)
    for underlying in papers:
        row = query(
            con,
            f"""
            select iv_atm_30d, rr25, bfly25, exp_move_1s_30d, flags
            from read_parquet('{COPY / 'metrics_underlying.parquet'}')
            where refdate = date '{DAY}' and underlying = '{underlying}'
            """,
        )[0]
        print(f"\n== ANTES {underlying}: iv={row[0]} rr25={row[1]} bfly={row[2]} em={row[3]}")
        print(f"   flags {tuple(row[4])}")
        rows = query(
            con,
            f"""
            select maturity, t, forward, forward_method, exp_move_1s
            from read_parquet('{COPY / 'metrics_term.parquet'}')
            where refdate = date '{DAY}' and underlying = '{underlying}' order by maturity
            """,
        )
        for maturity, t, fwd, method, em in rows:
            n = len(strikes.get((underlying, maturity), ()))
            print(
                f"   {maturity} t={t:.6f} F={'-' if fwd is None else f'{fwd:9.2f}'} "
                f"m={method:<9} strikes_com_iv={n:>3} em={'-' if em is None else f'{em:.4f}'}"
            )


def coverage(con: duckdb.DuckDBPyConnection) -> None:
    """Cobertura por campo antes/depois, nas duas sessoes (copia x lake)."""
    fields = (
        "iv_atm_30d",
        "vrp",
        "iv_rank_252",
        "iv_pct_252",
        "rr25",
        "bfly25",
        "ts_slope_30_90",
        "exp_move_1s_30d",
        "forward_30d",
        "implied_div_yield_30d",
        "days_to_liquidate",
    )
    for day in (DAY, PREV):
        print(f"\n== cobertura {day}: antes -> depois ==")
        for field in fields:
            old = query(
                con,
                f"""
                select count(*) filter (where {field} is not null), count(*)
                from read_parquet('{COPY / 'metrics_underlying.parquet'}')
                where refdate = date '{day}'
                """,
            )[0]
            new = query(
                con,
                f"""
                select count(*) filter (where {field} is not null), count(*)
                from read_parquet('{partition('metrics_underlying')}')
                where refdate = date '{day}'
                """,
            )[0]
            print(f"  {field}: {old[0]}/{old[1]} -> {new[0]}/{new[1]}")
        for table in ("metrics_series", "metrics_term"):
            column = "iv" if table == "metrics_series" else "forward"
            extra_cols = ", count(*) filter (where is_liquid)" if table == "metrics_series" else ""
            old = query(
                con,
                f"""
                select count(*) filter (where {column} is not null), count(*){extra_cols}
                from read_parquet('{COPY / f'{table}.parquet'}') where refdate = date '{day}'
                """,
            )[0]
            new = query(
                con,
                f"""
                select count(*) filter (where {column} is not null), count(*){extra_cols}
                from read_parquet('{partition(table)}') where refdate = date '{day}'
                """,
            )[0]
            shown_old = old if table == "metrics_series" else old[:2]
            shown_new = new if table == "metrics_series" else new[:2]
            print(f"  {table}.{column}: {shown_old} -> {shown_new}")


def strict(con: duckdb.DuckDBPyConnection) -> None:
    """Linha que JA tinha valor: mudou ou desapareceu? (por coluna, nas duas sessoes)."""
    specs = {
        "metrics_underlying": (("refdate", "underlying"), UND_NUM),
        "metrics_series": (("refdate", "ticker"), SER_NUM),
        "metrics_term": (("refdate", "underlying", "maturity"), TERM_NUM),
    }
    for day in (DAY, PREV):
        print(f"\n== linhas que ja tinham numero em {day}: mudou/desapareceu? ==")
        for table, (keys, nums) in specs.items():
            on = " and ".join(f"o.{key} = n.{key}" for key in keys)
            for column in nums:
                rows = query(
                    con,
                    f"""
                    select {', '.join(f'o.{key}' for key in keys)}, o.{column}, n.{column}
                    from read_parquet('{COPY / f'{table}.parquet'}') o
                    join read_parquet('{partition(table)}') n on {on}
                    where o.refdate = date '{day}' and o.{column} is not null
                      and n.{column} is distinct from o.{column}
                    """,
                )
                if rows:
                    print(f"  {table}.{column}: {len(rows)} mudou/desapareceu")
                    for row in rows[:6]:
                        print(f"    {row[:-2]} {row[-2]!r} -> {row[-1]!r}")


def check(con: duckdb.DuckDBPyConnection) -> None:
    """`EXCEPT ALL` literal, IVs existentes e composicao dos papeis sem IV."""
    iv_before = {
        underlying
        for (underlying,) in query(
            con,
            f"""
            select underlying from read_parquet('{COPY / 'metrics_underlying.parquet'}')
            where refdate = date '{DAY}' and iv_atm_30d is not null
            """,
        )
    }
    paper_of = ticker_papers(con, DAY)
    tickers = sorted(t for t, paper in paper_of.items() if paper in iv_before)
    ticker_sql = ",".join(f"'{t}'" for t in tickers)
    paper_sql = ",".join(f"'{p}'" for p in sorted(iv_before))
    specs = {
        "metrics_underlying": (f"underlying in ({paper_sql})", ("refdate", "underlying"), UND_NUM),
        "metrics_series": (f"ticker in ({ticker_sql})", ("refdate", "ticker"), SER_NUM),
        "metrics_term": (
            f"underlying in ({paper_sql})",
            ("refdate", "underlying", "maturity"),
            TERM_NUM,
        ),
    }
    print(f"\n== EXCEPT ALL literal (linha inteira e so colunas numericas), {DAY} ==")
    for table, (predicate, keys, nums) in specs.items():
        old = COPY / f"{table}.parquet"
        new = partition(table)
        for label, columns in (("linha inteira", "*"), ("numericas", ", ".join(keys + nums))):
            for direction, left, right in (
                ("velha-nova", old, new),
                ("nova-velha", new, old),
            ):
                sql = f"""
                select count(*) from (
                  select {columns} from read_parquet('{left}', hive_partitioning = false)
                  where refdate = date '{DAY}' and {predicate}
                  except all
                  select {columns} from read_parquet('{right}', hive_partitioning = false)
                  where refdate = date '{DAY}' and {predicate}
                )
                """
                print(f"  {table} {label} {direction}: {query(con, sql)[0][0]}")

    rows = query(
        con,
        f"""
        select count(*) filter (where o.iv is not null and n.iv is not null) dois_lados,
               count(*) filter (where o.iv is not null and n.iv is not null and o.iv != n.iv)
                 iv_mudou,
               count(*) filter (where o.iv is null and n.iv is not null) iv_nova
        from read_parquet('{COPY / 'metrics_series.parquet'}') o
        join read_parquet('{partition('metrics_series')}') n
          on o.refdate = n.refdate and o.ticker = n.ticker
        where o.refdate = date '{DAY}' and o.ticker in ({ticker_sql})
        """,
    )[0]
    print(
        f"\nseries dos papeis com IV: IV nos dois lados {rows[0]} | IV existente mudou "
        f"{rows[1]} | IV que nasceu {rows[2]}"
    )

    row = query(
        con,
        f"""
        select count(*) n, count(*) filter (where iv_atm_30d is not null) iv
        from read_parquet('{partition('metrics_underlying')}')
        where refdate = date '{PREV}'
        """,
    )[0]
    print(f"\nunderlying {PREV} DEPOIS do --date {PREV}: linhas {row[0]} | iv_atm_30d {row[1]}")
    row = query(
        con,
        f"""
        select count(*) n, count(*) filter (where iv_atm_30d is not null) iv
        from read_parquet('{partition('metrics_underlying')}')
        where refdate = date '{DAY}'
        """,
    )[0]
    print(f"underlying {DAY} (reconferido): linhas {row[0]} | iv_atm_30d {row[1]}")

    buckets = query(
        con,
        f"""
        select count(*) n,
               count(*) filter (where list_contains(flags, 'no_expiry')) no_expiry,
               count(*) filter (where list_contains(flags, 'iv_extrapolated')) extrapolated,
               count(*) filter (where list_contains(flags, 'no_short_expiry')) no_short,
               count(*) filter (where list_contains(flags, 'sparse_chain')) sparse,
               count(*) filter (where list_contains(flags, 'smile_outside_range')) outside,
               count(*) filter (where list_contains(flags, 'no_rates')) no_rates,
               count(*) filter (where list_contains(flags, 'invalid_variance')) invalid_var
        from read_parquet('{partition('metrics_underlying')}')
        where refdate = date '{DAY}' and iv_atm_30d is null
        """,
    )[0]
    print(
        "papeis SEM iv_atm_30d e o motivo (flag presente): "
        f"n={buckets[0]} no_expiry={buckets[1]} iv_extrapolated={buckets[2]} "
        f"no_short_expiry={buckets[3]} sparse_chain={buckets[4]} "
        f"smile_outside_range={buckets[5]} no_rates={buckets[6]} invalid_variance={buckets[7]}"
    )
    carry_leg = query(
        con,
        f"""
        select count(*) filter (where list_contains(flags, 'forward_from_carry')),
               count(*) filter (where list_contains(flags, 'forward_two_pairs'))
        from read_parquet('{partition('metrics_underlying')}')
        where refdate = date '{DAY}' and iv_atm_30d is not null
        """,
    )[0]
    print(
        f"dos papeis COM iv_atm_30d: {carry_leg[0]} com ponta de carry | "
        f"{carry_leg[1]} com ponta de 2 pares"
    )


def main() -> int:
    step = sys.argv[1] if len(sys.argv) > 1 else "pre"
    con = duckdb.connect()
    con.execute("PRAGMA threads=2")
    if step == "diag":
        for table in TABLES:
            old_path = COPY / f"{table}.parquet"
            new_path = partition(table)
            old = con.execute(
                f"describe select * from read_parquet('{old_path}')"
            ).fetchall()
            new = con.execute(
                f"describe select * from read_parquet('{new_path}')"
            ).fetchall()
            print(f"{table}: velha {len(old)} colunas, nova {len(new)} colunas")
            print(f"  velha {[row[0] for row in old]}")
            print(f"  nova  {[row[0] for row in new]}")
        return 0
    if step == "coverage":
        coverage(con)
        return 0
    if step == "before":
        before_cases(con, sys.argv[2:] or ["HAPV3"])
        return 0
    if step == "strict":
        strict(con)
        return 0
    if step == "prev":
        prev_report(con)
        return 0
    if step == "integrity":
        integrity(con)
        return 0
    if step == "two":
        two_pair_check(con)
        return 0
    if step == "cases":
        cases(con, sys.argv[2:] or ["B3SA3", "ITUB4", "ABEV3"])
        remaining(con)
        return 0
    if step == "check":
        check(con)
        return 0
    if step == "pre":
        copy_partitions()
        for table in TABLES:
            measure(con, table, COPY / f"{table}.parquet", DAY, "antes")
        row = query(
            con,
            f"""
            select count(*) n, count(*) filter (where iv_atm_30d is not null) iv
            from read_parquet('{COPY / 'metrics_underlying.parquet'}')
            where refdate = date '{PREV}'
            """,
        )[0]
        print(f"[antes] underlying {PREV}: linhas {row[0]} | iv_atm_30d {row[1]}")
        papers = query(
            con,
            f"""
            select underlying, iv_atm_30d
            from read_parquet('{COPY / 'metrics_underlying.parquet'}')
            where refdate = date '{DAY}' and iv_atm_30d is not null order by underlying
            """,
        )
        print(f"[antes] papeis com iv_atm_30d em {DAY}: {papers}")
        return 0

    for table in TABLES:
        measure(con, table, partition(table), DAY, "depois")
    row = query(
        con,
        f"""
        select count(*) n, count(*) filter (where iv_atm_30d is not null) iv
        from read_parquet('{partition('metrics_underlying')}')
        where refdate = date '{PREV}'
        """,
    )[0]
    print(f"[depois] underlying {PREV}: linhas {row[0]} | iv_atm_30d {row[1]}")

    iv_before = {
        underlying
        for (underlying,) in query(
            con,
            f"""
            select underlying from read_parquet('{COPY / 'metrics_underlying.parquet'}')
            where refdate = date '{DAY}' and iv_atm_30d is not null
            """,
        )
    }
    print(f"\npapeis com iv_atm_30d ANTES em {DAY}: {sorted(iv_before)}")
    paper_of = ticker_papers(con, DAY)

    def keep_underlying(record: dict[str, object]) -> bool:
        return record["underlying"] in iv_before

    def keep_series(record: dict[str, object]) -> bool:
        return paper_of.get(str(record["ticker"])) in iv_before

    compare(con, "metrics_underlying", ("refdate", "underlying"), UND_NUM, keep_underlying)
    compare(con, "metrics_series", ("refdate", "ticker"), SER_NUM, keep_series)
    compare(
        con,
        "metrics_term",
        ("refdate", "underlying", "maturity"),
        TERM_NUM,
        keep_underlying,
    )
    got = new_papers(con, iv_before)
    term_of(con, [underlying for underlying, *_ in got[:3]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
