"""F15.15 — fumaça da tool `context` para todo o universo (ADR-019, sem pytest).

Roda no `test` contra o `app` no ar:

    podman compose run --rm test python scripts/context_smoke.py

Confere, para cada papel do universo da última sessão: envelope com
`as_of_session`/`model_version`, `data.stock_version` (igual ao `health` quando o
papel tem linha em `metrics_stock`; `null` + `stock_metrics_missing` quando não
teve barra na sessão), tempo < 3 s, tamanho ≤ 200 KB, HTTP == MCP, a regex
`BANNED` do `mcp_smoke` sobre a descrição e as respostas, `ticker_not_found` para
`XXXX3`, `bad_request` para `sections=foo` e `horizon_days=0`, e a janela fechada
do `iv_vs_rv_fwd` (âncora nas últimas 252 **barras do papel**, §4.5.1) conferida
por caminho independente no Parquet.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from bisect import bisect_right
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


def stock_rows_on(session: date) -> set[str]:
    """Tickers com linha em `metrics_stock` na sessão — lido do Parquet, fora da API.

    Papel do universo que não negociou na sessão não tem barra e, por isso, não
    tem linha: o `context` responde `stock_version: null` +
    `stock_metrics_missing` (contrato §6), não uma versão inventada.
    """
    paths = [
        str(path)
        for path in sorted(Path(DATA_DIR, "metrics_stock").glob("year=*/part-0.parquet"))
    ]
    if not paths:
        return set()
    con = duckdb.connect()
    rows = con.execute(
        "SELECT DISTINCT ticker FROM read_parquet(?) WHERE refdate = ?", [paths, session]
    ).fetchall()
    con.close()
    return {str(row[0]) for row in rows}


def iv_window_check(ticker: str, as_of: date) -> tuple[int, int]:
    """`(n_esperado, janelas_abertas)` — caminho independente do contrato §4.5.1.

    A âncora é a **barra do papel**, não a data com IV: `iv_vs_rv_forward` anda
    pelas últimas 252 barras da série ajustada e só entra a sessão que é barra do
    papel, tem `iv_atm_30d` não nulo e ≥ 30 barras do papel em `(s, as_of]` (§3.1:
    "janelas contam barras"). A versão anterior usava as últimas 252 **datas com
    IV** e contava barras no calendário do lago — as duas trocas davam número
    diferente do serviço em papel com barra faltando.
    """
    bars = _paper_bars(ticker, as_of)
    iv_dates = _iv_dates(ticker, as_of)
    expected = 0
    open_window = 0
    for session in bars[-252:]:
        if session not in iv_dates:
            continue
        if len(bars) - bisect_right(bars, session) >= 30:
            expected += 1
        else:
            open_window += 1
    return expected, open_window


_PAPER_BARS: dict[str, list[date]] = {}


def _paper_bars(ticker: str, as_of: date) -> list[date]:
    """Barras do papel (`DISTINCT refdate` de `010`/`020`) até `as_of`.

    A existência da barra é a linha: o dia sem negócio não aparece no COTAHIST.
    `stock_bars_many` prefere `010` quando o dia tem lote padrão **e** fracionário;
    aqui as duas linhas colapsam no `DISTINCT`, o que não muda o conjunto de datas.
    """
    cached = _PAPER_BARS.get(ticker)
    if cached is not None:
        return cached
    paths = [
        str(path)
        for path in sorted(Path(DATA_DIR, "raw_cotahist").glob("year=*/part-0.parquet"))
    ]
    if not paths:
        _PAPER_BARS[ticker] = []
        return []
    con = duckdb.connect()
    rows = con.execute(
        "SELECT DISTINCT refdate FROM read_parquet(?) "
        "WHERE ticker = ? AND tpmerc IN ('010', '020') AND refdate <= ? ORDER BY 1",
        [paths, ticker, as_of],
    ).fetchall()
    con.close()
    _PAPER_BARS[ticker] = [row[0] for row in rows]
    return _PAPER_BARS[ticker]


def _iv_dates(ticker: str, as_of: date) -> set[date]:
    """Sessões com `iv_atm_30d` não nulo até `as_of` (nada depois da sessão lida)."""
    metrics = [
        str(path)
        for path in sorted(Path(DATA_DIR, "metrics_underlying").glob("year=*/part-0.parquet"))
    ]
    if not metrics:
        return set()
    con = duckdb.connect()
    rows = con.execute(
        "SELECT DISTINCT refdate FROM read_parquet(?) "
        "WHERE underlying = ? AND iv_atm_30d IS NOT NULL AND refdate <= ?",
        [metrics, ticker, as_of],
    ).fetchall()
    con.close()
    return {row[0] for row in rows}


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
        stock_rows = stock_rows_on(last)
        print(
            f"sessão {last} · {len(tickers)} papel(is) no universo · "
            f"{len(stock_rows)} com linha em metrics_stock"
        )
        check(len(tickers) > 0, "universo não vazio", str(len(tickers)))

        worst_time = 0.0
        worst_ticker = ""
        biggest = 0
        bad_banned: list[str] = []
        mismatches = 0
        failures = 0
        sem_linha = 0
        for index, ticker in enumerate(tickers, 1):
            started = time.perf_counter()
            response = await http.get(f"/api/t/{ticker}/context")
            elapsed = time.perf_counter() - started
            if elapsed > worst_time:
                worst_time, worst_ticker = elapsed, f"{ticker} (#{index})"
            body = response.json()
            size = len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode())
            biggest = max(biggest, size)
            if response.status_code != 200:
                failures += 1
                print(f"  {ticker}: HTTP {response.status_code} {body.get('error')}")
                continue
            data = body.get("data") or {}
            # Papel sem barra na sessão não tem linha em `metrics_stock` (269 de 271
            # em 30/11): a resposta honesta é `stock_version: null` +
            # `stock_metrics_missing`, não uma versão inventada. Com linha, a versão
            # tem de ser a do `health` — isso não afrouxa.
            has_row = ticker in stock_rows
            if has_row:
                version_ok = data.get("stock_version") == expected_stock_version
            else:
                sem_linha += 1
                version_ok = data.get("stock_version") is None and (
                    "stock_metrics_missing" in (data.get("flags") or [])
                )
            envelope_ok = body.get("as_of_session") is not None and version_ok
            if not envelope_ok:
                failures += 1
                print(
                    f"  {ticker}: envelope/stock_version inválido "
                    f"(linha={has_row} versão={data.get('stock_version')})"
                )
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
            f"falhas={failures} sem_linha={sem_linha} "
            "(com linha: versão = health; sem linha: null + stock_metrics_missing)",
        )
        check(
            mismatches == 0,
            "HTTP == MCP em context para todo o universo",
            f"divergências={mismatches}",
        )
        check(worst_time < MAX_SECONDS, "context < 3 s por papel", f"pior={worst_time:.2f}s em {worst_ticker}")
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

        # `sections=price` é parâmetro do contrato §6 e respondia 500: o
        # `envelope(..., list_key="events_ahead")` exigia a chave que só era criada
        # quando a seção era pedida (KeyError). O payload publica a lista vazia **e**
        # o horizonte pedido (não só quando `events_ahead` é pedida): sem
        # `events_horizon_days` o consumidor não sabe qual horizonte a chamada usou.
        price_only = await http.get("/api/t/PETR4/context?sections=price")
        price_body = price_only.json() if price_only.headers.get(
            "content-type", ""
        ).startswith("application/json") else {}
        price_data = price_body.get("data") or {}
        price_horizon = price_data.get("events_horizon_days")
        check(
            price_only.status_code == 200
            and price_data.get("events_ahead") == []
            and price_horizon is not None
            and "price" in price_data
            and price_body.get("meta", {}).get("truncated") is False,
            "sections=price → 200, events_ahead vazio e events_horizon_days presente",
            f"HTTP {price_only.status_code} horizonte={price_horizon}",
        )

        # Janela fechada do iv_vs_rv_fwd: recalcula no Parquet (âncora nas últimas
        # 252 barras do papel, §4.5.1) e compara com o `n` devolvido pelo serviço.
        if "PETR4" in tickers:
            expected, open_window = iv_window_check("PETR4", last)
            body = (await http.get("/api/t/PETR4/context")).json()
            got = (((body.get("data") or {}).get("vol") or {}).get("iv_vs_rv_fwd") or {}).get("n")
            check(
                got == expected,
                "iv_vs_rv_fwd só conta janelas fechadas",
                f"n={got} esperado={expected} abertas={open_window}",
            )

    failed = [label for ok, label in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} critérios PASS")
    for label in failed:
        print(f"  FAIL: {label}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main_async()))
