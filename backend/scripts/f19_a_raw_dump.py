"""Auxilia a prova da F19-A: despeja os valores **sem arredondar** da QueryService.

Este script **importa `b3o`** (é o lado produtor); o recálculo independente
(`entry_sheet_recalc.py`) não importa e compara os números por fora.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from datetime import date
from pathlib import Path

from b3o.query.service import QueryService

SESSION = date(2026, 12, 2)
TARGETS = ("PETRA456", "PETRL14", "VALEL1")
OUT = Path("/data/out/f19-a-2026-12-03/raw-service.json")


def main() -> None:
    service = QueryService(Path(os.environ.get("B3_DATA_DIR", "/data")))
    result = service.entry_sheets(date=SESSION, tickers=list(TARGETS), max_rows=60)
    payload = {
        "session": SESSION.isoformat(),
        "model_version": result.model_version,
        "rows": {
            row.ticker: asdict(row)
            for row in result.rows
            if row.ticker in TARGETS
        },
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(f"raw-service.json: {len(payload['rows'])} séries, {OUT.stat().st_size} bytes")


if __name__ == "__main__":
    main()
