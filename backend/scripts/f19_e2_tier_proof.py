"""Prova da costura ADR-110: a integração usa a função única de tier.

Compara, para as 11.153 séries de 02/12/2026, o `liquidity_tier`/flags publicados
pela `QueryService.entry_sheets` com a medição independente do Pacote F19.11
(mesmos insumos crus: `trades_5d` do COTAHIST e book `bid/ask` do dia). A prova
fecha com A 93 / B 174 / C 10.886 e zero divergências, inclusive no limite de
spread 20% (que é B, não C). Importa `b3o` — é a camada integrada, não a prova
independente de fórmula (essa é `f19_e2_percentile_proof.py`).
"""

import json
from datetime import date
from pathlib import Path

import duckdb

from b3o.derive.liquidity import liquidity_tier
from b3o.query.service import QueryService

DAY = date(2026, 12, 2)
s = QueryService(Path("/data"))
rows = s.entry_sheets(date=DAY, tier="C", max_rows=60)
service_rows = {}
for offset in range(0, 11153, 60):
    page = s.entry_sheets(date=DAY, tier="C", max_rows=60, offset=offset)
    for r in page.rows:
        service_rows[(r.ticker, r.maturity)] = (
            r.liquidity_tier,
            [
                flag
                for flag in r.flags
                if flag.startswith("tier_")
                or flag in ("no_book", "spread_missing", "thin_trades", "trades_unavailable")
            ],
        )
    if not page.rows:
        break

con = duckdb.connect()
raw = "/data/raw_cotahist/year=2026/part-0.parquet"
metrics = "/data/metrics_series/year=2026/part-0.parquet"
days = [r[0] for r in con.execute(
    "SELECT refdate FROM (SELECT DISTINCT refdate FROM read_parquet($raw) WHERE refdate <= $day)"
    " ORDER BY refdate DESC LIMIT 5", {"raw": raw, "day": DAY}
).fetchall()]
days = sorted(days)
flows = con.execute(
    """
    WITH ranked AS (
      SELECT ticker, refdate, trades, best_bid, best_ask,
             row_number() OVER (PARTITION BY ticker, refdate ORDER BY volume DESC) AS rn
      FROM read_parquet($raw)
      WHERE tpmerc IN ('070','080') AND refdate IN (SELECT unnest($days::DATE[]))
    )
    SELECT ticker, SUM(trades),
           MAX(CASE WHEN refdate = $day THEN best_bid END),
           MAX(CASE WHEN refdate = $day THEN best_ask END)
    FROM ranked WHERE rn = 1 GROUP BY ticker
    """,
    {"raw": raw, "days": days, "day": DAY},
).fetchall()
flow = {str(t): (int(n), b, a) for t, n, b, a in flows}
series = con.execute(
    "SELECT ticker, maturity, is_liquid FROM read_parquet($metrics) WHERE refdate=$day",
    {"metrics": metrics, "day": DAY},
).fetchall()

counts = {"A": 0, "B": 0, "C": 0, None: 0}
mismatches = []
for ticker, maturity, is_liquid in series:
    trades, bid, ask = flow.get(str(ticker), (0, None, None))
    both = bid is not None and ask is not None and int(bid) > 0 and int(ask) > 0
    spread = None
    if both:
        b, a = float(bid), float(ask)
        spread = (a - b) / ((b + a) / 2.0) * 100.0
    tier, flags = liquidity_tier(
        is_liquid=bool(is_liquid), trades_5d=trades, has_both_books=both, spread_pct=spread
    )
    counts[tier] = counts.get(tier, 0) + 1
    key = (str(ticker), maturity)
    got = service_rows.get(key)
    if got is None or got[0] != tier or got[1] != flags:
        mismatches.append((key, tier, flags, got, trades, bid, ask, spread))
print("counts", counts)
print("service rows", len(service_rows), "mismatches", len(mismatches))
for item in mismatches[:20]:
    print(item)
report = {
    "session": DAY.isoformat(),
    "counts": counts,
    "service_rows": len(service_rows),
    "mismatches": len(mismatches),
    "samples": [list(map(str, item)) for item in mismatches[:20]],
    "pass": counts == {"A": 93, "B": 174, "C": 10886, None: 0}
    and len(service_rows) == 11153
    and not mismatches,
}
Path("/data/out/f19-e2-2026-12-03/tier_proof.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
print(f"RESULT={'PASS' if report['pass'] else 'FAIL'}")
