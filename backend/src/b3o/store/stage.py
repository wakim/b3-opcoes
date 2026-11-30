"""Cópia local, só leitura, das tabelas de entrada do `b3o metrics --backfill`.

O backfill consulta o lake ~10 vezes por sessão (`options_on`, `option_trades_on`,
`rates_curve`, `open_interest_on`, ...), e cada consulta do DuckDB abre e confere
os Parquets do ano. No Windows o bind `./data` é servido pelo `podman.exe machine
server9p`, que custa ~30 ms e **vaza ~18 handles por operação de metadado**
(`stat`/`open`; medido em 30/11/2026 — AGENTS, "Armadilhas do F10"). Ler os bytes
é barato; abrir é caro. Copiar as ~270 MB de entrada uma vez para o disco local
do container troca dezenas de milhares de aberturas no bind por algumas dezenas.

O conteúdo é byte a byte o mesmo (cópia de arquivo, sem reescrever Parquet), e o
`QueryService` sobre a cópia é a mesma camada de consulta de sempre — só muda o
`data_dir` que ela lê.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from b3o.store.lake import PARTITION_FILE

INPUT_TABLES: tuple[str, ...] = (
    "raw_cotahist",
    "legs",
    "rates_di",
    "open_interest",
    "strike_events",
    "earnings",
)
"""Tabelas que o `QueryService` lê no cálculo de métricas (nenhuma de `metrics_*`)."""

_COPY_BUFFER = 8 << 20


def stage_inputs(data_dir: Path, dest: Path, tables: tuple[str, ...] = INPUT_TABLES) -> int:
    """Copia `data_dir/<tabela>/[year=YYYY/]part-0.parquet` para `dest`; devolve os bytes.

    Só o arquivo canônico da partição é copiado (sobra de escrita fica para trás,
    como o `QueryService` já ignora). Tabela ausente fica ausente na cópia: quem
    lê responde como responderia no lake original.
    """
    source_root = Path(data_dir)
    copied = 0
    for table in tables:
        root = source_root / table
        if not root.is_dir():
            continue
        years = sorted(root.glob("year=*"))
        candidates = [root / PARTITION_FILE, *(year / PARTITION_FILE for year in years)]
        for source in candidates:
            if not source.is_file():
                continue
            target = Path(dest) / source.relative_to(source_root)
            target.parent.mkdir(parents=True, exist_ok=True)
            # copyfileobj, não copyfile: no bind o copy_file_range dá EPERM (AGENTS, F5-C)
            with open(source, "rb") as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, _COPY_BUFFER)
            copied += target.stat().st_size
    return copied
