"""Custo de execução de uma estrutura (Fase C do plano) — PURO.

Recebe as pernas **já resolvidas** (preço da sessão, book do dia e volume financeiro
da série) e a tabela de custo **declarada em `config.yaml` → `costs:`**, e devolve o
custo de **ida e volta** decomposto por componente. Sem I/O, sem DuckDB, sem
`numpy`: só aritmética — o Python calcula, o agente interpreta, o humano decide.

Convenções (todas explícitas porque cada uma muda o número):

- **financeiro da perna** = `price_brl × quantity`. `price_brl` já é **por ação**
  (opção: `mid` gravado ÷ `quote_factor`; ação: fechamento) e `quantity` é número
  de **ações** — logo `quote_factor` **não** entra de novo na conta (armadilha do
  `FATCOT`: preço por ação já saiu do bruto). `notional_brl` no `LegCost` mostra a
  conta. 1 contrato padrão = 100 ações e é só rótulo (`CONTRACT_SHARES`).
- **custo de ida e volta = 2 travessias** (`ROUND_TRIP_CROSSINGS`): emolumentos,
  corretagem e slippage são cobrados na abertura **e** no encerramento; o spread é
  pago metade na entrada (comprar no ask) e metade na saída (vender no bid), então
  a ida e volta soma o spread **cheio** × quantidade. Premissa declarada: o
  encerramento é ao **mesmo preço/financeiro** da abertura (não existe preço de
  saída no dado EOD) — é premissa, não medição. `one_way_total_brl` publica a
  travessia única para quem quiser o número sem a volta.
- **emolumentos/liquidação/registro** incidem sobre o financeiro da perna, na
  alíquota da classe (`option`/`stock`), em **%** (`0,037` = 0,037%).
- **corretagem** é por **contrato** de 100 ações (`quantity / 100 × valor`), nunca
  por ordem; não é tarifa da B3 e só existe no número se estiver declarada.
- **spread** = metade do spread de fechamento × quantidade, **só** com `bid > 0`,
  `ask > 0` e `ask > bid` (book de um lado ou cruzado → `None` + `no_book`).
- **slippage** é **PROXY declarado, não medição de impacto**: fração do financeiro
  da perna; a fração "cabe no volume" quando o financeiro da perna é menor ou igual
  ao volume financeiro da sessão daquela série, e a fração "não cabe" quando é
  maior. O proxy não é zero no caso líquido — a razão entre as duas frações é o que
  diz quanto a falta de volume encarece.
- **nunca zero silencioso**: número de tarifa ausente vira `None` + flag
  (`cost_not_configured`), volume ausente vira `None` + `volume_missing`, e
  `total_brl` fica `None` sempre que **qualquer** componente é desconhecido
  (`cost_incomplete`). `quantity <= 0` é erro explícito (`ValueError`).

O que este módulo **não** faz: não estima preço de saída, não mede impacto no book,
não cobra exercício (a B3 cobra exercício pela tabela de ações à vista) e não
conhece IR. Custo de exercício e custo de rolagem são de outra fase.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date

ROUND_TRIP_CROSSINGS = 2
"""Travessias de uma ida e volta (abertura + encerramento)."""

CONTRACT_SHARES = 100
"""Ações por contrato padrão (a `quantity` das pernas é em **ações**)."""

COST_KINDS = ("option", "stock")
"""Classes de ativo com tabela própria (`option` = opções de ações/ETF/BDR)."""


@dataclass(frozen=True, slots=True)
class CostInput:
    """Uma perna para o cálculo de custo (nada aqui é I/O).

    `price_brl` é **por ação** em R$; `bid_brl`/`ask_brl` são o book de fechamento
    por ação (`None`/`0` = ausência de oferta); `volume_brl` é o volume **financeiro
    da série na sessão**, já em R$ (no lake, `raw.volume / 100`); `quote_factor` é o
    `FATCOT` da linha, informativo — o financeiro usa o preço já por ação.
    """

    ticker: str
    side: str
    """`long` | `short` (não muda o custo: emolumento é de comprador e vendedor)."""

    quantity: int
    """Número de **ações** (> 0). 1 contrato padrão = 100 → `quantity=100`."""

    kind: str
    """`option` | `stock`."""

    price_brl: float
    bid_brl: float | None
    ask_brl: float | None
    volume_brl: float | None
    quote_factor: int = 1


@dataclass(frozen=True, slots=True)
class FeeRates:
    """Tarifas de uma classe de ativo, em **% do financeiro da perna**.

    `source` é a URL (ou a origem declarada) e `as_of` a data de referência: sem as
    duas, a tarifa não é usada — número sem procedência envelhece em silêncio.
    """

    negociacao_pct: float | None = None
    liquidacao_pct: float | None = None
    registro_pct: float | None = None
    source: str | None = None
    as_of: date | None = None

    @property
    def complete(self) -> bool:
        """As três alíquotas + procedência declarada."""
        values = (self.negociacao_pct, self.liquidacao_pct, self.registro_pct)
        return (
            all(value is not None for value in values)
            and isinstance(self.source, str)
            and bool(self.source.strip())
            and isinstance(self.as_of, date)
        )


@dataclass(frozen=True, slots=True)
class CostConfig:
    """Tabela de custo declarada (`config.yaml` → `costs:`); `None` = não configurado.

    Emolumentos/liquidação/registro são tarifa da B3 (fonte oficial, com `as_of`);
    corretagem e slippage são **parâmetros declarados** do dono, não tarifa de
    bolsa e não medição — por isso têm `source` própria.
    """

    option: FeeRates = field(default_factory=FeeRates)
    stock: FeeRates = field(default_factory=FeeRates)
    corretagem_brl_por_contrato: float | None = None
    corretagem_source: str | None = None
    corretagem_as_of: date | None = None
    slippage_fit_pct: float | None = None
    slippage_excess_pct: float | None = None
    slippage_source: str | None = None
    slippage_as_of: date | None = None

    def configured_for(self, kind: str) -> bool:
        """A classe tem tarifa + procedência e corretagem/slippage declarados?"""
        if kind not in COST_KINDS:
            raise ValueError(f"kind inválido no custo: {kind!r}")
        rates = self.option if kind == "option" else self.stock
        return (
            rates.complete
            and self.corretagem_brl_por_contrato is not None
            and self.slippage_fit_pct is not None
            and self.slippage_excess_pct is not None
        )

    @property
    def configured(self) -> bool:
        """Configuração completa para as duas classes (opção e ação)."""
        return all(self.configured_for(kind) for kind in COST_KINDS)


@dataclass(frozen=True, slots=True)
class LegCost:
    """Custo de **uma travessia** de uma perna (a ida e volta soma duas).

    Todos os valores por componente são da travessia única; `spread_half_brl` é a
    metade do spread × quantidade que se paga ao comprar no ask (ou vender no bid).
    """

    ticker: str
    kind: str
    side: str
    quantity: int
    price_brl: float
    quote_factor: int
    notional_brl: float
    """`price_brl × quantity` — o financeiro sobre o qual as tarifas incidem."""

    volume_brl: float | None
    spread_half_brl: float | None
    emolumentos_negociacao_brl: float | None
    emolumentos_liquidacao_brl: float | None
    registro_brl: float | None
    corretagem_brl: float | None
    slippage_brl: float | None
    crossing_total_brl: float | None
    """Soma dos componentes desta travessia; `None` se algum for desconhecido."""

    flags: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class CostBreakdown:
    """Custo de **ida e volta** da estrutura, por componente nomeado (em R$).

    `total_brl` é `ROUND_TRIP_CROSSINGS × one_way_total_brl` e é `None` sempre que
    qualquer componente é desconhecido — nunca o bruto disfarçado de líquido.
    `total_pct_of_premium` usa o prêmio bruto das pernas de **opção** como
    denominador (estrutura só de ação não tem prêmio → `None` + `no_premium`).
    """

    crossings: int
    configured: bool
    config: CostConfig
    premium_brl: float | None
    """Σ |preço × quantidade| das pernas de opção (denominador do percentual)."""

    one_way_total_brl: float | None
    emolumentos_negociacao_brl: float | None
    emolumentos_liquidacao_brl: float | None
    registro_brl: float | None
    corretagem_brl: float | None
    spread_brl: float | None
    slippage_brl: float | None
    total_brl: float | None
    total_pct_of_premium: float | None
    legs: list[LegCost]
    flags: list[str]


def round_trip_cost(legs: Sequence[CostInput], config: CostConfig) -> CostBreakdown:
    """Custo de ida e volta da estrutura: componentes separados, nada somado no escuro.

    Devolve sempre um `CostBreakdown` (nunca `None`): a ausência de configuração ou
    de book aparece nos componentes `None` **com a flag** correspondente, não em
    exceção. Erro de forma (`quantity <= 0`, `kind`/`side` inválidos, preço não
    finito) é `ValueError` — é bug do chamador, não dado ausente.
    """
    resolved = tuple(legs)
    if not resolved:
        raise ValueError("custo sem pernas: a estrutura precisa de pelo menos uma")
    for leg in resolved:
        _validate_leg(leg)

    leg_costs = [_leg_crossing(leg, config) for leg in resolved]
    flags: set[str] = {flag for item in leg_costs for flag in item.flags}
    configured = all(config.configured_for(leg.kind) for leg in resolved)
    if not configured:
        flags.add("cost_not_configured")

    negociacao = _twice(_sum(item.emolumentos_negociacao_brl for item in leg_costs))
    liquidacao = _twice(_sum(item.emolumentos_liquidacao_brl for item in leg_costs))
    registro = _twice(_sum(item.registro_brl for item in leg_costs))
    corretagem = _twice(_sum(item.corretagem_brl for item in leg_costs))
    spread = _twice(_sum(item.spread_half_brl for item in leg_costs))
    slippage = _twice(_sum(item.slippage_brl for item in leg_costs))
    one_way = _sum(item.crossing_total_brl for item in leg_costs)
    total = _twice(one_way)
    if total is None and configured:
        # Configurado e ainda assim sem total: falta book (spread) ou volume — os
        # componentes parciais continuam publicados, o total não.
        flags.add("cost_incomplete")

    premium = sum(
        abs(item.notional_brl) for item in leg_costs if item.kind == "option"
    )
    premium_brl = premium if premium > 0.0 else None
    pct: float | None = None
    if total is not None and premium_brl is not None:
        pct = total / premium_brl * 100.0
    elif total is not None:
        # Sem prêmio de opção não há denominador. A flag só entra quando o
        # percentual existiria — sem `total` a ausência já está explicada acima.
        flags.add("no_premium")

    return CostBreakdown(
        crossings=ROUND_TRIP_CROSSINGS,
        configured=configured,
        config=config,
        premium_brl=premium_brl,
        one_way_total_brl=one_way,
        emolumentos_negociacao_brl=negociacao,
        emolumentos_liquidacao_brl=liquidacao,
        registro_brl=registro,
        corretagem_brl=corretagem,
        spread_brl=spread,
        slippage_brl=slippage,
        total_brl=total,
        total_pct_of_premium=pct,
        legs=list(leg_costs),
        flags=sorted(flags),
    )


# --------------------------------------------------------------------------- #
# Travessia única de uma perna
# --------------------------------------------------------------------------- #


def _leg_crossing(leg: CostInput, config: CostConfig) -> LegCost:
    """Componentes de **uma** travessia da perna (`None` onde o insumo falta)."""
    notional = leg.price_brl * leg.quantity
    flags: list[str] = []
    rates = config.option if leg.kind == "option" else config.stock
    if not config.configured_for(leg.kind):
        negociacao = liquidacao = registro = corretagem = slippage = None
        flags.append("cost_not_configured")
    else:
        negociacao = notional * float(rates.negociacao_pct) / 100.0
        liquidacao = notional * float(rates.liquidacao_pct) / 100.0
        registro = notional * float(rates.registro_pct) / 100.0
        # `configured_for` já garantiu corretagem e slippage não nulos.
        corretagem = (
            leg.quantity / CONTRACT_SHARES * float(config.corretagem_brl_por_contrato)
        )
        slippage = _slippage(notional, leg.volume_brl, config, flags)

    spread_half = _spread_half(leg, flags)
    components = (negociacao, liquidacao, registro, corretagem, spread_half, slippage)
    crossing_total = None if any(c is None for c in components) else sum(
        c for c in components if c is not None
    )
    return LegCost(
        ticker=leg.ticker,
        kind=leg.kind,
        side=leg.side,
        quantity=leg.quantity,
        price_brl=leg.price_brl,
        quote_factor=leg.quote_factor,
        notional_brl=notional,
        volume_brl=leg.volume_brl,
        spread_half_brl=spread_half,
        emolumentos_negociacao_brl=negociacao,
        emolumentos_liquidacao_brl=liquidacao,
        registro_brl=registro,
        corretagem_brl=corretagem,
        slippage_brl=slippage,
        crossing_total_brl=crossing_total,
        flags=flags,
    )


def _spread_half(leg: CostInput, flags: list[str]) -> float | None:
    """Metade do spread × quantidade; `None` + `no_book` sem os dois lados."""
    bid, ask = leg.bid_brl, leg.ask_brl
    if (
        bid is None
        or ask is None
        or bid <= 0.0
        or ask <= 0.0
        or ask <= bid
    ):
        flags.append("no_book")
        return None
    return (ask - bid) / 2.0 * leg.quantity


def _slippage(
    notional: float,
    volume_brl: float | None,
    config: CostConfig,
    flags: list[str],
) -> float | None:
    """Proxy declarado: fração do financeiro conforme o pedido cabe no volume.

    **Não é medição de impacto.** Cabe (`notional <= volume_brl`) → `fit_pct`;
    não cabe → `excess_pct`. Volume ausente na sessão → `None` + `volume_missing`.
    """
    if volume_brl is None:
        flags.append("volume_missing")
        return None
    fit = float(config.slippage_fit_pct)
    excess = float(config.slippage_excess_pct)
    pct = fit if notional <= volume_brl else excess
    return notional * pct / 100.0


# --------------------------------------------------------------------------- #
# Validação e aritmética de apoio
# --------------------------------------------------------------------------- #


def _validate_leg(leg: CostInput) -> None:
    """Forma da perna: erro explícito, nunca custo de perna impossível."""
    if leg.kind not in COST_KINDS:
        raise ValueError(f"kind inválido na perna de custo: {leg.kind!r}")
    if leg.side not in ("long", "short"):
        raise ValueError(f"side inválido na perna de custo: {leg.side!r}")
    if isinstance(leg.quantity, bool) or not isinstance(leg.quantity, int):
        raise ValueError(f"quantity precisa ser inteiro de ações: {leg.quantity!r}")
    if leg.quantity <= 0:
        raise ValueError(
            f"quantity precisa ser > 0 em {leg.ticker}: {leg.quantity!r} "
            "(0 não é perna silenciosa)"
        )
    if not isinstance(leg.ticker, str) or not leg.ticker.strip():
        raise ValueError(f"ticker inválido na perna de custo: {leg.ticker!r}")
    if not (math.isfinite(leg.price_brl) and leg.price_brl >= 0.0):
        raise ValueError(f"preço inválido em {leg.ticker}: {leg.price_brl!r}")
    for name, value in (("bid_brl", leg.bid_brl), ("ask_brl", leg.ask_brl)):
        if value is not None and not (math.isfinite(value) and value >= 0.0):
            raise ValueError(f"{name} inválido em {leg.ticker}: {value!r}")
    if leg.volume_brl is not None and not (
        math.isfinite(leg.volume_brl) and leg.volume_brl >= 0.0
    ):
        raise ValueError(f"volume_brl inválido em {leg.ticker}: {leg.volume_brl!r}")
    if isinstance(leg.quote_factor, bool) or not isinstance(leg.quote_factor, int):
        raise ValueError(f"quote_factor inválido em {leg.ticker}: {leg.quote_factor!r}")
    if leg.quote_factor < 1:
        raise ValueError(f"quote_factor precisa ser ≥ 1 em {leg.ticker}: {leg.quote_factor!r}")


def _sum(values: Iterable[float | None]) -> float | None:
    """Soma que **não** engole ausência: um `None` contamina o total."""
    items = list(values)
    if any(value is None for value in items):
        return None
    return float(sum(value for value in items if value is not None))


def _twice(value: float | None) -> float | None:
    """Componente na ida e volta (abertura + encerramento)."""
    return None if value is None else value * ROUND_TRIP_CROSSINGS


__all__ = [
    "CONTRACT_SHARES",
    "COST_KINDS",
    "ROUND_TRIP_CROSSINGS",
    "CostBreakdown",
    "CostConfig",
    "CostInput",
    "FeeRates",
    "LegCost",
    "round_trip_cost",
]
