"""Gregas de opção de ação em unidade interpretável (F1.4, spec §5.4/§6.0) — PURO.

O preço é Black-76 sobre o forward da paridade (`iv.py`), mas as gregas são as
de **opção de ação**: derivadas com o **spot fixo** e o provento esperado fixo
em valor presente (`D`, ADR-062), não com o forward fixo (ADR-070, modelo 8).
Com `F = (S − D)/DF` vale `∂F/∂S = 1/DF`, `∂F/∂T|S = r·F` e `∂F/∂r|S = T·F`; daí
(`φ`/`N` = densidade/CDF normal, `d1`, `d2` como em `iv.py`, `r = −ln(DF)/T`):

    delta_call = N(d1)                       delta_put = −N(−d1)
    gamma      = φ(d1) / (DF·F·σ·√T)         (= ∂²V/∂S²)
    vega       = DF·F·φ(d1)·√T               (∂V/∂σ, por 1.00 de σ)
    theta_call = −DF·F·φ(d1)·σ/(2√T) − r·K·DF·N(d2)    (= −∂V/∂T, anual)
    theta_put  = −DF·F·φ(d1)·σ/(2√T) + r·K·DF·N(−d2)
    rho_call   =  T·K·DF·N(d2)           rho_put = −T·K·DF·N(−d2)   (= ∂V/∂r)

Sem provento (`D = 0`) é exatamente Black-Scholes. Até o modelo 7 as gregas eram
as do Black-76 com `F` fixo (`DF·N(d1)`, `ρ = −T·V`): rho de call **negativo** e
theta de call 20–70% menor que o de mercado (medido em 27/11/2026, ADR-070).

Unidades (contrato Onda D §1, `docs/glossario.md`), todas **por ação** e na moeda
de `F`/`K` (o chamador já passa o preço por ação — `close ÷ FATCOT` —, então
nenhuma grega divide pelo `quote_factor` de novo; até o modelo 7 dividia, e as
séries com FATCOT 100 saíam 100× menores):
- `delta`: adimensional, call `+`, put `−`;
- `gamma`: variação de delta por unidade de spot, na moeda de `F` (se `F` é
  centavos, γ sai "por centavo"; `metrics/series.py` multiplica por 100);
- `theta_brl`: **por dia útil** — Θ anual ÷ 252;
- `theta_pct`: % do prêmio **por dia útil** (`theta_brl / prêmio × 100`);
- `vega_brl`: por **1 ponto** de vol (σ 25% → 26%: derivada × 0,01);
- `rho`: por **1 ponto percentual** da taxa contínua (derivada × 0,01).

`t == 0` não tem grega definida (delta é degrau, gamma é infinito): levanta `ValueError`
— na prática a IV dessa série é `None` (`iv_expired`) e a linha não chega aqui.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from b3o.derive.conventions import norm_cdf, norm_pdf
from b3o.derive.probability import d1_d2_black76

SESSIONS_PER_YEAR = 252
"""Θ por **dia útil**: Θ anual ÷ 252 (spec §6.0)."""


@dataclass(frozen=True, slots=True)
class Greeks:
    """As seis gregas em unidade interpretável (cada campo diz a sua no docstring)."""

    delta: float
    """Por ação; call `+`, put `−` (nunca `|delta|`)."""

    gamma: float
    """∂²V/∂S² por ação, na moeda de `F` (se `F` é centavos, γ é por centavo;
    a fronteira de métricas converte centavo→por real multiplicando por 100)."""

    theta_brl: float
    """Θ por **dia útil**, por ação, na moeda de `F` (spot fixo)."""

    theta_pct: float | None
    """Θ em % do prêmio por dia útil; `None` quando o prêmio é `<= 0` (não há % de zero)."""

    vega_brl: float
    """ν por ação por **1 ponto** de vol, na moeda de `F`."""

    rho: float
    """ρ por ação por **1 ponto percentual** de taxa contínua, na moeda de `F` (spot fixo)."""


def greeks_black76(
    kind: Literal["C", "P"],
    F: float,
    K: float,
    t: float,
    df: float,
    sigma: float,
) -> Greeks:
    """Gregas (spot fixo) de uma call (`kind="C"`) ou put (`kind="P"`) europeia.

    `F`, `K` e o preço implícito são **por ação** (o `close ÷ FATCOT` já foi feito
    pelo chamador); o resultado também é por ação, na moeda de `F`.
    """
    _validate(kind, F, K, t, df, sigma)

    sqrt_t = math.sqrt(t)
    vol_t = sigma * sqrt_t
    d1, d2 = d1_d2_black76(F, K, t, sigma)
    pdf_d1 = norm_pdf(d1)
    discounted_forward = df * F
    discounted_strike = df * K
    decay = discounted_forward * pdf_d1 * sigma / (2.0 * sqrt_t)
    rate = -math.log(df) / t  # taxa contínua implicada pelo próprio DF

    if kind == "C":
        price = discounted_forward * norm_cdf(d1) - discounted_strike * norm_cdf(d2)
        delta = norm_cdf(d1)
        theta_annual = -decay - rate * discounted_strike * norm_cdf(d2)
        rho_unit = t * discounted_strike * norm_cdf(d2)
    else:
        price = discounted_strike * norm_cdf(-d2) - discounted_forward * norm_cdf(-d1)
        delta = -norm_cdf(-d1)
        theta_annual = -decay + rate * discounted_strike * norm_cdf(-d2)
        rho_unit = -t * discounted_strike * norm_cdf(-d2)

    theta_brl = theta_annual / SESSIONS_PER_YEAR
    vega_brl = discounted_forward * pdf_d1 * sqrt_t * 0.01
    rho = rho_unit * 0.01
    gamma = pdf_d1 / (discounted_forward * vol_t)
    theta_pct = (theta_brl / price) * 100.0 if price > 0.0 else None

    return Greeks(
        delta=delta,
        gamma=gamma,
        theta_brl=theta_brl,
        theta_pct=theta_pct,
        vega_brl=vega_brl,
        rho=rho,
    )


def _validate(
    kind: str,
    F: float,
    K: float,
    t: float,
    df: float,
    sigma: float,
) -> None:
    """Entradas válidas e domínio em que a grega existe (t > 0, σ > 0)."""
    if kind not in ("C", "P"):
        raise ValueError(f"kind precisa ser 'C' ou 'P': {kind!r}")
    if not all(math.isfinite(value) for value in (F, K, t, df, sigma)):
        raise ValueError(f"entrada não finita: F={F}, K={K}, t={t}, df={df}, sigma={sigma}")
    if F <= 0.0 or K <= 0.0:
        raise ValueError(f"F e K precisam ser positivos: F={F}, K={K}")
    if df <= 0.0:
        raise ValueError(f"DF precisa ser positivo: {df}")
    if t <= 0.0:
        raise ValueError(f"gregas não existem em t={t} (vencimento no fechamento: só intrínseco)")
    if sigma <= 0.0:
        raise ValueError(f"gregas não existem em sigma={sigma}")
