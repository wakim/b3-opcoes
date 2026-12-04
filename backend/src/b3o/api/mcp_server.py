"""Servidor MCP do b3o (F3): Streamable HTTP em `/mcp`, sobre a mesma `QueryService`.

As tools **transportam** o que a `QueryService` devolve — nenhum número nasce
aqui. Cada descrição diz "use quando / não use para", e nenhuma usa vocabulário
preditivo (ADR-023/024: o painel é descritivo, sem classe de sinal, nota ou
previsão).

Erro de dado vira `{"error": {code, message, hint}}` como conteúdo da tool
(nunca traceback).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from mcp.server import MCPServer

from b3o.api import payloads
from b3o.api.serialize import (
    DEFAULT_MAX_ROWS,
    error_payload,
    parse_delta_range,
    parse_liquidity,
)
from b3o.api.state import get_service
from b3o.ingest.errors import SourceFailure

log = logging.getLogger(__name__)

mcp = MCPServer(
    name="b3o",
    title="Opções B3 — painel descritivo (EOD)",
    version="0.1.0",
    instructions=(
        "Leitura descritiva do mercado de opções da B3 em dado EOD (fechamento), "
        "calculado em Python. Nenhuma tool devolve preço vivo, classe de sinal, "
        "nota ou previsão de mercado: o sinal de VRP foi testado e não passou (ADR-023). "
        "Responda citando os campos devolvidos, com a sessão e a unidade."
    ),
)

TOOL_HEALTH = (
    "Saúde do lake EOD: última sessão, idade, contagens, fontes e versão do cálculo. "
    "Use quando precisar saber qual é a sessão de referência ou se alguma fonte falta. "
    "Não use para preço: não existe dado intraday."
)
TOOL_SCREEN = (
    "Painel descritivo de uma sessão: uma linha por papel do universo líquido, com IV ATM "
    "30d, RV, VRP/z, skew, liquidez, próximo resultado e flags; papel sem dado tem motivo "
    "explícito. `include_stock=true` acrescenta a cada linha da página o bloco `stock` "
    "(retorno de 20 sessões, RSI14 e distância do topo de 252 sessões, com stock_version e "
    "flags) lido de metrics_stock. Use quando quiser ler o que o dado diz no dia para o "
    "universo inteiro. Recortes (F17/F18): `has_options=true` só papéis com opção, "
    "`min_liquid_series=N` só papéis com ao menos N séries líquidas, `sort=ticker` (padrão), "
    "`sort=n_liquid_series` ou uma métrica (`iv_atm_30d`, `iv_pct_252`, `vrp_rv20_pts`, "
    "`rr25_pct_252`, `days_to_liquidate`) com `order=asc|desc`: `null` no fim e empate por "
    "papel; `fields=a,b` só essas colunas e "
    "`include=fronts,vol_clean,skew_pct,changes,relative`: IV "
    "do vencimento semanal e do mensal mais próximos com os pulados, vol realizada contra "
    "rv20 com a sessão em que o dia de choque sai de cada janela, percentis de risk "
    "reversal, borboleta e inclinação do termo, a diferença desde a sessão anterior (IV "
    "ATM, risk reversal, séries líquidas, posição em aberto) e a IV relativa — ao BOVA11 e "
    "à mediana do setor classificado pela B3, com a data do snapshot da classificação. "
    "Filtros e ordem valem antes da "
    "paginação (`meta.total` é o total filtrado). Com ordem pedida, `meta.sort_note` diz que "
    "a ordem é de apresentação, sem classe de sinal e sem nota de mérito. Não use para prever "
    "retorno: não há classe de sinal nem nota; a ordem e o recorte de linhas não indicam "
    "preferência. Antes de comentar exposição de um papel, consulte `positions`."
)
TOOL_UNDERLYING = (
    "Leitura de um papel: resumo da sessão, estrutura a termo por vencimento, smile de um "
    "vencimento, histórico recente (IV ATM 30d, RV, VRP/z, skew, forward por vencimento, "
    "liquidez, próximo resultado) e, na seção `stock`, os indicadores do papel gravados em "
    "metrics_stock (retornos, RSI14, ATR, ADX, beta, distâncias de 252 sessões, volume "
    "relativo e RV fechamento-a-fechamento). Use quando precisar dos números de um papel "
    "específico. "
    "Não use para a cadeia completa (use chain), para uma série (use series) nem para o "
    "calendário e ajustes de strike (use events)."
)
TOOL_CHAIN = (
    "Cadeia de opções de um papel numa sessão: uma linha por série, com lado, estilo, "
    "strike, vencimento, preço, IV, gregas, spread e a marca de liquidez da regra §6.9. "
    "Use quando precisar ver strikes e vencimentos disponíveis. `offset` pagina depois "
    "dos filtros; `include_without_delta` conserva séries sem delta; `sort=liquidity` "
    "ordena por vencimento, pernas líquidas no strike, strike e lado, só para apresentação. "
    "Cada série traz o fluxo da sessão: `volume_brl` (R$), `trades` e `trades_5d` "
    "(negócios na sessão e em 5 sessões), `oi_qty` (posição em aberto em ações, `null` com "
    "`oi_unavailable` se o OI da sessão não foi publicado) com `oi_change_1d_qty` e "
    "`oi_change_5d_qty`, e `ex_div_before_expiry`/`ex_div_amount_brl` (provento em dinheiro "
    "já declarado antes do vencimento); as flags desses campos vêm em `flow_flags`. "
    "Cada série traz `p_itm_rn`, calculado com o forward e a IV gravados: medida neutra ao risco, "
    "não é previsão; sem insumo o campo é `null` e o motivo está em `p_itm_rn_flags`. "
    "Não use para histórico (use series) nem para o resumo do papel (use underlying)."
)
TOOL_SERIES = (
    "Identidade, última linha e histórico de uma série (ticker + vencimento): preço, IV, "
    "delta e gregas da sessão. Use quando precisar acompanhar uma série específica; "
    "``date`` opcional corta a leitura numa sessão histórica do lake. Traz também o fluxo "
    "da sessão (`volume_brl`, `trades`, `trades_5d`, `oi_qty`, variações de OI e "
    "`ex_div_before_expiry`). Não use para a cadeia inteira (use chain)."
)
TOOL_EVENTS = (
    "Vencimentos listados, eventos de ajuste de strike (provento, escala ou indeterminado) "
    "e calendário de resultados da CVM do papel, com actual (confirmado) ou estimated "
    "(previsto). Use quando precisar do que aconteceu ou está datado para o papel. "
    "Não use para preço ou volatilidade (use underlying)."
)
TOOL_STRUCTURE = (
    "Avalia a estrutura que você especificou: payoff no vencimento, breakevens, prêmio "
    "líquido, perda e ganho máximo, capital comprometido, gregas agregadas e cenários "
    "(spot × IV × dias). Use quando já tiver as pernas (opções e ação, quantidade em ações) "
    "e quiser os números daquela estrutura na sessão. `p_breakeven_rn` traz a probabilidade "
    "neutra ao risco de `S_T` além de cada breakeven com a IV ATM do vencimento: medida neutra "
    "ao risco, não é previsão; sem IV ATM o campo é `null` com `p_breakeven_rn_flags`. "
    "Não use para escolher, comparar ou ordenar estruturas: a tool só avalia a que você deu, "
    "sem sugestão. "
    "O bloco `executability` mostra, por perna, o marcador de liquidez (§6.9), o motivo "
    "quando fora da regra e o financeiro pedido contra o volume da sessão (proxy de volume, "
    "não impacto estimado); `liquid_only=true` recusa perna de opção ilíquida com "
    "`no_executable_legs`. Para ver strikes e vencimentos antes de montar as pernas, use "
    "`chain`. Antes de comentar exposição já existente, consulte `positions`."
)
TOOL_CONTEXT = (
    "Contexto descritivo de um papel numa sessão EOD: preço ajustado por proventos, "
    "indicadores gráficos, distribuição dos retornos, beta e correlação com o Ibovespa, "
    "vol implícita passada contra a realizada depois, movimento em volta do resultado, "
    "proventos, eventos datados à frente, atividade em opções, aluguel e posição no "
    "próprio histórico. Use quando precisar situar um papel antes de comentar uma opção "
    "ou estrutura. Não use para prever preço nem para escolher operação: nenhum campo é "
    "alvo ou probabilidade. `sections=event_moves` (só por nome) traz o movimento que a "
    "estrutura a termo atribui até Copom/Fomc/IPCA/resultado (`implied_move_pct`, `null` "
    "com `no_excess_variance`, `no_base_interval` ou `no_event_bracket` quando a estrutura "
    "não separa o evento) e os movimentos realizados nas ocorrências anteriores. "
    "`sections=changes` traz a diferença desde a sessão anterior (fechamento, IV ATM, "
    "risk reversal, rv20, volume relativo, novos proventos e ajustes de strike). "
    "`sections=relative` traz a IV do papel contra a do BOVA11 e contra a mediana do setor "
    "classificado pela B3 (`iv_rel_bova_pts`, `iv_rel_sector_pts`, `sector_snapshot_on`); "
    "papel sem setor na fonte publica `null` com o motivo. Para a cadeia use `chain`; para "
    "IV, skew e termo use "
    "`underlying`."
)
TOOL_ENTRY_SHEET = (
    "Ficha de entrada do funil: uma linha por série da sessão, com preço executável "
    "(ask de quem compra, bid de quem vende, close + `entry_from_close` sem book), "
    "breakeven em R$, em % e em sigmas do mesmo vencimento, theta por dia útil sobre "
    "o prêmio, elasticidade, custo de ida e volta, probabilidade neutra ao risco e "
    "dias úteis. Traz também eventos até o vencimento (resultado, Copom, Fomc, IPCA, "
    "data ex), OI, negócios em 5 sessões e sem truncamento, e a faixa de liquidez "
    "calculada na leitura. Filtros por papel, lado C/P, prazo, |delta|, limites de "
    "breakeven em sigmas e de theta, e faixa máxima (`tier=A|B|C`, padrão B). "
    "`sort` neutro por papel/vencimento ou por uma métrica com `order=asc|desc` — "
    "ordem de apresentação, sem julgamento de mérito. `offset` pagina depois dos "
    "filtros, com no máximo 60 KB por resposta. Use quando quiser inspecionar a "
    "grade da sessão com os números de entrada. Não use para prever retorno nem "
    "para escolher série: o produto não tem classe, nota ou alvo."
)

TOOL_POSITIONS = (
    "Posições abertas do diário, com marcação EOD, P&L, capital, gregas líquidas, "
    "breakevens, dias para vencimento e flags. Use quando precisar saber o que o dono "
    "já tem antes de comentar um papel ou estrutura. Não use para preço vivo nem para "
    "sugerir abertura/fechamento: a tool é read-only e o produto é descritivo."
)


TOOL_BRIEF = (
    "Resumo descritivo do dia numa chamada só, em ordem fixa: saúde dos dados da sessão, "
    "posições abertas, o que os filtros salvos selecionaram, os papéis com série líquida (IV "
    "ATM, vol realizada, risk reversal, "
    "vencimentos mais próximos, o que mudou desde a sessão anterior, movimento que a estrutura "
    "a termo atribui aos eventos próximos), agenda do universo nos próximos pregões "
    "(vencimentos, Copom/Fomc/IPCA, resultados, datas ex declaradas) e avisos de texto fixo. "
    "Use quando for abrir a conversa sobre o mercado do dia, antes de aprofundar com `screen`, "
    "`underlying` ou `context`. Não use para escolher papel ou operação: a ordem dos papéis é "
    "fixa (número de séries líquidas) e não classifica papéis por mérito, e nenhum campo é alvo, probabilidade ou "
    "previsão. `horizon_sessions` (1 a 30, padrão 10) delimita a agenda e os eventos dos papéis."
)

TOOL_FILTERS = (
    "Filtros salvos do dono e o que cada um seleciona na sessão EOD. Sem `filter_id`, lista "
    "as versões gravadas (por padrão só a última de cada nome, `active=true`; `history=true` "
    "traz todas). Com `filter_id`, avalia a definição contra a sessão: nível `underlying` "
    "devolve linhas do `screen`, nível `series` devolve linhas da ficha de entrada, sempre "
    "com `filter_values` (o valor de cada campo da definição) e `counts` com o denominador "
    "(`papers_evaluated`, `papers_matched` e, no nível série, "
    "`series_evaluated`/`series_matched`). "
    "`direction=bought` usa o ask e `direction=sold` o bid no preço de entrada (ADR-106). "
    "Só linhas com métrica na sessão participam; valor nulo nunca casa. "
    "Use quando o dono quiser ver o que a regra dele seleciona no dia. Não use para escolher "
    "operação nem prever retorno: o b3o só aplica a regra do dono, sem nota, classe ou alvo."
)

TOOL_FILTER_SAVE = (
    "Guarda uma regra do dono como filtro salvo, pela mesma camada de consulta do "
    "POST /api/filters. A definição é uma lista de condições {field, op, value} ligadas por E, "
    "com `op` em <, <=, >, >=, =, between, in e `field` só da lista branca do contrato "
    "(screen, stock, vol_clean, skew_pct e entry_sheet). Editar um filtro grava uma versão "
    "nova; nenhuma versão anterior é apagada. "
    "Use quando o dono pedir para guardar uma regra dele. Não use para escolher série nem para "
    "prever retorno: a tool só persiste a definição, não avalia nem sugere nada."
)

TOOL_FILTER_HISTORY = (
    "Histórico condicional já gravado por `b3o filter-history`: distribuição do P&L líquido de "
    "custo das estruturas pré-registradas, lado a lado com a base incondicional, por amostra "
    "(2024-2025 e 2026), com o sha do pré-registro, o commit e a sessão do arquivo. Use quando "
    "o dono quiser reler a medição já gravada de um filtro salvo. Não use para prever retorno, "
    "para escolher filtro ou estrutura nem para comparar filtros por mérito: a tool só lê o "
    "arquivo, não roda nada e não classifica nada. Distribuição passada, não previsão."
)


def _safe(builder: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Executa o construtor de payload; falha de dado vira erro estruturado."""
    try:
        return builder()
    except SourceFailure as exc:
        return error_payload(exc)
    except Exception as exc:  # rede de segurança: nada de traceback na tool
        log.exception("mcp: falha inesperada na tool")
        return error_payload(exc)


@mcp.tool(description=TOOL_HEALTH)
def health() -> dict[str, Any]:
    """Saúde do lake EOD (última sessão, idade, fontes, versão do cálculo)."""
    return _safe(lambda: payloads.health_payload(get_service()))


@mcp.tool(description=TOOL_SCREEN)
def screen(
    date: str | None = None,
    max_rows: int = DEFAULT_MAX_ROWS,
    offset: int = 0,
    include_stock: bool = False,
    has_options: bool | None = None,
    min_liquid_series: int = 0,
    sort: str = "ticker",
    order: str | None = None,
    fields: str | None = None,
    include: str | None = None,
) -> dict[str, Any]:
    """Painel descritivo do universo líquido na sessão (`date` ISO, default última).

    `offset` pagina o universo inteiro; `meta.next_offset` é `null` na última
    página (mesmo contrato de `GET /api/screen`). `include_stock=true` põe o
    bloco `stock` em cada linha da página. `has_options` e `min_liquid_series`
    filtram antes da paginação. `sort` aceita `ticker`, `n_liquid_series` e as
    métricas `iv_atm_30d`, `iv_pct_252`, `vrp_rv20_pts`, `rr25_pct_252` e
    `days_to_liquidate`, com `order=asc|desc`: `null` no fim, empate por
    `underlying`; a ordem é de apresentação (`meta.sort_note`), sem nota.
    `fields` recorta colunas; `include` aceita `fronts`, `vol_clean`,
    `skew_pct`, `changes` e `relative`.
    """
    return _safe(
        lambda: payloads.screen_payload(
            get_service(),
            date=date,
            max_rows=max_rows,
            offset=offset,
            include_stock=include_stock,
            has_options=has_options,
            min_liquid_series=min_liquid_series,
            sort=sort,
            order=order,
            fields=fields,
            include=include,
        )
    )


@mcp.tool(description=TOOL_UNDERLYING)
def underlying(
    ticker: str,
    date: str | None = None,
    sections: str | None = None,
    expiry: str | None = None,
    days: int = 60,
) -> dict[str, Any]:
    """Leitura de um papel (resumo, termo, smile e histórico)."""
    return _safe(
        lambda: payloads.underlying_payload(
            get_service(),
            ticker,
            date=date,
            sections=sections,
            expiry=expiry,
            days=days,
        )
    )


@mcp.tool(description=TOOL_CHAIN)
def chain(
    ticker: str,
    date: str | None = None,
    expiry: str | None = None,
    delta_min: float | None = None,
    delta_max: float | None = None,
    liquidity: str = "strict",
    max_rows: int = DEFAULT_MAX_ROWS,
    offset: int = 0,
    include_without_delta: bool = False,
    sort: str = "strike",
) -> dict[str, Any]:
    """Cadeia paginada do papel; `meta.next_offset` é `null` na última página."""
    return _safe(
        lambda: payloads.chain_payload(
            get_service(),
            ticker,
            date=date,
            expiry=expiry,
            delta_range=parse_delta_range(delta_min, delta_max),
            liquidity=parse_liquidity(liquidity),
            max_rows=max_rows,
            offset=offset,
            include_without_delta=include_without_delta,
            sort=sort,
        )
    )


@mcp.tool(description=TOOL_SERIES)
def series(
    ticker: str,
    maturity: str,
    days: int = 60,
    date: str | None = None,
) -> dict[str, Any]:
    """Identidade, última linha e histórico, com ``date`` histórico opcional."""
    return _safe(
        lambda: payloads.series_payload(
            get_service(), ticker, maturity, days=days, date=date
        )
    )


@mcp.tool(description=TOOL_EVENTS)
def events(ticker: str) -> dict[str, Any]:
    """Vencimentos, ajustes de strike e calendário de resultados do papel."""
    return _safe(lambda: payloads.events_payload(get_service(), ticker))


@mcp.tool(description=TOOL_ENTRY_SHEET)
def entry_sheet(
    date: str | None = None,
    tickers: list[str] | None = None,
    side: str | None = None,
    direction: str = "bought",
    du_min: int | None = None,
    du_max: int | None = None,
    delta_min: float | None = None,
    delta_max: float | None = None,
    max_breakeven_sigma: float | None = None,
    max_theta_pct: float | None = None,
    tier: str = "B",
    sort: str = "ticker",
    order: str | None = None,
    max_rows: int = DEFAULT_MAX_ROWS,
    offset: int = 0,
) -> dict[str, Any]:
    """Ficha de entrada da sessão; `meta.next_offset` pagina os filtros aplicados."""
    return _safe(
        lambda: payloads.entry_sheet_payload(
            get_service(),
            date=date,
            tickers=tickers,
            side=side,
            direction=direction,
            du_min=du_min,
            du_max=du_max,
            delta_min=delta_min,
            delta_max=delta_max,
            max_breakeven_sigma=max_breakeven_sigma,
            max_theta_pct=max_theta_pct,
            tier=tier,
            sort=sort,
            order=order,
            max_rows=max_rows,
            offset=offset,
        )
    )


@mcp.tool(description=TOOL_POSITIONS)
def positions(
    date: str | None = None,
    max_rows: int = DEFAULT_MAX_ROWS,
    offset: int = 0,
) -> dict[str, Any]:
    """Posições abertas + agregados na sessão, com `offset`/`meta.next_offset`."""
    return _safe(
        lambda: payloads.positions_payload(
            get_service(),
            date=date,
            max_rows=max_rows,
            offset=offset,
        )
    )


@mcp.tool(description=TOOL_STRUCTURE)
def structure_eval(
    legs: list[dict[str, Any]],
    underlying: str | None = None,
    date: str | None = None,
    capital: float | None = None,
    scenarios: bool = True,
    liquid_only: bool = False,
) -> dict[str, Any]:
    """Avalia a estrutura dada (payoff, breakevens, capital, gregas e cenários)."""
    body = {
        "legs": legs,
        "underlying": underlying,
        "date": date,
        "capital": capital,
        "scenarios": scenarios,
        "liquid_only": liquid_only,
    }
    return _safe(lambda: payloads.structure_payload(get_service(), body))


@mcp.tool(description=TOOL_CONTEXT)
def context(
    ticker: str,
    date: str | None = None,
    sections: str | None = None,
    horizon_days: int = 45,
) -> dict[str, Any]:
    """Contexto descritivo do papel (preço, técnicos, distribuição, vol, proventos)."""
    return _safe(
        lambda: payloads.context_payload(
            get_service(),
            ticker,
            date=date,
            sections=sections,
            horizon_days=horizon_days,
        )
    )


@mcp.tool(description=TOOL_BRIEF)
def brief(date: str | None = None, horizon_sessions: int = 10) -> dict[str, Any]:
    """Resumo do dia: saúde, carteira, filtros, papéis líquidos, agenda e avisos."""
    return _safe(
        lambda: payloads.brief_payload(
            get_service(), date=date, horizon_sessions=horizon_sessions
        )
    )


@mcp.tool(description=TOOL_FILTERS)
def filters(
    filter_id: str | None = None,
    date: str | None = None,
    direction: str = "bought",
    max_rows: int = DEFAULT_MAX_ROWS,
    offset: int = 0,
) -> dict[str, Any]:
    """Filtros salvos (sem `filter_id`) ou os acertos de um filtro (com `filter_id`)."""
    if filter_id is None:
        return _safe(lambda: payloads.filters_payload(get_service()))
    return _safe(
        lambda: payloads.filter_matches_payload(
            get_service(),
            filter_id,
            date=date,
            direction=direction,
            max_rows=max_rows,
            offset=offset,
        )
    )


@mcp.tool(description=TOOL_FILTER_SAVE)
def filter_save(name: str, definition: list[dict[str, Any]]) -> dict[str, Any]:
    """Guarda uma regra do dono como filtro salvo (append-only, sem avaliar)."""
    return _safe(
        lambda: payloads.filter_save_payload(
            get_service(), {"name": name, "definition": definition}, via_mcp=True
        )
    )


@mcp.tool(description=TOOL_FILTER_HISTORY)
def filter_history(
    filter_id: str, prereg_sha256: str | None = None
) -> dict[str, Any]:
    """Histórico condicional gravado do filtro (distribuição, base ao lado)."""
    return _safe(
        lambda: payloads.filter_history_payload(
            get_service(), filter_id, prereg_sha256
        )
    )


__all__ = [
    "TOOL_BRIEF",
    "TOOL_CHAIN",
    "TOOL_CONTEXT",
    "TOOL_ENTRY_SHEET",
    "TOOL_EVENTS",
    "TOOL_FILTER_HISTORY",
    "TOOL_FILTER_SAVE",
    "TOOL_FILTERS",
    "TOOL_HEALTH",
    "TOOL_POSITIONS",
    "TOOL_SCREEN",
    "TOOL_SERIES",
    "TOOL_STRUCTURE",
    "TOOL_UNDERLYING",
    "mcp",
]
