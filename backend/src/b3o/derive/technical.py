"""Indicadores gráficos vetoriais (F15.5; contrato F15 §4.2, colunas do §3.1) — PURO.

Cada função recebe as listas da **série ajustada** (``AdjustedBars`` do F15.4, contrato §4.1) e
devolve um ``np.ndarray`` alinhado à série inteira, com ``nan`` onde falta história. A agregadora
``technical_vectors`` devolve ``dict[nome_da_coluna, vetor]`` com **exatamente** as colunas do
§4.2 do contrato — as de distribuição (§4.3) e as de mercado/câmbio (§4.4) são de
``derive/distribution.py`` (F15.6) e não saem daqui.

Convenções que este módulo respeita (contrato §4.2):

- **Wilder ≠ EMA.** Wilder usa ``α = 1/n`` e semente = média simples dos primeiros ``n`` valores
  (RSI, ATR, ADX/±DI); EMA usa ``α = 2/(n+1)`` com a mesma semente SMA (MACD).
- **Bollinger** com desvio **populacional** (``ddof = 0``); janela plana (``s = 0``) é ``nan``.
- **Donchian exclui** a barra de hoje; **52 semanas inclui**.
- **Janelas contam barras** — sessão em que o papel não negociou não gera barra (§4), e a série
  que chega aqui já passou pelo ajuste de escala/provento do F15.4.
- **Duas tolerâncias de empate** (`DM_TIE_RTOL`, `GAP_TIE_RTOL`): preço quantizado em centavo
  empatado (``H_t−H_{t−1}`` igual a ``L_{t−1}−L_t``, ``L_t`` tocando ``H_{t−1}``) é empate, não
  vitória do último bit — é o que faz o ADX e o ``open_gaps_60`` serem os mesmos na série final
  e na série como se via em ``d`` (atalho ``K_d``, §4.1.6).
- **Nunca ``0.0`` por falta de história.** Ausência é ``nan``; ``0`` só quando é o valor medido
  (RSI de janela só com perdas, contagem de gaps abertos, dias desde a máxima). O pipeline
  converte ``nan`` → ``None`` e aplica a flag correspondente — ``insufficient_history``,
  ``warmup_short``, ``window_short``, ``flat_window`` (contrato §5).
- **Sem relógio, sem I/O, sem DuckDB**: a sessão vem do dado; nada aqui lê arquivo, chama
  `date.today()` ou importa `b3o.derive.adjust` (a série chega por duck typing). numpy já é
  dependência (ADR-004) e este é o único módulo da F15 que o usa para vetores.

Unidades no nome do campo (contrato §1.8): ``_pct`` em porcento (0–100, **não** fração) e
``_brl`` em reais por ação. Todos os preços de entrada já estão em **R$** e na escala da sessão
lida (§4.1.6) — este módulo não divide centavos nem aplica fator.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date
from typing import Protocol

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

RETURN_WINDOWS: tuple[int, ...] = (5, 20, 60, 252)
"""Janelas de ``ret_Nd_pct`` (contrato §4.2)."""

SMA_WINDOWS: tuple[int, ...] = (20, 50, 200)
"""Janelas de ``dist_smaN_pct`` (contrato §4.2)."""

SLOPE_WINDOWS: tuple[int, ...] = (50, 200)
"""Janelas de ``smaN_slope_pct`` (contrato §4.2)."""

SLOPE_LAG = 5
"""Deslocamento da inclinação: ``SMA_N(t)/SMA_N(t−5) − 1`` (contrato §4.2)."""

RSI_PERIOD = 14
"""Período do ``rsi14`` — Wilder, ``α = 1/14``, semente = média de 14 variações."""

ATR_PERIOD = 14
"""Período do ``atr14_pct`` — Wilder sobre o true range (contrato §4.2)."""

ADX_PERIOD = 14
"""Período de ``adx14``/``plus_di14``/``minus_di14`` (contrato §4.2)."""

DM_TIE_RTOL = 1e-12
"""Empate ``+DM`` × ``−DM`` abaixo desta diferença **relativa** vale zero nos dois.

O preço do lake é centavo inteiro multiplicado por fator de ajuste, então
``H_t − H_{t−1}`` empatar com ``L_{t−1} − L_t`` é comum (3 empates em ~500 barras
de PETR4). A comparação estrita ``>`` decidia esse empate pelo último bit da
multiplicação: a mesma sessão dava ``adx14`` diferente conforme o ``K_d``
acumulado — medido 1,1668746570521193e-3 em PETR4 2025-06-13, quando a tolerância
de prova do atalho é 1e-9. Diferença relativa abaixo disto é empate de verdade
(dois preços distintos distam pelo menos um tick, ~1e-4 relativo), e a regra do
contrato já manda os dois ``DM`` valerem 0 nesse caso.
"""

GAP_TIE_RTOL = 1e-12
"""Empate ``L_t == H_{t−1}`` (ou ``H_t == L_{t−1}``) abaixo desta diferença relativa.

Mesma causa do ``DM_TIE_RTOL``, no ``open_gaps_60``: gap de exatamente zero
(``L_t = H_{t−1}``, preço tocando a máxima do dia anterior) não é gap, mas com a
comparação estrita o último bit da escala decidia — medido 1 a mais em ITUB4
2025-02-03 entre a série final e a série como se via em ``d``.
"""

MACD_FAST = 12
"""EMA rápida do MACD (contrato §4.2)."""

MACD_SLOW = 26
"""EMA lenta do MACD (contrato §4.2)."""

MACD_SIGNAL = 9
"""EMA de 9 barras aplicada ao nível do MACD; é ela que fecha o histograma (contrato §4.2)."""

BOLLINGER_PERIOD = 20
"""Janela das bandas de Bollinger (contrato §4.2)."""

LONG_WINDOW = 252
"""Janela de 52 semanas: ``high_252_brl``, ``low_252_brl``, ``sessions_since_high_252``."""

DONCHIAN_WINDOWS: tuple[int, ...] = (20, 55)
"""Janelas de Donchian (contrato §4.2); as duas excluem a barra de hoje."""

GAPS_WINDOW = 60
"""Janela de ``open_gaps_60`` (contrato §4.2)."""

VOLUME_WINDOW = 20
"""Janela de ``vol_rel_20`` e ``up_volume_share_20_pct`` (contrato §4.2)."""

TECHNICAL_COLUMNS: tuple[str, ...] = (
    "ret_5d_pct",
    "ret_20d_pct",
    "ret_60d_pct",
    "ret_252d_pct",
    "dist_sma20_pct",
    "dist_sma50_pct",
    "dist_sma200_pct",
    "sma50_slope_pct",
    "sma200_slope_pct",
    "rsi14",
    "macd_pct",
    "macd_signal_pct",
    "macd_hist_pct",
    "atr14_pct",
    "adx14",
    "plus_di14",
    "minus_di14",
    "bb_pct_b",
    "bb_width_pct",
    "high_252_brl",
    "low_252_brl",
    "dist_high_252_pct",
    "dist_low_252_pct",
    "sessions_since_high_252",
    "donchian20_high_brl",
    "donchian20_low_brl",
    "donchian55_high_brl",
    "donchian55_low_brl",
    "open_gaps_60",
    "vol_rel_20",
    "up_volume_share_20_pct",
    "close_vs_avg_pct",
)
"""Colunas do §4.2 na ordem em que aparecem no §3.1 — o que ``technical_vectors`` devolve."""


class AdjustedBarsLike(Protocol):
    """Forma de ``AdjustedBars`` (F15.4) consumida aqui — sem importar o módulo de ajuste.

    Todas as listas têm o mesmo comprimento, em ordem cronológica, uma entrada por sessão em
    que o papel negociou. Preços em **R$** (nunca centavos) e já na escala da sessão lida
    (§4.1.6); ``volume_brl`` em R$ e ``qty`` em ações (contrato §4, notação).
    """

    dates: Sequence[date]
    open: Sequence[float]
    high: Sequence[float]
    low: Sequence[float]
    close: Sequence[float]
    avg: Sequence[float]
    qty: Sequence[float]
    volume_brl: Sequence[float]


def returns_pct(close: Sequence[float], window: int) -> np.ndarray:
    """``ret_Nd_pct`` (contrato §4.2): ``100·(C_t/C_{t−N} − 1)``, em **%**.

    Mínimo de ``N+1`` barras (a de hoje e a de ``N`` barras atrás); antes disso o vetor é
    ``nan``. ``C_{t−N}`` nulo, negativo ou não finito também sai ``nan``: não existe retorno
    sobre preço zero (regra 5 do §1, nada de zero silencioso).
    """
    if window < 1:
        raise ValueError(f"janela do retorno precisa ser ≥ 1; recebido {window}")
    values = _array(close)
    out = np.full(values.size, np.nan)
    if values.size <= window:
        return out
    current = values[window:]
    earlier = values[: values.size - window]
    ok = np.isfinite(current) & np.isfinite(earlier) & (earlier > 0.0)
    out[window:][ok] = 100.0 * (current[ok] / earlier[ok] - 1.0)
    return out


def dist_sma_pct(close: Sequence[float], window: int) -> np.ndarray:
    """``dist_smaN_pct`` (contrato §4.2): ``100·(C_t/SMA_N(t) − 1)``, em **%**.

    Mínimo de ``N`` barras (a SMA inclui a de hoje, §4.2). SMA nula ou negativa → ``nan``.
    """
    values = _array(close)
    average = _sma(values, window)
    out = np.full(values.size, np.nan)
    ok = np.isfinite(average) & (average > 0.0) & np.isfinite(values)
    out[ok] = 100.0 * (values[ok] / average[ok] - 1.0)
    return out


def sma_slope_pct(close: Sequence[float], window: int, *, lag: int = SLOPE_LAG) -> np.ndarray:
    """``smaN_slope_pct`` (contrato §4.2): ``100·(SMA_N(t)/SMA_N(t−5) − 1)``, em **%**.

    Inclinação de ``lag`` barras: precisa de duas SMAs completas separadas por ``lag`` barras,
    logo o mínimo é ``N + lag`` (contrato §4.2). SMA de ``t−lag`` nula ou negativa → ``nan``.
    """
    if lag < 1:
        raise ValueError(f"deslocamento da inclinação precisa ser ≥ 1; recebido {lag}")
    values = _array(close)
    average = _sma(values, window)
    out = np.full(values.size, np.nan)
    first = window - 1 + lag
    if values.size <= first:
        return out
    current = average[first:]
    earlier = average[window - 1 : values.size - lag]
    ok = np.isfinite(current) & np.isfinite(earlier) & (earlier > 0.0)
    out[first:][ok] = 100.0 * (current[ok] / earlier[ok] - 1.0)
    return out


def rsi(close: Sequence[float], period: int = RSI_PERIOD) -> np.ndarray:
    """``rsi14`` (contrato §4.2): 0–100, Wilder(14) de ganho e de perda.

    Ganho ``max(ΔC, 0)`` e perda ``max(−ΔC, 0)`` por barra; as duas séries recebem Wilder com
    ``α = 1/period`` e semente = média simples das ``period`` primeiras variações, então o
    primeiro valor sai na **barra 15** (mínimo do contrato). Casos de borda do contrato:
    ``P = 0`` e ``G > 0`` → 100; ``G = P = 0`` → 50 (janela parada é valor, não ausência);
    ``G = 0`` e ``P > 0`` → 0. Abaixo de 100 barras o pipeline marca ``warmup_short`` (§5).

    Conferência à mão com 15 fechamentos ajustados ``C0…C14``: ``Δ_i = C_i − C_{i−1}`` para
    ``i = 1…14``; ``G = média(max(Δ_i, 0))``; ``P = média(max(−Δ_i, 0))``;
    ``RSI = 100·G/(G + P)`` (que é ``100 − 100/(1 + G/P)``). Com um 16º fechamento,
    ``G ← (13·G + max(Δ15, 0))/14`` e ``P ← (13·P + max(−Δ15, 0))/14``, e o RSI é refeito.
    """
    if period < 1:
        raise ValueError(f"período do RSI precisa ser ≥ 1; recebido {period}")
    values = _array(close)
    out = np.full(values.size, np.nan)
    if values.size < period + 1:
        return out
    change = np.diff(values)
    finite = np.isfinite(change)
    gains = np.where(finite, np.maximum(change, 0.0), np.nan)
    losses = np.where(finite, np.maximum(-change, 0.0), np.nan)
    average_gain = _wilder(gains, period)
    average_loss = _wilder(losses, period)
    ok = np.isfinite(average_gain) & np.isfinite(average_loss)
    gain = average_gain[ok]
    loss = average_loss[ok]
    result = np.empty(gain.size)
    with_loss = loss > 0.0
    only_gain = (loss == 0.0) & (gain > 0.0)
    flat = (loss == 0.0) & (gain == 0.0)
    result[with_loss] = 100.0 - 100.0 / (1.0 + gain[with_loss] / loss[with_loss])
    result[only_gain] = 100.0
    result[flat] = 50.0
    out[1:][ok] = result
    return out


def macd(
    close: Sequence[float],
    *,
    fast: int = MACD_FAST,
    slow: int = MACD_SLOW,
    signal: int = MACD_SIGNAL,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``macd_pct``, ``macd_signal_pct`` e ``macd_hist_pct`` (contrato §4.2), em **%**.

    Nível ``100·(EMA_fast − EMA_slow)/C_t`` (mínimo 26 barras); a EMA de 9 barras **do nível**
    é o ``macd_signal_pct`` e o histograma é nível − essa média (mínimo 34 barras, as duas do
    contrato). A EMA usa ``α = 2/(n+1)`` com semente SMA — não é o Wilder de RSI/ATR/ADX. A
    média exponencial é em **R$**; o nível é dividido pelo fechamento de hoje, então o campo é
    % do preço. Fechamento nulo ou negativo → ``nan`` no nível (e no que deriva dele).
    """
    if not 0 < fast < slow or signal < 1:
        raise ValueError(f"MACD pede 0 < fast < slow e signal ≥ 1; recebido {fast}/{slow}/{signal}")
    values = _array(close)
    fast_ema = _ema(values, fast)
    slow_ema = _ema(values, slow)
    level = np.full(values.size, np.nan)
    ok = np.isfinite(fast_ema) & np.isfinite(slow_ema) & (values > 0.0)
    level[ok] = 100.0 * (fast_ema[ok] - slow_ema[ok]) / values[ok]
    smoothed = _ema(level, signal)
    return level, smoothed, level - smoothed


def atr_pct(
    high: Sequence[float],
    low: Sequence[float],
    close: Sequence[float],
    period: int = ATR_PERIOD,
) -> np.ndarray:
    """``atr14_pct`` (contrato §4.2): ``100·ATR/C_t``, em **%** do fechamento.

    ``TR = max(H−L, |H−C_{t−1}|, |L−C_{t−1}|)``; a primeira barra não tem ``C_{t−1}``, logo o
    vetor começa na segunda e o Wilder(14) fecha com 15 barras (mínimo do contrato).
    Fechamento não positivo → ``nan`` (a razão não existe).
    """
    highs = _array(high)
    lows = _array(low)
    closes = _array(close)
    _same_length(highs, lows, closes)
    range_ = _true_range(highs, lows, closes)
    average = _wilder(range_, period)
    return _ratio_pct(average, closes)


def directional_index(
    high: Sequence[float],
    low: Sequence[float],
    close: Sequence[float],
    period: int = ADX_PERIOD,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``adx14``, ``plus_di14`` e ``minus_di14`` (contrato §4.2), adimensionais.

    ``+DM = H_t − H_{t−1}`` quando supera ``L_{t−1} − L_t`` e é positivo, senão 0; ``−DM``
    simétrico. Wilder(period) de TR, +DM e −DM; ``±DI = 100·DM_s/TR_s``;
    ``DX = 100·|+DI − −DI|/(+DI + −DI)`` com 0 quando a soma é 0 (convenção do contrato); ADX =
    Wilder(period) de DX. O mínimo das **três** colunas é 28 barras (contrato §4.2) — o par
    ±DI, embora já calculável com 15, também sai ``nan`` antes disso, como o contrato pede.

    TR suavizado igual a zero (janela sem amplitude nenhuma) deixa ``±DI`` em ``nan`` — 0/0 não
    tem valor — e ``DX = 0`` pela convenção do contrato, então o ADX segue definido.

    **Invariância à escala** (o atalho ``K_d`` do §4.1.6 depende disto): ``H/L/C`` são divididos
    pelo primeiro fechamento finito positivo (constante positiva, sem unidade) — DM, TR, DI e DX
    são razões, então o resultado não muda, mas o cálculo passa a ser feito em torno de 1 em vez
    de no preço em reais ou nos pontos do índice. E o empate ``+DM`` × ``−DM`` usa
    ``DM_TIE_RTOL``: sem isso o último bit da multiplicação pelo fator de ajuste escolhia o lado
    e o ADX da mesma sessão mudava ~1e-3 entre a série final e a série como se via em ``d``.
    """
    highs = _array(high)
    lows = _array(low)
    closes = _array(close)
    _same_length(highs, lows, closes)
    size = closes.size
    adx = np.full(size, np.nan)
    plus_di = np.full(size, np.nan)
    minus_di = np.full(size, np.nan)
    if size < 2 * period:
        return adx, plus_di, minus_di

    highs, lows, closes = _dimensionless(highs, lows, closes)

    up_move = np.full(size, np.nan)
    down_move = np.full(size, np.nan)
    up_move[1:] = highs[1:] - highs[:-1]
    down_move[1:] = lows[:-1] - lows[1:]
    both = np.isfinite(up_move) & np.isfinite(down_move)
    tied = both & (
        np.abs(up_move - down_move) <= DM_TIE_RTOL * np.maximum(np.abs(up_move), np.abs(down_move))
    )
    plus_up = (up_move > down_move) & (up_move > 0.0) & ~tied
    down_up = (down_move > up_move) & (down_move > 0.0) & ~tied
    plus_dm = np.where(both, np.where(plus_up, up_move, 0.0), np.nan)
    minus_dm = np.where(both, np.where(down_up, down_move, 0.0), np.nan)

    range_ = _true_range(highs, lows, closes)
    range_s = _wilder(range_, period)
    plus_s = _wilder(plus_dm, period)
    minus_s = _wilder(minus_dm, period)
    ready = np.isfinite(range_s) & np.isfinite(plus_s) & np.isfinite(minus_s)
    scaled = ready & (range_s > 0.0)
    plus_di[scaled] = 100.0 * plus_s[scaled] / range_s[scaled]
    minus_di[scaled] = 100.0 * minus_s[scaled] / range_s[scaled]

    dx = np.full(size, np.nan)
    dx[scaled] = _dx(plus_di[scaled], minus_di[scaled])
    flat = ready & (range_s == 0.0)
    dx[flat] = 0.0

    adx = _wilder(dx, period)
    # O contrato §4.2 dá 28 barras (2·period) como mínimo das TRÊS colunas: o par ±DI é
    # calculável com 15, mas sai null antes disso para a pipeline ter uma regra só.
    plus_di[: 2 * period - 1] = np.nan
    minus_di[: 2 * period - 1] = np.nan
    return adx, plus_di, minus_di


def bollinger(
    close: Sequence[float], period: int = BOLLINGER_PERIOD
) -> tuple[np.ndarray, np.ndarray]:
    """``bb_pct_b`` e ``bb_width_pct`` (contrato §4.2), mínimo de 20 barras.

    ``m = SMA_20`` e ``s =`` desvio **populacional** (``ddof = 0``) das 20 barras;
    ``%B = (C − (m − 2s))/(4s)`` e largura ``= 100·4s/m`` em **%** da média. Janela plana
    (``s = 0``) → ``nan`` nas duas colunas, com a flag ``flat_window`` na pipeline (§5): o %B
    é 0/0 e a largura nula é degenerada — zero silencioso é proibido (§1.3). Média nula ou
    negativa → ``nan`` (a largura perde a base).
    """
    values = _array(close)
    pct_b = np.full(values.size, np.nan)
    width = np.full(values.size, np.nan)
    if values.size < period:
        return pct_b, width
    average = _sma(values, period)
    view = sliding_window_view(values, period)
    deviation = np.full(values.size, np.nan)
    finite = np.isfinite(view).all(axis=1)
    deviation[period - 1 :] = np.where(finite, view.std(axis=1, ddof=0), np.nan)
    usable = np.isfinite(deviation) & (deviation > 0.0) & (average > 0.0)
    pct_b[usable] = (values[usable] - (average[usable] - 2.0 * deviation[usable])) / (
        4.0 * deviation[usable]
    )
    width[usable] = 100.0 * 4.0 * deviation[usable] / average[usable]
    return pct_b, width


def rolling_high(high: Sequence[float], window: int = LONG_WINDOW) -> np.ndarray:
    """Máxima das últimas ``window`` barras **incluindo hoje**, em **R$** (contrato §4.2).

    Serve ``high_252_brl``. No começo da série a janela **encolhe** e o valor sai com o que
    houver, exatamente como o contrato manda para 52 semanas ("com o que houver +
    ``window_short``"): o número é o máximo das barras disponíveis e a flag é da pipeline.
    Barra não finita na janela → ``nan`` (a máxima não está definida).
    """
    return _rolling_extreme(_array(high), window, np.max)


def rolling_low(low: Sequence[float], window: int = LONG_WINDOW) -> np.ndarray:
    """Mínima das últimas ``window`` barras **incluindo hoje**, em **R$** (contrato §4.2).

    Par de ``rolling_high`` para ``low_252_brl``: janela encolhendo no começo da série
    (``window_short`` é flag da pipeline); barra não finita na janela → ``nan``.
    """
    return _rolling_extreme(_array(low), window, np.min)


def sessions_since_high(high: Sequence[float], window: int = LONG_WINDOW) -> np.ndarray:
    """``sessions_since_high_252`` (contrato §4.2): barras desde a máxima, ``0`` = hoje.

    Máxima das últimas ``window`` barras **incluindo hoje**; quando o mesmo valor aparece mais
    de uma vez na janela, conta a ocorrência **mais recente** (a máxima foi tocada de novo, e o
    número menor é o fato literal da última sessão que a tocou). Vetor ``float64`` com ``nan``
    antes da história mínima: a coluna do §3.1 é ``int`` e a conversão (``nan`` → ``None``) é
    do pipeline, porque ``int64`` não representa ausência.
    """
    values = _array(high)
    out = np.full(values.size, np.nan)
    if window < 1:
        raise ValueError(f"janela precisa ser ≥ 1; recebido {window}")
    for index in range(values.size):
        first = max(0, index - window + 1)
        chunk = values[first : index + 1]
        if not np.isfinite(chunk).all():
            continue
        peak = chunk.max()
        occurrences = np.flatnonzero(chunk == peak)
        out[index] = float(index - first - int(occurrences[-1]))
    return out


def donchian_high(high: Sequence[float], window: int) -> np.ndarray:
    """``donchianN_high_brl`` (contrato §4.2): máxima das ``N`` barras **anteriores**, em R$.

    Exclui a barra de hoje (o canal é o que o preço de hoje pode romper), por isso o mínimo é
    ``N+1`` barras. Barra não finita na janela → ``nan``.
    """
    return _donchian(_array(high), window, np.max)


def donchian_low(low: Sequence[float], window: int) -> np.ndarray:
    """``donchianN_low_brl`` (contrato §4.2): mínima das ``N`` barras **anteriores**, em R$.

    Par de ``donchian_high``; exclui hoje e exige ``N+1`` barras. Barra não finita na janela →
    ``nan``.
    """
    return _donchian(_array(low), window, np.min)


def open_gaps(high: Sequence[float], low: Sequence[float], window: int = GAPS_WINDOW) -> np.ndarray:
    """``open_gaps_60`` (contrato §4.2): gaps ainda **abertos** nas últimas 60 barras.

    Gap de alta em ``t`` quando ``L_t > H_{t−1}``; de baixa quando ``H_t < L_{t−1}``. Fica
    **aberto** em ``d`` quando nenhuma barra de ``t+1`` a ``d`` voltou ao nível: ``L ≤ H_{t−1}``
    fecha o de alta e ``H ≥ L_{t−1}`` fecha o de baixa. Conta os dois tipos num número só (é o
    que o contrato pede). Mínimo de 61 barras; preço não finito em qualquer barra da janela →
    ``nan``. Contagem ``0`` é valor medido (nenhum gap aberto), não ausência de história.

    As comparações usam ``GAP_TIE_RTOL``: preço que **toca** o extremo do dia anterior
    (``L_t = H_{t−1}``) não é gap, e sem a tolerância o último bit da escala de ajuste decidia
    (o mesmo papel contava 1 gap a mais numa das séries).
    """
    highs = _array(high)
    lows = _array(low)
    _same_length(highs, lows)
    size = highs.size
    out = np.full(size, np.nan)
    if window < 1:
        raise ValueError(f"janela precisa ser ≥ 1; recebido {window}")
    for index in range(window, size):
        first = index - window
        block_high = highs[first : index + 1]
        block_low = lows[first : index + 1]
        if not (np.isfinite(block_high).all() and np.isfinite(block_low).all()):
            continue
        previous_high = block_high[:-1]
        previous_low = block_low[:-1]
        today_high = block_high[1:]
        today_low = block_low[1:]
        later_min_low = np.append(np.minimum.accumulate(block_low[::-1])[::-1][2:], np.inf)
        later_max_high = np.append(np.maximum.accumulate(block_high[::-1])[::-1][2:], -np.inf)
        up_open = _strictly_above(today_low, previous_high) & _strictly_above(
            later_min_low, previous_high
        )
        down_open = _strictly_above(previous_low, today_high) & _strictly_above(
            previous_low, later_max_high
        )
        out[index] = float(up_open.sum() + down_open.sum())
    return out


def volume_relative(volume: Sequence[float], window: int = VOLUME_WINDOW) -> np.ndarray:
    """``vol_rel_20`` (contrato §4.2): ``V_t / média(V_{t−20..t−1})``, em **vezes**.

    A média **exclui** o volume de hoje (senão a razão se auto-limita) e cobre as 20 barras
    anteriores; mínimo de 21 barras. Média nula ou não finita → ``nan`` — divisão por zero não
    vira ``inf`` nem ``0``.
    """
    values = _array(volume)
    average = _sma(values, window)
    out = np.full(values.size, np.nan)
    if values.size <= window:
        return out
    previous_mean = average[:-1]
    current = values[1:]
    ok = np.isfinite(current) & np.isfinite(previous_mean) & (previous_mean > 0.0)
    out[1:][ok] = current[ok] / previous_mean[ok]
    return out


def up_volume_share(
    close: Sequence[float], volume: Sequence[float], window: int = VOLUME_WINDOW
) -> np.ndarray:
    """``up_volume_share_20_pct`` (contrato §4.2): **%** do volume das barras de alta.

    Nas últimas 20 barras, ``100·ΣV(C_t > C_{t−1}) / ΣV``; mínimo de 21 barras, porque a mais
    antiga das 20 precisa do fechamento anterior para saber se subiu. Volume total nulo →
    ``nan``: 0/0 não é "0%". O percentual não depende da unidade do volume (R$ ou ações).
    """
    closes = _array(close)
    volumes = _array(volume)
    _same_length(closes, volumes)
    size = closes.size
    out = np.full(size, np.nan)
    if window < 1:
        raise ValueError(f"janela precisa ser ≥ 1; recebido {window}")
    if size <= window:
        return out
    close_view = sliding_window_view(closes, window + 1)
    volume_view = sliding_window_view(volumes, window + 1)
    risen = close_view[:, 1:] > close_view[:, :-1]
    traded = volume_view[:, 1:]
    finite = np.isfinite(close_view).all(axis=1) & np.isfinite(traded).all(axis=1)
    total = np.where(finite, traded.sum(axis=1), np.nan)
    rising = np.where(finite, np.where(risen, traded, 0.0).sum(axis=1), np.nan)
    usable = finite & (total > 0.0)
    share = np.full(total.shape, np.nan)
    share[usable] = 100.0 * rising[usable] / total[usable]
    out[window:] = share
    return out


def dist_from_level_pct(price: Sequence[float], level: Sequence[float]) -> np.ndarray:
    """``dist_high_252_pct``, ``dist_low_252_pct`` e ``close_vs_avg_pct`` (§4.2), em **%**.

    ``100·(C/L − 1)`` com ``L`` valendo a máxima de 252 barras, a mínima de 252 barras ou o
    preço médio da própria barra — no ``close_vs_avg_pct`` os dois lados já vêm ajustados do
    F15.4 ("mesmo ajuste de C"). ``L`` nulo, negativo ou não finito → ``nan``; ``L > C`` é
    normal e dá distância negativa.
    """
    prices = _array(price)
    levels = _array(level)
    _same_length(prices, levels)
    out = np.full(prices.size, np.nan)
    ok = np.isfinite(prices) & np.isfinite(levels) & (levels > 0.0)
    out[ok] = 100.0 * (prices[ok] / levels[ok] - 1.0)
    return out


def technical_vectors(
    adj: AdjustedBarsLike,
    *,
    bench_closes_by_date: Mapping[date, float] | None = None,
) -> dict[str, np.ndarray]:
    """Todos os vetores do §4.2, nas colunas exatas do §3.1 (contrato F15).

    ``adj`` é a série final do F15.4 (``AdjustedBars``: preços em R$, ordem cronológica). O
    retorno tem uma entrada por nome em ``TECHNICAL_COLUMNS``, cada uma um ``np.ndarray`` de
    ``float64`` do comprimento de ``adj.dates``, com ``nan`` onde falta história. Nenhuma
    coluna de §4.3 (distribuição) ou §4.4 (mercado/câmbio) sai daqui.

    ``bench_closes_by_date`` existe porque a assinatura está fixada em ``docs/prompts/f15.md``
    (F15.5) e **não** é lida: ``rs_20_pp``/``rs_60_pp``/``rs_252_pp`` e as colunas de beta são
    do §4.4, dono F15.6 (``derive/distribution.py``). Passar o benchmark aqui não muda vetor
    nenhum — nenhuma coluna deste módulo depende do Ibovespa.
    """
    count = _check_lengths(adj)
    if count == 0:
        return {name: np.full(0, np.nan) for name in TECHNICAL_COLUMNS}

    high = _array(adj.high)
    low = _array(adj.low)
    close = _array(adj.close)
    average = _array(adj.avg)
    volume = _array(adj.volume_brl)

    high_252 = rolling_high(high, LONG_WINDOW)
    low_252 = rolling_low(low, LONG_WINDOW)
    macd_level, macd_signal, macd_hist = macd(close)
    adx, plus_di, minus_di = directional_index(high, low, close, ADX_PERIOD)
    pct_b, width = bollinger(close, BOLLINGER_PERIOD)

    vectors: dict[str, np.ndarray] = {}
    for window in RETURN_WINDOWS:
        vectors[f"ret_{window}d_pct"] = returns_pct(close, window)
    for window in SMA_WINDOWS:
        vectors[f"dist_sma{window}_pct"] = dist_sma_pct(close, window)
    for window in SLOPE_WINDOWS:
        vectors[f"sma{window}_slope_pct"] = sma_slope_pct(close, window)
    vectors["rsi14"] = rsi(close, RSI_PERIOD)
    vectors["macd_pct"] = macd_level
    vectors["macd_signal_pct"] = macd_signal
    vectors["macd_hist_pct"] = macd_hist
    vectors["atr14_pct"] = atr_pct(high, low, close, ATR_PERIOD)
    vectors["adx14"] = adx
    vectors["plus_di14"] = plus_di
    vectors["minus_di14"] = minus_di
    vectors["bb_pct_b"] = pct_b
    vectors["bb_width_pct"] = width
    vectors["high_252_brl"] = high_252
    vectors["low_252_brl"] = low_252
    vectors["dist_high_252_pct"] = dist_from_level_pct(close, high_252)
    vectors["dist_low_252_pct"] = dist_from_level_pct(close, low_252)
    vectors["sessions_since_high_252"] = sessions_since_high(high, LONG_WINDOW)
    for window in DONCHIAN_WINDOWS:
        vectors[f"donchian{window}_high_brl"] = donchian_high(high, window)
        vectors[f"donchian{window}_low_brl"] = donchian_low(low, window)
    vectors["open_gaps_60"] = open_gaps(high, low, GAPS_WINDOW)
    vectors["vol_rel_20"] = volume_relative(volume, VOLUME_WINDOW)
    vectors["up_volume_share_20_pct"] = up_volume_share(close, volume, VOLUME_WINDOW)
    vectors["close_vs_avg_pct"] = dist_from_level_pct(close, average)

    if tuple(vectors) != TECHNICAL_COLUMNS:
        missing = [name for name in TECHNICAL_COLUMNS if name not in vectors]
        extra = [name for name in vectors if name not in TECHNICAL_COLUMNS]
        raise RuntimeError(f"colunas fora do contrato §3.1: faltando {missing}, sobrando {extra}")
    return vectors


def _array(values: Sequence[float]) -> np.ndarray:
    """Lista (ou vetor) de preços em ``float64``; nunca copia duas vezes."""
    return np.asarray(values, dtype=np.float64)


def _same_length(*arrays: np.ndarray) -> None:
    """Falha explícita se os vetores não vêm da mesma série (nunca alinhamento silencioso)."""
    sizes = {array.size for array in arrays}
    if len(sizes) != 1:
        raise ValueError(f"vetores de comprimentos diferentes: {sorted(sizes)}")


def _check_lengths(adj: AdjustedBarsLike) -> int:
    """Comprimento comum das listas de ``AdjustedBars``; ``ValueError`` se divergirem."""
    fields = ("dates", "open", "high", "low", "close", "avg", "qty", "volume_brl")
    sizes = {name: len(getattr(adj, name)) for name in fields}
    size = sizes["dates"]
    divergent = {name: value for name, value in sizes.items() if value != size}
    if divergent:
        raise ValueError(
            f"AdjustedBars com listas de comprimentos diferentes: {divergent} (dates={size})"
        )
    return size


def _sma(values: np.ndarray, window: int) -> np.ndarray:
    """``SMA_N``: média simples das últimas ``N`` barras (inclusive hoje); ``nan`` antes."""
    if window < 1:
        raise ValueError(f"janela da média precisa ser ≥ 1; recebido {window}")
    out = np.full(values.size, np.nan)
    if values.size < window:
        return out
    view = sliding_window_view(values, window)
    finite = np.isfinite(view).all(axis=1)
    out[window - 1 :] = np.where(finite, view.mean(axis=1), np.nan)
    return out


def _rolling_extreme(
    values: np.ndarray, window: int, reduce: Callable[..., np.ndarray]
) -> np.ndarray:
    """Máximo/mínimo de ``window`` barras terminando em cada posição (janela encolhe no início)."""
    if window < 1:
        raise ValueError(f"janela precisa ser ≥ 1; recebido {window}")
    out = np.full(values.size, np.nan)
    size = values.size
    head = min(window - 1, size)
    for index in range(head):
        chunk = values[: index + 1]
        if np.isfinite(chunk).all():
            out[index] = reduce(chunk)
    if size >= window:
        view = sliding_window_view(values, window)
        finite = np.isfinite(view).all(axis=1)
        out[window - 1 :] = np.where(finite, reduce(view, axis=1), np.nan)
    return out


def _donchian(values: np.ndarray, window: int, reduce: Callable[..., np.ndarray]) -> np.ndarray:
    """Extremo das ``window`` barras **anteriores** a cada posição (exclui a de hoje)."""
    if window < 1:
        raise ValueError(f"janela precisa ser ≥ 1; recebido {window}")
    out = np.full(values.size, np.nan)
    size = values.size
    if size <= window:
        return out
    view = sliding_window_view(values, window)
    finite = np.isfinite(view).all(axis=1)
    reduced = np.where(finite, reduce(view, axis=1), np.nan)
    out[window:] = reduced[: size - window]
    return out


def _first_finite_block(values: np.ndarray, length: int) -> int | None:
    """Índice do primeiro bloco de ``length`` valores finitos consecutivos (ou ``None``)."""
    if length < 1 or values.size < length:
        return None
    finite = np.isfinite(values).astype(np.int64)
    counts = np.convolve(finite, np.ones(length, dtype=np.int64), mode="valid")
    hits = np.flatnonzero(counts == length)
    return int(hits[0]) if hits.size else None


def _smoothed(values: np.ndarray, period: int, alpha: float) -> np.ndarray:
    """Média recursiva com semente SMA e ``alpha`` fixo (Wilder ``1/n``, EMA ``2/(n+1)``)."""
    if period < 1:
        raise ValueError(f"período precisa ser ≥ 1; recebido {period}")
    out = np.full(values.size, np.nan)
    start = _first_finite_block(values, period)
    if start is None:
        return out
    out[start + period - 1] = values[start : start + period].mean()
    for index in range(start + period, values.size):
        previous = out[index - 1]
        current = values[index]
        if np.isfinite(previous) and np.isfinite(current):
            out[index] = previous + alpha * (current - previous)
    return out


def _wilder(values: np.ndarray, period: int) -> np.ndarray:
    """Wilder(``period``): ``α = 1/period``, semente = média simples dos ``period`` primeiros."""
    return _smoothed(values, period, 1.0 / period)


def _ema(values: np.ndarray, period: int) -> np.ndarray:
    """EMA(``period``): ``α = 2/(period+1)``, semente = SMA dos ``period`` primeiros (§4.2)."""
    return _smoothed(values, period, 2.0 / (period + 1.0))


def _true_range(highs: np.ndarray, lows: np.ndarray, closes: np.ndarray) -> np.ndarray:
    """``TR = max(H−L, |H−C_{t−1}|, |L−C_{t−1}|)``; a 1ª barra não tem ``C_{t−1}`` (``nan``)."""
    out = np.full(closes.size, np.nan)
    if closes.size < 2:
        return out
    previous = closes[:-1]
    out[1:] = np.maximum.reduce(
        [highs[1:] - lows[1:], np.abs(highs[1:] - previous), np.abs(lows[1:] - previous)]
    )
    return out


def _dx(plus_di: np.ndarray, minus_di: np.ndarray) -> np.ndarray:
    """``DX = 100·|+DI − −DI|/(+DI + −DI)``, com 0 quando a soma é 0 (contrato §4.2)."""
    total = plus_di + minus_di
    denominator = np.where(total == 0.0, 1.0, total)
    out = 100.0 * np.abs(plus_di - minus_di) / denominator
    return np.where(total == 0.0, 0.0, out)


def _ratio_pct(numerator: np.ndarray, denominator: np.ndarray) -> np.ndarray:
    """``100·num/den`` em **%**, com ``nan`` onde o denominador não é positivo/finito."""
    out = np.full(numerator.size, np.nan)
    ok = np.isfinite(numerator) & np.isfinite(denominator) & (denominator > 0.0)
    out[ok] = 100.0 * numerator[ok] / denominator[ok]
    return out


def _dimensionless(
    highs: np.ndarray, lows: np.ndarray, closes: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Divide ``H/L/C`` pelo primeiro fechamento finito positivo (constante, sem unidade).

    DM, TR, DI e DX são razões entre grandezas de mesma unidade; dividir as três séries pela
    mesma constante positiva não muda nenhum resultado e deixa o cálculo em torno de 1 — o
    mesmo código serve para ação em reais e para índice em pontos. Série sem fechamento
    positivo (só ``nan``) volta intacta: não existe divisor legítimo e a função seguinte já
    devolve ``nan``.
    """
    finite = closes[np.isfinite(closes) & (closes > 0.0)]
    if finite.size == 0:
        return highs, lows, closes
    scale = float(finite[0])
    return highs / scale, lows / scale, closes / scale


def _strictly_above(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    """``left > right`` com ``GAP_TIE_RTOL``: empate de preço conta como "não acima"."""
    return left - right > GAP_TIE_RTOL * np.abs(right)
