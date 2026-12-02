"""F15.10 — sha256 das partições `metrics_*` para a prova de não regressão.

Roda no `test`:

    podman compose run --rm test python scripts/f15_hash_metrics.py

Não importa `b3o`: lê os Parquet do lake com DuckDB e imprime um JSON com o
sha256 de cada arquivo de `metrics_series`, `metrics_underlying`, `metrics_term` e
`metrics_stock` (as três primeiras provam que a F15 não mexeu no que existia; a
quarta é a tabela nova, cujo sha também tem de ser estável entre backfill e
`--date`).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

TABLES = ("metrics_series", "metrics_underlying", "metrics_term", "metrics_stock")
DATA_DIR = Path("/data")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    result: dict[str, dict[str, object]] = {}
    for table in TABLES:
        files = sorted((DATA_DIR / table).glob("year=*/part-0.parquet"))
        result[table] = {
            "files": {
                str(path.relative_to(DATA_DIR)): {
                    "sha256": sha256(path),
                    "bytes": path.stat().st_size,
                }
                for path in files
            },
            "total_bytes": sum(path.stat().st_size for path in files),
        }
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
