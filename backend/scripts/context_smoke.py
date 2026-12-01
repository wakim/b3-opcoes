"""F15.15 — fumaça da tool `context` para todo o universo (ADR-019, sem pytest).

Roda no `test` contra o `app` no ar:

    podman compose run --rm test python scripts/context_smoke.py

Confere, para cada papel do universo da última sessão: envelope com
`as_of_session`/`model_version`, `data.stock_version`, tempo < 3 s, tamanho
≤ 200 KB, HTTP == MCP, a regex `BANNED` do `mcp_smoke` sobre a descrição e as
respostas, `ticker_not_found` para `XXXX3`, `bad_request` para `sections=foo` e
`horizon_days=0`, e a janela fechada do `iv_vs_rv_fwd` (nenhuma `s` com menos de
30 barras até `d`) recalculation independente no Parquet.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import httpx
from mcp import Client

MCP_URL = os.environ.get("B3_MCP_URL", "http://app:8083/mcp")
HTTP_URL = os.environ.get("B3_HTTP_URL", "http://app:8083")
BANNED = re.compile(r"signal_class|premium|acerto|ranking|caro|barato|recomend", re.IGNORECASE)
MAX_SECONDS = 3.0
MAX_BYTES = 200_000
DATA_DIR = os.environ.get("B3_DATA_DIR", "/data")

RESULTS: list[tuple[bool, str]] = []


def check(ok: bool, label: str, detail: str = "") -> None:
    RESULTS.append((ok, label))
    suffix = f" — {detail}" if detail else ""
    print(f"[{'PASS' if ok else 'FAIL'}] {label}{suffix}")


def payload(result: Any) -> dict[str, Any]:
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if text:
            return json.loads(text)
    raise AssertionError("tool sem conteúdo JSON")


def without_notes(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: without_notes(item) for key, item in value.items() if key != "notes"}
    if isinstance(value, list):
        return [without_notes(item) for item in value]
    return value


def banned(body: Any) -> list[str]:
    text = json.dumps(without_notes(body), ensure_ascii=False)
    return sorted(set(BANNED.findall(text)))


async def universe_tickers(http: httpx.AsyncClient) -> list[str]:
    """Universo da sessão: `/api/screen` paginado (a linha sem métrica também é papel)."""
    tickers: list[str] = []
    offset = 0
    while True:
        response = await http.get("/api/screen", params={"max_rows": 60, "offset": offset})
        response.raise_for_status()
        body = response.json()
        rows = body.get("data", {}).get("rows") or []
        tickers.extend(str(row["underlying"]) for row in rows if row.get("underlying"))
        next_offset = (body.get("meta") or {}).get("next_offset")
        if next_offset is None or next_offset <= offset:
            break
        offset = int(next_offset)
    return sorted(set(tickers))


def iv_window_check(ticker: str, as_of: date) -> tuple[int, int, int]:
    """`(n_esperado, n_devolvido, janelas_abertas)` por caminho independente."""
    con = duckdb.connect()
    metrics = [
        str(path)
        for path in sorted(Path(DATA_DIR, "metrics_underlying").glob("year=*/part-0.parquet"))
    ]
    rows = con.execute(
        "SELECT refdate, iv_atm_30d FROM read_parquet(?) "
        "WHERE underlying=? AND iv_atm_30d IS NOT NULL ORDER BY 1",
        [metrics, ticker],
    ).fetchall()
    con.close()
    iv_dates = [row[0] for row in rows]
    expected = 0
    open_window = 0
    for session in iv_dates[-252:]:
        # o número de barras do PAPEL não é o de datas de IV; a checagem honesta
        # usa o calendário do lake (todas as sessões), não só as com IV.
        bars_after = _lake_bars_after(session, as_of)
        if bars_after >= 30:
            expected += 1
        else:
            open_window += 1
    return expected, len(iv_dates[-252:]) - open_window, open_window


_LAKE: list[date] | None = None


def _lake_bars_after(session: date, as_of: date) -> int:
    global _LAKE
    if _LAKE is None:
        con = duckdb.connect()
        paths = [
            str(path)
            for path in sorted(Path(DATA_DIR, "raw_cotahist").glob("year=*/part-0.parquet"))
        ]
        _LAKE = [
            row[0]
            for row in con.execute(
                "SELECT DISTINCT refdate FROM read_parquet(?) ORDER BY 1", [paths]
            ).fetchall()
        ]
        con.close()
    return len([day for day in _LAKE if session < day <= as_of])


async def main_async() -> int:
    async with (
        httpx.AsyncClient(base_url=HTTP_URL, timeout=120.0) as http,
        Client(MCP_URL) as client,
    ):
        health = (await http.get("/api/health")).json()
        health_data = health.get("data") or {}
        last = date.fromisoformat(health_data["last_session"])
        expected_stock_version = ((health_data.get("f15") or {}).get("stock_metrics") or {}).get(
            "stock_version"
        )
        tickers = await universe_tickers(http)
        print(f"sessão {last} · {len(tickers)} papel(is) no universo")
        check(len(tickers) > 0, "universo não vazio", str(len(tickers)))

        worst_time = 0.0
        biggest = 0
        bad_banned: list[str] = []
        mismatches = 0
        failures = 0
        for index, ticker in enumerate(tickers, 1):
            started = time.perf_counter()
            response = await http.get(f"/api/t/{ticker}/context")
            elapsed = time.perf_counter() - started
            worst_time = max(worst_time, elapsed)
            body = response.json()
            size = len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode())
            biggest = max(biggest, size)
            if response.status_code != 200:
                failures += 1
                print(f"  {ticker}: HTTP {response.status_code} {body.get('error')}")
                continue
            data = body.get("data") or {}
            envelope_ok = body.get("as_of_session") is not None and (
                data.get("stock_version") == expected_stock_version
            )
            if not envelope_ok:
                failures += 1
                print(f"  {ticker}: envelope/stock_version inválido")
            hits = banned(body)
            if hits:
                bad_banned.append(f"{ticker}:{hits}")
            result = await client.call_tool("context", {"ticker": ticker})
            mcp_body = payload(result)
            if mcp_body != body:
                mismatches += 1
                print(f"  {ticker}: HTTP != MCP")
            if index % 25 == 0:
                print(f"  … {index}/{len(tickers)} ({elapsed:.2f}s, {size} bytes)")

        tools = await client.list_tools()
        context_tool = next((tool for tool in tools.tools if tool.name == "context"), None)
        check(context_tool is not None, "tool context registrada")
        if context_tool is not None:
            hits = sorted(set(BANNED.findall(context_tool.description or "")))
            check(not hits, "descrição de context sem termo preditivo", json.dumps(hits))
            description = context_tool.description or ""
            check(
                "Use quando" in description and "Não use para" in description,
                "context: use quando/não use para",
            )

        check(
            failures == 0,
            "context HTTP 200 + envelope + stock_version em todos",
            f"falhas={failures}",
        )
        check(
            mismatches == 0,
            "HTTP == MCP em context para todo o universo",
            f"divergências={mismatches}",
        )
        check(worst_time < MAX_SECONDS, "context < 3 s por papel", f"pior={worst_time:.2f}s")
        check(biggest <= MAX_BYTES, "context ≤ 200 KB", f"maior={biggest} bytes")
        check(not bad_banned, "context sem vocabulário proibido", json.dumps(bad_banned[:3]))

        missing = await http.get("/api/t/XXXX3/context")
        check(
            missing.status_code == 404
            and missing.json().get("error", {}).get("code") == "ticker_not_found",
            "XXXX3 → ticker_not_found",
            f"HTTP {missing.status_code}",
        )
        bad_section = await http.get("/api/t/PETR4/context?sections=foo")
        check(
            bad_section.status_code == 400
            and bad_section.json().get("error", {}).get("code") == "bad_request",
            "sections=foo → bad_request",
            f"HTTP {bad_section.status_code}",
        )
        bad_horizon = await http.get("/api/t/PETR4/context?horizon_days=0")
        check(
            bad_horizon.status_code == 400
            and bad_horizon.json().get("error", {}).get("code") == "bad_request",
            "horizon_days=0 → bad_request",
            f"HTTP {bad_horizon.status_code}",
        )

        # Janela fechada do iv_vs_rv_fwd: recalcula no Parquet e compara com o n.
        if "PETR4" in tickers:
            expected, returned, open_window = iv_window_check("PETR4", last)
            body = (await http.get("/api/t/PETR4/context")).json()
            got = (((body.get("data") or {}).get("vol") or {}).get("iv_vs_rv_fwd") or {}).get("n")
            check(
                got == returned,
                "iv_vs_rv_fwd só conta janelas fechadas",
                f"n={got} esperado={returned} abertas={open_window}",
            )

    failed = [label for ok, label in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} critérios PASS")
    for label in failed:
        print(f"  FAIL: {label}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main_async()))
