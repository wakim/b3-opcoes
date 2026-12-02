"""Prova da **Fase D** (executabilidade) — sessão 2026-12-01, no container `test`.

O que este script prova (nada é recalculado: lê a `QueryService` e o `structure_payload`
que a API/MCP/CLI usam, e confere as contagens por um caminho independente no DuckDB):

1. PETR4 em 01/12 tem **6** séries líquidas (§6.9 gravada) — `chain`, `metrics_series`
   (DuckDB direto, por ISIN) e `screen` concordam, e o gate `liquid_only=True` só
   aceita essas 6.
2. Estrutura com perna ilíquida sai com `illiquid_leg` + `executability` explicando o
   motivo (sem `liquid_only`); com `liquid_only=True` vira `no_executable_legs`.
3. `size_above_volume`: a mesma cobertura com quantidade que cabe e com quantidade
   acima do volume da sessão (proxy de capacidade, não impacto — não bloqueia).
4. Papel com `n_liquid_series == 0` (ITUB4) → flag `no_executable_legs` e erro no
   gate; papel com série líquida (PETR4) **não** ganha erro nem flag.
"""

from __future__ import annotations

import datetime as dt
import json

import duckdb

from b3o.api.payloads import structure_payload
from b3o.config import load_config
from b3o.derive.structure import StructureLeg
from b3o.ingest.errors import SourceFailure
from b3o.query.service import QueryService, _structure_executability

DAY = dt.date(2026, 12, 1)
LAKE = "/data"

cfg = load_config("config.yaml")
svc = QueryService(cfg.data_dir)


def leg(kind: str, ticker: str, side: str, quantity: int) -> dict[str, object]:
    return {"kind": kind, "ticker": ticker, "side": side, "quantity": quantity}


def show(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


# --------------------------------------------------------------------------- #
# 1) Contagens independentes das séries líquidas do papel
# --------------------------------------------------------------------------- #
show("1) PETR4 em 01/12/2026 — séries líquidas (§6.9) por três caminhos")

rows = svc._chain_rows("PETR4", DAY)
liquid_chain = sorted(r.ticker for r in rows if r.is_liquid)
print(f"chain            : {len(rows)} séries · {len(liquid_chain)} líquidas {liquid_chain}")

bundle = svc.screen_bundle(DAY)
screen_row = next(row for row in bundle.rows if row.underlying == "PETR4")
print(
    f"screen           : n_series {screen_row.n_series} · "
    f"n_liquid_series {screen_row.n_liquid_series} · n_expiries {screen_row.n_expiries}"
)

con = duckdb.connect()
independent = con.execute(
    """
    with spot as (
      select isin_underlying from read_parquet(?)
      where refdate = ? and tpmerc = '010' and ticker = 'PETR4'
    ),
    opts as (
      select distinct ticker from read_parquet(?)
      where refdate = ? and tpmerc in ('070', '080')
        and isin_underlying in (select isin_underlying from spot)
    )
    select count(*) as n, count(*) filter (where m.is_liquid) as n_liquid
    from read_parquet(?) m join opts o on o.ticker = m.ticker
    where m.refdate = ?
    """,
    [
        f"{LAKE}/raw_cotahist/year=2026/*.parquet",
        DAY,
        f"{LAKE}/raw_cotahist/year=2026/*.parquet",
        DAY,
        f"{LAKE}/metrics_series/year=2026/*.parquet",
        DAY,
    ],
).fetchone()
print(f"DuckDB (por ISIN) : n_series {independent[0]} · n_liquid_series {independent[1]}")
assert len(liquid_chain) == screen_row.n_liquid_series == independent[1] == 6, independent

single_liquid = structure_payload(
    svc,
    {"date": DAY.isoformat(), "legs": [leg("option", "PETRL44", "long", 100)], "liquid_only": True},
)
data = single_liquid["data"]
report = data["executability"]
print(
    "payload (PETRL44) : n_liquid_series",
    report["n_liquid_series"],
    "· all_legs_liquid",
    report["all_legs_liquid"],
    "· executable",
    report["executable"],
    "· flags",
    report["flags"],
)
assert report["n_liquid_series"] == 6 and report["executable"] is True
assert "no_executable_legs" not in report["flags"] and "illiquid_leg" not in report["flags"]

# O gate aceita exatamente as 6? Para cada série do papel, a decisão do gate é
# `_structure_executability` (a mesma função que o `structure_eval` chama) com o
# book da sessão lido **uma vez** pelo `_session_books` (o mesmo da Fase C).
by_ticker = {row.ticker: row for row in rows}
books = svc._session_books(DAY, list(by_ticker))
all_legs = [
    StructureLeg(
        kind="option",
        ticker=row.ticker,
        side="long",
        quantity=100,
        price_brl=row.mid_brl or 0.0,
        price_low_brl=None,
        price_high_brl=None,
        is_liquid=row.is_liquid,
        option_side=row.side,
        style=row.style,
        strike_brl=row.strike_brl,
        iv_pct=row.iv_pct,
        delta=row.delta,
        gamma=row.gamma,
        theta_brl=row.theta_brl,
        vega_brl=row.vega_brl,
        maturity=row.maturity,
    )
    for row in rows
]
exhaustive = _structure_executability(
    all_legs, books=books, rows=by_ticker, n_liquid_series=len(liquid_chain)
)
accepted = sorted(item.ticker for item in exhaustive.legs if item.is_liquid)
rejected = [item for item in exhaustive.legs if not item.is_liquid]
print(
    f"gate (603 pernas) : aceita {len(accepted)} {accepted} · "
    f"recusa {len(rejected)} pernas"
)
assert accepted == liquid_chain, (accepted, liquid_chain)

reasons: dict[str, int] = {}
for item in rejected:
    reasons[item.reason or "?"] = reasons.get(item.reason or "?", 0) + 1
print("motivos das recusadas:", json.dumps(reasons, ensure_ascii=False, sort_keys=True))

# Prova pelo caminho público: cada uma das 6 líquidas passa no gate real.
for ticker in liquid_chain:
    payload = structure_payload(
        svc,
        {
            "date": DAY.isoformat(),
            "legs": [leg("option", ticker, "long", 100)],
            "liquid_only": True,
        },
    )
    assert payload["data"]["executability"]["executable"] is True, ticker
print("gate público      : as 6 líquidas passam em structure_payload(liquid_only=true)")

# --------------------------------------------------------------------------- #
# 2) Estrutura com perna ilíquida — informa (default) e bloqueia (liquid_only)
# --------------------------------------------------------------------------- #
show("2) cobertura com call ilíquida (PETRL42, wide_spread) — default vs liquid_only")

illiquid_body = {
    "date": DAY.isoformat(),
    "underlying": "PETR4",
    "legs": [leg("stock", "PETR4", "long", 100), leg("option", "PETRL42", "short", 100)],
}
payload = structure_payload(svc, illiquid_body)
data = payload["data"]
report = data["executability"]
print("result.flags      :", data["flags"])
print("executability     :", json.dumps(
    {
        "all_legs_liquid": report["all_legs_liquid"],
        "executable": report["executable"],
        "n_liquid_series": report["n_liquid_series"],
        "flags": report["flags"],
        "legs": [
            {
                "ticker": item["ticker"],
                "kind": item["kind"],
                "is_liquid": item["is_liquid"],
                "reason": item["reason"],
                "requested_brl": item["requested_brl"],
                "volume_brl": item["volume_brl"],
                "size_fits_volume": item["size_fits_volume"],
                "flags": item["flags"],
            }
            for item in report["legs"]
        ],
    },
    ensure_ascii=False,
))
assert "illiquid_leg" in data["flags"] and "illiquid_leg" in report["flags"]
assert report["legs"][1]["reason"] == "wide_spread", report["legs"][1]
assert report["executable"] is False
assert ("illiquid_leg" in data["flags"]) == (not report["all_legs_liquid"])

try:
    structure_payload(svc, {**illiquid_body, "liquid_only": True})
except SourceFailure as exc:
    print("liquid_only=true  :", exc.code, "|", exc.message)
    print("                    dica:", exc.hint)
    assert exc.code == "no_executable_legs"
    assert "PETRL42 (wide_spread)" in exc.message
else:  # pragma: no cover - o gate tem de bloquear
    raise AssertionError("liquid_only=true aceitou perna ilíquida")

# `no_book` e `few_trades_5d` também aparecem com o motivo certo.
for ticker, expected in (("PETRL233", "no_book"), ("PETRL364", "few_trades_5d")):
    single = structure_payload(
        svc, {"date": DAY.isoformat(), "legs": [leg("option", ticker, "long", 100)]}
    )["data"]
    item = single["executability"]["legs"][0]
    print(f"  {ticker:<10} reason {item['reason']:<14} flags {item['flags']}")
    assert item["reason"] == expected, (ticker, item)

# --------------------------------------------------------------------------- #
# 3) Tamanho vs volume da sessão — proxy de capacidade, não impacto
# --------------------------------------------------------------------------- #
show("3) size_fits_volume: cobertura que cabe vs 40 mil contratos (acima do volume)")


def covered(quantity: int) -> dict[str, object]:
    data = structure_payload(
        svc,
        {
            "date": DAY.isoformat(),
            "underlying": "PETR4",
            "legs": [
                leg("stock", "PETR4", "long", quantity),
                leg("option", "PETRL44", "short", quantity),
            ],
        },
    )["data"]
    option_leg = data["executability"]["legs"][1]
    print(
        f"  qty {quantity:>9} ações · pedido R$ {option_leg['requested_brl']:>15,.2f}"
        f" · volume R$ {option_leg['volume_brl']:>15,.2f}"
        f" · cabe {option_leg['size_fits_volume']} · flags {option_leg['flags']}"
        f" · executability.flags {data['executability']['flags']}"
    )
    return data


fits = covered(100)
above = covered(4_000_000)
assert fits["executability"]["legs"][1]["size_fits_volume"] is True
assert above["executability"]["legs"][1]["size_fits_volume"] is False
assert "size_above_volume" in above["executability"]["flags"]
assert "size_above_volume" not in fits["executability"]["flags"]
# Tamanho não bloqueia o gate de liquidez: a série é líquida nos dois casos.
assert above["executability"]["executable"] is True
assert above["executability"]["all_legs_liquid"] is True

# --------------------------------------------------------------------------- #
# 4) Papel sem nenhuma série líquida (ITUB4) e papel com série líquida (PETR4)
# --------------------------------------------------------------------------- #
show("4) ITUB4 em 01/12: n_liquid_series == 0 → no_executable_legs (flag e erro)")

itub_rows = svc._chain_rows("ITUB4", DAY)
target = next(
    row for row in itub_rows
    if row.maturity == dt.date(2026, 12, 11) and row.mid_brl and row.strike_brl > 0
)
print(
    f"ITUB4: {len(itub_rows)} séries · {sum(1 for r in itub_rows if r.is_liquid)} líquidas · "
    f"perna escolhida {target.ticker} (K {target.strike_brl}, mid {target.mid_brl})"
)
itub_body = {"date": DAY.isoformat(), "legs": [leg("option", target.ticker, "long", 100)]}
itub_data = structure_payload(svc, itub_body)["data"]
itub_report = itub_data["executability"]
print("executability.flags:", itub_report["flags"], "· executable:", itub_report["executable"])
print("perna:", itub_report["legs"][0])
print("result.flags:", itub_data["flags"])
assert itub_report["n_liquid_series"] == 0
assert "no_executable_legs" in itub_report["flags"]
assert "illiquid_leg" in itub_data["flags"]
assert itub_report["executable"] is False

try:
    structure_payload(svc, {**itub_body, "liquid_only": True})
except SourceFailure as exc:
    print("liquid_only=true  :", exc.code, "|", exc.message)
    assert exc.code == "no_executable_legs"
    assert "nenhuma série líquida" in exc.message
else:  # pragma: no cover
    raise AssertionError("papel sem série líquida passou no gate")

# Papel com série líquida não inventa `no_executable_legs` (mesmo quando a perna
# pedida está fora da regra): o motivo é por perna, não do papel.
petr_illiquid = structure_payload(
    svc, {"date": DAY.isoformat(), "legs": [leg("option", "PETRL42", "long", 100)]}
)["data"]["executability"]
assert petr_illiquid["n_liquid_series"] == 6
assert "no_executable_legs" not in petr_illiquid["flags"]
assert petr_illiquid["legs"][0]["reason"] == "wide_spread"
print(
    "PETR4 com perna ilíquida: n_liquid_series", petr_illiquid["n_liquid_series"],
    "· flags", petr_illiquid["flags"], "· motivo", petr_illiquid["legs"][0]["reason"],
)

show("4b) estrutura só de ação em papel sem série líquida não é bloqueada")
itub_stock_body = {
    "date": DAY.isoformat(),
    "underlying": "ITUB4",
    "legs": [leg("stock", "ITUB4", "long", 100)],
}
itub_stock = structure_payload(svc, {**itub_stock_body, "liquid_only": True})["data"]
print(
    "n_liquid_series:", itub_stock["executability"]["n_liquid_series"],
    "· executable:", itub_stock["executability"]["executable"],
    "· flags:", itub_stock["executability"]["flags"],
    "· result.flags:", itub_stock["flags"],
)
# O gate é da grade de opções: comprar a ação não depende de série líquida.
assert itub_stock["executability"]["n_liquid_series"] == 0
assert itub_stock["executability"]["executable"] is True
assert "no_executable_legs" not in itub_stock["executability"]["flags"]

show("recorte do payload (data.executability) — estrutura com perna ilíquida")
print(
    json.dumps(
        {
            "underlying": data["underlying"],
            "flags": data["flags"],
            "executability": report,
        },
        ensure_ascii=False,
        indent=2,
    )
)

# --------------------------------------------------------------------------- #
# 5) Consistência flag a flag em todas as estruturas montadas
# --------------------------------------------------------------------------- #
show("5) consistência result.flags × executability (nenhum caminho sem flag)")

cases = [
    {"date": DAY.isoformat(), "legs": [leg("option", "PETRL44", "long", 100)]},
    illiquid_body,
    itub_body,
    {
        "date": DAY.isoformat(),
        "legs": [leg("stock", "PETR4", "long", 100), leg("option", "PETRL44", "short", 100)],
    },
]
for case in cases:
    data = structure_payload(svc, case)["data"]
    legs = data["executability"]["legs"]
    expected = "illiquid_leg" in data["flags"]
    got = not data["executability"]["all_legs_liquid"]
    assert expected == got, case
    assert got == any(item["kind"] == "option" and not item["is_liquid"] for item in legs)
    print(
        "  ",
        [item["ticker"] for item in legs],
        "result.flags", data["flags"],
        "· executability.flags", data["executability"]["flags"],
    )

show("RESULT=OK — Fase D provada na sessão 2026-12-01")
