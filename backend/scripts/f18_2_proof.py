"""Prova da F18.2 (OI tardio) — recálculo independente, sem importar `b3o`.

Contrato: `docs/contratos/f18.md` §3.1 e §7. Dois modos:

- `snapshot --out DIR`: copia as partições de 2026 de `metrics_series`,
  `metrics_term` e `metrics_underlying` para `DIR/before/` e grava
  `DIR/before.json` (contagens e o retrato da sessão pendente).
- `compare --out DIR`: compara o lake atual com as cópias e exige
  - `metrics_series` e `metrics_term` da **sessão reparada** iguais (`EXCEPT ALL`
    nos dois sentidos). O escopo é a sessão de propósito: o watch repara uma por
    ciclo, e recalcular uma sessão antiga depois que o futuro virou calendário
    real pode tirar a flag `t_estimated` dela (valor igual) — isso é de outra
    sessão e não da prova. Na hora do reparo a partição inteira deu **0/0**;
  - `metrics_underlying` da sessão igual em tudo **menos** `days_to_liquidate` e
    `flags`;
  - `iv_atm_30d` igual linha a linha;
  - `days_to_liquidate` preenchido na sessão (o efeito esperado).
  Grava `DIR/compare.json` e sai não-zero se falhar.

Uso (dentro do container `test`, com o lake em `/data`):

    podman compose run --rm test python /app/scripts/f18_2_proof.py snapshot \
        --out /data/out/f18-2-2026-12-03
    python /app/scripts/f18_2_proof.py compare --out /data/out/f18-2-2026-12-03 \
        --session 2026-12-02
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import date
from pathlib import Path

import duckdb

TABLES = ("metrics_series", "metrics_term", "metrics_underlying")

#: Colunas **sem** o `year` que o DuckDB acrescenta ao ler `year=AAAA/…` por hive
#: partitioning (a cópia do snapshot não tem essa coluna; `SELECT *` compararia
#: 22 contra 21 e o EXCEPT nem liga).
COLUMNS = {
    "metrics_series": (
        "refdate, ticker, maturity, leg_id, side, style, strike, t, mid, quote_factor, "
        "iv, delta, gamma, theta_brl, theta_pct, vega_brl, rho, iv_pct_252, is_liquid, "
        "flags, model_version"
    ),
    "metrics_term": (
        "refdate, underlying, maturity, t, forward, forward_method, straddle_strike, "
        "straddle, exp_move_1s, flags, model_version"
    ),
    "metrics_underlying": (
        "refdate, underlying, spot, underlying_market, iv_atm_30d, iv_rank_252, "
        "iv_pct_252, rv20, rv30, rv60, vrp, vrp_z_252, rr25, bfly25, "
        "ts_slope_30_90, exp_move_1s_30d, implied_div_yield_30d, days_to_liquidate, "
        "forward_30d, rate_source, signal_class, flags, model_version"
    ),
}


def partition(lake: Path, table: str, year: int) -> Path:
    return lake / table / f"year={year}" / "part-0.parquet"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def scalar(con: duckdb.DuckDBPyConnection, sql: str, params: list[object] | None = None):
    row = con.execute(sql, params or []).fetchone()
    return None if row is None else row[0]


def snapshot(args: argparse.Namespace) -> int:
    out = Path(args.out)
    before = out / "before"
    before.mkdir(parents=True, exist_ok=True)
    lake = Path(args.lake)
    session = date.fromisoformat(args.session)
    payload: dict[str, object] = {"lake": str(lake), "session": session.isoformat(), "tables": {}}
    con = duckdb.connect()
    con.execute("SET memory_limit='900MB'")
    con.execute("SET temp_directory='/tmp/duckdb_f18_2_snapshot'")
    for table in TABLES:
        source = partition(lake, table, args.year)
        target = before / f"{table}.parquet"
        shutil.copyfile(source, target)
        rows = scalar(con, f"SELECT count(*) FROM read_parquet('{target.as_posix()}')")
        payload["tables"][table] = {  # type: ignore[index]
            "source": str(source),
            "copy": str(target),
            "rows": int(rows or 0),
            "bytes": target.stat().st_size,
            "sha256": sha256(target),
        }
    underlying = (before / "metrics_underlying.parquet").as_posix()
    day = session.isoformat()
    payload["pending_session_rows"] = {
        "underlying": int(
            scalar(
                con,
                f"SELECT count(*) FROM read_parquet('{underlying}') WHERE refdate = ?",
                [session],
            )
            or 0
        ),
        "iv_atm_30d": int(
            scalar(
                con,
                f"SELECT count(iv_atm_30d) FROM read_parquet('{underlying}') WHERE refdate = ?",
                [session],
            )
            or 0
        ),
        "days_to_liquidate": int(
            scalar(
                con,
                f"SELECT count(days_to_liquidate) FROM read_parquet('{underlying}') "
                "WHERE refdate = ?",
                [session],
            )
            or 0
        ),
        "iv_atm_30d_sum": str(
            scalar(
                con,
                f"SELECT round(sum(iv_atm_30d), 12) FROM read_parquet('{underlying}') "
                "WHERE refdate = ?",
                [session],
            )
        ),
    }
    payload["as_of"] = day
    con.close()
    (out / "before.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def compare(args: argparse.Namespace) -> int:
    out = Path(args.out)
    lake = Path(args.lake)
    session = date.fromisoformat(args.session)
    checks: list[dict[str, object]] = []
    con = duckdb.connect()
    con.execute("SET memory_limit='900MB'")
    con.execute("SET temp_directory='/tmp/duckdb_f18_2_compare'")

    for table in ("metrics_series", "metrics_term"):
        before = (out / "before" / f"{table}.parquet").as_posix()
        now = partition(lake, table, args.year).as_posix()
        columns = COLUMNS[table]
        day = session.isoformat()
        forward = scalar(
            con,
            f"SELECT count(*) FROM (SELECT {columns} FROM read_parquet('{now}') "
            f"WHERE refdate = DATE '{day}' "
            f"EXCEPT ALL SELECT {columns} FROM read_parquet('{before}') "
            f"WHERE refdate = DATE '{day}')",
        )
        backward = scalar(
            con,
            f"SELECT count(*) FROM (SELECT {columns} FROM read_parquet('{before}') "
            f"WHERE refdate = DATE '{day}' "
            f"EXCEPT ALL SELECT {columns} FROM read_parquet('{now}') "
            f"WHERE refdate = DATE '{day}')",
        )
        checks.append(
            {
                "check": f"{table}_identical_for_session",
                "session": session.isoformat(),
                "forward_diff_rows": int(forward or 0),
                "backward_diff_rows": int(backward or 0),
                "ok": int(forward or 0) == 0 and int(backward or 0) == 0,
            }
        )

    before = (out / "before" / "metrics_underlying.parquet").as_posix()
    now = partition(lake, "metrics_underlying", args.year).as_posix()
    # Só a sessão-alvo: o recálculo de OI de OUTRA sessão (o watch repara uma por
    # ciclo) mudaria as flags dela sem ter relação com a prova desta sessão.
    day = session.isoformat()
    # 1. IV linha a linha, sem tocar em days_to_liquidate/flags.
    iv_forward = scalar(
        con,
        "SELECT count(*) FROM ("
        f"SELECT refdate, underlying, iv_atm_30d FROM read_parquet('{now}') "
        f"WHERE refdate = DATE '{day}' "
        "EXCEPT ALL "
        f"SELECT refdate, underlying, iv_atm_30d FROM read_parquet('{before}') "
        f"WHERE refdate = DATE '{day}')",
    )
    iv_backward = scalar(
        con,
        "SELECT count(*) FROM ("
        f"SELECT refdate, underlying, iv_atm_30d FROM read_parquet('{before}') "
        f"WHERE refdate = DATE '{day}' "
        "EXCEPT ALL "
        f"SELECT refdate, underlying, iv_atm_30d FROM read_parquet('{now}') "
        f"WHERE refdate = DATE '{day}')",
    )
    checks.append(
        {
            "check": "metrics_underlying_iv_atm_30d_identical",
            "forward_diff_rows": int(iv_forward or 0),
            "backward_diff_rows": int(iv_backward or 0),
            "ok": int(iv_forward or 0) == 0 and int(iv_backward or 0) == 0,
        }
    )

    # 2. Todo o resto (sem days_to_liquidate/flags) igual.
    columns = (
        "refdate, underlying, spot, underlying_market, iv_atm_30d, iv_rank_252, "
        "iv_pct_252, rv20, rv30, rv60, vrp, vrp_z_252, rr25, bfly25, "
        "ts_slope_30_90, exp_move_1s_30d, implied_div_yield_30d, forward_30d, "
        "rate_source, signal_class, model_version"
    )
    rest_forward = scalar(
        con,
        f"SELECT count(*) FROM (SELECT {columns} FROM read_parquet('{now}') "
        f"WHERE refdate = DATE '{day}' "
        f"EXCEPT ALL SELECT {columns} FROM read_parquet('{before}') "
        f"WHERE refdate = DATE '{day}')",
    )
    rest_backward = scalar(
        con,
        f"SELECT count(*) FROM (SELECT {columns} FROM read_parquet('{before}') "
        f"WHERE refdate = DATE '{day}' "
        f"EXCEPT ALL SELECT {columns} FROM read_parquet('{now}') "
        f"WHERE refdate = DATE '{day}')",
    )
    checks.append(
        {
            "check": "metrics_underlying_other_columns_identical",
            "forward_diff_rows": int(rest_forward or 0),
            "backward_diff_rows": int(rest_backward or 0),
            "ok": int(rest_forward or 0) == 0 and int(rest_backward or 0) == 0,
        }
    )

    # 3. O efeito esperado: days_to_liquidate preenchido na sessão.
    before_dtl = int(
        scalar(
            con,
            f"SELECT count(days_to_liquidate) FROM read_parquet('{before}') WHERE refdate = ?",
            [session],
        )
        or 0
    )
    after_dtl = int(
        scalar(
            con,
            f"SELECT count(days_to_liquidate) FROM read_parquet('{now}') WHERE refdate = ?",
            [session],
        )
        or 0
    )
    after_rows = int(
        scalar(
            con,
            f"SELECT count(*) FROM read_parquet('{now}') WHERE refdate = ?",
            [session],
        )
        or 0
    )
    checks.append(
        {
            "check": "days_to_liquidate_filled_for_session",
            "session": session.isoformat(),
            "before": before_dtl,
            "after": after_dtl,
            "underlying_rows": after_rows,
            "ok": after_dtl > before_dtl,
        }
    )

    # 4. OI gravado na sessão (a importação aconteceu).
    oi = partition(lake, "open_interest", args.year)
    oi_rows = int(
        scalar(
            con,
            f"SELECT count(*) FROM read_parquet('{oi.as_posix()}') WHERE refdate = ?",
            [session],
        )
        or 0
    )
    checks.append(
        {
            "check": "open_interest_rows_for_session",
            "session": session.isoformat(),
            "rows": oi_rows,
            "ok": oi_rows > 0,
        }
    )

    con.close()
    ok = all(bool(check["ok"]) for check in checks)
    payload = {"ok": ok, "session": session.isoformat(), "checks": checks}
    (out / "compare.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("snapshot", "compare"))
    parser.add_argument("--out", required=True, help="diretório da prova (sobrevive no host)")
    parser.add_argument("--lake", default="/data", help="raiz do lake (default /data)")
    parser.add_argument("--year", type=int, default=2026)
    parser.add_argument("--session", default="2026-12-02", help="sessão pendente do OI")
    args = parser.parse_args()
    return snapshot(args) if args.mode == "snapshot" else compare(args)


if __name__ == "__main__":
    raise SystemExit(main())
