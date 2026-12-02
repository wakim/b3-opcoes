"""Cobertura historica de iv_atm_30d (criterio da Fase A / F16).

Le o lake em /data e reporta, por sessao e por ano, quantos papeis tem
`iv_atm_30d`; a mediana, o minimo, o maximo e a cauda. Usa apenas a versao
corrente do modelo (a versao e lida da propria tabela) para nao misturar.

Uso: podman compose run --rm test python /app/scripts/f16_coverage_history.py [versao]
"""

from __future__ import annotations

import sys

import duckdb

DATA = "/data"


def main() -> int:
    version = int(sys.argv[1]) if len(sys.argv) > 1 else None
    con = duckdb.connect()
    con.execute("PRAGMA threads=2")
    where = "" if version is None else f"where model_version = {version}"
    rows = con.execute(
        f"""
        select refdate, count(*) linhas,
               sum(case when iv_atm_30d is not null then 1 else 0 end) com_iv,
               sum(case when vrp is not null then 1 else 0 end) com_vrp,
               sum(case when forward_30d is not null then 1 else 0 end) com_fwd,
               sum(case when days_to_liquidate is not null then 1 else 0 end) com_dtl
        from read_parquet('{DATA}/metrics_underlying/year=*/part-0.parquet')
        {where}
        group by refdate order by refdate
        """
    ).fetchall()
    if not rows:
        print("sem linhas")
        return 1
    versions = con.execute(
        "select model_version, count(*) "
        f"from read_parquet('{DATA}/metrics_underlying/year=*/part-0.parquet') "
        "group by 1 order by 1"
    ).fetchall()
    print("model_version(s) no lake:", versions)
    n = len(rows)
    values = sorted(row[2] for row in rows)
    print(
        f"sessoes {n} ({rows[0][0]}..{rows[-1][0]}) "
        f"| iv_atm_30d min {values[0]} p10 {values[n // 10]} "
        f"mediana {values[n // 2]} p90 {values[9 * n // 10]} max {values[-1]} "
        f"| sessoes com <=10: {sum(1 for v in values if v <= 10)}"
    )
    for year in sorted({row[0].year for row in rows}):
        subset = sorted(row[2] for row in rows if row[0].year == year)
        m = len(subset)
        print(
            f"  {year}: sessoes {m} min {subset[0]} mediana {subset[m // 2]} "
            f"max {subset[-1]} com_iv_total {sum(subset)}"
        )
    # pior e melhor sessao
    worst = min(rows, key=lambda row: row[2])
    best = max(rows, key=lambda row: row[2])
    print(f"pior {worst[0]} {worst[2]}/{worst[1]} | melhor {best[0]} {best[2]}/{best[1]}")
    browser = [row[0].isoformat() for row in rows if row[2] <= 10]
    print("sessoes com <=10:", len(browser), browser[:12], "..." if len(browser) > 12 else "")
    # ultimas 12 sessoes
    for row in rows[-12:]:
        print(f"  {row[0]} linhas {row[1]} iv {row[2]} vrp {row[3]} fwd30 {row[4]} dtl {row[5]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
