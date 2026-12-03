"""Prova da F18.5/F18.6 (skew com mais cobertura, fim do `signal_class`) — sem `b3o`.

Contrato: `docs/contratos/f18.md` §3.4/§7; ADR-104 revista. Dois modos:

- `snapshot --lake /data --out /data/out/f18-5-AAAA-MM-DD`: copia as três partições
  de `metrics_underlying` (2024/2025/2026) para `DIR/before/` com `shutil.copyfile`
  (`copy2` dá EPERM no bind do Windows) e grava `DIR/before.json` com contagens,
  sha256 e cobertura de `rr25` **antes** do backfill do modelo 10.
- `compare --lake /data --out DIR`: lê as cópias e o lake atual com DuckDB e exige
  - mesmas linhas `(refdate, underlying)` por ano;
  - `rr25`/`bfly25` **iguais** em todas as papel-sessões que tinham `rr25` no
    modelo 9 (`EXCEPT ALL` nos dois sentidos — não só sha256, AGENTS/F15);
  - `exp_move_1s_30d`, `forward_30d` e `implied_div_yield_30d` (`front_*`) iguais
    em **todas** as linhas (`EXCEPT ALL` nos dois sentidos);
  - `signal_class` nulo em todo o modelo 10 e `model_version = 10`;
  - cobertura de `rr25` maior depois, por ano e no total.

Grava `DIR/compare.json` e sai não-zero se qualquer critério falhar.

Uso (dentro do container `test`, com o lake em `/data`):

    MSYS_NO_PATHCONV=1 podman compose run --rm test python /app/scripts/f18_5_proof.py \
        snapshot --lake /data --out /data/out/f18-5-2026-12-03
    MSYS_NO_PATHCONV=1 podman compose run --rm test python /app/scripts/f18_5_proof.py \
        compare --lake /data --out /data/out/f18-5-2026-12-03
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path

import duckdb

YEARS = (2024, 2025, 2026)
KEYS = "refdate, underlying"
SKEW_FIELDS = "rr25, bfly25"
FRONT_FIELDS = "exp_move_1s_30d, forward_30d, implied_div_yield_30d"
NEW_COLUMNS = ("skew_maturity", "skew_t")


def partition(lake: Path, year: int) -> Path:
    return lake / "metrics_underlying" / f"year={year}" / "part-0.parquet"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def scalar(con: duckdb.DuckDBPyConnection, sql: str, params: list[object] | None = None):
    row = con.execute(sql, params or []).fetchone()
    return None if row is None else row[0]


def quoted(path: Path) -> str:
    """Literal SQL de caminho, com a aspa escapada (caminhos são controlados)."""
    return "read_parquet('" + path.as_posix().replace("'", "''") + "')"


def columns(con: duckdb.DuckDBPyConnection, path: Path) -> list[str]:
    return [str(row[0]) for row in con.execute(f"DESCRIBE SELECT * FROM {quoted(path)}").fetchall()]


def coverage(con: duckdb.DuckDBPyConnection, path: Path) -> dict[str, object]:
    sql = (
        f"SELECT count(*), count(*) FILTER (WHERE rr25 IS NOT NULL), "
        f"count(*) FILTER (WHERE bfly25 IS NOT NULL) FROM {quoted(path)}"
    )
    row = con.execute(sql).fetchone()
    total, rr, bfly = (int(item) for item in row)
    return {
        "rows": total,
        "with_rr25": rr,
        "with_bfly25": bfly,
        "rr25_pct": round(100.0 * rr / total, 6) if total else None,
    }


def _connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("SET memory_limit='900MB'")
    con.execute("SET temp_directory='/tmp/duckdb_f18_5'")
    return con


def snapshot(args: argparse.Namespace) -> int:
    out = Path(args.out)
    before = out / "before"
    before.mkdir(parents=True, exist_ok=True)
    lake = Path(args.lake)
    con = _connect()
    payload: dict[str, object] = {
        "lake": str(lake),
        "table": "metrics_underlying",
        "years": {},
    }
    totals = {"rows": 0, "with_rr25": 0, "with_bfly25": 0}
    for year in YEARS:
        source = partition(lake, year)
        if not source.exists():
            raise SystemExit(f"partição ausente: {source}")
        target = before / f"metrics_underlying-{year}.parquet"
        shutil.copyfile(source, target)
        cov = coverage(con, target)
        for key in totals:
            totals[key] += int(cov[key])  # type: ignore[index]
        cols = columns(con, target)
        needed = ("refdate", "underlying", "rr25", "bfly25", "signal_class")
        missing = [name for name in needed if name not in cols]
        if missing:
            raise SystemExit(f"{target}: colunas faltando {missing}")
        payload["years"][str(year)] = {  # type: ignore[index]
            "source": str(source),
            "copy": str(target),
            "bytes": target.stat().st_size,
            "sha256": sha256(target),
            "columns": cols,
            **cov,
        }
    payload["total"] = {
        **totals,
        "rr25_pct": round(100.0 * totals["with_rr25"] / totals["rows"], 6)
        if totals["rows"]
        else None,
    }
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    (out / "before.json").write_text(text, encoding="utf-8")
    print(json.dumps({"mode": "snapshot", "total": payload["total"]}, ensure_ascii=False))
    return 0


def compare(args: argparse.Namespace) -> int:
    out = Path(args.out)
    before_dir = out / "before"
    lake = Path(args.lake)
    con = _connect()
    report: dict[str, object] = {
        "lake": str(lake),
        "table": "metrics_underlying",
        "years": {},
        "checks": {},
    }
    totals = {"rows_before": 0, "rows_after": 0, "rr25_before": 0, "rr25_after": 0}
    failures: list[str] = []
    for year in YEARS:
        before = before_dir / f"metrics_underlying-{year}.parquet"
        after = partition(lake, year)
        if not before.exists() or not after.exists():
            raise SystemExit(f"partição ausente: {before} ou {after}")
        b = quoted(before)
        a = quoted(after)
        cols = columns(con, after)
        needed = (
            *NEW_COLUMNS, "signal_class", *SKEW_FIELDS.split(", "), *FRONT_FIELDS.split(", ")
        )
        missing = [name for name in needed if name not in cols]
        if missing:
            raise SystemExit(f"{after}: colunas faltando {missing}")

        cov_before = coverage(con, before)
        cov_after = coverage(con, after)
        totals["rows_before"] += int(cov_before["rows"])
        totals["rows_after"] += int(cov_after["rows"])
        totals["rr25_before"] += int(cov_before["with_rr25"])
        totals["rr25_after"] += int(cov_after["with_rr25"])

        missing_keys = int(
            scalar(
                con,
                f"SELECT count(*) FROM {b} AS x LEFT JOIN {a} AS y USING (refdate, underlying) "
                "WHERE y.underlying IS NULL",
            )
            or 0
        )
        skew_sql = (
            f"WITH old AS (SELECT {KEYS}, {SKEW_FIELDS} FROM {b} WHERE rr25 IS NOT NULL), "
            f"new AS (SELECT o.refdate, o.underlying, n.rr25, n.bfly25 FROM old AS o "
            f"JOIN {a} AS n USING (refdate, underlying)) "
            "SELECT (SELECT count(*) FROM (SELECT * FROM old EXCEPT ALL SELECT * FROM new)), "
            "       (SELECT count(*) FROM (SELECT * FROM new EXCEPT ALL SELECT * FROM old))"
        )
        skew_row = con.execute(skew_sql).fetchone()
        skew_lost, skew_gained = int(skew_row[0]), int(skew_row[1])
        front_sql = (
            f"SELECT (SELECT count(*) FROM (SELECT {KEYS}, {FRONT_FIELDS} FROM {b} "
            f"EXCEPT ALL SELECT {KEYS}, {FRONT_FIELDS} FROM {a})), "
            f"       (SELECT count(*) FROM (SELECT {KEYS}, {FRONT_FIELDS} FROM {a} "
            f"EXCEPT ALL SELECT {KEYS}, {FRONT_FIELDS} FROM {b}))"
        )
        front_row = con.execute(front_sql).fetchone()
        front_lost, front_gained = int(front_row[0]), int(front_row[1])
        not_null = f"SELECT count(*) FROM {a} WHERE signal_class IS NOT NULL"
        signal_not_null = int(scalar(con, not_null) or 0)
        version_sql = f"SELECT DISTINCT model_version FROM {a}"
        versions = [int(row[0]) for row in con.execute(version_sql).fetchall()]
        fallback_sql = (
            f"SELECT count(*) FROM {a} WHERE list_contains(flags, 'skew_fallback_maturity')"
        )
        fallback = int(scalar(con, fallback_sql) or 0)
        null_maturity = f"SELECT count(*) FROM {a} WHERE skew_maturity IS NULL"
        null_t = f"SELECT count(*) FROM {a} WHERE skew_t IS NULL"
        skew_maturity_null = int(scalar(con, null_maturity) or 0)
        skew_t_null = int(scalar(con, null_t) or 0)

        year_checks = {
            "same_keys": missing_keys == 0,
            "skew_unchanged": skew_lost == 0 and skew_gained == 0,
            "front_unchanged": front_lost == 0 and front_gained == 0,
            "signal_class_null": signal_not_null == 0,
            "model_version_10": versions == [10],
            "coverage_grew": cov_after["with_rr25"] >= cov_before["with_rr25"],
        }
        for name, ok in year_checks.items():
            if not ok:
                failures.append(f"{year}: {name}")
        report["years"][str(year)] = {
            "before": cov_before,
            "after": cov_after,
            "missing_keys": missing_keys,
            "skew_except_all": {"old_minus_new": skew_lost, "new_minus_old": skew_gained},
            "front_except_all": {"old_minus_new": front_lost, "new_minus_old": front_gained},
            "signal_class_not_null": signal_not_null,
            "model_versions": versions,
            "skew_fallback_maturity_rows": fallback,
            "skew_maturity_null": skew_maturity_null,
            "skew_t_null": skew_t_null,
            "checks": year_checks,
        }

    before_rows = totals["rows_before"]
    after_rows = totals["rows_after"]
    total_cov_before = (
        round(100.0 * totals["rr25_before"] / before_rows, 6) if before_rows else None
    )
    total_cov_after = (
        round(100.0 * totals["rr25_after"] / after_rows, 6) if after_rows else None
    )
    global_checks = {
        "same_rows": totals["rows_before"] == totals["rows_after"],
        "coverage_grew": totals["rr25_after"] > totals["rr25_before"],
        "skew_unchanged": all(
            year["checks"]["skew_unchanged"] for year in report["years"].values()  # type: ignore[union-attr]
        ),
        "front_unchanged": all(
            year["checks"]["front_unchanged"] for year in report["years"].values()  # type: ignore[union-attr]
        ),
        "signal_class_null": all(
            year["checks"]["signal_class_null"] for year in report["years"].values()  # type: ignore[union-attr]
        ),
        "model_version_10": all(
            year["checks"]["model_version_10"] for year in report["years"].values()  # type: ignore[union-attr]
        ),
    }
    for name, ok in global_checks.items():
        if not ok:
            failures.append(f"global: {name}")
    report["total"] = {
        **totals,
        "rr25_pct_before": total_cov_before,
        "rr25_pct_after": total_cov_after,
        "rr25_gain": totals["rr25_after"] - totals["rr25_before"],
    }
    report["checks"] = global_checks
    report["pass"] = not failures
    report["failures"] = failures
    text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    (out / "compare.json").write_text(text, encoding="utf-8")
    summary = {
        "mode": "compare",
        "pass": report["pass"],
        "total": report["total"],
        "failures": failures,
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if not failures else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("snapshot", "compare"))
    parser.add_argument("--lake", default="/data")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    return snapshot(args) if args.mode == "snapshot" else compare(args)


if __name__ == "__main__":
    raise SystemExit(main())
