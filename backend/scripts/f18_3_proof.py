"""Prova da F18.3 (negócios sem truncamento) — independente, sem importar `b3o`.

Critério do PLAN: `trades_full` igual ao COTAHIST em 3 séries abaixo de 100 mil e
maior que 100 mil em B3SA3/BOVA11 (referência B3SA3 27/11 = 113.724 no BDI/OBM).

O script:
- lê `trades_bdi` e `raw_cotahist` do lake com DuckDB (sem `b3o`);
- baixa a **fonte** do BDI por fora (CSV do dia) e compara 5 tickers com a tabela;
- confere a API (`chain` de PETR4 18/12) — `trades_full` presente, igual a
  `trades` em série abaixo de 100 mil e sem `trades_full_unavailable`;
- grava `--out/f18-3-proof.json` e sai não-zero se qualquer check falhar.

    podman compose run --rm test python /app/scripts/f18_3_proof.py \
        --out /data/out/f18-3-2026-12-03
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

import duckdb
import httpx

BDI_URL = "https://arquivos.b3.com.br/bdi/table/export/csv"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0 Safari/537.36"
)
DAY = date(2026, 11, 27)
BASE = os.environ.get("B3_HTTP_URL", "http://app:8083")
DATA = Path(os.environ.get("B3_DATA_DIR", "/data"))


def q(con, sql, *params):
    return con.execute(sql, list(params)).fetchall()


def source_bdi(day: date) -> dict[str, int]:
    """CSV do BDI baixado por fora (parser independente do projeto)."""
    body = {
        "Name": "ConsolidatedTradesEquities",
        "Date": day.isoformat(),
        "FinalDate": day.isoformat(),
        "ClientId": "",
        "Filters": None,
    }
    with httpx.Client(
        headers={"User-Agent": BROWSER_UA, "Accept": "text/csv, */*"},
        timeout=httpx.Timeout(connect=10, read=180, write=180, pool=10),
    ) as client:
        response = client.post(BDI_URL, json=body)
    response.raise_for_status()
    text = response.content.decode("utf-8-sig")
    lines = text.splitlines()
    header_at = next(
        i for i, line in enumerate(lines) if ";" in line and "Instrumento financeiro" in line
    )
    header = [name.strip().lower() for name in lines[header_at].split(";")]
    ticker_at = header.index("instrumento financeiro")
    trades_at = header.index("quantidade de negócios")
    values: dict[str, int] = {}
    for line in lines[header_at + 1 :]:
        fields = line.split(";")
        if len(fields) <= max(ticker_at, trades_at):
            continue
        cell = fields[trades_at].strip()
        if cell in ("", "-"):
            continue
        values[fields[ticker_at].strip()] = int(cell.replace(".", ""))
    return values


def api(path: str, **params) -> dict:
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    url = f"{BASE}{path}" + (f"?{query}" if query else "")
    with urllib.request.urlopen(url, timeout=180) as response:  # noqa: S310 — compose
        return json.load(response)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="/data/out/f18-3-2026-12-03")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect()
    con.execute("SET memory_limit='900MB'")
    con.execute("SET temp_directory='/tmp/duckdb_f18_3'")
    trades = str(DATA / "trades_bdi" / "year=2026" / "part-0.parquet")
    raw = str(DATA / "raw_cotahist" / "year=2026" / "part-0.parquet")

    table = {
        ticker: int(value)
        for ticker, value in q(
            con,
            "SELECT ticker, trades_full FROM read_parquet(?) WHERE refdate = ?",
            trades,
            DAY,
        )
    }
    source = source_bdi(DAY)
    checks: list[dict[str, object]] = []

    def check(name: str, ok: bool, detail: object) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    option_series = ("PETRL44", "PETRL436", "PETRX449")
    for ticker in option_series:
        cotahist = q(
            con,
            "SELECT trades FROM read_parquet(?) WHERE refdate = ? AND ticker = ?"
            " AND tpmerc IN ('070', '080')",
            raw,
            DAY,
            ticker,
        )
        expected = int(cotahist[0][0]) if cotahist else None
        check(
            f"option_{ticker}_below_100k_matches_cotahist",
            expected is not None and expected < 100_000 and table.get(ticker) == expected,
            {"trades_full": table.get(ticker), "cotahist": expected},
        )

    spot = {}
    for ticker in ("B3SA3", "BOVA11"):
        rows = q(
            con,
            "SELECT trades FROM read_parquet(?) WHERE refdate = ? AND ticker = ?"
            " AND tpmerc IN ('010', '020') ORDER BY tpmerc LIMIT 1",
            raw,
            DAY,
            ticker,
        )
        cotahist = int(rows[0][0]) if rows else None
        full = table.get(ticker)
        spot[ticker] = {"trades_full": full, "cotahist": cotahist}
        check(
            f"{ticker}_above_100k_in_bdi_and_truncated_in_cotahist",
            full is not None and full >= 100_000 and cotahist is not None and cotahist != full,
            spot[ticker],
        )

    for ticker in (*option_series, "B3SA3", "BOVA11"):
        check(
            f"{ticker}_table_matches_source",
            table.get(ticker) == source.get(ticker),
            {"table": table.get(ticker), "source": source.get(ticker)},
        )

    chain = api(
        "/api/t/PETR4/chain",
        date=DAY.isoformat(),
        expiry="2026-12-18",
        liquidity="all",
        delta_min=0,
        delta_max=1,
        max_rows=60,
        include_without_delta="true",
        sort="liquidity",
    )["data"]["rows"]
    with_full = [row for row in chain if row.get("trades_full") is not None]
    check(
        "api_chain_exposes_trades_full",
        bool(with_full),
        {"rows": len(chain), "with_trades_full": len(with_full)},
    )
    check(
        "api_chain_trades_full_equals_trades_below_100k_without_flag",
        all(
            row["trades_full"] == row["trades"]
            and row["trades_full"] < 100_000
            and "trades_full_unavailable" not in (row.get("flow_flags") or [])
            for row in with_full
        ),
        {"rows": len(with_full)},
    )
    api_by_ticker = {row["ticker"]: row for row in chain}
    for ticker in option_series:
        row = api_by_ticker.get(ticker)
        if row is not None:
            check(
                f"api_{ticker}_trades_full",
                row.get("trades_full") == table.get(ticker),
                {"api": row.get("trades_full"), "table": table.get(ticker)},
            )

    health = api("/api/health")["data"]
    block = (health.get("f15") or {}).get("trades_bdi") or {}
    check(
        "health_f15_trades_bdi_sem_lacuna_na_janela",
        block.get("last_refdate") == health.get("last_session")
        and block.get("missing_recent") == [],
        block,
    )

    ok = all(item["ok"] for item in checks)
    payload = {
        "ok": ok,
        "session": DAY.isoformat(),
        "option_series": list(option_series),
        "spot": spot,
        "checks": checks,
    }
    (out / "f18-3-proof.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
