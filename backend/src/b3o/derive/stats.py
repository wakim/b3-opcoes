"""Estatística elementar compartilhada (puro, sem I/O).

Fonte única do percentil linear e da mediana manual que existiam em cópias
(`derive/strategy.py`, `derive/backtest.py`, `metrics/filter_history.py`,
`metrics/underlying.py`, `query/service.py`). Refatoração sem mudança de número
(auditoria de fórmulas, pacote E): a aritmética é a de antes, na mesma ordem.
"""

from __future__ import annotations

import math
from collections.abc import Sequence


def percentile_linear(values: Sequence[float], q: float) -> float:
    """Percentil com interpolação **linear** (a convenção default do numpy)."""
    ordered = sorted(values)
    if not ordered:  # pragma: no cover — chamado só com n ≥ 2
        raise ValueError("percentil de lista vazia")
    if not 0.0 <= q <= 1.0:
        raise ValueError(f"quantil inválido: {q!r}")
    position = (len(ordered) - 1) * q
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[low]
    fraction = position - low
    return ordered[low] + (ordered[high] - ordered[low]) * fraction


def median_sorted(ordered: Sequence[float]) -> float | None:
    """Mediana de lista **já ordenada**; vazia devolve `None`.

    Par: `(a + b) / 2.0` dos dois centrais (igual a `0.5 * (a + b)` em IEEE).
    """
    if not ordered:
        return None
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def spread_pct_cents(bid: float, ask: float) -> float | None:
    """Spread em % do mid nos **inteiros crus** (o `quote_factor` cancela na razão).

    `None` sem um dos lados (`<= 0`) ou com mid não positivo. Fonte única de
    `metrics/series.py`, `derive/liquidity.py` e `query/service.py`.
    """
    if bid <= 0 or ask <= 0:
        return None
    mid = (bid + ask) / 2.0
    if not mid > 0.0:
        return None
    return (ask - bid) / mid * 100.0


__all__ = ["median_sorted", "percentile_linear", "spread_pct_cents"]
