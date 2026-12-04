"""Construtores de payload da API/MCP (F3) — a **única** ponte entre HTTP e MCP.

Cada função recebe a `QueryService` do processo e devolve o dicionário do
envelope (`serialize.envelope`). HTTP e MCP chamam as mesmas funções — é isso
que garante o mesmo número nas duas bordas (critério do contrato §7).

Nada aqui calcula métrica: o `screen` reusa a agregação pura do F2
(`derive.screen.aggregate`) e as leituras do F3 vêm da `QueryService`. Nenhum
campo preditivo é exposto (`signal_class` não é lido).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any

from b3o.api.glossary import GlossaryEntry, glossary_path, parse_glossary
from b3o.api.serialize import (
    DEFAULT_MAX_ROWS,
    MAX_ROWS,
    SECTIONS,
    clamp_max_rows,
    clamp_page_size,
    envelope,
    jsonable,
    parse_date,
    parse_offset,
    parse_screen_fields,
    parse_screen_include,
    parse_sections,
    request_error,
)
from b3o.derive.screen import aggregate
from b3o.ingest.errors import SourceError, SourceFailure
from b3o.prediction import METRIC_SPECS
from b3o.query.service import (
    ALL_CONTEXT_SECTIONS,
    ENTRY_SHEET_SORT_NOTE,
    SCREEN_METRIC_SORTS,
    SCREEN_SORT_NOTE,
    PredictionRecord,
    QueryService,
    screen_effective_order,
)


def health_payload(service: QueryService) -> dict[str, Any]:
    """`GET /api/health` / tool `health`: o `Health` do F0.12 + envelope."""
    data = service.health().to_dict()
    return envelope(
        data,
        as_of_session=data.get("last_session"),
        model_version=data.get("model_version"),
    )


def screen_payload(
    service: QueryService,
    date: Any = None,
    max_rows: int | None = None,
    offset: int = 0,
    include_stock: bool = False,
    has_options: bool | None = None,
    min_liquid_series: int = 0,
    sort: str = "ticker",
    order: str | None = None,
    fields: str | None = None,
    include: str | None = None,
) -> dict[str, Any]:
    """Painel descritivo da sessão: resumo + uma página de linhas (alfabéticas).

    F17.1: `has_options`/`min_liquid_series`/`sort` filtram e ordenam o universo
    **antes** da paginação (`meta.total` = total filtrado; `summary` continua
    do universo inteiro e ganha `summary.filter` só quando algum foi usado).
    `fields` recorta colunas (`underlying`, `status`, `exclusion`, `flags`
    sempre vêm). `include` acrescenta blocos às linhas da página: `fronts`,
    `vol_clean`, `skew_pct` (F17.3–F17.5) e `changes` (F17.8), todos em lote.

    `offset` pagina o universo inteiro (289 em 19/11) sem furar o teto de 60 do
    transporte: cada chamada devolve no máximo `limit` linhas e declara
    `meta.offset`/`meta.next_offset` (`null` na última página).

    `include_stock=True` acrescenta a cada linha da **página** o bloco `stock`
    (recorte de `metrics_stock`: `ret_20d_pct`/`rsi14`/`dist_high_252_pct` +
    `stock_version`/`flags`), uma leitura por chamada. `False` (default) não
    acrescenta a chave — o payload é exatamente o de antes.

    F18.13: `sort` também aceita `iv_atm_30d`, `iv_pct_252`, `vrp_rv20_pts`,
    `rr25_pct_252` e `days_to_liquidate`, com `order=asc|desc`; `null` vai para
    o fim e empate desempata por `underlying`. Quando ordenação foi pedida,
    `meta.sort_note` traz o texto fixo de apresentação (contrato f18 §6.1).
    Sem `sort`/`order`, o payload continua byte a byte o de antes.
    """
    limit = clamp_page_size(max_rows)
    start = max(0, int(offset))
    wanted_fields = parse_screen_fields(fields)
    wanted_include = parse_screen_include(include)
    if isinstance(min_liquid_series, bool) or not isinstance(min_liquid_series, int):
        raise request_error(
            f"min_liquid_series inválido ({min_liquid_series!r})", "use um inteiro >= 0"
        )
    filtered = has_options is not None or min_liquid_series != 0 or sort != "ticker"
    # Validação estrita (contrato f18 §6.1): o valor efetivo é o que a função
    # devolve, e é ele que vai para `summary.filter.order` — nunca o bruto.
    effective_order = screen_effective_order(order)
    # Só a ordem nova ganha nota: `sort=n_liquid_series` sem `order` continua
    # byte a byte a resposta da F17.1 (usada pelo brief e pela tela de Hoje).
    sort_requested = sort in SCREEN_METRIC_SORTS or effective_order is not None
    bundle = service.screen_bundle(_as_date(date))
    selected = (
        service.screen_select(
            bundle.rows,
            has_options=has_options,
            min_liquid_series=min_liquid_series,
            sort=sort,
            order=effective_order,
            bundle=bundle,
        )
        if filtered or sort_requested
        else bundle.rows
    )
    summary = aggregate(
        bundle.rows,
        session=bundle.session,
        model_version=bundle.model_version,
        outside_universe=bundle.outside_universe,
        earnings_coverage_start=bundle.earnings_coverage_start,
        coverage=bundle.coverage,
    )
    page = selected[start:start + limit]
    rows = [jsonable(row) for row in page]
    if wanted_fields is not None:
        rows = [{key: row[key] for key in row if key in wanted_fields} for row in rows]
    readings_meta: dict[str, object] = {}
    if wanted_include:
        readings = service.screen_readings(bundle, page, wanted_include, readings_meta)
        for row, source in zip(rows, page, strict=True):
            row.update(jsonable(readings[source.underlying]))
    if include_stock:
        blocks = service.stock_blocks(bundle.session, [row.underlying for row in page])
        for row, source in zip(rows, page, strict=True):
            row["stock"] = jsonable(blocks[source.underlying])
    data = {
        "session": bundle.session.isoformat(),
        "summary": {
            "total": summary.total,
            "ok": summary.ok,
            "excluded": summary.excluded,
            "by_reason": dict(summary.by_reason),
            "iv_median": summary.iv_median,
            "iv_count": summary.iv_count,
            "vrp_median": summary.vrp_median,
            "vrp_count": summary.vrp_count,
            "rate_sources": list(summary.rate_sources),
            "outside_universe": list(summary.outside_universe),
            "earnings_coverage_start": (
                summary.earnings_coverage_start.isoformat()
                if summary.earnings_coverage_start
                else None
            ),
            "rv_shock_count": summary.rv_shock_count,
            "rv_shock_dates": [
                {"date": day.isoformat(), "count": count}
                for day, count in summary.rv_shock_dates
            ],
            "coverage": summary.coverage,
        },
        "rows": rows,
    }
    if "oi_unmapped" in readings_meta:
        data["summary"]["oi_unmapped"] = readings_meta["oi_unmapped"]
    if filtered or effective_order is not None:
        filter_block: dict[str, Any] = {
            "has_options": has_options,
            "min_liquid_series": min_liquid_series,
            "sort": sort,
            "matched": len(selected),
        }
        if effective_order is not None:
            filter_block["order"] = effective_order
        data["summary"]["filter"] = filter_block
    payload = envelope(
        data,
        as_of_session=bundle.session,
        model_version=bundle.model_version,
        list_key="rows",
        total=len(selected),
    )
    meta = payload.get("meta")
    if meta is not None:
        meta["offset"] = start
        next_offset = start + int(meta.get("returned", 0))
        meta["next_offset"] = next_offset if next_offset < len(selected) else None
        if sort_requested:
            meta["sort_note"] = SCREEN_SORT_NOTE
    return payload


def _summary_with_reading(detail: Any) -> Any:
    """`summary` + os blocos F17 (`fronts`, `vol_clean`, `skew_pct`) — chaves aditivas."""
    summary = jsonable(detail.summary)
    if summary is not None and detail.reading:
        summary.update(jsonable(detail.reading))
    return summary


def underlying_payload(
    service: QueryService,
    ticker: str,
    date: Any = None,
    sections: Any = None,
    expiry: Any = None,
    days: int = 60,
) -> dict[str, Any]:
    """Leitura de um papel (`underlying`), com as seções pedidas capadas em 60.

    `data["stock"]` é o bloco de `metrics_stock` quando a seção `stock` foi
    pedida (`None` caso contrário); `counts`/`primary` continuam sendo só das
    listas (`term`/`smile`/`history`).
    """
    wanted = parse_sections(sections) if isinstance(sections, str | None) else sections
    wanted = tuple(wanted or SECTIONS)
    detail = service.underlying(
        ticker,
        date=_as_date(date),
        sections=wanted,
        expiry=_as_date(expiry, "expiry"),
        days=days,
    )
    term = [jsonable(row) for row in detail.term[:MAX_ROWS]]
    smile = [jsonable(row) for row in detail.smile[:MAX_ROWS]]
    history = [jsonable(row) for row in detail.history[:MAX_ROWS]]
    data = {
        "ticker": detail.ticker,
        "in_universe": detail.in_universe,
        "summary": _summary_with_reading(detail),
        "term": term,
        "smile": smile,
        "smile_maturity": (
            detail.smile_maturity.isoformat() if detail.smile_maturity else None
        ),
        "history": history,
        "stock": jsonable(detail.stock),
        "iv_atm_30cd": detail.iv_atm_30cd,
        "iv_atm_30cd_flags": list(detail.iv_atm_30cd_flags),
        "notes": list(detail.notes),
        "counts": {
            "term": len(detail.term),
            "smile": len(detail.smile),
            "history": len(detail.history),
        },
    }
    primary = (
        "smile" if "smile" in wanted else "history" if "history" in wanted else "term"
    )
    counts = {
        key: value for key, value in data["counts"].items() if key != primary
    }
    return envelope(
        data,
        as_of_session=detail.as_of_session,
        model_version=detail.model_version,
        list_key=primary,
        total=data["counts"][primary],
        counts=counts,
    )


def context_payload(
    service: QueryService,
    ticker: str,
    date: Any = None,
    sections: Any = None,
    horizon_days: int = 45,
) -> dict[str, Any]:
    """Contexto descritivo do papel (`context`), com `events_ahead` como lista.

    HTTP e MCP chamam esta mesma função. `stock_version` vai **dentro de `data`**
    (contrato §1.6); `events_ahead` é a `list_key` do truncamento.
    """
    if isinstance(sections, str):
        wanted = tuple(part.strip() for part in sections.split(",") if part.strip())
    elif sections is None:
        wanted = ALL_CONTEXT_SECTIONS
    else:
        wanted = tuple(sections)
    detail = service.context(
        ticker,
        date=_as_date(date),
        sections=wanted,
        horizon_days=horizon_days,
    )
    data: dict[str, Any] = {
        "ticker": detail.ticker,
        "stock_version": detail.stock_version,
        "in_universe": detail.in_universe,
        "flags": list(detail.flags),
        "notes": list(detail.notes),
    }
    total = 0
    for name, value in detail.sections.items():
        if name == "events_ahead" and isinstance(value, dict):
            rows = value.get("events") or []
            data["events_ahead"] = rows
            data["events_horizon_days"] = value.get("horizon_days")
            # total PRÉ-corte: é ele que faz `meta.truncated` dizer a verdade (o
            # serviço corta em 60 e devolve `total`; sem isso o meta era sempre
            # `false`, contrato §6).
            total = int(value.get("total") or len(rows))
        else:
            data[name] = value
    # `sections=price` (parâmetro do contrato §6) não pede `events_ahead`, mas o
    # `envelope(..., list_key="events_ahead")` exige a chave: sem ela, `KeyError`
    # → 500. A lista vazia com `total=0` é a resposta honesta de "não pedida".
    data.setdefault("events_ahead", [])
    if not isinstance(data["events_ahead"], list):
        data["events_ahead"] = []
    # O horizonte faz parte do contrato §6 e é o **pedido** (não depende da seção):
    # `sections=price` responde com `events_ahead: []` e o horizonte usado, senão o
    # consumidor não sabe qual horizonte a chamada pediu (re-revisão, R3).
    data.setdefault("events_horizon_days", detail.horizon_days)
    return envelope(
        data,
        as_of_session=detail.as_of_session,
        model_version=detail.model_version,
        list_key="events_ahead",
        total=total,
    )


def brief_payload(
    service: QueryService,
    date: Any = None,
    horizon_sessions: int = 10,
) -> dict[str, Any]:
    """`GET /api/brief` / tool `brief`: resumo do dia, seções em ordem fixa (F17.9)."""
    detail = service.brief(_as_date(date), horizon_sessions=horizon_sessions)
    return envelope(
        {"horizon_sessions": horizon_sessions, **detail.sections},
        as_of_session=detail.session,
        model_version=detail.model_version,
    )


def chain_payload(
    service: QueryService,
    ticker: str,
    date: Any = None,
    expiry: Any = None,
    delta_range: tuple[float, float] | None = (0.25, 0.75),
    liquidity: str = "strict",
    max_rows: int | None = DEFAULT_MAX_ROWS,
    offset: int = 0,
    include_without_delta: bool = False,
    sort: str = "strike",
) -> dict[str, Any]:
    """Cadeia paginada do papel; `meta.next_offset` é `null` na última página."""
    limit = clamp_page_size(max_rows)
    start = parse_offset(offset)
    detail = service.chain(
        ticker,
        expiry=_as_date(expiry, "expiry"),
        date=_as_date(date),
        delta_range=delta_range,
        liquidity=liquidity,
        max_rows=limit,
        offset=start,
        include_without_delta=include_without_delta,
        sort=sort,
    )
    data = {
        "ticker": detail.ticker,
        "rows": [jsonable(row) for row in detail.rows],
        "notes": list(detail.notes),
    }
    payload = envelope(
        data,
        as_of_session=detail.as_of_session,
        model_version=detail.model_version,
        list_key="rows",
        total=detail.total,
    )
    meta = payload.get("meta")
    if meta is not None:
        meta["offset"] = start
        next_offset = start + int(meta.get("returned", 0))
        meta["next_offset"] = next_offset if next_offset < detail.total else None
    return payload


def liquid_payload(
    service: QueryService,
    date: Any = None,
    limit: int | None = DEFAULT_MAX_ROWS,
) -> dict[str, Any]:
    """`GET /api/liquid`: séries líquidas por volume financeiro, sem métrica nova."""
    detail = service.liquid_series(_as_date(date), limit=clamp_max_rows(limit))
    data = {
        "session": detail.as_of_session.isoformat(),
        "rows": [jsonable(row) for row in detail.rows],
        "notes": list(detail.notes),
    }
    return envelope(
        data,
        as_of_session=detail.as_of_session,
        model_version=detail.model_version,
        list_key="rows",
        total=detail.total,
    )


ENTRY_SHEET_MAX_BYTES = 60_000
"""Teto da ficha de entrada por página (contrato f19 §3.1), antes do global de 200 KB."""


def _entry_sheet_size(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def entry_sheet_payload(
    service: QueryService,
    date: Any = None,
    tickers: Any = None,
    side: str | None = None,
    direction: str = "bought",
    du_min: int | None = None,
    du_max: int | None = None,
    delta_min: float | None = None,
    delta_max: float | None = None,
    max_breakeven_sigma: float | None = None,
    max_theta_pct: float | None = None,
    tier: str = "B",
    sort: str = "ticker",
    order: str | None = None,
    max_rows: int | None = DEFAULT_MAX_ROWS,
    offset: int = 0,
) -> dict[str, Any]:
    """`GET /api/entry-sheets` / tool `entry_sheet`: a mesma `QueryService`.

    A paginação acontece na consulta (filtros e ordem antes dela); só depois o
    envelope é reduzido até caber em **60 KB**, com `meta.returned`/`truncated`
    e `next_offset` honestos. Nenhum número é calculado aqui.
    """
    limit = clamp_page_size(max_rows)
    start = parse_offset(offset)
    detail = service.entry_sheets(
        date=_as_date(date),
        tickers=tickers,
        side=side,
        direction=direction,
        du_min=du_min,
        du_max=du_max,
        delta_min=delta_min,
        delta_max=delta_max,
        max_breakeven_sigma=max_breakeven_sigma,
        max_theta_pct=max_theta_pct,
        tier=tier,
        sort=sort,
        order=order,
        max_rows=limit,
        offset=start,
    )
    data = {
        "session": detail.as_of_session.isoformat(),
        "rows": [jsonable(row) for row in detail.rows],
        "notes": list(detail.notes),
    }
    payload = envelope(
        data,
        as_of_session=detail.as_of_session,
        model_version=detail.model_version,
        list_key="rows",
        total=detail.total,
    )
    meta = payload.get("meta")
    if meta is not None:
        meta["offset"] = start
        if detail.sort_requested:
            meta["sort_note"] = ENTRY_SHEET_SORT_NOTE

    def set_page(returned: int) -> None:
        if meta is None:
            return
        meta["returned"] = returned
        meta["truncated"] = returned < detail.total
        following = start + returned
        meta["next_offset"] = following if following < detail.total else None

    # `envelope` devolve uma cópia JSON-ready (`jsonable`): a lista que precisa
    # ser cortada é `payload["data"]["rows"]`, não a `data` local usada para
    # construir o envelope. Cortar a cópia errada deixa `returned`/`next_offset`
    # mentirosos e pode travar um consumidor que pagina até `next_offset`.
    rows = payload["data"]["rows"]
    set_page(len(rows))
    if _entry_sheet_size(payload) > ENTRY_SHEET_MAX_BYTES:
        original = list(rows)
        low, high = (1 if original else 0), len(original)
        while low < high:
            middle = (low + high + 1) // 2
            payload["data"]["rows"] = original[:middle]
            set_page(middle)
            if _entry_sheet_size(payload) <= ENTRY_SHEET_MAX_BYTES:
                low = middle
            else:
                high = middle - 1
        payload["data"]["rows"] = original[:low]
        set_page(low)
        if meta is not None:
            meta["note"] = (
                "página reduzida para caber em 60 KB; siga meta.next_offset "
                "(offset maior) para ver as demais linhas"
            )
            if low == 0:
                meta["next_offset"] = None
                meta["note"] = "resposta base acima de 60 KB mesmo sem linhas"
    return payload


def _filter_view_payload(view: Any) -> dict[str, Any]:
    """`FilterView` → dict JSON (a definição volta como foi gravada)."""
    return {
        "id": view.id,
        "name": view.name,
        "version": view.version,
        "definition": jsonable(view.definition),
        "level": view.level,
        "created_at": view.created_at.isoformat(),
        "archived_at": None if view.archived_at is None else view.archived_at.isoformat(),
        "active": view.active,
    }


def filters_payload(
    service: QueryService,
    name: Any = None,
    history: bool = False,
    max_rows: int | None = DEFAULT_MAX_ROWS,
    offset: int = 0,
) -> dict[str, Any]:
    """`GET /api/filters` / tool `filters`: versões salvas, ativas por padrão.

    `history=true` devolve todas as versões; `history=false` só a última de cada
    nome (`active=true`) — `archived_at` fica sempre `null` (ADR-107).
    """
    limit = clamp_page_size(max_rows)
    start = parse_offset(offset)
    views, total = service.saved_filters(
        name=None if name is None or not str(name).strip() else str(name),
        history=bool(history),
        max_rows=limit,
        offset=start,
    )
    payload = envelope(
        {"filters": [_filter_view_payload(view) for view in views]},
        as_of_session=service._session(None),
        model_version=service._model_version_for(),
        list_key="filters",
        total=total,
    )
    meta = payload["meta"]
    next_offset = start + int(meta["returned"])
    meta["offset"] = start
    meta["next_offset"] = next_offset if next_offset < total else None
    return payload


def filter_save_payload(
    service: QueryService,
    body: Any,
    *,
    via_mcp: bool = False,
) -> dict[str, Any]:
    """`POST /api/filters` / tool `filter_save`: grava versão nova (append-only).

    As duas bordas chamam o **mesmo** `QueryService.save_filter`; a validação da
    definição mora só em `derive.filters.parse_definition`. Pelo MCP não há
    `X-App-Token`: com `APP_TOKEN` configurado a tool recusa com `unauthorized`
    e manda usar o POST (ADR-045: token vazio mantém a escrita aberta).
    """
    if via_mcp:
        from b3o.api.auth import write_token_required

        if write_token_required():
            raise SourceFailure(
                SourceError(
                    code="unauthorized",
                    message="filter_save pelo MCP exige o token de escrita do servidor",
                    hint="com APP_TOKEN configurado, use POST /api/filters com X-App-Token",
                )
            )
    view = service.save_filter(body)
    return envelope(
        {"filter": _filter_view_payload(view)},
        as_of_session=service._session(None),
        model_version=service._model_version_for(),
    )


def filter_matches_payload(
    service: QueryService,
    filter_id: str,
    date: Any = None,
    direction: str = "bought",
    max_rows: int | None = DEFAULT_MAX_ROWS,
    offset: int = 0,
) -> dict[str, Any]:
    """`GET /api/filters/{id}/matches` / tool `filters(filter_id=...)`.

    Ordem neutra (`underlying`, `ticker`, `maturity`), `meta.total` antes da
    página e `next_offset` honesto; nenhum número é calculado aqui.
    """
    limit = clamp_page_size(max_rows)
    start = parse_offset(offset)
    detail = service.filter_matches(
        filter_id,
        _as_date(date),
        direction=direction,
        max_rows=limit,
        offset=start,
    )
    data = {
        "filter": _filter_view_payload(detail.filter),
        "level": detail.level,
        "rows": detail.rows,
        "counts": dict(detail.counts),
        "notes": list(detail.notes),
        "flags": list(detail.flags),
    }
    payload = envelope(
        data,
        as_of_session=detail.as_of_session,
        model_version=detail.model_version,
        list_key="rows",
        total=detail.total,
    )
    meta = payload["meta"]
    next_offset = start + int(meta["returned"])
    meta["offset"] = start
    meta["next_offset"] = next_offset if next_offset < detail.total else None
    return payload


def filter_history_payload(
    service: QueryService,
    filter_id: str,
    prereg_sha256: str | None = None,
) -> dict[str, Any]:
    """`GET /api/filters/{id}/history` / tool `filter_history` (F19.9).

    Lê o JSON **já gravado** por `b3o filter-history` e o serve no envelope
    canônico; `as_of_session`/`model_version` vêm do arquivo, não do lake atual
    (a resposta não muda quando o lake avança). Não roda o comando, não lê o
    lake e não recalcula nada. `meta.path`/`meta.sha256` confirmam o arquivo e
    `meta.prereg_sha256` repete o pré-registro que o produziu.
    """
    data, path, sha = service.stored_filter_history(filter_id, prereg_sha256)
    payload = envelope(
        data,
        as_of_session=data.get("as_of_session"),  # type: ignore[arg-type]
        model_version=data.get("model_version"),  # type: ignore[arg-type]
    )
    prereg = data.get("prereg")
    payload["meta"] = {
        "path": str(path),
        "sha256": sha,
        "prereg_sha256": (
            None if not isinstance(prereg, Mapping) else prereg.get("sha256")
        ),
        "schema_version": data.get("schema_version"),
        "kind": data.get("kind"),
    }
    return payload


def positions_payload(
    service: QueryService,
    date: Any = None,
    max_rows: int | None = DEFAULT_MAX_ROWS,
    offset: int = 0,
) -> dict[str, Any]:
    """`GET /api/positions` / tool `positions`: abertas + agregados paginados."""
    start = max(0, int(offset))
    portfolio = service.positions(
        _as_date(date),
        max_rows=clamp_page_size(max_rows),
        offset=start,
    )
    data = {
        "session": portfolio.session.isoformat(),
        "positions": [jsonable(row) for row in portfolio.positions],
        "totals": jsonable(portfolio.totals),
    }
    payload = envelope(
        data,
        as_of_session=portfolio.session,
        model_version=portfolio.model_version,
        list_key="positions",
        total=portfolio.total,
    )
    meta = payload.get("meta")
    if meta is not None:
        meta["offset"] = start
        next_offset = start + int(meta.get("returned", 0))
        meta["next_offset"] = next_offset if next_offset < portfolio.total else None
    return payload


def _position_detail_payload(detail: Any) -> dict[str, Any]:
    """Serializa `PositionDetail`; payoff parcial nunca é apresentado como completo."""
    data = jsonable(detail)
    if detail.prediction is not None:
        data["prediction"] = _prediction_payload(detail.prediction)
    payload = envelope(
        data,
        as_of_session=detail.session,
        model_version=detail.model_version,
        list_key="payoff",
        total=len(detail.payoff),
        counts={"legs": len(detail.legs), "marks": len(detail.marks)},
    )
    meta = payload.get("meta")
    if meta is not None and (meta.get("truncated") or meta.get("note")):
        original_total = int(meta.get("total", len(detail.payoff)))
        payload["data"]["payoff"] = []
        payload["data"]["breakeven_brl"] = []
        flags = sorted(set(payload["data"].get("flags") or []) | {"payoff_truncated"})
        payload["data"]["flags"] = flags
        meta["returned"] = 0
        meta["truncated"] = True
        meta["note"] = (
            f"payoff com {original_total} pontos não coube no transporte; "
            "o gráfico foi omitido para não mostrar uma curva parcial"
        )
    return payload


def position_payload(
    service: QueryService,
    position_id: str,
    date: Any = None,
) -> dict[str, Any]:
    """`GET /api/positions/{id}`: marcação, gregas, tese e payoff."""
    return _position_detail_payload(
        service.position(position_id, date=_as_date(date))
    )


def position_open_payload(service: QueryService, body: Any) -> dict[str, Any]:
    """`POST /api/positions`: grava abertura e devolve o detalhe."""
    return _position_detail_payload(service.open_position(body))


def position_close_payload(
    service: QueryService,
    position_id: str,
    body: Any,
) -> dict[str, Any]:
    """`POST /api/positions/{id}/close`: grava fechamento e devolve o detalhe."""
    return _position_detail_payload(service.close_position(position_id, body))


def _prediction_payload(prediction: PredictionRecord) -> dict[str, Any]:
    evaluation = prediction.evaluation
    spec = METRIC_SPECS.get(prediction.metric)
    return {
        "id": prediction.id,
        "metric": prediction.metric,
        "operator": prediction.operator,
        "value": prediction.value,
        "unit": spec.unit if spec is not None else "unknown",
        "horizon_sessions": prediction.horizon_sessions,
        "evaluate_on": prediction.evaluate_on.isoformat(),
        "status": prediction.status,
        "observed": prediction.observed,
        "evaluated_on": evaluation.session.isoformat() if evaluation is not None else None,
        "void_reason": evaluation.void_reason if evaluation is not None else None,
        "source": evaluation.source if evaluation is not None else None,
        "model_version": evaluation.model_version if evaluation is not None else None,
    }


def _decision_payload(decision: Any) -> dict[str, Any]:
    return {
        "id": decision.id,
        "underlying": decision.underlying,
        "session": decision.session.isoformat(),
        "decision_type": decision.decision_type,
        "context": decision.context,
        "notes": decision.notes,
        "position_id": decision.position_id,
        "created_at": decision.created_at.isoformat(),
        "prediction": (
            _prediction_payload(decision.prediction)
            if decision.prediction is not None
            else None
        ),
    }


def journal_payload(
    service: QueryService,
    date: Any = None,
    max_rows: int | None = DEFAULT_MAX_ROWS,
    offset: int = 0,
) -> dict[str, Any]:
    """`GET /api/journal`: decisões + desfecho, paginadas."""
    start = parse_offset(offset)
    page = service.journal_page(
        _as_date(date),
        max_rows=clamp_page_size(max_rows),
        offset=start,
    )
    payload = envelope(
        {"decisions": [_decision_payload(row) for row in page.decisions]},
        as_of_session=page.as_of_session,
        model_version=page.model_version,
        list_key="decisions",
        total=page.total,
    )
    meta = payload["meta"]
    next_offset = start + int(meta["returned"])
    meta["offset"] = start
    meta["next_offset"] = next_offset if next_offset < page.total else None
    return payload


def journal_decision_payload(service: QueryService, decision_id: str) -> dict[str, Any]:
    """`GET /api/journal/{id}`: detalhe da decisão."""
    decision = service.journal_decision(decision_id)
    return envelope(
        {"decision": _decision_payload(decision)},
        as_of_session=decision.as_of_session,
        model_version=decision.model_version,
    )


def journal_calibration_payload(
    service: QueryService,
    max_rows: int | None = DEFAULT_MAX_ROWS,
    offset: int = 0,
) -> dict[str, Any]:
    """`GET /api/journal/calibration`: métrica + horizonte, com `n` e void."""
    start = parse_offset(offset)
    report = service.journal_calibration(
        max_rows=clamp_page_size(max_rows),
        offset=start,
    )
    payload = envelope(
        {
            "groups": [jsonable(group) for group in report.groups],
            "totals": jsonable(report.totals),
        },
        as_of_session=report.as_of_session,
        model_version=report.model_version,
        list_key="groups",
        total=report.total,
    )
    meta = payload["meta"]
    next_offset = start + int(meta["returned"])
    meta["offset"] = start
    meta["next_offset"] = next_offset if next_offset < report.total else None
    return payload


def journal_open_payload(service: QueryService, body: Any) -> dict[str, Any]:
    """`POST /api/journal`: grava decisão e devolve o mesmo detalhe do GET."""
    decision = service.record_decision(body)
    return envelope(
        {"decision": _decision_payload(decision)},
        as_of_session=decision.as_of_session,
        model_version=decision.model_version,
    )


def series_payload(
    service: QueryService,
    ticker: str,
    maturity: Any,
    days: int = 60,
    date: Any = None,
) -> dict[str, Any]:
    """Identidade + última linha + histórico de uma série (capado em 60 linhas).

    ``date`` é um corte histórico opcional; sem ele, o comportamento default
    continua sendo a última sessão do lake.
    """
    # `_as_date` já aceita `date`/ISO/None; sem isinstance aqui porque o
    # parâmetro `date` sombreia a classe importada de datetime.
    parsed = _as_date(maturity, "maturity")
    if parsed is None:
        raise request_error(
            "maturity ausente",
            "informe o vencimento da série (AAAA-MM-DD), como em `curve`/`events`",
        )
    cutoff = _as_date(date, "date")
    detail = service.series(ticker, parsed, days=days, date=cutoff)
    history = [jsonable(point) for point in detail.history[:MAX_ROWS]]
    data = {
        "underlying": detail.underlying,
        "ticker": detail.ticker,
        "maturity": detail.maturity.isoformat(),
        "side": detail.side,
        "style": detail.style,
        "strike_brl": detail.strike_brl,
        "leg_id": detail.leg_id,
        "t": detail.t,
        "is_liquid": detail.is_liquid,
        "flags": list(detail.flags),
        "gamma": detail.gamma,
        "theta_brl": detail.theta_brl,
        "vega_brl": detail.vega_brl,
        "iv_fwd_sensitivity_pts": detail.iv_fwd_sensitivity_pts,
        "iv_site_pct": detail.iv_site_pct,
        "roundtrip_vol_pts": detail.roundtrip_vol_pts,
        "volume_brl": detail.volume_brl,
        "trades": detail.trades,
        "trades_5d": detail.trades_5d,
        "oi_qty": detail.oi_qty,
        "oi_refdate": jsonable(detail.oi_refdate),
        "oi_change_1d_qty": detail.oi_change_1d_qty,
        "oi_change_5d_qty": detail.oi_change_5d_qty,
        "ex_div_before_expiry": detail.ex_div_before_expiry,
        "ex_div_amount_brl": detail.ex_div_amount_brl,
        "flow_flags": list(detail.flow_flags),
        # ADR-110: chaves novas no fim; `flags` antigo não é alterado.
        "liquidity_tier": detail.liquidity_tier,
        "liquidity_tier_flags": list(detail.liquidity_tier_flags),
        "last": jsonable(detail.last),
        "history": history,
        "counts": {"history": len(detail.history)},
    }
    return envelope(
        data,
        as_of_session=detail.as_of_session,
        model_version=detail.model_version,
        list_key="history",
        total=len(detail.history),
    )


def events_payload(service: QueryService, ticker: str) -> dict[str, Any]:
    """Vencimentos, eventos de strike e resultados do papel (listas capadas)."""
    detail = service.events(ticker)
    maturities = [day.isoformat() for day in detail.maturities[:MAX_ROWS]]
    strike_events = [jsonable(row) for row in detail.strike_events[:MAX_ROWS]]
    earnings = [jsonable(row) for row in detail.earnings[:MAX_ROWS]]
    data = {
        "ticker": detail.ticker,
        "maturities": maturities,
        "strike_events": strike_events,
        "earnings": earnings,
        "next_earnings": jsonable(detail.next_earnings),
        "notes": list(detail.notes),
        "counts": {
            "maturities": len(detail.maturities),
            "strike_events": len(detail.strike_events),
            "earnings": len(detail.earnings),
        },
    }
    return envelope(
        data,
        as_of_session=detail.as_of_session,
        model_version=detail.model_version,
        list_key="earnings",
        total=len(detail.earnings),
        counts={
            "maturities": len(detail.maturities),
            "strike_events": len(detail.strike_events),
        },
    )


def prices_payload(
    service: QueryService,
    ticker: str,
    days: int = 250,
    offset: int = 0,
) -> dict[str, Any]:
    """Fechamentos do papel por sessão do lake, paginados como o `screen`.

    A janela é das últimas `days` sessões (crescente); cada chamada devolve até
    60 pontos a partir de `offset` e declara `meta.offset`/`meta.next_offset`.
    `marks`, `flags` e `notes` valem para a janela inteira e vêm em toda página.
    """
    if days < 0 or days > 750:
        raise request_error(
            f"days fora da faixa ({days})",
            "use days entre 0 e 750 sessões (cerca de 3 anos de lake)",
        )
    start = max(0, int(offset))
    detail = service.prices(ticker, days=days)
    page = detail.points[start : start + MAX_ROWS]
    data = {
        "ticker": detail.ticker,
        "points": [jsonable(point) for point in page],
        "marks": [jsonable(mark) for mark in detail.marks[:MAX_ROWS]],
        "flags": list(detail.flags),
        "notes": list(detail.notes),
    }
    payload = envelope(
        data,
        as_of_session=detail.as_of_session,
        model_version=detail.model_version,
        list_key="points",
        total=len(detail.points),
        counts={"marks": len(detail.marks)},
    )
    meta = payload["meta"]
    next_offset = start + int(meta["returned"])
    meta["offset"] = start
    meta["next_offset"] = next_offset if next_offset < len(detail.points) else None
    return payload


STRUCTURE_KEYS = frozenset(
    {"underlying", "date", "legs", "capital", "scenarios", "liquid_only"}
)
"""Campos aceitos no corpo do `POST /api/structure` (contrato onda-j §2 + Fase D)."""


def _net(value: float | None, total: float | None, *, sign: int) -> float | None:
    """Bruto ± custo de ida e volta; `None` quando qualquer um dos dois falta.

    `sign=+1` para o que o custo **aumenta** (prêmio pago, perda máxima) e `-1`
    para o que ele **reduz** (ganho máximo). Sem `total`, devolve `None`: um número
    líquido sem custo seria o bruto disfarçado (contrato da Fase C).
    """
    if value is None or total is None:
        return None
    return value + sign * total


def _net_payoff(points: Iterable[Any], total: float | None) -> list[dict[str, float]] | None:
    """Payoff deslocado por `−total`, ponto a ponto (o custo sai inteiro do P&L)."""
    if total is None:
        return None
    return [
        {"spot_brl": point.spot_brl, "pnl_brl": point.pnl_brl - total} for point in points
    ]


def structure_payload(
    service: QueryService, body: Any
) -> dict[str, Any]:
    """Avalia a estrutura **dada** (`POST /api/structure` e tool `structure_eval`).

    É a **única** ponte: o CLI `b3o struct` também chama esta função, então MCP,
    HTTP e CLI devolvem o mesmo JSON por construção. Não sugere, não compara e
    não ordena estruturas — só avalia o que o corpo especifica (ADR-024/028).

    Forma do corpo (contrato §2): `{underlying?, date?, legs, capital?, scenarios?}`;
    campo desconhecido é `bad_request` (não se ignora parâmetro em silêncio).

    Fase C: `data.cost` é o custo de **ida e volta** (`derive/cost.py`) com os
    componentes nomeados (`emolumentos_negociacao_brl`, `emolumentos_liquidacao_brl`,
    `registro_brl`, `corretagem_brl`, `spread_brl`, `slippage_brl`), `total_brl` e
    `total_pct_of_premium`, com `configured`/`flags`/`legs` e a tabela usada em
    `cost.config` (fonte + `as_of` de cada componente). `data.payoff` continua
    **bruto**; `data.net_payoff`, `net_premium_with_cost_brl`, `net_max_loss_brl` e
    `net_max_gain_brl` são bruto − `total_brl` (`None` quando não há total).

    Fase D: `data.executability` acompanha **toda** resposta — por perna o marcador
    `is_liquid` (§6.9 gravado), o motivo quando fora da regra, o financeiro pedido e
    o volume da sessão (`proxy de volume, não impacto estimado`); no agregado
    `all_legs_liquid`, `executable`, `n_liquid_series` e `flags`. `liquid_only`
    (default `false`) torna o marcador um **gate**: perna de opção ilíquida ou papel
    sem série líquida vira erro `no_executable_legs` com `code/message/hint`.
    """
    if not isinstance(body, Mapping):
        raise request_error(
            "corpo da estrutura inválido",
            'envie um objeto JSON {"underlying", "date", "legs", "capital", "scenarios"}',
        )
    unknown = sorted(str(key) for key in body if str(key) not in STRUCTURE_KEYS)
    if unknown:
        raise request_error(
            f"campos desconhecidos no corpo: {unknown}",
            f"os campos aceitos são {sorted(STRUCTURE_KEYS)}",
        )
    underlying = body.get("underlying")
    if underlying is not None and not isinstance(underlying, str):
        raise request_error(
            f"underlying inválido ({underlying!r})",
            "underlying é o ticker do papel (ex.: PETR4) ou omitido",
        )
    raw_date = body.get("date")
    if raw_date is not None and not isinstance(raw_date, str | date):
        raise request_error(
            f"date inválida ({raw_date!r})",
            "use uma sessão do lake em ISO AAAA-MM-DD (o `health` diz a última)",
        )
    scenarios = body.get("scenarios", True)
    if not isinstance(scenarios, bool):
        raise request_error(
            f"scenarios inválido ({scenarios!r})",
            "scenarios é booleano (true/false); omitido vale true",
        )
    liquid_only = body.get("liquid_only", False)
    if not isinstance(liquid_only, bool):
        raise request_error(
            f"liquid_only inválido ({liquid_only!r})",
            "liquid_only é booleano (true/false); omitido vale false (só informa)",
        )
    detail = service.structure_eval(
        body.get("legs"),
        underlying=underlying,
        date=_as_date(raw_date),
        capital=body.get("capital"),
        scenarios=scenarios,
        liquid_only=liquid_only,
    )
    result = detail.result
    # Custo de ida e volta (Fase C): o payoff de `result` é **bruto** e continua
    # visível; `net_*` é bruto − `cost.total_brl`, calculado sem arredondar (a borda
    # arredonda 6 casas no `jsonable`). Sem total (não configurado / sem book / sem
    # volume), todo `net_*` é `None` — nunca o bruto disfarçado de líquido.
    total = None if detail.cost is None else detail.cost.total_brl
    data = {
        "underlying": detail.underlying,
        "structure_version": result.structure_version,
        "spot_brl": result.spot_brl,
        "forward_brl": result.forward_brl,
        "df": result.df,
        "t": result.t,
        "maturity": result.maturity,
        "legs": [jsonable(leg) for leg in result.legs],
        "net_premium_brl": result.net_premium_brl,
        "net_premium_low_brl": result.net_premium_low_brl,
        "net_premium_high_brl": result.net_premium_high_brl,
        "breakeven_brl": list(result.breakeven_brl),
        "max_loss_brl": result.max_loss_brl,
        "max_gain_brl": result.max_gain_brl,
        "capital_committed_brl": result.capital_committed_brl,
        "capital_input_brl": result.capital_input_brl,
        "capital_over": result.capital_over,
        "delta": result.delta,
        "gamma": result.gamma,
        "theta_brl": result.theta_brl,
        "vega_brl": result.vega_brl,
        "cost": detail.cost,
        "executability": detail.executability,
        "net_premium_with_cost_brl": _net(result.net_premium_brl, total, sign=1),
        "net_max_loss_brl": _net(result.max_loss_brl, total, sign=1),
        "net_max_gain_brl": _net(result.max_gain_brl, total, sign=-1),
        "net_payoff": _net_payoff(result.payoff, total),
        "payoff": [jsonable(point) for point in result.payoff],
        "scenarios": (
            None
            if result.scenarios is None
            else [jsonable(row) for row in result.scenarios]
        ),
        "flags": list(result.flags),
        # F18.14: o `envelope` só serializa o que está neste dict — campo novo
        # em `StructureResult` NÃO aparece sozinho. Medida neutra ao risco,
        # não é previsão; ausência vai em `p_breakeven_rn_flags`.
        "p_breakeven_rn": jsonable(result.p_breakeven_rn),
        "p_breakeven_rn_flags": list(result.p_breakeven_rn_flags),
        "notes": list(detail.notes),
    }
    return envelope(
        data,
        as_of_session=detail.as_of_session,
        model_version=detail.model_version,
        list_key="payoff",
        total=len(result.payoff),
        counts={
            "legs": len(result.legs),
            "scenarios": 0 if result.scenarios is None else len(result.scenarios),
        },
    )


# --------------------------------------------------------------------------- #
# F5.2 — busca de papel e glossário (leitura, sem escrita)
# --------------------------------------------------------------------------- #


def tickers_payload(
    service: QueryService, q: str = "", max_rows: int | None = None
) -> dict[str, Any]:
    """`GET /api/tickers` — busca de papel na última sessão, capada em 60."""
    result = service.search_tickers(q, max_rows=clamp_max_rows(max_rows))
    data = {
        "q": str(q or ""),
        "rows": [jsonable(row) for row in result.rows],
    }
    return envelope(
        data,
        as_of_session=result.as_of_session,
        model_version=result.model_version,
        list_key="rows",
        total=result.total,
    )


def _load_glossary() -> list[GlossaryEntry]:
    """Leitura do arquivo na borda; ausência é `glossary_missing` explícito."""
    path = glossary_path()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SourceFailure(
            SourceError(
                code="glossary_missing",
                message=f"glossário não encontrado em {path}",
                hint=(
                    "confira B3_GLOSSARY_PATH (default /app/docs/glossario.md) e se "
                    "o Dockerfile copiou docs/glossario.md para a imagem"
                ),
            )
        ) from exc
    return parse_glossary(text)


def glossary_payload(service: QueryService) -> dict[str, Any]:
    """`GET /api/glossary` — índice `{key, title, level}` de todos os verbetes."""
    entries = _load_glossary()
    rows = [
        {"key": entry.key, "title": entry.title, "level": entry.level}
        for entry in entries[:MAX_ROWS]
    ]
    return envelope(
        {"entries": rows},
        as_of_session=service._session(None),
        model_version=service._model_version_for(),
        list_key="entries",
        total=len(entries),
    )


def glossary_entry_payload(service: QueryService, key: str) -> dict[str, Any]:
    """`GET /api/glossary/{key}` — o verbete completo; desconhecido é 404."""
    entries = _load_glossary()
    entry = next((item for item in entries if item.key == str(key).strip()), None)
    if entry is None:
        raise SourceFailure(
            SourceError(
                code="not_found",
                message=f"verbete {key!r} não existe no glossário",
                hint=(
                    "veja as chaves em GET /api/glossary (slug do título: minúsculas, "
                    "sem acento, pontuação vira '-')"
                ),
            )
        )
    return envelope(
        {
            "key": entry.key,
            "title": entry.title,
            "level": entry.level,
            "body_md": entry.body_md,
        },
        as_of_session=service._session(None),
        model_version=service._model_version_for(),
    )


def _as_date(value: Any, name: str = "date") -> date | None:
    """Aceita `date`, ISO ou None (as rotas e as tools passam strings)."""
    if value is None or isinstance(value, date):
        return value
    return parse_date(str(value), name)
