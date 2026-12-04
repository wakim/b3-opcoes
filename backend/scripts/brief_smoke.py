"""Fumaça do F17.9 — `GET /api/brief` contra as rotas individuais (não é suíte, ADR-019).

O brief existe para substituir as chamadas da leitura de 01/12 (`health`, `positions`,
`screen`, `context`). Esta prova chama o brief e, **na mesma sessão**, cada rota
individual, e confere campo a campo que os números são os mesmos; mais o tamanho
(< 60 KB), o tempo (< 10 s), a ordem fixa das seções, a ordem do `liquid` (a do
`screen` com `sort=n_liquid_series`) e a ausência de vocabulário preditivo.

Variáveis: `B3_HTTP_URL` (default `http://app:8083`), `B3_BRIEF_CTX_MAX` (quantos papéis
têm o `event_moves` conferido no `context`, default 40; cada `context` leva 3–5 s).
Nada é gravado.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from typing import Any

import httpx

HTTP_URL = os.environ.get("B3_HTTP_URL", "http://app:8083")
CTX_MAX = int(os.environ.get("B3_BRIEF_CTX_MAX", "40"))
BANNED = re.compile(
    r"signal_class|premium_rich|premium_cheap|acerto|ranking|caro|barato|recomend",
    re.IGNORECASE,
)
SECTIONS = ["health", "positions", "filters", "liquid", "agenda", "notes"]
INCLUDE = "fronts,vol_clean,skew_pct,changes"
# O brief resume os eventos: estes campos do `event_moves` do `context` ficam de fora.
EVENT_DROP = {"past", "t1", "t2", "status", "maturity_1", "maturity_2", "maturity_3", "iv1_pct", "iv2_pct"}

RESULTS: list[tuple[bool, str]] = []


def check(ok: bool, label: str, detail: str = "") -> bool:
    RESULTS.append((ok, label))
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    return ok


def same(a: Any, b: Any, tol: float = 1e-9) -> bool:
    """Igualdade profunda; número com tolerância, `None` só igual a `None`."""
    if a is None or b is None:
        return a is b
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(float(a), float(b), rel_tol=tol, abs_tol=tol)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k], tol) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y, tol) for x, y in zip(a, b, strict=True))
    return bool(a == b)


def screen_all(http: httpx.Client, session: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    offset: int | None = 0
    while offset is not None:
        response = http.get(
            "/api/screen",
            params={
                "date": session,
                "include": INCLUDE,
                "has_options": "true",
                "min_liquid_series": 1,
                "sort": "n_liquid_series",
                "max_rows": 60,
                "offset": offset,
            },
        )
        response.raise_for_status()
        body = response.json()
        rows.extend(body["data"]["rows"])
        offset = body["meta"]["next_offset"]
    return rows


def main() -> int:
    print(f"HTTP {HTTP_URL}\n")
    with httpx.Client(base_url=HTTP_URL, timeout=180.0) as http:
        started = time.perf_counter()
        response = http.get("/api/brief")
        elapsed = time.perf_counter() - started
        size = len(response.content)
        check(response.status_code == 200, "GET /api/brief 200", str(response.status_code))
        brief_body = response.json()
        data = brief_body["data"]
        session = brief_body["as_of_session"]
        check(elapsed < 10.0, "brief em < 10 s", f"{elapsed:.2f} s")
        check(size < 60_000, "brief < 60 KB", f"{size} bytes")
        check(
            isinstance(session, str) and isinstance(brief_body["model_version"], int),
            "as_of_session e model_version no envelope",
            f"{session} / modelo {brief_body['model_version']}",
        )
        sections = [key for key in data if key in SECTIONS]
        check(sections == SECTIONS, "seções em ordem fixa", " > ".join(sections))
        check(
            not BANNED.findall(json.dumps(brief_body, ensure_ascii=False)),
            "grep preditivo = 0 no brief",
            json.dumps(sorted(set(BANNED.findall(json.dumps(brief_body, ensure_ascii=False))))),
        )

        # ----- health
        health_body = http.get("/api/health").json()
        health = health_body["data"]
        brief_health = data["health"]
        pairs = {
            "last_session": health["last_session"],
            "age_sessions": health["age_sessions"],
            "model_version": health["model_version"],
            "coverage": health["coverage"],
            "last_error": health["last_error"],
            "macro_calendar": health["f15"]["macro_calendar"],
            "oi_available": session in health["oi_available_dates"],
        }
        for key, expected in pairs.items():
            check(same(brief_health.get(key), expected), f"health.{key} = /api/health")
        check(brief_health["last_session"] == session, "health.last_session = as_of_session")

        # ----- posições
        positions = http.get("/api/positions", params={"max_rows": 200}).json()["data"]
        brief_pos = data["positions"]
        check(same(brief_pos["totals"], positions["totals"]), "positions.totals = /api/positions")
        listed = [
            {
                "underlying": item.get("underlying"),
                "kind": item.get("kind"),
                "pnl_brl": item.get("pnl_brl"),
                "pnl_pct": item.get("pnl_pct"),
                "days_to_expiry": item.get("days_to_expiry"),
                "maturity": item.get("maturity"),
                "flags": item.get("flags"),
            }
            for item in positions["positions"]
        ]
        check(
            same(brief_pos["open"], listed),
            "positions.open = lista de /api/positions",
            f"{len(listed)} posição(ões)",
        )

        # ----- filtros salvos (F19.6)
        brief_filters = data["filters"]
        check(
            isinstance(brief_filters.get("rows"), list)
            and isinstance(brief_filters.get("flags"), list),
            "filters.rows e filters.flags são listas",
            f"{len(brief_filters.get('rows') or [])} filtro(s)",
        )
        saved = http.get("/api/filters").json()["data"]["filters"]
        evaluated = brief_filters.get("evaluated_session")
        check(
            evaluated is None or evaluated == session,
            "filters.evaluated_session é a sessão ou null",
            str(evaluated),
        )
        if saved and evaluated == session:
            filter_id = saved[0]["id"]
            matches = http.get(
                f"/api/filters/{filter_id}/matches",
                params={"date": session, "max_rows": 60},
            ).json()
            row = next(
                (
                    item
                    for item in brief_filters["rows"]
                    if item["filter_id"] == filter_id
                ),
                None,
            )
            check(
                row is not None
                and row["matched"] == matches["meta"]["total"]
                and row["matched"] == len(row["subjects"]),
                "filters: matched = total de /api/filters/{id}/matches da sessão",
                f"{None if row is None else row['matched']} × {matches['meta']['total']}",
            )
        else:
            check(
                brief_filters["rows"] == []
                or saved,
                "filters: sem avaliação da sessão, rows vem da tabela (nunca inventado)",
                "sem filtro salvo" if not saved else f"avaliada em {evaluated}",
            )

        # ----- liquid contra o screen (todas as páginas)
        screen = screen_all(http, session)
        liquid = data["liquid"]["rows"]
        check(
            [row["underlying"] for row in liquid] == [row["underlying"] for row in screen],
            "liquid: mesma lista e mesma ordem do screen sort=n_liquid_series",
            f"{len(liquid)} papéis",
        )
        by_paper = {row["underlying"]: row for row in screen}
        mismatches: list[str] = []
        for row in liquid:
            ref = by_paper.get(row["underlying"])
            if ref is None:
                mismatches.append(f"{row['underlying']}: fora do screen")
                continue
            expected = {
                "n_liquid_series": ref["n_liquid_series"],
                "spot_brl": ref["spot_brl"],
                "iv_atm_30d": ref["iv_atm_30d"],
                "iv_pct_252": ref["iv_pct_252"],
                "rv20": ref["rv20"],
                "rr25": ref["rr25"],
                "rr25_pct_252": ref["skew_pct"]["rr25_pct_252"],
                "fronts": {k: v for k, v in ref["fronts"].items() if k != "skipped"},
                "vol_clean": ref["vol_clean"],
                "changes": ref["changes"],
                "flags": ref["flags"],
                "next_earnings": (
                    None
                    if ref["earnings_next_date"] is None
                    else {"date": ref["earnings_next_date"], "kind": ref["earnings_next_kind"]}
                ),
            }
            for key, value in expected.items():
                if not same(row.get(key), value):
                    mismatches.append(f"{row['underlying']}.{key}")
        check(
            not mismatches,
            "liquid: n_liquid_series, iv_atm_30d, iv_pct_252, rv20, rr25, fronts, vol_clean, "
            "changes (e spot, flags, next_earnings) = screen",
            "; ".join(mismatches[:6]) or f"{len(liquid)} papéis × 12 campos",
        )
        check(
            all(row["n_liquid_series"] >= 1 for row in liquid)
            and sum(row["n_liquid_series"] for row in liquid)
            == sum(row["n_liquid_series"] for row in screen),
            "liquid: todos com n_liquid_series ≥ 1 e soma = screen",
            str(sum(row["n_liquid_series"] for row in liquid)),
        )

        # ----- event_moves contra o context
        horizon = data["agenda"]["until"]
        moves_bad: list[str] = []
        compared = 0
        papers = [row["underlying"] for row in liquid][:CTX_MAX]
        for paper in papers:
            context = http.get(
                f"/api/t/{paper}/context", params={"sections": "event_moves", "date": session}
            ).json()["data"]
            ctx_events = [
                {k: v for k, v in ev.items() if k not in EVENT_DROP}
                for ev in context["event_moves"]["events"]
                if ev["date"] <= horizon
            ]
            brief_events = next(r for r in liquid if r["underlying"] == paper)["event_moves"]
            compared += len(brief_events)
            if not same(brief_events, ctx_events):
                moves_bad.append(paper)
        check(
            not moves_bad,
            "liquid.event_moves = /context?sections=event_moves (campos que o brief mantém)",
            f"{compared} evento(s) em {len(papers)} papéis"
            + (f"; divergem: {moves_bad[:5]}" if moves_bad else ""),
        )
        check(
            all("past" not in ev and "t1" not in ev for r in liquid for ev in r["event_moves"]),
            "brief resume event_moves (sem past/t1/t2)",
        )

        # ----- agenda e notas
        agenda = data["agenda"]
        dates = [item["date"] for item in agenda["items"]]
        check(
            dates == sorted(dates) and all(session < d <= agenda["until"] for d in dates),
            "agenda ordenada e dentro de (sessão, until]",
            f"{len(dates)} itens até {agenda['until']}",
        )
        keys = [(i["date"], i["kind"], i["label"]) for i in agenda["items"]]
        check(len(keys) == len(set(keys)), "agenda: um item por (date, kind, label)")
        check(
            agenda["horizon_sessions"] == 10 and data["horizon_sessions"] == 10,
            "horizon_sessions default = 10",
        )
        check(
            isinstance(data["notes"], list) and all(isinstance(n, str) for n in data["notes"]),
            "notes: lista de texto",
            f"{len(data['notes'])} aviso(s)",
        )

        # ----- parâmetros
        for bad in (0, 31, "abc"):
            result = http.get("/api/brief", params={"horizon_sessions": bad})
            check(
                result.status_code == 400
                and result.json().get("error", {}).get("code") == "bad_request",
                f"horizon_sessions={bad} → 400 bad_request",
                str(result.status_code),
            )
        three = http.get("/api/brief", params={"horizon_sessions": 3}).json()["data"]
        check(
            three["agenda"]["until"] <= agenda["until"]
            and len(three["agenda"]["items"]) <= len(agenda["items"]),
            "horizon_sessions=3 encolhe a agenda",
            f"{three['agenda']['until']} / {len(three['agenda']['items'])} itens",
        )
        past = http.get("/api/brief", params={"date": "2026-12-01"})
        if past.status_code == 200:
            past_body = past.json()
            check(
                past_body["as_of_session"] == "2026-12-01"
                and len(past_body["data"]["liquid"]["rows"]) == len(screen_all(http, "2026-12-01")),
                "date=2026-12-01: sessão e lista de líquidos = screen da mesma data",
                f"{len(past_body['data']['liquid']['rows'])} papéis",
            )
        else:
            check(False, "date=2026-12-01 responde 200", str(past.status_code))

    failed = [label for ok, label in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} critérios PASS")
    if failed:
        print("FALHAS: " + "; ".join(failed))
        return 1
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
