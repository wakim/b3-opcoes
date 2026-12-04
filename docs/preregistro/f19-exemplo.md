# Pré-registro — histórico condicional do filtro `f19-exemplo`

**Filtro:** id `09d3367f-888c-4e39-ba9a-2ca771ce2e06`, versão `1`, nome `f19-b-exemplo`.
**Definição canônica (sha256):** `b3302d37dc6f28c6d8f6005ff7ef1aa8cb4779030b56a1c066bde9744e173bb2`.
**Nível:** `underlying`.

Este arquivo foi commitado **antes** de qualquer execução de `b3o filter-history` e antes
de escrever o código do comando. Ele não contém resultado. Mudar qualquer parâmetro depois
de ver o resultado exige pré-registro novo e amostra nova (P-L). O bloco `json` marcado
com o comentário de máquina é o contrato de máquina lido pelo comando; se o texto
humano divergir dele, o comando usa o bloco de máquina e a divergência é erro do
pré-registro.

## 1. O que será medido

Para cada estrutura fixa e cada amostra, a **distribuição do P&L líquido de custo** das
trilhas abertas quando o filtro casa: `n`, mediana, p25, p75, mínimo, máximo e a contagem
de `void` por motivo. O P&L é em R$ por 100 ações e em % do financeiro bruto de entrada.
**Não** há taxa de acerto, taxa de positivos, média, Sharpe, nota, alvo, classe de sinal
ou ranking de filtros/estruturas. A base incondicional é publicada lado a lado com a
distribuição condicional.

## 2. Definição do filtro (cópia canônica)

`ret_20d_pct < -15` **E** `rsi14 < 35` **E** `n_liquid_series >= 3`.

A definição canônica é a lista JSON abaixo, com as condições ordenadas por `(field, op, value)`; o
sha256 é o do `json.dumps` dessa lista ordenada (`sort_keys=True`, `separators=(",", ":")`,
`ensure_ascii=False`) codificado em UTF-8:

```json
[{"field":"n_liquid_series","op":">=","value":3},{"field":"ret_20d_pct","op":"<","value":-15},{"field":"rsi14","op":"<","value":35}]
```

## 3. Estruturas fixas (as mesmas em toda sessão de todo papel)

1. `call_atm_30du`: 1 call **comprada**, 100 ações (1 contrato é rótulo), no vencimento
   mais próximo de 30/252 entre os vencimentos com série desse lado, IV e delta não nulos
   e `maturity > exit_session`; empate → vencimento mais cedo. Strike: `|delta|` mais
   próximo de 0,5; empate por `|K − forward|` (forward de `metrics_term` do vencimento;
   sem forward, spot), depois K, depois ticker.
2. `put_atm_30du`: idem, lado put.
3. `stock`: 100 ações compradas do próprio papel.

Cada estrutura é independente: um void numa não bloqueia as outras. A escolha do
vencimento usa apenas o calendário e a grade da sessão de entrada (conhecidos em d);
nunca usa preço posterior a d.

## 4. Entrada, saída e deduplicação

- **Entrada:** fechamento da sessão `d` em que o filtro casa. Opção: `metrics_series.mid/100`
  (R$ por ação; ADR-017). Ação: fechamento do mercado `010` (caindo para `020`), `/100`.
  Não se usa `ask`/`bid` da ficha; o custo entra pelo `derive/cost.py`.
- **Saída:** a 10ª sessão do calendário do lake **depois** de `d` (`e = lake[idx(d)+10]`),
  no fechamento. O vencimento escolhido é estritamente posterior a `e`.
- **Dedup:** depois de um hit do papel em `d`, ignora hits do mesmo papel em `d+1..d+10`;
  volta a permitir em `d+11`. Dentro da sessão, no máximo 1 entrada por papel. O dedup
  acontece **antes** dos voids de estrutura/evento; um void não libera o cooldown.
- **Sem 10 sessões futuras** = void `exit_beyond_lake` (não se marca no último preço).

## 5. Amostras (datas fixas)

- `2024-2025`: `2024-01-02` a `2025-12-30`, papel de **desenvolvimento**.
- `2026`: `2026-01-02` a `2026-11-19`, papel **fora da amostra**.
- O lake tem de cobrir as 10 sessões de saída da última entrada de cada amostra
  (`2026-12-03` para 2026); se não cobrir, o comando falha `lake_too_short`.

Aviso honesto: o filtro foi escrito pelo dono em 03/12/2026, quando ele já tinha visto
dados de 2026. “2026 fora da amostra” é o corte pré-registrado, **não** uma garantia de
que o dono nunca viu 2026; a leitura de 2026 é descritiva e não vira confirmação.

## 6. Custo

`config.yaml → costs:`, com `source` e `as_of` declarados. Em cada ponta (entrada e saída)
cobra-se **uma travessia** (`one_way_total_brl` do `derive/cost.py`): emolumentos,
liquidação, registro, corretagem declarada, metade do spread de fechamento e o proxy de
slippage. A saída ao mesmo preço não é premissa: usa-se o book/volume da sessão de saída.
Componente desconhecido (`None`) → void `cost_missing`; nunca custo zero silencioso. A
tabela de custo é a de hoje (`as_of` registrado), aplicada às duas amostras; isso é
premissa declarada, não tarifa histórica.

## 7. Evento corporativo na janela

Se `strike_events` (B2) ou `corporate_actions` declarado do papel tiver data em `(d, e]`,
a trilha é void `event_in_window` — qualquer tipo (`dividend`, `scale`, `indeterminate`).
É conservador e vale igualmente para a condicional e para a base. A data do B2 é a sessão
da mudança contígua (AGENTS), não a data ex; a união com a data ex declarada é
deliberadamente conservadora. Dividendos são excluídos também para a ação (o motor não
modela o recebimento do provento); ver a limitação no §11.

## 8. Base incondicional

- `base_incondicional`: **todas** as `(papel, sessão)` elegíveis da amostra, com as mesmas
  estruturas, entrada, saída, custo e regra de evento, **sem** o filtro. Inclui as sessões
  em que o filtro casou (o incondicional é o denominador, não o complemento).
- `base_mesmos_papeis`: idem, restrito aos papéis que tiveram ≥1 hit na amostra de
  **desenvolvimento** (a mesma lista é aplicada a 2026). Papel que só teve hit em 2026
  aparece em `base_incondicional` e não em `base_mesmos_papeis`; a contagem é publicada.
- A elegibilidade não olha hit: é papel com linha em `metrics_underlying` e
  `metrics_stock` na sessão, todos os campos do filtro não nulos e estrutura disponível.
- Trilhas da base podem se sobrepor (entrada em toda sessão); `n` não é número de
  observações independentes e nenhum teste de significância é aplicado. O `n` efetivo
  (trilhas não sobrepostas por papel) é publicado como nota.

## 9. Voids (conjunto fechado)

`exit_beyond_lake`, `no_maturity_after_exit`, `no_atm`, `no_entry_mark`, `no_spot`,
`cost_missing`, `event_in_window`, `maturity_before_exit`, `no_premium_pct`. Cada void é
contado por estrutura e amostra.

## 10. Prova de ausência de look-ahead (método do F1b)

Seed `20261204`. (a) 20 entradas sorteadas reavaliadas com o lake truncado em `d`
(`refdate <= d`): o conjunto de hits e a série escolhida (ticker, K, vencimento) têm de
ser idênticos; (b) 50 permutações do **futuro**: a seleção (papel, sessão, estrutura,
ticker, K, vencimento) tem de ficar byte a byte igual e a mediana do P&L tem de mudar em
≥ 95% das rodadas; (c) 20 permutações do **passado** (campos do filtro na sessão): a
contagem de hits tem de mudar em ≥ 95% das rodadas, provando que o filtro lê o dado de
entrada. Qualquer falha reprova a aceitação. O resultado da prova vai para
`data/out/f19-c-<data>/permutation.json`, não para o JSON do produto.

## 11. O que este pré-registro NÃO autoriza

Não autoriza taxa de acerto/taxa de positivos, “melhor filtro”, ranking de estruturas,
nota, alvo, chance de lucro, rodar `filter-history` sob demanda pelo MCP, usar dado
posterior a `d` para escolher papel/série/vencimento, mudar limiar depois de ver o
resultado, excluir a janela do choque de 2026-10-26 (é dado real, ADR-034), nem usar o
resultado para ajustar o filtro no mesmo dado.

<!-- f19-prereg-machine -->
```json
{
  "schema_version": 1,
  "filter": {
    "id": "09d3367f-888c-4e39-ba9a-2ca771ce2e06",
    "versao": "1",
    "nome": "f19-b-exemplo",
    "level": "underlying",
    "definition_sha256": "b3302d37dc6f28c6d8f6005ff7ef1aa8cb4779030b56a1c066bde9744e173bb2"
  },
  "definition_canonical": [
    {"field": "n_liquid_series", "op": ">=", "value": 3},
    {"field": "ret_20d_pct", "op": "<", "value": -15},
    {"field": "rsi14", "op": "<", "value": 35}
  ],
  "structures": [
    {"id": "call_atm_30du", "kind": "option", "side": "long", "option_side": "C", "qty": 100},
    {"id": "put_atm_30du", "kind": "option", "side": "long", "option_side": "P", "qty": 100},
    {"id": "stock", "kind": "stock", "side": "long", "qty": 100}
  ],
  "selection": {
    "atm": "abs_delta_closest_0.5",
    "atm_tiebreak": ["abs(K-forward)", "K", "ticker"],
    "require_iv_and_delta": true,
    "maturity": "closest_to_30_252_with_maturity_gt_exit",
    "maturity_tiebreak": "earlier",
    "require_maturity_gt_exit": true
  },
  "entry": {"price": "close", "session": "hit_session"},
  "exit": {"type": "sessions", "sessions": 10},
  "dedup": {"per": "paper", "cooldown_sessions": 10, "scope": "before_structure_and_event_voids"},
  "samples": [
    {"label": "2024-2025", "role": "desenvolvimento", "start": "2024-01-02", "end": "2025-12-30"},
    {"label": "2026", "role": "fora_da_amostra", "start": "2026-01-02", "end": "2026-11-19"}
  ],
  "n_min": 20,
  "eligibility": {"require_filter_fields": true, "require_structure": true},
  "cost": {"source": "config.yaml costs", "crossings": "one_way_each_end", "missing": "void_cost_missing"},
  "events": {
    "rule": "strike_event_or_declared_corporate_action_date_in_(d,e]",
    "action": "void_event_in_window",
    "applies_to": ["conditional", "base"]
  },
  "base": {
    "incondicional": "all_eligible_sessions",
    "mesmos_papeis": "papers_with_at_least_one_hit_in_development_sample"
  },
  "permutation": {"seed": 20261204, "future_runs": 50, "past_runs": 20, "truncation_entries": 20},
  "output": {
    "report": "data/out/filter-history-<filter_id>-<prereg_sha256>.json",
    "trails": "data/out/f19-c-<run_date>/trails-<filter_id>-<prereg_sha256[0:16]>.jsonl.gz"
  }
}
```
