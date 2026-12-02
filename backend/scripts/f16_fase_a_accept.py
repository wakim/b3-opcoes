"""Resumo de aceitacao da Fase A no lake inteiro (modelo corrente)."""

from __future__ import annotations

import duckdb

DATA = "/data"


def main() -> int:
    con = duckdb.connect()
    con.execute("PRAGMA threads=2")
    rows = con.execute(
        f"""
        select
          count(*) sessoes,
          sum(case when flags::varchar like '%no_30d_bracket%' then 1 else 0 end)
            papeis_sem_bracket,
          sum(case when flags::varchar like '%forward_from_carry%' then 1 else 0 end)
            papeis_carry,
          sum(case when flags::varchar like '%forward_two_pairs%' then 1 else 0 end)
            papeis_dois_pares,
          sum(case when flags::varchar like '%forward_outlier%' then 1 else 0 end)
            papeis_outlier
        from read_parquet('{DATA}/metrics_underlying/year=*/part-0.parquet')
        """
    ).fetchall()
    print("underlying:", rows)
    term = con.execute(
        f"""
        select forward_method, count(*),
               sum(case when forward is null then 1 else 0 end) sem_forward
        from read_parquet('{DATA}/metrics_term/year=*/part-0.parquet')
        group by 1 order by 2 desc
        """
    ).fetchall()
    print("term por metodo:", term)
    # sessao do penhasco, um ano antes
    for day in ("2025-12-02", "2025-12-01", "2026-12-01", "2026-11-30"):
        row = con.execute(
            f"""
            select count(*), sum(case when iv_atm_30d is not null then 1 else 0 end),
                   sum(case when flags::varchar like '%no_30d_bracket%' then 1 else 0 end)
            from read_parquet('{DATA}/metrics_underlying/year=*/part-0.parquet')
            where refdate = date '{day}'
            """
        ).fetchone()
        print(f"  {day}: linhas {row[0]} iv {row[1]} no_30d_bracket {row[2]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
