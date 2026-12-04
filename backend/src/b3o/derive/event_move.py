"""Movimento implícito de um evento a partir do termo (ADR-095 revista, ADR-113) — PURO.

**Uma fórmula, um helper.** `event_moves` (F17.6) e `earnings_implied` (F15) leem
este módulo; o mesmo evento dá o mesmo número e as mesmas flags de ausência nos
dois campos.

Entrada: as linhas do termo (`TermRow` por duck typing: `maturity`, `t` em du/252,
`iv_atm` em % a.a. — a IV ATM de `derive/atm.py`, ADR-114), a sessão de efeito do
evento (`effect`), as sessões de efeito de **todos** os eventos considerados
(`effects_all`) e `others = (data, tipo, sessão de efeito)` dos eventos considerados.

Revisto em 03/12/2026 (ADR-095): o excesso é medido contra a vol a termo do
intervalo **seguinte** `(T2, T3]` (`σ_base`), não contra a vol do 1º vencimento —
a fórmula antiga reduzia a `(σ2²−σ1²)·t2` e zerava com o termo invertido. `T3` só
vale se nenhuma sessão de efeito da lista `effects_all` cair em `(T2, T3]`.
Os demais eventos cuja sessão de efeito cai no mesmo `(T1, T2]` dividem o mesmo
excesso — o número é o do par inteiro, não é repartido (não há base para repartir),
e o evento ganha `shared_bracket` + `shared_with`.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date


def event_move_block(
    term: Sequence[object],
    event_day: date,
    kind: str,
    effect: date,
    effects_all: Sequence[date] = (),
    others: Sequence[tuple[date, str, date]] = (),
) -> dict[str, object]:
    """Par de vencimentos e variância a termo em volta da sessão de efeito (§6.2–6.4)."""
    return event_move_detail(term, event_day, kind, effect, effects_all, others)[0]


def event_move_detail(
    term: Sequence[object],
    event_day: date,
    kind: str,
    effect: date,
    effects_all: Sequence[date] = (),
    others: Sequence[tuple[date, str, date]] = (),
) -> tuple[dict[str, object], float | None]:
    """`(bloco, variância_em_excesso)`; a variância (adimensional) só existe com `σ_base`.

    A variância em excesso é `total − base·(t2 − t1)` **sem** o corte em zero: com
    `no_excess_variance` ela vem ≤ 0 (o bloco continua com `implied_move_pct = null`).
    """
    candidates = [
        row
        for row in term
        if getattr(row, "iv_atm", None) is not None and row.iv_atm > 0
    ]
    lower = [row for row in candidates if row.t > 0 and row.maturity < effect]  # type: ignore[attr-defined]
    upper = [row for row in candidates if row.maturity >= effect]  # type: ignore[attr-defined]
    block: dict[str, object] = {
        "t1": None,
        "t2": None,
        "maturity_1": None,
        "maturity_2": None,
        "maturity_3": None,
        "iv1_pct": None,
        "iv2_pct": None,
        "fwd_vol_pct": None,
        "base_vol_pct": None,
        "implied_move_pct": None,
        "shared_with": [],
        "flags": [],
    }
    flags: list[str] = block["flags"]  # type: ignore[assignment]
    if not lower or not upper:
        flags.append("no_event_bracket")
        return block, None
    first = lower[-1]
    second = upper[0]
    sigma1 = float(first.iv_atm) / 100.0  # type: ignore[attr-defined]
    sigma2 = float(second.iv_atm) / 100.0  # type: ignore[attr-defined]
    t1, t2 = float(first.t), float(second.t)  # type: ignore[attr-defined]
    block.update(
        t1=t1,
        t2=t2,
        maturity_1=first.maturity.isoformat(),  # type: ignore[attr-defined]
        maturity_2=second.maturity.isoformat(),  # type: ignore[attr-defined]
        iv1_pct=float(first.iv_atm),  # type: ignore[attr-defined]
        iv2_pct=float(second.iv_atm),  # type: ignore[attr-defined]
    )
    if t2 <= t1:
        flags.append("no_event_bracket")
        return block, None
    shared = [
        {"date": other_day.isoformat(), "kind": other_kind}
        for other_day, other_kind, other_effect in others
        if (other_day, other_kind) != (event_day, kind)
        and first.maturity < other_effect <= second.maturity  # type: ignore[attr-defined]
    ]
    if shared:
        block["shared_with"] = shared
        flags.append("shared_bracket")
    total = sigma2 * sigma2 * t2 - sigma1 * sigma1 * t1
    if total > 0:
        block["fwd_vol_pct"] = 100.0 * math.sqrt(total / (t2 - t1))
    third = next(
        (row for row in candidates if row.t > 0 and row.maturity > second.maturity),  # type: ignore[attr-defined]
        None,
    )
    if third is None or float(third.t) <= t2:  # type: ignore[attr-defined]
        flags.append("no_base_interval")
        return block, None
    block["maturity_3"] = third.maturity.isoformat()  # type: ignore[attr-defined]
    if any(second.maturity < other <= third.maturity for other in effects_all):  # type: ignore[attr-defined]
        flags.append("no_base_interval")
        return block, None
    sigma3 = float(third.iv_atm) / 100.0  # type: ignore[attr-defined]
    t3 = float(third.t)  # type: ignore[attr-defined]
    base = (sigma3 * sigma3 * t3 - sigma2 * sigma2 * t2) / (t3 - t2)
    if base <= 0:
        flags.append("no_base_interval")
        return block, None
    block["base_vol_pct"] = 100.0 * math.sqrt(base)
    excess = total - base * (t2 - t1)
    if excess > 0:
        block["implied_move_pct"] = 100.0 * math.sqrt(excess)
    else:
        flags.append("no_excess_variance")
    return block, excess


__all__ = ["event_move_block", "event_move_detail"]
