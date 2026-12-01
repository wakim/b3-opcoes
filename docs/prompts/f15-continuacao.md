# Prompt — continuar a F15 (contexto do papel para o agente)

Você é o **orquestrador e integrador** da F15 no projeto `b3-opcoes`
(`C:\Users\wakim\Projects\b3-opcoes`, branch `main`, runner `podman compose`).

Leia, nesta ordem, **antes de editar**:

1. `docs/relatorios/2026-12-01-f15.md` — o que já foi feito, com números e o
   **bloqueio atual** (a prova do `K_d` falhou no ADX);
2. `docs/contratos/f15.md` **inteiro** — fonte da verdade (fórmulas, schemas, donos
   de arquivo, flags);
3. `PLAN.md` — seção F15 e critérios de aceitação;
4. `AGENTS.md` **inteiro** — armadilhas do dado e regras do projeto.

**Estado de partida:** `HEAD = 3bc352b`, `main` 12 commits à frente de
`origin/main` (nada foi enviado). Working tree:
`AGENTS.md` e `README.md` **modificados pelo dono** — **não os inclua em commit,
não os sobrescreva**. O app e o `prepare-watch` estão no ar, com a imagem construída.

---

## 1. O que já está pronto (não refaça)

- F15.0 sondagem (`data/out/f15ctx-fontes-2026-12-01.json`): PTAX ok, B3 ok, BDI
  ok, CVM ok (fora da F15), macro partial.
- F15.1 contrato atualizado com os nomes/limites medidos.
- F15.2 `stock_bars_many`; F15.3 `corporate_actions`; F15.4 `adjust.py`;
  F15.5 `technical.py`; F15.6 `distribution.py`; F15.7 `vol_context.py`;
  F15.8 `dividends.py`; F15.9 `options_activity.py`.
- F15.10 `store/stock.py` + `metrics/stock.py` + estágio 9d + `b3o stock-metrics`
  + `f15_hash_metrics.py`. **Backfill já rodado**: 177.004 linhas, 728 sessões,
  271 papéis, 116,8 s, `stock_version = 1`; `metrics_series/underlying/term` com
  **sha256 idêntico** antes/depois; `--date` idempotente.
- F15.11 `ingest/lending.py` (tabelas BDI, D-21); F15.12 `ingest/fx.py` +
  `data/macro_calendar.yaml`; F15.13 `context`, `roundtrip_vol_pts`, bloco `f15` do
  `health`; F15.14 `context_payload`, rota `GET /api/t/{ticker}/context`, tool MCP
  `context` (9ª, registrada por último).
- F15.15 scripts escritos: `f15_recalc.py`, `context_smoke.py`, `mcp_smoke.py`
  com 9 tools — **ainda não executados**.

---

## 2. BLOQUEIO ATUAL (condição de parada §6) — resolver primeiro

A prova do atalho `K_d` (F15.10.3) **falhou**:

- PETR4, 2025-06-13: `adx14` gravado **19,424018233385617**;
  caminho lento (`adjust_bars(as_of=d)` na posição de `d`) **19,42518510804267**;
  diferença **1,1668746570521193e-3** (tolerância `1e-9`).
- A razão `adjL/adjD` é constante (spread 4,4e-16) e multiplicar `adjD` por `K_d`
  reproduz o `adjL` (diff 2e-14): **`K_d` e a série estão corretos**.
- A causa é numérica: `directional_index` não é invariante à escala no nível de
  1e-9 (Wilder sobre `DX`, que tem `nan` nas primeiras 27 barras, amplifica o erro
  de arredondamento quando o preço é multiplicado por ~0,907).
- `adjust_late_publication` (a outra exceção da §4.1.6) **não está implementado**:
  o pipeline usa `K_d` mesmo quando há provento publicado depois da data ex.

### Correção pedida

1. **ADX invariante à escala:** normalizar `high/low/close` por uma constante
   positiva **dentro de `directional_index`** (ex.: o primeiro fechamento finito,
   ou `close[-1]`) antes de TR/DM/DX/ADX. Não mude a unidade dos campos `_brl`.
   Alternativa aceitável: normalizar a série em `metrics/stock.py` antes de
   `technical_vectors` e multiplicar de volta só os `_brl`.
2. **Caminho lento da §4.1.6:** quando a sessão `d` tiver
   `adjust_late_publication`, recalcular a linha com `adjust_bars(as_of=d)` e o
   snapshot da barra `d` (sem `K_d`), em vez do atalho.
3. **Refazer a prova** com PETR4, VALE3, ITUB4 (provento) + SBSP3 (escala), 2
   sessões antigas cada, exigindo ≤ **1e-9** em todas as colunas. Só então marcar
   F15.10 como verde.
4. Rodar o backfill de novo:
   ```powershell
   podman compose stop prepare-watch
   podman compose run --rm test python scripts/f15_hash_metrics.py   # antes
   podman compose run --rm test b3o stock-metrics --backfill
   podman compose run --rm test b3o stock-metrics --date 2026-11-30  # 2x -> mesmo sha
   podman compose run --rm test python scripts/f15_hash_metrics.py   # depois: metrics_* idênticos
   podman compose up -d app prepare-watch
   ```

---

## 3. Depois do bloqueio, na ordem

1. **Validar a F15.10 ponta a ponta:** rodar `b3o prepare` completo uma vez para
   exercitar os estágios 7b (`corporate_actions`), 8b (`fx`), 8c (`lending`) e 9d
   (`stock_metrics`) — eles foram lintados mas **não** rodaram via prepare. Conferir
   `prepare_state.f15_failures` e o bloco `f15` do `health`.
2. **F15.15:**
   - `podman compose run --rm test python scripts/f15_recalc.py` (critério ≤ 1e-6
     para PETR4, VALE3 e ITUB4 na última sessão);
   - `podman compose run --rm test python scripts/context_smoke.py` (universo
     inteiro, envelope, `stock_version`, < 3 s, ≤ 200 KB, HTTP == MCP, BANNED,
     `ticker_not_found`, `bad_request`, janela fechada do `iv_vs_rv_fwd`);
   - `podman compose run --rm test python scripts/mcp_smoke.py` — agora são **9
     tools**; **meça e registre a nova contagem** (o “62/62” do AGENTS/PLAN está
     velho);
   - rodar também `structure_smoke`, `liquid_smoke`, `positions_smoke` e
     `journal_smoke`.
3. **F15.16 documentação:** levar as fórmulas do contrato para `docs/spec.md` §15;
   verbete no `docs/glossario.md` para **cada** campo/flag novo; ADR-077…082;
   atualizar `AGENTS.md` com o que foi medido (ver §8 do relatório) e `PLAN.md`
   com as tarefas e a evidência de cada critério.
4. **F15.17 revisão independente:** outro agente, read-only, contra o contrato;
   procurar look-ahead, fator com preço já ajustado, janela em dias, divisão por
   zero virando 0, unidade trocada, escala ignorada, ISIN × prefixo, `trades`,
   substrings proibidas, `model_version` alterado, arquivo congelado tocado,
   `IBOV11` em atividade de opções.
5. Commit por pacote verde (`F15.10: ...` etc.) e push no fim, conforme o padrão do
   projeto.

---

## 4. Armadilhas que custaram tempo nesta sessão (não redescubra)

- **`SGS 1 usa ponto decimal** (`5.5501`); `replace(".", "")` produz 55.501.
  O BDI é que usa vírgula.
- **Aluguel BDI:** `BTBLendingOpenPosition` tem uma linha **“Total”** por papel, e a
  palavra está na coluna `Mercado` (índice 5), não em `Tipo de empréstimo`. Somar
  todas as linhas dobra a quantidade (PETR4 236.201.388 → 472.402.776).
  `BTBLoanBalance` não tem Total e deve ser somado por modalidade.
- **`/bdi/table/classifications`** é a fonte dos nomes `BTBLendingOpenPosition` e
  `BTBLoanBalance`; o export pela UI não dispara no Playwright headless.
- **`IBOV11` é esparso**: 12 barras em 2024, 65 em 2025, 221 em 2026. `beta_252` e
  `rs_*` antigos ficam `null` + `benchmark_missing` com razão.
- **A soma declarada bruta do JCP** gera 12.481 `dividend_source_mismatch`; o
  contrato manda a declarada vencer o B2 na mesma data. Não “conserte” o dado.
- **`STOCK_VERSION` está em `store/stock.py`** (reexportado por `metrics/stock.py`)
  para o `health` não criar ciclo de import.
- **`adjust_bars` não trunca as barras em `as_of`**: ele só filtra eventos. Para o
  caminho lento, leia a posição de `d` (`dates.index(d)`), **não** a última barra.
  (Foi exatamente esse o erro da primeira versão da prova do `K_d`.)

---

## 5. Proibições (valem para você e para subagentes)

- Não alterar `model_version` nem `metrics_series/underlying/term` existentes;
  `model_version` continua **8**. As tabelas novas têm `STOCK_VERSION = 1`.
- Não tocar em arquivos congelados do contrato §2 (`Dockerfile`, `compose.yaml`,
  `frontend/`, `pyproject.toml`, `uv.lock`, `metrics/pipeline.py`, etc.).
- Não criar `tests/`; não adicionar dependência.
- Nada preditivo em campo, flag, texto de tool ou verbete; nenhuma substring
  `signal_class|premium|acerto|ranking|caro|barato|recomend`.
- Não incluir `AGENTS.md`/`README.md` do dono nos commits.
- Runner oficial é `podman compose`; nada roda no Python/Node do host.
- Toda fórmula nova exige **1 número conferido à mão** por caminho independente,
  anotado no relatório.
- Pare e relate se: `beta_252` de BOVA11 × IBOV11 sair de 0,9–1,1; a prova do `K_d`
  continuar falhando depois da correção; o backfill estimado passar de 30 min;
  ou aparecer alteração alheia em arquivo de pacote.
