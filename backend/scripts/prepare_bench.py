"""Cronometra o `run_prepare` inteiro sem rede, numa CÓPIA do lake.

Uso (dentro do container `test`, lake oficial em `/data`, só leitura):

    python scripts/prepare_bench.py --copy /tmp/lake --out /data/bench/x.json \
        [--net empty|fail] [--sleep virtual|real] [--hang bdi:OpenPositionsEquities] \
        [--drop-last]

- A cópia (`--copy`) recebe o `run_prepare`; o `/data` oficial nunca é escrito.
- `httpx.MockTransport` responde: 304 a todo GET condicional (COTAHIST, CVM);
  `--net empty` = 200 com corpo vazio/neutro (o estágio roda e não acha dado),
  `--net fail` = 503 instantâneo (o estágio re-tenta e falha).
- `--sleep virtual` troca `time.sleep` dos módulos por um contador: separa o
  custo de CPU do custo de espera (retry, intervalo entre chamadas).
- `--hang FONTE` faz a fonte (rótulo de `b3o.timing.source_label`) dormir o
  timeout de leitura do client e levantar `ReadTimeout` — o pior caso real.
- `--drop-last` apaga a última sessão de `metrics_underlying`/`metrics_stock`
  da cópia, para o ciclo calcular métrica e contexto de uma sessão nova.
- Diário e filtros (PostgreSQL) são trocados por no-op: o bench não escreve
  no journal oficial.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import httpx

REAL_SLEEP = time.sleep
SLEEPS: Counter[str] = Counter()
SLEEP_LOCK = threading.Lock()
EXCLUDE = {"out", "bench", "tmp"}


def virtual_sleep(seconds: float) -> None:
    frame = sys._getframe(1)
    where = frame.f_globals.get("__name__", "?")
    with SLEEP_LOCK:
        SLEEPS[where] += float(seconds)


def copy_lake(src: Path, dst: Path) -> float:
    started = time.perf_counter()
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    for item in src.iterdir():
        if item.name in EXCLUDE:
            continue
        if item.is_dir():
            shutil.copytree(item, dst / item.name, copy_function=shutil.copyfile)
        else:
            shutil.copyfile(item, dst / item.name)
    (dst / "out").mkdir()
    return time.perf_counter() - started


def drop_last_session(lake: Path) -> dict[str, str]:
    """Remove a última sessão preservando o schema do arquivo (sem coluna `year`)."""
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    dropped: dict[str, str] = {}
    for table in ("metrics_underlying", "metrics_stock"):
        path = sorted((lake / table).glob("year=*/part-0.parquet"))[-1]
        data = pq.ParquetFile(path).read()
        last = pc.max(data["refdate"]).as_py()
        kept = data.filter(pc.less(data["refdate"], last))
        tmp = path.with_name("part-0.new.parquet")
        pq.write_table(kept, tmp, compression="snappy")
        os.replace(tmp, path)
        dropped[table] = str(last)
    return dropped


def make_handler(net: str, hang: str | None, latency: dict[str, float] | None = None):
    try:
        from b3o.timing import source_label
    except ImportError:  # código anterior à instrumentação: o rótulo vem do arquivo novo
        import importlib.util

        spec = importlib.util.spec_from_file_location("_timing", "/app/src/b3o/timing.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        source_label = module.source_label

    def handler(request: httpx.Request) -> httpx.Response:
        label = source_label(request)
        for prefix, seconds in (latency or {}).items():
            if label.startswith(prefix):
                REAL_SLEEP(seconds)
        if hang and label == hang:
            read = (request.extensions.get("timeout") or {}).get("read") or 120.0
            REAL_SLEEP(float(read))
            raise httpx.ReadTimeout("bench: leitura estourou", request=request)
        if request.method == "GET" and (
            "If-None-Match" in request.headers or "If-Modified-Since" in request.headers
        ):
            return httpx.Response(304)
        if net == "fail":
            return httpx.Response(503, text="bench")
        if label.startswith("b3_listados"):
            return httpx.Response(200, json={})
        if label.startswith("bdi:"):
            return httpx.Response(200, text="Nenhum resultado\n")
        return httpx.Response(200, content=b"")

    return handler


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default="/data")
    parser.add_argument("--copy", default="/tmp/lake")
    parser.add_argument("--out", required=True)
    parser.add_argument("--net", choices=("empty", "fail", "real"), default="empty")
    parser.add_argument("--sleep", choices=("virtual", "real"), default="virtual")
    parser.add_argument("--hang", default=None)
    parser.add_argument("--drop-last", action="store_true")
    parser.add_argument("--reuse-copy", action="store_true")
    parser.add_argument(
        "--latency",
        action="append",
        default=[],
        help="FONTE=segundos por requisição (prefixo do rótulo), ex. bdi:OpenPositionsEquities=173",
    )
    parser.add_argument("--watch", action="store_true", help="skip_unchanged=True (watch)")
    parser.add_argument("--now", default=None, help="ISO; default = agora + 1 dia")
    args = parser.parse_args()

    lake = Path(args.copy)
    copy_s = 0.0 if args.reuse_copy else copy_lake(Path(args.source), lake)
    dropped = drop_last_session(lake) if args.drop_last else {}
    os.environ["B3_DATA_DIR"] = str(lake)

    if args.sleep == "virtual":
        time.sleep = virtual_sleep  # type: ignore[assignment]

    from b3o import cli
    from b3o.config import load_config

    cli.evaluate_predictions = lambda service, as_of: _Nothing()  # type: ignore[assignment]
    cli._evaluate_filters = lambda config, service, session: {  # type: ignore[assignment]
        "session": session.isoformat(),
        "filters": 0,
    }

    config = load_config(Path("config.yaml"))
    assert config.data_dir == lake, config.data_dir
    latency = {k: float(v) for k, v in (item.split("=", 1) for item in args.latency)}
    transport = (
        None
        if args.net == "real"  # rede de verdade, ainda escrevendo só na cópia
        else httpx.MockTransport(make_handler(args.net, args.hang, latency))
    )
    started = time.perf_counter()
    result = cli.run_prepare(
        config,
        client_factory=lambda: cli.build_client(transport=transport),
        skip_unchanged=args.watch,
        now=(  # proventos/agenda/setor rodam de novo
            datetime.fromisoformat(args.now) if args.now else cli._now() + timedelta(days=1)
        ),
    )
    ready = time.perf_counter() - started
    # Código novo: a coleta de proventos roda fora do caminho crítico; o
    # `prepare` avulso espera por ela no fim. O antigo não tem `background`.
    background = getattr(result, "background", None)
    if background is not None:
        background.wait()
    wall = time.perf_counter() - started
    state = json.loads((lake / "prepare_state.json").read_text(encoding="utf-8"))
    report = {
        "args": vars(args),
        "python": sys.version,
        "gil_enabled": getattr(sys, "_is_gil_enabled", lambda: True)(),
        "copy_seconds": round(copy_s, 1),
        "dropped": dropped,
        "ready_seconds": round(ready, 2),  # métricas/stock/filtros/sidecar gravados
        "wall_seconds": round(wall, 2),  # fim do processo (coleta de proventos incluída)
        "ca_stage": next(
            (s for s in state.get("stages") or [] if s.get("stage") == "corporate_actions"),
            None,
        ),
        "corporate_actions": state.get("corporate_actions"),
        "exit_code": result.exit_code,
        "stages": state.get("stages"),
        "http": state.get("http"),
        "virtual_sleep_seconds": {k: round(v, 1) for k, v in sorted(SLEEPS.items())},
        "virtual_sleep_total": round(sum(SLEEPS.values()), 1),
        "rss_peak_mib": state.get("rss_peak_mib"),
        "failures": [f.get("stage") for f in state.get("failures") or []],
        "f15_failures": [f.get("stage") for f in state.get("f15_failures") or []],
        "lines": result.lines,
    }
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: report[k] for k in ("ready_seconds", "wall_seconds",
                                               "virtual_sleep_total", "rss_peak_mib",
                                               "exit_code")}))
    for stage in report["stages"] or []:
        print(f"  {stage['stage']:<24} {stage['seconds']:>8.2f}  {stage['outcome']}"
              + (f"  {stage.get('note')}" if stage.get("note") else ""))
    return 0


class _Nothing:
    def to_dict(self) -> dict[str, int]:
        return {"evaluated": 0}


if __name__ == "__main__":
    raise SystemExit(main())
