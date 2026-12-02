"""Prova da Fase E (motor de P&L de posição) — medição no dado real.

Roda no container `test` (lake em `/data`, `config.yaml` em `/app`). **Não escreve**
nada no lake: só lê `raw_cotahist`, `metrics_series`, `metrics_term` e as tabelas de
`QueryService` já existentes.

Sessão de referência: **2026-12-01** (as três tabelas derivadas em `model_version` 9).
A sessão de 25/11 fica de fora porque o backfill em curso ainda a deixa em 8 —
misturar modelos no mesmo número é justamente o que o projeto proíbe.

O que a prova cobre (aceitação da Fase E):

1. **payoff no vencimento** — `pnl_at_expiry` × `payoff` de `derive/structure.evaluate`
   para 5 formas (coberta, put caixa, trava de alta, trava de baixa, straddle), em
   todos os pontos publicados + `s = 0`, kinks e acima do último strike. Diferença
   tem de ser **`0.0`**;
2. **posição estática de uma sessão** — 100 PETRL44 de 30/11 para 01/12, marca menos
   custo, com a conta à mão;
3. **perna sem negócio** — série real com lacuna no meio da janela: `mark_stale` +
   última marca, sem zero e sem salto;
4. **custo** — `round_trip_cost` (Fase C) na entrada e na saída: bruto × líquido;
5. **break-even em pontos de vol** — estrutura de maior e de menor prêmio do dia;
6. **baselines canônicas** — as três famílias, com o strike escolhido e a regra
   conferida contra o `_atm_row` do `QueryService`.

Sai com `exit 1` se qualquer verificação falhar.
"""

from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

import duckdb

from b3o.config import load_cost_config
from b3o.derive import structure
from b3o.derive.cost import CostInput, round_trip_cost
from b3o.derive.strategy import (
    BASELINES,
    LegPath,
    LegPoint,
    LegSpec,
    PositionPath,
    PositionSpec,
    StrikeQuote,
    atm_leg,
    atm_straddle,
    baseline_short_straddle,
    capacity,
    cost_breakeven_vol_points,
    daily_pnl,
    metrics,
    pnl_at_expiry,
    position_vega_brl,
)
from b3o.query.service import QueryService, _atm_row

RAW = "/data/raw_cotahist/year=2026/part-0.parquet"
SERIES = "/data/metrics_series/year=2026/part-0.parquet"
TERM = "/data/metrics_term/year=2026/part-0.parquet"

DAY = date(2026, 12, 1)
PREV = date(2026, 11, 30)
MATURITY = date(2026, 12, 18)
PAPER = "PETR4"
WINDOW = (
    date(2026, 11, 25),
    date(2026, 11, 26),
    date(2026, 11, 27),
    date(2026, 11, 30),
    date(2026, 12, 1),
)

FAILURES: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"[{'OK   ' if ok else 'FALHA'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


def title(text: str) -> None:
    print(f"\n=== {text} ===")


# --------------------------------------------------------------------------- #
# Leitura do dado (DuckDB direto; nada é recalculado aqui)
# --------------------------------------------------------------------------- #


class Lake:
    """Leituras cruas da sessão, em cache — só I/O, nenhuma fórmula."""

    def __init__(self) -> None:
        self.con = duckdb.connect()
        self._series: dict[str, dict[str, object]] = {}
        self._raw: dict[str, dict[str, object]] = {}

    def series(self, ticker: str, day: date = DAY) -> dict[str, object] | None:
        key = f"{ticker}|{day.isoformat()}"
        if key in self._series:
            return self._series[key]
        rows = self.con.execute(
            "select ticker, maturity, side, style, strike, t, mid, iv, delta, gamma,"
            " theta_brl, vega_brl, quote_factor, flags"
            " from read_parquet(?) where refdate = ? and ticker = ?"
            " order by maturity limit 1",
            [SERIES, day, ticker],
        ).fetchall()
        value = None if not rows else {
            "ticker": rows[0][0],
            "maturity": rows[0][1],
            "side": rows[0][2],
            "style": rows[0][3],
            "strike_brl": rows[0][4] / 100.0,
            "t": rows[0][5],
            "close_brl": rows[0][6] / 100.0,
            "iv_pct": rows[0][7],
            "delta": rows[0][8],
            "gamma": rows[0][9],
            "theta_brl": rows[0][10],
            "vega_brl": rows[0][11],
            "quote_factor": int(rows[0][12]) if rows[0][12] else 1,
            "flags": [str(flag) for flag in (rows[0][13] or ())],
        }
        self._series[key] = value  # type: ignore[assignment]
        return value  # type: ignore[return-value]

    def raw(self, ticker: str, day: date = DAY) -> dict[str, object] | None:
        key = f"{ticker}|{day.isoformat()}"
        if key in self._raw:
            return self._raw[key]
        rows = self.con.execute(
            "select ticker, tpmerc, close, best_bid, best_ask, volume, quote_factor"
            " from read_parquet(?) where refdate = ? and ticker = ?"
            "   and tpmerc in ('010','020','070','080')"
            " order by case when tpmerc = '010' then 0 else 1 end, volume desc limit 1",
            [RAW, day, ticker],
        ).fetchall()
        value = None if not rows else {
            "ticker": rows[0][0],
            "tpmerc": rows[0][1],
            "close_brl": rows[0][2] / 100.0,
            "bid_brl": rows[0][3] / 100.0 if rows[0][3] else None,
            "ask_brl": rows[0][4] / 100.0 if rows[0][4] else None,
            "volume_brl": rows[0][5] / 100.0 if rows[0][5] is not None else None,
            "quote_factor": int(rows[0][6]) if rows[0][6] else 1,
        }
        self._raw[key] = value  # type: ignore[assignment]
        return value  # type: ignore[return-value]

    def spot(self, day: date = DAY) -> float:
        row = self.raw(PAPER, day)
        assert row is not None, f"{PAPER} sem linha à vista em {day}"
        return float(row["close_brl"])  # type: ignore[arg-type]

    def forward(self, day: date = DAY, maturity: date = MATURITY) -> float | None:
        rows = self.con.execute(
            "select forward from read_parquet(?) where refdate = ? and underlying = ?"
            "  and maturity = ?",
            [TERM, day, PAPER, maturity],
        ).fetchall()
        return None if not rows or rows[0][0] is None else float(rows[0][0]) / 100.0

    def straddle_strike(self, day: date = DAY, maturity: date = MATURITY) -> int | None:
        rows = self.con.execute(
            "select straddle_strike from read_parquet(?) where refdate = ?"
            "  and underlying = ? and maturity = ?",
            [TERM, day, PAPER, maturity],
        ).fetchall()
        return None if not rows or rows[0][0] is None else int(rows[0][0])


# --------------------------------------------------------------------------- #
# Montagem simétrica: motor × structure_eval
# --------------------------------------------------------------------------- #


def evaluate_payload(service: QueryService, pairs: list[tuple[str, str, str, int]],
                     day: date = DAY) -> object:
    """`structure_eval` (mesma ponte do `/api/structure`) para as pernas dadas."""
    legs = [
        {"kind": kind, "ticker": ticker, "side": side, "quantity": qty}
        for kind, ticker, side, qty in pairs
    ]
    return service.structure_eval(legs, underlying=PAPER, date=day, scenarios=False)


def spec_from(ev: object, label: str) -> PositionSpec:
    """`PositionSpec` a partir do eco resolvido do `structure_eval`."""
    result = ev.result  # type: ignore[attr-defined]
    legs = tuple(
        LegSpec(
            ticker=leg.ticker,
            kind=leg.kind,
            side=leg.side,
            qty=leg.quantity,
            quote_factor=1,
            maturity=leg.maturity,
            style=leg.style,
            option_side=leg.option_side,
            strike_brl=leg.strike_brl,
        )
        for leg in result.legs
    )
    return PositionSpec(legs=legs, underlying=ev.underlying, session=DAY, label=label)  # type: ignore[attr-defined]


def path_from(ev: object, sessions: tuple[date, ...] | None = None) -> PositionPath:
    """Trilha de uma sessão com as mesmas marcas que o `structure_eval` usou."""
    result = ev.result  # type: ignore[attr-defined]
    sessions = sessions or (DAY,)
    legs = tuple(
        LegPath(
            ticker=leg.ticker,
            points=(
                LegPoint(
                    session=sessions[0],
                    close_brl=leg.price_brl,
                    iv_pct=leg.iv_pct,
                    delta=leg.delta,
                    t=result.t,
                ),
            ),
        )
        for leg in result.legs
        if leg.kind == "option"
    )
    return PositionPath(sessions=sessions, spot_brl=(result.spot_brl,), legs=legs)


def structure_legs(ev: object) -> list[structure.StructureLeg]:
    """`StructureLeg` (tipo público de `derive/structure.py`) a partir do eco."""
    result = ev.result  # type: ignore[attr-defined]
    return [
        structure.StructureLeg(
            kind=leg.kind,
            ticker=leg.ticker,
            side=leg.side,
            quantity=leg.quantity,
            price_brl=leg.price_brl,
            price_low_brl=leg.price_low_brl,
            price_high_brl=leg.price_high_brl,
            is_liquid=leg.is_liquid,
            option_side=leg.option_side,
            style=leg.style,
            strike_brl=leg.strike_brl,
            iv_pct=leg.iv_pct,
            delta=leg.delta,
            gamma=leg.gamma,
            theta_brl=leg.theta_brl,
            vega_brl=leg.vega_brl,
            maturity=leg.maturity,
            iv_fwd_sensitivity_pts=leg.iv_fwd_sensitivity_pts,
            flags=list(leg.flags),
        )
        for leg in result.legs
    ]


FORMS: list[tuple[str, list[tuple[str, str, str, int]]]] = [
    ("coberta", [("stock", "PETR4", "long", 100), ("option", "PETRL44", "short", 100)]),
    ("put caixa", [("option", "PETRX42", "short", 100)]),
    ("trava de alta", [("option", "PETRL447", "long", 100), ("option", "PETRL44", "short", 100)]),
    ("trava de baixa", [("option", "PETRX44", "long", 100), ("option", "PETRX42", "short", 100)]),
    ("straddle", [("option", "PETRL44", "long", 100), ("option", "PETRX44", "long", 100)]),
]


def prove_payoff(service: QueryService) -> dict[str, object]:
    """Payoff no vencimento: motor × `structure.evaluate`, ponto a ponto."""
    title(f"1) PAYOFF NO VENCIMENTO — {PAPER} {DAY} / {MATURITY}")
    summary: dict[str, object] = {}
    for name, pairs in FORMS:
        ev = evaluate_payload(service, pairs)
        result = ev.result
        spec = spec_from(ev, name)
        path = path_from(ev)
        legs = structure_legs(ev)
        premium = result.net_premium_brl

        # prêmio líquido: o motor soma na ordem das pernas, igual ao structure
        entry_premium = pnl_at_expiry(spec, path, result.spot_brl).net_premium_brl
        check(
            f"{name}: prêmio líquido do motor == structure_eval",
            entry_premium == premium,
            f"motor {entry_premium!r} × structure {premium!r}",
        )

        # (a) todos os pontos publicados do payoff
        worst = 0.0
        worst_spot = None
        mismatches = 0
        for point in result.payoff:
            got = pnl_at_expiry(spec, path, point.spot_brl).pnl_brl
            diff = abs(got - point.pnl_brl)
            if diff > worst:
                worst, worst_spot = diff, point.spot_brl
            if diff != 0.0:
                mismatches += 1
        check(
            f"{name}: {len(result.payoff)} pontos do payoff, diferença 0.0",
            mismatches == 0,
            f"pior {worst!r}" + (f" em s={worst_spot}" if worst_spot else ""),
        )

        # (b) s = 0, kinks e acima do último strike
        kinks = sorted(
            {leg.strike_brl for leg in result.legs if leg.kind == "option" and leg.strike_brl}
        )
        spots = [0.0, *kinks, max(kinks) + 10.0]
        table: list[tuple[float, float, float, float]] = []
        for spot in spots:
            got = pnl_at_expiry(spec, path, spot).pnl_brl
            published = next(
                (point.pnl_brl for point in result.payoff if point.spot_brl == spot), None
            )
            if published is not None:
                reference = published
                origin = "payoff"
            else:
                # `evaluate` só publica payoff em [0,6·S, 1,4·S]; fora dele a
                # referência é a própria `_pnl` do módulo (a expressão que o
                # `evaluate` usa internamente para montar o payoff).
                reference = structure._pnl(legs, premium, spot)
                origin = "pnl"
            diff = got - reference
            table.append((spot, reference, got, diff))
            check(
                f"{name}: s = {spot:.2f} ({origin}) diferença 0.0",
                diff == 0.0,
                f"referência {reference!r} × motor {got!r}",
            )

        # (c) acima do último strike pela grade pública deslocada: `evaluate` com
        # `spot_brl = T` publica um ponto exatamente em T (o meio da grade base).
        target = max(kinks) + 10.0
        shifted = structure.evaluate(
            legs,
            spot_brl=target,
            forward_brl=result.forward_brl,
            df=result.df,
            t=result.t,
            maturity=MATURITY,
            scenarios=False,
        )
        point = min(shifted.payoff, key=lambda item: abs(item.spot_brl - target))
        got = pnl_at_expiry(spec, path, point.spot_brl).pnl_brl
        check(
            f"{name}: grade pública em s = {point.spot_brl:.6f} (> último strike) "
            "diferença 0.0",
            got - point.pnl_brl == 0.0,
            f"payoff {point.pnl_brl!r} × motor {got!r}",
        )

        # (d) breakevens publicados: o motor tem de dar 0 neles.
        # A raiz é achada por interpolação linear de floats de ordem milhares, então
        # `terminal(raiz) − prêmio` carrega o resíduo do arredondamento DA RAIZ
        # (~1e-13), não do payoff — que já bateu em 0.0 em todos os pontos. O limite
        # aqui é `1e-9 × |prêmio|`, e o resíduo medido vai para a saída.
        for breakeven in result.breakeven_brl:
            got = pnl_at_expiry(spec, path, breakeven).pnl_brl
            scale = max(1.0, abs(premium))
            check(
                f"{name}: breakeven {breakeven:.6f} → motor ~0 (resíduo de float da raiz)",
                abs(got) <= 1e-9 * scale,
                f"motor {got!r} (resíduo {abs(got):.3e}, prêmio {premium:.2f})",
            )

        print(f"\n  {name}: spot {result.spot_brl:.2f}, prêmio líquido {premium:.2f}, "
              f"flags {result.flags}")
        print("    spot        structure_eval         motor            diff")
        for spot, reference, got, diff in table:
            print(f"    {spot:>10.4f}  {reference:>20.10f}  {got:>16.10f}  {diff:>4.1e}")
        summary[name] = {
            "premium_brl": premium,
            "points": len(result.payoff),
            "breakevens": list(result.breakeven_brl),
            "max_loss_brl": result.max_loss_brl,
            "max_gain_brl": result.max_gain_brl,
            "cost_total_brl": None if ev.cost is None else ev.cost.total_brl,
            "cost_premium_brl": None if ev.cost is None else ev.cost.premium_brl,
            "spot_brl": result.spot_brl,
            "spec": spec,
            "eval": ev,
        }
    return summary


# --------------------------------------------------------------------------- #
# 1b) Números de referência do AGENTS (PETR4, 19/11/2026)
# --------------------------------------------------------------------------- #


REFERENCE_19NOV: list[tuple[str, list[tuple[str, str, str, int]], dict[str, float]]] = [
    (
        "coberta",
        [("stock", "PETR4", "long", 100), ("option", "PETRL44", "short", 100)],
        {"net_premium_brl": 4109.00, "breakeven_brl": 41.09, "max_loss_brl": 4109.0,
         "max_gain_brl": 207.0},
    ),
    (
        "put caixa",
        [("option", "PETRX42", "short", 100)],
        {"net_premium_brl": -72.00, "breakeven_brl": 40.19, "max_loss_brl": 4019.0,
         "max_gain_brl": 72.0},
    ),
    (
        "trava de alta",
        [("option", "PETRL447", "long", 100), ("option", "PETRL44", "short", 100)],
        {"net_premium_brl": 35.00, "breakeven_brl": 42.76, "max_loss_brl": 35.0,
         "max_gain_brl": 40.0},
    ),
    (
        "trava de baixa",
        [("option", "PETRX14", "long", 100), ("option", "PETRX42", "short", 100)],
        {"net_premium_brl": 99.00, "breakeven_brl": 42.42, "max_loss_brl": 99.0,
         "max_gain_brl": 151.0},
    ),
    (
        "straddle",
        [("option", "PETRL44", "long", 100), ("option", "PETRX44", "long", 100)],
        {"net_premium_brl": 315.00, "breakeven_brl": 40.01, "max_loss_brl": 315.0},
    ),
]


def prove_reference_19nov(service: QueryService) -> None:
    """As 5 formas de 19/11 do AGENTS: os números documentados reproduzem?

    É a mesma estrutura de pernas que a F4 avaliou; serve para provar que o motor e
    o `structure_eval` falam a mesma língua de **número documentado**, e não só a de
    um teste feito hoje. O payoff não depende do `model_version` (só de preço,
    strike e quantidade), então a sessão em modelo 8 não contamina nada.
    """
    title("1b) NÚMEROS DE REFERÊNCIA DO AGENTS — PETR4 19/11/2026")
    day = date(2026, 11, 19)
    for name, pairs, expected in REFERENCE_19NOV:
        ev = evaluate_payload(service, pairs, day=day)
        result = ev.result
        got = {
            "net_premium_brl": result.net_premium_brl,
            "breakeven_brl": result.breakeven_brl[0] if result.breakeven_brl else None,
            "max_loss_brl": result.max_loss_brl,
            "max_gain_brl": result.max_gain_brl,
        }
        print(f"\n  {name}: spot {result.spot_brl:.2f} | prêmio {got['net_premium_brl']:.2f} | "
              f"breakeven {got['breakeven_brl']} | perda {got['max_loss_brl']} | "
              f"ganho {got['max_gain_brl']}")
        for key, value in expected.items():
            actual = got[key]
            ok = actual is not None and round(float(actual), 2) == value
            check(f"19/11 {name}: {key} = {value}", ok, f"medido {actual!r}")

        # e o motor no mesmo payoff
        spec = spec_from(ev, name)
        path = path_from(ev)
        mismatches = sum(
            1
            for point in result.payoff
            if pnl_at_expiry(spec, path, point.spot_brl).pnl_brl != point.pnl_brl
        )
        check(f"19/11 {name}: motor × payoff, {len(result.payoff)} pontos, diferença 0.0",
              mismatches == 0, f"{mismatches} divergência(s)")


# --------------------------------------------------------------------------- #
# Custo (Fase C) de uma travessia
# --------------------------------------------------------------------------- #

def one_way_cost(lake: Lake, tickers: list[tuple[str, str, int]], day: date,
                 config: object) -> object:
    """`one_way_total_brl` do `round_trip_cost` — **uma** travessia por chamada."""
    legs = []
    for ticker, side, qty in tickers:
        row = lake.raw(ticker, day)
        series = lake.series(ticker, day)
        assert row is not None, f"{ticker} sem linha em {day}"
        legs.append(
            CostInput(
                ticker=ticker,
                side=side,
                quantity=qty,
                kind="stock" if row["tpmerc"] in ("010", "020") else "option",
                price_brl=float(row["close_brl"]),  # type: ignore[arg-type]
                bid_brl=row["bid_brl"],  # type: ignore[arg-type]
                ask_brl=row["ask_brl"],  # type: ignore[arg-type]
                volume_brl=row["volume_brl"],  # type: ignore[arg-type]
                quote_factor=int(row["quote_factor"]),  # type: ignore[arg-type]
            )
        )
        assert series is not None or legs[-1].kind == "stock"
    return round_trip_cost(legs, config)  # type: ignore[arg-type]


def prove_hand_position(lake: Lake, config: object) -> tuple[object, object]:
    """Posição estática: 100 PETRL44 compradas em 30/11, marcadas em 01/12."""
    title("2) POSIÇÃO ESTÁTICA REPRODUZIDA À MÃO — 100 PETRL44 (30/11 → 01/12)")
    entry_series = lake.series("PETRL44", PREV)
    exit_series = lake.series("PETRL44", DAY)
    assert entry_series is not None and exit_series is not None
    entry = float(entry_series["close_brl"])  # type: ignore[arg-type]
    exit_ = float(exit_series["close_brl"])  # type: ignore[arg-type]
    spot_entry, spot_exit = lake.spot(PREV), lake.spot(DAY)

    spec = PositionSpec(
        legs=(
            LegSpec(
                ticker="PETRL44",
                kind="option",
                side="long",
                qty=100,
                quote_factor=1,
                maturity=MATURITY,
                style="E",
                option_side="C",
                strike_brl=43.16,
            ),
        ),
        underlying=PAPER,
        session=PREV,
        label="PETR4 2026-11-30 long PETRL44",
    )
    path = PositionPath(
        sessions=(PREV, DAY),
        spot_brl=(spot_entry, spot_exit),
        legs=(
            LegPath(
                ticker="PETRL44",
                points=(
                    LegPoint(PREV, entry, entry_series["iv_pct"], entry_series["delta"],
                             entry_series["t"]),  # type: ignore[arg-type]
                    LegPoint(DAY, exit_, exit_series["iv_pct"], exit_series["delta"],
                             exit_series["t"]),  # type: ignore[arg-type]
                ),
            ),
        ),
    )

    cost_in = one_way_cost(lake, [("PETRL44", "long", 100)], PREV, config)
    cost_out = one_way_cost(lake, [("PETRL44", "long", 100)], DAY, config)
    pnl = daily_pnl(
        spec, path,
        float(cost_in.one_way_total_brl),  # type: ignore[arg-type]
        float(cost_out.one_way_total_brl),  # type: ignore[arg-type]
    )

    premium_paid = 100 * entry
    mark_exit = 100 * exit_
    gross_hand = mark_exit - premium_paid
    net_hand = gross_hand - float(cost_in.one_way_total_brl) - float(cost_out.one_way_total_brl)  # type: ignore[arg-type]

    print(f"  entrada 30/11: fechamento PETRL44 {entry:.2f} × 100 = R$ {premium_paid:.2f}")
    print(f"  marca  01/12: fechamento PETRL44 {exit_:.2f} × 100 = R$ {mark_exit:.2f}")
    print(f"  variação bruta = {mark_exit:.2f} − {premium_paid:.2f} = R$ {gross_hand:.2f}")
    print("  custo de UMA travessia (campos do `LegCost`, que é por travessia):")
    for label, cost in (("entrada 30/11", cost_in), ("saída 01/12", cost_out)):
        leg = cost.legs[0]  # type: ignore[attr-defined]
        print(f"    {label}: notional R$ {leg.notional_brl:.2f} | preço "
              f"R$ {leg.price_brl:.2f} × {leg.quantity} | quote_factor {leg.quote_factor}")
        print(f"      negociação  0,037%  = R$ {leg.emolumentos_negociacao_brl:.10f}")
        print(f"      liquidação  0,0275% = R$ {leg.emolumentos_liquidacao_brl:.10f}")
        print(f"      registro    0,0695% = R$ {leg.registro_brl:.10f}")
        print(f"      corretagem          = R$ {leg.corretagem_brl:.10f}")
        print(f"      spread/2 × qty      = R$ {leg.spread_half_brl:.10f}")
        print(f"      slippage    0,050%  = R$ {leg.slippage_brl:.10f}")
        print(f"      travessia           = R$ {leg.crossing_total_brl:.10f}")
        check(f"{label}: soma dos componentes == travessia",
              leg.crossing_total_brl == cost.one_way_total_brl,
              f"{leg.crossing_total_brl!r} × {cost.one_way_total_brl!r}")
    print(f"  líquido = {gross_hand:.2f} − {cost_in.one_way_total_brl:.10f} − "
          f"{cost_out.one_way_total_brl:.10f} = R$ {net_hand:.10f}")

    check("mão: P&L bruto == motor", pnl.gross_total_brl == gross_hand,
          f"mão {gross_hand!r} × motor {pnl.gross_total_brl!r}")
    check("mão: P&L líquido == motor", pnl.net_total_brl == net_hand,
          f"mão {net_hand!r} × motor {pnl.net_total_brl!r}")
    check("motor: dia de entrada tem P&L bruto 0",
          pnl.rows[0].gross_pnl_brl == 0.0, f"{pnl.rows[0].gross_pnl_brl!r}")
    check("motor: custo da entrada na 1ª sessão e da saída na última",
          pnl.rows[0].cost_brl == cost_in.one_way_total_brl
          and pnl.rows[1].cost_brl == cost_out.one_way_total_brl,
          f"{pnl.rows[0].cost_brl!r} / {pnl.rows[1].cost_brl!r}")
    print("\n  bruto × líquido lado a lado:")
    print(f"    bruto R$ {pnl.gross_total_brl:>12.4f} | custo R$ "
          f"{float(cost_in.one_way_total_brl) + float(cost_out.one_way_total_brl):>10.4f} | "
          f"líquido R$ {pnl.net_total_brl:>12.4f}")
    print(f"  flags: {pnl.flags}")

    # hedge de delta (custo zero declarado): shares = −Σ sign×qty×Δ no fechamento
    hedged = daily_pnl(
        spec, path,
        float(cost_in.one_way_total_brl),  # type: ignore[arg-type]
        float(cost_out.one_way_total_brl),  # type: ignore[arg-type]
        hedge_delta=True,
    )
    delta_entry = 100 * float(entry_series["delta"])  # type: ignore[arg-type]
    hand_hedge = -delta_entry * (spot_exit - spot_entry)
    print("\n  hedge de delta (rebalanceado no fechamento, custo zero declarado):")
    print(f"    Δ da posição em 30/11 = 100 × {entry_series['delta']!r} = {delta_entry!r} ações")
    print(f"    hedge (ações) = {hedged.rows[0].hedge_shares!r} → P&L do hedge em 01/12 = "
          f"{hedged.rows[1].hedge_pnl_brl!r}")
    print(f"    à mão: −{delta_entry!r} × ({spot_exit!r} − {spot_entry!r}) = {hand_hedge!r}")
    print(f"    bruto com hedge R$ {hedged.gross_total_brl:.10f} (sem: "
          f"R$ {pnl.gross_total_brl:.10f}) | modo {hedged.hedge_mode!r} | "
          f"custo do hedge {hedged.hedge_cost_brl!r}")
    check("hedge: ações = −Δ da posição", hedged.rows[0].hedge_shares == -delta_entry,
          f"{hedged.rows[0].hedge_shares!r}")
    check("hedge: P&L do hedge bate a conta à mão",
          hedged.rows[1].hedge_pnl_brl == hand_hedge, f"{hedged.rows[1].hedge_pnl_brl!r}")
    check("hedge: bruto = marca + hedge, custo do hedge 0 declarado",
          hedged.gross_total_brl == pnl.gross_total_brl + hand_hedge
          and hedged.hedge_cost_brl == 0.0,
          f"{hedged.gross_total_brl!r}")
    return spec, pnl


def prove_stale_leg(lake: Lake) -> object:
    """Perna sem negócio no meio da janela: PETRA543 em 30/11."""
    title("3) PERNA SEM NEGÓCIO — PETRA543 (K 53,19, 15/01/2027) em 30/11")
    series = lake.series("PETRA543", DAY)
    assert series is not None
    points = []
    for session in WINDOW:
        row = lake.series("PETRA543", session)
        points.append(
            LegPoint(
                session=session,
                close_brl=None if row is None else float(row["close_brl"]),  # type: ignore[arg-type]
                iv_pct=None if row is None else row["iv_pct"],  # type: ignore[arg-type]
                delta=None if row is None else row["delta"],  # type: ignore[arg-type]
                t=None if row is None else row["t"],  # type: ignore[arg-type]
            )
        )
    spec = PositionSpec(
        legs=(
            LegSpec(
                ticker="PETRA543",
                kind="option",
                side="long",
                qty=100,
                quote_factor=1,
                maturity=series["maturity"],  # type: ignore[arg-type]
                style=str(series["style"]),  # type: ignore[arg-type]
                option_side=str(series["side"]),  # type: ignore[arg-type]
                strike_brl=float(series["strike_brl"]),  # type: ignore[arg-type]
            ),
        ),
        underlying=PAPER,
        session=WINDOW[0],
        label="PETR4 2026-11-25 long PETRA543",
    )
    path = PositionPath(
        sessions=WINDOW,
        spot_brl=tuple(lake.spot(session) for session in WINDOW),
        legs=(LegPath(ticker="PETRA543", points=tuple(points)),),
    )
    pnl = daily_pnl(spec, path)  # sem custo: `cost_missing` explícito

    print("    sessão      marca     bruto    flags")
    for row in pnl.rows:
        print(f"    {row.session}  {row.mark_brl:7.4f}  {row.gross_pnl_brl:8.4f}  "
              f"{list(row.flags)}")
    stale = [row for row in pnl.rows if "mark_stale" in row.flags]
    check("exatamente uma sessão com mark_stale", len(stale) == 1,
          f"{[row.session.isoformat() for row in stale]}")
    check("sessão sem negócio marcada pela última marca (61¢ × 100 = R$ 61,00), não zero",
          len(stale) == 1 and stale[0].mark_brl == 61.0,
          f"{None if not stale else stale[0].mark_brl!r}")
    check("sessão sem negócio não gera salto de P&L",
          len(stale) == 1 and stale[0].gross_pnl_brl == 0.0,
          f"{None if not stale else stale[0].gross_pnl_brl!r}")
    check("marca da sessão seguinte volta a ser o fechamento (55¢ × 100)",
          pnl.rows[-1].mark_brl == 100 * 0.55, f"{pnl.rows[-1].mark_brl!r}")
    check("sem custo → líquido None + cost_missing (nunca bruto disfarçado)",
          pnl.net_total_brl is None and "cost_missing" in pnl.flags,
          f"{pnl.net_total_brl!r} {pnl.flags}")
    print(f"  P&L bruto da janela: R$ {pnl.gross_total_brl:.4f} "
          f"(marca final 0,55 − inicial 0,60)×100 = R$ "
          f"{(0.55 - 0.60) * 100:.2f}")
    return pnl


# --------------------------------------------------------------------------- #
# Break-even em pontos de vol
# --------------------------------------------------------------------------- #


def prove_expiry_settlement(lake: Lake) -> None:
    """Sessão depois do vencimento: liquida pelo intrínseco, não pela última marca.

    PETRW439W4 (put K 43,91) vence em 27/11; em 30/11 a série já não existe. O motor
    marca 30/11 pelo intrínseco no spot de 27/11 (`settled_at_expiry`), que **não** é
    o último fechamento da série — é isso que impede a posição de virar zero ou de
    carregar valor de tempo de um contrato que não existe mais.
    """
    title("3b) SESSÃO DEPOIS DO VENCIMENTO — PETRW439W4 (put K 43,91, 27/11)")
    sessions = (date(2026, 11, 26), date(2026, 11, 27), date(2026, 11, 30))
    series_day1 = lake.series("PETRW439W4", sessions[0])
    series_day2 = lake.series("PETRW439W4", sessions[1])
    assert series_day1 is not None and series_day2 is not None
    spot_maturity = lake.spot(sessions[1])
    strike = float(series_day2["strike_brl"])  # type: ignore[arg-type]
    intrinsic = max(strike - spot_maturity, 0.0)

    spec = PositionSpec(
        legs=(
            LegSpec(
                ticker="PETRW439W4",
                kind="option",
                side="long",
                qty=100,
                quote_factor=1,
                maturity=sessions[1],
                style=str(series_day2["style"]),  # type: ignore[arg-type]
                option_side="P",
                strike_brl=strike,
            ),
        ),
        underlying=PAPER,
        session=sessions[0],
        label="PETR4 2026-11-26 long PETRW439W4",
    )
    path = PositionPath(
        sessions=sessions,
        spot_brl=tuple(lake.spot(session) for session in sessions),
        legs=(
            LegPath(
                ticker="PETRW439W4",
                points=(
                    LegPoint(sessions[0], float(series_day1["close_brl"]),  # type: ignore[arg-type]
                             series_day1["iv_pct"], series_day1["delta"],
                             series_day1["t"]),  # type: ignore[arg-type]
                    LegPoint(sessions[1], float(series_day2["close_brl"]),  # type: ignore[arg-type]
                             series_day2["iv_pct"], series_day2["delta"],
                             series_day2["t"]),  # type: ignore[arg-type]
                    LegPoint(sessions[2], None),
                ),
            ),
        ),
    )
    pnl = daily_pnl(spec, path)
    print("    sessão      marca     bruto    flags")
    for row in pnl.rows:
        print(f"    {row.session}  {row.mark_brl:8.4f}  {row.gross_pnl_brl:8.4f}  "
              f"{list(row.flags)}")
    settled = pnl.rows[-1]
    print(f"  intrínseco em 27/11 = max({strike:.2f} − {spot_maturity:.2f}, 0) × 100 = "
          f"R$ {intrinsic * 100:.2f} (último fechamento da série: "
          f"{float(series_day2['close_brl']) * 100:.2f})")  # type: ignore[arg-type]
    check("sessão pós-vencimento marcada pelo intrínseco",
          settled.mark_brl == intrinsic * 100, f"{settled.mark_brl!r}")
    check("sessão pós-vencimento levanta settled_at_expiry (não mark_stale)",
          "settled_at_expiry" in settled.flags and "mark_stale" not in settled.flags,
          f"{settled.flags}")


# --------------------------------------------------------------------------- #
# Break-even em pontos de vol
# --------------------------------------------------------------------------- #

def prove_breakeven(summary: dict[str, object]) -> None:
    """Maior e menor prêmio de opção do dia: quantos vol points o custo consome."""
    title("5) BREAK-EVEN EM PONTOS DE VOL (maior e menor prêmio do dia)")
    ranked = sorted(
        summary.items(),
        key=lambda item: item[1]["cost_premium_brl"] or 0.0,  # type: ignore[index]
    )
    for name, item in (ranked[0], ranked[-1]):
        ev = item["eval"]  # type: ignore[index]
        spec = item["spec"]  # type: ignore[index]
        vega_by_ticker = {leg.ticker: leg.vega_brl for leg in ev.result.legs
                          if leg.kind == "option"}
        position_vega = position_vega_brl(spec, vega_by_ticker)
        cost = ev.cost.total_brl
        be = cost_breakeven_vol_points(cost, position_vega, 1)
        print(f"\n  {name}: prêmio de opção R$ {item['cost_premium_brl']:.2f}, "  # type: ignore[index]
              f"custo ida e volta R$ {cost:.4f}")
        for leg in ev.result.legs:
            if leg.kind != "option":
                continue
            print(f"    {leg.ticker:9s} Δ {leg.delta!r:>12} ν {leg.vega_brl!r} "
                  f"× {leg.quantity} × {'+1' if leg.side == 'long' else '−1'}")
        print(f"    vega da posição = R$ {position_vega!r} por ponto de vol")
        print(f"    pontos = {cost:.10f} / |{position_vega!r}| = {be.points!r}")
        check(f"{name}: break-even em vol calculado", be.points is not None,
              f"{be.points!r} flags {be.flags}")
        if be.points is not None:
            check(
                f"{name}: conta à mão do break-even",
                be.points == cost / abs(position_vega),  # type: ignore[operator]
                f"{be.points!r}",
            )


# --------------------------------------------------------------------------- #
# Baselines canônicas
# --------------------------------------------------------------------------- #


def quotes_for(lake: Lake, maturity: date = MATURITY) -> list[StrikeQuote]:
    """Todas as séries do vencimento com IV/Δ → `StrikeQuote` (regra ATM)."""
    rows = lake.con.execute(
        "select ticker, side, strike, mid, iv, delta, style, quote_factor"
        " from read_parquet(?) where refdate = ? and maturity = ?"
        "   and ticker like 'PETR%' order by strike, side",
        [SERIES, DAY, maturity],
    ).fetchall()
    quotes = []
    for ticker, side, strike, mid, iv, delta, style, factor in rows:
        quotes.append(
            StrikeQuote(
                ticker=str(ticker),
                side=str(side),
                strike_brl=strike / 100.0,
                close_brl=mid / 100.0,
                iv_pct=None if iv is None else float(iv),
                delta=None if delta is None else float(delta),
                style=None if style is None else str(style),
                quote_factor=int(factor) if factor else 1,
            )
        )
    return quotes


def chain_rows(service: QueryService, maturity: date = MATURITY) -> list[object]:
    """Linhas do `chain` público para o `_atm_row` (paginação até o total)."""
    rows: list[object] = []
    offset = 0
    while True:
        result = service.chain(
            PAPER,
            expiry=maturity,
            date=DAY,
            delta_range=None,
            liquidity="all",
            max_rows=60,
            offset=offset,
            include_without_delta=True,
            sort="strike",
        )
        rows.extend(result.rows)
        if len(rows) >= result.total or not result.rows:
            break
        offset += len(result.rows)
    return rows


def prove_baselines(lake: Lake, service: QueryService) -> None:
    title("6) BASELINES CANÔNICAS — PETR4 01/12, vencimento 18/12")
    quotes = quotes_for(lake)
    forward = lake.forward()
    spot = lake.spot()
    anchor = forward if forward is not None else spot
    with_iv = sum(1 for quote in quotes if quote.iv_pct is not None and quote.delta is not None)
    print(f"  forward do vencimento (metrics_term): {forward!r} | spot: {spot} | "
          f"âncora do desempate: {anchor!r}")
    print(f"  séries com IV/Δ no vencimento: {with_iv} de {len(quotes)}")

    # regra do ATM conferida contra o `_atm_row` do QueryService (mesma chave)
    rows = chain_rows(service)
    expected = _atm_row(rows, forward)  # type: ignore[arg-type]
    got_leg = atm_leg(quotes, reference_brl=forward)
    pair = atm_straddle(quotes, reference_brl=forward)
    check(
        "atm_leg == QueryService._atm_row (ticker)",
        expected is not None and got_leg is not None and expected.ticker == got_leg.ticker,
        f"_atm_row {None if expected is None else expected.ticker} × motor "
        f"{None if got_leg is None else got_leg.ticker}",
    )
    print(f"\n  _atm_row (|Δ| mais perto de 0,5, qualquer lado): "
          f"{None if expected is None else (expected.ticker, expected.strike_brl, expected.delta)}")
    print(f"  atm_leg  (motor): "
          f"{None if got_leg is None else (got_leg.ticker, got_leg.strike_brl, got_leg.delta)}")
    assert pair is not None
    call, put = pair
    check(
        "straddle ATM exige call+put no mesmo strike",
        call.strike_brl == put.strike_brl,
        f"{call.strike_brl} / {put.strike_brl}",
    )
    print(f"  atm_straddle (motor): K {call.strike_brl:.2f} → {call.ticker} "
          f"(Δ {call.delta:.6f}) + {put.ticker} (Δ {put.delta:.6f})")
    print(f"  (o `metrics_term.straddle_strike` do pipeline é {lake.straddle_strike()}: "
          "regra DIFERENTE — strike mais perto do forward, para o expected move; "
          "o motor usa |Δ|≈0,5, a regra do `_atm_row`)")

    for family, builder in BASELINES.items():
        spec = builder(PAPER, DAY, MATURITY, quotes, qty=100, reference_brl=forward)
        legs = ", ".join(
            f"{leg.side}:{leg.ticker}"
            + (f" K {leg.strike_brl:.2f}" if leg.strike_brl else "")
            for leg in spec.legs
        )
        print(f"\n  {family}: {len(spec.legs)} perna(s) — {legs}")
        print(f"    label: {spec.label}")

    straddle = baseline_short_straddle(PAPER, DAY, MATURITY, quotes, qty=100,
                                       reference_brl=forward)
    prices = {}
    volumes: dict[str, float | None] = {}
    for leg in straddle.legs:
        series = lake.series(leg.ticker)
        raw = lake.raw(leg.ticker)
        assert series is not None and raw is not None
        prices[leg.ticker] = float(series["close_brl"])  # type: ignore[arg-type]
        volumes[leg.ticker] = raw["volume_brl"]  # type: ignore[assignment]
    cap = capacity(straddle, prices, volumes)
    print(f"\n  capacidade do straddle vendido: {cap.ratio!r}× "
          f"(limitada por {cap.limiting_ticker}) — proxy volume/financeiro")
    for row in cap.legs:
        print(f"    {row.ticker:9s} notional R$ {row.notional_brl:,.2f} | "
              f"volume R$ {row.volume_brl:,.2f} | ratio {row.ratio:.2f}×")
    check("capacidade calculada para as duas pernas", cap.ratio is not None and
          len(cap.legs) == 2, f"{cap.ratio!r} {cap.flags}")


# --------------------------------------------------------------------------- #
# Painel de métricas
# --------------------------------------------------------------------------- #


def prove_panel(static_pnl: object, stale_pnl: object, lake: Lake, config: object) -> None:
    title("6b) PAINEL (API de métricas) — 3 trades, amostra curta declarada")
    covered_spec = PositionSpec(
        legs=(
            LegSpec(ticker="PETR4", kind="stock", side="long", qty=100),
            LegSpec(
                ticker="PETRL44",
                kind="option",
                side="short",
                qty=100,
                quote_factor=1,
                maturity=MATURITY,
                style="E",
                option_side="C",
                strike_brl=43.16,
            ),
        ),
        underlying=PAPER,
        session=PREV,
        label="PETR4 2026-11-30 covered_call K 43.16",
    )
    entry = lake.series("PETRL44", PREV)
    exit_ = lake.series("PETRL44", DAY)
    assert entry is not None and exit_ is not None
    covered_path = PositionPath(
        sessions=(PREV, DAY),
        spot_brl=(lake.spot(PREV), lake.spot(DAY)),
        legs=(
            LegPath(
                ticker="PETRL44",
                points=(
                    LegPoint(PREV, float(entry["close_brl"]), entry["iv_pct"], entry["delta"],
                             entry["t"]),  # type: ignore[arg-type]
                    LegPoint(DAY, float(exit_["close_brl"]), exit_["iv_pct"], exit_["delta"],
                             exit_["t"]),  # type: ignore[arg-type]
                ),
            ),
        ),
    )
    cost_in = one_way_cost(lake, [("PETR4", "long", 100), ("PETRL44", "short", 100)], PREV, config)
    cost_out = one_way_cost(lake, [("PETR4", "long", 100), ("PETRL44", "short", 100)], DAY, config)
    covered = daily_pnl(
        covered_spec, covered_path,
        float(cost_in.one_way_total_brl),  # type: ignore[arg-type]
        float(cost_out.one_way_total_brl),  # type: ignore[arg-type]
    )

    trades = [
        static_pnl.as_trade_series(),  # type: ignore[attr-defined]
        covered.as_trade_series(),
        stale_pnl.as_trade_series(),  # type: ignore[attr-defined]
    ]
    panel = metrics(trades, capital_brl=10_000.0)
    print(f"  n_trades {panel.n_trades} | n_days {panel.n_days} | "
          f"P&L por trade {panel.net_pnl_by_trade_brl}")
    print(f"  total líquido {panel.net_total_brl!r} | Sharpe {panel.sharpe_annualized!r} | "
          f"dd máx {panel.max_drawdown_brl!r} ({panel.max_drawdown_pct!r}% de 10.000) | "
          f"P5 {panel.p5_trade_brl!r} | acerto {panel.hit_rate!r}")
    print(f"  turnover {panel.turnover_brl!r} | capacidade {panel.capacity_ratio!r} | "
          f"flags {panel.flags}")
    check("painel: P&L por trade inclui o trade sem custo como None",
          panel.net_pnl_by_trade_brl[2] is None,
          f"{panel.net_pnl_by_trade_brl}")
    check("painel: total líquido None quando um trade não tem líquido",
          panel.net_total_brl is None, f"{panel.net_total_brl!r}")
    check("painel: amostra curta declarada", "sample_short" in panel.flags, f"{panel.flags}")
    empty = metrics([])
    check("painel vazio: None + no_trades (nada inventado)",
          empty.net_total_brl is None and empty.flags == ("no_trades",), f"{empty.flags}")


# --------------------------------------------------------------------------- #
# Custo: bruto × líquido por forma
# --------------------------------------------------------------------------- #


def prove_cost_side_by_side(summary: dict[str, object]) -> None:
    title("4) CUSTO (Fase C): BRUTO × LÍQUIDO POR FORMA, no spot da sessão")
    print("    forma            bruto@spot      total RT      líquido@spot   flags")
    for name, item in summary.items():
        ev = item["eval"]  # type: ignore[index]
        result = ev.result
        total = None if ev.cost is None else ev.cost.total_brl
        spot = result.spot_brl
        gross = next(
            (point.pnl_brl for point in result.payoff if point.spot_brl == spot), None
        )
        if gross is None:
            spec = item["spec"]  # type: ignore[index]
            path = path_from(ev)
            gross = pnl_at_expiry(spec, path, spot).pnl_brl
        net = None if gross is None or total is None else gross - total
        flags = [] if ev.cost is None else ev.cost.flags
        print(f"    {name:14s} {gross:>12.4f}  {total!r:>12}  {net!r:>14}  {flags}")


# --------------------------------------------------------------------------- #
# Forma inválida: falha explícita
# --------------------------------------------------------------------------- #


def prove_failures(lake: Lake) -> None:
    """Erro de forma é `ValueError`; ausência de dado é `None` + flag."""
    title("8) FALHA EXPLÍCITA (forma) × AUSÊNCIA HONESTA (dado)")
    option_leg = LegSpec(
        ticker="PETRL44", kind="option", side="long", qty=100, quote_factor=1,
        maturity=MATURITY, style="E", option_side="C", strike_brl=43.16,
    )
    other = LegSpec(
        ticker="PETRL45", kind="option", side="long", qty=100, quote_factor=1,
        maturity=date(2027, 1, 15), style="E", option_side="C", strike_brl=45.16,
    )
    cases: list[tuple[str, callable]] = [
        ("vencimentos diferentes na posição",
         lambda: PositionSpec(legs=(option_leg, other))),
        ("ticker repetido na posição",
         lambda: PositionSpec(legs=(option_leg, option_leg))),
        ("qty 0", lambda: LegSpec(ticker="X", kind="option", side="long", qty=0,
                                  maturity=MATURITY, option_side="C", strike_brl=1.0)),
        ("strike 0 em opção", lambda: LegSpec(ticker="X", kind="option", side="long",
                                             qty=100, maturity=MATURITY, option_side="C",
                                             strike_brl=0.0)),
        ("estilo inventado", lambda: LegSpec(ticker="X", kind="option", side="long",
                                            qty=100, maturity=MATURITY, style="Z",
                                            option_side="C", strike_brl=1.0)),
    ]
    for label, call in cases:
        try:
            call()
        except ValueError as exc:
            check(f"{label} → ValueError", True, str(exc)[:70])
        else:
            check(f"{label} → ValueError", False, "não levantou")

    spot = lake.spot()
    series = lake.series("PETRL44")
    assert series is not None
    point = LegPoint(
        session=DAY,
        close_brl=float(series["close_brl"]),  # type: ignore[arg-type]
        iv_pct=series["iv_pct"],  # type: ignore[arg-type]
        delta=series["delta"],  # type: ignore[arg-type]
        t=series["t"],  # type: ignore[arg-type]
    )
    path = PositionPath(
        sessions=(DAY,),
        spot_brl=(spot,),
        legs=(LegPath(ticker="PETRL44", points=(point,)),),
    )
    spec = PositionSpec(legs=(option_leg,), session=DAY)
    try:
        daily_pnl(spec, path, None, 1.0)
    except ValueError as exc:
        check("custo de saída sem custo de entrada → ValueError", True, str(exc)[:70])
    else:
        check("custo de saída sem custo de entrada → ValueError", False, "não levantou")

    wrong_path = PositionPath(
        sessions=(DAY,),
        spot_brl=(spot,),
        legs=(LegPath(ticker="PETRL45", points=(point,)),),
    )
    try:
        pnl_at_expiry(spec, wrong_path)
    except ValueError as exc:
        check("trilha sem a perna da posição → ValueError", True, str(exc)[:70])
    else:
        check("trilha sem a perna da posição → ValueError", False, "não levantou")

    zero_vega = cost_breakeven_vol_points(10.0, 0.0, 100)
    check("vega zero → None + vega_zero (nunca divisão silenciosa)",
          zero_vega.points is None and zero_vega.flags == ("vega_zero",),
          f"{zero_vega.points!r} {zero_vega.flags}")
    no_cost = cost_breakeven_vol_points(None, 0.04, 100)
    check("sem custo → None + no_cost", no_cost.points is None and no_cost.flags == ("no_cost",),
          f"{no_cost.flags}")
    no_volume = capacity(spec, {"PETRL44": 0.88}, {"PETRL44": None})
    check("volume ausente → ratio None + volume_missing",
          no_volume.ratio is None and no_volume.flags == ("volume_missing",),
          f"{no_volume.ratio!r} {no_volume.flags}")


# --------------------------------------------------------------------------- #
# Vocabulário: nada ordena, sugere ou pontua
# --------------------------------------------------------------------------- #


FORBIDDEN = (
    "ranking",
    "score",
    "recomend",
    "sugest",
    "best_",
    "signal_class",
    "premium_rich",
    "premium_cheap",
)
"""Vocabulário proibido no módulo do motor (ADR-023/024)."""


def prove_vocabulary() -> None:
    """O módulo não ordena, não sugere e não pontua — nem no nome das funções.

    A varredura é sobre **identificadores** (funções, classes e o `__all__`): a prosa
    do docstring é onde o contrato se **nega** ("não lê `signal_class`", "nunca uma
    recomendação"), então procurar ali acharia a própria negação.
    """
    title("7) VOCABULÁRIO DO MÓDULO (sem ranking/score/recomendação)")
    source = Path("/app/src/b3o/derive/strategy.py").read_text(encoding="utf-8")
    names = re.findall(r"^\s*(?:def|class)\s+(\w+)", source, re.MULTILINE)
    exported = re.findall(r'^\s+"(\w+)",?$', source, re.MULTILINE)
    joined = " ".join(name.lower() for name in [*names, *exported])
    found = [term for term in FORBIDDEN if term in joined]
    check("zero vocabulário preditivo em identifiers de derive/strategy.py", not found, f"{found}")
    print(f"  identificadores varridos: {len(names) + len(exported)} "
          f"({len(names)} def/class, {len(exported)} no __all__)")
    print(f"  termos procurados: {list(FORBIDDEN)}")
    print(f"  achados: {found}")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #


def main() -> int:
    lake = Lake()
    service = QueryService(Path("/data"))
    config = load_cost_config(Path("/app/config.yaml"))

    print(f"sessão {DAY} | papel {PAPER} | vencimento {MATURITY} | "
          f"spot {lake.spot():.2f} | forward {lake.forward()!r}")

    summary = prove_payoff(service)
    prove_reference_19nov(service)
    prove_cost_side_by_side(summary)
    _, static_pnl = prove_hand_position(lake, config)
    stale_pnl = prove_stale_leg(lake)
    prove_expiry_settlement(lake)
    prove_breakeven(summary)
    prove_baselines(lake, service)
    prove_panel(static_pnl, stale_pnl, lake, config)
    prove_failures(lake)
    prove_vocabulary()

    title("RESUMO")
    print(f"  verificações: {'todas OK' if not FAILURES else f'{len(FAILURES)} FALHA(S)'}")
    for failure in FAILURES:
        print(f"    - {failure}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
