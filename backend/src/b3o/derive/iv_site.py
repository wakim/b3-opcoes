"""IV "no padrão dos sites" (F11.3, ADR-063) — PURO, só referência.

Os sites (OBM, opcoes.net) invertem o mesmo preço com Black-76, mas com
`F = S · e^(rT) = S / DF`: spot capitalizado pela curva de juros, **sem** o
dividendo que o mercado espera. O pipeline usa o forward da paridade
(`metrics_term`), que já embute o provento esperado. As duas IV coincidem
quando o provento esperado é ~0 e se separam onde a IV é sensível ao forward
(`derive/sensitivity.py`). Esta IV **não substitui** a do produto e nunca é gravada.

Preço, strike e spot na mesma moeda (R$); `t = du/252`; `log_df = ln DF` da curva
DI no `du` do vencimento (a convenção do pipeline). A inversão é a mesma
`implied_vol_detail` do pipeline (Brent, mesmas tolerâncias).
"""

from __future__ import annotations

import math

from b3o.derive.iv import implied_vol_detail

FLAG_BELOW_INTRINSIC = "below_intrinsic_site"
"""Preço abaixo do intrínseco descontado sob `F = S/DF`: a diferença de convenção."""

FLAG_UNAVAILABLE = "iv_site_unavailable"
"""A inversão não convergiu ou o preço está fora do alcance de σ."""


def iv_site(
    price: float,
    spot: float,
    strike: float,
    t: float,
    log_df: float,
    *,
    is_call: bool,
) -> tuple[float | None, str | None]:
    """`(σ em fração, flag)`; exatamente um dos dois é `None`.

    Série vencida (`t <= 0`) não tem IV em convenção nenhuma: devolve `(None, None)`
    (a flag `iv_expired` da própria linha já diz isso).
    """
    if not all(math.isfinite(v) for v in (price, spot, strike, t, log_df)):
        return None, FLAG_UNAVAILABLE
    if t <= 0.0:
        return None, None
    if price <= 0.0 or spot <= 0.0 or strike <= 0.0:
        return None, FLAG_UNAVAILABLE
    df = math.exp(log_df)
    forward = spot / df
    intrinsic = df * (max(forward - strike, 0.0) if is_call else max(strike - forward, 0.0))
    if price < intrinsic * (1.0 - 1e-9):
        return None, FLAG_BELOW_INTRINSIC
    sigma, _reason = implied_vol_detail(price, forward, strike, t, df, is_call=is_call)
    if sigma is None:
        return None, FLAG_UNAVAILABLE
    return sigma, None
