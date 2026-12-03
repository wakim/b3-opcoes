"""F18.4 — sonda a agenda macro e, com `--apply`, atualiza a do **lake**.

A agenda mora em `<data_dir>/macro_calendar.yaml` (a da imagem é semente, copiada
no primeiro uso). O `prepare-watch` chama a mesma rotina `b3o.ingest.macro` 1×/dia;
este script é a execução manual (sempre sonda, mesmo que o watch já tenha rodado
hoje, e só grava com `--apply`).

Fontes (as mesmas do YAML): IBGE `…/api/v3/calendario/9256` (IPCA, filtro
`produto_id == 9256`) e a página de calendário do Fed (FOMC). **Copom não tem
leitor automático** (SPA sem as datas no HTML; F17.7) e **payroll foi cortado**
(S4 `fail`). Nada é inventado; datas existentes nunca são apagadas ou editadas.

Uso (no serviço `test`):

    podman compose run --rm test python scripts/macro_refresh.py            # sonda e relata
    podman compose run --rm test python scripts/macro_refresh.py --apply    # e grava no lake

Relatório em `<data-dir>/out/f18-macro-fontes-<última sessão>.json`. Exit 0 mesmo
com fonte fora do ar (o ciclo não pode quebrar por isso); 1 só para uso/escrita.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from b3o.ingest.macro import default_client, refresh_macro_calendar
from b3o.query.service import QueryService


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="grava o YAML do lake")
    parser.add_argument("--data-dir", type=Path, default=Path("/data"))
    parser.add_argument("--out", type=Path, default=None, help="padrão: <data-dir>/out")
    args = parser.parse_args()

    service = QueryService(args.data_dir)
    lake = service.lake_calendar()
    if not lake:
        print("lake vazio: não há sessão de referência", file=sys.stderr)
        return 1
    session, lake_start = lake[-1], lake[0]
    out_dir = args.out or args.data_dir / "out"
    out_dir.mkdir(parents=True, exist_ok=True)

    with default_client() as client:
        result = refresh_macro_calendar(
            args.data_dir,
            today=date.today(),
            session=session,
            lake_start=lake_start,
            client=client,
            apply=args.apply,
            force=True,
        )

    report = {
        "session": session.isoformat(),
        "lake_start": lake_start.isoformat(),
        "applied": result.applied,
        "added": [{"date": day.isoformat(), "kind": kind} for day, kind in result.added],
        "in_yaml_not_in_source": [
            {"date": day.isoformat(), "kind": kind} for day, kind in result.missing
        ],
        "valid_until": result.valid_until.isoformat() if result.valid_until else None,
        "calendar": str(result.calendar_path) if result.calendar_path else None,
        "backup": str(result.backup) if result.backup else None,
        "sources": result.sources,
        "error": result.error.to_dict() if result.error is not None else None,
        "note": (
            "IPCA e FOMC são as únicas fontes automáticas; Copom não é parseável "
            "e payroll foi cortado (S4)."
        ),
    }
    target = out_dir / f"f18-macro-fontes-{session.isoformat()}.json"
    target.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "added": report["added"],
                "valid_until": report["valid_until"],
                "applied": report["applied"],
                "error": report["error"],
            },
            ensure_ascii=False,
        )
    )
    print(f"relatório: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
