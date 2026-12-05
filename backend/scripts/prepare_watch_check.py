"""Prova do watch com a coleta de proventos fora do caminho crítico (sem rede).

Uso (container `test`, lake oficial em `/data`, só leitura):

    python scripts/prepare_watch_check.py --copy /tmp/lake-watch --out /data/bench/x.json

Roda vários ciclos do `run_prepare` NO MESMO PROCESSO, como o `prepare --watch`
(sem esperar a coleta), numa cópia do lake, com `httpx.MockTransport`:

1. **coleta ainda rodando no ciclo seguinte**: o endpoint de proventos fica preso
   num `Event`; o ciclo 1 termina (métricas/stock/sidecar gravados) com a coleta
   em voo; o ciclo 2 (atalho/parcial do watch) e o ciclo 3 (caminho completo)
   rodam com ela em voo — o 3 não abre outra. Solta o endpoint: o resultado
   entra no `prepare_state` sem apagar o que o ciclo 3 gravou;
   ciclo 4 no mesmo dia: pulado (1 coleta por dia de parede);
2. **coleta que falha** (503 em todo emissor): `f15_failures` ganha a entrada,
   `corporate_actions` fica `null` (como antes);
3. **coleta concluída** no mesmo dia depois da falha: re-tenta, grava
   `collected_on` e limpa a falha.

Invariantes conferidas o tempo todo: nunca duas coletas ao mesmo tempo; o
finalize nunca roda junto com a reescrita do `raw_cotahist` nem com outro
finalize, e começa depois da reescrita do ciclo que o iniciou.

Só no teste: `CALL_INTERVAL_SECONDS` vira 0,02 s (o de produção continua 1 s) para
as três coletas caberem em minutos.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare_bench as bench  # noqa: E402

CA_LABEL = "b3_listados:GetListedSupplementCompany"
MODE = {"ca": "ok"}
GATE = threading.Event()
EVENTS: list[tuple[float, str]] = []
LOCK = threading.Lock()
COUNTERS = {"collect_active": 0, "collect_max": 0, "collects": 0, "finalize_active": 0,
            "finalize_max": 0, "write_active": 0, "overlap": 0}


def note(event: str) -> None:
    with LOCK:
        EVENTS.append((time.perf_counter(), event))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default="/data")
    parser.add_argument("--copy", default="/tmp/lake-watch")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    lake = Path(args.copy)
    bench.copy_lake(Path(args.source), lake)
    bench.drop_last_session(lake)
    os.environ["B3_DATA_DIR"] = str(lake)

    from b3o import cli
    from b3o.config import load_config
    from b3o.ingest import corporate_actions as ca

    ca.CALL_INTERVAL_SECONDS = 0.02  # type: ignore[misc]  # só no teste
    cli.evaluate_predictions = lambda service, as_of: bench._Nothing()  # type: ignore[assignment]
    cli._evaluate_filters = lambda config, service, session: {  # type: ignore[assignment]
        "session": session.isoformat(),
        "filters": 0,
    }

    original_collect = cli._collect_corporate_actions
    original_finalize = cli.finalize_corporate_actions
    original_write = cli.write_cotahist_year

    def collect(universe, client):  # type: ignore[no-untyped-def]
        with LOCK:
            COUNTERS["collects"] += 1
            COUNTERS["collect_active"] += 1
            COUNTERS["collect_max"] = max(COUNTERS["collect_max"], COUNTERS["collect_active"])
        try:
            return original_collect(universe, client)
        finally:
            with LOCK:
                COUNTERS["collect_active"] -= 1

    def finalize(collected, data_dir):  # type: ignore[no-untyped-def]
        note("finalize_start")
        with LOCK:
            COUNTERS["finalize_active"] += 1
            COUNTERS["finalize_max"] = max(COUNTERS["finalize_max"], COUNTERS["finalize_active"])
            COUNTERS["overlap"] += COUNTERS["write_active"]
        try:
            return original_finalize(collected, data_dir)
        finally:
            with LOCK:
                COUNTERS["finalize_active"] -= 1
            note("finalize_end")

    def write(rows, year, data_dir):  # type: ignore[no-untyped-def]
        note("write_start")
        with LOCK:
            COUNTERS["write_active"] += 1
            COUNTERS["overlap"] += COUNTERS["finalize_active"]
        try:
            return original_write(rows, year, data_dir)
        finally:
            with LOCK:
                COUNTERS["write_active"] -= 1
            note("write_end")

    cli._collect_corporate_actions = collect  # type: ignore[assignment]
    cli.finalize_corporate_actions = finalize  # type: ignore[assignment]
    cli.write_cotahist_year = write  # type: ignore[assignment]

    base = bench.make_handler("empty", None)
    from b3o.timing import source_label

    def handler(request: httpx.Request) -> httpx.Response:
        if source_label(request) == CA_LABEL:
            if MODE["ca"] == "gate":
                GATE.wait()
            if MODE["ca"] == "fail":
                return httpx.Response(503, text="bench")
        return base(request)

    transport = httpx.MockTransport(handler)
    config = load_config(Path("config.yaml"))
    assert config.data_dir == lake, config.data_dir
    state_path = lake / "prepare_state.json"
    day1 = cli._now() + timedelta(days=1)
    day2 = day1 + timedelta(days=1)
    checks: list[dict[str, object]] = []
    cycles: list[dict[str, object]] = []

    def state() -> dict:
        return json.loads(state_path.read_text(encoding="utf-8"))

    def ca_stage(st: dict) -> dict | None:
        return next((s for s in st.get("stages") or [] if s["stage"] == "corporate_actions"), None)

    def check(name: str, ok: bool, detail: object = None) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})
        print(("OK   " if ok else "FAIL ") + name + ("" if detail is None else f"  {detail}"))

    def cycle(label: str, now: datetime, *, watch: bool = False):  # type: ignore[no-untyped-def]
        began = time.perf_counter()
        note(f"cycle_start:{label}")
        result = cli.run_prepare(
            config,
            client_factory=lambda: cli.build_client(transport=transport),
            skip_unchanged=watch,
            now=now,
        )
        seconds = time.perf_counter() - began
        note(f"cycle_end:{label}")
        st = state()
        cycles.append({
            "cycle": label,
            "seconds": round(seconds, 1),
            "exit_code": result.exit_code,
            "background": result.background is not None,
            "duration_seconds": st.get("duration_seconds"),
            "ca_stage": ca_stage(st),
            "lines": [line for line in result.lines if line.startswith(("prepare", "proventos"))],
        })
        print(f"-- {label}: {seconds:.1f}s, background={result.background is not None}")
        return result, st

    from b3o.store.stock import metrics_stock_state

    issuers = len({t[:4] for t in json.loads(state_path.read_text())["universe"] if t != "IBOV11"})
    existing = len(ca.read_corporate_actions(lake))

    # ---- 1. coleta ainda rodando nos ciclos seguintes ------------------------
    MODE["ca"] = "gate"
    GATE.clear()
    r1, s1 = cycle("c1_full_gate", day1)
    job1 = r1.background
    check("c1 iniciou coleta em segundo plano", job1 is not None)
    check("c1 devolveu com a coleta em voo", job1 is not None and not job1.done.is_set())
    st1 = ca_stage(s1) or {}
    check("c1 stage corporate_actions = running, waited 0",
          st1.get("outcome") == "running" and st1.get("waited") == 0.0, st1)
    last_stock, _ = metrics_stock_state(lake)
    lake_last = s1.get("universe_session")
    check("c1 dado pronto: metrics_stock na última sessão com a coleta em voo",
          last_stock is not None and last_stock.isoformat() == lake_last, (last_stock, lake_last))

    _r2, s2 = cycle("c2_watch_gate", day1, watch=True)
    check("c2 (atalho/parcial) não esperou a coleta", job1 is not None and not job1.done.is_set())
    r3, s3 = cycle("c3_full_gate", day1)
    check("c3 não abriu segunda coleta", r3.background is None)
    st3 = ca_stage(s3) or {}
    check("c3 stage = skipped previous_running",
          st3.get("outcome") == "skipped" and st3.get("note") == "previous_running", st3)
    c3_duration = s3.get("duration_seconds")

    GATE.set()
    MODE["ca"] = "ok"
    assert job1 is not None
    job1.wait()
    after = state()
    summary = after.get("corporate_actions") or {}
    check("coleta 1 publicou collected_on do dia dela",
          summary.get("collected_on") == day1.date().isoformat(), summary.get("collected_on"))
    check("coleta 1: contagem de linhas = tabela (mock não traz linha nova)",
          summary.get("rows") == existing, (summary.get("rows"), existing))
    check("coleta 1 não apagou o sidecar do c3 (duration_seconds do c3)",
          after.get("duration_seconds") == c3_duration,
          (after.get("duration_seconds"), c3_duration))
    st = ca_stage(after) or {}
    check("stage corporate_actions = ok, background, com started_at e tempos",
          st.get("outcome") == "ok" and st.get("background") and "finalize_s" in st, st)
    http_ca = (after.get("http") or {}).get(CA_LABEL) or {}
    check("http do sidecar tem as requisições da coleta",
          http_ca.get("requests") == issuers, (http_ca.get("requests"), issuers))
    check("sem falha de proventos em f15_failures",
          not any(f.get("stage") == "corporate_actions" for f in after.get("f15_failures") or []))

    r4, s4 = cycle("c4_full_same_day", day1)
    st4 = ca_stage(s4) or {}
    check("c4 no mesmo dia: pulado (collected_today)",
          r4.background is None and st4.get("note") == "collected_today", st4)

    # ---- 2. coleta que falha ---------------------------------------------
    MODE["ca"] = "fail"
    r5, _s5 = cycle("c5_full_fail", day2)
    check("c5 iniciou coleta", r5.background is not None)
    if r5.background is not None:
        r5.background.wait()
    after = state()
    fails = [f for f in after.get("f15_failures") or [] if f.get("stage") == "corporate_actions"]
    check("falha chegou a f15_failures", len(fails) == 1, fails)
    check("corporate_actions = null depois da falha (como antes)",
          after.get("corporate_actions") is None)
    check("stage = failed", (ca_stage(after) or {}).get("outcome") == "failed", ca_stage(after))

    # ---- 3. coleta concluída depois da falha (mesmo dia) ------------------
    MODE["ca"] = "ok"
    r6, _s6 = cycle("c6_full_ok", day2)
    check("c6 re-tentou a coleta no mesmo dia da falha", r6.background is not None)
    if r6.background is not None:
        r6.background.wait()
    after = state()
    check("collected_on do dia 2",
          (after.get("corporate_actions") or {}).get("collected_on") == day2.date().isoformat())
    check("falha de proventos limpa",
          not any(f.get("stage") == "corporate_actions" for f in after.get("f15_failures") or []))
    st6 = ca_stage(after) or {}
    check("c6: finalize esperou a reescrita (raw_wait_s > 0)",
          float(st6.get("raw_wait_s") or 0) > 0, st6)

    # ---- invariantes ------------------------------------------------------
    check("nunca duas coletas ao mesmo tempo", COUNTERS["collect_max"] == 1, COUNTERS)
    check("finalize nunca junto de outro finalize", COUNTERS["finalize_max"] == 1)
    check("finalize nunca junto da reescrita do raw", COUNTERS["overlap"] == 0)
    order_ok = True
    for label in ("c5_full_fail", "c6_full_ok"):
        start = next(t for t, e in EVENTS if e == f"cycle_start:{label}")
        write_end = next(t for t, e in EVENTS if e == "write_end" and t > start)
        fin = [t for t, e in EVENTS if e == "finalize_start" and t > start]
        if fin and fin[0] < write_end:
            order_ok = False
    check("finalize começa depois da reescrita do ciclo que o iniciou", order_ok)
    check("coletas iniciadas = 3 (c1, c5, c6)", COUNTERS["collects"] == 3, COUNTERS["collects"])

    report = {
        "checks": checks,
        "cycles": cycles,
        "counters": COUNTERS,
        "rss_peak_mib": bench_rss(),
        "all_ok": all(c["ok"] for c in checks),
    }
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n")
    print("RESULT=" + ("ALL_OK" if report["all_ok"] else "FAILED"))
    return 0 if report["all_ok"] else 1


def bench_rss() -> float:
    import resource

    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1)


if __name__ == "__main__":
    raise SystemExit(main())
