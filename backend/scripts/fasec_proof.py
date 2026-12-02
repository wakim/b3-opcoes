"""Prova da Fase C (custo de execução): conta à mão, no_book e cost_not_configured.

Roda no container `test` com o lake em /data e o config em /app/config.yaml.
Não escreve nada no lake: o caso "não configurado" usa um YAML temporário em /tmp.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import duckdb

from b3o.api.payloads import structure_payload
from b3o.config import load_cost_config
from b3o.derive.cost import CostConfig, CostInput, round_trip_cost
from b3o.query.service import QueryService

RAW = "/data/raw_cotahist/year=2026/part-0.parquet"
DAY = "2026-12-01"


def raw_row(ticker: str) -> tuple:
    con = duckdb.connect()
    return con.execute(
        "SELECT ticker, close, best_bid, best_ask, volume, quote_factor, tpmerc"
        " FROM read_parquet(?) WHERE refdate = CAST(? AS DATE) AND ticker = ?"
        "   AND tpmerc IN ('010','020','070','080')"
        " ORDER BY volume DESC LIMIT 1",
        [RAW, DAY, ticker],
    ).fetchall()[0]


def hand_column(ticker: str, quantity: int = 100) -> dict[str, float]:
    """Conta à mão, campo a campo, com os números crus da sessão (uma perna)."""
    row = raw_row(ticker)
    close_cents, bid_cents, ask_cents = int(row[1]), int(row[2]), int(row[3])
    volume_cents, factor = int(row[4]), int(row[5])
    price = close_cents / factor / 100.0  # preço por ação (ADR-017: fechamento)
    bid = bid_cents / factor / 100.0
    ask = ask_cents / factor / 100.0
    volume_brl = volume_cents / 100.0

    notional = price * quantity
    negociacao = notional * 0.037 / 100.0  # opção, PF, regular (B3, 02/12/2026)
    liquidacao = notional * 0.0275 / 100.0
    registro = notional * 0.0695 / 100.0
    corretagem = quantity / 100.0 * 0.0
    spread_half = (ask - bid) / 2.0 * quantity
    slippage = notional * (0.05 if notional <= volume_brl else 0.5) / 100.0
    one_way = negociacao + liquidacao + registro + corretagem + spread_half + slippage
    twice = lambda value: value * 2  # noqa: E731 — ida + volta
    hand = {
        "price_brl": price,
        "bid_brl": bid,
        "ask_brl": ask,
        "volume_brl": volume_brl,
        "notional_brl": notional,
        "emolumentos_negociacao_brl": twice(negociacao),
        "emolumentos_liquidacao_brl": twice(liquidacao),
        "registro_brl": twice(registro),
        "corretagem_brl": twice(corretagem),
        "spread_brl": twice(spread_half),
        "slippage_brl": twice(slippage),
        "one_way_total_brl": one_way,
        "total_brl": twice(one_way),
        "total_pct_of_premium": twice(one_way) / notional * 100.0,
    }
    print(f"--- conta à mão: {ticker} {quantity} ações (tpmerc {row[6]}) ---")
    print(f"  close {close_cents}¢ / fator {factor} = R$ {price:.6f}/ação")
    print(f"  book {bid_cents}¢ / {ask_cents}¢ → R$ {bid:.6f} / {ask:.6f}")
    print(f"  volume {volume_cents}¢ = R$ {volume_brl:,.2f}")
    print(f"  notional = {price:.6f} × {quantity} = R$ {notional:.6f}")
    print(f"  negociação 0,0370% = R$ {negociacao:.10f} (ida) → {twice(negociacao):.10f}")
    print(f"  liquidação 0,0275% = R$ {liquidacao:.10f} → {twice(liquidacao):.10f}")
    print(f"  registro  0,0695% = R$ {registro:.10f} → {twice(registro):.10f}")
    print(f"  corretagem = {quantity}/100 × 0,00 = R$ {corretagem:.10f}")
    print(f"  spread metade = ({ask:.6f} − {bid:.6f})/2 × {quantity} = R$ {spread_half:.10f}")
    print(f"  slippage 0,0500% = R$ {slippage:.10f} → {twice(slippage):.10f}")
    print(f"  uma travessia R$ {one_way:.10f} → ida e volta R$ {twice(one_way):.10f}")
    return hand


def compare(label: str, hand: dict[str, float], got: dict[str, float]) -> None:
    print(f"--- diferença à mão × função ({label}) ---")
    for key, value in got.items():
        expected = hand[key]
        diff = None if value is None else value - expected
        print(f"  {key:32s} mão {expected!r:>26} função {value!r:>26} diff {diff!r}")


def main() -> None:
    service = QueryService(Path("/data"))
    config = load_cost_config(Path("/app/config.yaml"))

    # ------------------------------------------------------------------ 1) uma perna
    row = raw_row("PETRL44")
    price = int(row[1]) / int(row[5]) / 100.0
    hand = hand_column("PETRL44", 100)
    cost = round_trip_cost(
        [
            CostInput(
                ticker="PETRL44",
                side="long",
                quantity=100,
                kind="option",
                price_brl=price,
                bid_brl=int(row[2]) / 100.0,
                ask_brl=int(row[3]) / 100.0,
                volume_brl=int(row[4]) / 100.0,
                quote_factor=int(row[5]),
            )
        ],
        config,
    )
    got = {
        "emolumentos_negociacao_brl": cost.emolumentos_negociacao_brl,
        "emolumentos_liquidacao_brl": cost.emolumentos_liquidacao_brl,
        "registro_brl": cost.registro_brl,
        "corretagem_brl": cost.corretagem_brl,
        "spread_brl": cost.spread_brl,
        "slippage_brl": cost.slippage_brl,
        "one_way_total_brl": cost.one_way_total_brl,
        "total_brl": cost.total_brl,
        "total_pct_of_premium": cost.total_pct_of_premium,
    }
    compare("PETRL44", hand, got)
    print("  flags:", cost.flags, "| configured:", cost.configured)
    parts = sum(
        got[k]
        for k in got
        if k.startswith(("emol", "regis", "corre", "spread", "slip"))
    )
    print("  soma dos componentes =", round(parts, 12))

    # ------------------------------------------------------- 2) estrutura pela ponte
    body = {
        "underlying": "PETR4",
        "date": DAY,
        "legs": [{"kind": "option", "ticker": "PETRL44", "side": "long", "quantity": 100}],
        "scenarios": False,
    }
    payload = structure_payload(service, body)
    data = payload["data"]
    print("\n--- payload da API: cost (perna PETRL44) ---")
    print(json.dumps(data["cost"], indent=2, ensure_ascii=False)[:2600])
    print("net_premium_with_cost_brl:", data["net_premium_with_cost_brl"])
    print(
        "net_max_loss_brl:", data["net_max_loss_brl"],
        "| net_max_gain_brl:", data["net_max_gain_brl"],
    )
    print("payoff bruto (3 primeiros):", data["payoff"][:3])
    print("net_payoff (3 primeiros):", data["net_payoff"][:3])
    print("notes:", json.dumps(data["notes"], ensure_ascii=False))

    # ------------------------------------------------- 3) book de um lado só (put 15/01)
    body_one_side = {
        "underlying": "PETR4",
        "date": DAY,
        "legs": [{"kind": "option", "ticker": "PETRA454", "side": "long", "quantity": 100}],
        "scenarios": False,
    }
    payload_one = structure_payload(service, body_one_side)
    one = payload_one["data"]
    print("\n--- payload da API: perna com book de um lado só (PETRA454) ---")
    print(
        "legs[0] price/low/high:",
        one["legs"][0]["price_brl"],
        one["legs"][0]["price_low_brl"],
        one["legs"][0]["price_high_brl"],
    )
    print("cost.spread_brl:", one["cost"]["spread_brl"], "| total:", one["cost"]["total_brl"])
    print("cost.flags:", one["cost"]["flags"])
    print("cost.legs[0]:", json.dumps(one["cost"]["legs"][0], ensure_ascii=False))
    print("net_payoff:", one["net_payoff"], "| net_max_loss_brl:", one["net_max_loss_brl"])
    print("notes:", json.dumps(one["notes"], ensure_ascii=False))

    # ---------------------------------- 3b) coberta (perna de AÇÃO) e só de ação
    covered = structure_payload(
        service,
        {
            "underlying": "PETR4",
            "date": DAY,
            "legs": [
                {"kind": "stock", "ticker": "PETR4", "side": "long", "quantity": 100},
                {"kind": "option", "ticker": "PETRL44", "side": "short", "quantity": 100},
            ],
            "scenarios": False,
        },
    )["data"]
    print("\n--- coberta (PETR4 +100 / PETRL44 −100): custo por perna ---")
    for leg in covered["cost"]["legs"]:
        print(
            f"  {leg['ticker']:8s} {leg['kind']:6s} notional R$ {leg['notional_brl']:.2f} "
            f"volume R$ {leg['volume_brl']:,.2f} spread½ R$ {leg['spread_half_brl']} "
            f"neg R$ {leg['emolumentos_negociacao_brl']:.10f} "
            f"liq R$ {leg['emolumentos_liquidacao_brl']:.10f} "
            f"reg R$ {leg['registro_brl']:.10f} slip R$ {leg['slippage_brl']:.10f}"
        )
    print(
        "  total ida e volta:", covered["cost"]["total_brl"],
        "| % do prêmio:", covered["cost"]["total_pct_of_premium"],
    )
    print(
        "  net_premium_with_cost_brl:", covered["net_premium_with_cost_brl"],
        "| bruto:", covered["net_premium_brl"],
    )

    stock_only = structure_payload(
        service,
        {
            "underlying": "PETR4",
            "date": DAY,
            "legs": [{"kind": "stock", "ticker": "PETR4", "side": "long", "quantity": 100}],
            "scenarios": False,
        },
    )["data"]
    print("\n--- só ação (PETR4 +100): sem prêmio de opção ---")
    print(
        "  total:", stock_only["cost"]["total_brl"],
        "| % do prêmio:", stock_only["cost"]["total_pct_of_premium"],
        "| flags:", stock_only["cost"]["flags"],
    )

    # -------------------------------- 3c) as duas frações do proxy de slippage
    big = round_trip_cost(
        [CostInput("PETRL44", "long", 100, "option", 0.88, 0.82, 0.89, 1.0, 1)],
        config,
    )
    small = round_trip_cost(
        [CostInput("PETRL44", "long", 100, "option", 0.88, 0.82, 0.89, 10_000.0, 1)],
        config,
    )
    print("\n--- slippage: pedido > volume (0,5%) × pedido <= volume (0,05%) ---")
    print("  volume R$ 1,00 → slippage R$", big.slippage_brl, "(= 2 × 88 × 0,5%)")
    print("  volume R$ 10.000 → slippage R$", small.slippage_brl, "(= 2 × 88 × 0,05%)")

    try:
        round_trip_cost(
            [CostInput("PETRL44", "long", 0, "option", 0.88, 0.82, 0.89, 1.0, 1)],
            config,
        )
    except ValueError as exc:
        print("  quantity=0 →", type(exc).__name__, ":", exc)

    # --------------------------------------------- 4) custo não configurado (em memória)
    empty = round_trip_cost(
        [
            CostInput(
                ticker="PETRL44",
                side="long",
                quantity=100,
                kind="option",
                price_brl=price,
                bid_brl=0.82,
                ask_brl=0.89,
                volume_brl=2_975_064.0,
                quote_factor=1,
            )
        ],
        CostConfig(),
    )
    print("\n--- CostConfig() vazia (função pura) ---")
    print("configured:", empty.configured, "| total:", empty.total_brl, "| flags:", empty.flags)
    print(
        "spread (dado do book, não config):", empty.spread_brl,
        "| emolumentos:", empty.emolumentos_negociacao_brl,
    )

    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as fh:
        fh.write("data_dir: /data\n")  # sem bloco costs
        no_costs = Path(fh.name)
    previous = os.environ.get("B3_CONFIG")
    os.environ["B3_CONFIG"] = str(no_costs)
    try:
        payload_off = structure_payload(service, body)
    finally:
        if previous is None:
            os.environ.pop("B3_CONFIG", None)
        else:
            os.environ["B3_CONFIG"] = previous
    off = payload_off["data"]
    print("\n--- structure_eval com config.yaml sem `costs:` ---")
    print(
        "cost.configured:", off["cost"]["configured"],
        "| cost.total_brl:", off["cost"]["total_brl"],
    )
    print("cost.flags:", off["cost"]["flags"])
    print(
        "net_payoff:", off["net_payoff"],
        "| net_max_loss_brl:", off["net_max_loss_brl"],
        "| net_premium_with_cost_brl:", off["net_premium_with_cost_brl"],
    )
    print("notes:", json.dumps(off["notes"], ensure_ascii=False))


if __name__ == "__main__":
    main()
