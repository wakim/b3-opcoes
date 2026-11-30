"""Sensibilidade da IV ao forward (F11.1, ADR-061) — PURO.

`s = |Δ| · 1% · F / vega` onde `vega` é R$/ação por **1 ponto** de vol (como
`vega_brl` em `metrics_series`) e `F` é o forward em R$. O numerador é a
variação do preço da opção (R$) quando o forward muda 1%; dividida pelo vega por
ponto, dá **quantos pontos de IV** o resultado move. `|Δ|` é o gravado — desde o
modelo 8 é o delta de spot (`N(d1)`, ADR-070), e `∂V/∂F = DF·N(d1)`; a medida
usa o gravado, como na medição do F10 (`data/out/f10-outliers-2026-11-27/sensitivity.py`,
feita com o delta descontado do modelo 7 — a diferença é o fator `DF`, ~1%).

Série muito dentro do dinheiro tem valor quase todo intrínseco: o vega é pequeno
diante do delta e qualquer discordância de forward vira dezenas de pontos de IV.
"""

from __future__ import annotations

import math

SENSITIVITY_THRESHOLD_PTS = 5.0
"""Limiar do alarme: `s > 5` pontos de IV por 1% de forward (medido no F10)."""

FORWARD_MOVE_PCT = 1.0
"""Variação de forward da medida, em %."""


def iv_forward_sensitivity_pts(
    delta: float | None, vega_brl: float | None, forward_brl: float | None
) -> float | None:
    """Pontos de IV movidos por 1% de forward; `None` se faltar insumo válido."""
    if delta is None or vega_brl is None or forward_brl is None:
        return None
    if not (math.isfinite(delta) and math.isfinite(vega_brl) and math.isfinite(forward_brl)):
        return None
    if vega_brl <= 0.0 or forward_brl <= 0.0:
        return None
    return abs(delta) * (FORWARD_MOVE_PCT / 100.0) * forward_brl / vega_brl
