# Plano — cobertura de métrica e executabilidade

**Data:** 2026-12-02
**Branch:** `main` em `1b320c9`
**Status:** executado (F16, 02/12/2026) — fases 0–E; F fora; pendências na seção "Estado"
**Origem:** verificação do lake em 2026-12-01 (sessão corrente), motivada pela pergunta "qual a melhor opção para operar hoje"

---

## Por que este plano existe

O produto hoje **descreve** bem e **não decide** — e isso é decisão registrada (ADR-023/024), não esquecimento. Mas a verificação de 02/12 mostrou que, além de não decidir, ele também **não mede** uma parte do que diz medir: na sessão de 01/12, `iv_atm_30d` existia para **7 de 171 papéis**, `days_to_liquidate` para **0 de 171** e havia **94 séries líquidas em 11.631**.

Este plano ataca três coisas em ordem de dependência:

1. **Cobertura** — a métrica central do produto desaparece em ~10% das sessões, por construção da interpolação, não por falta de dado de mercado.
2. **Executabilidade e custo** — sem custo e sem gate de liquidez, qualquer comparação entre estruturas é aritmética sobre preços que não se consegue negociar.
3. **Evidência** — só depois das duas anteriores faz sentido construir um motor que meça P&L de posição e um protocolo de hipótese pré-registrada.

O objetivo final declarado é poder responder "dado que eu penso X, qual estrutura executa isso ao menor custo e com que payoff" — e, com sorte e tempo de calendário, "qual heurística sobrevive fora da amostra". **Não** é reabrir o sinal falsificado.

---

## O que foi verificado (e como)

Método: `podman compose run --rm test` + DuckDB direto no volume `b3o-lake` (`/data`), não na cópia do host. Sessão de referência: **2026-12-01**.

### Grade da sessão

| Medida | Valor |
|---|---:|
| Séries de opção no `raw_cotahist` | 11.633 |
| `metrics_series` (linhas) | 11.631 |
| Séries com IV | 4.916 (42,3%) |
| Séries com `is_liquid = true` | **94 (0,8%)** |
| Linhas com `best_bid = 0` | 6.153 (52,9%) |
| Linhas com `best_ask = 0` | 6.753 (58,1%) |
| Linhas com bid **e** ask zerados | 4.506 (38,7%) |
| `trades` máximo / linhas no teto 99.999 | 10.335 / 0 |

### Papel

| Campo | Cobertura em 01/12 |
|---|---|
| `iv_atm_30d` | **7 / 171** |
| `vrp` | 7 / 171 |
| `forward_30d` | 7 / 171 |
| `exp_move_1s_30d` | 7 / 171 |
| `days_to_liquidate` | **0 / 171** |

Flags de `metrics_underlying` em 01/12: `oi_unavailable` 171, `t_estimated` 171, `no_90d` 169, **`no_30d_bracket` 164**, `no_forward` 114, `no_expiry` 114, `ex_div_excluded` 57, `forward_outlier` 55, `iv_extrapolated` 49, `sparse_chain` 43, `earnings_unmapped` 26.

### Termo

`metrics_term`: 1.029 linhas, **107 com forward** (10,4%), 406 com `exp_move_1s`.
Flags: `forward_few_pairs` 831, `american_call_itm` 105, `forward_outlier` 84, `no_otm_crossing` 23, `crossing_inconsistent_slope` 7, `ols_few_pairs` 7.

### Fontes

| Fonte | Último dado | Observação |
|---|---|---|
| `open_interest` | **2026-11-30** | 0 linhas para 01/12; 664.503 no ano |
| `lending` | **2026-11-30** | `f15_failures: bad_data` ("nenhuma linha para gravar") |
| `fx` | 2026-12-01 | ok |
| `macro_calendar` | válido até 2027-01-14 | `stale: true` |

### O achado: `iv_atm_30d` cai de penhasco no calendário

Cobertura na série inteira (729 sessões): **mínimo 5, mediana 31, máximo 78** papéis; **74 sessões com ≤ 10**.

- **2026-11-30 → 57 papéis.** O vencimento 15/01 cai em `t = 30/252` exato; o bracket degenera num ponto e basta o forward de 15/01.
- **2026-12-01 → 7 papéis.** 15/01 fica em `t = 29/252`; o bracket passa a exigir o mensal seguinte, **19/02**, cujo forward falha por iliquidez (`forward_few_pairs`).
- **2025-12-01 → 60 papéis; 2025-12-02 → 7.** O mesmo degrau, um ano antes, no mesmo ponto do calendário.

Causa no código: `derive/atm.py` → `atm_interpolate_30d` só usa vencimentos com `atm_iv`, e `atm_iv` exige `forward` aceito por vencimento (`if forward is None … FLAG_NO_FORWARD`). Sem forward na ponta de trás, não há bracket, e `iv_atm_30d` vira `None` com `no_30d_bracket` — honesto, mas silencioso no nível da sessão.

Casos concretos em 01/12:

- **PETR4** tem forward em 11/12 (4202,97), 18/12 (4218,22) e 15/01 (4251,69); 04/12 saiu `forward_outlier` e 19/02 `forward_few_pairs`. Sobreviveu por ter 15/01 válido.
- **B3SA3** perdeu **todos** os forwards (04/12, 11/12, 18/12, 15/01 todos `forward_outlier`) → sem IV de 30d.
- **ITUB4** tem `exp_move_1s` em 19/02 (0,1202) mas **sem forward** na mesma linha → o `exp_move` sobrevive e a IV não.

### Suspeita separada

**IBOV11** aparece com `iv_atm_30d = 1,39%`, sem flag. Para o índice isso é implausível; a pseudo-linha do índice tem preço em pontos, não em reais. Precisa de investigação antes de qualquer conclusão.

---

## Princípios

1. **O Python calcula, o agente interpreta, o humano decide.** Nada neste plano produz nota, ranking ou recomendação.
2. **Falha explícita.** Campo ausente é `null` + flag; nunca zero silencioso.
3. **Nenhuma métrica sem verbete** em `docs/glossario.md`.
4. **`model_version` sobe a cada mudança de fórmula**, com backfill integral e sem misturar modelos no rank.
5. **P-L.** Nenhum limiar é ajustado depois de ver o resultado; nenhuma hipótese é testada duas vezes na mesma amostra.
6. **Tudo roda em container.** Nenhum comando oficial usa Python/Node do host.
7. **Sem suíte de testes** (ADR-019). A prova é medição no dado real, auditoria por fora e falha explícita.
8. **Fase só fecha com critério de aceitação cumprido.** Falha vira correção da fase, não pendência silenciosa.

---

## Fase 0 — Visibilidade da cobertura

**Problema:** a queda de 57 → 7 papéis não aparece em lugar nenhum. O `health` não tem campo de cobertura de métrica, então a sessão parece normal.

**O que fazer**

- `health` ganha o bloco `coverage` por sessão: `iv_atm_30d`, `vrp`, `forward_30d`, `days_to_liquidate`, `is_liquid` — contagem e denominador (`metrics_underlying` linhas e séries do `raw`).
- Sessão com cobertura de `iv_atm_30d` abaixo de um piso declarado emite flag de sessão (`iv_atm_coverage_low`) com o número, não um aviso genérico.
- `screen` passa a mostrar, no rodapé do relatório, a cobertura da sessão (hoje ele lista linhas sem dizer que a métrica está ausente em 96% delas).

**Arquivos:** `backend/src/b3o/query/service.py` (bloco `Health`), `backend/src/b3o/derive/screen.py`, `backend/src/b3o/cli.py`.

**Aceitação**

- `health` em 01/12 mostra `iv_atm_30d = 7/171` e `is_liquid = 94/11631`.
- `health` em 30/11 mostra `57/169` — a diferença aparece sem consulta manual.
- Nenhum campo existente muda de valor; `model_version` **não** sobe (é leitura, não fórmula).

**Risco:** `/api/health` já custa 4,5–5 s a frio e tem cache por `stat`. A contagem nova precisa entrar no mesmo cálculo cacheado, não virar uma segunda varredura.

---

## Fase A — Consertar o bracket de 30 dias

**Problema:** `iv_atm_30d` é a métrica central e desaparece em ~10% das sessões por falta de forward na ponta de trás do bracket.

**O que fazer, em ordem de preferência**

1. **A1 — ampliar a origem do forward da ponta de trás.** Verificar por que 19/02 cai em `forward_few_pairs` quando há `exp_move` na mesma linha: ou o OLS não está sendo tentado, ou o mínimo de pares é alto demais para um mensal ilíquido. Se o OLS existe e não roda, fazê-lo rodar; se o mínimo é o problema, **não** afrouxar sem medir quantos papéis passariam e com que erro de carry (ADR-020/066).
2. **A2 — bracket com o vizinho mais próximo que tenha forward**, mesmo semanal, em vez de exigir o mensal seguinte. Só entra se A1 não resolver.
3. **A3 — forward por carry** (`F = S/DF · exp(−qT)`) como **último recurso**, com flag própria (`forward_from_carry`) e nunca silencioso. É um forward que não vem de preço; se entrar, entra rotulado e só quando as duas pontas falharem.
4. **A4 — nunca extrapolar.** O comportamento atual (`iv_extrapolated` bloqueado) está certo e não muda.

**Regra dura:** toda IV nova entra com a origem do forward registrada. Se o número mudar, muda com `model_version` e backfill; se não mudar, a cobertura sobe sem tocar no valor existente — e isso se prova por hash do subconjunto que já tinha valor.

**Arquivos:** `backend/src/b3o/derive/forward.py`, `backend/src/b3o/derive/atm.py`, `backend/src/b3o/metrics/underlying.py`, `backend/src/b3o/metrics/pipeline.py`.

**Aceitação**

- Cobertura mediana de `iv_atm_30d` sobe de **31** para um piso declarado antes da execução (proposta: **≥ 80** de ~170 papéis) e o pior caso deixa de ser 5.
- Nas sessões que já tinham valor, **zero** mudança de número: `EXCEPT ALL` nos dois sentidos = 0 (não confiar em sha256 — a lição da F15).
- `no_30d_bracket` continua existindo e dizendo o motivo quando ainda faltar.
- Verbete novo no glossário para cada flag introduzida.
- `model_version` sobe **só** se algum valor mudar; o backfill roda inteiro e o `health` fecha sem `model_version_mismatch`.

**Risco:** subir cobertura aceitando forward ruim contamina IV, VRP, rank e z de uma vez. Por isso o critério é de **valor**, não de cobertura: se A3 for necessário para bater o piso, o piso não é razão para ligar A3.

---

## Fase B — Dados que faltam na sessão

**Problema:** OI e aluguel pararam em 30/11; `days_to_liquidate` fica 100% nulo; `macro_calendar` está `stale`.

**O que fazer**

1. **OI:** investigar por que 01/12 não entrou (publicação atrasada do BDI é o caso conhecido, ADR do relatório de 26/11). Se for atraso, o `prepare` do dia seguinte resolve sozinho — provar rodando.
2. **OI defasado:** decidir com o dono entre (a) manter `null` + `oi_unavailable` (estado atual, honesto) ou (b) usar a última data disponível com `oi_lag_sessions = n` explícito. **Não** escolher sozinho: muda a semântica de `days_to_liquidate`.
3. **`lending`:** o `bad_data` de 01/12 ("nenhuma linha para gravar") precisa de causa — janela D-21 sem linha, mudança de layout do BDI, ou falha de parsing. O erro é engolido como falha de estágio e não aparece no `health.last_error`.
4. **`macro_calendar`:** renovar a fonte e mover o `valid_until`.

**Aceitação**

- `oi_available_dates` inclui a última sessão **ou** o `health` explica com código por que não inclui.
- `days_to_liquidate` volta a ter valor para os papéis com OI na janela.
- `f15_failures` sem `bad_data` de `lending` por duas sessões seguidas.
- `macro_calendar.stale = false`.

---

## Fase C — Custo de execução

**Problema:** não existe nenhum conceito de custo no código. `spread_brl` é coluna, não custo. Qualquer comparação entre estruturas hoje ignora que a mais barata no papel pode ser a mais cara na nota.

**O que fazer**

- `backend/src/b3o/derive/cost.py`, funções puras: `round_trip_cost(legs, book, config) -> CostBreakdown`.
- Componentes, todos com fonte declarada e data de referência:
  - **emolumentos e liquidação B3** — tabela oficial, em `config.yaml`, com `source` e `as_of`;
  - **corretagem** — por contrato, configurável (default 0 só se declarado);
  - **spread** — metade do spread por perna, usando `best_bid`/`best_ask` quando **ambos** > 0; sem book, `no_book` e custo `null`;
  - **slippage** — proxy por volume da sessão; declarado como proxy, não medido.
- **Nunca zero silencioso:** componente não configurado → custo `null` + flag `cost_not_configured`, não `0`.
- `structure_eval` ganha o bloco de custo e o P&L líquido, mantendo o bruto visível ao lado.

**Aceitação**

- Custo de uma perna reproduzido à mão a partir da tabela oficial, com diferença 0.
- Estrutura com book de um lado só sai `cost: null` + `no_book` — não um número inventado.
- `structure_eval` com custo não configurado devolve `null` + flag, nunca o bruto disfarçado de líquido.
- Verbete para cada componente em `docs/glossario.md`.

**Risco:** a tabela de emolumentos muda por deliberação da B3. O `as_of` no config é o que impede o número de envelhecer em silêncio.

---

## Fase D — Executabilidade

**Problema:** 94 séries líquidas em 11.631. "A melhor estrutura" escolhida entre séries que não têm book é ficção.

**O que fazer**

- `structure_eval` e o futuro `structure_scan` recebem um **gate de liquidez de candidato** (`is_liquid` por perna), separado do marcador informativo que já existe.
- Tamanho executável: `qty`/`volume` da sessão por perna contra a quantidade pedida; acima do volume, flag `size_above_volume` (é proxy, não impacto estimado).
- Papel com `n_liquid_series = 0` responde `no_executable_legs`, não uma lista vazia sem motivo.

**Aceitação**

- PETR4 em 01/12: 6 séries líquidas — o gate devolve exatamente essas, e a razão das outras aparece na resposta.
- Nenhum caminho devolve estrutura com perna ilíquida sem a flag.

---

## Fase E — Motor de estratégia (P&L de posição)

**Problema:** o único backtest mede **rótulo** (`edge` futuro tem sinal certo?), não **estratégia** (a posição dá lucro depois do custo?). São objetos diferentes, e a comparação atual é contra uma taxa que ninguém consegue operar.

**O que fazer**

- `backend/src/b3o/derive/strategy.py`, puro:
  - `PositionSpec` — pernas com `ticker`, `maturity`, `side`, `qty`, `quote_factor`, `style`;
  - `path` — sessões, spot, e por perna `close`, `iv`, `delta` de `metrics_series`;
  - `daily_pnl` — marcação pelo fechamento, hedge de delta opcional rebalanceado no fechamento, custo aplicado na entrada e na saída;
  - perna sem negócio na sessão → `mark_stale` + última marca, nunca zero.
- **Baselines incondicionais por família**: "vender sempre o straddle ATM do vencimento mais líquido", "comprar sempre", "coberta sempre". A heurística tem que bater **o baseline dela**, não uma taxa-base.
- **Break-even de custo** por família: quantos vol points o round-trip consome. Roda antes de qualquer hipótese e **não gasta amostra**.
- Métricas: P&L líquido por trade, Sharpe, drawdown máximo, P5, acerto, turnover, capacidade.

**Aceitação**

- O P&L no vencimento do motor bate **campo a campo** com o payoff de `structure_eval` para as mesmas pernas. Divergência é bug de um dos dois.
- Uma posição estática de uma sessão reproduzida à mão: variação de marca menos custo.
- Perna sem negócio não gera P&L falso.
- Nenhuma saída ordena, sugere ou pontua.

**Risco:** 1 ¢ de inconsistência entre call e put custa ~0,21 vol point no ATM de 20 dias (ADR-018). O motor mede o que o fechamento permite; a resolução do resultado é de 1 vol point, e isso precisa estar escrito na saída.

---

## Fase F — Protocolo de hipótese pré-registrada

**Problema:** o único teste preditivo já feito reprovou, e o harness prospectivo existe mas está vazio (**0/30 sessões de diário, 0/10 previsões avaliadas**).

**O que fazer**

- Documento de pré-registro com campos fixos: hipótese, mecanismo econômico, universo, regra de entrada/saída, custo aplicado, métrica, `n` mínimo, janela, critério de sucesso, critério de falha, data e hash do documento.
- Regra de amostra: **2024–2026 não é fora da amostra** — já foi inspecionado. Confirmação só prospectiva, ou em dado novo.
- Tenor casado (ADR-034 §5): IV de N pregões contra RV dos N seguintes, com N fixado antes.
- Diário: uma decisão por sessão, inclusive "não entrei", para o relógio começar a correr. É a única coisa deste plano que **só o tempo resolve**.

**Aceitação**

- Pré-registro escrito e commitado **antes** de qualquer execução.
- 30 sessões consecutivas com decisão registrada e ≥ 10 previsões avaliadas automaticamente.

---

## Ordem e dependências

| Ordem | Fase | Depende de | Por que nessa posição |
|---|---|---|---|
| 1 | **0 — visibilidade** | — | Barata; sem ela o resto é invisível |
| 2 | **A — bracket 30d** | 0 | Desbloqueia toda métrica de IV |
| 3 | **B — dados** | — | Independente; OI sustenta DTL e Fase D |
| 4 | **C — custo** | — | Independente; pré-requisito de E |
| 5 | **D — executabilidade** | B (OI), C | Pré-requisito de E |
| 6 | **E — motor** | C, D | O trabalho maior (~5 sessões) |
| 7 | **F — protocolo** | E | **Começa hoje**, em paralelo: é calendário, não código |

F e 0 podem rodar em paralelo com qualquer outra fase. A e B podem rodar em paralelo entre si.

---

## O que este plano NÃO faz

- **Não reexpõe `signal_class`.** A coluna continua gravada em `metrics_underlying`; ler é uma linha de código e uma decisão falsificada.
- **Não muda limiar** de `z ≥ 1,5` / `vrp ≥ 4` nem qualquer critério do portão.
- **Não cria nota, score ou ranking preditivo.**
- **Não trata 2024–2026 como amostra de confirmação.**
- **Não inventa número de custo:** tabela não configurada vira `null` + flag.
- **Não promete resposta para hoje.** As fases 0–D entregam um painel honesto e executável; a resposta preditiva é a Fase F e depende de meses.

---

## Riscos e armadilhas conhecidas

- **Backfill:** integral do `model_version` leva ~433–451 s com o caminho de spool (ADR-071) e pode passar de 1.400 s se o `server9p` estiver carregado de handles. Medir `HandleCount` junto com o tempo, senão a comparação é inválida.
- **Prova por hash não prova valor** (lição da F15): usar `EXCEPT ALL` nos dois sentidos.
- **Imagem `runtime` copia o código** (ADR-073): mudou fórmula → `podman compose build app` antes de rodar o `prepare`, senão `stock_version_mismatch` / `model_version_mismatch`.
- **`metrics_stock` e `metrics_*` não se misturam:** `stock_version` é do papel, `model_version` é das opções. Subir um não sobe o outro.
- **`/api/health` tem cache por `stat` de 14 arquivos:** campo novo de cobertura precisa entrar no cálculo cacheado.
- **`IBOV11`:** preço em pontos; qualquer métrica de IV/RV sobre ele merece desconfiança até ser conferida.

---

## Decisões que precisam do dono

1. **OI defasado:** manter `null` (honesto) ou usar a última data com `oi_lag_sessions`?
2. **Forward por carry (A3):** permitido como último recurso rotulado, ou a cobertura fica onde está?
3. **Piso de cobertura:** qual número autoriza fechar a Fase A (proposta: mediana ≥ 80)?
4. **Tabela de custos:** fonte, valores e data de referência — não pode sair de LLM.
5. **Número de marco:** usar `F16` ou outra sequência?
6. **Uso descritivo de 2024–2026 no motor de estratégia:** pode rodar para descrever o passado (sem escolher regra), ou só prospectivo?

---

## Anexo — como reproduzir as medições

```sql
-- grade da sessão
select count(*) linhas, count(distinct ticker) series,
       sum(case when best_bid = 0 then 1 else 0 end) bid_zero,
       sum(case when best_ask = 0 then 1 else 0 end) ask_zero,
       max(trades) trades_max
from read_parquet('/data/raw_cotahist/year=2026/part-0.parquet')
where refdate = date '2026-12-01' and tpmerc in ('070','080');

-- cobertura do papel
select refdate, count(*) linhas,
       sum(case when iv_atm_30d is not null then 1 else 0 end) com_iv,
       sum(case when days_to_liquidate is not null then 1 else 0 end) com_dtl
from read_parquet('/data/metrics_underlying/year=2026/part-0.parquet')
group by refdate order by refdate desc limit 8;

-- o penhasco, um ano antes
select refdate, count(*) linhas,
       sum(case when iv_atm_30d is not null then 1 else 0 end) com_iv
from read_parquet('/data/metrics_underlying/year=2025/part-0.parquet')
where refdate between date '2025-11-24' and date '2025-12-12'
group by refdate order by refdate;

-- distribuição histórica
with x as (
  select refdate, sum(case when iv_atm_30d is not null then 1 else 0 end) com_iv
  from read_parquet('/data/metrics_underlying/year=*/part-0.parquet')
  group by refdate
)
select min(com_iv), median(com_iv), max(com_iv),
       sum(case when com_iv <= 10 then 1 else 0 end) sessoes_ate_10
from x;
```

Comando: `podman compose run --rm test python -c "…"` ou script em `/app/scripts/` (bind de `backend/scripts`).

---

## Estado da execução (02/12/2026)

**Fechado:** fases **0, A, C, D e E**. A **Fase F** ficou **fora** por decisão do dono (é calendário e amostra prospectiva, não código desta rodada). `model_version` **8 → 9** apenas pela Fase A; as demais fases não gravam no lake.

| Fase | O que fechou | Prova |
|---|---|---|
| 0 | `coverage` no `health`/`screen`/CLI, piso 10%, flag `iv_atm_coverage_low` | 01/12 antes do modelo 9: 7/171 (4,09%); `is_liquid` 94/11.631; `raw_series` 11.633 |
| A | escada do forward (`two_pairs` a ±2 p.p.; `carry` com `q = 0`, rotulado) | mediana **31 → 84** papéis, pior sessão **5 → 40**, 0 sessões com ≤ 10 (antes 74), máximo 127; 729 sessões, 545,5 s |
| C | `derive/cost.py` + `costs:` + `cost`/`net_*` no `structure_eval` | PETRL44 100 ações, prêmio R$ 88,00: **R$ 7,32384** (spread 7,00 + tarifas 0,23584 + slippage 0,088), 8,3225%, diferença 0 |
| D | `executability` sempre presente, `liquid_only` default `false`, `no_executable_legs` 409 | PETR4 01/12: **6 séries líquidas entre 603**; ITUB4 340/0 → `no_executable_legs` com opção |
| E | `derive/strategy.py` puro: `daily_pnl`, `pnl_at_expiry`, `metrics`, `capacity`, break-even, baselines | payoff de 5 formas × `structure_eval` com diferença **0.0**; 100 PETRL44 líquido **R$ 3,69272** |

**O que restatou (aceito pela regra do `model_version`):** `iv_atm_30d`, `vrp`, rank/percentil, `rr25` e a IV das séries existentes ficaram idênticos; mudaram em poucos papéis `ts_slope_30_90` (VALE3 −3,231139 → −2,835436), `forward_30d`/`implied_div_yield_30d` (BBDC4) e `exp_move_1s`/straddle do termo, porque o bracket de 30/90 dias passou a incluir vencimento que ganhou forward; `rr25` de HAPV3 virou `null` (vencimento sem 5 strikes na banda). O critério literal "zero mudança de número" da Fase A **não** foi cumprido.

**O que depende de tempo ou decisão:**

1. **`macro_calendar.stale`** — IPCA ref. 12/2026 corrigido para **2027-01-12**, `valid_until = 2027-01-12` (**41 dias** em 02/12); o limiar de **60 dias** não é atingível sem data oficial de fevereiro/2027. Decisão do dono: esperar o IBGE ou rever o limiar.
2. **`lending` sem `bad_data` por duas sessões** — o código distingue `Nenhum resultado` (`published = False`) de export torto; falta a segunda sessão para o critério.
3. **`lending` sem `bad_data` por duas sessões** — o código distingue `Nenhum resultado` (`published = False`) de export torto; a primeira sessão passou (01/12), falta a segunda.
4. **Fase F / Diário** — 30 sessões consecutivas com decisão e ≥ 10 previsões avaliadas; só começa com pré-registro escrito e commitado antes da execução.
5. **Reabrir ou não o portão** — o F1b segue **não passou** (ADR-023/024); nada da F16 autoriza reabrir. Decisão do dono, com ADR nova e amostra fora da amostra.

**Fechado no mesmo dia, depois do status acima:** o OI de 01/12 entrou no lake e `b3o metrics --date 2026-12-01` (7 s) levou `days_to_liquidate` de **0/171** para **171/171**, com `iv_atm_30d` inalterado (46/171). O `prepare` de 02/12 (511,9 s, zero falha de fonte) trouxe OI de 01/12 (38.434 séries) e aluguel (1.659 papéis), e o `health` fechou em `model_version 9 × 9`, `model_version_mismatch = false`.
