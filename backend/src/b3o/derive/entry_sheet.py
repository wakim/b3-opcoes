"""Ficha de entrada (F19.1, ADR-106) — funções **puras**, sem I/O.

O módulo recebe números (preços em R$ **por ação**, IV em **% a.a.**, ``t`` em
anos úteis ``du/252``) e devolve números ou ``None``. Toda ausência publica a
chave com ``null`` **e** a flag nomeada no contrato `docs/contratos/f19.md` §3.1;
nunca zero silencioso. A `QueryService` é quem lê o lake e decide a sessão.

Convenções que mudam o número (não reimplementar em paralelo):

- preço executável: ``ask`` de quem compra, ``bid`` de quem vende; sem book
  (ausente, ``<= 0`` ou não finito) usa o ``close`` com ``entry_from_close``
  (ADR-106 D1). O book de fechamento da B3 é largo e velho: nunca ``mid``.
- breakeven: **call → `K + P`, put → `K − P`**, nos dois sentidos. A direção
  (comprado/vendido) entra no P&L, não na raiz (derivação no contrato §3.1).
- ``exp_move_1s`` é o do **mesmo vencimento** (`metrics_term`), já em fração;
  ``breakeven_move_pct`` é em **%**, então o denominador em sigmas divide por
  100 antes de dividir pelo movimento esperado.
- ``theta_brl`` é por **dia útil**, em R$ por ação; ``theta_pct_premium`` é
  ``100 × θ / preço de entrada`` (não divide por 365).
- custo: `derive/cost.py` devolve ida e volta (``total = 2 × one_way``); aqui
  se usa **uma** travessia (``one_way_total_brl``) para não contar quatro.
  1 contrato = 100 ações, e o ``× 100`` do prêmio cancela o ``× 100`` da
  porcentagem na fórmula do contrato.
- ``p_itm_rn`` reusa a CDF de `derive/probability.py` (F18.14, ADR-099):
  medida neutra ao risco, **não é previsão**. A IV da série é fração dentro da
  CDF, mas chega aqui em % (borda); a divisão por 100 acontece uma vez.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from b3o.derive.cost import (
    ROUND_TRIP_CROSSINGS,
    CostBreakdown,
    CostConfig,
    CostInput,
    round_trip_cost,
)
from b3o.derive.probability import p_itm_rn

_DIRECTIONS = ("bought", "sold")
_SIDES = ("C", "P")


def _positive(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0.0 else None


def entry_price_brl(
    *,
    bid_brl: float | None,
    ask_brl: float | None,
    close_brl: float | None,
    is_bought: bool = True,
) -> tuple[float | None, bool]:
    """``(preço, veio_do_close)`` (ADR-106 D1).

    ``ask`` para quem compra, ``bid`` para quem vende. Book ``0`` no lake
    significa **sem oferta** e cai no ``close`` com ``entry_from_close=true``.
    """
    quote = ask_brl if is_bought else bid_brl
    usable = _positive(quote)
    if usable is not None:
        return usable, False
    fallback = _positive(close_brl)
    if fallback is not None:
        return fallback, True
    return None, False


def breakeven_brl(
    *, side: str, strike_brl: float | None, entry_price_brl: float | None
) -> float | None:
    """Call ``K + P`` / put ``K − P`` — a direção não muda a raiz."""
    strike = _positive(strike_brl)
    price = _positive(entry_price_brl)
    if strike is None or price is None or side not in _SIDES:
        return None
    return strike + price if side == "C" else strike - price


def breakeven_move_pct(
    *, breakeven_brl: float | None, spot_brl: float | None
) -> float | None:
    """``100 × (breakeven / spot − 1)``, em %."""
    spot = _positive(spot_brl)
    if breakeven_brl is None or spot is None or not math.isfinite(float(breakeven_brl)):
        return None
    return 100.0 * (float(breakeven_brl) / spot - 1.0)


def breakeven_move_sigma(
    *, breakeven_move_pct: float | None, exp_move_1s: float | None
) -> float | None:
    """``|breakeven_move_pct / 100| / exp_move_1s`` do mesmo vencimento."""
    move = breakeven_move_pct
    expected = _positive(exp_move_1s)
    if move is None or not math.isfinite(float(move)) or expected is None:
        return None
    return abs(float(move) / 100.0) / expected


def theta_pct_premium(
    *, theta_brl: float | None, entry_price_brl: float | None
) -> float | None:
    """``100 × θ / P``: % do prêmio por **dia útil** (θ já é por dia útil)."""
    theta = theta_brl
    price = _positive(entry_price_brl)
    if theta is None or price is None or not math.isfinite(float(theta)):
        return None
    return 100.0 * float(theta) / price


def elasticity(
    *, delta: float | None, spot_brl: float | None, entry_price_brl: float | None
) -> float | None:
    """``Δ × S / P``: sensibilidade da entrada ao papel, adimensional."""
    if delta is None or not math.isfinite(float(delta)):
        return None
    spot = _positive(spot_brl)
    price = _positive(entry_price_brl)
    return None if spot is None or price is None else float(delta) * spot / price


def roundtrip_cost_pct(
    *, one_way_total_brl: float | None, entry_price_brl: float | None
) -> float | None:
    """``2 × one_way / (P × 100) × 100`` — uma travessia do `derive/cost.py`."""
    one_way = one_way_total_brl
    price = _positive(entry_price_brl)
    if one_way is None or price is None or not math.isfinite(float(one_way)):
        return None
    return ROUND_TRIP_CROSSINGS * float(one_way) / price


def du(*, t: float | None) -> int | None:
    """``round(t × 252)`` dias úteis até o vencimento da série."""
    if t is None or not math.isfinite(float(t)) or float(t) < 0.0:
        return None
    return round(float(t) * 252.0)


@dataclass(frozen=True, slots=True)
class EntrySheetValues:
    """Os nove campos da ficha, já na unidade publicada, com as flags separadas.

    `flags` reúne as ausências gerais; `p_itm_rn_flags` é o conjunto da F18.14
    (para não mexer nas flags antigas de `chain`/`series`).
    """

    entry_price_brl: float | None
    entry_from_close: bool
    breakeven_brl: float | None
    breakeven_move_pct: float | None
    breakeven_move_sigma: float | None
    theta_pct_premium: float | None
    elasticity: float | None
    roundtrip_cost_pct: float | None
    p_itm_rn: float | None
    du: int | None
    flags: tuple[str, ...]
    p_itm_rn_flags: tuple[str, ...]


def entry_sheet_values(
    *,
    side: str,
    direction: str,
    strike_brl: float | None,
    bid_brl: float | None,
    ask_brl: float | None,
    close_brl: float | None,
    spot_brl: float | None,
    theta_brl: float | None,
    delta: float | None,
    iv_pct: float | None,
    t: float | None,
    forward_brl: float | None,
    exp_move_1s: float | None,
    cost: CostBreakdown | None,
    cost_problem: str | None = None,
) -> EntrySheetValues:
    """Computa a ficha de uma série. Nenhum insumo vem de fora deste argumento.

    `cost` é o resultado de `derive/cost.round_trip_cost` para **100 ações**;
    a função não conhece o lake. `cost_problem` é a razão textual de um
    `config.yaml` ausente/inválido (`bad_config`, sem custo zero).
    """
    if direction not in _DIRECTIONS:
        raise ValueError(f"direção inválida na ficha: {direction!r}")
    if side not in _SIDES:
        raise ValueError(f"lado inválido na ficha: {side!r}")
    flags: set[str] = set()

    price, from_close = entry_price_brl(
        bid_brl=bid_brl,
        ask_brl=ask_brl,
        close_brl=close_brl,
        is_bought=direction == "bought",
    )
    if price is None:
        flags.add("entry_price_unavailable")
    if from_close:
        flags.add("entry_from_close")

    breakeven = breakeven_brl(side=side, strike_brl=strike_brl, entry_price_brl=price)
    if breakeven is None:
        if price is not None:
            flags.add("no_strike")
    move_pct = breakeven_move_pct(breakeven_brl=breakeven, spot_brl=spot_brl)
    if move_pct is None and breakeven is not None:
        flags.add("spot_unavailable")
    move_sigma = breakeven_move_sigma(breakeven_move_pct=move_pct, exp_move_1s=exp_move_1s)
    if move_sigma is None and move_pct is not None:
        flags.add("no_expected_move")

    theta_pct = theta_pct_premium(theta_brl=theta_brl, entry_price_brl=price)
    if theta_pct is None:
        if theta_brl is None or not math.isfinite(float(theta_brl)):
            flags.add("no_theta")

    elast = elasticity(delta=delta, spot_brl=spot_brl, entry_price_brl=price)
    if elast is None and delta is None:
        flags.add("no_delta")

    cost_pct = roundtrip_cost_pct(
        one_way_total_brl=None if cost is None else cost.one_way_total_brl,
        entry_price_brl=price,
    )
    if cost is None:
        flags.add("cost_not_configured")
        if cost_problem:
            flags.add("bad_config")
    else:
        flags.update(cost.flags)

    # Mesma regra de ausência de `query/service._p_itm_rn_fields` (F18.14);
    # a CDF é a de `derive/probability.py`, não uma segunda implementação.
    p_flags: set[str] = set()
    if (
        iv_pct is None
        or not math.isfinite(float(iv_pct))
        or float(iv_pct) <= 0.0
        or t is None
        or not math.isfinite(float(t))
        or float(t) <= 0.0
    ):
        p_flags.add("no_iv")
    if forward_brl is None or not math.isfinite(float(forward_brl)) or float(forward_brl) <= 0.0:
        p_flags.add("no_forward")
    p_value: float | None = None
    if not p_flags:
        try:
            p_value = p_itm_rn(
                float(forward_brl),  # type: ignore[arg-type]
                float(strike_brl),  # type: ignore[arg-type]
                float(t),  # type: ignore[arg-type]
                float(iv_pct) / 100.0,  # type: ignore[arg-type]
                is_call=side == "C",
            )
        except (ValueError, TypeError):
            p_flags.add("no_iv")
    if move_pct is None and spot_brl is None and breakeven is not None:
        flags.add("spot_unavailable")
    if elast is None and spot_brl is None and delta is not None:
        flags.add("spot_unavailable")
    if cost_pct is None and price is not None and cost is not None and not cost.flags:
        flags.add("cost_incomplete")

    return EntrySheetValues(
        entry_price_brl=price,
        entry_from_close=from_close,
        breakeven_brl=breakeven,
        breakeven_move_pct=move_pct,
        breakeven_move_sigma=move_sigma,
        theta_pct_premium=theta_pct,
        elasticity=elast,
        roundtrip_cost_pct=cost_pct,
        p_itm_rn=p_value,
        du=du(t=t),
        flags=tuple(sorted(flags)),
        p_itm_rn_flags=tuple(sorted(p_flags)),
    )


def sheet_cost(
    *, ticker: str, side: str, entry_price_brl: float | None, volume_brl: float | None,
    bid_brl: float | None, ask_brl: float | None, config: CostConfig,
) -> CostBreakdown | None:
    """Custo de uma travessia de **100 ações** (1 contrato padrão).

    `entry_price_brl` ausente não inventa financeiro: devolve ``None``.
    """
    price = _positive(entry_price_brl)
    if price is None:
        return None
    return round_trip_cost(
        [
            CostInput(
                ticker=ticker,
                side="long",  # o custo não depende da direção (emolumento dos dois lados)
                quantity=100,
                kind="option",
                price_brl=price,
                bid_brl=bid_brl,
                ask_brl=ask_brl,
                volume_brl=volume_brl,
            )
        ],
        config,
    )


def merge_flags(*groups: Sequence[str]) -> tuple[str, ...]:
    """Flags sem repetição, em ordem estável (a ordem não é dado novo)."""
    return tuple(dict.fromkeys(flag for group in groups for flag in group))


__all__ = [
    "EntrySheetValues",
    "breakeven_brl",
    "breakeven_move_pct",
    "breakeven_move_sigma",
    "du",
    "elasticity",
    "entry_price_brl",
    "entry_sheet_values",
    "merge_flags",
    "p_itm_rn",
    "roundtrip_cost_pct",
    "sheet_cost",
    "theta_pct_premium",
]
