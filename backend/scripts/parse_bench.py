"""Custo de CPU do parse do COTAHIST: 1 thread × N threads × duckdb (experimento).

Uso: python scripts/parse_bench.py [--zip /data/raw/COTAHIST_A2026.ZIP] [--out x.json]

Mede, sobre o mesmo TXT já descomprimido em memória:
- `parse_line` em 1 thread (o que `validate`/`iter_cotahist` pagam por linha);
- o mesmo trabalho dividido em blocos entre 2/4/8 threads (só ganha sem GIL);
- duckdb lendo o TXT de largura fixa com `substr` para as colunas numéricas (o
  `style_of` continua Python — fica fora desta variante, e a contagem confere);
- a releitura do Parquet do ano em `CotahistRow` (o que legs/eventos/liquidez
  pagam a cada `read_cotahist_years`) × o mesmo recorte de 25 sessões pelo duckdb.
"""

from __future__ import annotations

import argparse
import io
import json
import resource
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb

from b3o.ingest.parse import KEPT_MARKETS, parse_line
from b3o.store.lake import cotahist_partition_path, read_cotahist_years


def timed(fn):
    started = time.perf_counter()
    value = fn()
    elapsed = round(time.perf_counter() - started, 2)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    print(f"  {elapsed:>7.2f}s  rss pico {peak} MiB", flush=True)
    return value, elapsed


def parse_chunk(lines: list[str]) -> int:
    count = 0
    for line in lines:
        if line[24:27] not in KEPT_MARKETS:
            continue
        if parse_line(line) is not None:
            count += 1
    return count


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--zip", default="/data/raw/COTAHIST_A2026.ZIP")
    parser.add_argument("--data", default="/data")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    gil = getattr(sys, "_is_gil_enabled", lambda: True)()
    report: dict[str, object] = {"python": sys.version, "gil_enabled": gil}

    txt = Path("/tmp/cotahist.txt")

    def load() -> list[str]:
        # streaming: ler o membro inteiro em bytes estoura a VM no build sem GIL
        kept: list[str] = []
        with zipfile.ZipFile(args.zip) as archive, txt.open("w", encoding="utf-8") as out:
            member = next(n for n in archive.namelist() if n.lower().endswith(".txt"))
            stream = io.TextIOWrapper(archive.open(member), encoding="latin-1", newline="")
            for raw in stream:
                line = raw.rstrip("\r\n")
                out.write(line + "\n")  # duckdb recusa o latin-1 deste arquivo
                if len(line) == 245:
                    kept.append(line)
        return kept

    lines, report["load_s"] = timed(load)
    report["lines"] = len(lines)

    single, report["parse_1_thread_s"] = timed(lambda: parse_chunk(lines))
    report["rows"] = single
    for workers in (2, 4, 8):
        size = -(-len(lines) // workers)
        chunks = [lines[i : i + size] for i in range(0, len(lines), size)]
        with ThreadPoolExecutor(workers) as pool:
            total, secs = timed(lambda c=chunks: sum(pool.map(parse_chunk, c)))
        assert total == single, (total, single)
        report[f"parse_{workers}_threads_s"] = secs

    markets = ",".join(f"'{m}'" for m in sorted(KEPT_MARKETS))
    sql = f"""
        SELECT strptime(substr(l, 3, 8), '%Y%m%d')::DATE AS refdate,
               trim(substr(l, 13, 12)) AS ticker, substr(l, 25, 3) AS tpmerc,
               substr(l, 57, 13)::BIGINT AS open, substr(l, 109, 13)::BIGINT AS close,
               substr(l, 122, 13)::BIGINT AS best_bid, substr(l, 135, 13)::BIGINT AS best_ask,
               substr(l, 148, 5)::BIGINT AS trades, substr(l, 171, 18)::BIGINT AS volume,
               substr(l, 189, 13)::BIGINT AS strike, substr(l, 203, 8) AS maturity,
               substr(l, 211, 7)::BIGINT AS quote_factor, substr(l, 231, 12) AS isin,
               substr(l, 243, 3) AS dist_id
        FROM read_csv('{txt}', columns={{'l': 'VARCHAR'}}, delim='\\x01', header=false,
                      quote='', escape='')
        WHERE substr(l, 1, 2) = '01' AND length(l) = 245 AND substr(l, 25, 3) IN ({markets})
    """
    con = duckdb.connect()
    table, report["duckdb_parse_s"] = timed(lambda: con.sql(sql).to_arrow_table())
    report["duckdb_rows"] = table.num_rows

    year = 2026
    data = Path(args.data)
    _, report["parquet_to_rows_full_year_s"] = timed(
        lambda: sum(1 for _ in read_cotahist_years(data, [year]))
    )
    part = cotahist_partition_path(data, year)
    window = con.execute(
        f"SELECT DISTINCT refdate FROM read_parquet('{part}') ORDER BY refdate DESC LIMIT 25"
    ).fetchall()
    cutoff = min(row[0] for row in window)
    _, report["liquidity_window_python_s"] = timed(
        lambda: sum(1 for row in read_cotahist_years(data, [year]) if row.refdate >= cutoff)
    )
    _, report["liquidity_window_duckdb_s"] = timed(
        lambda: con.execute(
            f"SELECT * FROM read_parquet('{part}') WHERE refdate >= ?", [cutoff]
        ).to_arrow_table().num_rows
    )
    print(json.dumps(report, indent=2))
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
