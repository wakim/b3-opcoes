"""Prova: o `prepare` novo grava o mesmo lake que o código anterior (sem rede).

Uso (container `test`, código antigo montado em /old/src):

    python scripts/prepare_equivalence.py --old-src /old/src --out /data/bench/x.json

1. Copia o lake oficial duas vezes (`/tmp/eq-old`, `/tmp/eq-new`) e apaga a última
   sessão de `metrics_underlying`/`metrics_stock` nas duas (o ciclo calcula
   métrica e contexto de uma sessão).
2. Roda `scripts/prepare_bench.py` com o código antigo e com o novo — mesmo
   `MockTransport`, mesmo `now` — cada um num subprocesso.
3. Compara cada tabela do lake por conteúdo (`EXCEPT ALL` nos dois sentidos, via
   duckdb; sha256 não prova valor — AGENTS, F15), o relatório de liquidez byte a
   byte e as contagens do `prepare_state`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import duckdb

TABLES = (
    "raw_cotahist",
    "legs",
    "strike_events",
    "rates_di",
    "earnings",
    "corporate_actions",
    "open_interest",
    "trades_bdi",
    "fx",
    "lending",
    "sector_map",
    "metrics_series",
    "metrics_underlying",
    "metrics_term",
    "metrics_stock",
)
# Carimbos de parede (não são dado): `corporate_actions` regrava `last_seen_at`.
IGNORE = {"corporate_actions": ("first_seen_at", "last_seen_at")}


def run(src: str, lake: str, out: str, now: str) -> dict:
    env = dict(os.environ, PYTHONPATH=src)
    cmd = [
        sys.executable,
        "scripts/prepare_bench.py",
        "--copy",
        lake,
        "--out",
        out,
        "--drop-last",
        "--now",
        now,
    ]
    subprocess.run(cmd, env=env, check=True, stdout=subprocess.DEVNULL)
    return json.loads(Path(out).read_text(encoding="utf-8"))


def compare_table(con: duckdb.DuckDBPyConnection, table: str, a: Path, b: Path) -> dict:
    files_a = sorted(str(p) for p in (a / table).rglob("*.parquet"))
    files_b = sorted(str(p) for p in (b / table).rglob("*.parquet"))
    if not files_a and not files_b:
        return {"status": "absent"}
    if [Path(f).relative_to(a) for f in files_a] != [Path(f).relative_to(b) for f in files_b]:
        return {"status": "files_differ", "a": files_a, "b": files_b}
    cols = [
        row[0]
        for row in con.execute(
            "DESCRIBE SELECT * FROM read_parquet($p, hive_partitioning=false)", {"p": files_a}
        ).fetchall()
        if row[0] not in IGNORE.get(table, ())
    ]
    select = ", ".join(f'"{c}"' for c in cols)
    query = (
        f"SELECT count(*) FROM (SELECT {select} FROM read_parquet($a, hive_partitioning=false) "
        f"EXCEPT ALL SELECT {select} FROM read_parquet($b, hive_partitioning=false))"
    )
    only_a = con.execute(query, {"a": files_a, "b": files_b}).fetchall()[0][0]
    only_b = con.execute(query, {"a": files_b, "b": files_a}).fetchall()[0][0]
    rows = con.execute(
        "SELECT count(*) FROM read_parquet($a, hive_partitioning=false)", {"a": files_a}
    ).fetchall()[0][0]
    return {
        "status": "equal" if only_a == only_b == 0 else "DIFFER",
        "rows": rows,
        "only_old": only_a,
        "only_new": only_b,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--old-src", required=True)
    parser.add_argument("--new-src", default="/app/src")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    now = (datetime.now() + timedelta(days=1)).replace(microsecond=0).isoformat()

    old_lake, new_lake = Path("/tmp/eq-old"), Path("/tmp/eq-new")
    report: dict = {"now": now}
    report["old"] = run(args.old_src, str(old_lake), "/tmp/eq-old.json", now)
    report["new"] = run(args.new_src, str(new_lake), "/tmp/eq-new.json", now)

    con = duckdb.connect()
    con.execute("SET memory_limit = '900MB'")
    report["tables"] = {t: compare_table(con, t, old_lake, new_lake) for t in TABLES}

    reports = sorted((old_lake / "out").glob("relatorio-liquidez-*.md"))
    report["liquidity_report"] = [
        {
            "file": p.name,
            "equal": hashlib.sha256(p.read_bytes()).hexdigest()
            == hashlib.sha256((new_lake / "out" / p.name).read_bytes()).hexdigest(),
        }
        for p in reports
    ]
    state_a = json.loads((old_lake / "prepare_state.json").read_text(encoding="utf-8"))
    state_b = json.loads((new_lake / "prepare_state.json").read_text(encoding="utf-8"))
    keys = (
        "counts_by_market",
        "universe",
        "universe_session",
        "liquidity",
        "open_interest",
        "oi_date",
        "earnings",
        "rates",
        "cotahist",
    )
    report["prepare_state"] = {
        key: state_a.get(key) == state_b.get(key)
        or {"old": state_a.get(key), "new": state_b.get(key)}
        for key in keys
    }
    for key in ("liquidity",):  # o caminho do relatório inclui o diretório da cópia
        a, b = dict(state_a.get(key) or {}), dict(state_b.get(key) or {})
        a.pop("report", None)
        b.pop("report", None)
        report["prepare_state"][key] = a == b or {"old": a, "new": b}
    ingest_a = json.loads((old_lake / "ingest_state.json").read_text(encoding="utf-8"))
    ingest_b = json.loads((new_lake / "ingest_state.json").read_text(encoding="utf-8"))
    report["ingest_state_equal_except_updated_at"] = {
        k: v for k, v in ingest_a.items() if k != "updated_at"
    } == {k: v for k, v in ingest_b.items() if k != "updated_at"}
    report["lines_old"] = report["old"].pop("lines")
    report["lines_new"] = report["new"].pop("lines")

    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    differ = [t for t, r in report["tables"].items() if r["status"] not in ("equal", "absent")]
    print(json.dumps({t: r["status"] for t, r in report["tables"].items()}))
    print("liquidity_report", report["liquidity_report"])
    print("prepare_state", {k: v is True for k, v in report["prepare_state"].items()})
    print("ingest_state_equal", report["ingest_state_equal_except_updated_at"])
    print("wall old/new", report["old"]["wall_seconds"], report["new"]["wall_seconds"])
    print("RESULT=" + ("IDENTICAL" if not differ else "DIFFERENT " + ",".join(differ)))
    return 0 if not differ else 1


if __name__ == "__main__":
    raise SystemExit(main())
