"""Fumaça da ficha de entrada (F19.1–F19.3) — não é suíte de testes (ADR-019).

Roda no container, com `app` no ar::

    podman compose run --rm test python scripts/entry_sheet_smoke.py

Prova: sessão do lake, 93 séries `is_liquid` no tier A (conferidas no Parquet),
filtros e validação, ordem com nota, teto de 60 KB por página, HTTP == MCP e
vocabulário descritivo. Evidência em `/data/out/f19-a-2026-12-03/smoke.json`.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb
import httpx
from mcp import Client

HTTP_URL = os.environ.get("B3_HTTP_URL", "http://app:8083").rstrip("/")
MCP_URL = os.environ.get("B3_MCP_URL", "http://app:8083/mcp")
SESSION = "2026-12-02"
SORT_NOTE = "ordem de apresentação; não é recomendação nem classe de sinal"
MAX_BYTES = 60_000
OUT = Path("/data/out/f19-a-2026-12-03/smoke.json")
BANNED = re.compile(
    r"\bsignal_class\b|premium_rich|premium_cheap|\bacerto\b|\branking\b"
    r"|\bcaro\b|\bbarato\b|\brecomend",
    re.I,
)

RESULTS: list[tuple[bool, str, str]] = []


def check(ok: bool, label: str, detail: str = "") -> None:
    RESULTS.append((ok, label, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))


def size(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def derive_liquid_count() -> int:
    root = Path(os.environ.get("B3_DATA_DIR", "/data"))
    paths = sorted((root / "metrics_series").glob("year=2026/*.parquet"))
    con = duckdb.connect()
    rows = con.execute(
        "SELECT count(*) FROM read_parquet($paths) WHERE refdate = $day AND is_liquid",
        {"paths": [str(path) for path in paths], "day": datetime.fromisoformat(SESSION).date()},
    ).fetchall()
    return int(rows[0][0])


async def get(client: httpx.AsyncClient, path: str) -> dict[str, Any]:
    response = await client.get(path)
    return response.json()


async def page_all(client: httpx.AsyncClient, tier: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        path = (
            f"/api/entry-sheets?date={SESSION}&tier={tier}"
            f"&max_rows=60&offset={offset}"
        )
        body = await get(client, path)
        page = body["data"]["rows"]
        rows.extend(page)
        following = body["meta"].get("next_offset")
        if following is None or not page:
            return rows
        if int(following) <= offset:
            raise AssertionError(f"next_offset não avançou: {following} em {offset}")
        offset = int(following)


async def tool(client: Client, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = await client.call_tool(name, arguments)
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if text:
            return json.loads(text)
    raise AssertionError("tool sem conteúdo JSON")


async def main() -> None:
    async with httpx.AsyncClient(base_url=HTTP_URL, timeout=180.0) as http, Client(MCP_URL) as mcp:
        tools = (await mcp.list_tools()).tools
        names = {item.name for item in tools}
        check("entry_sheet" in names, "tools/list traz entry_sheet", str(sorted(names)))
        desc = next((item.description or "" for item in tools if item.name == "entry_sheet"), "")
        check("Use quando" in desc and "Não use para" in desc, "descrição com use/não use")

        first = await get(http, f"/api/entry-sheets?date={SESSION}&max_rows=20")
        check(
            first.get("as_of_session") == SESSION,
            "sessão do lake",
            str(first.get("as_of_session")),
        )
        check(
            first.get("model_version") == 10,
            "model_version 10",
            str(first.get("model_version")),
        )
        check(
            len(first["data"]["rows"]) == 20 and first["meta"]["total"] > 0,
            "página e total",
            str(first["meta"]),
        )

        events_body = await get(
            http, f"/api/entry-sheets?date={SESSION}&tickers=PETRA456&max_rows=1"
        )
        events = events_body["data"]["rows"][0]["events_before_expiry"]
        check(
            {"copom", "fomc", "ipca"} <= {item["kind"] for item in events}
            and all(SESSION <= item["date"] <= "2027-01-15" for item in events),
            "eventos até o vencimento",
            str(events),
        )
        check(
            "events_unavailable" not in events_body["data"]["rows"][0]["flags"],
            "fonte de eventos disponível",
        )

        a_rows = await page_all(http, "A")
        expected = derive_liquid_count()
        check(
            len(a_rows) == expected == 93,
            "93 séries is_liquid no tier A",
            f"API={len(a_rows)} Parquet={expected}",
        )
        check(
            all(row["is_liquid"] and row["liquidity_tier"] == "A" for row in a_rows),
            "todas as linhas do tier A são is_liquid",
        )
        check(len({row["ticker"] for row in a_rows}) == len(a_rows), "séries distintas")

        for query, label, predicate in (
            ("side=P", "filtro side=P", lambda row: row["side"] == "P"),
            ("du_min=100", "filtro du_min", lambda row: row["du"] >= 100),
            ("tickers=PETRA456", "filtro tickers", lambda row: row["ticker"] == "PETRA456"),
            (
                "max_breakeven_sigma=0.1",
                "filtro max_breakeven_sigma",
                lambda row: row["breakeven_move_sigma"] is not None
                and row["breakeven_move_sigma"] <= 0.1,
            ),
            (
                "max_theta_pct=-5",
                "filtro max_theta_pct",
                lambda row: row["theta_pct_premium"] is not None
                and row["theta_pct_premium"] <= -5,
            ),
        ):
            body = await get(http, f"/api/entry-sheets?date={SESSION}&{query}&max_rows=60")
            check(
                bool(body["data"]["rows"]) and all(predicate(row) for row in body["data"]["rows"]),
                label,
                f"total={body['meta']['total']}",
            )
        triangle = await get(
            http,
            f"/api/entry-sheets?date={SESSION}&delta_min=0.25"
            "&delta_max=0.75&max_rows=60",
        )
        check(
            all(
                row["delta"] is not None and 0.25 <= abs(row["delta"]) <= 0.75
                for row in triangle["data"]["rows"]
            ),
            "filtro |delta|",
            f"total={triangle['meta']['total']}",
        )

        for query in (
            "side=X", "tier=D", "order=DESC", "sort=p_itm_rn", "du_min=-1", "delta_min=0"
        ):
            response = await http.get(f"/api/entry-sheets?date={SESSION}&{query}")
            body = response.json()
            check(
                response.status_code == 400
                and body.get("error", {}).get("code") == "bad_request",
                f"400 bad_request: {query}",
                str(body.get("error", {}).get("code")),
            )

        ordered = await get(
            http,
            f"/api/entry-sheets?date={SESSION}&sort=breakeven_move_sigma&order=desc&max_rows=60",
        )
        values = [
            row["breakeven_move_sigma"]
            for row in ordered["data"]["rows"]
            if row["breakeven_move_sigma"] is not None
        ]
        check(
            ordered["meta"].get("sort_note") == SORT_NOTE
            and values == sorted(values, reverse=True),
            "ordem por métrica com nota fixa e nulo no fim",
            f"n={len(values)}",
        )
        check("sort_note" not in first["meta"], "sort neutro sem nota")

        for rows in (20, 60):
            body = await get(http, f"/api/entry-sheets?date={SESSION}&max_rows={rows}")
            measured = size(body)
            returned = body["meta"]["returned"]
            check(
                measured < MAX_BYTES
                and 0 < returned <= rows
                and returned == len(body["data"]["rows"]),
                f"resposta < 60 KB pedindo {rows} linhas",
                f"{measured} bytes, {returned} linhas",
            )

        args = {"date": SESSION, "tickers": ["PETRA456", "PETRL14"], "max_rows": 2}
        mcp_body = await tool(mcp, "entry_sheet", args)
        http_body = await get(
            http, "/api/entry-sheets?date=2026-12-02&tickers=PETRA456,PETRL14&max_rows=2"
        )
        check(mcp_body == http_body, "HTTP e MCP com o mesmo QueryService")
        text = json.dumps(mcp_body, ensure_ascii=False)
        hits = sorted(set(BANNED.findall(text)))
        check(not hits, "sem vocabulário preditivo", str(hits))

    report = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "session": SESSION,
        "http": HTTP_URL,
        "mcp": MCP_URL,
        "checks": [
            {"pass": ok, "label": label, "detail": detail} for ok, label, detail in RESULTS
        ],
        "pass": all(item[0] for item in RESULTS),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"RESULT={'PASS' if report['pass'] else 'FAIL'} — {len(RESULTS)} critérios")


if __name__ == "__main__":
    asyncio.run(main())
