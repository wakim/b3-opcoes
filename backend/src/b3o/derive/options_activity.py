"""Atividade em opções do papel na sessão (F15.9, contrato §4.7).

Módulo **puro**: entram as linhas de opção de uma sessão (mercado `070` = call,
`080` = put) e a sequência dos volumes totais de opções das 20 sessões
anteriores; sai `OptionsActivity`. Sem I/O, sem DuckDB, sem relógio.

**`trades` é proibido aqui** (contrato §1.10; AGENTS: o campo do COTAHIST tem 5
dígitos e trunca acima de 99.999 — B3SA3 em 27/11/2026 grava 13.698 contra
113.724 do OBM; BOVA11, 20.793 contra 120.834). Atividade é só `volume`
(financeiro, centavos no lake). `qty` (ações) existe na linha mas não entra nesta
seção: quantidade é insumo da §4.8 (`days_to_liquidate`), não da §4.7.

Regras do §4.7, nesta ordem:

1. **Papel pelo ISIN, nunca por prefixo de ticker** (contrato §1.9; armadilha 1
   do AGENTS: PETR3 e PETR4 usam o mesmo prefixo de ticker de opção e 11 séries
   `PETR*` contaminaram uma conferência feita por `ticker LIKE 'PETR%'`). A linha
   traz `isin_underlying` **e** o papel já resolvido (`underlying`); este módulo
   só confere, não resolve. Linha sem papel resolvido — o caso AUAU, cujo dia ex
   vem com o placeholder `BRAUAUCDAXX1`, que não casa com nenhuma linha
   `010`/`020` — fica **fora** da soma e é contada em `unresolved_isin_count`.
   Nada é atribuído por prefixo de ticker nem por raiz de ISIN.
2. **`IBOV11` fica fora** (contrato §1.11): é a pseudo-linha do Ibovespa no `010`,
   **em pontos**, e as opções de índice resolvem para ela. Papel-alvo `IBOV11` →
   volumes `None` (a coluna não recebe atividade; não é zero medido); linha de
   índice que aparece num lote de outro papel é descartada e contada em
   `n_index_rows`.
3. **Deduplicar `(ticker, refdate)` ficando a de maior `volume`** — a mesma regra
   do `option_trades_on` (`options_on` não deduplica; o arquivo anual pode trazer
   a mesma chave duas vezes).
4. **`volume` do lake é centavos** (AGENTS) → `/100` dá R$. Nada é arredondado no
   cálculo, só na serialização.
5. `put_call_volume_ratio = put / call`; `call == 0` → `None` + flag
   `no_call_volume` — nunca divisão por zero, nunca zero silencioso.
6. `opt_volume_rel_20 = opt_volume_brl / média das 20 sessões anteriores`; sessão
   sem negócio vale **0 e conta no divisor** (convenção do F0.11, divisor 20
   fixo). Janela incompleta ou média 0 → `None` + `insufficient_history`.

O chamador é quem sabe a sessão: se a linha não trouxer `refdate`, passa
`refdate=` e o dedup agrupa por `ticker`. Um lote com mais de uma sessão é erro de
chamador (`ValueError`) — a §4.7 é por sessão e o histórico vem à parte.

Aceita dataclasses (o `OptionDay` de `query/service.py` serve: traz `side`, não
`market`) ou linhas de Parquet (mapeamento), pelo mesmo helper `_field` de
`derive/corporate_events.py`.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

MARKET_CALL = "070"
"""Mercado de call no COTAHIST (o lado vem do mercado, não do BDI)."""

MARKET_PUT = "080"
"""Mercado de put no COTAHIST."""

SIDE_CALL = "C"
"""`side` do leg (`OptionDay.side`) para call."""

SIDE_PUT = "P"
"""`side` do leg (`OptionDay.side`) para put."""

INDEX_UNDERLYING = "IBOV11"
"""Pseudo-linha do Ibovespa no `010`; opções de índice resolvem para ela (§1.11)."""

WINDOW = 20
"""Sessões da média do `opt_volume_rel_20` (convenção do F0.11)."""

CENTS_PER_BRL = 100.0
"""`volume` do lake é centavos (AGENTS); R$ = centavos / 100."""

_ABSENT = object()
"""Marca "a linha **não traz** o campo" — diferente de campo presente e vazio."""


class OptionRowLike(Protocol):
    """O mínimo que uma linha de opção precisa ter — nada além disto.

    `market` (`070`/`080`) **ou** `side` (`C`/`P`) identificam o lado; `refdate`,
    `underlying` (papel resolvido pelo ISIN) e `isin_underlying` são opcionais e
    lidos via `_optional`, para aceitar tanto o `OptionDay` quanto a linha crua.
    """

    @property
    def ticker(self) -> str: ...

    @property
    def volume(self) -> int: ...


@dataclass(frozen=True, slots=True)
class OptionsActivity:
    """Atividade em opções do papel numa sessão (contrato §3.1/§4.7).

    Volumes em **R$** (soma de `volume` em centavos dividida por 100); os três
    campos de volume valem `None` **só** no caso `IBOV11`, onde a §1.11 proíbe
    atividade em opções (não é zero medido). `put_call_volume_ratio` é
    adimensional; `opt_volume_rel_20` é múltiplo da média das 20 sessões
    anteriores.
    """

    underlying: str | None
    """Papel a que as linhas foram atribuídas (`None` quando a chamada não o diz)."""

    call_volume_brl: float | None
    """Σ `volume` das calls, R$ (§4.7)."""

    put_volume_brl: float | None
    """Σ `volume` das puts, R$ (§4.7)."""

    opt_volume_brl: float | None
    """`call_volume_brl + put_volume_brl`, R$ (§4.7)."""

    put_call_volume_ratio: float | None
    """`put / call`; `None` quando não há volume de call na sessão."""

    opt_volume_rel_20: float | None
    """`opt_volume_brl / média das 20 sessões anteriores` (sessão sem negócio = 0)."""

    n_series: int
    """Séries distintas (após o dedup) que entraram na soma."""

    n_duplicates_dropped: int
    """Linhas repetidas em `(ticker, refdate)` descartadas pelo dedup."""

    n_other_underlying_rows: int
    """Linhas de **outro** papel no lote (auditoria do chamador; fora da soma)."""

    n_index_rows: int
    """Linhas que resolveram para `IBOV11` e foram excluídas por isso (§1.11)."""

    unresolved_isin_count: int
    """Linhas sem papel resolvido (ISIN placeholder, caso AUAU) — fora da soma."""

    flags: list[str] = field(default_factory=list)
    """Flags da §5: `index_underlying`, `no_call_volume`, `insufficient_history`."""


def options_activity(
    rows_today: Iterable[OptionRowLike | Mapping[str, object]],
    totals_prev_20: Sequence[float],
    *,
    underlying: str | None = None,
    refdate: date | None = None,
) -> OptionsActivity:
    """Atividade em opções de um papel na sessão (contrato §4.7).

    `rows_today` são as linhas de opção (`070` call / `080` put) da **sessão**, já
    filtradas/escolhidas pelo chamador; cada uma traz `ticker`, `volume`
    (centavos) e, quando existirem, `market` ou `side`, `refdate`,
    `isin_underlying` e `underlying` (papel resolvido pelo ISIN). `totals_prev_20`
    são os volumes **totais de opções em R$** das 20 sessões anteriores do lake,
    na ordem em que aconteceram (sessão sem negócio = 0, contando no divisor).

    `underlying` nomeia o papel-alvo: filtra o lote (linha de outro papel é
    descartada e contada em `n_other_underlying_rows`), serve de papel para as
    linhas que não trazem `underlying` e é o gatilho da exclusão do `IBOV11`.
    `refdate` completa o dedup quando a linha não traz a data; um lote com mais de
    uma `refdate` é `ValueError` (a §4.7 é por sessão).

    Devolve `OptionsActivity` com os cinco campos da §3.1 exatamente com os nomes
    do contrato, mais as contagens de auditoria. Nunca divide por zero: sem call
    na sessão o ratio é `None` + `no_call_volume`; média anterior 0 ou janela
    incompleta → `None` + `insufficient_history`. `volume` negativo, mercado/side
    desconhecido, volumoso não numérico ou mais de 20 totais são `ValueError`
    (falha explícita, nunca zero silencioso).
    """
    target = _text(underlying)
    if target == INDEX_UNDERLYING:
        return _index_activity(target)

    flags: list[str] = []
    # (ticker, refdate) -> (volume em centavos, lado de maior volume)
    kept: dict[tuple[str, date | None], tuple[int, str]] = {}
    days: set[date] = set()
    duplicates = 0
    other_rows = 0
    index_rows = 0
    unresolved = 0

    for row in rows_today:
        ticker = _text(_field(row, "ticker"))
        if not ticker:
            raise ValueError("linha de opção sem `ticker`: o lote está mal formado")

        resolved = _paper_of(row)
        if resolved is _ABSENT:
            if target is None:
                raise ValueError(
                    f"linha de {ticker} sem `underlying` e chamada sem `underlying`: "
                    "o papel tem de ser resolvido pelo ISIN antes daqui (§1.9)"
                )
            resolved = target
        elif resolved is None:
            # campo presente e vazio: o ISIN não resolveu (placeholder, caso AUAU).
            # Nunca herda o papel-alvo — atribuir por semelhança é adivinhar papel.
            unresolved += 1
            continue
        if resolved == INDEX_UNDERLYING:
            index_rows += 1
            continue
        if target is not None and resolved != target:
            other_rows += 1
            continue

        day = _optional(row, "refdate")
        if day is not None:
            if not isinstance(day, date):
                raise ValueError(f"`refdate` de {ticker} não é date: {day!r}")
            if refdate is not None and day != refdate:
                raise ValueError(
                    f"linha de {ticker} é de {day}, mas a chamada diz {refdate}: "
                    "§4.7 é por sessão"
                )
            days.add(day)
        key = (ticker, day if day is not None else refdate)

        cents = _volume_cents(row, ticker)
        side = _side(row, ticker)
        current = kept.get(key)
        if current is not None:
            duplicates += 1
            if cents <= current[0]:
                continue
        kept[key] = (cents, side)

    if len(days) > 1:
        raise ValueError(
            f"lote com {len(days)} sessões ({min(days)} … {max(days)}): "
            "a §4.7 é por sessão, chame uma vez por refdate"
        )

    call_cents = 0
    put_cents = 0
    for cents, side in kept.values():
        if side == SIDE_CALL:
            call_cents += cents
        else:
            put_cents += cents

    call_brl = call_cents / CENTS_PER_BRL
    put_brl = put_cents / CENTS_PER_BRL
    opt_brl = (call_cents + put_cents) / CENTS_PER_BRL

    ratio: float | None
    if call_cents == 0:
        ratio = None
        flags.append("no_call_volume")
    else:
        ratio = put_cents / call_cents

    return OptionsActivity(
        underlying=target,
        call_volume_brl=call_brl,
        put_volume_brl=put_brl,
        opt_volume_brl=opt_brl,
        put_call_volume_ratio=ratio,
        opt_volume_rel_20=_relative_to_mean(opt_brl, totals_prev_20, flags),
        n_series=len(kept),
        n_duplicates_dropped=duplicates,
        n_other_underlying_rows=other_rows,
        n_index_rows=index_rows,
        unresolved_isin_count=unresolved,
        flags=flags,
    )


def _index_activity(target: str) -> OptionsActivity:
    """`IBOV11`: nenhuma atividade em opções é atribuída ao índice (§1.11).

    Volumes `None` (não medidos, não zero) e a flag `index_underlying` dizem por
    quê. As opções que resolvem para o índice existem no arquivo e o preço dele
    está em **pontos**; somá-las aqui misturaria o índice com papel de ação.
    """
    return OptionsActivity(
        underlying=target,
        call_volume_brl=None,
        put_volume_brl=None,
        opt_volume_brl=None,
        put_call_volume_ratio=None,
        opt_volume_rel_20=None,
        n_series=0,
        n_duplicates_dropped=0,
        n_other_underlying_rows=0,
        n_index_rows=0,
        unresolved_isin_count=0,
        flags=["index_underlying"],
    )


def _relative_to_mean(
    opt_volume_brl: float,
    totals_prev_20: Sequence[float],
    flags: list[str],
) -> float | None:
    """`opt / média das 20 sessões anteriores`; `None` quando não há base (§4.7).

    A média é a do F0.11: soma das 20 sessões **dividida por 20**, com sessão sem
    negócio valendo 0 — não se descarta zero nem se divide pelo número de sessões
    com negócio. Janela com menos de 20 valores (início do lake) e média 0 não
    têm razão honesta: `None` + `insufficient_history`, nunca 0 ou infinito.
    """
    totals = [_total_brl(value) for value in totals_prev_20]
    if len(totals) > WINDOW:
        raise ValueError(
            f"`totals_prev_20` tem {len(totals)} valores; a janela é de {WINDOW} sessões"
        )
    if len(totals) < WINDOW:
        flags.append("insufficient_history")
        return None
    mean = sum(totals) / WINDOW
    if mean <= 0.0:
        flags.append("insufficient_history")
        return None
    return opt_volume_brl / mean


def _total_brl(value: object) -> float:
    """Volume total de uma sessão anterior em R$; negativo/NaN é erro de chamador."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"volume anterior deve ser número em R$, recebi {value!r}")
    total = float(value)
    if not math.isfinite(total) or total < 0.0:
        raise ValueError(f"volume anterior inválido em R$: {value!r}")
    return total


def _volume_cents(row: OptionRowLike | Mapping[str, object], ticker: str) -> int:
    """`volume` da linha em centavos (AGENTS); ausente vale 0, negativo é erro."""
    raw = _optional(row, "volume")
    if raw is None:
        return 0
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"`volume` de {ticker} não é número: {raw!r}")
    if not math.isfinite(float(raw)):
        raise ValueError(f"`volume` de {ticker} não é finito: {raw!r}")
    cents = int(raw)
    if cents < 0:
        raise ValueError(f"`volume` de {ticker} negativo: {cents}")
    return cents


def _side(row: OptionRowLike | Mapping[str, object], ticker: str) -> str:
    """Lado da linha: `market` `070`/`080` manda; senão `side` `C`/`P` do leg.

    O mercado é autoridade (AGENTS: o lado vem de `070`/`080`, não do BDI); o
    `side` é o que o `OptionDay` carrega. Linha sem nenhum dos dois — ou com um
    valor que não é call nem put — é `ValueError`: somar num lado por chute
    contaminaria a atividade do papel inteiro.
    """
    market = _text(_optional(row, "market"))
    if market == MARKET_CALL:
        return SIDE_CALL
    if market == MARKET_PUT:
        return SIDE_PUT
    side = _text(_optional(row, "side"))
    if side == SIDE_CALL:
        return SIDE_CALL
    if side == SIDE_PUT:
        return SIDE_PUT
    raise ValueError(
        f"{ticker} sem lado: `market` = {market!r} (esperado {MARKET_CALL}/{MARKET_PUT}) "
        f"e `side` = {side!r} (esperado {SIDE_CALL}/{SIDE_PUT})"
    )


def _paper_of(row: OptionRowLike | Mapping[str, object]) -> object:
    """Papel resolvido pelo ISIN (§1.9), com três estados possíveis.

    `_ABSENT` = a linha não traz `underlying` (o chamador ainda precisa resolver);
    `None` = o campo veio **presente e vazio**, isto é, o ISIN não resolveu
    (placeholder do caso AUAU) e a linha fica fora; texto = papel resolvido.
    Nunca herda o papel-alvo por semelhança — atribuir por prefixo é a armadilha 1.
    """
    if isinstance(row, Mapping):
        if "underlying" not in row:
            return _ABSENT
        return _text(row.get("underlying"))
    if not hasattr(row, "underlying"):
        return _ABSENT
    return _text(row.underlying)  # type: ignore[attr-defined]


def _text(value: object) -> str | None:
    """Texto do campo sem espaço à direita (armadilha 5 do AGENTS); vazio é `None`."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _field(row: OptionRowLike | Mapping[str, object], name: str) -> object:
    """`row.name` no dataclass, `row[name]` numa linha do Parquet (campo obrigatório)."""
    if isinstance(row, Mapping):
        return row[name]
    return getattr(row, name)


def _optional(row: OptionRowLike | Mapping[str, object], name: str) -> object:
    """Como `_field`, mas campo ausente devolve `None` em vez de levantar."""
    if isinstance(row, Mapping):
        return row.get(name)
    return getattr(row, name, None)
