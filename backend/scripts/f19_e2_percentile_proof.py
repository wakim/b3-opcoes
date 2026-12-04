"""Prova de não-regressão numérica da extração do percentil (F19.12/E2).

**Não importa `b3o`.** Refaz com a fórmula **antiga, inline** (a que estava em
`derive/vrp.iv_percentile_252`, `query/service._pct_252` e
`query/service._skew_pct_block` antes da extração para
`derive/vrp.percentile_inclusive`) os percentis de PETR4, VALE3 e ALOS3 em
2026-11-27 e 2026-12-02, e compara com o que a API publica depois da mudança.
Também compara os arquivos `baseline/` (respostas capturadas antes) com as
respostas atuais, campo a campo, nos números aqui auditados.

Uso (container `test`, com `app` no ar)::

    podman compose run --rm test python scripts/f19_e2_percentile_proof.py
"""

from __future__ import annotations

import json
import math
import os
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

import duckdb

BASE = Path(os.environ.get("B3_DATA_DIR", "/data"))
OUT = Path("/data/out/f19-e2-2026-12-03")
HTTP = os.environ.get("B3_HTTP_URL", "http://app:8083").rstrip("/")
SESSIONS = ("2026-11-27", "2026-12-02")
PAPERS = ("PETR4", "VALE3", "ALOS3")
MODEL_VERSION = 10
TOL = 1e-9
BEFORE = OUT / "baseline"

CHECKS: list[dict[str, Any]] = []


def add(label: str, old: float | None, new: float | None, delta: float | None) -> None:
    ok = delta is not None and delta <= TOL
    CHECKS.append(
        {"label": label, "old_inline": old, "new_api": new, "delta": delta, "pass": ok}
    )
    print(f"[{'PASS' if ok else 'FAIL'}] {label} antes={old!r} depois={new!r} |d|={delta!r}")


def old_percentile(values: list[float], today: float) -> float | None:
    """A conta antiga, sem o helper: `100·#{v <= hoje}/n`."""
    if not values or not math.isfinite(today):
        return None
    return 100.0 * sum(1 for value in values if value <= today) / len(values)


def lake_sessions(session: str) -> list[date]:
    """252 últimas sessões com `metrics_underlying` até a data (o recorte do serviço)."""
    paths = sorted((BASE / "metrics_underlying").glob("year=*/*.parquet"))
    con = duckdb.connect()
    rows = con.execute(
        "SELECT DISTINCT refdate FROM read_parquet($paths) WHERE refdate <= $day"
        " ORDER BY refdate",
        {"paths": [str(path) for path in paths], "day": date.fromisoformat(session)},
    ).fetchall()
    return [row[0] for row in rows[-252:]]


def rows_for(paper: str, session: str) -> list[tuple[date, dict[str, float | None]]]:
    paths = sorted((BASE / "metrics_underlying").glob("year=*/*.parquet"))
    con = duckdb.connect()
    fetched = con.execute(
        "SELECT refdate, iv_atm_30d, rv30, vrp, rr25, bfly25, ts_slope_30_90"
        " FROM read_parquet($paths)"
        " WHERE underlying = $paper AND refdate <= $day AND model_version = $mv"
        " ORDER BY refdate",
        {
            "paths": [str(path) for path in paths],
            "paper": paper,
            "day": date.fromisoformat(session),
            "mv": MODEL_VERSION,
        },
    ).fetchall()
    keys = ("iv_atm_30d", "rv30", "vrp", "rr25", "bfly25", "ts_slope_30_90")
    return [
        (
            row[0],
            {
                key: (float(row[i + 1]) if row[i + 1] is not None else None)
                for i, key in enumerate(keys)
            },
        )
        for row in fetched
    ]


def api(path: str) -> dict[str, Any]:
    with urllib.request.urlopen(f"{HTTP}{path}", timeout=240) as response:
        return json.load(response)


def diff(old: float | None, new: object) -> float | None:
    """Compara na precisão publicada (6 casas), como o envelope da API faz.

    A conta antiga é refeita em dupla precisão; a borda arredonda só na
    serialização. Comparar os brutos daria |Δ| ~ 3e-7 só por arredondamento.
    """
    if old is None or new is None:
        return 0.0 if old is None and new is None else None
    return abs(round(float(old), 6) - float(new))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for session in SESSIONS:
        for paper in PAPERS:
            rows = rows_for(paper, session)
            by_day = {day: values for day, values in rows}
            today = by_day.get(date.fromisoformat(session))
            # (1) iv_pct_252: o pipeline usa 251 observações anteriores não nulas
            # + a de hoje (window_with_today), com janela cheia de 252.
            history = [
                values["iv_atm_30d"]
                for _, values in rows[:-1]
                if values["iv_atm_30d"] is not None
            ]
            window = history[-(252 - 1):]
            iv_today = today["iv_atm_30d"] if today else None
            if iv_today is None or len(window) < 251:
                old_iv = None
            else:
                old_iv = old_percentile([*window, iv_today], iv_today)
            after = api(f"/api/t/{paper}?date={session}")
            new_iv = after["data"]["summary"].get("iv_pct_252")
            add(f"iv_pct_252 {paper} {session}", old_iv, new_iv, diff(old_iv, new_iv))

            before_path = BEFORE / f"underlying-{paper}-{session}.json"
            before_summary: dict[str, Any] = {}
            if before_path.is_file():
                before_summary = json.loads(before_path.read_text(encoding="utf-8"))[
                    "data"
                ]["summary"]
                before_iv = before_summary.get("iv_pct_252")
                add(
                    f"baseline→after iv_pct_252 {paper} {session}",
                    before_iv,
                    new_iv,
                    diff(before_iv, new_iv),
                )

            # (2) _skew_pct_block: 252 sessões do lake, valores não nulos do modelo atual.
            window_days = set(lake_sessions(session))
            skew = after["data"]["summary"].get("skew_pct", {})
            for key in ("rr25_pct_252", "bfly25_pct_252", "ts_slope_pct_252"):
                source = {
                    "rr25_pct_252": "rr25",
                    "bfly25_pct_252": "bfly25",
                    "ts_slope_pct_252": "ts_slope_30_90",
                }[key]
                values = [
                    values[source]
                    for day, values in rows
                    if day in window_days
                    and values[source] is not None
                    and math.isfinite(values[source])
                ]
                today_ok = bool(today and today[source] is not None)
                if not values or not today_ok or len(values) < 60:
                    old = None
                else:
                    old = old_percentile(values, values[-1])
                new = skew.get(key)
                add(f"{key} {paper} {session}", old, new, diff(old, new))
                before_skew = before_summary.get("skew_pct", {})
                add(
                    f"baseline→after {key} {paper} {session}",
                    before_skew.get(key),
                    new,
                    diff(before_skew.get(key), new),
                )

            # (3) _pct_252 em context.history_position (rv30/vrp/rr25).
            hp = api(f"/api/t/{paper}/context?date={session}&sections=history_position")
            for name in ("rv30", "vrp", "rr25"):
                values = [values[name] for _, values in rows[-252:]]
                current = values[-1] if values else None
                if current is None:
                    old = None
                else:
                    clean = [float(value) for value in values if value is not None]
                    old = old_percentile(clean, float(current)) if len(clean) >= 60 else None
                key = f"{name}_pct_252"
                new = hp["data"]["history_position"].get(key)
                add(f"context {key} {paper} {session}", old, new, diff(old, new))
                hp_path = BEFORE / f"hp-{paper}-{session}.json"
                if hp_path.is_file():
                    before_hp = json.loads(hp_path.read_text(encoding="utf-8"))[
                        "data"
                    ]["history_position"]
                    add(
                        f"baseline→after context {key} {paper} {session}",
                        before_hp.get(key),
                        new,
                        diff(before_hp.get(key), new),
                    )

    report = {
        "papers": list(PAPERS),
        "sessions": list(SESSIONS),
        "checks": CHECKS,
        "pass": all(item["pass"] for item in CHECKS),
    }
    (OUT / "percentile_proof.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"RESULT={'PASS' if report['pass'] else 'FAIL'} — {len(CHECKS)} comparações")


if __name__ == "__main__":
    main()
