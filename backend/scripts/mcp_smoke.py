"""Fumaça do MCP/HTTP do F3 (não é suíte de testes — ADR-019).

Roda **no container** (`podman compose run --rm test python scripts/mcp_smoke.py`),
contra o servidor `app` no ar. O que ele prova, com saída colada:

1. `tools/list` traz `health`, `screen`, `underlying`, `chain`, `series`, `events`,
   `positions`, `structure_eval` e `context` (F15), cada uma com "Use quando" e
   "Não use para" e sem vocabulário preditivo;
2. `screen` de 19/11 devolve 289/163/126, IV mediana 34,915 e VRP −42,398
   (n=83, modelo 9 — a escada do forward da F16 subiu a cobertura; 31,404/−32,511
   n=32 no modelo 8, 31,112/−32,511 n=36 no modelo 7; n=34 no 6,
   31,146/−32,477 n=36 no modelo 5 e 31,43/−30,66 n=35 no modelo 2 — conferidas
   no Parquet em 29/11/2026 e re-medidas em 02/12/2026), com no máximo 60
   linhas e `truncated` coerente;
3. `underlying PETR4` traz spot 42,67, IV 31,40 (modelo 6 em diante; 31,43 até o 5),
   88/782 séries, 25 vencimentos;
4. `chain` respeita `delta_range`/`liquidity` e `max_rows`; `events` traz o
   próximo resultado com `actual`/`estimated` e sua grade é coerente com a
   última sessão do `health`;
5. MCP e HTTP devolvem **o mesmo JSON** para `health`, `screen` e `underlying`;
6. erro de ticker/data sai `{"error": {code, message, hint}}`, sem traceback;
7. nenhuma lista passa de 60 linhas; o envelope de 200 KB trunca com
   `truncated: true` (provado no serializador com 3.000 linhas sintéticas);
8. `grep` de termos preditivos nas respostas = 0.
9. Extensão F15: `underlying` traz `data.stock` (seção `stock`) igual ao
   `context` na mesma sessão, `screen?include_stock=true` põe o mesmo bloco em
   cada linha da página, `screen` sem o parâmetro não tem a chave `stock` e
   `sections=stock` devolve só o bloco (com `sections=foo` ainda 400).

URLs por ambiente: `B3_MCP_URL` (default `http://host.containers.internal:8080/mcp`)
e `B3_HTTP_URL` (default `http://host.containers.internal:8080`).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import Iterable
from datetime import date
from typing import Any

import httpx
from mcp import Client

from b3o.api.serialize import MAX_RESPONSE_BYTES, MAX_ROWS, envelope

MCP_URL = os.environ.get("B3_MCP_URL", "http://host.containers.internal:8080/mcp")
HTTP_URL = os.environ.get("B3_HTTP_URL", "http://host.containers.internal:8080")
SESSION = "2026-11-19"
TICKER = "PETR4"
SERIES_TICKER = "PETRL44"
SERIES_MATURITY = "2026-12-18"
TOOLS = (
    "health",
    "screen",
    "underlying",
    "chain",
    "series",
    "events",
    "entry_sheet",
    "positions",
    "structure_eval",
    "context",
    "brief",
    "filters",
    "filter_save",
    "filter_history",
)
STRUCTURE = {
    "underlying": TICKER,
    "date": SESSION,
    "legs": [
        {"kind": "option", "ticker": "PETRL44", "side": "short", "quantity": 100},
        {"kind": "stock", "ticker": TICKER, "side": "long", "quantity": 100},
    ],
    "capital": 5000,
    "scenarios": True,
}
BANNED = re.compile(
    r"signal_class|premium|acerto|ranking|caro|barato|recomend", re.IGNORECASE
)

RESULTS: list[tuple[bool, str]] = []
PAYLOADS: list[dict[str, Any]] = []


def check(ok: bool, label: str, detail: str = "") -> None:
    """Registra um critério; imprime PASS/FAIL com a evidência."""
    RESULTS.append((ok, label))
    suffix = f" — {detail}" if detail else ""
    print(f"[{'PASS' if ok else 'FAIL'}] {label}{suffix}")


def payload(result: Any) -> dict[str, Any]:
    """Conteúdo estruturado da tool (ou o texto JSON, se o SDK só mandar texto)."""
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if text:
            return json.loads(text)
    raise AssertionError("tool sem conteúdo JSON")


def lists_in(value: Any, path: str = "") -> list[tuple[str, list[Any]]]:
    """Todas as listas do payload (para o limite de 60 linhas)."""
    found: list[tuple[str, list[Any]]] = []
    if isinstance(value, dict):
        for key, item in value.items():
            found.extend(lists_in(item, f"{path}.{key}" if path else key))
    elif isinstance(value, list):
        found.append((path, value))
    return found


def without_notes(value: Any) -> Any:
    """Texto de apresentação não entra no grep de vocabulário do produto.

    `notes` é texto livre do dono e `sort_note` é a nota **fixa** de apresentação
    da ADR-098/106 ("não é recomendação..."). As duas chaves são excluídas sem
    editar o texto nem renomear campo (o grep continua cobrindo os dados).
    """
    excluded = {"notes", "sort_note"}
    if isinstance(value, dict):
        return {
            key: without_notes(item)
            for key, item in value.items()
            if key not in excluded
        }
    if isinstance(value, list):
        return [without_notes(item) for item in value]
    return value


def max_response_size() -> tuple[int, str]:
    """Maior lista + tamanho do maior payload real (evidência do teto)."""
    biggest = 0
    where = ""
    for item in PAYLOADS:
        size = len(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode())
        if size > biggest:
            biggest, where = size, str(item.get("data", {}).get("ticker") or "?")
    return biggest, where


async def call(client: Client, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Chama a tool e guarda o payload para as verificações globais."""
    started = time.perf_counter()
    result = await client.call_tool(name, arguments)
    elapsed = time.perf_counter() - started
    body = payload(result)
    PAYLOADS.append(body)
    keys = ", ".join(list(body)[:4])
    print(f"  · {name}({arguments}) {elapsed:.2f}s · {keys}")
    return body


async def http_get(client: httpx.AsyncClient, path: str) -> dict[str, Any]:
    response = await client.get(path)
    return response.json()


def verify_context(body: dict[str, Any], health: dict[str, Any]) -> None:
    """Critério F15: contexto tem stock_version, seções e lista `events_ahead`."""
    data = body.get("data") or {}
    sections = ("price", "technical", "distribution", "market", "vol", "dividends",
                "options_activity", "lending", "history_position", "changes")
    # O número sobe com `STOCK_VERSION` (hoje 4): comparar com o que o `health`
    # publica em vez de cravar o literal — o critério virava falso por construção
    # a cada mudança de fórmula (revisão da F15, achado 10).
    expected_version = (
        ((health.get("data") or {}).get("f15") or {}).get("stock_metrics") or {}
    ).get("stock_version")
    check(
        expected_version is not None and data.get("stock_version") == expected_version,
        "context data.stock_version = health.f15.stock_metrics.stock_version",
        f"{data.get('stock_version')} × {expected_version}",
    )
    check(
        all(name in data for name in sections),
        "context traz as seções do contrato §6",
        json.dumps([name for name in sections if name not in data]),
    )
    check(
        isinstance(data.get("events_ahead"), list),
        "context events_ahead é lista (list_key do envelope)",
        str(type(data.get("events_ahead")).__name__),
    )
    meta = body.get("meta") or {}
    # `meta.total` é contado **antes** do corte em 60 (contrato §6): a igualdade só
    # vale quando nada trunca. Com um papel de > 60 eventos no horizonte, exigir
    # `total == len` reprovaria uma implementação correta (re-revisão, R4).
    check(
        meta.get("returned") == len(data.get("events_ahead") or [])
        and isinstance(meta.get("total"), int)
        and meta["total"] >= meta["returned"]
        and meta.get("truncated") is (meta["total"] > meta["returned"]),
        "context meta.total ≥ returned = len(events_ahead), truncated coerente",
        json.dumps(meta),
    )
    check(
        body.get("as_of_session") is not None
        and body.get("model_version") == (health.get("data") or {}).get("model_version"),
        "context envelope com as_of_session e model_version do health",
        f"{body.get('as_of_session')}/{body.get('model_version')}",
    )


def verify_screen(body: dict[str, Any]) -> None:
    """Critério 3: números do painel idênticos à medição do F2."""
    summary = body["data"]["summary"]
    check(summary["total"] == 289, "screen.total = 289", str(summary["total"]))
    check(summary["ok"] == 163, "screen.ok = 163", str(summary["ok"]))
    check(summary["excluded"] == 126, "screen.excluded = 126", str(summary["excluded"]))
    check(
        summary["by_reason"] == {"no_trade": 2, "no_options": 124},
        "screen.by_reason = {no_trade: 2, no_options: 124}",
        json.dumps(summary["by_reason"]),
    )
    check(
        abs(summary["iv_median"] - 34.914575) < 0.01 and summary["iv_count"] == 83,
        "screen IV mediana 34,915 (n=83, modelo 9)",
        f"{summary['iv_median']} n={summary['iv_count']}",
    )
    check(
        abs(summary["vrp_median"] + 42.397561) < 0.01 and summary["vrp_count"] == 83,
        "screen VRP mediana −42,398 (n=83, modelo 9)",
        f"{summary['vrp_median']} n={summary['vrp_count']}",
    )
    check(
        body["meta"]["total"] == 289 and body["meta"]["returned"] == 20,
        "screen meta total/returned = 289/20",
        json.dumps(body["meta"]),
    )
    check(
        len(body["data"]["rows"]) == 20,
        "screen rows = 20",
        str(len(body["data"]["rows"])),
    )


def verify_underlying(body: dict[str, Any]) -> None:
    """Critério 4: números de PETR4 em 19/11."""
    data = body["data"]
    summary = data["summary"]
    check(
        abs(summary["spot_brl"] - 42.67) < 0.005,
        "underlying PETR4 spot = 42,67",
        str(summary["spot_brl"]),
    )
    check(
        abs(summary["iv_atm_30d"] - 31.4002) < 0.01,
        "underlying PETR4 iv_atm_30d = 31,40 (modelo 6+)",
        str(summary["iv_atm_30d"]),
    )
    check(
        summary["n_series"] == 782
        and summary["n_liquid_series"] == 88
        and summary["n_expiries"] == 25,
        "underlying PETR4 séries 88/782 e 25 vencimentos",
        f"{summary['n_liquid_series']}/{summary['n_series']}/{summary['n_expiries']}",
    )
    check(
        len(data["term"]) == 25 and data["counts"]["term"] == 25,
        "underlying term = 25 vencimentos",
        str(len(data["term"])),
    )
    check(
        body["meta"]["total"] == 112
        and body["meta"]["returned"] == 60
        and body["meta"]["truncated"] is True,
        "underlying smile truncado em 60 de 112",
        json.dumps(body["meta"]),
    )
    check(
        len(data["history"]) == 60,
        "underlying history = 60 sessões",
        str(len(data["history"])),
    )


def verify_chain(body: dict[str, Any]) -> None:
    """Critério 4: chain respeita filtros e o teto de 60."""
    rows = body["data"]["rows"]
    check(
        all(row["is_liquid"] for row in rows),
        "chain strict: todas as linhas com is_liquid",
        f"n={len(rows)}",
    )
    check(
        all(0.25 <= abs(row["delta"]) <= 0.75 for row in rows if row["delta"] is not None),
        "chain delta_range 0,25–0,75 respeitado",
        f"n={len(rows)}",
    )
    check(
        body["meta"]["returned"] <= 60,
        "chain ≤ 60 linhas",
        json.dumps(body["meta"]),
    )


def iso_date(value: Any) -> bool:
    """`YYYY-MM-DD` canônico (o `fromisoformat` aceita formas mais largas)."""
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def verify_events(body: dict[str, Any], health: dict[str, Any]) -> None:
    """Critério 4: próximo resultado com actual/estimated e grade da última sessão.

    `events` não recebe data: lista os vencimentos da **última** sessão do lake.
    A contagem é por sessão e **não** é monotônica (25 em 19/11, 28 em 23/11,
    23 em 26/11 com o modelo 3), então não há piso histórico para testar. A
    invariante é a coerência com o `health`: mesma sessão, lista não vazia,
    ordenada, sem duplicatas, em ISO e dentro do teto, com o `counts` declarado
    batendo com a lista devolvida.
    """
    data = body["data"]
    maturities = data["maturities"]
    next_earnings = data["next_earnings"]
    last_session = (health.get("data") or {}).get("last_session")
    check(
        last_session is not None and body["as_of_session"] == last_session,
        "events as_of_session = health.data.last_session",
        f"{body['as_of_session']} vs {last_session}",
    )
    check(
        next_earnings is not None and next_earnings["kind"] in ("actual", "estimated"),
        "events next_earnings com actual/estimated",
        json.dumps(next_earnings),
    )
    check(
        0 < len(maturities) <= MAX_ROWS
        and maturities == sorted(set(maturities))
        and all(iso_date(value) for value in maturities),
        "events maturities: 1..60, únicas, ordenadas e ISO",
        f"n={len(maturities)} · {maturities[:1]}…{maturities[-1:]}",
    )
    check(
        data["counts"]["maturities"] == len(maturities),
        "events counts.maturities = len(maturities)",
        f"{data['counts']['maturities']} vs {len(maturities)}",
    )
    check(
        any(row["kind"] == "dividend" for row in data["strike_events"]),
        "events strike_events inclui dividend",
        f"n={len(data['strike_events'])}",
    )


def verify_stock_block(
    underlying: dict[str, Any],
    context: dict[str, Any],
    screen_plain: dict[str, Any],
    screen_stock: dict[str, Any],
    stock_row: dict[str, Any] | None,
    stock_context: dict[str, Any],
    health: dict[str, Any],
) -> None:
    """Extensão F15: bloco `stock` do `underlying` e o opt-in do `screen`.

    A prova é de **igualdade numérica**: o bloco só repete a linha gravada de
    `metrics_stock` da sessão, que o `context` também expõe. Nada é recalculado
    aqui — comparar com o `context` é comparar duas leituras da mesma linha.
    """
    expected_version = (
        ((health.get("data") or {}).get("f15") or {}).get("stock_metrics") or {}
    ).get("stock_version")
    data = underlying.get("data") or {}
    block = data.get("stock") or {}
    context_data = context.get("data") or {}
    technical = context_data.get("technical") or {}
    price = context_data.get("price") or {}
    market = context_data.get("market") or {}
    check(
        isinstance(data.get("stock"), dict),
        "underlying traz data.stock como objeto",
        str(type(data.get("stock")).__name__),
    )
    check(
        expected_version is not None and block.get("stock_version") == expected_version,
        "underlying stock_version = health.f15.stock_metrics.stock_version",
        f"{block.get('stock_version')} × {expected_version}",
    )
    check(
        block.get("stock_version") is not None
        and block.get("stock_version") == context_data.get("stock_version")
        and underlying.get("as_of_session") == context.get("as_of_session"),
        "underlying stock e context na mesma sessão e versão",
        f"{underlying.get('as_of_session')}/{context.get('as_of_session')} · "
        f"{block.get('stock_version')}/{context_data.get('stock_version')}",
    )
    pairs = (
        ("rsi14", block.get("rsi14"), technical.get("rsi14")),
        ("ret_20d_pct", block.get("ret_20d_pct"), price.get("ret_20d_pct")),
        ("beta_252", block.get("beta_252"), market.get("beta_252")),
    )
    check(
        all(_same_number(left, right) for _, left, right in pairs),
        "underlying stock = context em rsi14/ret_20d_pct/beta_252",
        json.dumps({name: [left, right] for name, left, right in pairs}),
    )
    fields = (
        "adjust_source",
        "ret_5d_pct",
        "ret_20d_pct",
        "ret_60d_pct",
        "ret_252d_pct",
        "rsi14",
        "atr14_pct",
        "adx14",
        "beta_252",
        "dist_high_252_pct",
        "dist_low_252_pct",
        "vol_rel_20",
        "rv_cc_30",
    )
    missing = [name for name in fields if name not in block]
    check(
        not missing and isinstance(block.get("flags"), list),
        "underlying stock traz os 13 campos do contrato + flags",
        json.dumps(missing),
    )
    rows_plain = (screen_plain.get("data") or {}).get("rows") or []
    check(
        bool(rows_plain) and all("stock" not in row for row in rows_plain),
        "screen sem include_stock não tem a chave stock",
        f"linhas={len(rows_plain)}",
    )
    rows_stock = (screen_stock.get("data") or {}).get("rows") or []
    check(
        bool(rows_stock) and all(isinstance(row.get("stock"), dict) for row in rows_stock),
        "screen?include_stock=true traz stock em toda linha da página",
        f"linhas={len(rows_stock)}",
    )
    check(
        stock_row is not None,
        "screen?include_stock=true tem linha com rsi14 preenchido",
        (stock_row or {}).get("underlying") or "—",
    )
    if stock_row is None:
        return
    row_block = stock_row.get("stock") or {}
    row_context = stock_context.get("data") or {}
    row_pairs = (
        ("rsi14", row_block.get("rsi14"), (row_context.get("technical") or {}).get("rsi14")),
        (
            "ret_20d_pct",
            row_block.get("ret_20d_pct"),
            (row_context.get("price") or {}).get("ret_20d_pct"),
        ),
        (
            "dist_high_252_pct",
            row_block.get("dist_high_252_pct"),
            (row_context.get("price") or {}).get("dist_high_252_pct"),
        ),
    )
    check(
        all(_same_number(left, right) for _, left, right in row_pairs),
        f"screen stock de {stock_row.get('underlying')} = context nas 3 colunas",
        json.dumps({name: [left, right] for name, left, right in row_pairs}),
    )
    check(
        row_block.get("stock_version") == row_context.get("stock_version")
        and stock_context.get("as_of_session") == screen_stock.get("as_of_session"),
        f"screen stock de {stock_row.get('underlying')} na sessão e versão do context",
        f"{stock_context.get('as_of_session')}/{screen_stock.get('as_of_session')}",
    )


def _same_number(left: Any, right: Any) -> bool:
    """Dois números iguais na serialização (6 casas) — `None` não é igual a nada."""
    if isinstance(left, bool) or isinstance(right, bool):
        return False
    if not isinstance(left, int | float) or not isinstance(right, int | float):
        return False
    return abs(float(left) - float(right)) <= 1e-9


def verify_limits_and_banned() -> None:
    """Critérios 6 e 7: listas ≤ 60 e zero vocabulário preditivo."""
    over = [
        (name, len(items))
        for item in PAYLOADS
        for name, items in lists_in(item)
        if len(items) > 60
    ]
    check(not over, "nenhuma lista > 60 linhas", json.dumps(over))
    text = json.dumps(without_notes(PAYLOADS), ensure_ascii=False)
    for field in (
        "net_premium_low_brl",
        "net_premium_high_brl",
        "net_premium_brl",
        "premium_brl",
        # Fase C (custo): mesmo precedente dos nomes acima — campo do contrato.
        "net_premium_with_cost_brl",
        "total_pct_of_premium",
        "no_premium",
        # F19.8: código de void do pré-registro (`no_premium_pct`), não
        # vocabulário preditivo — mesmo precedente dos nomes acima.
        "no_premium_pct",
        # F19.8: `basis` das estruturas no contrato f19 §5.2 (denominador do %).
        "gross_premium",
        # F19.1: nome de campo do contrato f19 §3.1, não vocabulário preditivo.
        "theta_pct_premium",
    ):
        text = text.replace(field, "campo")
    hits = sorted(set(BANNED.findall(text)))
    check(not hits, "grep preditivo nas respostas = 0", json.dumps(hits))
    biggest, where = max_response_size()
    check(
        biggest < MAX_RESPONSE_BYTES,
        "maior resposta real abaixo de 200 KB",
        f"{biggest} bytes ({where})",
    )
    synthetic = {
        "rows": [
            {"ticker": "PETRL44", "strike_brl": 43.16, "iv_pct": 32.8, "flags": ["t_estimated"]}
            for _ in range(3000)
        ]
    }
    truncated = envelope(
        synthetic,
        as_of_session=SESSION,
        model_version=2,
        list_key="rows",
    )
    size = len(json.dumps(truncated, ensure_ascii=False, separators=(",", ":")).encode())
    check(
        truncated["meta"]["truncated"] is True
        and truncated["meta"]["returned"] < 3000
        and size <= MAX_RESPONSE_BYTES,
        "envelope de 200 KB trunca com truncated: true",
        f"{json.dumps(truncated['meta'])} · {size} bytes",
    )


def verify_errors(bodies: Iterable[dict[str, Any]]) -> None:
    """Critério 5: erro estruturado e sem traceback."""
    expected = {"ticker_not_found", "no_session"}
    seen = {
        body.get("error", {}).get("code")
        for body in bodies
        if isinstance(body.get("error"), dict)
    }
    check(expected <= seen, "erros ticker_not_found e no_session", json.dumps(sorted(seen)))
    text = json.dumps(list(bodies), ensure_ascii=False)
    check("Traceback" not in text and "File \"" not in text, "nenhum traceback na resposta")


BRIEF_SECTIONS = ["health", "positions", "filters", "liquid", "agenda", "notes"]


def verify_brief(body: dict[str, Any], health: dict[str, Any]) -> None:
    """F17.9/F19.6: seções na ordem fixa, sessão do health, < 60 KB e sem vocabulário proibido."""
    data = body.get("data") or {}
    order = [key for key in data if key in BRIEF_SECTIONS]
    check(
        order == BRIEF_SECTIONS,
        f"brief traz as {len(BRIEF_SECTIONS)} seções na ordem fixa",
        json.dumps(order),
    )
    check(
        body.get("as_of_session") == (health.get("data") or {}).get("last_session"),
        "brief as_of_session = health.last_session",
        str(body.get("as_of_session")),
    )
    text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    size = len(text.encode("utf-8"))
    check(size < 60_000, "brief < 60 KB", f"{size} bytes")
    hits = sorted(set(BRIEF_BANNED.findall(text)))
    check(not hits, "brief sem vocabulário preditivo", json.dumps(hits))
    rows = (data.get("liquid") or {}).get("rows") or []
    check(
        all(row.get("n_liquid_series", 0) >= 1 for row in rows) and len(rows) > 0,
        "brief liquid: só papéis com série líquida",
        str(len(rows)),
    )


BRIEF_BANNED = re.compile(
    r"premium_rich|premium_cheap|signal_class|acerto|ranking|caro|barato|recomend|previs",
    re.IGNORECASE,
)


async def main_async() -> int:
    print(f"MCP  {MCP_URL}\nHTTP {HTTP_URL}\n")
    errors: list[dict[str, Any]] = []
    async with Client(MCP_URL) as client, httpx.AsyncClient(
        base_url=HTTP_URL, timeout=120.0
    ) as http:
        tools = await client.list_tools()
        names = [tool.name for tool in tools.tools]
        check(
            names == list(TOOLS),
            f"tools/list = as {len(TOOLS)} tools "
            "(F3/F4 + entry_sheet + positions + context + brief + filters + filter_save "
            "+ filter_history)",
            json.dumps(names),
        )
        for tool in tools.tools:
            text = tool.description or ""
            ok = "Use quando" in text and "Não use para" in text
            check(ok, f"descrição de {tool.name}: use quando/não use para")
            hits = sorted(set(BANNED.findall(text)))
            check(not hits, f"descrição de {tool.name} sem termo preditivo", json.dumps(hits))

        health = await call(client, "health", {})
        screen = await call(client, "screen", {"date": SESSION, "max_rows": 20})
        underlying = await call(client, "underlying", {"ticker": TICKER, "date": SESSION})
        underlying_stock = await call(
            client, "underlying", {"ticker": TICKER, "sections": "stock"}
        )
        screen_stock = await call(
            client, "screen", {"max_rows": 60, "include_stock": True}
        )
        context = await call(client, "context", {"ticker": TICKER})
        chain = await call(client, "chain", {"ticker": TICKER, "date": SESSION})
        chain_all = await call(
            client,
            "chain",
            {
                "ticker": TICKER,
                "date": SESSION,
                "delta_min": 0.0,
                "delta_max": 1.0,
                "liquidity": "all",
                "max_rows": 60,
            },
        )
        series = await call(
            client,
            "series",
            {"ticker": SERIES_TICKER, "maturity": SERIES_MATURITY, "days": 60},
        )
        series_zero = await call(
            client,
            "series",
            {"ticker": SERIES_TICKER, "maturity": SERIES_MATURITY, "days": 0},
        )
        events = await call(client, "events", {"ticker": TICKER})
        # F19.1–3: mesma ferramenta da ficha entra no grep de vocabulário e na
        # medição de tamanho; a prova funcional está em entry_sheet_smoke.py.
        await call(client, "entry_sheet", {"date": SESSION, "max_rows": 2})
        # F19.4–6: lista de filtros salvos. A **escrita** (`filter_save`) é
        # provada no filter_smoke, em schema descartável — rodar aqui gravaria
        # versão nova no schema oficial a cada fumaça (append-only, não apaga).
        filters_body = await call(client, "filters", {})
        position_pages: list[dict[str, Any]] = []
        position_offset = 0
        for _ in range(1000):
            page = await call(
                client,
                "positions",
                {"date": SESSION, "max_rows": 1, "offset": position_offset},
            )
            position_pages.append(page)
            next_offset = page.get("meta", {}).get("next_offset")
            if next_offset is None or next_offset <= position_offset:
                break
            position_offset = next_offset
        structure = await call(
            client,
            "structure_eval",
            {
                "underlying": STRUCTURE["underlying"],
                "date": STRUCTURE["date"],
                "legs": STRUCTURE["legs"],
                "capital": STRUCTURE["capital"],
                "scenarios": STRUCTURE["scenarios"],
            },
        )

        print("\nHTTP nos mesmos parâmetros:")
        http_health = await http_get(http, "/api/health")
        http_screen = await http_get(
            http, f"/api/screen?date={SESSION}&max_rows=20"
        )
        http_screen_stock = await http_get(
            http, "/api/screen?max_rows=60&include_stock=true"
        )
        http_underlying = await http_get(http, f"/api/t/{TICKER}?date={SESSION}")
        http_underlying_stock = await http_get(http, f"/api/t/{TICKER}?sections=stock")
        http_context = await http_get(http, f"/api/t/{TICKER}/context")
        http_position_pages: list[dict[str, Any]] = []
        position_offset = 0
        for _ in range(1000):
            page = await http_get(
                http,
                f"/api/positions?date={SESSION}&max_rows=1&offset={position_offset}",
            )
            http_position_pages.append(page)
            next_offset = page.get("meta", {}).get("next_offset")
            if next_offset is None or next_offset <= position_offset:
                break
            position_offset = next_offset
        http_structure = (await http.post("/api/structure", json=STRUCTURE)).json()
        http_filters = await http_get(http, "/api/filters")
        saved_filters = (filters_body.get("data") or {}).get("filters") or []
        http_saved = (http_filters.get("data") or {}).get("filters") or []
        check(filters_body == http_filters, "MCP = HTTP em filters (lista)")
        filter_match_body: dict[str, Any] | None = None
        http_filter_match: dict[str, Any] | None = None
        if saved_filters:
            filter_id = str(saved_filters[0]["id"])
            filter_match_body = await call(
                client, "filters", {"filter_id": filter_id, "max_rows": 5}
            )
            http_filter_match = await http_get(
                http, f"/api/filters/{filter_id}/matches?max_rows=5"
            )
            check(
                filter_match_body == http_filter_match,
                "MCP = HTTP em filters(filter_id) (acertos)",
            )

        # F19.9: a tool do histórico condicional só lê o JSON gravado. Sem o
        # arquivo, o erro é explícito (não depende de o run ter acontecido).
        missing_history = await call(client, "filter_history", {"filter_id": "999999"})
        check(
            (missing_history.get("error") or {}).get("code") == "filter_history_missing",
            "filter_history sem arquivo -> filter_history_missing",
            json.dumps(missing_history.get("error")),
        )
        # O histórico é de **uma versão** do filtro: a lista ativa
        # (`filters` sem histórico) pode mostrar outra versão, então as versões
        # vêm de `GET /api/filters?history=true`.
        all_filters = (
            (await http_get(http, "/api/filters?history=true&max_rows=60")).get("data")
            or {}
        ).get("filters") or []
        history: dict[str, Any] | None = None
        for item in all_filters:
            body = await call(client, "filter_history", {"filter_id": str(item["id"])})
            if isinstance(body.get("data"), dict) and body["data"].get("results"):
                history = body
                break
        if history is not None:
            data = history["data"]
            check(
                isinstance(history.get("meta"), dict)
                and isinstance(data.get("prereg"), dict),
                "filter_history do exemplo traz meta e prereg",
                json.dumps(history.get("error")),
            )
            check(
                str(history["meta"].get("prereg_sha256"))
                == str(data["prereg"].get("sha256")),
                "filter_history: sha do pré-registro no dado e no meta",
            )
            check(
                data.get("results", {}).get("2024-2025") is not None
                and data.get("results", {}).get("2026") is not None,
                "filter_history traz as duas amostras",
            )
            check(
                any("distribuição passada" in str(note) for note in data.get("notes", [])),
                "filter_history com a nota 'distribuição passada'",
            )
            check(
                data.get("filter", {}).get("versao") == int(data["filter"]["versao"]),
                "filter_history publica `filter.versao` como inteiro",
                repr(data.get("filter", {}).get("versao")),
            )
        else:
            print("  · filter_history: nenhum histórico gravado (prova pulada)")

        # ADR-045: `writes_require_token` existe só no HTTP (não é dado do lake).
        http_health_data = dict(http_health.get("data") or {})
        writes_flag = http_health_data.pop("writes_require_token", None)
        check(isinstance(writes_flag, bool), "HTTP health traz writes_require_token booleano")
        if writes_flag:
            refused = await call(
                client,
                "filter_save",
                {
                    "name": "mcp-smoke",
                    "definition": [
                        {"field": "n_liquid_series", "op": ">=", "value": 0}
                    ],
                },
            )
            check(
                (refused.get("error") or {}).get("code") == "unauthorized",
                "filter_save recusa pelo MCP quando APP_TOKEN está configurado",
                json.dumps(refused.get("error")),
            )
        else:
            print(
                "  · filter_save: escrita não exercitada no schema oficial "
                "(APP_TOKEN vazio; a prova está no filter_smoke, schema descartável)"
            )
        check(
            "writes_require_token" not in (health.get("data") or {}),
            "MCP health sem writes_require_token",
        )
        check(
            health == {**http_health, "data": http_health_data},
            "MCP = HTTP em health (fora writes_require_token)",
        )
        check(screen == http_screen, "MCP = HTTP em screen")
        check(underlying == http_underlying, "MCP = HTTP em underlying")
        check(context == http_context, "MCP = HTTP em context")
        check(
            position_pages == http_position_pages,
            "MCP = HTTP em todas as páginas de positions",
        )
        check(structure == http_structure, "MCP = HTTP em structure_eval")
        check(
            screen_stock == http_screen_stock,
            "MCP = HTTP em screen include_stock=true",
        )
        check(
            underlying_stock == http_underlying_stock,
            "MCP = HTTP em underlying sections=stock",
        )

        stock_row = next(
            (
                row
                for row in (screen_stock.get("data") or {}).get("rows") or []
                if (row.get("stock") or {}).get("stock_version") is not None
                and (row.get("stock") or {}).get("rsi14") is not None
            ),
            None,
        )
        stock_context = await call(
            client,
            "context",
            {"ticker": (stock_row or {}).get("underlying") or TICKER},
        )
        verify_stock_block(
            underlying_stock,
            context,
            screen,
            screen_stock,
            stock_row,
            stock_context,
            health,
        )
        stock_only = http_underlying_stock.get("data") or {}
        section_view = {
            key: (
                len(stock_only.get(key) or [])
                if isinstance(stock_only.get(key), list)
                else stock_only.get(key) is not None
            )
            for key in ("summary", "term", "smile", "history", "stock")
        }
        check(
            section_view
            == {
                "summary": False,
                "term": 0,
                "smile": 0,
                "history": 0,
                "stock": True,
            },
            "GET /api/t/PETR4?sections=stock devolve só o bloco stock",
            json.dumps(section_view),
        )

        verify_screen(screen)
        verify_underlying(underlying)
        verify_context(context, health)
        verify_chain(chain)
        verify_events(events, health)
        positions = position_pages[0]
        position_total = positions.get("meta", {}).get("total", 0)
        check(
            positions["data"]["totals"]["open_positions"] == position_total,
            "positions: totals.open_positions compara com meta.total",
            json.dumps(positions["data"]["totals"]),
        )
        check(
            len(position_pages) == max(1, position_total)
            and all(
                page.get("meta", {}).get("next_offset") is None
                for page in position_pages[-1:]
            ),
            "positions percorre offset/next_offset quando há mais de uma página",
            f"total={position_total} · páginas={len(position_pages)}",
        )
        check(
            chain_all["meta"]["total"] >= 60
            and chain_all["meta"]["returned"] == 60
            and chain_all["meta"]["truncated"] is True,
            "chain all trunca a grade em 60 com truncated",
            json.dumps(chain_all["meta"]),
        )
        check(
            series["data"]["underlying"] == TICKER
            and series["data"]["ticker"] == SERIES_TICKER
            and series["data"]["maturity"] == SERIES_MATURITY
            and len(series["data"]["history"]) > 0,
            "series devolve identidade + subjacente + histórico",
            f"n={len(series['data']['history'])}",
        )
        check(
            len(series_zero["data"]["history"]) == 0
            and series_zero["data"]["last"] is not None,
            "series days=0 devolve histórico vazio (não tudo)",
            f"n={len(series_zero['data']['history'])}",
        )
        zero_book = [
            row
            for row in chain_all["data"]["rows"]
            if row["bid_brl"] == 0 or row["ask_brl"] == 0
        ]
        check(
            not zero_book,
            "chain: book ausente é null, nunca 0,0",
            f"linhas com zero={len(zero_book)}",
        )
        check(
            structure["data"]["net_premium_brl"] == 4109.0
            and structure["data"]["breakeven_brl"] == [41.09]
            and structure["data"]["max_gain_brl"] == 207.0
            and structure["data"]["capital_committed_brl"] == 4109.0
            and structure["data"]["structure_version"] == 1,
            "structure_eval coberta: 4109 / 41,09 / 207 / 4109 / v1",
            json.dumps(
                {
                    key: structure["data"][key]
                    for key in (
                        "net_premium_brl",
                        "breakeven_brl",
                        "max_gain_brl",
                        "capital_committed_brl",
                        "structure_version",
                    )
                }
            ),
        )
        check(
            len(structure["data"]["scenarios"]) == 45
            and len(structure["data"]["payoff"]) <= 60,
            "structure_eval payoff ≤ 60 e 45 cenários",
            f"{len(structure['data']['payoff'])}/{len(structure['data']['scenarios'])}",
        )

        print("\nErros de parâmetro/rota (HTTP):")
        bad_parameter = await http.get("/api/screen?max_rows=abc")
        bad_body = bad_parameter.json()
        check(
            bad_parameter.status_code == 400
            and bad_body.get("error", {}).get("code") == "bad_request",
            "max_rows malformado → 400 {error:{code:bad_request}}",
            f"HTTP {bad_parameter.status_code} {json.dumps(bad_body)[:80]}",
        )
        bad_sections = await http.get(f"/api/t/{TICKER}?sections=foo")
        bad_sections_body = bad_sections.json()
        check(
            bad_sections.status_code == 400
            and bad_sections_body.get("error", {}).get("code") == "bad_request",
            "sections=foo continua 400 bad_request",
            f"HTTP {bad_sections.status_code} {json.dumps(bad_sections_body)[:80]}",
        )
        missing_route = await http.get("/api/nope")
        missing_body = missing_route.json()
        check(
            missing_route.status_code == 404
            and missing_body.get("error", {}).get("code") == "not_found",
            "rota /api desconhecida → 404 {error:{code:not_found}}",
            f"HTTP {missing_route.status_code} {json.dumps(missing_body)[:80]}",
        )

        print("\nErros (MCP):")
        errors.append(await call(client, "underlying", {"ticker": "XXXX9"}))
        errors.append(await call(client, "context", {"ticker": "XXXX9"}))
        errors.append(await call(client, "screen", {"date": "2026-11-21"}))
        verify_errors(errors)

        verify_limits_and_banned()

        verify_brief(await call(client, "brief", {}), health)

    failed = [label for ok, label in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} critérios PASS")
    if failed:
        print("FALHAS: " + "; ".join(failed))
        return 1
    print("SMOKE OK")
    return 0


def main() -> None:
    for _ in range(40):
        try:
            if httpx.get(f"{HTTP_URL}/api/health", timeout=15).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    else:
        print(f"servidor não ficou pronto em {HTTP_URL}")
        raise SystemExit(1)
    raise SystemExit(asyncio.run(main_async()))


if __name__ == "__main__":
    main()
