"""F19.13 — baixa a classificação setorial da B3 e, com `--apply`, grava o mapa.

O mapa mora em `<data_dir>/sector_map/part-0.parquet` (retrato, não série) e o
bruto em `<data_dir>/sector_map/raw/classification-AAAA-MM-DD.xlsx` quando o
SHA-256 muda. O `prepare-watch` chama a mesma rotina `b3o.ingest.sector` 1× por
semana (no máximo 1 tentativa por dia de parede); este script é a execução
manual — **sempre sonda**, mesmo que o watch já tenha rodado hoje, e só grava
com `--apply`.

Fonte (e única): `GetDownloadIndustryClassification` da SPA de Empresas
Listadas da B3, autorizada pelo dono em 03/12/2026 (ADR-111). Nada de setor
derivado de nome/ticker; o parser é `b3o.derive.sector`.

Uso (no serviço `test`):

    podman compose run --rm test python scripts/sector_refresh.py            # sonda e relata
    podman compose run --rm test python scripts/sector_refresh.py --apply    # e grava no lake
    podman compose run --rm test python scripts/sector_refresh.py --apply --force

Relatório em `<data-dir>/out/f19-13-<hoje>/refresh.json`. Exit 0 mesmo com a
fonte fora do ar (o ciclo não pode quebrar por isso); 1 só para uso/escrita.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

from b3o.ingest.sector import (
    classification_url,
    default_client,
    map_path,
    raw_dir,
    read_state,
    refresh_sector_map,
    state_path,
)


def report_of(result: Any) -> dict[str, Any]:
    report = result.report
    return {
        "codes": report.codes if report else 0,
        "sectors": report.sectors if report else 0,
        "subsectors": report.subsectors if report else 0,
        "segments": report.segments if report else 0,
        "blocks": report.blocks if report else 0,
        "header_rows": report.header_rows if report else 0,
        "empty_rows": report.empty_rows if report else 0,
        "bad_codes": list(report.bad_codes) if report else [],
        "duplicate_codes": list(report.duplicate_codes) if report else [],
        "incomplete_blocks": list(report.incomplete_blocks) if report else [],
        "unnamed_rows": report.unnamed_rows if report else 0,
        "valid": bool(report.valid) if report else False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="grava o mapa do lake")
    parser.add_argument(
        "--force",
        action="store_true",
        help="mantém a sondagem mesmo com o pulo semanal (o script manual já sonda sempre)",
    )
    parser.add_argument("--data-dir", type=Path, default=Path("/data"))
    parser.add_argument(
        "--out", type=Path, default=None, help="padrão: <data-dir>/out/f19-13-<hoje>"
    )
    args = parser.parse_args()

    today = date.today()
    out_dir = args.out or args.data_dir / "out" / f"f19-13-{today.isoformat()}"
    out_dir.mkdir(parents=True, exist_ok=True)

    with default_client() as client:
        result = refresh_sector_map(
            args.data_dir,
            today=today,
            client=client,
            apply=args.apply,
            force=True,
        )

    counts = report_of(result)
    state = read_state(args.data_dir)
    raw_files = sorted(
        str(path) for path in raw_dir(args.data_dir).glob("classification-*.xlsx")
    ) if raw_dir(args.data_dir).is_dir() else []
    report = {
        "date": today.isoformat(),
        "applied": result.applied,
        "skipped": result.skipped,
        "snapshot_on": result.snapshot_on.isoformat() if result.snapshot_on else None,
        "snapshot_source": result.snapshot_source,
        "source": result.source,
        "counts": counts,
        "map": str(map_path(args.data_dir)),
        "map_sha256": _sha(map_path(args.data_dir)),
        "raw": str(result.raw_path) if result.raw_path else None,
        "raw_files": raw_files,
        "state_path": str(state_path(args.data_dir)),
        "state": state,
        "error": result.error.to_dict() if result.error is not None else None,
        "url": classification_url(),
        "note": (
            "coleta autorizada pelo dono em 03/12/2026 (ADR-111); o mapa é um "
            "retrato semanal e não altera model_version"
        ),
    }
    target = out_dir / "refresh.json"
    target.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "applied": report["applied"],
                "codes": counts["codes"],
                "sectors": counts["sectors"],
                "snapshot_on": report["snapshot_on"],
                "snapshot_source": report["snapshot_source"],
                "sha256": report["source"].get("sha256"),
                "bytes": report["source"].get("bytes"),
                "valid": counts["valid"],
                "error": report["error"],
            },
            ensure_ascii=False,
        )
    )
    print(f"relatório: {target}")
    if result.error is not None and args.apply:
        print(f"mapa anterior preservado em {map_path(args.data_dir)}", file=sys.stderr)
    return 1 if (args.apply and result.error is not None) else 0


def _sha(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest().upper()
    except OSError:
        return None


if __name__ == "__main__":
    raise SystemExit(main())
