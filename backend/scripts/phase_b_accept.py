"""Aceitação da Fase B (`docs/plano-cobertura-e-execucao.md`): confere o `health`.

Só lê HTTP (`/api/health` + `/api/screen`): não calcula nada por conta própria e
não toca no lake. Rode **depois** do `prepare`/`metrics` da sessão, e de novo na
sessão seguinte (o critério do `lending` é "duas sessões seguidas sem `bad_data`").

Uso (da raiz):
    podman compose run --rm test python /app/scripts/phase_b_accept.py
    podman compose run --rm test python /app/scripts/phase_b_accept.py --url http://app:8083

Saída: uma linha `PASS`/`FAIL` por critério e `exit 1` se algum falhar.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

import httpx

DEFAULT_URL = os.environ.get("B3_HTTP_URL", "http://app:8083")


def get(client: httpx.Client, url: str, path: str, **params: Any) -> dict[str, Any]:
    response = client.get(f"{url.rstrip('/')}{path}", params=params)
    response.raise_for_status()
    return response.json()


def page_screen(client: httpx.Client, url: str) -> list[dict[str, Any]]:
    """Todas as linhas do `/api/screen` da sessão (pagina por `offset`)."""
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        payload = get(client, url, "/api/screen", max_rows=60, offset=offset)
        rows.extend(payload["data"]["rows"])
        nxt = (payload.get("meta") or {}).get("next_offset")
        if nxt is None:
            return rows
        offset = int(nxt)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL, help="base HTTP (default: %(default)s)")
    args = parser.parse_args(argv[1:])

    results: list[tuple[bool, str, str]] = []

    def check(ok: bool, name: str, detail: str) -> None:
        results.append((ok, name, detail))

    with httpx.Client(timeout=httpx.Timeout(120.0)) as client:
        health = get(client, args.url, "/api/health")["data"]
        session = health.get("last_session")
        f15 = health.get("f15") or {}
        failures = f15.get("f15_failures") or []
        oi_dates = health.get("oi_available_dates")
        lending = f15.get("lending") or {}
        macro = f15.get("macro_calendar") or {}

        check(
            bool(session),
            "health.last_session",
            f"last_session={session} age_sessions={health.get('age_sessions')}",
        )

        if not isinstance(oi_dates, list):
            check(False, "oi_available_dates", f"erro na leitura do OI: {oi_dates}")
        else:
            check(
                session in oi_dates,
                "oi_available_dates inclui a sessão",
                f"última={oi_dates[-1] if oi_dates else None} sessão={session} "
                f"(n={len(oi_dates)})",
            )
            check(
                health.get("oi_unavailable") is False,
                "oi_unavailable = false",
                f"oi_unavailable={health.get('oi_unavailable')}",
            )

        check(
            lending.get("last_refdate") == session,
            "f15.lending.last_refdate = sessão",
            f"lending={lending.get('last_refdate')} sessão={session}"
            + (f" error={lending.get('error')}" if lending.get("error") else ""),
        )

        lending_bad = [
            item
            for item in failures
            if isinstance(item, dict)
            and item.get("code") == "bad_data"
            and "lending" in str(item.get("message", ""))
        ]
        check(
            not lending_bad,
            "f15_failures sem bad_data de lending",
            "nenhum" if not lending_bad else json.dumps(lending_bad, ensure_ascii=False),
        )

        check(
            macro.get("stale") is False,
            "macro_calendar.stale = false",
            f"valid_until={macro.get('valid_until')} stale={macro.get('stale')}"
            + (
                f" error={macro.get('error')}"
                if macro.get("error")
                else " (renovar a fonte; ver ADR-081)"
                if macro.get("stale")
                else ""
            ),
        )

        if health.get("model_version_mismatch"):
            check(
                False,
                "model_version_mismatch = false",
                f"{health.get('model_version')} × {health.get('ingest_model_version')}",
            )

    # `days_to_liquidate` não está no `health`: conta pela tabela de Hoje.
    with httpx.Client(timeout=httpx.Timeout(300.0)) as client:
        try:
            rows = page_screen(client, args.url)
        except httpx.HTTPError as exc:
            check(False, "screen", f"falha ao paginar /api/screen: {exc}")
        else:
            with_dtl = [row for row in rows if row.get("days_to_liquidate") is not None]
            sample = sorted(row["underlying"] for row in with_dtl)[:8]
            check(
                bool(with_dtl),
                "days_to_liquidate volta a ter valor",
                f"{len(with_dtl)} de {len(rows)} papéis; ex.: {sample}",
            )

    width = max(len(name) for _ok, name, _detail in results)
    print(f"\nFase B — aceitação em {args.url}\n")
    failed = 0
    for ok, name, detail in results:
        failed += 0 if ok else 1
        print(f"{'PASS' if ok else 'FAIL'}  {name.ljust(width)}  {detail}")
    print(
        f"\n{len(results) - failed}/{len(results)} critério(s) OK."
        + ("" if not failed else "  Rode de novo na sessão seguinte: o critério do"
           " lending é 'duas sessões seguidas'.")
    )
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
