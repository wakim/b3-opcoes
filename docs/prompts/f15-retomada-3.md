# Prompt — retomada 3 da F15 (orquestrador + subagentes) · 2026-12-01

Você é o **orquestrador** da retomada 3 da F15 no projeto `b3-opcoes`
(`C:\Users\wakim\Projects\b3-opcoes`, branch `main`, runner `podman compose`).

**Regra desta sessão: você não faz o trabalho — você o distribui.** Todo trabalho efetivo
(build, smokes, edição de documentos, commit, revisão) vai para **subagentes**, um por vez quando
houver efeito colateral no lake/app. Você lê os resultados, confere os números de aceite e decide o
próximo passo. Só faça você mesmo: leitura de arquivo, `git status`/`git diff`, `podman ps`,
`curl`/leitura de `/api/health` e comparação de hashes — verificação, não produção.

---

## 0. Estado de partida (não redescubra)

- **HEAD `79747b5`**, tudo da F15 no **working tree** (nada commitado; `main` não foi pushada).
- **Lake em `STOCK_VERSION 4`**: `metrics_stock` com **177.004 linhas / 728 sessões / 271 papéis**
  e o backfill da v4 medido em **110,0 s**. Provas já feitas: `metrics_series`/`underlying`/`term`
  com sha256 **idêntico**; `--date 2026-11-30` 2× = byte do backfill (`efe890777b956329…` em 2026,
  igual nas partições de 2024/2025); `f15_slow_path --all` 46 casos pior **3,80e-13** e
  `close_adj × close_brl` **7,1e-15**; `f15_recalc` **2,49e-14**; `BOVA11 beta_252` **0,9912750**.
- **A imagem do app está VELHA** (build anterior à v4). `/api/health` vai acusar
  `stock_version_mismatch` enquanto não houver rebuild — é o primeiro passo, não um bug novo.
- **`prepare-watch` está parado**; `app` está no ar com a imagem velha; `db` estável.
- `model_version` = **8** (intocado) e nenhum arquivo congelado do contrato §2 foi editado.
- A re-revisão da F15.17 já está escrita (`docs/relatorios/2026-12-01-f15-revisao-2.md`) e o
  veredito dela é **SEM ACHADO ABERTO DE SEVERIDADE ALTA**; ela também listou R1/R2/R5, que foram
  tratados depois (R1 e R5 no código, R2 na ADR-086) — ver §3.
- Documentação **parcialmente** atualizada: contrato, spec, ADR-084, ADR-085, ADR-086 e glossário já
  estão na v4; **faltam AGENTS.md (bullet do gap), PLAN.md (números/aceitação) e o §11 do relatório
  `docs/relatorios/2026-12-01-f15.md` (números ainda da v3)**.

## 1. Proibições (valem para você e para todo subagente)

- Não subir `model_version` (8) nem tocar `metrics_series`/`metrics_underlying`/`metrics_term`.
- Não editar arquivos congelados do contrato §2: `metrics/{pipeline,series,underlying}.py`,
  `store/{metrics,lake}.py`, `derive/` e `ingest/` pré-existentes, `config.yaml`, `frontend/`,
  `backend/pyproject.toml`, `backend/uv.lock`, `Dockerfile`, `compose.yaml`, journal/migrations.
- Não criar `tests/`; não adicionar dependência; nada preditivo em campo/flag/texto
  (`signal_class|premium|acerto|ranking|caro|barato|recomend`).
- **Não sobrescrever `AGENTS.md` nem `README.md` do dono**: o working tree tem uma alteração dele
  (bullet `tailscale serve` no AGENTS, linha do README) que não pode entrar em commit. Ao stagear o
  AGENTS, use o blob do working tree **com a linha do dono revertida para a versão do HEAD**
  (`git hash-object -w` + `git update-index --cacheinfo`), como na sessão anterior.
- Runner é `podman compose`. Nada roda no Python/Node do host.
- **Pare e relate** (não "conserte") se: qualquer sha de `metrics_series/underlying/term` mudar;
  `f15_slow_path --all` passar de 1e-9; `f15_recalc` passar de 1e-6; `beta_252` de BOVA11 sair de
  0,9–1,1; aparecer alteração alheia em arquivo de pacote; ou o backfill passar de 30 min.

## 2. Passos — cada um é um subagente

### Passo 1 — infraestrutura (subagente "infra", pode ser `general`)

Instrua-o a:
1. `podman compose build app` e `podman compose up -d app prepare-watch`.
2. Esperar o health (a 1ª chamada paga o cálculo inteiro; até 30 s) e conferir
   `GET /api/health` → `data.f15.stock_metrics`: `stock_version 4`, `mismatch false`,
   `last_refdate 2026-11-30`, `f15_failures []`; e `last_session 2026-11-30`, `age_sessions 0`.
3. Conferir que `GET /api/t/PETR4/context?sections=price` devolve **200** com
   `data.events_ahead == []` e `data.events_horizon_days` presente (é o R3 fechado).
4. Conferir que a `chain` de um vencimento com série sem spread traz `roundtrip_vol_pts: null`
   **com** `roundtrip_unavailable` nas `flags` da linha, e que uma linha com spread traz número.
5. Relatar os valores exatos (não "ok").

Critério: health com versão 4 e `mismatch false`, e os dois pontos de leitura acima verdadeiros.

### Passo 2 — documentos residuais (subagente "docs")

Arquivos e o que falta:
- `AGENTS.md`, bullet **"`unexplained_gap` anula campo por janela…"**: trocar
  "1–2 papéis em cada um dos outros 22 dias" por **8 sessões com gap: 26/10 com 45 papéis + 7
  sessões com 1 papel cada (2024-08-15, 2024-08-27, 2024-09-03, 2025-02-14, 2025-06-04,
  2026-06-26, 2026-08-19)**; trocar "eram 68 com a flag só no dia" por **68 linhas/23 sessões na v2
  → 52 linhas/8 sessões na v4, com as 16 linhas a mais explicadas pela escala declarada**. No mesmo
  bullet, citar a linha que o pipeline loga (`unexplained_gap: 8 sessões, 1 de mercado`).
- `AGENTS.md`, bullet do estágio 9d: acrescentar que a medição do incremental na v3/v4 é **13,9 s**
  para as 269 linhas da sessão (o "11,7 s" citado é da v1).
- `PLAN.md`: no bloco F15.17 e no critério de aceite, trocar tudo o que diz **v3/112,9 s/`ba78553e…`
  /"23 dias"** pelos números da v4 (**110,0 s**, `efe890777b956329…`, 8 sessões com gap, `flat_window`
  29, `warmup_short` 22.754). Marcar `[x]` em:
  - "revisão independente (F15.17) sem achado aberto de severidade alta" — o parecer
    `2026-12-01-f15-revisao-2.md` diz isso literalmente;
  - os dois critérios que dependem dos smokes **somente depois** do Passo 3, com a contagem medida.
- `docs/relatorios/2026-12-01-f15.md` §11: atualizar §11.1–§11.3 para a **v4** (sha
  `efe890777b956329…`, 110,0 s, `flat_window` 29, `warmup_short` 22.754), preencher **§11.4/§11.5**
  com a evidência real do `prepare` — as duas linhas medidas:
  `proventos  1871 evento(s) declarado(s) · 292 ISIN sem par · 8 rótulo(s) novo(s)` e, no retry,
  `proventos  já coletados hoje (1× por dia de parede)`; explicar **1870 (health/Parquet, antes) ×
  1871 (linha do `prepare`, depois)** como contadores diferentes; anotar que o OI do BDI falhou nas
  duas rodadas por `ReadTimeout` (fonte, não código) e o `stock` saiu "em dia"; registrar o
  **delta pós-revisão** (R1 → v4, R2 → ADR-086, R5 → contagem no dia do gap) e a tabela dos smokes
  com a contagem nova do `mcp_smoke`.
- `docs/relatorios/2026-12-01-f15.md` §11.6 (novo): tabela dos 6 smokes com data, comando, resultado
  e contagem de critérios; e o parecer da re-revisão + delta.

Critério: nenhum número de v3 sobrando nos três arquivos (grep por `112,9`, `ba78553e`,
`122`?/`stock_version 3`, "22 dias", "23 dias"); `git diff --check` limpo.

### Passo 3 — smokes (subagente "smokes")

Ordem obrigatória (o `context_smoke` **sozinho**, ~20 min; se a app reiniciar no meio ele morre):
1. `podman compose run --rm test python scripts/context_smoke.py` — critérios: HTTP 200 +
   envelope + `stock_version` 4 para os **271** papéis, < 3 s cada, ≤ 200 KB, `sections=price` 200
   (caso novo), `sections=foo` e `horizon_days=0` → 400, `XXXX3` → `ticker_not_found`, e
   `iv_vs_rv_fwd` sem janela aberta.
2. `podman compose run --rm test python scripts/mcp_smoke.py` — **medir e reportar a contagem
   nova** (o "62/62" dos docs é velho; agora são 9 tools) e confirmar que o critério de
   `stock_version` compara com o `health` e que o `meta.total` aceita truncamento (R4).
3. `structure_smoke`, `liquid_smoke`, `positions_smoke`, `journal_smoke` — verdes.
Relatar: contagem por smoke, os FAIL (se houver) com a mensagem literal, e o tempo do `context_smoke`.

Critério: todos verdes; se algum falhar, **não** "ajustar" o smoke para passar — traga o texto do
erro e pare para o orquestrador decidir.

### Passo 4 — re-revisão delta (subagente "revisor", read-only)

Mesma postura da re-revisão 2: **não edita código, não roda podman**, só lê. Tarefa: conferir o
**delta pós-`2026-12-01-f15-revisao-2.md`**, isto é, se estes pontos estão fechados e se não
introduziram regressão:
- `STOCK_VERSION 4`: flags de janela decididas **antes** do anulamento por gap (`metrics/stock.py`,
  `_row_for`) — e o número medido (`flat_window` 157 → **29**; `warmup_short` 22.728 → **22.754**);
- R2 documentado (ADR-086 item 2 + contrato §4.2 "indicadores recursivos") — a decisão está escrita,
  com o resíduo `α(1−α)^(n−1)` e os números;
- R5: `f15_slow_path.py` conta o dia do gap (pré-passo por papel), não as linhas contaminadas;
- médio 5 (`earnings_estimated` emitida em `events_ahead`), médio 6 (`roundtrip_unavailable` nas
  `flags` da `ChainRow`), R3 (`events_horizon_days` sempre), R4 (`mcp_smoke` com `total ≥ returned`),
  R7 (glossário: `meta` lista `total/returned/truncated`, sem `rows`/`status`), R8 (PLAN com versão 4);
- nenhuma das proibições violada (congelados, `model_version` 8, `metrics_*` de opções intocados,
  sem `tests/`, sem dependência).
Saída: um **parágrafo/arquivo curto** `docs/relatorios/2026-12-01-f15-revisao-3.md` com veredito
explícito **"sem achado aberto de severidade alta"** (ou o que estiver aberto, com arquivo:linha).

Critério: veredito sem alto aberto. Achado baixo/médio que aparecer: ou é corrigido no mesmo dia
(outro subagente) ou vira ADR — **nunca** some.

### Passo 5 — commit e push (subagente "git")

Instruções:
1. `git status`/`git diff` primeiro; **nada** de `AGENTS.md`/`README.md` do dono no commit.
2. `ruff check src scripts` verde antes de commitar (no container `test`).
3. Commits por pacote verde, na ordem e no padrão do projeto:
   - `F15.10: STOCK_VERSION 4 — flags de janela antes do anulamento por gap; atalho K_d e gap de mercado` —
     `backend/src/b3o/{metrics,store}/stock.py`, `backend/scripts/{f15_slow_path,f15_hash_metrics}.py`;
   - `F15.13-14: context com rv_shock do painel, events_ahead estimado, roundtrip na cadeia, leitura por ticker` —
     `backend/src/b3o/query/service.py`, `backend/src/b3o/api/payloads.py`, `backend/src/b3o/cli.py`;
   - `F15.15: smokes (sections=price, stock_version do health, total pré-corte)` —
     `backend/scripts/{context_smoke,mcp_smoke}.py`;
   - `F15.16: contrato/spec/ADR-084..086/glossario/PLAN e relatorios (v4, revisao 2 e 3)` —
     `docs/**`, `PLAN.md` e o `AGENTS.md` **sem** a linha do dono (hash-object + update-index).
4. `git push origin main` (SSH). Confirmar `git status` limpo exceto as duas linhas do dono e os
   untracked de `data/`/relatórios que não entram (`.gitignore`).

Critério: `git log --oneline -6` com os 4 commits, `origin/main` atualizado, e `git show --stat` de
cada commit **sem** `AGENTS.md` do dono nem arquivo congelado.

## 3. Definition of done (o orquestrador confere, não o subagente)

- [ ] health com `stock_version 4`, `mismatch false`, `f15_failures []`, `last_session 2026-11-30`.
- [ ] `sections=price` 200 com `events_ahead []` + `events_horizon_days`.
- [ ] 6 smokes verdes, com a **contagem nova** do `mcp_smoke` registrada no relatório e no PLAN.
- [ ] `docs/relatorios/2026-12-01-f15-revisao-3.md` com "sem achado aberto de severidade alta".
- [ ] nenhum número de v3 em AGENTS/PLAN/§11 (grep).
- [ ] `push` feito, sem `AGENTS.md`/`README.md` do dono.

Se qualquer critério não fechar, **pare e relate** com o comando, a saída literal e o número que
divergiu — não "conserte" tolerância, número de aceite ou o dado.
