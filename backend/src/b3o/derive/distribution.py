"""Distribuição dos retornos, beta e câmbio do papel (F15.6, contrato §4.3/§4.4) — PURO.

Este módulo é **vetorial**: cada função pública devolve um ``numpy.ndarray`` de
``len(adj.dates)`` posições, onde a posição ``i`` é o valor da métrica na sessão
``adj.dates[i]`` calculado só com barras até ``i`` (contrato §4.12: "vetores de
todos os indicadores → para cada sessão ``d`` pedida, ler os valores na posição
de ``d``"). Ausência de história ou de dado é ``np.nan`` — **nunca** ``0.0``
(regra 3 do contrato: falha explícita, sem zero silencioso).

Unidades (regra 8 do contrato): ``_pct`` = porcento (0–100, não fração);
``_pp`` = pontos percentuais de retorno; ``rv_*`` = % a.a. base 252; ``beta``,
``corr`` e ``skew``/``exkurt`` são adimensionais. Preço chega em **R$** (a
conversão de centavos é da borda, ``/100``) e serve só como razão — nenhuma
fórmula aqui depende da escala absoluta de preço.

Entrada: o chamador passa a **série ajustada** de ``derive/adjust.py`` (F15.4)
como objeto *duck typed* (``_Bars``, um ``Protocol``): ``dates``, ``open``,
``high``, ``low``, ``close``, ``avg``, ``qty``, ``volume_brl``. Este módulo **não**
importa ``b3o.derive.adjust`` — não há acoplamento entre os dois pacotes e um
``dataclass`` próprio do chamador serve. Como toda a §4.3/§4.4 é invariante à
escala (§4.1.6), o pipeline pode alimentar tanto a série final quanto o snapshot
de uma sessão passada e obtém o mesmo número.

Precondição: ``dates`` **estritamente crescente** (uma barra por sessão). O
agregador ``distribution_vectors`` valida isso e levanta ``ValueError`` — ele não
reordena, porque a saída é posicional e reordenar em silêncio desalinharia o
consumidor (contrato §4.12 lê por posição).

Mínimos (contrato §4.3/§4.4): 120 observações nas janelas de 252, 40 nas de 60,
20 em ``rv_cc_30`` (mínimo da janela de 30) e 40 em
``overnight_var_share_60_pct``. ``max_drawdown_252_pct`` não tem mínimo próprio e
por isso exige as 253 barras inteiras. Janela que contenha uma observação não
finita (preço ≤ 0 na série) devolve ``nan`` — observação ruim não é descartada
em silêncio (no máximo ela sai da janela quando o tempo passa).

Sem I/O, sem DuckDB, sem relógio: a data de referência vem de ``adj.dates``,
nunca do sistema.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol

import numpy as np

__all__ = [
    "COLUMNS",
    "DRAWDOWN_WINDOW",
    "MIN_PAIRS_252",
    "MIN_PAIRS_60",
    "OVERNIGHT_MIN",
    "OVERNIGHT_WINDOW",
    "RV_MIN",
    "RV_WINDOW",
    "SESSIONS_PER_YEAR",
    "WINDOW_252",
    "WINDOW_60",
    "beta_252",
    "beta_60",
    "beta_fx_252",
    "best_day_252_pct",
    "corr_252",
    "corr_fx_252",
    "distribution_vectors",
    "exkurt_252",
    "freq_2sd_252_pct",
    "freq_3sd_252_pct",
    "idio_vol_252",
    "log_returns",
    "max_drawdown_252_pct",
    "overnight_var_share_60_pct",
    "rs_20_pp",
    "rs_252_pp",
    "rs_60_pp",
    "rv_cc_30",
    "rv_cc_ex1_30",
    "skew_252",
    "worst_day_252_pct",
]

SESSIONS_PER_YEAR = 252
"""Base de anualização (AGENTS.md: ``T`` em dias úteis / 252)."""

WINDOW_252 = 252
"""Janela longa de retornos/pares (contrato §4.3/§4.4)."""

MIN_PAIRS_252 = 120
"""Mínimo de observações para as janelas de 252 (contrato §4.3/§4.4)."""

WINDOW_60 = 60
"""Janela curta de pares do ``beta_60`` (contrato §4.4)."""

MIN_PAIRS_60 = 40
"""Mínimo de pares do ``beta_60`` (contrato §4.4)."""

RV_WINDOW = 30
"""Janela de ``rv_cc_30`` em retornos fechamento-a-fechamento (contrato §4.3)."""

RV_MIN = 20
"""Mínimo de retornos de ``rv_cc_30``/``rv_cc_ex1_30`` (contrato §4.3)."""

OVERNIGHT_WINDOW = 60
"""Janela de ``overnight_var_share_60_pct`` em barras (contrato §4.3)."""

OVERNIGHT_MIN = 40
"""Mínimo de barras de ``overnight_var_share_60_pct`` (contrato §4.3)."""

DRAWDOWN_WINDOW = 253
"""Barras do ``max_drawdown_252_pct`` (contrato §4.3: 252 retornos = 253 preços)."""

DEVIATION_2SD = 2.0
"""Múltiplo de σ de ``freq_2sd_252_pct`` (contrato §4.3)."""

DEVIATION_3SD = 3.0
"""Múltiplo de σ de ``freq_3sd_252_pct`` (contrato §4.3)."""

COLUMNS: tuple[str, ...] = (
    "rs_20_pp",
    "rs_60_pp",
    "rs_252_pp",
    "skew_252",
    "exkurt_252",
    "freq_2sd_252_pct",
    "freq_3sd_252_pct",
    "max_drawdown_252_pct",
    "worst_day_252_pct",
    "best_day_252_pct",
    "overnight_var_share_60_pct",
    "rv_cc_30",
    "rv_cc_ex1_30",
    "beta_252",
    "corr_252",
    "idio_vol_252",
    "beta_60",
    "beta_fx_252",
    "corr_fx_252",
)
"""Colunas de ``metrics_stock`` desta seção (contrato §3.1), na ordem da tabela.

São exatamente as de §4.4 (``rs_*``, beta/corr/idio) e §4.3 (distribuição);
as de §4.2 (indicadores gráficos) são de ``derive/technical.py`` e **não**
entram aqui. §4.6/§4.7/§4.8 também não — são de outros pacotes.
"""


class _Bars(Protocol):
    """Série de barras ajustada, como o chamador entrega (contrato §4.12).

    Campos de ``AdjustBar`` (F15.4) em R$ e ações. Este módulo usa ``dates``,
    ``open`` e ``close``; os demais existem para o ``Protocol`` descrever a
    entrada real e o type checker recusar um objeto incompatível.
    """

    dates: Sequence[date]
    open: Sequence[float]
    high: Sequence[float]
    low: Sequence[float]
    close: Sequence[float]
    avg: Sequence[float]
    qty: Sequence[float]
    volume_brl: Sequence[float]


# --------------------------------------------------------------------------- #
# Vetores de base
# --------------------------------------------------------------------------- #


def log_returns(adj: _Bars, *, ret_by_date: Mapping[date, float] | None = None) -> np.ndarray:
    """``r_t = ln(C_t / C_{t−1})`` da série ajustada — retorno **log** por sessão.

    Saída de ``len(adj.dates)`` posições com ``nan`` na primeira barra (não há
    fechamento anterior) e em qualquer barra cujo preço seja ≤ 0. É a base de
    toda a §4.3 e do lado do papel na §4.4; não é anualizada nem em procento.

    ``ret_by_date`` é a saída de emergência do chamador: quando dado, **substitui
    integralmente** o vetor (mesma unidade, ``ln``), e o chamador é responsável
    por cobrir todas as sessões — data ausente vira ``nan``, não é recalculada.
    Serve para o pipeline reaproveitar retornos já calculados por outro caminho
    (ex.: snapshot de uma sessão passada) sem depender de o preço ser idêntico ao
    último bit.
    """
    closes = _as_array(adj.close)
    output = np.full(closes.size, np.nan, dtype=np.float64)
    if closes.size >= 2:
        with np.errstate(divide="ignore", invalid="ignore"):
            output[1:] = np.log(_positive(closes[1:]) / _positive(closes[:-1]))
        output[~np.isfinite(output)] = np.nan
    if ret_by_date is not None:
        ordinals = _ordinals(adj.dates)
        source = _sorted_prices(ret_by_date)
        output = _value_at(source[0], source[1], ordinals)
    return output


# --------------------------------------------------------------------------- #
# §4.3 — distribuição dos retornos
# --------------------------------------------------------------------------- #


def skew_252(adj: _Bars, *, returns: np.ndarray | None = None) -> np.ndarray:
    """Assimetria dos últimos até 252 retornos (contrato §4.3), adimensional.

    ``m3 / m2^1.5`` com momentos centrais dividindo por ``n`` (viés de amostra
    embutido, como o contrato manda). Mínimo 120 retornos; janela ``m2 <= 0``
    (série parada) → ``nan``.
    """
    return _apply(
        _returns(adj, returns),
        WINDOW_252,
        MIN_PAIRS_252,
        _reduce_skew,
    )


def exkurt_252(adj: _Bars, *, returns: np.ndarray | None = None) -> np.ndarray:
    """Curtose em excesso dos últimos até 252 retornos (contrato §4.3).

    ``m4 / m2² − 3`` com momentos centrais dividindo por ``n``. Normal ≈ 0.
    Mínimo 120 retornos; ``m2 <= 0`` → ``nan``.
    """
    return _apply(
        _returns(adj, returns),
        WINDOW_252,
        MIN_PAIRS_252,
        _reduce_exkurt,
    )


def freq_2sd_252_pct(adj: _Bars, *, returns: np.ndarray | None = None) -> np.ndarray:
    """Frequência de dias a mais de 2σ da média, em % (contrato §4.3).

    ``100·#{|r − r̄| > 2σ}/n`` com ``σ`` amostral (``ddof=1``) na mesma janela;
    normal ≈ 4,55%. Mínimo 120 retornos.
    """
    return _apply(
        _returns(adj, returns),
        WINDOW_252,
        MIN_PAIRS_252,
        _reduce_frequency(DEVIATION_2SD),
    )


def freq_3sd_252_pct(adj: _Bars, *, returns: np.ndarray | None = None) -> np.ndarray:
    """Frequência de dias a mais de 3σ da média, em % (contrato §4.3).

    ``100·#{|r − r̄| > 3σ}/n`` com ``σ`` amostral (``ddof=1``); normal ≈ 0,27%.
    Mínimo 120 retornos.
    """
    return _apply(
        _returns(adj, returns),
        WINDOW_252,
        MIN_PAIRS_252,
        _reduce_frequency(DEVIATION_3SD),
    )


def max_drawdown_252_pct(adj: _Bars) -> np.ndarray:
    """Queda máxima das últimas 253 barras, em % (contrato §4.3), ``<= 0``.

    ``min_t 100·(C_t / max_{s<=t} C_s − 1)`` sobre a janela de 253 **preços**
    (252 retornos). O contrato não dá mínimo parcial para este campo, então ele
    só existe quando há as 253 barras: antes disso ``nan``.
    """
    closes = _as_array(adj.close)
    output = np.full(closes.size, np.nan, dtype=np.float64)
    if closes.size < DRAWDOWN_WINDOW:
        return output
    windows = np.lib.stride_tricks.sliding_window_view(closes, DRAWDOWN_WINDOW)
    usable = np.isfinite(windows).all(axis=1) & (windows > 0.0).all(axis=1)
    if not usable.any():
        return output
    selected = windows[usable]
    peak = np.maximum.accumulate(selected, axis=1)
    drawdown = 100.0 * (selected / peak - 1.0)
    positions = np.arange(DRAWDOWN_WINDOW - 1, closes.size)[usable]
    output[positions] = drawdown.min(axis=1)
    return output


def worst_day_252_pct(adj: _Bars, *, returns: np.ndarray | None = None) -> np.ndarray:
    """Pior dia dos últimos até 252 retornos, em % (contrato §4.3).

    ``100·(e^{min r} − 1)`` — o retorno mínimo convertido de log para
    porcentagem simples. Mínimo 120 retornos.
    """
    return _apply(
        _returns(adj, returns),
        WINDOW_252,
        MIN_PAIRS_252,
        _reduce_worst_day,
    )


def best_day_252_pct(adj: _Bars, *, returns: np.ndarray | None = None) -> np.ndarray:
    """Melhor dia dos últimos até 252 retornos, em % (contrato §4.3).

    ``100·(e^{max r} − 1)``. Mínimo 120 retornos.
    """
    return _apply(
        _returns(adj, returns),
        WINDOW_252,
        MIN_PAIRS_252,
        _reduce_best_day,
    )


def overnight_var_share_60_pct(adj: _Bars, *, returns: np.ndarray | None = None) -> np.ndarray:
    """Parcela da variância que vem do overnight, em % (contrato §4.3).

    ``g_t = ln(O_t / C_{t−1})``; ``100·Σg² / Σr²`` nas últimas até 60 barras
    (mínimo 40), com ``r`` fechamento-a-fechamento. Soma não centrada, como no
    contrato, e razão de somas (não média de razões). ``Σr² = 0`` → ``nan``.
    A janela exige as **duas** séries completas: abertura inválida em uma barra
    anula a linha, não encolhe a janela.
    """
    closes = _as_array(adj.close)
    opens = _as_array(adj.open)
    bar_returns = _returns(adj, returns)
    overnight = np.full(closes.size, np.nan, dtype=np.float64)
    if closes.size >= 2:
        with np.errstate(divide="ignore", invalid="ignore"):
            overnight[1:] = np.log(_positive(opens[1:]) / _positive(closes[:-1]))
        overnight[~np.isfinite(overnight)] = np.nan

    output = np.full(closes.size, np.nan, dtype=np.float64)
    close_window = _windows(bar_returns, OVERNIGHT_WINDOW, OVERNIGHT_MIN)
    open_window = _windows(overnight, OVERNIGHT_WINDOW, OVERNIGHT_MIN)
    usable = close_window.ok & open_window.ok
    selected = np.flatnonzero(usable)
    if selected.size == 0:
        return output
    close_rows = close_window.matrix[selected]
    open_rows = open_window.matrix[selected]
    numerator = np.sum(open_rows * open_rows, axis=1)
    denominator = np.sum(close_rows * close_rows, axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        shares = 100.0 * numerator / denominator
    shares[~(denominator > 0.0)] = np.nan
    output[selected] = shares
    return output


def rv_cc_30(adj: _Bars, *, returns: np.ndarray | None = None) -> np.ndarray:
    """Vol realizada fechamento-a-fechamento de 30 retornos, em % a.a. (§4.3).

    ``100·√252·std(r, ddof=1)`` nos últimos até 30 retornos, mínimo 20. **Não** é
    o Yang-Zhang do ``rv30`` (``derive/realized.py``): aqui não há abertura,
    máxima nem mínima.
    """
    return _apply(
        _returns(adj, returns),
        RV_WINDOW,
        RV_MIN,
        _reduce_std_annualized,
    )


def rv_cc_ex1_30(adj: _Bars, *, returns: np.ndarray | None = None) -> np.ndarray:
    """``rv_cc_30`` sem o retorno de maior ``|r|`` da janela, em % a.a. (§4.3).

    A janela e o mínimo (20 retornos) são os mesmos de ``rv_cc_30``; a exclusão
    acontece **depois**, então o desvio amostral usa ``n − 1`` observações
    (``ddof=1`` sobre elas). Serve para separar a vol "de fundo" de um dia
    extremo — é descrição, não gatilho (contrato §0).
    """
    return _apply(
        _returns(adj, returns),
        RV_WINDOW,
        RV_MIN,
        _reduce_std_without_largest,
    )


# --------------------------------------------------------------------------- #
# §4.4 — mercado e câmbio
# --------------------------------------------------------------------------- #


def beta_252(
    adj: _Bars,
    *,
    bench_closes_by_date: Mapping[date, float] | None = None,
) -> np.ndarray:
    """Beta do papel contra o ``IBOV11`` em 252 pares de retornos (contrato §4.4).

    ``cov(r_s, r_m) / var(r_m)`` com ``ddof=1``. Alinhamento: os retornos dos dois
    lados saem dos **preços nas datas da interseção** (não da interseção de duas
    séries de retornos prontas), como o contrato exige — um dia em que o papel
    não negociou simplesmente não gera par.

    ``bench_closes_by_date`` é ``{date: fechamento do IBOV11 em PONTOS}``. Sem
    benchmark, ou com menos de 120 pares, a série inteira sai ``nan`` (o chamador
    marca ``benchmark_missing`` / ``insufficient_history``).
    """
    return _regression_vector(adj, bench_closes_by_date, _Regressor.BETA_252)


def corr_252(
    adj: _Bars,
    *,
    bench_closes_by_date: Mapping[date, float] | None = None,
) -> np.ndarray:
    """Correlação de Pearson com o ``IBOV11`` em 252 pares (contrato §4.4).

    Mesmos pares do ``beta_252``, ``ddof=1``. Variância zero de um dos lados →
    ``nan`` (correlação indefinida, não zero).
    """
    return _regression_vector(adj, bench_closes_by_date, _Regressor.CORR_252)


def idio_vol_252(
    adj: _Bars,
    *,
    bench_closes_by_date: Mapping[date, float] | None = None,
) -> np.ndarray:
    """Vol idiossincrática de 252 pares, em % a.a. (contrato §4.4).

    ``100·√252·std(r_s − β·r_m, ddof=1)`` com o ``β`` da mesma janela. Mede o que
    sobra do retorno depois de descontar o mercado — descrição de risco, sem
    conotação de sobra ou falta de retorno (§0).
    """
    return _regression_vector(adj, bench_closes_by_date, _Regressor.IDIO_252)


def beta_60(
    adj: _Bars,
    *,
    bench_closes_by_date: Mapping[date, float] | None = None,
) -> np.ndarray:
    """Beta contra o ``IBOV11`` em 60 pares de retornos (contrato §4.4).

    Mesma conta do ``beta_252`` em janela curta; mínimo 40 pares.
    """
    return _regression_vector(adj, bench_closes_by_date, _Regressor.BETA_60)


def rs_20_pp(
    adj: _Bars,
    *,
    bench_closes_by_date: Mapping[date, float] | None = None,
) -> np.ndarray:
    """Excesso de retorno de 20 sessões contra o ``IBOV11``, em p.p. (§4.4).

    ``ret_20d_pct(papel) − 100·(IBOV_d / IBOV_{t−20} − 1)``, com ``t−20`` sendo
    **a mesma data** de início do retorno do papel. Aqui a busca no benchmark é
    por data exata (não há interseção): ``IBOV11`` sem barra em qualquer das duas
    datas → ``nan``.
    """
    return _relative_strength(adj, bench_closes_by_date, 20)


def rs_60_pp(
    adj: _Bars,
    *,
    bench_closes_by_date: Mapping[date, float] | None = None,
) -> np.ndarray:
    """Excesso de retorno de 60 sessões contra o ``IBOV11``, em p.p. (§4.4)."""
    return _relative_strength(adj, bench_closes_by_date, 60)


def rs_252_pp(
    adj: _Bars,
    *,
    bench_closes_by_date: Mapping[date, float] | None = None,
) -> np.ndarray:
    """Excesso de retorno de 252 sessões contra o ``IBOV11``, em p.p. (§4.4)."""
    return _relative_strength(adj, bench_closes_by_date, 252)


def beta_fx_252(
    adj: _Bars,
    *,
    fx_by_date: Mapping[date, float] | None = None,
) -> np.ndarray:
    """Beta do papel contra o dólar em 252 pares de retornos (contrato §4.4).

    ``x = ln(PTAX_t / PTAX_{t−1})`` nas datas com PTAX; mesma regra de
    alinhamento do ``beta_252`` (preços na interseção). ``fx_by_date`` é
    ``{date: PTAX em R$/US$}``. Sem a série (F15.12 não entregou) → ``nan``, e o
    chamador marca ``fx_missing``.
    """
    return _regression_vector(adj, fx_by_date, _Regressor.BETA_252)


def corr_fx_252(
    adj: _Bars,
    *,
    fx_by_date: Mapping[date, float] | None = None,
) -> np.ndarray:
    """Correlação com o dólar em 252 pares de retornos (contrato §4.4)."""
    return _regression_vector(adj, fx_by_date, _Regressor.CORR_252)


# --------------------------------------------------------------------------- #
# Agregador
# --------------------------------------------------------------------------- #


def distribution_vectors(
    adj: _Bars,
    *,
    bench_closes_by_date: Mapping[date, float] | None = None,
    fx_by_date: Mapping[date, float] | None = None,
    ret_by_date: Mapping[date, float] | None = None,
) -> dict[str, np.ndarray]:
    """Todas as colunas de §4.3/§4.4 de ``metrics_stock``, por sessão.

    Devolve ``dict`` com **exatamente** as `COLUMNS` (19 nomes, contrato §3.1),
    cada valor um ``ndarray`` de ``len(adj.dates)`` posições alinhado a
    ``adj.dates``. Sem benchmark/câmbio, as colunas correspondentes saem
    inteiramente ``nan`` e continuam presentes: quem lê decide a flag
    (``benchmark_missing`` / ``fx_missing``), porque a ausência de fonte não
    pode virar ausência de coluna.

    Calcula os retornos uma única vez e os repassa às métricas de §4.3
    (``returns=``). As de §4.4 recalculam os retornos dos dois lados a partir
    dos preços na interseção, como o contrato manda — ``ret_by_date`` **não**
    entra ali (ele é o retorno do papel, e a §4.4 exige a mesma base de preço
    para os dois lados).

    ``adj.dates`` estritamente crescente (uma barra por sessão) é precondição:
    fora disso ``ValueError``, porque a saída é posicional.
    """
    _require_ascending(adj.dates)
    returns = log_returns(adj, ret_by_date=ret_by_date)
    return {
        "rs_20_pp": rs_20_pp(adj, bench_closes_by_date=bench_closes_by_date),
        "rs_60_pp": rs_60_pp(adj, bench_closes_by_date=bench_closes_by_date),
        "rs_252_pp": rs_252_pp(adj, bench_closes_by_date=bench_closes_by_date),
        "skew_252": skew_252(adj, returns=returns),
        "exkurt_252": exkurt_252(adj, returns=returns),
        "freq_2sd_252_pct": freq_2sd_252_pct(adj, returns=returns),
        "freq_3sd_252_pct": freq_3sd_252_pct(adj, returns=returns),
        "max_drawdown_252_pct": max_drawdown_252_pct(adj),
        "worst_day_252_pct": worst_day_252_pct(adj, returns=returns),
        "best_day_252_pct": best_day_252_pct(adj, returns=returns),
        "overnight_var_share_60_pct": overnight_var_share_60_pct(adj, returns=returns),
        "rv_cc_30": rv_cc_30(adj, returns=returns),
        "rv_cc_ex1_30": rv_cc_ex1_30(adj, returns=returns),
        "beta_252": beta_252(adj, bench_closes_by_date=bench_closes_by_date),
        "corr_252": corr_252(adj, bench_closes_by_date=bench_closes_by_date),
        "idio_vol_252": idio_vol_252(adj, bench_closes_by_date=bench_closes_by_date),
        "beta_60": beta_60(adj, bench_closes_by_date=bench_closes_by_date),
        "beta_fx_252": beta_fx_252(adj, fx_by_date=fx_by_date),
        "corr_fx_252": corr_fx_252(adj, fx_by_date=fx_by_date),
    }


# --------------------------------------------------------------------------- #
# Janelas deslizantes
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class _Windows:
    """Janelas de até ``window`` valores terminando em cada posição da série.

    ``matrix`` tem ``len(series)`` linhas (a linha ``i`` é a janela que termina
    em ``i``); as posições que ainda não existiam vêm preenchidas com ``nan``.
    ``count`` é o número de observações finitas da linha e ``ok`` marca as linhas
    realmente usáveis: histórico mínimo atingido **e** nenhum furo no meio — o
    ``nan`` estrutural da primeira barra (não existe retorno antes dela) é
    borda, não dado faltando, e encolhe a janela de forma legítima em vez de
    anular a linha por 20 sessões.
    """

    matrix: np.ndarray
    count: np.ndarray
    ok: np.ndarray


def _windows(values: np.ndarray, window: int, minimum: int) -> _Windows:
    """Monta as janelas deslizantes de ``values`` (padding à esquerda)."""
    size = values.size
    if size == 0:
        empty = np.empty((0, window), dtype=np.float64)
        return _Windows(empty, np.empty(0), np.empty(0, bool))
    padded = np.concatenate((np.full(window - 1, np.nan, dtype=np.float64), values))
    matrix = np.lib.stride_tricks.sliding_window_view(padded, window)
    finite = np.isfinite(matrix)
    count = finite.sum(axis=1)
    # Cauda contígua de valores finitos: o que sobra depois do ÚLTIMO furo da
    # linha (padding e o nan estrutural da 1ª barra contam como furo inicial).
    missing = (~finite)[:, ::-1]
    has_missing = missing.any(axis=1)
    last_missing = np.where(has_missing, window - 1 - missing.argmax(axis=1), -1)
    trailing = window - 1 - last_missing
    ok = (trailing >= minimum) & (count == trailing)
    return _Windows(matrix, count.astype(np.float64), ok)


def _apply(
    values: np.ndarray,
    window: int,
    minimum: int,
    reducer: _Reducer,
) -> np.ndarray:
    """Aplica um redutor de janela e devolve o vetor alinhado à série."""
    output = np.full(values.size, np.nan, dtype=np.float64)
    windows = _windows(values, window, minimum)
    selected = np.flatnonzero(windows.ok)
    if selected.size:
        output[selected] = reducer(windows.matrix[selected], windows.count[selected])
    return output


# Um redutor recebe (n_linhas, window) já filtrado por ``ok`` e a contagem de
# observações de cada linha, e devolve ``n_linhas`` valores.
_Reducer = Callable[[np.ndarray, np.ndarray], np.ndarray]


def _reduce_skew(matrix: np.ndarray, count: np.ndarray) -> np.ndarray:
    """``m3 / m2^1.5`` (momentos centrais dividindo por ``n``)."""
    m2, m3, _ = _central_moments(matrix)
    with np.errstate(divide="ignore", invalid="ignore"):
        values = m3 / np.power(m2, 1.5)
    values[~(m2 > 0.0)] = np.nan
    return values


def _reduce_exkurt(matrix: np.ndarray, count: np.ndarray) -> np.ndarray:
    """``m4 / m2² − 3`` (momentos centrais dividindo por ``n``)."""
    m2, _, m4 = _central_moments(matrix)
    with np.errstate(divide="ignore", invalid="ignore"):
        values = m4 / (m2 * m2) - 3.0
    values[~(m2 > 0.0)] = np.nan
    return values


def _reduce_frequency(multiple: float) -> _Reducer:
    """Fábrica de ``100·#{|r − r̄| > k·σ}/n`` com ``σ`` de ``ddof=1``."""

    def reducer(matrix: np.ndarray, count: np.ndarray) -> np.ndarray:
        mean = np.nansum(matrix, axis=1) / count
        deviation = np.where(np.isfinite(matrix), matrix - mean[:, None], 0.0)
        variance = (deviation * deviation).sum(axis=1) / (count - 1.0)
        sigma = np.sqrt(variance)
        outside = np.abs(deviation) > multiple * sigma[:, None]
        return 100.0 * outside.sum(axis=1) / count

    return reducer


def _reduce_worst_day(matrix: np.ndarray, count: np.ndarray) -> np.ndarray:
    """``100·(e^{min r} − 1)`` — pior dia em porcentagem simples."""
    return 100.0 * (np.exp(np.nanmin(matrix, axis=1)) - 1.0)


def _reduce_best_day(matrix: np.ndarray, count: np.ndarray) -> np.ndarray:
    """``100·(e^{max r} − 1)`` — melhor dia em porcentagem simples."""
    return 100.0 * (np.exp(np.nanmax(matrix, axis=1)) - 1.0)


def _reduce_std_annualized(matrix: np.ndarray, count: np.ndarray) -> np.ndarray:
    """``100·√252·std(ddof=1)`` da janela, em % a.a."""
    mean = np.nansum(matrix, axis=1) / count
    deviation = np.where(np.isfinite(matrix), matrix - mean[:, None], 0.0)
    variance = (deviation * deviation).sum(axis=1) / (count - 1.0)
    return 100.0 * np.sqrt(SESSIONS_PER_YEAR) * np.sqrt(np.maximum(variance, 0.0))


def _reduce_std_without_largest(matrix: np.ndarray, count: np.ndarray) -> np.ndarray:
    """``rv_cc_30`` sem a observação de maior ``|r|`` (``ddof=1`` nas restantes)."""
    magnitude = np.where(np.isfinite(matrix), np.abs(matrix), -np.inf)
    largest = magnitude.argmax(axis=1)
    rows = np.arange(matrix.shape[0])
    trimmed = matrix.copy()
    trimmed[rows, largest] = np.nan
    remaining = count - 1.0
    usable = remaining >= 2.0
    values = np.full(matrix.shape[0], np.nan, dtype=np.float64)
    if usable.any():
        kept = trimmed[usable]
        kept_count = remaining[usable]
        mean = np.nansum(kept, axis=1) / kept_count
        deviation = np.where(np.isfinite(kept), kept - mean[:, None], 0.0)
        variance = (deviation * deviation).sum(axis=1) / (kept_count - 1.0)
        values[usable] = 100.0 * np.sqrt(SESSIONS_PER_YEAR) * np.sqrt(
            np.maximum(variance, 0.0)
        )
    return values


def _central_moments(matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``m2``, ``m3`` e ``m4`` centrais por linha, dividindo por ``n`` (§4.3)."""
    count = np.isfinite(matrix).sum(axis=1).astype(np.float64)
    safe = np.where(count > 0.0, count, 1.0)
    mean = np.nansum(matrix, axis=1) / safe
    deviation = np.where(np.isfinite(matrix), matrix - mean[:, None], 0.0)
    squared = deviation * deviation
    m2 = squared.sum(axis=1) / safe
    m3 = (squared * deviation).sum(axis=1) / safe
    m4 = (squared * squared).sum(axis=1) / safe
    return m2, m3, m4


# --------------------------------------------------------------------------- #
# Regressão contra mercado / câmbio (§4.4)
# --------------------------------------------------------------------------- #


class _Regressor:
    """Qual das três saídas da mesma regressão a função pública devolve."""

    BETA_252 = "beta_252"
    CORR_252 = "corr_252"
    IDIO_252 = "idio_vol_252"
    BETA_60 = "beta_60"


@dataclass(frozen=True, slots=True)
class _PairPath:
    """Pares ``(papel, outra série)`` alinhados pela **data de chegada** do par."""

    end: np.ndarray
    """Ordinais das sessões de chegada dos retornos (uma por par)."""
    paper: np.ndarray
    """``ln(C_t/C_{t−1})`` do papel na interseção de datas."""
    other: np.ndarray
    """``ln(X_t/X_{t−1})`` do benchmark/câmbio na mesma interseção."""


def _regression_vector(
    adj: _Bars,
    other_by_date: Mapping[date, float] | None,
    which: str,
) -> np.ndarray:
    """Monta os pares, roda a regressão na janela certa e mapeia para as barras."""
    closes = _as_array(adj.close)
    ordinals = _ordinals(adj.dates)
    path = _pair_path(ordinals, closes, other_by_date)
    if path is None:
        return np.full(closes.size, np.nan, dtype=np.float64)
    if which == _Regressor.BETA_60:
        window, minimum = WINDOW_60, MIN_PAIRS_60
    else:
        window, minimum = WINDOW_252, MIN_PAIRS_252
    beta, correlation, idiosyncratic = _regression_vectors(path, window, minimum)
    if which == _Regressor.CORR_252:
        values = correlation
    elif which == _Regressor.IDIO_252:
        values = idiosyncratic
    else:
        values = beta
    return _value_at(path.end, values, ordinals)


def _pair_path(
    ordinals: np.ndarray,
    closes: np.ndarray,
    other_by_date: Mapping[date, float] | None,
) -> _PairPath | None:
    """Retornos dos dois lados a partir dos **preços nas datas da interseção**.

    É a regra explícita do contrato §4.4: primeiro a interseção de datas, depois
    os retornos. Interseção de séries de retornos prontas daria outro número
    (cada lado pularia uma sessão diferente).
    """
    if other_by_date is None or ordinals.size < 2:
        return None
    other_ordinals, other_values = _sorted_prices(other_by_date)
    if other_ordinals.size < 2:
        return None
    common = np.intersect1d(ordinals, other_ordinals, assume_unique=True)
    if common.size < 2:
        return None
    paper_prices = closes[np.searchsorted(ordinals, common)]
    other_prices = other_values[np.searchsorted(other_ordinals, common)]
    paper_returns = np.diff(np.log(_positive(paper_prices)))
    other_returns = np.diff(np.log(_positive(other_prices)))
    return _PairPath(common[1:], paper_returns, other_returns)


def _regression_vectors(
    path: _PairPath,
    window: int,
    minimum: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``beta``, correlação e vol idiossincrática por par (``ddof=1``)."""
    size = path.paper.size
    beta = np.full(size, np.nan, dtype=np.float64)
    correlation = np.full(size, np.nan, dtype=np.float64)
    idiosyncratic = np.full(size, np.nan, dtype=np.float64)

    paper_windows = _windows(path.paper, window, minimum)
    other_windows = _windows(path.other, window, minimum)
    usable = paper_windows.ok & other_windows.ok
    selected = np.flatnonzero(usable)
    if selected.size == 0:
        return beta, correlation, idiosyncratic

    paper_rows = paper_windows.matrix[selected]
    other_rows = other_windows.matrix[selected]
    # Mesmo a janela sendo válida dos dois lados, a borda de cada série pode
    # começar em posições diferentes: as somas usam só as posições em que os
    # DOIS têm retorno, para covariância e variâncias contarem os mesmos pares.
    joint = np.isfinite(paper_rows) & np.isfinite(other_rows)
    count = joint.sum(axis=1).astype(np.float64)
    paper_rows = np.where(joint, paper_rows, 0.0)
    other_rows = np.where(joint, other_rows, 0.0)
    sum_paper = paper_rows.sum(axis=1)
    sum_other = other_rows.sum(axis=1)
    sum_paper_sq = (paper_rows * paper_rows).sum(axis=1)
    sum_other_sq = (other_rows * other_rows).sum(axis=1)
    sum_cross = (paper_rows * other_rows).sum(axis=1)

    usable = count >= minimum
    beta_rows = np.full(count.size, np.nan, dtype=np.float64)
    corr_rows = np.full(count.size, np.nan, dtype=np.float64)
    idio_rows = np.full(count.size, np.nan, dtype=np.float64)
    if not usable.any():
        beta[selected] = beta_rows
        correlation[selected] = corr_rows
        idiosyncratic[selected] = idio_rows
        return beta, correlation, idiosyncratic

    total = count[usable]
    sum_paper = sum_paper[usable]
    sum_other = sum_other[usable]
    sum_paper_sq = sum_paper_sq[usable]
    sum_other_sq = sum_other_sq[usable]
    sum_cross = sum_cross[usable]

    mean_paper = sum_paper / total
    mean_other = sum_other / total
    var_other = sum_other_sq - total * mean_other * mean_other
    var_paper = sum_paper_sq - total * mean_paper * mean_paper
    covariance = sum_cross - total * mean_paper * mean_other

    with np.errstate(divide="ignore", invalid="ignore"):
        beta_used = covariance / var_other
        corr_used = covariance / np.sqrt(var_paper * var_other)
    beta_used[~(var_other > 0.0)] = np.nan
    corr_used[~(var_paper > 0.0) | ~(var_other > 0.0)] = np.nan

    residual_sq = sum_paper_sq - 2.0 * beta_used * sum_cross + beta_used * beta_used * sum_other_sq
    residual_mean = mean_paper - beta_used * mean_other
    residual_centered = residual_sq - total * residual_mean * residual_mean
    residual_variance = residual_centered / (total - 1.0)
    idio_used = 100.0 * np.sqrt(SESSIONS_PER_YEAR) * np.sqrt(
        np.maximum(residual_variance, 0.0)
    )
    idio_used[~np.isfinite(beta_used)] = np.nan

    beta_rows[usable] = beta_used
    corr_rows[usable] = corr_used
    idio_rows[usable] = idio_used
    beta[selected] = beta_rows
    correlation[selected] = corr_rows
    idiosyncratic[selected] = idio_rows
    return beta, correlation, idiosyncratic


def _relative_strength(
    adj: _Bars,
    bench_closes_by_date: Mapping[date, float] | None,
    sessions: int,
) -> np.ndarray:
    """``ret_Nd_pct − retorno do IBOV no mesmo intervalo``, em p.p. (§4.4)."""
    closes = _as_array(adj.close)
    ordinals = _ordinals(adj.dates)
    output = np.full(closes.size, np.nan, dtype=np.float64)
    if bench_closes_by_date is None or ordinals.size <= sessions:
        return output
    bench_ordinals, bench_values = _sorted_prices(bench_closes_by_date)
    bench_at = _value_at(bench_ordinals, bench_values, ordinals)
    with np.errstate(divide="ignore", invalid="ignore"):
        paper_return = 100.0 * (closes[sessions:] / closes[:-sessions] - 1.0)
        bench_return = 100.0 * (bench_at[sessions:] / bench_at[:-sessions] - 1.0)
    difference = paper_return - bench_return
    difference[~np.isfinite(difference)] = np.nan
    output[sessions:] = difference
    return output


# --------------------------------------------------------------------------- #
# Utilidades de array
# --------------------------------------------------------------------------- #


def _returns(adj: _Bars, returns: np.ndarray | None) -> np.ndarray:
    """Retornos da série: os do chamador quando dados, senão ``log_returns``."""
    if returns is None:
        return log_returns(adj)
    values = np.asarray(returns, dtype=np.float64).reshape(-1)
    if values.size != len(adj.dates):
        raise ValueError(
            "returns precisa ter uma posição por barra "
            f"({len(adj.dates)}); recebido {values.size}"
        )
    return values


def _as_array(values: Sequence[float]) -> np.ndarray:
    """``Sequence[float]`` → ``ndarray`` float64 (cópia barata, sem mutar a entrada)."""
    return np.asarray(values, dtype=np.float64).reshape(-1)


def _positive(values: np.ndarray) -> np.ndarray:
    """Preço ≤ 0 (ou não finito) vira ``nan``: não há log que salve."""
    return np.where(np.isfinite(values) & (values > 0.0), values, np.nan)


def _ordinals(dates: Sequence[date]) -> np.ndarray:
    """Datas como ordinais inteiros — comparáveis e buscáveis com ``searchsorted``."""
    return np.fromiter((day.toordinal() for day in dates), dtype=np.int64, count=len(dates))


def _sorted_prices(by_date: Mapping[date, float]) -> tuple[np.ndarray, np.ndarray]:
    """``{date: valor}`` → ordinais e valores em ordem crescente de data."""
    ordinals = np.fromiter(
        (day.toordinal() for day in by_date), dtype=np.int64, count=len(by_date)
    )
    values = np.fromiter(
        (float(value) for value in by_date.values()), dtype=np.float64, count=len(by_date)
    )
    order = np.argsort(ordinals, kind="stable")
    return ordinals[order], values[order]


def _value_at(
    source_ordinals: np.ndarray,
    source_values: np.ndarray,
    target_ordinals: np.ndarray,
) -> np.ndarray:
    """Valor da fonte em cada data alvo; data sem correspondência exata → ``nan``."""
    output = np.full(target_ordinals.size, np.nan, dtype=np.float64)
    if source_ordinals.size == 0 or target_ordinals.size == 0:
        return output
    position = np.searchsorted(source_ordinals, target_ordinals)
    inside = position < source_ordinals.size
    hit = np.zeros(target_ordinals.size, dtype=bool)
    hit[inside] = source_ordinals[position[inside]] == target_ordinals[inside]
    output[hit] = source_values[position[hit]]
    return output


def _require_ascending(dates: Sequence[date]) -> None:
    """Garante uma barra por sessão, em ordem — a saída é posicional."""
    for previous, current in zip(dates, dates[1:], strict=False):
        if current <= previous:
            raise ValueError(
                "adj.dates precisa ser estritamente crescente (uma barra por sessão); "
                f"recebido {previous.isoformat()} seguido de {current.isoformat()}"
            )
