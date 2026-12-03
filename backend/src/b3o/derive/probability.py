"""Probabilidade neutra ao risco do Black-76 (F18.14, ADR-099) — PURO.

**Rótulo obrigatório: medida neutra ao risco, não é previsão.** É o número de
modelo ``N(±d2)`` sob a distribuição lognormal que o Black-76 já usa, com os
insumos **gravados** (``F``, ``K``, ``t`` e a IV da série ou a IV ATM do
vencimento). Nada aqui lê lake, não escolhe série, não ordena e não classifica.

``d1``/``d2`` têm **uma** implementação escalar neste módulo: `iv.py` (preço e
inversão) e `greeks.py` (gregas) chamam `d1_d2_black76`, e a nova probabilidade
chama `d2_black76`. A versão vetorizada de `iv.py` é o espelho numpy da mesma
conta — não é uma quarta fórmula e não altera o float das linhas gravadas.

Unidades: ``F`` e ``K`` na **mesma** moeda (R$ na borda, centavos no pipeline),
``t`` em anos (du/252) e ``sigma`` em **fração** (0,30 = 30% a.a.). O resultado
é adimensional em ``[0, 1]`` e não leva sufixo de unidade no nome.
"""

from __future__ import annotations

import math

from b3o.derive.conventions import norm_cdf


def d1_d2_black76(F: float, K: float, t: float, sigma: float) -> tuple[float, float]:
    """``(d1, d2)`` do Black-76, na convenção já usada pelo preço e pelas gregas.

    Falha explicitamente fora do domínio em que ``d2`` existe (``t <= 0`` é
    vencimento no fechamento: só intrínseco; ``sigma <= 0`` não tem lognormal).
    """
    if not all(math.isfinite(value) for value in (F, K, t, sigma)):
        raise ValueError(f"entrada não finita: F={F}, K={K}, t={t}, sigma={sigma}")
    if F <= 0.0 or K <= 0.0:
        raise ValueError(f"F e K precisam ser positivos: F={F}, K={K}")
    if t <= 0.0:
        raise ValueError(f"d2 não existe em t={t} (vencimento no fechamento)")
    if sigma <= 0.0:
        raise ValueError(f"d2 não existe em sigma={sigma}")
    sqrt_t = math.sqrt(t)
    vol_t = sigma * sqrt_t
    d1 = (math.log(F / K) + 0.5 * vol_t * vol_t) / vol_t
    return d1, d1 - vol_t


def d2_black76(F: float, K: float, t: float, sigma: float) -> float:
    """``d2 = (ln(F/K) − σ²t/2) / (σ√t)`` — a mesma conta de `d1_d2_black76`."""
    return d1_d2_black76(F, K, t, sigma)[1]


def p_itm_rn(F: float, K: float, t: float, sigma: float, *, is_call: bool) -> float:
    """``N(d2)`` para call / ``N(−d2)`` para put: probabilidade neutra ao risco.

    Medida neutra ao risco, não é previsão. Herda o smile ignorado: a IV é a de
    **uma** série (ou a ATM do vencimento), não uma distribuição calibrada na
    grade inteira. ``is_call`` é o lado da opção; para um breakeven, ``True``
    corresponde ao lado ``above`` e ``False`` ao lado ``below``.
    """
    d2 = d2_black76(F, K, t, sigma)
    return norm_cdf(d2 if is_call else -d2)


__all__ = ["d1_d2_black76", "d2_black76", "p_itm_rn"]
