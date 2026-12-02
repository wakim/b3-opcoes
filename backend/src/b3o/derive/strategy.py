"""Motor de P&L de posição (Fase E de `docs/plano-cobertura-e-execucao.md`) — PURO.

Recebe a **posição já resolvida** (pernas com ticker/vencimento/lado/quantidade e a
trilha de marcas por sessão montada pelo chamador a partir de `metrics_series`) e
devolve marcação diária, P&L no vencimento, métricas do painel e o custo em pontos
de vol. Sem I/O, sem DuckDB, sem `numpy`: só aritmética — o Python calcula, o agente
interpreta, o humano decide.

O que este módulo **não** faz (e não pode passar a fazer sem decisão do dono):

- não escolhe regra, não ordena, não pontua, não sugere e não classifica estrutura
  por atratividade (ADR-023/024). As "baselines" abaixo são **posições canônicas
  incondicionais** de uma família — o denominador contra o qual uma heurística se
  compara depois, nunca uma recomendação;
- não lê `signal_class` nem qualquer saída preditiva;
- não grava nada no lake: não há `model_version` aqui. `strategy_version` é a versão
  da matemática on-demand, como `structure_version` em `derive/structure.py`.

Convenções (cada uma muda o número, por isso estão escritas):

- **preço por ação em R$**, `qty` em **ações** (1 contrato padrão = 100 ações é só
  rótulo; nada é multiplicado por 100). A marca da opção é o **fechamento** do dia
  (`metrics_series.mid / 100`, ADR-017), nunca o meio do book.
- **trilha**: a perna de ação **não** tem `LegPath` — ela é marcada pelo spot da
  própria trilha, que é a única fonte de preço do papel. Só as opções trazem marcas
  por sessão. A primeira sessão precisa de marca em todas as pernas de opção: sem
  preço não se abre posição (`ValueError`, é erro de chamada, não dado ausente).
- **P&L bruto do dia** = variação da marca da posição entre o fechamento anterior e
  o de hoje (+ P&L do hedge, quando há). O dia de entrada vale `0` por construção: a
  posição é aberta no fechamento da primeira sessão da trilha.
- **custo**: `cost_entry_brl`/`cost_exit_brl` são **uma travessia** cada (o
  `one_way_total_brl` de `derive/cost.py`), cobradas na primeira e na última sessão
  da trilha. `derive/cost.py` já devolve ida e volta **à mesma marca**; cobrar o
  `total_brl` nas duas pontas contaria quatro travessias. Sem `cost_exit_brl`, a
  saída custa o mesmo que a entrada (premissa declarada, não medição). Custo
  desconhecido (`None`) → P&L líquido `None` + `cost_missing`: nunca o bruto
  disfarçado de líquido. Custo de saída sem custo de entrada é `ValueError`: meia
  travessia não descreve a ida e volta.
- **perna sem negócio na sessão** (sem linha em `metrics_series`, ou seja, sem
  fechamento no COTAHIST) é marcada pela **última marca** com a flag `mark_stale` —
  nunca zero, nunca salto. O mesmo vale para o spot (`spot_stale`), que é o que
  permite marcar a perna de ação e o hedge.
- **vencimento**: sessão anterior ou igual ao vencimento marca pelo fechamento;
  sessão posterior marca pelo **intrínseco** no spot da última sessão ≤ vencimento
  (`settlement_spot`), com `settled_at_expiry` (+ `settlement_spot_stale` quando esse
  spot veio de marca velha). É liquidação no fechamento, a convenção do projeto.
- **hedge de delta** (`hedge_delta=True`): futuro/ação sintética em **ações do
  papel**, rebalanceada **no fechamento** para zerar o delta da posição
  (`shares = −Σ sign×qty×Δ`, ação com Δ = 1). **Custo do hedge NÃO é modelado**
  (`hedge_mode = "delta_zero_cost"`, `hedge_cost_brl = 0.0` declarado na saída) — a
  Fase C não tem tabela de futuro e inventar uma seria número sem procedência. Quem
  precisa do custo do hedge aplica por fora. Delta ausente numa sessão → não
  rebalanceia naquela sessão (carrega o hedge anterior) e levanta
  `hedge_delta_missing`.
- **P&L no vencimento** = `valor_terminal(s) − prêmio_líquido`, com o prêmio e o
  terminal somados **na ordem das pernas**, exatamente como `derive/structure.py`
  (`_terminal`/`_pnl`). É por isso que a comparação com o `payoff` do
  `structure_eval` fecha em `0.0` e não em `1e-12`: a mesma expressão, a mesma
  ordem, os mesmos floats.
- **resolução do resultado**: 1 ¢ de inconsistência entre call e put custa ~0,21
  ponto de vol no ATM de 20 dias, então o resultado medido por fechamento tem
  resolução de **`VOL_RESOLUTION_PTS` = 1,0 ponto** (ADR-018). Número menor que isso
  é ruído do dado, não da conta.
- **`None` quando falta amostra**, nunca zero silencioso: Sharpe com < 2 dias ou
  variância zero, P5 com < 2 trades, capacidade sem volume, break-even sem vega.

As três famílias canônicas (`BASELINE_FAMILIES`) escolhem o strike ATM pela mesma
regra do projeto (`QueryService._atm_row`): a série de `|Δ|` mais próximo de 0,5, com
desempate pelo strike mais perto da âncora (forward do vencimento quando existe, spot
caso contrário). Para o **straddle** as duas pernas têm de existir no mesmo strike e
a regra vira "o strike onde as duas pernas estão mais perto de 0,5 em |Δ|"
(`max(|Δc−½|, |Δp+½|)`) — a extensão simétrica da mesma ideia, provada contra o
`_atm_row` no script de prova. A âncora só desempata: ela nunca decide o strike.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from b3o.derive.conventions import SESSIONS_PER_YEAR

strategy_version = 1
"""Versão da matemática on-demand (nunca entra no `model_version` — nada é gravado)."""

VOL_RESOLUTION_PTS = 1.0
"""Resolução do P&L medido por fechamento, em pontos de vol (ADR-018)."""

OPTION_KINDS = ("option", "stock")
"""Classes de perna aceitas."""

SIDES = ("long", "short")
"""Lados da perna."""

OPTION_SIDES = ("C", "P")
"""Lado da opção (o mesmo `side` da cadeia)."""

STYLES = ("A", "E")
"""Estilo da opção; `None` (desconhecido) é aceito e só é ecoado."""

BASELINE_FAMILIES = ("covered_call", "long_straddle", "short_straddle")
"""Famílias canônicas, em ordem **alfabética** — nunca por atratividade."""

_EPS = 1e-12
"""Piso para `|vega|` e para variância nula (divisão por zero declarada)."""

MIN_TRADES_SAMPLE = 5
"""Abaixo disso o painel leva `sample_short` (P5/acerto ainda saem com n ≥ 2)."""

MIN_DAYS_SAMPLE = 20
"""Abaixo disso o Sharpe é ruído: o número sai, mas com `sample_short`."""


# --------------------------------------------------------------------------- #
# Posição
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class LegSpec:
    """Uma perna da posição (entrada do motor; nada aqui é I/O).

    `maturity`/`strike_brl`/`option_side` só existem na opção; a perna de ação tem
    `kind="stock"` e os três `None`. `quote_factor` é o `FATCOT` da linha do dia
    (informativo: o preço já é por ação). `style` é `A`/`E`/`None` e **nunca** é
    inferido do ticker (armadilha 6 do AGENTS).
    """

    ticker: str
    kind: str
    """`option` | `stock`."""

    side: str
    """`long` | `short`."""

    qty: int
    """Número de **ações** (> 0). 1 contrato padrão = 100 ações."""

    quote_factor: int = 1
    maturity: date | None = None
    style: str | None = None
    option_side: str | None = None
    """`C` | `P`; `None` em ação."""

    strike_brl: float | None = None
    """Strike em R$ por ação (> 0) na opção; `None` em ação."""

    def __post_init__(self) -> None:
        if self.kind not in OPTION_KINDS:
            raise ValueError(f"kind inválido na perna: {self.kind!r}")
        if self.side not in SIDES:
            raise ValueError(f"side inválido na perna: {self.side!r}")
        if isinstance(self.qty, bool) or not isinstance(self.qty, int):
            raise ValueError(f"qty precisa ser inteiro de ações: {self.qty!r}")
        if self.qty <= 0:
            raise ValueError(
                f"qty precisa ser > 0 em {self.ticker}: {self.qty!r} "
                "(zero não é perna silenciosa)"
            )
        if isinstance(self.quote_factor, bool) or not isinstance(self.quote_factor, int):
            raise ValueError(f"quote_factor inválido em {self.ticker}: {self.quote_factor!r}")
        if self.quote_factor < 1:
            raise ValueError(
                f"quote_factor precisa ser ≥ 1 em {self.ticker}: {self.quote_factor!r}"
            )
        if not isinstance(self.ticker, str) or not self.ticker.strip():
            raise ValueError(f"ticker inválido na perna: {self.ticker!r}")
        if self.kind == "stock":
            if any(
                value is not None
                for value in (self.maturity, self.option_side, self.strike_brl, self.style)
            ):
                raise ValueError(
                    f"perna de ação {self.ticker} não tem vencimento/strike/lado/estilo"
                )
            return
        if not isinstance(self.maturity, date):
            raise ValueError(f"perna de opção {self.ticker} sem vencimento")
        if self.option_side not in OPTION_SIDES:
            raise ValueError(f"lado da opção inválido em {self.ticker}: {self.option_side!r}")
        if self.strike_brl is None or not (
            math.isfinite(self.strike_brl) and self.strike_brl > 0.0
        ):
            raise ValueError(
                f"strike inválido em {self.ticker}: {self.strike_brl!r} "
                "(strike 0 é órfão de grade, não serve para payoff)"
            )
        if self.style is not None and self.style not in STYLES:
            raise ValueError(f"estilo inválido em {self.ticker}: {self.style!r}")


@dataclass(frozen=True, slots=True)
class PositionSpec:
    """A posição: pernas + papel/sessão de entrada/rótulo (só metadado).

    Todas as opções têm de estar no **mesmo vencimento**: o payoff no vencimento é
    avaliado num instante único (mesma regra do `structure_eval`). Ticker repetido é
    erro de forma: duas pernas da mesma série se anulariam em silêncio.
    """

    legs: tuple[LegSpec, ...]
    underlying: str | None = None
    session: date | None = None
    """Sessão de entrada (a primeira da trilha de marcas)."""

    label: str = ""

    def __post_init__(self) -> None:
        if not self.legs:
            raise ValueError("posição sem pernas")
        tickers = [leg.ticker for leg in self.legs]
        duplicated = sorted({ticker for ticker in tickers if tickers.count(ticker) > 1})
        if duplicated:
            raise ValueError(f"ticker repetido na posição: {duplicated}")
        maturities = {leg.maturity for leg in self.legs if leg.kind == "option"}
        if len(maturities) > 1:
            raise ValueError(
                "as opções da posição estão em vencimentos diferentes: "
                + ", ".join(sorted(day.isoformat() for day in maturities if day))
            )
        if self.session is not None and not isinstance(self.session, date):
            raise ValueError(f"sessão inválida na posição: {self.session!r}")

    @property
    def maturity(self) -> date | None:
        """Vencimento único das opções da posição (ou `None` se só há ação)."""
        for leg in self.legs:
            if leg.kind == "option":
                return leg.maturity
        return None

    @property
    def tickers(self) -> tuple[str, ...]:
        """Tickers na ordem das pernas (nunca ordenados por atratividade)."""
        return tuple(leg.ticker for leg in self.legs)

    @property
    def option_tickers(self) -> tuple[str, ...]:
        """Tickers só das opções (as únicas pernas que trazem trilha de marcas)."""
        return tuple(leg.ticker for leg in self.legs if leg.kind == "option")


# --------------------------------------------------------------------------- #
# Trilha de marcas (montada pelo chamador a partir de `metrics_series`)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class LegPoint:
    """Marca de uma perna de opção numa sessão. `close_brl is None` = não negociou.

    `metrics_series` só tem linha em sessão **com negócio**: a ausência de linha é
    ausência de fechamento, e é isso que vira `mark_stale` (última marca), nunca
    zero. `iv_pct` em % a.a., `delta` por ação com o sinal da ponta, `t` em du/252.
    """

    session: date
    close_brl: float | None
    iv_pct: float | None = None
    delta: float | None = None
    t: float | None = None


@dataclass(frozen=True, slots=True)
class LegPath:
    """As marcas de **uma opção**, uma por sessão da `PositionPath` (mesma ordem)."""

    ticker: str
    points: tuple[LegPoint, ...]


@dataclass(frozen=True, slots=True)
class PositionPath:
    """Sessões ordenadas, spot por sessão e uma `LegPath` por **opção** da posição.

    `spot_brl` é o fechamento do papel à vista (mercado `010` antes de `020`) em R$,
    a mesma âncora do `_spot_brl` da camada de consulta. `None` = papel sem negócio
    na sessão; o motor então carrega o último spot com `spot_stale`. A perna de ação
    da posição é marcada por este spot — ela não tem `LegPath` própria (uma fonte de
    preço só).
    """

    sessions: tuple[date, ...]
    spot_brl: tuple[float | None, ...]
    legs: tuple[LegPath, ...]

    def __post_init__(self) -> None:
        if not self.sessions:
            raise ValueError("trilha sem sessões")
        if len(self.spot_brl) != len(self.sessions):
            raise ValueError(
                f"spot por sessão com tamanho {len(self.spot_brl)} != "
                f"{len(self.sessions)} sessões"
            )
        if tuple(sorted(set(self.sessions))) != self.sessions:
            raise ValueError("sessões da trilha precisam ser estritamente crescentes")
        tickers = [leg.ticker for leg in self.legs]
        if len(set(tickers)) != len(tickers):
            raise ValueError(f"trilha com perna repetida: {sorted(tickers)}")
        for leg in self.legs:
            if len(leg.points) != len(self.sessions):
                raise ValueError(
                    f"perna {leg.ticker} tem {len(leg.points)} marcas para "
                    f"{len(self.sessions)} sessões"
                )
            for session, point in zip(self.sessions, leg.points, strict=True):
                if point.session != session:
                    raise ValueError(
                        f"marca de {leg.ticker} datada de {point.session} na sessão {session}"
                    )
                if point.close_brl is not None and not (
                    math.isfinite(point.close_brl) and point.close_brl >= 0.0
                ):
                    raise ValueError(
                        f"marca inválida em {leg.ticker} ({session}): {point.close_brl!r}"
                    )


# --------------------------------------------------------------------------- #
# Saídas
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class PnlRow:
    """Uma sessão da marcação: marca, P&L bruto/custo/líquido, delta e hedge."""

    session: date
    mark_brl: float
    """Valor da posição no fechamento (Σ sign×qty×marca), em R$."""

    gross_pnl_brl: float
    """Variação de marca da sessão (+ P&L do hedge, quando ligado)."""

    cost_brl: float | None
    """Custo **da sessão** (entrada na primeira, saída na última)."""

    net_pnl_brl: float | None
    """`gross − cost`; `None` quando o custo não é conhecido."""

    delta: float | None
    """Delta da posição em ações (`None` se alguma opção estiver sem Δ)."""

    hedge_shares: float | None
    """Ações do hedge sintético no fechamento (`None` sem hedge)."""

    hedge_pnl_brl: float | None
    """P&L do hedge no intervalo que termina nesta sessão (`None` sem hedge)."""

    flags: tuple[str, ...] = ()
    """Flags **da sessão** (`mark_stale`, `spot_stale`, `settled_at_expiry`, …)."""


@dataclass(frozen=True, slots=True)
class PnlPath:
    """Marcação diária de **uma** posição (o objeto que vira um trade do painel).

    `gross_premium_brl` é o financeiro bruto da entrada (Σ |marca × qty| de todas as
    pernas) — denominador de turnover e de capacidade, não prêmio de opção.
    """

    label: str
    sessions: tuple[date, ...]
    rows: tuple[PnlRow, ...]
    net_brl: tuple[float | None, ...]
    gross_total_brl: float
    net_total_brl: float | None
    gross_premium_brl: float
    hedge_mode: str
    hedge_cost_brl: float | None = None
    flags: tuple[str, ...] = ()

    def as_trade_series(self, capacity_ratio: float | None = None) -> TradeSeries:
        """Vira um trade do painel de `metrics` (sem perder as flags do caminho)."""
        return TradeSeries(
            label=self.label,
            sessions=self.sessions,
            net_brl=self.net_brl,
            gross_notional_brl=self.gross_premium_brl,
            capacity_ratio=capacity_ratio,
            flags=self.flags,
        )


@dataclass(frozen=True, slots=True)
class ExpiryPnl:
    """P&L no vencimento num spot: `terminal(s) − prêmio_líquido` (R$)."""

    spot_brl: float
    terminal_brl: float
    net_premium_brl: float
    pnl_brl: float
    expiry_reached: bool
    """A última sessão da trilha é ≥ o vencimento (o spot é o de liquidação)?"""

    flags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TradeSeries:
    """Um trade do painel: P&L líquido diário + financeiro bruto + capacidade."""

    label: str
    sessions: tuple[date, ...]
    net_brl: tuple[float | None, ...]
    gross_notional_brl: float | None = None
    capacity_ratio: float | None = None
    """Quantas vezes o tamanho da posição cabe no volume da sessão (proxy)."""

    flags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.sessions:
            raise ValueError(f"trade {self.label!r} sem sessões")
        if len(self.net_brl) != len(self.sessions):
            raise ValueError(
                f"trade {self.label!r}: {len(self.net_brl)} P&L para "
                f"{len(self.sessions)} sessões"
            )
        for value in self.net_brl:
            if value is not None and not math.isfinite(value):
                raise ValueError(f"trade {self.label!r}: P&L não finito ({value!r})")
        for value in (self.gross_notional_brl, self.capacity_ratio):
            if value is not None and not math.isfinite(value):
                raise ValueError(f"trade {self.label!r}: valor não finito ({value!r})")

    @property
    def net_total_brl(self) -> float | None:
        """P&L líquido do trade; `None` se algum dia não tem líquido conhecido."""
        if any(value is None for value in self.net_brl):
            return None
        return float(sum(value for value in self.net_brl if value is not None))


@dataclass(frozen=True, slots=True)
class PnlMetrics:
    """Painel de P&L de um conjunto de trades — números, nenhum ranking.

    Convenções (todas declaradas porque cada uma muda o número):

    - o **Sharpe** usa a série diária **concatenada** dos trades na ordem dada
      (dias sobrepostos não são consolidados — o chamador passa trades disjuntos ou
      uma série única), média/desvio-padrão **amostral** (`n−1`) × `√252`; dia com
      líquido desconhecido fica fora da série do Sharpe e levanta `net_incomplete`;
    - o **drawdown** é o pior recuo da curva de P&L líquido acumulado (em R$,
      começando em 0); o percentual só existe com `capital_brl`;
    - **P5** é o 5º percentil (interpolação linear) do P&L líquido **por trade** —
      a cauda ruim do trade, não do dia;
    - **acerto** = fração de trades com P&L líquido **> 0** (empate não é acerto);
    - **turnover** = Σ do financeiro bruto de entrada (Σ |marca × qty|);
    - **capacidade** = menor "quantas vezes o tamanho cabe no volume da sessão"
      entre os trades (proxy declarado, não impacto estimado).
    """

    n_trades: int
    n_days: int
    net_pnl_by_trade_brl: tuple[float | None, ...]
    net_total_brl: float | None
    sharpe_annualized: float | None
    max_drawdown_brl: float | None
    max_drawdown_pct: float | None
    p5_trade_brl: float | None
    hit_rate: float | None
    turnover_brl: float | None
    capacity_ratio: float | None
    flags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VolBreakeven:
    """Round-trip em **pontos de vol**: `custo / vega da posição`."""

    points: float | None
    cost_brl: float | None
    position_vega_brl: float | None
    flags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CapacityLeg:
    """Capacidade de uma perna: `volume financeiro / financeiro da perna`."""

    ticker: str
    price_brl: float
    notional_brl: float
    volume_brl: float | None
    ratio: float | None


@dataclass(frozen=True, slots=True)
class Capacity:
    """Quantas vezes a posição cabe no volume da sessão (a menor perna manda)."""

    ratio: float | None
    limiting_ticker: str | None
    legs: tuple[CapacityLeg, ...]
    flags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class StrikeQuote:
    """Uma série de um vencimento com preço/IV/Δ — insumo da escolha ATM."""

    ticker: str
    side: str
    """`C` | `P`."""

    strike_brl: float
    close_brl: float
    iv_pct: float | None
    delta: float | None
    style: str | None = None
    quote_factor: int = 1

    def __post_init__(self) -> None:
        if self.side not in OPTION_SIDES:
            raise ValueError(f"lado inválido em {self.ticker}: {self.side!r}")
        if not (math.isfinite(self.strike_brl) and self.strike_brl > 0.0):
            raise ValueError(f"strike inválido em {self.ticker}: {self.strike_brl!r}")


# --------------------------------------------------------------------------- #
# P&L
# --------------------------------------------------------------------------- #


def daily_pnl(
    spec: PositionSpec,
    path: PositionPath,
    cost_entry_brl: float | None = None,
    cost_exit_brl: float | None = None,
    *,
    hedge_delta: bool = False,
) -> PnlPath:
    """Marcação pelo fechamento, sessão a sessão, com custo e hedge opcionais.

    A posição é aberta no fechamento da **primeira** sessão da trilha (o dia vale
    P&L 0) e a marca de cada dia é o fechamento (ou a última marca, se a perna não
    negociou: `mark_stale`). `cost_entry_brl` é cobrado na primeira sessão e
    `cost_exit_brl` na última; sem `cost_exit_brl` a saída custa o mesmo que a
    entrada. Custo `None` → `net_pnl_brl = None` + `cost_missing`.

    `hedge_delta=True` liga o hedge sintético de delta (rebalanceado no fechamento,
    **custo zero declarado** — ver o docstring do módulo). Sem hedge, `hedge_*` são
    `None` e `hedge_mode = "none"`.
    """
    _validate_path_for(spec, path)
    for name, value in (("cost_entry_brl", cost_entry_brl), ("cost_exit_brl", cost_exit_brl)):
        if value is not None and not (math.isfinite(value) and value >= 0.0):
            raise ValueError(f"{name} inválido: {value!r}")
    if cost_entry_brl is None and cost_exit_brl is not None:
        raise ValueError(
            "custo de saída sem custo de entrada: meia travessia não descreve a ida e volta"
        )

    flags: set[str] = set()
    sessions = path.sessions
    spots, spot_flags = _spot_series(path)
    flags.update(flag for day_flags in spot_flags for flag in day_flags)

    marks: dict[str, list[float]] = {}
    mark_flags: dict[str, tuple[tuple[str, ...], ...]] = {}
    for leg in spec.legs:
        if leg.kind == "stock":
            marks[leg.ticker] = list(spots)
            mark_flags[leg.ticker] = spot_flags
            continue
        leg_path = _leg_path(path, leg)
        series, day_flags = _mark_series(leg, leg_path, sessions, spots)
        marks[leg.ticker] = series
        mark_flags[leg.ticker] = day_flags

    deltas = {
        leg.ticker: _delta_series(_leg_path(path, leg))
        for leg in spec.legs
        if leg.kind == "option"
    }

    exit_cost = cost_entry_brl if cost_exit_brl is None else cost_exit_brl
    last_index = len(sessions) - 1
    cost_known = cost_entry_brl is not None

    rows: list[PnlRow] = []
    previous_mark: float | None = None
    previous_spot: float | None = None
    hedge_shares: float | None = 0.0 if hedge_delta else None

    for index, session in enumerate(sessions):
        row_flags: list[str] = [
            flag for leg in spec.legs for flag in mark_flags[leg.ticker][index]
        ]
        position_mark = sum(
            _sign(leg.side) * leg.qty * marks[leg.ticker][index] for leg in spec.legs
        )
        position_delta = _position_delta(
            spec, deltas, index, flags if hedge_delta else None
        )
        gross = 0.0 if previous_mark is None else position_mark - previous_mark

        hedge_pnl: float | None = None
        if hedge_delta:
            if previous_spot is not None and hedge_shares is not None:
                hedge_pnl = hedge_shares * (spots[index] - previous_spot)
                gross += hedge_pnl
            else:
                hedge_pnl = 0.0
            if position_delta is not None:
                hedge_shares = -position_delta
            elif hedge_shares is None:  # pragma: no cover — hedge_shares começa em 0.0
                hedge_shares = 0.0

        cost: float | None = None
        if cost_known:
            cost = 0.0
            if index == 0 and cost_entry_brl is not None:
                cost += cost_entry_brl
            if index == last_index and exit_cost is not None:
                cost += exit_cost
        net: float | None = None if cost is None else gross - cost

        rows.append(
            PnlRow(
                session=session,
                mark_brl=position_mark,
                gross_pnl_brl=gross,
                cost_brl=cost,
                net_pnl_brl=net,
                delta=position_delta,
                hedge_shares=hedge_shares if hedge_delta else None,
                hedge_pnl_brl=hedge_pnl if hedge_delta else None,
                flags=tuple(sorted(set(row_flags))),
            )
        )
        previous_mark = position_mark
        previous_spot = spots[index]

    if not cost_known:
        flags.add("cost_missing")
    net_series = tuple(row.net_pnl_brl for row in rows)
    net_total: float | None = None
    if all(value is not None for value in net_series):
        net_total = float(sum(value for value in net_series if value is not None))
    gross_total = rows[-1].mark_brl - rows[0].mark_brl
    if hedge_delta:
        gross_total += sum(row.hedge_pnl_brl or 0.0 for row in rows[1:])

    entry_marks = {leg.ticker: marks[leg.ticker][0] for leg in spec.legs}
    gross_premium = sum(abs(entry_marks[leg.ticker] * leg.qty) for leg in spec.legs)

    return PnlPath(
        label=spec.label or _default_label(spec),
        sessions=sessions,
        rows=tuple(rows),
        net_brl=net_series,
        gross_total_brl=gross_total,
        net_total_brl=net_total,
        gross_premium_brl=gross_premium,
        hedge_mode="delta_zero_cost" if hedge_delta else "none",
        hedge_cost_brl=0.0 if hedge_delta else None,
        flags=tuple(sorted(flags)),
    )


def pnl_at_expiry(
    spec: PositionSpec, path: PositionPath, spot_brl: float | None = None
) -> ExpiryPnl:
    """`valor_terminal(s) − prêmio_líquido` no vencimento (R$).

    `spot_brl` é o spot de liquidação; omitido, usa o **último spot da trilha**.
    O prêmio é a marca da primeira sessão (a entrada) e o terminal usa só
    intrínseco (`max(s−K,0)` na call, `max(K−s,0)` na put, `s` na ação) — a mesma
    conta, na mesma ordem de pernas, de `derive/structure.py::_pnl`, para a
    comparação campo a campo fechar em `0.0`.
    """
    _validate_path_for(spec, path)
    spots, _ = _spot_series(path)
    if spot_brl is None:
        spot_brl = spots[-1]
    if spot_brl is None or not (math.isfinite(spot_brl) and spot_brl >= 0.0):
        raise ValueError(f"spot inválido para o vencimento: {spot_brl!r}")

    premium = 0.0
    terminal = 0.0
    for leg in spec.legs:
        if leg.kind == "stock":
            entry = spots[0]
        else:
            entry = _leg_path(path, leg).points[0].close_brl
        if entry is None:
            raise ValueError(
                f"perna {leg.ticker} sem marca na sessão de entrada "
                f"({path.sessions[0]}): não existe prêmio"
            )
        premium += _sign(leg.side) * leg.qty * entry
        terminal += _sign(leg.side) * leg.qty * _terminal_value(leg, spot_brl)

    maturity = spec.maturity
    reached = maturity is None or path.sessions[-1] >= maturity
    flags: tuple[str, ...] = ()
    if maturity is not None and not reached:
        flags = ("before_expiry",)
    return ExpiryPnl(
        spot_brl=spot_brl,
        terminal_brl=terminal,
        net_premium_brl=premium,
        pnl_brl=terminal - premium,
        expiry_reached=reached,
        flags=flags,
    )


# --------------------------------------------------------------------------- #
# Painel de P&L
# --------------------------------------------------------------------------- #


def metrics(
    trades: Sequence[TradeSeries], *, capital_brl: float | None = None
) -> PnlMetrics:
    """Sharpe, drawdown, P5, acerto, turnover e capacidade — com `None` sem amostra.

    `trades` vazia é resposta legítima (painel vazio + `no_trades`), não exceção:
    nenhum número é inventado para preencher tabela. `capital_brl` só entra no
    drawdown percentual; sem ele, `max_drawdown_pct` é `None` (não zero).
    """
    if capital_brl is not None and not (
        math.isfinite(capital_brl) and capital_brl > 0.0
    ):
        raise ValueError(f"capital inválido: {capital_brl!r}")

    flags: set[str] = {flag for trade in trades for flag in trade.flags}
    resolved = tuple(trades)
    if not resolved:
        return PnlMetrics(
            n_trades=0,
            n_days=0,
            net_pnl_by_trade_brl=(),
            net_total_brl=None,
            sharpe_annualized=None,
            max_drawdown_brl=None,
            max_drawdown_pct=None,
            p5_trade_brl=None,
            hit_rate=None,
            turnover_brl=None,
            capacity_ratio=None,
            flags=("no_trades",),
        )

    trade_pnl = tuple(trade.net_total_brl for trade in resolved)
    known_trades = [value for value in trade_pnl if value is not None]
    if len(known_trades) != len(trade_pnl):
        flags.add("net_incomplete")

    daily: list[float] = []
    for trade in resolved:
        daily.extend(value for value in trade.net_brl if value is not None)
    n_days = len(daily)

    if len(known_trades) < MIN_TRADES_SAMPLE or n_days < MIN_DAYS_SAMPLE:
        flags.add("sample_short")

    net_total = float(sum(known_trades)) if len(known_trades) == len(trade_pnl) else None

    sharpe: float | None = None
    if n_days < 2:
        flags.add("sharpe_unavailable")
    else:
        mean = sum(daily) / n_days
        variance = sum((value - mean) ** 2 for value in daily) / (n_days - 1)
        if variance <= _EPS:
            flags.add("zero_variance")
        else:
            sharpe = mean / math.sqrt(variance) * math.sqrt(SESSIONS_PER_YEAR)

    max_dd: float | None = None
    if daily:
        cumulative = 0.0
        peak = 0.0
        max_dd = 0.0
        for value in daily:
            cumulative += value
            peak = max(peak, cumulative)
            max_dd = max(max_dd, peak - cumulative)
    max_dd_pct: float | None = None
    if max_dd is not None and capital_brl is not None:
        max_dd_pct = max_dd / capital_brl * 100.0

    p5: float | None = None
    if len(known_trades) < 2:
        flags.add("p5_unavailable")
    else:
        p5 = _percentile(known_trades, 0.05)

    hit: float | None = None
    if known_trades:
        hit = sum(1 for value in known_trades if value > 0.0) / len(known_trades)

    notionals = [trade.gross_notional_brl for trade in resolved]
    turnover: float | None = None
    if all(value is not None for value in notionals):
        turnover = float(sum(value for value in notionals if value is not None))
    else:
        flags.add("turnover_unavailable")

    ratios = [trade.capacity_ratio for trade in resolved if trade.capacity_ratio is not None]
    capacity_ratio = min(ratios) if ratios else None
    if capacity_ratio is None:
        flags.add("capacity_unavailable")

    return PnlMetrics(
        n_trades=len(resolved),
        n_days=n_days,
        net_pnl_by_trade_brl=trade_pnl,
        net_total_brl=net_total,
        sharpe_annualized=sharpe,
        max_drawdown_brl=max_dd,
        max_drawdown_pct=max_dd_pct,
        p5_trade_brl=p5,
        hit_rate=hit,
        turnover_brl=turnover,
        capacity_ratio=capacity_ratio,
        flags=tuple(sorted(flags)),
    )


def capacity(
    spec: PositionSpec,
    prices_brl: Mapping[str, float],
    volumes_brl: Mapping[str, float | None],
) -> Capacity:
    """Quantas vezes a posição cabe no **volume financeiro** da sessão (proxy).

    `ratio = volume_brl / (preço × qty)` por perna; a posição inteira é limitada
    pela perna que menos cabe. É proxy declarado — não é impacto estimado nem
    profundidade de book (a Fase C faz o mesmo para slippage). Volume ausente →
    `None` + `volume_missing`, nunca zero.
    """
    flags: set[str] = set()
    rows: list[CapacityLeg] = []
    for leg in spec.legs:
        price = prices_brl.get(leg.ticker)
        if price is None or not (math.isfinite(price) and price > 0.0):
            raise ValueError(f"preço ausente/inválido para {leg.ticker}: {price!r}")
        notional = price * leg.qty
        volume = volumes_brl.get(leg.ticker)
        if volume is None:
            flags.add("volume_missing")
            ratio: float | None = None
        elif not (math.isfinite(volume) and volume >= 0.0):
            raise ValueError(f"volume inválido para {leg.ticker}: {volume!r}")
        else:
            ratio = volume / notional
        rows.append(
            CapacityLeg(
                ticker=leg.ticker,
                price_brl=price,
                notional_brl=notional,
                volume_brl=volume,
                ratio=ratio,
            )
        )
    limiting: CapacityLeg | None = None
    best: float | None = None
    for row in rows:
        if row.ratio is None:
            continue
        if best is None or row.ratio < best:
            best, limiting = row.ratio, row
    return Capacity(
        ratio=None if limiting is None else limiting.ratio,
        limiting_ticker=None if limiting is None else limiting.ticker,
        legs=tuple(rows),
        flags=tuple(sorted(flags)),
    )


# --------------------------------------------------------------------------- #
# Custo em pontos de vol
# --------------------------------------------------------------------------- #


def position_vega_brl(
    spec: PositionSpec, vega_by_ticker: Mapping[str, float | None]
) -> float | None:
    """Vega da posição em R$ por **1 ponto** de vol: `Σ sign×qty×vega`.

    Aceita o vega por ação como gravado em `metrics_series`. Vega ausente numa perna
    de opção → `None` (soma parcial seria mentira); perna de ação tem vega 0.
    """
    total = 0.0
    for leg in spec.legs:
        if leg.kind == "stock":
            continue
        vega = vega_by_ticker.get(leg.ticker)
        if vega is None or not math.isfinite(vega):
            return None
        total += _sign(leg.side) * leg.qty * vega
    return total


def cost_breakeven_vol_points(
    cost_brl: float | None, vega_brl: float | None, qty: int = 1
) -> VolBreakeven:
    """Quantos **pontos de vol** o round-trip consome: `custo / (|vega| × qty)`.

    `vega_brl` é o vega **por ação** por ponto (R$/ação/ponto) e `qty` o número de
    ações; para a posição inteira passe o vega da posição (`position_vega_brl`) com
    `qty=1`. O sinal do vega não muda a magnitude: o número é a distância, não a
    direção (direção seria alegação, e o produto não faz).
    """
    if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
        raise ValueError(f"qty inválida no break-even: {qty!r}")
    if cost_brl is not None and not (math.isfinite(cost_brl) and cost_brl >= 0.0):
        raise ValueError(f"custo inválido no break-even: {cost_brl!r}")
    flags: list[str] = []
    if cost_brl is None:
        flags.append("no_cost")
    if vega_brl is None or not math.isfinite(vega_brl):
        flags.append("no_vega")
    position_vega = (
        None
        if vega_brl is None or not math.isfinite(vega_brl)
        else vega_brl * qty
    )
    if cost_brl is None or position_vega is None:
        return VolBreakeven(None, cost_brl, position_vega, tuple(flags))
    if abs(position_vega) <= _EPS:
        flags.append("vega_zero")
        return VolBreakeven(None, cost_brl, position_vega, tuple(flags))
    return VolBreakeven(cost_brl / abs(position_vega), cost_brl, position_vega, tuple(flags))


# --------------------------------------------------------------------------- #
# Escolha do strike ATM (mesma regra do projeto) e baselines canônicas
# --------------------------------------------------------------------------- #


def atm_leg(
    quotes: Sequence[StrikeQuote],
    *,
    side: str | None = None,
    reference_brl: float | None = None,
) -> StrikeQuote | None:
    """Série de `|Δ|` mais próximo de 0,5 — a chave do `QueryService._atm_row`.

    Só concorrem séries **com IV e Δ gravados** (sem eles não há dinheiro a medir).
    Desempate: strike mais perto de `reference_brl` (forward do vencimento ou spot);
    depois strike menor e ticker (determinismo). `side` restringe a call/put — a
    coberta precisa da call, e `None` aceita as duas, como `_atm_row`.
    """
    if side is not None and side not in OPTION_SIDES:
        raise ValueError(f"lado inválido na escolha ATM: {side!r}")
    candidates = [
        quote
        for quote in quotes
        if quote.iv_pct is not None
        and quote.delta is not None
        and (side is None or quote.side == side)
    ]
    if not candidates:
        return None
    anchor = reference_brl if reference_brl is not None and reference_brl > 0.0 else None
    return min(candidates, key=lambda quote: _atm_key(quote, anchor))


def atm_straddle(
    quotes: Sequence[StrikeQuote], *, reference_brl: float | None = None
) -> tuple[StrikeQuote, StrikeQuote] | None:
    """Par call+put **do mesmo strike** mais perto de Δ = ±0,5.

    Extensão simétrica de `atm_leg`: exige as duas pernas com IV e Δ no mesmo
    strike e minimiza `max(|Δc − ½|, |Δp + ½|)` — o strike onde a soma dos deltas
    fica mais perto de zero, que é a definição de straddle no dinheiro. Desempate
    pela âncora (forward/spot), depois pelo strike. Sem par completo → `None`
    (não se monta straddle com perna emprestada de outro strike).
    """
    by_strike: dict[float, dict[str, StrikeQuote]] = {}
    for quote in quotes:
        if quote.iv_pct is None or quote.delta is None:
            continue
        by_strike.setdefault(quote.strike_brl, {})[quote.side] = quote
    pairs = [
        (strike, legs["C"], legs["P"])
        for strike, legs in by_strike.items()
        if "C" in legs and "P" in legs
    ]
    if not pairs:
        return None
    anchor = reference_brl if reference_brl is not None and reference_brl > 0.0 else None

    def key(item: tuple[float, StrikeQuote, StrikeQuote]) -> tuple[float, float, float]:
        strike, call, put = item
        distance = max(abs(abs(call.delta or 0.0) - 0.5), abs(abs(put.delta or 0.0) - 0.5))
        tie = abs(strike - anchor) if anchor is not None else 0.0
        return (distance, tie, strike)

    _, call, put = min(pairs, key=key)
    return call, put


def baseline_short_straddle(
    underlying: str,
    session: date,
    maturity: date,
    quotes: Sequence[StrikeQuote],
    *,
    qty: int = 100,
    reference_brl: float | None = None,
) -> PositionSpec:
    """Canônica "vender sempre o straddle ATM": call + put vendidas no ATM.

    Não é regra nem sinal: é a posição **incondicional** da família, a mesma em toda
    sessão do papel. Levanta `ValueError` quando não existe par ATM nas quotes
    recebidas (a ausência é dado, não motivo para escolher outro strike).
    """
    pair = atm_straddle(quotes, reference_brl=reference_brl)
    if pair is None:
        raise ValueError(
            f"{underlying} {maturity.isoformat()} sem par call+put com IV/Δ: "
            "não há straddle ATM a montar"
        )
    call, put = pair
    return PositionSpec(
        legs=(
            _quote_leg(call, maturity, "short", qty),
            _quote_leg(put, maturity, "short", qty),
        ),
        underlying=underlying,
        session=session,
        label=(
            f"{underlying} {session.isoformat()} short_straddle "
            f"{maturity.isoformat()} K {call.strike_brl:.2f}"
        ),
    )


def baseline_long_straddle(
    underlying: str,
    session: date,
    maturity: date,
    quotes: Sequence[StrikeQuote],
    *,
    qty: int = 100,
    reference_brl: float | None = None,
) -> PositionSpec:
    """Canônica "comprar sempre o straddle ATM" (mesmo par, lado comprado)."""
    pair = atm_straddle(quotes, reference_brl=reference_brl)
    if pair is None:
        raise ValueError(
            f"{underlying} {maturity.isoformat()} sem par call+put com IV/Δ: "
            "não há straddle ATM a montar"
        )
    call, put = pair
    return PositionSpec(
        legs=(
            _quote_leg(call, maturity, "long", qty),
            _quote_leg(put, maturity, "long", qty),
        ),
        underlying=underlying,
        session=session,
        label=(
            f"{underlying} {session.isoformat()} long_straddle "
            f"{maturity.isoformat()} K {call.strike_brl:.2f}"
        ),
    )


def baseline_covered_call(
    underlying: str,
    session: date,
    maturity: date,
    quotes: Sequence[StrikeQuote],
    *,
    qty: int = 100,
    reference_brl: float | None = None,
    stock_quote_factor: int = 1,
) -> PositionSpec:
    """Canônica "coberta sempre": `qty` ações compradas + call ATM vendida.

    A perna de ação é o **próprio papel** (ticker = `underlying`, sem vencimento) e
    a call é a de `|Δ|` mais próximo de 0,5 no vencimento pedido.
    """
    quote = atm_leg(quotes, side="C", reference_brl=reference_brl)
    if quote is None:
        raise ValueError(
            f"{underlying} {maturity.isoformat()} sem call com IV/Δ: "
            "não há coberta ATM a montar"
        )
    return PositionSpec(
        legs=(
            LegSpec(
                ticker=underlying,
                kind="stock",
                side="long",
                qty=qty,
                quote_factor=stock_quote_factor,
            ),
            _quote_leg(quote, maturity, "short", qty),
        ),
        underlying=underlying,
        session=session,
        label=(
            f"{underlying} {session.isoformat()} covered_call "
            f"{maturity.isoformat()} K {quote.strike_brl:.2f}"
        ),
    )


BASELINES = {
    "covered_call": baseline_covered_call,
    "long_straddle": baseline_long_straddle,
    "short_straddle": baseline_short_straddle,
}
"""`família -> construtor da posição canônica`. Chaves em `BASELINE_FAMILIES`."""


# --------------------------------------------------------------------------- #
# Internos
# --------------------------------------------------------------------------- #


def _sign(side: str) -> float:
    """`+1` em long, `−1` em short (única fonte do sinal da perna)."""
    return 1.0 if side == "long" else -1.0


def _terminal_value(leg: LegSpec, spot_brl: float) -> float:
    """Valor terminal por ação em `spot_brl` (contrato §3.1 do `structure_eval`)."""
    if leg.kind == "stock":
        return spot_brl
    strike = leg.strike_brl or 0.0
    if leg.option_side == "C":
        return max(spot_brl - strike, 0.0)
    return max(strike - spot_brl, 0.0)


def _default_label(spec: PositionSpec) -> str:
    """Rótulo determinístico (papel + sessão + pernas), nunca uma nota."""
    paper = spec.underlying or spec.legs[0].ticker
    session = spec.session.isoformat() if spec.session is not None else "?"
    legs = " ".join(f"{leg.side}:{leg.ticker}" for leg in spec.legs)
    return f"{paper} {session} {legs}"


def _validate_path_for(spec: PositionSpec, path: PositionPath) -> None:
    """A trilha tem exatamente as **opções** da posição (nem a mais, nem a menos)."""
    spec_tickers = set(spec.option_tickers)
    path_tickers = {leg.ticker for leg in path.legs}
    if spec_tickers != path_tickers:
        missing = sorted(spec_tickers - path_tickers)
        extra = sorted(path_tickers - spec_tickers)
        raise ValueError(
            f"trilha não casa com as opções da posição: faltam {missing}, sobram {extra}"
        )


def _leg_path(path: PositionPath, leg: LegSpec) -> LegPath:
    """A `LegPath` da perna de opção (a validação já garantiu 1:1)."""
    for item in path.legs:
        if item.ticker == leg.ticker:
            return item
    raise ValueError(f"perna {leg.ticker} ausente da trilha")  # pragma: no cover


def _spot_series(
    path: PositionPath,
) -> tuple[list[float], tuple[tuple[str, ...], ...]]:
    """Spot por sessão com a regra de marca velha (nunca zero, nunca salto)."""
    spots: list[float] = []
    day_flags: list[tuple[str, ...]] = []
    last: float | None = None
    for session, spot in zip(path.sessions, path.spot_brl, strict=True):
        if spot is not None:
            last = spot
            spots.append(spot)
            day_flags.append(())
        elif last is not None:
            spots.append(last)
            day_flags.append(("spot_stale",))
        else:
            raise ValueError(
                f"spot ausente até {session.isoformat()}: a posição não tem âncora "
                "para marcar ação nem hedge"
            )
    return spots, tuple(day_flags)


def _mark_series(
    leg: LegSpec,
    leg_path: LegPath,
    sessions: Sequence[date],
    spots: Sequence[float],
) -> tuple[list[float], tuple[tuple[str, ...], ...]]:
    """Marca por sessão: fechamento, última marca (`mark_stale`) ou intrínseco.

    Sessão depois do vencimento vale intrínseco no spot da última sessão ≤
    vencimento (`settlement_spot`), a liquidação no fechamento.
    """
    marks: list[float] = []
    day_flags: list[tuple[str, ...]] = []
    last: float | None = None
    for index, session in enumerate(sessions):
        point = leg_path.points[index]
        if leg.maturity is not None and session > leg.maturity:
            settlement, settlement_flags = _settlement_spot(sessions, spots, leg.maturity)
            marks.append(_terminal_value(leg, settlement))
            day_flags.append(("settled_at_expiry", *settlement_flags))
            continue
        if point.close_brl is not None:
            last = point.close_brl
            day_flags.append(())
        elif last is not None:
            day_flags.append(("mark_stale",))
        else:
            raise ValueError(
                f"perna {leg.ticker} sem marca até {session.isoformat()}: não se "
                "abre posição sem preço"
            )
        marks.append(last)
    return marks, tuple(day_flags)


def _settlement_spot(
    sessions: Sequence[date], spots: Sequence[float], maturity: date
) -> tuple[float, tuple[str, ...]]:
    """Spot da última sessão ≤ vencimento (o fechamento do dia de liquidação)."""
    candidates = [index for index, session in enumerate(sessions) if session <= maturity]
    if not candidates:
        raise ValueError(
            f"trilha começa depois do vencimento {maturity.isoformat()}: "
            "não há spot de liquidação"
        )
    index = max(candidates)
    flags: tuple[str, ...] = () if sessions[index] == maturity else ("settlement_spot_stale",)
    return spots[index], flags


def _delta_series(leg_path: LegPath) -> list[float | None]:
    """Δ por sessão como gravado (`None` quando a série não tem Δ naquele dia)."""
    return [point.delta for point in leg_path.points]


def _position_delta(
    spec: PositionSpec,
    deltas: Mapping[str, Sequence[float | None]],
    index: int,
    flags: set[str] | None,
) -> float | None:
    """`Σ sign×qty×Δ` (ação Δ = 1); `None` se alguma opção estiver sem Δ."""
    total = 0.0
    for leg in spec.legs:
        if leg.kind == "stock":
            total += _sign(leg.side) * leg.qty
            continue
        delta = deltas[leg.ticker][index]
        if delta is None:
            if flags is not None:
                flags.add("hedge_delta_missing")
            return None
        total += _sign(leg.side) * leg.qty * delta
    return total


def _atm_key(quote: StrikeQuote, anchor: float | None) -> tuple[float, float, float, str]:
    """Chave de `_atm_row`: `(|Δ|−½)`, distância à âncora, strike, ticker."""
    distance = abs(abs(quote.delta or 0.0) - 0.5)
    tie = abs(quote.strike_brl - anchor) if anchor is not None else 0.0
    return (distance, tie, quote.strike_brl, quote.ticker)


def _quote_leg(quote: StrikeQuote, maturity: date, side: str, qty: int) -> LegSpec:
    """Perna de opção a partir da série escolhida."""
    return LegSpec(
        ticker=quote.ticker,
        kind="option",
        side=side,
        qty=qty,
        quote_factor=quote.quote_factor,
        maturity=maturity,
        style=quote.style,
        option_side=quote.side,
        strike_brl=quote.strike_brl,
    )


def _percentile(values: Sequence[float], q: float) -> float:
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


__all__ = [
    "BASELINES",
    "BASELINE_FAMILIES",
    "MIN_DAYS_SAMPLE",
    "MIN_TRADES_SAMPLE",
    "OPTION_KINDS",
    "OPTION_SIDES",
    "SIDES",
    "STYLES",
    "VOL_RESOLUTION_PTS",
    "Capacity",
    "CapacityLeg",
    "ExpiryPnl",
    "LegPath",
    "LegPoint",
    "LegSpec",
    "PnlMetrics",
    "PnlPath",
    "PnlRow",
    "PositionPath",
    "PositionSpec",
    "StrikeQuote",
    "TradeSeries",
    "VolBreakeven",
    "atm_leg",
    "atm_straddle",
    "baseline_covered_call",
    "baseline_long_straddle",
    "baseline_short_straddle",
    "capacity",
    "cost_breakeven_vol_points",
    "daily_pnl",
    "metrics",
    "pnl_at_expiry",
    "position_vega_brl",
    "strategy_version",
]
