"""Sensibilidade da IV ao forward (F11.1, ADR-061, corrigida na ADR-116) — PURO.

`s = DF · |Δ| · 1% · F / vega` onde `vega` é R$/ação por **1 ponto** de vol (como
`vega_brl` em `metrics_series`) e `F` é o forward em R$. O numerador é a
variação do preço da opção (R$) quando o forward muda 1%; dividida pelo vega por
ponto, dá **quantos pontos de IV** o resultado move. O `|Δ|` gravado é o delta de
spot (`N(d1)`, desde o modelo 8, ADR-070), e a derivada do preço em relação ao
forward é `∂V/∂F = DF · N(d1)`: por isso o fator `DF` é explícito aqui (sem ele a
medida saía 1/DF maior, até ~29% em vencimento longo). `DF` é o desconto do
vencimento da série pela curva do pipeline (`DF = 1` no vencimento da própria
sessão); sem `DF` não há medida (`None`, nunca `DF = 1` silencioso).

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
    delta: float | None,
    vega_brl: float | None,
    forward_brl: float | None,
    df: float | None,
) -> float | None:
    """Pontos de IV movidos por 1% de forward; `None` se faltar insumo válido."""
    if delta is None or vega_brl is None or forward_brl is None or df is None:
        return None
    if not all(math.isfinite(x) for x in (delta, vega_brl, forward_brl, df)):
        return None
    if vega_brl <= 0.0 or forward_brl <= 0.0 or df <= 0.0:
        return None
    return df * abs(delta) * (FORWARD_MOVE_PCT / 100.0) * forward_brl / vega_brl
