"""F18.13 — prova independente da ordenação do `screen` por métrica.

Roda no container `test`, contra a `app` no ar:

    podman compose run --rm test python scripts/f18_13_proof.py

**Não importa `b3o`**: usa stdlib (urllib/json/hashlib/asyncio) e o SDK MCP só
para checar a tool `screen`. A sessão vem de `/api/health` (`data.last_session`);
nenhuma data é cravada no código. Para cada sessão (a atual e uma anterior com
cobertura de IV diferente), busca todas as páginas do `screen` sem ordem, ordena
a lista de `underlying` em Python nas 7 chaves × 2 sentidos e compara com as
páginas concatenadas do `screen` com `sort`/`order`. Também confere
`meta.sort_note`, a coerência da paginação, os casos de borda (nulo, empate,
métrica toda nula), os erros 400 (HTTP e MCP, inclusive `order` não normalizado),
o valor efetivo de `summary.filter.order` e a não-regressão byte a byte contra o
retrato em `data/out/f18-13-*/before/`.

Evidência: `data/out/f18-13-2026-12-03/prova.json` e `prova.md`.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from mcp import Client

HTTP = os.environ.get("B3_HTTP_URL", "http://app:8083")
MCP = os.environ.get("B3_MCP_URL", "http://app:8083/mcp")
OUT = Path(os.environ.get("B3_OUT_DIR", "/data/out/f18-13-2026-12-03"))
BEFORE = OUT / "before"
NOTE = "ordem de apresentação; não é recomendação nem classe de sinal"
SORTS = (
    "ticker",
    "n_liquid_series",
    "iv_atm_30d",
    "iv_pct_252",
    "vrp_rv20_pts",
    "rr25_pct_252",
    "days_to_liquidate",
)
ORDERS = ("asc", "desc")
PAGE = 60
VALID_HINT_KEYS = list(SORTS)


def get(path: str, params: dict[str, Any] | None = None) -> tuple[int, bytes, dict[str, Any]]:
    """Uma chamada HTTP; devolve status, bytes crus e JSON (erro incluso)."""
    url = HTTP + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = exc.code
    try:
        body = json.loads(raw or b"{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        body = {}
    return status, raw, body


def fetch_all(params: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Todas as páginas do `screen`, conferindo `meta` em cada uma."""
    rows: list[dict[str, Any]] = []
    pages: list[dict[str, Any]] = []
    offset = 0
    ordered = bool(params.get("sort", "ticker") != "ticker" or params.get("order"))
    seen_offsets: set[int] = set()
    while True:
        status, _raw, body = get(
            "/api/screen", {**params, "max_rows": PAGE, "offset": offset}
        )
        if status != 200:
            raise AssertionError(f"screen {params} offset={offset}: HTTP {status}: {body}")
        meta = body.get("meta") or {}
        page_rows = (body.get("data") or {}).get("rows") or []
        returned = len(page_rows)
        expected_next = (
            offset + returned if offset + returned < int(meta.get("total", -1)) else None
        )
        assert meta.get("offset") == offset, f"meta.offset {meta.get('offset')} != {offset}"
        assert meta.get("next_offset") == expected_next, (
            f"meta.next_offset {meta.get('next_offset')} != {expected_next}"
        )
        assert meta.get("returned") == returned, "meta.returned diferente das linhas"
        if ordered:
            assert meta.get("sort_note") == NOTE, (
                f"meta.sort_note {meta.get('sort_note')!r} != {NOTE!r}"
            )
        else:
            assert "sort_note" not in meta, "sort_note apareceu sem ordem pedida"
        pages.append(meta)
        rows.extend(page_rows)
        if meta.get("next_offset") is None:
            break
        offset = int(meta["next_offset"])
        assert offset not in seen_offsets, "paginação repetiu offset"
        seen_offsets.add(offset)
    underlyings = [row.get("underlying") for row in rows]
    assert len(set(underlyings)) == len(rows), "paginação repetiu ou pulou papel"
    assert int(pages[0].get("total", -1)) == len(rows), "meta.total != linhas concatenadas"
    return rows, pages


def rounded(value: Any) -> float | None:
    if value is None:
        return None
    return round(float(value), 6)


def metric(row: dict[str, Any], sort: str) -> Any:
    """Valor da chave como a API serializa (6 casas); `None` = ausência."""
    if sort == "ticker":
        return row.get("underlying")
    if sort == "n_liquid_series":
        return row.get("n_liquid_series")
    if sort == "iv_atm_30d":
        return rounded(row.get("iv_atm_30d"))
    if sort == "iv_pct_252":
        return rounded(row.get("iv_pct_252"))
    if sort == "vrp_rv20_pts":
        iv, rv = row.get("iv_atm_30d"), row.get("rv20")
        return None if iv is None or rv is None else round(float(iv) - float(rv), 6)
    if sort == "rr25_pct_252":
        block = row.get("skew_pct") or {}
        return rounded(block.get("rr25_pct_252") if isinstance(block, dict) else None)
    if sort == "days_to_liquidate":
        return rounded(row.get("days_to_liquidate"))
    raise AssertionError(f"chave desconhecida: {sort}")


def expected_order(rows: list[dict[str, Any]], sort: str, order: str) -> list[Any]:
    """Ordem feita à mão: `null` no fim, empate por `underlying` asc."""
    pairs = [(metric(row, sort), row.get("underlying")) for row in rows]
    present = [(value, name) for value, name in pairs if value is not None]
    absent = sorted(name for value, name in pairs if value is None)
    if sort == "ticker":
        return [name for _value, name in sorted(pairs, reverse=(order == "desc"))]
    if order == "asc":
        present.sort(key=lambda pair: (pair[0], pair[1]))
    else:
        present.sort(key=lambda pair: (-pair[0], pair[1]))
    return [name for _value, name in present] + absent


def tie_groups_ok(
    baseline: list[dict[str, Any]], actual: list[dict[str, Any]], sort: str
) -> tuple[int, bool]:
    """Dentro de cada grupo de empate, `underlying` vem em ordem alfabética."""
    groups: dict[Any, list[str]] = {}
    for row in baseline:
        value = metric(row, sort)
        groups.setdefault(value, []).append(row["underlying"])
    tied = [names for names in groups.values() if len(names) > 1]
    position = {row["underlying"]: index for index, row in enumerate(actual)}
    ok = all(
        [name for name in names if name in position]
        == sorted(name for name in names if name in position)
        for names in tied
    )
    return len(tied), ok


def sha_bytes(raw: bytes) -> tuple[int, str]:
    import hashlib

    return len(raw), hashlib.sha256(raw).hexdigest()


def pick_previous_session(last: str, iv_count_today: int) -> tuple[str, dict[str, Any]]:
    """Escolhe uma sessão anterior do próprio lake com cobertura de IV diferente."""
    _status, _raw, health = get("/api/health")
    data = health.get("data") or {}
    candidates: list[str] = []
    for item in data.get("oi_available_dates") or []:
        if isinstance(item, str) and item < last:
            candidates.append(item)
    base = date.fromisoformat(last)
    for days in range(1, 61):
        candidates.append((base - timedelta(days=days)).isoformat())
    tried: list[dict[str, Any]] = []
    for candidate in dict.fromkeys(candidates):
        status, _raw, body = get(
            "/api/screen", {"date": candidate, "max_rows": 1, "offset": 0}
        )
        if status != 200:
            continue
        summary = (body.get("data") or {}).get("summary") or {}
        count = summary.get("iv_count")
        tried.append({"date": candidate, "iv_count": count})
        if count != iv_count_today:
            return candidate, {"iv_count": count, "tried": tried}
    raise AssertionError(f"nenhuma sessão anterior com cobertura diferente: {tried[:12]}")


def non_regression() -> list[dict[str, Any]]:
    """Corpo default (e o legado `sort=n_liquid_series`) antes × depois."""
    cases = [
        ("screen-offset-0.json", {"max_rows": 60, "offset": 0}),
        ("screen-offset-60.json", {"max_rows": 60, "offset": 60}),
        ("screen-offset-240.json", {"max_rows": 60, "offset": 240}),
        ("screen-default-raw.json", {}),
        (
            "screen-liquid-offset-0.json",
            {"max_rows": 60, "offset": 0, "sort": "n_liquid_series"},
        ),
        (
            "screen-liquid-offset-240.json",
            {"max_rows": 60, "offset": 240, "sort": "n_liquid_series"},
        ),
    ]
    results: list[dict[str, Any]] = []
    for name, params in cases:
        path = BEFORE / name
        if not path.is_file():
            results.append({"case": name, "ok": False, "reason": "before ausente"})
            continue
        before_bytes = path.read_bytes()
        status, after_bytes, _body = get("/api/screen", params)
        before_size, before_hash = sha_bytes(before_bytes)
        after_size, after_hash = sha_bytes(after_bytes)
        results.append(
            {
                "case": name,
                "params": params,
                "status": status,
                "before": {"bytes": before_size, "sha256": before_hash},
                "after": {"bytes": after_size, "sha256": after_hash},
                "ok": status == 200 and before_bytes == after_bytes,
            }
        )
    return results


def edge_cases(today: str) -> dict[str, Any]:
    """Nulo no fim, empate e métrica toda nula (sem erro, ordem estável)."""
    baseline, _pages = fetch_all({"date": today, "include": "skew_pct"})
    by_name = {row["underlying"]: row for row in baseline}

    dtl_nulls = sorted(
        row["underlying"] for row in baseline if metric(row, "days_to_liquidate") is None
    )
    ordered, _pages = fetch_all(
        {"date": today, "sort": "days_to_liquidate", "order": "desc"}
    )
    names = [row["underlying"] for row in ordered]
    dtl_ok = names[-len(dtl_nulls):] == dtl_nulls if dtl_nulls else True

    tied, tie_ok = tie_groups_ok(
        baseline,
        fetch_all({"date": today, "sort": "n_liquid_series", "order": "desc"})[0],
        "n_liquid_series",
    )

    no_options, _pages_no = fetch_all({"date": today, "has_options": "false"})
    all_null_iv = all(metric(row, "iv_atm_30d") is None for row in no_options)
    expected = sorted(row["underlying"] for row in no_options)
    checks: dict[str, Any] = {}
    for direction in ORDERS:
        rows, _ = fetch_all(
            {
                "date": today,
                "has_options": "false",
                "sort": "iv_atm_30d",
                "order": direction,
            }
        )
        checks[direction] = [row["underlying"] for row in rows] == expected
    return {
        "days_to_liquidate_null_rows": len(dtl_nulls),
        "days_to_liquidate_null_last_ok": dtl_ok,
        "n_liquid_series_tie_groups": tied,
        "n_liquid_series_tie_order_ok": tie_ok,
        "has_options_false_rows": len(no_options),
        "has_options_false_all_iv_null": all_null_iv,
        "all_null_metric_alphabetical": checks,
        "all_null_metric_ok": all_null_iv and bool(all(checks.values())),
        "baseline_by_name_present": len(by_name),
    }


def invalid_cases(today: str) -> dict[str, Any]:
    """HTTP 400 com a lista de válidos — inclui as variações não normalizadas."""
    cases = {
        "sort_foo": {"date": today, "sort": "foo"},
        "sort_p_itm_rn": {"date": today, "sort": "p_itm_rn"},
        "order_foo": {"date": today, "sort": "iv_atm_30d", "order": "foo"},
        "order_ASC": {"date": today, "sort": "iv_atm_30d", "order": "ASC"},
        "order_spaces": {"date": today, "sort": "iv_atm_30d", "order": " desc "},
        "order_Desc": {"date": today, "sort": "iv_atm_30d", "order": "Desc"},
    }
    results: dict[str, Any] = {}
    for label, params in cases.items():
        status, _raw, body = get("/api/screen", params)
        error = body.get("error") or {}
        hint = str(error.get("hint") or "")
        if label.startswith("order_"):
            missing = [] if "asc" in hint and "desc" in hint else ["asc/desc"]
        else:
            missing = [key for key in VALID_HINT_KEYS if key not in hint]
        results[label] = {
            "order_sent": params.get("order"),
            "status": status,
            "code": error.get("code"),
            "missing_from_hint": missing,
            "ok": status == 400 and error.get("code") == "bad_request" and not missing,
        }
    return results


def order_effective(today: str) -> dict[str, Any]:
    """`summary.filter.order` publica o efetivo, não uma variação bruta."""
    results: dict[str, Any] = {}
    for direction in ORDERS:
        status, _raw, body = get(
            "/api/screen",
            {"date": today, "sort": "iv_atm_30d", "order": direction, "max_rows": 60},
        )
        block = ((body.get("data") or {}).get("summary") or {}).get("filter") or {}
        published = block.get("order")
        results[direction] = {
            "published": published,
            "ok": status == 200 and published == direction,
        }
    return results


async def _mcp_invalid_orders(today: str) -> dict[str, Any]:
    """A tool MCP `screen` recusa as mesmas variações, com o mesmo envelope."""
    results: dict[str, Any] = {}
    async with Client(MCP) as client:
        variations = (
            ("order_ASC", "ASC"),
            ("order_spaces", " desc "),
            ("order_Desc", "Desc"),
        )
        for label, order in variations:
            result = await client.call_tool(
                "screen", {"date": today, "sort": "iv_atm_30d", "order": order}
            )
            body = result.structured_content if isinstance(result.structured_content, dict) else {}
            error = body.get("error") or {}
            hint = str(error.get("hint") or "")
            results[label] = {
                "order_sent": order,
                "code": error.get("code"),
                "ok": error.get("code") == "bad_request" and "asc" in hint and "desc" in hint,
            }
    return results


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    _status, _raw, health = get("/api/health")
    data = health.get("data") or {}
    today = str(data.get("last_session") or "")
    assert today, "health sem last_session"
    baseline_today, _pages = fetch_all({"date": today, "include": "skew_pct"})
    # `iv_count` está no summary da 1ª página; a leitura abaixo é explícita para
    # não depender do objeto descartado acima.
    _s, _r, first = get("/api/screen", {"date": today, "max_rows": 1, "offset": 0})
    iv_count_today = (first.get("data") or {}).get("summary", {}).get("iv_count")
    previous, previous_info = pick_previous_session(today, iv_count_today)
    baseline_previous, _pages = fetch_all({"date": previous, "include": "skew_pct"})

    comparisons: list[dict[str, Any]] = []
    for session, baseline in ((today, baseline_today), (previous, baseline_previous)):
        for sort in SORTS:
            for order in ORDERS:
                wanted = expected_order(baseline, sort, order)
                params = {
                    "date": session,
                    "sort": sort,
                    "order": order,
                    "include": "skew_pct",
                }
                actual_rows, pages = fetch_all(params)
                actual = [row["underlying"] for row in actual_rows]
                n_rows = len(wanted)
                n_null = sum(1 for row in baseline if metric(row, sort) is None)
                comparisons.append(
                    {
                        "session": session,
                        "sort": sort,
                        "order": order,
                        "n": n_rows,
                        "n_null": n_null,
                        "ok": actual == wanted,
                        "first_diff": (
                            next(
                                (
                                    index
                                    for index, (left, right) in enumerate(
                                        zip(actual, wanted, strict=False)
                                    )
                                    if left != right
                                ),
                                None,
                            )
                            if actual != wanted
                            else None
                        ),
                        "pages": len(pages),
                    }
                )
                print(
                    f"[{'PASS' if comparisons[-1]['ok'] else 'FAIL'}] "
                    f"{session} sort={sort} order={order} n={n_rows} null={n_null}"
                )

    edge = edge_cases(today)
    invalid = invalid_cases(today)
    effective = order_effective(today)
    mcp_invalid = asyncio.run(_mcp_invalid_orders(today))
    regression = non_regression()
    passed = sum(1 for item in comparisons if item["ok"])
    result = {
        "source": "script independente (stdlib, sem import b3o)",
        "http": HTTP,
        "criterion": (
            "ordem por métrica igual a ordenar a resposta sem ordem à mão; "
            "nota de apresentação presente"
        ),
        "sort_note": NOTE,
        "sessions": {
            "today": today,
            "previous": previous,
            "iv_count": {"today": iv_count_today, "previous": previous_info["iv_count"]},
            "previous_probe": previous_info["tried"][:12],
            "rows": {"today": len(baseline_today), "previous": len(baseline_previous)},
        },
        "comparisons": comparisons,
        "totals": {
            "comparisons": len(comparisons),
            "passed": passed,
            "failed": len(comparisons) - passed,
            "rows_compared": sum(item["n"] for item in comparisons),
        },
        "edge": edge,
        "invalid": invalid,
        "order_effective": effective,
        "mcp_invalid": mcp_invalid,
        "non_regression": regression,
        "elapsed_s": round(time.perf_counter() - started, 1),
    }
    result["all_ok"] = bool(
        passed == len(comparisons)
        and all(item["ok"] for item in invalid.values())
        and all(item["ok"] for item in effective.values())
        and all(item["ok"] for item in mcp_invalid.values())
        and all(item["ok"] for item in regression)
        and edge["days_to_liquidate_null_last_ok"]
        and edge["n_liquid_series_tie_order_ok"]
        and edge["all_null_metric_ok"]
    )
    (OUT / "prova.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    lines = [
        "# F18.13 — prova independente da ordem do `screen`",
        "",
        f"- Critério: {result['criterion']}.",
        f"- Sessões: **{today}** (iv_count {iv_count_today}, {len(baseline_today)} linhas) e "
        f"**{previous}** (iv_count {previous_info['iv_count']}, {len(baseline_previous)} linhas); "
        "a anterior foi escolhida pelo próprio script, sem data cravada.",
        f"- Comparações: **{passed}/{len(comparisons)}** OK "
        f"({sum(item['n'] for item in comparisons)} linhas comparadas, "
        f"7 chaves × 2 sentidos × 2 sessões).",
        f"- `meta.sort_note` exata em todas as páginas ordenadas: `{NOTE}`.",
        f"- `days_to_liquidate` nulo: **{edge['days_to_liquidate_null_rows']}** linhas, "
        f"todas no fim em `desc`: {edge['days_to_liquidate_null_last_ok']}.",
        f"- Empate em `n_liquid_series`: **{edge['n_liquid_series_tie_groups']}** grupos, "
        f"desempate por `underlying`: {edge['n_liquid_series_tie_order_ok']}.",
        f"- Métrica toda nula (`has_options=false`, {edge['has_options_false_rows']} linhas): "
        f"ordem alfabética estável em asc e desc: {edge['all_null_metric_ok']}.",
        "- Inválidos (HTTP): "
        + ", ".join(
            f"{key} {value['status']}/{value['code']}={value['ok']}"
            for key, value in invalid.items()
        )
        + ".",
        "- Inválidos (MCP, mesmas variações de `order`): "
        + ", ".join(f"{key}={value['ok']}" for key, value in mcp_invalid.items())
        + ".",
        "- `summary.filter.order` publica o efetivo: "
        + ", ".join(
            f"{key} → {value['published']}={value['ok']}"
            for key, value in effective.items()
        )
        + ".",
        "- Não-regressão (bytes + sha256 iguais antes/depois): "
        + f"{sum(1 for item in regression if item['ok'])}/{len(regression)}. "
        + "; ".join(
            f"{item['case']} {item['after']['bytes']} B "
            f"{item['after']['sha256'][:12]}…"
            for item in regression
            if item["ok"]
        ),
        f"- Resultado: **{'PASS' if result['all_ok'] else 'FAIL'}** "
        f"({result['elapsed_s']} s).",
        "",
    ]
    (OUT / "prova.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0 if result["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
