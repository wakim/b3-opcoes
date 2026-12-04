"""IV ATM por vencimento **na leitura** (ADR-114) — PURO.

O `term` da API publica, por vencimento, a IV ATM que o pipeline usa para o
`iv_atm_30d`: variância total interpolada **linearmente em `ln(K/F)`** até `x = 0`
(`derive/atm.py::atm_by_expiry`, a mesma função que `metrics/pipeline.py` chama).
Este módulo só monta o **mesmo smile** que o pipeline entrega a essa função, a
partir das linhas já gravadas em `metrics_series` e do forward gravado em
`metrics_term`; nenhuma regra de ATM nasce aqui.

Smile do pipeline (`metrics/series.py::build_strike_smile`, reproduzido):

- uma linha por strike (centavos inteiros > 0) com ao menos uma série **utilizável**;
- série utilizável = `iv` não nula **e** nenhuma das flags `leg_mismatch` /
  `american_call_itm` (as duas que `EvaluatedQuote.usable_for_smile` já via no
  momento do ATM). `inconsistent` **não** exclui: é posterior ao ATM e só tira a
  série do skew (`metrics/pipeline.py`, nota "inconsistent não tira o strike do ATM");
- IV do strike = **média** das IVs das séries utilizáveis (call e put do strike);
- `t` do vencimento = o `t` gravado nas séries; forward em **centavos**
  (`metrics_term.forward`), a unidade do strike.

As duas constantes de flag são copiadas de `metrics/series.py` (`FLAG_LEG_MISMATCH`,
`FLAG_AMERICAN_CALL_ITM`): importar o pacote `metrics` daqui fecharia um ciclo
(`metrics.pipeline` importa `query.service`). O script de prova da auditoria confere
a igualdade com `iv_atm_30d` do lake.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date

from b3o.derive.atm import (
    FLAG_INVALID_TENOR,
    FLAG_NO_FORWARD,
    FLAG_SPARSE_CHAIN,
    ExpiryAtm,
    SmilePoint,
    atm_by_expiry,
)

EXCLUDED_FROM_SMILE: frozenset[str] = frozenset({"leg_mismatch", "american_call_itm"})
"""Flags que tiram a série do smile do ATM (cópia de `metrics/series.py`)."""


@dataclass(frozen=True, slots=True)
class SmileSeries:
    """O que o smile precisa de uma série gravada em `metrics_series`."""

    ticker: str
    maturity: date
    strike_cents: int
    t: float
    iv_pct: float | None
    flags: tuple[str, ...] = ()


def atm_by_maturity(
    series: Iterable[SmileSeries],
    forwards_cents: Mapping[date, float | None],
) -> dict[date, ExpiryAtm]:
    """`vencimento -> ExpiryAtm` (a de `atm_by_expiry`) para todo vencimento de `series`.

    `forwards_cents[m]` é o forward gravado do vencimento (`None`/ausente = sem
    forward). Vencimento sem nenhum strike utilizável sai `atm_iv = None` +
    `sparse_chain` (ou `no_forward` sem forward) — nunca é omitido, para a leitura
    poder dizer **por que** não há ATM.
    """
    by_maturity: dict[date, list[SmileSeries]] = defaultdict(list)
    for item in series:
        by_maturity[item.maturity].append(item)

    result: dict[date, ExpiryAtm] = {}
    for maturity, items in by_maturity.items():
        forward = forwards_cents.get(maturity)
        by_strike: dict[int, list[SmileSeries]] = defaultdict(list)
        for item in items:
            if item.strike_cents > 0:
                by_strike[item.strike_cents].append(item)
        points: list[SmilePoint] = []
        for strike in sorted(by_strike):
            legs = by_strike[strike]
            valid = [
                leg
                for leg in legs
                if leg.iv_pct is not None and not (EXCLUDED_FROM_SMILE & set(leg.flags))
            ]
            if not valid:
                continue
            iv_pct = sum(leg.iv_pct for leg in valid) / len(valid)  # type: ignore[misc]
            points.append(
                SmilePoint(
                    ticker=valid[0].ticker,
                    maturity=maturity,
                    strike=strike,
                    t=valid[0].t,
                    iv_pct=iv_pct,
                    delta=None,
                )
            )
        if points:
            result[maturity] = atm_by_expiry(points, forward)[0]
            continue
        t_value = max((leg.t for leg in items), default=0.0)
        if forward is None or forward <= 0.0:
            flag = FLAG_NO_FORWARD
        elif not math.isfinite(t_value) or t_value <= 0.0:
            flag = FLAG_INVALID_TENOR
        else:
            flag = FLAG_SPARSE_CHAIN
        result[maturity] = ExpiryAtm(maturity, t_value, None, 0, (flag,))
    return result


__all__ = ["EXCLUDED_FROM_SMILE", "SmileSeries", "atm_by_maturity"]
