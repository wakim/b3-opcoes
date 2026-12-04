"""Filtros salvos (F19.4-F19.6, ADR-107) — linguagem e avaliador **puros**.

`definition` é uma lista de condições `{field, op, value}` ligadas por **E**
(sem OU, sem expressão livre). Este módulo **não** faz I/O e não conhece o
lake: recebe a linha já lida pela `QueryService` (o valor **publicado**, 6
casas) e devolve `bool`. Nenhum número nasce aqui.

Regras do contrato `docs/contratos/f19.md` §4:

- `op ∈ {<, <=, >, >=, =, between, in}`; `between` leva `[min, max]` e `in`
  leva uma lista de 1 a 50 itens; datas em ISO `AAAA-MM-DD`;
- **nulo nunca casa** — condição cujo valor é `None` (ou ausente no contexto)
  avalia falso, qualquer que seja o operador (inclusive `=` e `in`);
- comparação numérica usa o valor **publicado** (`api.serialize.rounded_public`,
  6 casas); `vrp_rv20_pts` subtrai as duas componentes publicadas
  (`public_difference`), nunca `round(a − b, 6)`;
- texto (`ticker`, `liquidity_tier`) só aceita `=` e `in`; ordem/`between` em
  texto é `bad_request`;
- nível `underlying` quando todos os campos são de papel; `series` quando
  qualquer campo é da ficha (misto exige o papel **e** a série).

O import de `b3o.api.serialize` é **tardio** (dentro das funções): o pacote
`b3o.api` importa `b3o.query.service` no `__init__`, e `service` importa este
módulo — um import de topo fecharia o ciclo. O arredondamento é o mesmo objeto,
não uma segunda implementação.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

FILTER_OPS: tuple[str, ...] = ("<", "<=", ">", ">=", "=", "between", "in")
"""Operadores aceitos (`docs/contratos/f19.md` §4)."""

ORDER_OPS: frozenset[str] = frozenset({"<", "<=", ">", ">=", "between"})
"""Operadores de ordem: só `num`/`int`/`date` (texto é `bad_request`)."""

MAX_CONDITIONS = 20
"""Teto de condições de uma definição (lista vazia é `bad_request`: casa tudo)."""

MAX_IN_ITEMS = 50
"""Teto da lista de `in`."""

LEVEL_UNDERLYING = "underlying"
LEVEL_SERIES = "series"

TEXT_FIELDS: frozenset[str] = frozenset({"ticker", "liquidity_tier"})
DATE_FIELDS: frozenset[str] = frozenset({"shock_date", "maturity"})
INT_FIELDS: frozenset[str] = frozenset({"n_series", "n_liquid_series", "n_expiries", "du"})
LIQUIDITY_TIERS: frozenset[str] = frozenset({"A", "B", "C"})

_GROUPS: tuple[str, ...] = ("screen", "stock", "vol_clean", "skew_pct", "entry_sheet")

FIELD_SPECS: dict[str, tuple[str, str]] = {
    # grupo `screen` — nível `underlying` (13 campos, contrato §4)
    "spot_brl": ("screen", "num"),
    "iv_atm_30d": ("screen", "num"),
    "iv_pct_252": ("screen", "num"),
    "iv_rank_252": ("screen", "num"),
    "rv20": ("screen", "num"),
    "rv30": ("screen", "num"),
    "vrp": ("screen", "num"),
    "n_series": ("screen", "int"),
    "n_liquid_series": ("screen", "int"),
    "n_expiries": ("screen", "int"),
    "days_to_liquidate": ("screen", "num"),
    "forward_30d": ("screen", "num"),
    "exp_move_1s_30d": ("screen", "num"),
    # grupo `stock` — nível `underlying` (14 campos)
    "ret_5d_pct": ("stock", "num"),
    "ret_20d_pct": ("stock", "num"),
    "ret_60d_pct": ("stock", "num"),
    "ret_252d_pct": ("stock", "num"),
    "rsi14": ("stock", "num"),
    "atr14_pct": ("stock", "num"),
    "adx14": ("stock", "num"),
    "beta_252": ("stock", "num"),
    "dist_high_252_pct": ("stock", "num"),
    "dist_low_252_pct": ("stock", "num"),
    "vol_rel_20": ("stock", "num"),
    "rv_cc_30": ("stock", "num"),
    "div_yield_ttm_pct": ("stock", "num"),
    "max_drawdown_252_pct": ("stock", "num"),
    # grupo `vol_clean` — nível `underlying` (2 campos)
    "vrp_rv20_pts": ("vol_clean", "num"),
    "shock_date": ("vol_clean", "date"),
    # grupo `skew_pct` — nível `underlying` (3 campos)
    "rr25_pct_252": ("skew_pct", "num"),
    "bfly25_pct_252": ("skew_pct", "num"),
    "ts_slope_pct_252": ("skew_pct", "num"),
    # grupo `entry_sheet` — nível `series` (14 campos)
    "entry_price_brl": ("entry_sheet", "num"),
    "breakeven_brl": ("entry_sheet", "num"),
    "breakeven_move_pct": ("entry_sheet", "num"),
    "breakeven_move_sigma": ("entry_sheet", "num"),
    "theta_pct_premium": ("entry_sheet", "num"),
    "elasticity": ("entry_sheet", "num"),
    "roundtrip_cost_pct": ("entry_sheet", "num"),
    "p_itm_rn": ("entry_sheet", "num"),
    "du": ("entry_sheet", "int"),
    "delta": ("entry_sheet", "num"),
    # O contrato §4 chama o campo de `iv`; a linha da ficha guarda `iv_pct`.
    "iv": ("entry_sheet", "num"),
    "liquidity_tier": ("entry_sheet", "text"),
    "ticker": ("entry_sheet", "text"),
    "maturity": ("entry_sheet", "date"),
}

FILTER_FIELDS: tuple[str, ...] = tuple(FIELD_SPECS)
"""Lista branca na ordem do contrato (grupo a grupo)."""


def field_list_hint() -> str:
    """Lista completa por grupo, para o `hint` do 400 (não há campo `details`)."""
    parts: list[str] = []
    for group in _GROUPS:
        names = [name for name, (owner, _kind) in FIELD_SPECS.items() if owner == group]
        parts.append(f"{group}: [{', '.join(names)}]")
    return "campos válidos — " + "; ".join(parts)


_LIST_HINT = field_list_hint()


class FilterDefinitionError(ValueError):
    """Definição inválida (vira `400 bad_request` na borda, sem traceback)."""

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint or _LIST_HINT


@dataclass(frozen=True, slots=True)
class Condition:
    """Uma condição já validada e tipada (o avaliador não reparseia nada)."""

    field: str
    op: str
    value: Any
    group: str
    kind: str


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _typed(field: str, value: object) -> object:
    """Converte/valida um valor escalar para o tipo do campo (§4.4 item 6)."""
    kind = FIELD_SPECS[field][1]
    if value is None:
        raise FilterDefinitionError(f"valor nulo não é aceito em {field!r}")
    if kind == "text":
        if not isinstance(value, str):
            raise FilterDefinitionError(f"campo de texto {field!r} exige string")
        text = value.strip()
        if not text:
            raise FilterDefinitionError(f"campo de texto {field!r} exige string não vazia")
        if field == "liquidity_tier" and text not in LIQUIDITY_TIERS:
            raise FilterDefinitionError(
                f"liquidity_tier inválido ({text!r}): use A, B ou C"
            )
        return text
    if kind == "date":
        if isinstance(value, date):
            return value
        if not isinstance(value, str):
            raise FilterDefinitionError(f"campo de data {field!r} exige AAAA-MM-DD")
        try:
            return date.fromisoformat(value.strip())
        except ValueError as exc:
            raise FilterDefinitionError(
                f"data inválida em {field!r} ({value!r}): use ISO AAAA-MM-DD "
                "(a sessão do lake)"
            ) from exc
    if kind == "int":
        if isinstance(value, bool):
            raise FilterDefinitionError(f"campo inteiro {field!r} não aceita booleano")
        if isinstance(value, int):
            return value
        if isinstance(value, float) and math.isfinite(value) and float(value).is_integer():
            return int(value)
        raise FilterDefinitionError(f"campo inteiro {field!r} exige inteiro")
    if not _is_number(value):
        raise FilterDefinitionError(f"campo numérico {field!r} exige número")
    number = float(value)
    if not math.isfinite(number):
        raise FilterDefinitionError(f"campo numérico {field!r} exige número finito")
    return number


def parse_definition(definition: object) -> tuple[Condition, ...]:
    """Valida a definição inteira e devolve condições tipadas (§4.4).

    Nada aqui toca o banco nem o lake. Toda mensagem de erro é estável e o
    `hint` traz a lista de campos válidos por grupo.
    """
    if isinstance(definition, str | bytes) or not isinstance(definition, Sequence):
        raise FilterDefinitionError("definition precisa ser uma lista de condições")
    items = list(definition)
    if not items:
        raise FilterDefinitionError(
            "definition vazia não é filtro: informe ao menos uma condição"
        )
    if len(items) > MAX_CONDITIONS:
        raise FilterDefinitionError(
            f"definition tem {len(items)} condições; o teto é {MAX_CONDITIONS}"
        )
    conditions: list[Condition] = []
    for index, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise FilterDefinitionError(f"condição {index} precisa ser um objeto")
        missing = [key for key in ("field", "op", "value") if key not in item]
        if missing:
            raise FilterDefinitionError(
                f"condição {index} sem {', '.join(missing)}: cada condição tem "
                "field, op e value"
            )
        field = item["field"]
        if not isinstance(field, str) or field not in FIELD_SPECS:
            raise FilterDefinitionError(
                f"campo desconhecido na condição {index}: {field!r}"
            )
        op = item["op"]
        if not isinstance(op, str) or op not in FILTER_OPS:
            raise FilterDefinitionError(
                f"operador desconhecido na condição {index}: {op!r}; "
                f"use um de {list(FILTER_OPS)}"
            )
        kind = FIELD_SPECS[field][1]
        group = FIELD_SPECS[field][0]
        raw = item["value"]
        if op in ORDER_OPS and kind == "text":
            raise FilterDefinitionError(
                f"o campo de texto {field!r} não aceita o operador {op!r}: "
                "texto aceita apenas '=' e 'in'"
            )
        if op == "between":
            if (
                isinstance(raw, str | bytes)
                or not isinstance(raw, Sequence)
                or len(raw) != 2
            ):
                raise FilterDefinitionError(
                    f"between em {field!r} exige [min, max]"
                )
            low = _typed(field, raw[0])
            high = _typed(field, raw[1])
            if low > high:  # type: ignore[operator]
                raise FilterDefinitionError(
                    f"between em {field!r} exige min <= max ({low!r} > {high!r})"
                )
            value: object = (low, high)
        elif op == "in":
            if (
                isinstance(raw, str | bytes)
                or not isinstance(raw, Sequence)
                or not raw
            ):
                raise FilterDefinitionError(
                    f"in em {field!r} exige uma lista de 1 a {MAX_IN_ITEMS} itens"
                )
            if len(raw) > MAX_IN_ITEMS:
                raise FilterDefinitionError(
                    f"in em {field!r} tem {len(raw)} itens; o teto é {MAX_IN_ITEMS}"
                )
            value = tuple(_typed(field, entry) for entry in raw)
        else:
            value = _typed(field, raw)
        conditions.append(
            Condition(field=field, op=op, value=value, group=group, kind=kind)
        )
    return tuple(conditions)


def definition_level(conditions: Sequence[Condition]) -> str:
    """`series` se qualquer campo é da ficha; `underlying` caso contrário (§4)."""
    if any(condition.group == "entry_sheet" for condition in conditions):
        return LEVEL_SERIES
    return LEVEL_UNDERLYING


def needed_groups(conditions: Sequence[Condition]) -> frozenset[str]:
    """Grupos de leitura exigidos pela definição (leitura sob demanda)."""
    return frozenset(condition.group for condition in conditions)


def evaluate(condition: Condition, context: Mapping[str, object]) -> bool:
    """Avalia **uma** condição; valor ausente/nulo é sempre falso (§4.2)."""
    value = context.get(condition.field)
    if value is None:
        return False
    op = condition.op
    if op == "=":
        if condition.kind == "num":
            return float(value) == float(condition.value)
        return value == condition.value
    if op == "in":
        if condition.kind == "num":
            return float(value) in {float(item) for item in condition.value}  # type: ignore[union-attr]
        return value in condition.value  # type: ignore[operator]
    if op == "between":
        low, high = condition.value  # type: ignore[misc]
        if condition.kind == "num":
            number = float(value)
            return float(low) <= number <= float(high)
        return low <= value <= high  # type: ignore[operator]
    if condition.kind == "num":
        number = float(value)
        limit = float(condition.value)
        if op == "<":
            return number < limit
        if op == "<=":
            return number <= limit
        if op == ">":
            return number > limit
        return number >= limit
    if op == "<":
        return value < condition.value  # type: ignore[operator]
    if op == "<=":
        return value <= condition.value  # type: ignore[operator]
    if op == ">":
        return value > condition.value  # type: ignore[operator]
    return value >= condition.value  # type: ignore[operator]


def matches(conditions: Sequence[Condition], context: Mapping[str, object]) -> bool:
    """Todas as condições (E), nunca OU."""
    return all(evaluate(condition, context) for condition in conditions)


# --------------------------------------------------------------------------- #
# Contexto: valores já **publicados** (nunca recálculo de fórmula)
# --------------------------------------------------------------------------- #


def _public_number(value: object) -> float | None:
    from b3o.api.serialize import rounded_public

    return rounded_public(value)


def _public_difference(left: object, right: object) -> float | None:
    from b3o.api.serialize import public_difference

    return public_difference(left, right)


def _as_date(value: object) -> date | None:
    if value is None or isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _int_or_none(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


_STOCK_NUMERIC: tuple[str, ...] = (
    "ret_5d_pct",
    "ret_20d_pct",
    "ret_60d_pct",
    "ret_252d_pct",
    "rsi14",
    "atr14_pct",
    "adx14",
    "beta_252",
    "dist_high_252_pct",
    "dist_low_252_pct",
    "vol_rel_20",
    "rv_cc_30",
    "div_yield_ttm_pct",
    "max_drawdown_252_pct",
)


def paper_context(
    screen_row: object,
    stock_row: Mapping[str, object] | None = None,
    vol_clean: Mapping[str, object] | None = None,
    skew: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Contexto de papel (nível `underlying`) com os valores **publicados**.

    `screen_row` é a linha do `screen` (`ScreenRow`) — os atributos têm o nome
    dos campos; `stock_row` é a linha de `metrics_stock`; `vol_clean`/`skew` são
    os blocos do `screen?include=`. Chave ausente e valor `None` são a mesma
    ausência para o avaliador.

    `vrp_rv20_pts` é `public_difference(iv_atm_30d, rv20)` — a diferença das
    componentes publicadas, não `round(a − b, 6)` (armadilha F18.13).
    """
    context: dict[str, object] = {}
    for field, (group, kind) in FIELD_SPECS.items():
        if group == "screen":
            raw = getattr(screen_row, field, None)
        elif group == "stock":
            raw = None if stock_row is None else stock_row.get(field)
        elif group == "vol_clean":
            if field == "vrp_rv20_pts":
                context[field] = _public_difference(
                    getattr(screen_row, "iv_atm_30d", None),
                    getattr(screen_row, "rv20", None),
                )
                continue
            raw = None if vol_clean is None else vol_clean.get(field)
        elif group == "skew_pct":
            raw = None if skew is None else skew.get(field)
        else:
            continue  # grupo `entry_sheet` é nível série
        if kind == "int":
            context[field] = _int_or_none(raw)
        elif kind == "date":
            context[field] = _as_date(raw)
        else:
            context[field] = _public_number(raw)
    return context


_SERIES_SOURCE: dict[str, str] = {
    "entry_price_brl": "entry_price_brl",
    "breakeven_brl": "breakeven_brl",
    "breakeven_move_pct": "breakeven_move_pct",
    "breakeven_move_sigma": "breakeven_move_sigma",
    "theta_pct_premium": "theta_pct_premium",
    "elasticity": "elasticity",
    "roundtrip_cost_pct": "roundtrip_cost_pct",
    "p_itm_rn": "p_itm_rn",
    "delta": "delta",
    # O contrato §4 chama de `iv`; a linha guarda `iv_pct`.
    "iv": "iv_pct",
}
"""Campo do contrato → atributo de `EntrySheetRow` (`iv` não entra na lista
branca como `iv_pct`: a definição usa o nome do contrato)."""


def series_context(
    paper: Mapping[str, object], sheet_row: object
) -> dict[str, object]:
    """Contexto de série: o do papel + os campos da ficha (§4, nível `series`)."""
    context = dict(paper)
    for field, attr in _SERIES_SOURCE.items():
        context[field] = _public_number(getattr(sheet_row, attr, None))
    context["du"] = _int_or_none(getattr(sheet_row, "du", None))
    tier = getattr(sheet_row, "liquidity_tier", None)
    context["liquidity_tier"] = None if tier is None else str(tier)
    ticker = getattr(sheet_row, "ticker", None)
    context["ticker"] = None if ticker is None else str(ticker)
    context["maturity"] = _as_date(getattr(sheet_row, "maturity", None))
    return context


__all__ = [
    "Condition",
    "FIELD_SPECS",
    "FILTER_FIELDS",
    "FILTER_OPS",
    "FilterDefinitionError",
    "INT_FIELDS",
    "LEVEL_SERIES",
    "LEVEL_UNDERLYING",
    "MAX_CONDITIONS",
    "MAX_IN_ITEMS",
    "TEXT_FIELDS",
    "definition_level",
    "evaluate",
    "field_list_hint",
    "matches",
    "needed_groups",
    "paper_context",
    "parse_definition",
    "series_context",
]
