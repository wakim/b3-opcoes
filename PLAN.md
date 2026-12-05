# Plano de execução — Opções B3

Documento de trabalho. A **spec** (`docs/spec.md`) é a fonte da verdade para fórmulas, schema e contratos; este plano é a **ordem de execução**, com tarefas, dependências e critérios de aceitação. **Os critérios de aceitação vivem só aqui** — a spec não os repete.

---

## Como usar

- Cada tarefa tem ID (`F1.4`), estimativa e critério. Marque `[x]` quando **o critério passar**, não quando o código rodar.
- **Nenhum comando oficial roda fora do container.** `podman compose …` é o runner; a seção *Ambiente* tem os atalhos.
- Decisão que aparecer no caminho e não couber na spec: **não pare** — escolha o padrão mais simples e reversível, registre em `docs/decisoes.md` e siga. Revisão periódica, não bloqueante.
- Uma fase só fecha quando todos os critérios da fase passarem. Se um critério falhar, ele vira tarefa da fase — não vira "pendência".
- Tarefa que descobre algo novo sobre o dado: **anote no `AGENTS.md`**. As armadilhas já registradas lá custaram uma sessão cada.
- Nada de UI antes de o número estar certo **e de o sinal provar que serve**. A tentação de "ver bonito" é o que produz gráfico de dado errado.
- As estimativas são de trabalho focado. Conte com **2–3×** no calendário.
- **Diretiva do dono (22/11/2026): o projeto não tem suíte de testes.** Onde este plano fala em `pytest`, "teste automatizado", "teste de contrato" ou "pytest verde", vale a **validação no dado real** (rodar o comando, conferir 1 número à mão por caminho independente, comparar com medição já registrada no `AGENTS.md`). `tests/` foi removido e `pytest` saiu das dependências — ver ADR-019.

---

## Estado atual

| Item | Situação |
|---|---|
| Planejamento | spec v0.7, arquitetura, mockups (mobile e desktop), glossário, direção visual, log de decisões (ADR-001…068) |
| Código | **F0 completo e aceito** (fetch+validação, lake parquet 2024–2026, legs+eventos, curva por sessão, calendário CVM, OI, liquidez, `prepare`/`health`/`rates`). **F1 aceito com ressalvas** — `model_version=2`, 722 sessões / 7,77 M séries (ADR-018/020/021). **F1b: o portão NÃO PASSA** e o dono ratificou a Opção 1 — parar no portão (ADR-023); parecer independente APROVADO. **F2 descritivo entregue e aceito** (ADR-024): `b3o screen` grava `data/out/screen-<data>.md` com os 289 papéis do universo (163 `ok` + 126 excluídos com motivo em 19/11), sem classe de sinal. **F3 entregue** (ADR-025/026/027): `b3o.api:app` sobe HTTP + MCP em `/mcp` com `health`, `screen`, `underlying`, `chain`, `series`, `events`, envelope `as_of_session`/`model_version`, `max_rows` 20/60 e teto de 200 KB. **F4 entregue** (ADR-028): `structure_eval` descritivo (payoff, breakevens, perda/ganho máximo, capital comprometido, gregas e 45 cenários) puro em `derive/structure.py` + `QueryService.structure_eval`, exposto em `POST /api/structure`, tool `structure_eval` e `b3o struct`; nada é gravado e `model_version` segue 2. **F5 entregue e aceito**: PWA (Hoje, Ticker, Série, Aprender, builder de estrutura, liquidez) servido pelo FastAPI, instalado no celular via `tailscale serve` 8443 (só tailnet) e offline pelo service worker. **F6 implementado e validado** (ADR-041/045): journal PostgreSQL append-only, carteira com marcação EOD, P&L, gregas, alertas e payoff; aceitação no uso real (ADR-047). **F7 implementado e validado** (ADR-042): Diário de decisões com previsão estruturada, avaliação automática no lote EOD e calibração pessoal; aceitação no uso real (ADR-047). **F8 entregue e aceita** (ADR-043/044/046/047): interface em shadcn + Tailwind, CSS global reduzido a tokens, base e as exceções da ADR-046; avaliação manual do dono aprovada em 25/11/2026. **F11/F12 entregues em 29/11/2026** (ADR-060…067): sensibilidade da IV ao forward, dividendo implícito por vencimento, IV no padrão dos sites, convenções no glossário e na ficha de métrica, `iv_atm_30cd` de comparação, cache do `/api/health` aquecido no startup; **modelo 7** no lake inteiro (ADR-065: desconto com taxa DI efetiva; ADR-066: teto de carry do forward +6% a.a.). |
| Retomar em | **F8 aceita; começar a usar F6/F7 (ADR-047).** (1) **Diário todo pregão**: uma decisão real por sessão na app da 8083/8443 (inclusive "não entrei"), com previsão estruturada quando houver tese — a aceitação F7 conta 30 sessões consecutivas e ≥ 10 previsões avaliadas pelo lote. (2) **Duas posições reais** registradas na Carteira na data da execução, e o P&L conferido com o extrato da corretora (F6.6). A F9 está implementada, com validação final pendente; defeito achado no uso vira correção pontual. |
| Novo pedido | **F9 — níveis de linguagem Expert/Leigo**, pedido do dono em 24/11/2026. Implementação concluída; validação final em 28/11/2026: 6/7 critérios aceitos, falta a prova offline no aparelho. É apresentação, não altera dado, cálculo ou a aceitação de uso de F6/F7. |
| Benchmark externo | **F10 — aderência numérica às referências de mercado**, pedido do dono em 25/11/2026 e revisado em 26/11: cobrir **todas** as métricas de mercado e corrigir o algoritmo interno quando a divergência for bug reproduzido, não mera diferença de metodologia. Capturas P3/P4/P5 e o JSON intermediário P6/P7 foram executados para 25/11; **P6-B fechado e commitado em `8b2a07c`**, com output novo `data/out/benchmark-2026-11-25-p6b-stale.json` (modelo 2). A correção do gamma foi reproduzida em **32/32** séries B3Lab; a config subiu para `model_version=3` e o **backfill integral terminou com exit 0 em 26/11** (`data/out/f10-model3-backfill-20261126-run1.json`): 725 sessões, 7.800.617 séries + 117.341 underlyings, todo modelo 3, contagens pré/pós idênticas e rank/z conferidos com diferença 0 em PETR4/VALE3/BBAS3. A **4B está fechada** (commit `c8dfbe9`) e a **4C documental está fechada** (registry `data/out/f10-reuse-registry-2026-11-25-run4.json`, `f10-gap-register-2026-11-25-run4.md` e provas `-run4`). A **4A fechou em 27/11/2026** e o **gate de saúde está verde**: um único `prepare` (exit 0, sem retry, COTAHIST 304) trouxe o OI de 26/11 (37.906 séries), com `last_error=null`, `oi_unavailable=false` e `age_sessions=0` — 10 critérios PASS. **P6/P7 rodou em r2** (`data/out/benchmark-2026-11-25-model3-r2.json`, SHA-256 `60334C530D6B2B06A65D8AA2154C76BCE7A1474A0B3E56419DF567495AD00636`), preservando o output antigo `data/out/benchmark-2026-11-25-model3.json` (SHA-256 `EDE9F99A2A422C15E7621B77143A90B08BD05002178AFDB4DFFB4D858079DBAE`). **F10.6 auditado/conforme** (`data/out/benchmark-2026-11-25.md`, SHA-256 `5B303231DBEFB4B2109BBA6786A3BA436FD78411634585668CD589E5A9096AB4`; manifesto `data/out/benchmark-2026-11-25-f10.6-manifest.json`). **F10 encerrado como descritivo em 27/11/2026** (decisão do dono): aceite formal **0/9** — nenhum checkbox da Aceitação F10 marcado, nenhuma tolerância criada retroativamente e critério 1 pendente por tolerâncias não declaradas. **F10.7 não iniciado**. Fontes: OBM, opcoes.net.br e B3Lab. **Depois do F10 (29/11/2026, F11):** a investigação das divergências achou um erro nosso — DF com taxa efetiva tratada como contínua (ADR-065, modelo 6) — e, com a correção, a `iv_site_pct` reproduz o OBM perto do dinheiro (mediana 0,120 ponto; VALE3 0,044, BOVA11 0,070). As capturas de 25 e 27/11 são de modelos antigos (≤ 4); qualquer aceite F10 exige captura nova no modelo 7 (ADR-056). |
| Dados baixados | COTAHIST 2024–2026 (727 sessões no total, última 2026-11-27; métricas no modelo 7), OI (14 datas), curva DI (726 sessões; última: 278 nós `b3_reference`), CVM ITR/DFP/FCA 2025+2026 |
| Ambiente | Podman 6.1.4 com `podman compose` (provider docker-compose v5.8); Python 3.15 e `node:26-slim` no container (ADR-011); bind `C:\` ↔ container verificado; repositório em `github.com/wakim/b3-opcoes` (SSH, ADR-016) |
| Pasta | `C:\Users\wakim\Projects\b3-opcoes` (git local, `origin` = GitHub) |

**Stack decidida:** backend Python (uv) + Parquet/DuckDB · MCP montado no FastAPI · frontend **Vite + React + TypeScript + TanStack Router/Query** (SPA pura), build em container Node, servido pelo FastAPI. **Tudo em container** (`compose.yaml`, spec §4.1); o runner no host é `podman compose`.

---

## Princípios de trabalho

1. **Validar contra o dado, não contra a intuição.** Toda dúvida sobre campo, layout ou ordenação se resolve lendo o arquivo.
2. **Determinístico no Python, julgamento no agente, decisão no humano.** Nenhum número sai de um LLM.
3. **EOD é o dado; live não existe na v1.**
4. **Uma fonte de consulta.** MCP e HTTP chamam o mesmo `QueryService`.
5. **Nenhuma métrica sem verbete.** Se entra na tela, entra no glossário.
6. **Falha explícita, nunca dado parcial.** Erro com código e dica; `null` com flag; nunca zero silencioso.
7. **Provar o sinal antes de construir em cima dele.** Há 3 anos de histórico: o backtest vem antes da UI.
8. **Validação no dado real.** O projeto **não tem suíte de testes** (ADR-019): cada fórmula é conferida à mão por um caminho independente (fonte citada ou propriedade matemática) e a medição fica registrada no `AGENTS.md`.

---

## Marcos (o que você consegue fazer ao final de cada um)

| Marco | Capacidade |
|---|---|
| **M0** | "sei quantos pregões, séries e papéis líquidos existem, e consigo provar que a conta está certa" |
| **M1** | "a IV de call e put europeias no mesmo strike bate dentro de 1 vol point, e a da PETR4 é coerente com uma referência externa" |
| **M2** | "sei, com 3 anos de dado, se `premium_rich` antecipa RV abaixo da IV" — **portão** |
| **M3** | "rodo `b3o screen`/`b3o health` e pergunto ao agente o que o dado diz sobre PETR4 — números auditáveis, sem alegação de edge" |
| **M4** | "avalio uma estrutura com payoff, breakeven e perda máxima" |
| **M5** | "abro o painel no celular, instalado, via HTTPS" |
| **M6** | "vejo minha posição, o P&L e se a tese se realizou" |
| **M7** | "seis semanas depois, sei se as minhas decisões acertaram" |
| **M8** | "sei quanta métrica a sessão tem, de onde veio o forward, quanto custa a estrutura e se as pernas existem — e o motor mede P&L descritivo sem escolher regra" |

---

# F0 — Ingestão e verdade do dado

**Objetivo:** o lake existe, é reprodutível, e sabemos exatamente o que tem dentro — inclusive **quanto dele é líquido**.
**Estimativa:** 2,5 sessões · **Depende de:** nada

| ID | Tarefa | Est. |
|---|---|---|
| F0.0 | `git init` + `.gitignore` (data, .venv, __pycache__, *.db) + primeiro commit dos docs | 15 min |
| F0.1 | Esqueleto `uv`: `pyproject.toml` (**com `uv.lock` versionado**), `backend/src/b3o/`, `config.yaml`, `data/.gitkeep`, `pytest` + `tests/` (removidos no ADR-019) | 30 min |
| F0.1b | **Stack em container:** `compose.yaml` (spec §4.1) + `Dockerfile` multi-stage (`runtime` sem deps de dev, `dev` com elas, estágio `node` para o futuro `web/dist`), serviços `app`/`test`/`dev`/`prepare`/`prepare-watch`, `./data:/data`, volumes nomeados; `podman compose config` válido e `podman compose run --rm test pytest` rodando | 2 h |
| F0.2 | `fetch.py`: download condicional (`ETag` / `If-Modified-Since` → 304), retry, timeout, cache em `data/raw/` | 1 h |
| F0.3 | `parse.py`: COTAHIST streaming, latin-1, 245 bytes, filtro de mercados (010/020/070/080/012/013), preços em centavos | 2 h |
| F0.4 | `validate.py`: trailer `99`, contagem de linhas, largura, campos numéricos | 1 h |
| F0.5 | `store.py`: Parquet particionado por `year`; **o ano corrente é reconstruído inteiro a cada `prepare`** (escrita atômica `tmp/` → `os.replace`); `ingest_state` | 1 h |
| F0.6 | `legs.py`: leg por `(ticker, maturity)` + `strike`/`strike_adj_ind`/`distribution_id`; **classificação do ajuste pela assinatura entre strikes** (Δ constante = provento, razão constante = escala, só mudanças contíguas; spec §6.6); flag `leg_ambiguity` | 2 h |
| F0.7 | estilo da opção (nome resumido: `PETRE` × `PETR`) e `FATCOT` por série, no próprio parser | 30 min |
| F0.8 | `open_interest.py`: arquivo regulatório (10 dias), join por `(refdate, ticker)`, nullable | 1.5 h |
| F0.9 | `rates.py`: curva DI (taxas referenciais → fallback DI1 → fallback Selic), `rate_source` | 1.5 h |
| F0.10 | `earnings.py`: índices ITR/DFP + FCA da CVM → `core.earnings` (`actual` histórico + `estimated` futuro; spec §6.14) | 2 h |
| F0.11 | **Relatório de liquidez:** por papel, quantos dias têm ≥ 5 strikes líquidos entre 20Δ e 80Δ (aprox. por moneyness) e ≥ 2 vencimentos líquidos | 1 h |
| F0.12 | CLI `b3o prepare` e `b3o health` | 1 h |
| F0.13 | Testes: golden file do parser (10 linhas reais), trailer, strike right-aligned, estilo pelo nome, classificação de ajuste com LOGG (provento grande), SBSP (desdobramento) e SIMH (grupamento) | 1 h |

**Aceitação F0** — parecer da revisão independente de 22/11/2026 (cada item com a evidência no `out/relatorio-sessao.md`)
- [x] `podman compose config` válido e a imagem constrói do zero (sem cache) em < 5 min — **69,4 s**
- [x] `prepare` e `pytest` rodam **só** por `podman compose`; nenhum passo documentado exige Python/Node no host — (o `pytest` foi depois revogado: ADR-019)
- [x] rodar `podman compose run --rm prepare` duas vezes seguidas produz o mesmo lake (idempotência) e a segunda roda mais rápido (304) — **170,0 s, 304, sha do parquet idêntico**
- [x] contagem de linhas por `refdate` bate com um `GROUP BY` independente feito direto no TXT — **221 datas, 3.537.186 linhas, 0 divergência**
- [x] trailer confere; nenhuma linha de largura errada passa — **trailer 3.570.794; a linha de 246 B é pulada e contada** (a convenção do trailer muda em 2024, medido)
- [x] **legs conferidas à mão em 5 tickers com ajuste conhecido** (ex.: `ABEVX131`: 12,04 → 12,00 → 11,94), incluindo **SBSP 29/04/2026 (×0,2)** e **SIMH 18/02/2026 (×2)**, que **não** aparecem em `dividends_implied`, e **LOGG 06/2026 (R$ 2,86)**, que aparece — **SBSP factor 0,2000043 / SIMH 2,0 / LOGG Δ286 ¢; escala não vira dividendo**
- [x] estilo das opções bate com o medido no `AGENTS.md` (puts 100% europeias; calls ~66/34 por série) — **puts 107.990 E / 0 A; calls 57,6% A — o 66/34 do texto era erro, corrigido no AGENTS**
- [x] OI e curva DI presentes **ou** flag explícita (`oi_unavailable`, `rate_source`) — **10 datas de OI; 722 sessões com curva (1 PRE + 721 Selic plana)**
- [x] relatório de liquidez define o **universo real** (número de papéis) e entra no `AGENTS.md` — **289 papéis, 15 com grade líquida**
- [x] `core.earnings` cobre todos os papéis do universo líquido; datas `actual` de 2025 conferidas à mão em 3 papéis (RI da empresa); `estimated` de 2026 conferida contra a data que de fato saiu — **13/15 (os 2 são ETF); VALE3 24/04, ITUB4 08/05, PETR4 12/05 de 2025 conferidos; `estimated` de 2026 é só de 2027 e não é conferível (o actual substitui)**
- [x] `pytest` verde — **critério revogado pelo dono em 22/11 (ADR-019: sem suíte); na data da revisão eram 523 verdes**
- [x] `health` mostra: última sessão, idade, contagem por data, fontes, último erro — **20 campos, idade contra a sessão esperada (D-1), 165 gaps inexplicados**

**Entregável:** `b3o prepare` roda de ponta a ponta, `health` responde e sabemos o tamanho do universo útil.

---

# F1 — Derivadas essenciais

**Objetivo:** só o necessário para o sinal: forward, IV, gregas, ATM 30d, RV, VRP, z, skew.
**Estimativa:** 2,5 sessões · **Depende de:** F0

| ID | Tarefa | Est. |
|---|---|---|
| F1.1 | `conventions.py`: T em dias úteis/252, `DF`, interpolação log-DF, arredondamento só na serialização | 30 min |
| F1.2 | `forward.py`: paridade OTM, **preferindo pares europeus**; crossing strike + fallback OLS | 2 h |
| F1.3 | `iv.py`: Black-76 + Brent vetorizado (numpy), limites e falhas | 2 h |
| F1.4 | `greeks.py`: Δ/Γ/Θ/ν/ρ em unidade interpretável (`theta_brl`, `theta_pct`, `vega_brl`) | 1 h |
| F1.5 | `atm.py`: ATM por vencimento em variância total + interpolação para 30d | 1.5 h |
| F1.6 | `realized.py`: Yang-Zhang 20/30/60; exclusão de gap de provento; ajuste por `corporate_events` | 2 h |
| F1.7 | `vrp.py`: VRP, z-score 252, IV rank/percentil | 1 h |
| F1.8 | `skew.py`: RR25, BFLY25, `sparse_chain` | 1 h |
| F1.9 | `dist.py`: expected move e dividendo implícito (**sem RND/PoP**) | 1 h |
| F1.10 | `checks.py`: butterfly ≥ −tol, calendário, monotonicidade | 1 h |
| F1.11 | Testes: Black-76 contra valores de referência, paridade, inversão IV→preço→IV, Yang-Zhang em série sintética | 1 h |
| F1.12 | **Validação de IV sem fonte paga:** (a) call europeia × put europeia no mesmo strike/vencimento; (b) PETR4 contra o sandbox gratuito da brapi (sem token), convertendo a convenção de tempo | 1.5 h |

**Aceitação F1** — parecer da revisão independente de 23/11/2026 (`docs/relatorios/2026-11-23-revisao-f1.md`); ratificações em `docs/decisoes.md` (ADR-018, 019, 020, 021). Recálculo inteiro em `model_version=2`: 722 sessões, 7.767.407 séries, idempotente (sha estável).

- [x] pares call E × put E, mesmo strike e vencimento, ATM ±10%, com negócio nas duas — **ratificado como evidência descritiva, não gate (ADR-018)**: n/mediana/P90 em 19/11, 13/11, 15/10 = 137/1,137/4,459 · 166/0,966/5,713 · 181/1,789/12,117 vol points. O alvo original (≤0,5/≤1,5) é fisicamente inatingível com tick de 1 ¢; a par da camada líquida (book+spread≤5%) tem n≈0–21 e não serve de gate. O que o critério quer provar é provado pela conferência à mão: 125 IVs PETR4 por bissecção própria, max `1,97e−14` em fração, forward idêntico ao gravado.
- [x] PETR4 vs brapi — **N/A (P-J)**: `brapi.dev/api/v2/options/PETR4` devolve 401 sem token, confirmado em 23/11; nenhuma referência inventada.
- [x] forward OTM-only vs ITM-only ≤ 0,5% do spot — Δ **0,141%** do spot (19/11, vencimento 19/11). Nos outros 3 vencimentos medidos não houve ITM válido.
- [x] `r ± 100 bp` → `max|ΔIV| < 0,25` — **0,199** na banda validada `|ln(K/F)| ≤ 0,10` (n=68; em `|K−F|/F ≤ 5%` é 0,053, n=34). O medidor oficial também reporta o bruto 7,196, dominado por opções a 67–82% de moneyness, fora do domínio usado pelo smile.
- [x] ATM 30d sem salto > 2 vol points em dia de rolagem — **reclassificado como informativo (ADR-021)**: 7 saltos em dias de rolagem em 2026 (max +4,78 em 22/07); 26 saltos se contados todos os dias. Ruído de preço de fechamento, não erro de interpolação.
- [x] RR25 da PETR4 negativo em ≥ 80% dos dias — **reclassificado como informativo (ADR-021)**: 72/143 = **50,3%**, mediana −0,007 em 2026; em 19/11 = −1,60. O sinal existe no dia, não é persistente no fechamento.
- [x] nenhuma série marcada `inconsistent` entra no **skew/butterfly** — reescrito de "entra no smile" para refletir o ADR-020: a flag fica no ATM (que precisa dos dois vizinhos de F) e sai só do skew. 1.408/14.000 séries em 19/11.
- [x] `pytest` verde — revogado em 22/11 (ADR-019); substituído por validação no dado real e `ruff check src` limpo.

**Entregável:** `b3o metrics --date 2026-11-19` grava `metrics_underlying` e `metrics_series`; `b3o metrics --backfill` recalcula 2024–2026.

---

# F1b — Backtest do sinal (portão)

**Objetivo:** responder, antes de qualquer UI, se as classes de sinal têm valor.
**Estimativa:** 1 sessão · **Depende de:** F1

| ID | Tarefa | Est. |
|---|---|---|
| F1b.1 | `backtest.py`: para cada `(papel, data)` com classe ≠ `none`, medir RV realizada nos 20 dias seguintes vs IV ATM 30d na data (spec §6.13) | 2 h |
| F1b.2 | Mesmo cálculo para `none` (base de comparação) e por papel | 1 h |
| F1b.3 | Relatório: n, taxa de acerto, mediana de `iv − rv_fwd`, pior caso, por classe | 1 h |

**Aceitação F1b**
- [x] sem look-ahead: permutação do `rv_fwd20` muda o resultado (rich 42,3%→66,1%, seed 987654321); z recalculado por fora bate exato em 3 papéis × 3 datas e não vaza futuro — parecer `docs/relatorios/2026-11-23-validacao-f1b.md` (APROVADO)
- [x] relatório gerado para 2024–2026, por classe e por papel — `data/out/backtest.md` (6.773 obs, 37 papéis); reproduzido por fora com diferença 0
- [x] **decisão registrada no `AGENTS.md`**: o sinal **NÃO PASSA** (rich 42,3% / cheap 49,8%, ambos abaixo da base `none`). Dono ratificou **Opção 1 — PARAR no portão** (ADR-023, 23/11/2026). **F2 em diante suspenso**: nenhum funil/ranking construído sobre o sinal falsificado; produto pode seguir como painel descritivo sem alegação preditiva.

**Entregável:** `b3o backtest` e `out/backtest.md`.

> **Portão (23/11/2026):** o sinal de reversão do VRP não passa neste dado (acerto abaixo da base incondicional no período completo; a margem negativa do `premium_rich` vem do choque real de mercado de 2026-10-26 — leitura corrigida no ADR-034). **F2+ não começa** sem o dono repensar a tese (estudo de momentum fora da amostra, pré-registrado às cegas) ou redefinir o produto como descritivo. Ver ADR-023 e a seção "Portão F1b" do `AGENTS.md`.

---

# F2 — Painel descritivo

> **Redefinido em 23/11/2026 (ADR-023 Opção 1 + ADR-024).** O funil preditivo original está **suspenso** e fica registrado abaixo, sem execução. O F2 passa a ser um **painel descritivo**: mostra o que o dado diz (IV, RV, VRP, z, skew, liquidez, próximo resultado) **sem classe de sinal, sem taxa de acerto e sem ranking preditivo**.

**Objetivo:** do universo líquido para uma leitura diária completa, com motivo de inclusão/exclusão — descritiva, auditável, sem alegação de previsão.
**Estimativa:** 1 sessão · **Depende de:** F1 (F1b não é mais pré-requisito do descritivo, mas segue como registro do portão)

| ID | Tarefa | Est. |
|---|---|---|
| F2d.1 | `QueryService.screen(date=None, max_rows=None)` — uma linha por papel do universo líquido, só leitura sobre `metrics_underlying`/`metrics_series` + liquidez + earnings; papel excluído traz o **motivo** (`no_options`, `no_metrics`, `no_rates`, `sparse_chain`, …) | 2 h |
| F2d.2 | Qualidade da grade por papel: nº de séries líquidas no dia, vencimentos com cadeia, flags agregadas (sem transformar em nota) | 1 h |
| F2d.3 | `b3o screen --date AAAA-MM-DD [--max-rows N]`: imprime a tabela (uma tela) e grava `data/out/screen-AAAA-MM-DD.md` (P-T) com a tabela + ficha por papel (spot, ATM, RV, VRP, z, skew, exp. move, liquidez, próximo resultado `actual`/`estimated`, flags) | 2 h |
| F2d.4 | Revisão manual de uma semana de relatórios + 1 número conferido à mão por caminho independente (ex.: `iv_atm_30d` de PETR4 em 19/11) | 1 h |

**Aceitação F2 (descritivo)** — parecer independente em `docs/relatorios/2026-11-23-revisao-f2.md` (APROVADO COM RESSALVAS; ressalvas corrigidas e reconfirmadas).
- [x] todo papel do universo líquido aparece: com métricas, ou excluído com motivo explícito — **19/11: 289 = 163 `ok` + 124 `no_options` + 2 `no_trade`** (HBCR11, VXXV11); 9 papéis com métrica fora do universo listados no relatório
- [x] cada linha traz IV ATM 30d, IV rank/percentil, RV20/30/60, VRP, z, RR25, BFLY25, exp. move, `days_to_liquidate`, nº de séries líquidas e próximo resultado (`actual` = confirmado, `estimated` = previsto) — tabela de 21 colunas; ausência vira `—`
- [x] **nenhuma** coluna, rótulo ou ordenação sugere previsão; `signal_class` e taxa histórica de acerto **não aparecem** na tela nem no relatório — `grep` de `signal_class|premium|acerto|ranking|caro|barato` = **0**; ordem alfabética declarada como neutra
- [x] revisão manual de uma semana de relatórios sem absurdo — 13, 16, 17, 18 e 19/11 (`ok` 156/163/163/160/163) varridos por script independente: **0** IV negativa, rank/pct fora de 0–100, NaN ou linha ilegível
- [x] 1 número conferido à mão por caminho independente e registrado no `AGENTS.md` — PETR4 19/11: `iv_atm_30d` **31,43%**, `spot` **R$ 42,67**, **88/782** séries, **25** vencimentos; medianas IV **31,43** (n=35) e VRP **−30,66** (n=35); BOVA11 96/885/26 e VALE3 68/601/23

**Entregável:** `b3o screen --date X` imprime a tabela descritiva e escreve `data/out/screen-X.md`.

<details>
<summary>F2 original (suspenso pelo ADR-023 — registro, não executar)</summary>

**Objetivo:** do universo líquido para um ranking curto, com motivo.

| ID | Tarefa | Est. |
|---|---|---|
| F2.1 | liquidez de papel e de série + `days_to_liquidate` | 1 h |
| F2.2 | classes de sinal (`premium_rich`, `premium_cheap`, `skew_anomaly`, `event_pressure`) | 1 h |
| F2.3 | ranking com **componentes** (sem score opaco), incluindo papéis sem sinal | 1 h |
| F2.4 | `b3o screen` + briefing Markdown por papel, com **resultado próximo** (`core.earnings`, real ou previsto) e taxa histórica da classe (F1b) | 1.5 h |

**Aceitação F2 (original)**
- [ ] todo papel do universo líquido aparece: com classe, ou `none`, ou excluído com motivo
- [ ] número de papéis com classe ≠ `none` por dia é **consistente com a frequência medida no F1b** (sem meta fixa)
- [ ] cada linha traz IV ATM, rank, VRP, z, RR, exp. move e próximo resultado
- [ ] revisão manual de uma semana de briefings sem absurdo (strike incoerente, IV negativa, papel trocado)

**Entregável:** `b3o screen --date X` imprime o ranking e escreve `out/screen-X.md`.

</details>

---

# F3 — MCP mínimo (painel descritivo)

> **Reescrito em 23/11/2026 (ADR-023/024/026/027).** O F3 original aceitava "vale vender put em PETR4?" com taxa histórica da classe — alegação que o portão falsificou. O F3 entregue expõe **leitura descritiva**: o que o dado diz, sem classe de sinal, nota, taxa de acerto ou recomendação. A aceitação original fica preservada em bloco suspenso.

**Objetivo:** o agente consome o painel descritivo e as leituras do lake **antes** de existir tela, com números calculados em Python e falha explícita.
**Estimativa:** 0,5 sessão · **Depende de:** F2 (F1b não é mais pré-requisito do descritivo, mas segue como registro do portão)

| ID | Tarefa | Est. |
|---|---|---|
| F3.0 | `health` honesto: `model_version` vem das tabelas derivadas (`2`), `ingest_model_version` separado, `model_version_mismatch`/`source`/`note` | 30 min |
| F3.1 | FastAPI (`b3o.api:app`) + MCP Streamable HTTP em `/mcp`, uma `QueryService` no lifespan, envelope (`as_of_session`/`model_version`), `max_rows` 20/60 e teto de 200 KB; rotas `health`, `screen`, `underlying`, `chain`, `series`, `events` | 2 h |
| F3.2 | Leituras novas na `QueryService` (`underlying`, `chain`, `series`, `events`) com dataclasses `frozen, slots`; vínculo por ISIN, unidades na borda | 2 h |
| F3.3 | Cliente MCP de fumaça (`backend/scripts/mcp_smoke.py`) + prova MCP×HTTP e a pergunta de aceitação descritiva | 1 h |

**Aceitação F3** — parecer independente em `docs/relatorios/2026-11-23-revisao-f3.md`.
- [x] `podman compose config` válido; `up -d app` sobe e `/api/health` traz `as_of_session` e **`model_version` 2** (o `ingest_state` em 1 aparece como `ingest_model_version`, com `mismatch: true`) — a prova rodou em `127.0.0.1:8081` (`B3_APP_PORT`) porque 8080 está ocupado por outro projeto local; a app dentro do container é `:8080`
- [x] `tools/list` mostra `health`, `screen`, `underlying`, `chain`, `series`, `events`, cada uma com "use quando / não use para" e **sem** termo preditivo
- [x] `screen` de 19/11 devolve **289/163/126** (`no_trade` 2, `no_options` 124), IV mediana **31,43** (n=35), VRP **−30,66** (n=35); mesmo JSON no HTTP; `meta` declara `total=289`, `returned=20`, `truncated=true`
- [x] `underlying PETR4` em 19/11: spot **42,67**, `iv_atm_30d` **31,43**, **88/782** séries, **25** vencimentos; `chain` respeita `delta_range`/`liquidity` e devolve ≤ 60 linhas; `events` traz o próximo resultado com `actual`/`estimated`
- [x] ticker inválido → `{"error":{"code":"ticker_not_found",...}}`; data sem sessão → `no_session` + dica; **nenhum** traceback no corpo
- [x] nenhuma lista > 60 linhas; o teto de 200 KB trunca com `truncated: true` (3.000 linhas sintéticas → 2.562 devolvidas, 199.957 bytes)
- [x] `grep -i` de `signal_class|premium|acerto|ranking|caro|barato|recomend` nas respostas = **0**
- [x] pergunta de aceitação respondida de forma descritiva, sem edge, citando campos reais (IV ATM 30d, RV30, VRP/z, RR25, liquidez, próximo resultado) e dizendo que o sinal não foi validado (ADR-023)
- [x] `ruff check src` limpo; `b3o health`, `b3o screen --date 2026-11-19` e `b3o metrics --date 2026-11-19` continuam funcionando; nenhuma fórmula mudou e `model_version` segue **2**
- [x] `uv.lock` regerado no container e commitado; build do zero e `podman compose up -d app` funcionam

**Entregável:** `podman compose up -d app` sobe HTTP + `/mcp`; `backend/scripts/mcp_smoke.py` prova o contrato no dado real.

<details>
<summary>F3 original (suspenso pelo ADR-023/024 — registro, não executar)</summary>

**Objetivo:** o agente já consome o funil, antes de existir tela.
**Estimativa:** 0,5 sessão · **Depende de:** F2

| ID | Tarefa | Est. |
|---|---|---|
| F3.1 | FastAPI mínimo com MCP Streamable HTTP montado em `/mcp` (`127.0.0.1:8080`), sobre `QueryService` | 1.5 h |
| F3.2 | tools `health`, `screen`, `underlying`, `chain`, `series`, `events`, `signal_backtest` com descrição "use quando / não use para", `max_rows`, teto de 200 KB | 1.5 h |
| F3.3 | teste de contrato: MCP e HTTP devolvem o mesmo número | 30 min |

**Aceitação F3 (original)**
- [ ] agente conectado responde "vale vender put em PETR4?" citando campos que existem nos retornos e a taxa histórica da classe
- [ ] nenhuma tool devolve > 60 linhas
- [ ] erro sempre no formato `{error:{code,message,hint}}`

</details>


---

# F4 — Estruturas

**Objetivo:** avaliar **a estrutura que o usuário especificou** (payoff, breakevens, prêmio líquido, perda/ganho máximo, capital comprometido, gregas e cenários) — descritivo, sem sugestão, comparação, ordenação, margem ou probabilidade (ADR-023/024/028).
**Estimativa:** 1 sessão · **Depende de:** F3

| ID | Tarefa | Est. |
|---|---|---|
| F4.1 | `derive/structure.py` puro: payoff, breakevens, prêmio líquido (débito/crédito), gregas agregadas, faixa `mid ± ½ spread` | 2 h |
| F4.2 | cenários spot × IV × dias dentro do `structure_eval` (45 pontos, Black-76, `T'=0` intrínseco) | 1 h |
| F4.3 | perda máxima e capital comprometido (**sem margem**) no cálculo puro | 30 min |
| F4.4 | `POST /api/structure` + tool `structure_eval` + `b3o struct` sobre o mesmo payload | 30 min |
| F4.5 | Prova no dado real: 5 estruturas conferidas à mão + `structure_smoke.py` (sem `tests/`) | 30 min |

**Aceitação F4 (onda J)** — contrato `docs/contratos/onda-j.md`; parecer independente em `docs/relatorios/2026-11-23-revisao-f4.md`.

- [x] payoff, breakeven e prêmio líquido conferem à mão em 5 estruturas de PETR4 em 19/11 — **coberta** 4109 / [41,09] / −268,70 · 158,00 · 207,00; **put caixa** −72 / [40,19] / −178,70 · 72 · 72; **trava alta** 35 / [42,76] / −35 · −9 · 40; **trava baixa** 99 / [42,42] / 151 · −25 · −99; **straddle** 315 / [40,01; 46,31] / 160,70 · −266 · 62,70; conferência por caminho independente (`data/out/f4-conferencia.py`, DuckDB direto + aritmética própria) e recalculo do revisor
- [x] perda máxima correta em risco limitado; **call vendida nua → `max_loss_brl: null` + `unbounded_loss`**; `capital` abaixo do comprometido → `capital_over: true`; `capital_committed_brl` = 4109 / 4019 / 35 / 99 / 315 nas 4 de risco definido (+ coberta)
- [x] `POST /api/structure`, tool `structure_eval` e `b3o struct --json` devolvem **o mesmo JSON** nas 6 estruturas — `structure_smoke.py` **93/93 PASS** no dado real
- [x] cenários ≤ 60 pontos (45), `(S, 0, 0)` ≈ P&L 0, `T'=0` = intrínseco (27/11 com 7 dias → −86,00 = intrínseco 0 − prêmio 0,86), perna sem IV → `scenarios_unavailable` com payoff presente
- [x] erros `bad_legs`/`bad_request`/`underlying_mismatch`/`maturity_mismatch` (400), `ticker_not_found`/`no_session`/`metrics_missing` (404), sempre `{error:{code,message,hint}}` e sem traceback
- [x] nenhuma lista > 60 linhas (pernas, payoff e cenários; `legs` acima de 60 → `bad_legs`); maior resposta real **6.644 bytes** (teto de 200 KB respeitado); `grep` preditivo = **0** (o nome de campo `net_premium_brl` é a única ocorrência de "premium", declarada no contrato §8)
- [x] `ruff check src` limpo; `b3o health`/`screen`/`metrics` intactos; `model_version` segue **2**; `git diff` de `metrics/`/`ingest/`/`store/`/`derive/` existente = vazio; `uv.lock` intacto
- [x] `POST /api/structure` é cálculo, não gravação: nenhum arquivo do lake é criado/alterado (F6 é que grava)

**Entregável:** `b3o struct --underlying PETR4 --leg "option:PETRL44:short:100" --leg "stock:PETR4:long:100"` (e `POST /api/structure` + tool `structure_eval`).

---

# F5 — API + PWA

**Objetivo:** o painel no celular, instalado, via HTTPS.
**Estimativa:** 4 sessões · **Depende de:** F4

**Design:** a UI é construída **com** o **unslop** (skill em `~/.config/opencode/skills/unslop`, `github.com/heydamir/unslop`, CC BY 4.0), não "unslopada" depois. A direção aprovada (`docs/direcao.md`, A · Bancada fria) é o contrato: componente que não segue a direção está errado, não "com outro gosto". Os 9 passes entram na construção de cada tela, com auditoria e checklist no fim de cada uma.

| ID | Tarefa | Est. |
|---|---|---|
| F5.0 | Scaffold `frontend/`: **Vite + React + TS + TanStack Router (file-based) + TanStack Query + Tailwind v4**; serviços `web` (build one-shot) e `web-dev` (Vite) no compose | 1.5 h |
| F5.1 | FastAPI: `/api/health`, gzip, cache HTTP, `X-App-Token` nas escritas, estático de `frontend/dist` | 1.5 h |
| F5.2 | rotas do backend (screen, tickers, ticker, chain, series, glossary, structure) | 2 h |
| F5.3 | Router: 4 destinos + 2 drill-downs + ficha de métrica (modal) | 2 h |
| F5.4 | cliente tipado da API (`frontend/src/lib/api.ts`) + TanStack Query (cache, erro, offline) | 1.5 h |
| F5.5 | componentes base (cartões, régua, cadeia put·strike·call, gráficos SVG) aplicando os 9 passes do unslop | 4 h |
| F5.6 | builder de estrutura (toque nas pernas → prêmio e breakeven) | 1.5 h |
| F5.7 | PWA com `vite-plugin-pwa`: manifest, precache do shell, `NetworkFirst` em `/api`, offline com carimbo | 2 h |
| F5.8 | Dockerfile multi-stage (Node build → imagem final Python) — já existe desde o F0.1b; aqui entra o estágio `web` | 1.5 h |
| F5.9 | `tailscale serve` + instalação no celular + teste de offline | 1 h |
| F5.10 | Hoje: bloco de liquidez (papéis com série líquida + séries por volume) — ponto de partida, não recomendação | 2.5 h |
| F5.11 | Tipografia no desktop: base 15 px e rótulos ≥ 12 px (mobile intacto) | 1 h |

### F5-A — sessão 1 de 4 (infraestrutura + API + cliente tipado + wireframe)

Contrato em `docs/prompts/f5-a.md`; ADR-029…032. Critérios provados com saída colada no parecer `docs/relatorios/2026-11-23-revisao-f5a.md`:

- [x] `podman compose config` válido; `podman compose --profile build run --rm web` gera `frontend/dist` no `node:26-slim` (sem Node no host); `podman compose build app` (com o estágio web) e `up -d app` em `B3_APP_PORT=8081`.
- [x] `GET /` e `GET /t/PETR4` devolvem o **mesmo** HTML com carimbo; `/api/health` segue JSON com `model_version 2`; `/mcp` intacto (`mcp_smoke.py` **53/53**, `structure_smoke.py` **93/93**).
- [x] Headers: `index.html` `no-store`; `/assets/*` `immutable`; `/api/*` `no-cache` (inclusive erros); gzip em HTML/JSON/JS; asset inexistente → 404; `dist` ausente → 503 `frontend_missing` (com dica).
- [x] `GET /api/tickers?q=PETR` → PETR3/PETR4 com `in_universe`/`has_options`, envelope e ≤ 60; `GET /api/glossary` → 30 verbetes (≥ 20); `GET /api/glossary/iv-atm-30d` → texto do verbete; chave desconhecida → 404 `not_found`.
- [x] `npm run lint` e `tsc --noEmit` limpos no container; duas builds seguidas → hashes idênticos; **só** `frontend/src/lib/api.ts` contém `fetch` (grep).
- [x] `uv.lock` intacto; `git diff` de `metrics/ingest/store/derive` existente = vazio; `model_version` 2; `b3o health`, `b3o screen --date 2026-11-19` e `b3o struct` intactos.
- [x] Zero escrita em `data/` por GET; zero vocabulário preditivo novo; sem biblioteca de gráfico; sem SSR/servidor no frontend.
- [x] ADRs 029–032 (stack/dispatcher/glossário/cliente), armadilhas no `AGENTS.md`, `README.md` com os comandos e push por pacote verde.

**Não entregue aqui (escopo das próximas sessões):** 9 passes do unslop/desenho final, ficha de métrica (modal) e gráficos (F5-B); builder de estrutura, Carteira/Diário reais e PWA/offline (F5-C); Tailscale/instalação no celular (F5-D). Os placeholders de Carteira/Diário dizem "F6" explicitamente. A aba Aprender foi tratada à parte, na sessão F5-PreB (accordion independente, ADR-033).

### F5-PreB — ajuste pontual do Aprender (antes do F5-B)

Contrato em `docs/prompts/f5-pre-b.md`; ADR-033; evidência em `docs/relatorios/2026-11-23-f5-pre-b.md`. Commits `4ddaf63` → `b7a4d24` (push em `main`).

- [x] a ficha abre **no lugar**, inline, logo abaixo do verbete tocado: 30 botões com `aria-expanded` e painel `role="region"` com `hidden={!open}`; **vários abertos ao mesmo tempo** (medido: 2 painéis visíveis, `openCount 2`) e cada um colapsa de forma independente.
- [x] uma `useQuery` por verbete com `staleTime` 1 h; `fetch` continua **só** em `lib/api.ts`; carimbo `sessão 2026-11-19 · D-1` visível e **zero erros de console** no navegador.
- [x] B2 fechada: `plain()` remove blockquote (`>`), regra (`---`) e links Markdown, sem biblioteca nova.
- [x] `lint` + `typecheck` limpos; duas builds com hashes idênticos (`index-B8W31Zfi.css` / `index-smFPNgpz.js`); app reconstruído em 8081; `mcp_smoke` **53/53** e `structure_smoke` **93/93**; `model_version` **2**.
- [x] nenhum arquivo congelado tocado; `data/` inalterado (201 arquivos). O bottom sheet da primeira passagem foi revertido a pedido do dono (ADR-033).

**Não entregue aqui:** B1 (`/api/tickers` sem UI de busca) segue para F5-C; **F5-B continua em aberto** — unslop, régua, gráficos SVG e o `MetricModal` de Hoje/Ticker/Série (componente distinto da ficha do Aprender).

### F5-B — sessão 2 de 4 (visual + telas de leitura) — parcial

Contrato em `docs/prompts/f5-b.md`; parecer com veredito e os 9 passes por tela em
`docs/relatorios/2026-11-23-revisao-f5b.md`. Worktree próprio; app provado em `B3_APP_PORT=8082`
(8081 pertence ao container da sessão paralela).

- [x] **F5.5** — componentes base: `Metric`/`MetricGrid`, `Ruler` (a agulha), `Chain` put·strike·call,
  `LineChart` em SVG inline, `MetricModal` (ficha em modal), `ErrorState`/`Stamp` e `metricKeys.ts`
  (40 campos → 30 slugs conferidos um a um em `/api/glossary`). Nenhum import de `lib/ui.tsx`.
- [x] **F5.3 — parte Hoje/Ticker/Série** — 9 passes aplicados na construção; rótulos expandidos
  ("Volatilidade implícita", "Prêmio de volatilidade"), modal com foco/trap/Escape, tabela dividida
  em Com opções (163) e Sem opções (126) com a primeira coluna sticky, `screen` paginado por
  `offset` e o frontend buscando todas as páginas; zero erros de console, carimbo nas 3 telas,
  412 px com todos os alvos ≥ 44 px; `npm run lint` + `tsc --noEmit` limpos, duas builds com hashes
  idênticos, smokes 53/53 e 93/93, nenhum arquivo da sessão paralela tocado e `data/` inalterada por
  GET.

**Não marcado aqui:** F5.3 na parte do Aprender (F5-PreB), F5-B inteiro, smoke de cobertura
campo↔glossário (F5-C), F5.6–F5.9.

### F5-C — sessão 3 de 4 (builder + PWA offline + cobertura + busca)

Contrato em `docs/prompts/f5-c.md`; parecer em `docs/relatorios/2026-11-23-revisao-f5c.md`.
Worktree próprio; app provado em `B3_APP_PORT=8083`.

- [x] **F5.6** — builder de estrutura inline na Ticker: pernas de opção (Comprar/Vender em cada lado
  da linha expandida, 100 ações por padrão, editável) e de ação; lista com remover/limpar e limite de
  60; `POST /api/structure` calcula e o painel exibe prêmio líquido, breakevens, perda/ganho máximo,
  capital, Δ/Γ/Θ/ν, payoff em SVG e a tabela curta de cenários. Zero número calculado em TS; erros
  `bad_legs`/`maturity_mismatch`/`underlying_mismatch` no envelope. As 5 formas (coberta, put caixa,
  trava de alta, trava de baixa, straddle) foram montadas no navegador e bateram com o POST, campo a
  campo.
- [x] **F5.7** — PWA com `vite-plugin-pwa@2`: manifest "Opções B3" (`standalone`, `#101418`, ícones
  192/512 monocromáticos), `registerType: autoUpdate`, precache do shell e `NetworkFirst` em `/api`
  (cache `b3o-api`); sonda `/api/health?probe=1` fora do cache. Offline real (container parado):
  shell servido pelo SW, banner "sem rede — última sessão 2026-11-23", carimbo "offline" sem `D-n`.
  Carimbo online deriva de `age_sessions` (0 → `D-1`) em vez do literal.
- [x] **Cobertura campo↔glossário** — `frontend/scripts/glossary-coverage.mjs` (`npm run coverage`):
  15 campos tocáveis, 44 campos no mapa, 31 verbetes servidos, verde (todo campo tem slug e todo slug
  existe em `/api/glossary`).
- [x] **B1 — busca de papel** — `TickerSearch` no topo de Hoje com `aria-label`, TanStack Query
  (`staleTime` 1 h, `q` vazio não dispara), prefixo-primeiro do servidor, `meta.total` honesto, linhas
  de 58–59 px, 412 px sem overflow e navegação por teclado (Tab + Enter).

**Não marcado aqui:** F5-D (Tailscale/celular), F5-E (liquidez no Hoje), Carteira/Diário reais (F6).

### F5-D — sessão 4 de 4 (Tailscale + celular)

Contrato em `docs/prompts/f5-d.md`; ADR-037; evidência em
`docs/relatorios/2026-11-24-revisao-f5d.md`. App em `127.0.0.1:8083`; URL
`https://desktop-vlp5tqv.tail5745cb.ts.net:8443`.

- [x] **Exposição somente na tailnet:** `tailscale serve --https=8443` aponta para 8083 e coexiste
  com o Funnel da 443 do `realestate`; a 443 não foi alterada. HTTPS 200 e `/api/health` local =
  HTTPS (`2026-11-23`, `model_version 2`).
- [x] **MCP no tailnet:** allowlist por `B3_MCP_ALLOWED_HOSTS` (hostname com e sem porta), defaults
  locais preservados e Host não listado continuando **421**. `mcp_smoke` **53/53** e
  `structure_smoke` **93/93**, local e HTTPS.
- [x] **iOS:** `apple-touch-icon.png` 180×180, metadados iOS e precache; builds limpas idênticas,
  lint/tipos/cobertura verdes.
- [x] **Regressão no host:** Hoje 289/157/132, Ticker com 7 métricas/3 réguas/2 gráficos/28
  vencimentos/6+22, 412 px sem overflow e 165 alvos ≥ 44 px; SW + `b3o-api`, offline com
  shell/banner/carimbo e retorno online sem erros; `data/` inalterado.
- [x] **Instalação no aparelho físico:** dono confirmou o Android instalado e funcionando em
  24/11/2026, após ligar o Tailscale, abrir a URL, instalar o PWA e testar o ciclo offline/online.
  As capturas não foram anexadas; a confirmação explícita do dono fecha o critério.

**F5-D fechado:** F5.9 e a aceitação “instalado no celular” marcadas com a confirmação física do dono.

### F5-E — Hoje: liquidez como ponto de partida (pedido do dono, 23/11/2026)

**Objetivo:** responder “o que eu consigo negociar hoje?” sem depender de já saber o ticker. A busca
sozinha não ajuda quando o dono não sabe o que procurar. Na Hoje, **antes da tabela dos 289**, um
bloco **Liquidez** lista os papéis com mais séries líquidas e, para eles, as séries com mais volume.
É **ponto de partida descritivo**, não recomendação: a ordem é liquidez, não retorno esperado, IV ou
VRP; nada de “melhor/caro/barato/recomendado”. A lista não monta estrutura nem grava nada; o builder
continua sendo a calculadora. (ADR-024: nada preditivo.)

**v1 — papéis (sem backend novo, 1.5 h)**
- Fonte: `/api/screen` já traz `n_liquid_series`, `n_expiries`, `n_series`, `iv_atm_30d`, `vrp`,
  `spot_brl`, `rv_shock_*`. A ordenação no cliente é apresentação (não é número novo): `n_liquid_series`
  DESC, `n_expiries` DESC, `n_series` DESC, `ticker` ASC. Se virar contrato de MCP, move para
  `QueryService`.
- Top **10** com `n_liquid_series > 0`; colunas: papel, fechamento, séries líquidas, vencimentos,
  IV 30d e VRP (mesmos formatos e `†` do Hoje). Linha inteira leva a `/t/{ticker}` (44 px, teclado,
  sem hover-only).
- “Ver todos” expande os demais do mesmo recorte sem nova chamada; se ninguém tiver série líquida,
  o bloco diz “nenhum papel com série líquida nesta sessão” (nunca zero silencioso).
- Posição: abaixo do aviso de pregão dominante e acima de “Com opções”. O card “Com opções”
  continua existindo; o bloco é o atalho de descoberta.
- Nota quieta no bloco: “ordenado por liquidez; não é recomendação”. Nada de score, estrela ou
  “melhores”.

**v1.1 — séries (backend novo, 1 h)**
- `GET /api/liquid?date=&limit=` na **mesma** `QueryService`, read-only: séries da sessão que passam
  a regra §6.9, ordenadas por **volume financeiro** da sessão (R$) DESC, desempate `trades` DESC e
  `ticker` ASC; top 20. Campos: papel, ticker, lado, estilo, strike, vencimento, volume, trades,
  spread, IV, delta, `is_liquid`; `meta.total`/`truncated` honestos e teto de 60 linhas.
- Não criar métrica nem subir `model_version`: é consulta. O volume é o do lake (não reconstituir).
- UI: segunda lista/aba “Séries mais negociadas” (20 linhas), link para `/s/{ticker}/{maturity}`;
  filtro local por papel se couber sem virar nova tela.
- Prova: conferir 1 série à mão pelo volume (R$) e o `chain` correspondente; zero vocabulário
  preditivo; `data/` sem escrita.

**Aceitação F5-E**
- [x] bloco Liquidez no Hoje, top 10 + “ver todos”, ordem determinística; em 23/11 há **33** papéis com
      `n_liquid_series > 0` (top: BBAS3 17/24; PETR4 e VALE3 12; MGLU3 10; BOVA11 9; BBDC4 6;
      ITUB4/PRIO3/CXSE3 3; CSNA3 2 — desempate por vencimentos e ticker).
- [x] linha abre a Ticker; `†` quando `rv_shock_day`; IV/VRP formatados como no resto; 412 px sem
      overflow e alvos ≥ 44 px.
- [x] v1.1 `/api/liquid` com top 20 por volume, `meta` honesto, 1 número conferido à mão; nenhum
      `model_version` novo.
- [x] `npm run coverage` verde (novos campos tocáveis, se houver); `mcp_smoke` 53/53 e
      `structure_smoke` 93/93; `data/` inalterado por GET; zero vocabulário preditivo.
- [x] nota “ordenado por liquidez; não é recomendação” visível; ADR-024 citado no relatório.

**Entregue (24/11/2026):** bloco Liquidez + `/api/liquid` + `liquid_smoke.py` **24/24** local/HTTPS.
ADR-038; evidência em `docs/relatorios/2026-11-24-f5e.md`.

**Estimativa:** 2,5 h · **Depende de:** F5-C (campos do `screen`). Pode vir antes ou depois do F5-D;
não depende do Tailscale.

### F5-F — Tipografia no desktop (pedido do dono, 23/11/2026)

**Problema:** no desktop o texto está pequeno. A base é **13,5 px** e a maior parte dos rótulos é
**11 px** (`.metric__label`, `.note`, `.chain-note`, `.quiet-line`, `.stamp`), a tabela é 11,5 px e
os eixos/legendas de gráfico são 10–10,5 px. No celular isso funciona; no monitor, a 100% de zoom,
a leitura fica desconfortável. **Não é para “resolver” com zoom do navegador** — o app tem que ser
legível em 100%.

**Escopo:** `frontend/src/styles.css`, `frontend/src/styles-view.css` e a escala em
`docs/direcao.md` (contrato visual do dono). Nenhuma lógica de componente, nenhum número novo.
Não usar `zoom` nem `transform: scale` (distorce gráficos, sticky e alvos de toque).

**Abordagem:** criar tokens de tamanho (`--fs-xs/sm/base/lg/...`) ou um bloco
`@media (min-width: 1024px)` que sobrescreva as classes atuais; preferir os tokens para não
multiplicar px soltos. O corte mobile/tablet (< 1024 px) fica **exatamente como está**.

**Escala inicial a validar (desktop ≥ 1024 px):**

| Elemento | Hoje | Proposta |
|---|---:|---:|
| base (`body`) | 13,5 px | **15 px** |
| `.screen-title` | 28 px | 32 px |
| `.block-title` | 13 px | 15 px |
| `.lede` | 12,5 px | 14 px |
| rótulos (`.metric__label`, `.note`, `.chain-note`, `.quiet-line`, `.stamp`) | 11 px | **12 px** |
| `.metric__value` / ênfase | 16 / 22 px | 18 / 24 px |
| tabela (`.screen-table`) / `th` | 11,5 / 11 px | 12,5 / 12 px |
| `.chain-row` / detalhe | 12 / 11 px | 13 / 12 px |
| eixos e legendas de gráfico | 10–10,5 px | 11 px |
| busca (nome / meta) | 11,5 / 10,5 px | 12,5 / 11,5 px |
| builder (rótulos / inputs) | 11 / 12 px | 12 / 13 px |
| modal (texto / título) | 13,5 / 18 px | 15 / 20 px |

Números em mono continuam tabulares e alinhados à direita; não mexer em cor, matiz, espaçamento
vertical ou hierarquia — só tamanho e o que o tamanho exigir (line-height/altura de linha).

**Aceitação F5-F**
- [x] em 1280 e 1440 px: `body` 15 px, rótulos ≥ 12 px, tabela ≥ 12,5 px; sem overflow horizontal
      fora do `.table-wrap`; coluna sticky e tabela de Hoje intactas.
- [x] Hoje, Ticker, Série, Aprender, busca, builder, modal e os três gráficos legíveis; eixos/legendas
      sem colidir; o gráfico em largura total continua sem clipping.
- [x] 412 px **sem mudança** de tamanho (comparar computed styles antes/depois); alvos ≥ 44 px.
- [x] `docs/direcao.md` atualizado com a escala desktop (e o ADR, se a mudança for registrada).
- [x] `lint`/`typecheck`/duas builds idênticas; console limpo; zero mudança de dado.
- [x] capturas em 1280/1440 e 412 no relatório.

**Entregue (24/11/2026):** escala desktop ≥ 1024 px, mobile com diferença zero de computed styles,
capturas 1280/1440/412 e ADR-039; evidência em `docs/relatorios/2026-11-24-f5f.md`.

**Estimativa:** 1 h · **Depende de:** F5-C (UI atual). Independente de F5-D/F5-E; pode entrar em
paralelo.

**Aceitação F5**
- [x] instalado no celular pelo domínio `*.ts.net` (HTTPS) — Android confirmado pelo dono em 24/11/2026
- [x] `npm run build` roda **dentro do container** (`podman compose run --rm web`) e o FastAPI serve o `dist`
- [x] `npm run lint` e `tsc --noEmit` limpos; os tipos da API vêm de um único arquivo de contrato
- [x] offline mostra a última sessão com o carimbo correto
- [x] busca de papel e seletor de vencimento funcionando
- [x] nada depende de hover; alvo de toque ≥ 44 px
- [x] teste de cobertura: campo da API ↔ chave do glossário
- [x] Hoje tem o bloco de liquidez (F5-E): papéis com série líquida + séries por volume, como ponto de partida
- [x] desktop legível em 100%: base ≥ 15 px e rótulos ≥ 12 px (F5-F)

---

# F6 — Posições

**Objetivo:** o painel e o agente saberem o que você já tem.
**Estimativa:** 1,5 sessão · **Depende de:** F5
**Status (ADR-047, 24/11/2026):** **implementação validada, aceitação no uso real** — começa quando o dono abrir a primeira posição real; o critério não muda.
**Status em 24/11/2026:** **implementação validada, aceitação pendente** da reconciliação manual com a corretora. Reverificação no HEAD `239685c` repetiu as regressões e confirmou o journal oficial vazio; o dono ainda não tem as duas posições reais e o extrato necessários. A regressão encontrou e corrigiu um defeito de cache do service worker no commit `9d1f961`.
Retomada/execução em `docs/prompts/f6-retomada.md`; evidências em `docs/relatorios/2026-11-24-f6.md`.

| ID | Tarefa | Est. |
|---|---|---|
| F6.0 | PostgreSQL + SQLAlchemy + Alembic para o journal; uma migration inicial única, sem migrar SQLite vazio | 1 h |
| F6.1 | `position`/`position_leg` + `POST /api/positions` e `/close` gravando no PostgreSQL (previsão opcional) | 2 h |
| F6.2 | marcação EOD, P&L, gregas líquidas, breakevens | 2 h |
| F6.3 | alertas determinísticos (spec §14.3) | 1 h |
| F6.4 | tool read-only `positions` no MCP, com paginação | 30 min |
| F6.5 | tela Carteira + detalhe da posição com payoff | 2 h |
| F6.6 | reconciliação com o extrato da corretora (manual, 2 posições) | 1 h |

**Progresso registrado (não é conclusão)**
- [x] dependências PostgreSQL/SQLAlchemy/Alembic adicionadas e `uv.lock` atualizado;
- [x] migration inicial única `0001_f6_initial` criada com tabelas, índices e triggers append-only;
- [x] `journal.py` reescrito para PostgreSQL/SQLAlchemy, com abertura/fechamento transacional;
- [x] `QueryService` corrigido para consulta histórica, marca zero, vencido, strike vigente,
  paginação, previsão, capital ilimitado e snapshot de fechamento;
- [x] API recebeu paginação, idempotência e autenticação antes do corpo; MCP `positions` aceita `offset`/`max_rows`;
- [x] frontend F6 implementado (TokenGate, formulário, lista, detalhe, payoff, fechamento e tooltip de perna);
- [x] Compose terminado (`db`, volume `b3o-postgres`, remoção das referências SQLite);
- [x] Dockerfile copiando `alembic.ini` e `migrations/`;
- [x] smokes isolados em PostgreSQL/schema temporário, sem apagar banco oficial;
- [x] achados da revisão de frontend/backend corrigidos e documentados;
- [x] regressões da implementação PostgreSQL executadas;
- [x] documentação final, relatório, commits e push.

**Validações PostgreSQL:** ruff limpo; `positions_smoke` **49/49**; `mcp_smoke` **58/58**;
`structure_smoke` **93/93**; frontend lint/typecheck/cobertura (**22 campos tocáveis · 55 no mapa · 36
verbetes**) e duas builds limpas com `dist` idêntico. O navegador provou abertura/fechamento, 401/409,
tooltip de perna e viewport 412 px sem overflow ou alvo < 44 px.

**Estado do ambiente:** PostgreSQL 19.0 no volume `b3o-postgres`; migration inicial aplicada e schema
oficial vazio. A app principal fica na 8083; UI e smokes usam schema descartável próprio. O container
antigo da 8084 e o volume SQLite descartável foram removidos.

**Aceitação F6**
- [ ] P&L confere com a corretora em 2 posições
- [x] Δ/Θ/ν líquidos batem com a soma das pernas
- [x] "tese vs realidade" mostra previsão, observado e status quando houver previsão
- [x] agente, perguntado sobre um papel em que há posição, cita a exposição existente

---

# F7 — Diário e calibração pessoal

**Objetivo:** medir se **as suas decisões** acertam (o sinal já foi medido no F1b).
**Estimativa:** 1 sessão · **Depende de:** F6
**Status (ADR-047, 24/11/2026):** **implementação validada, aceitação no uso real** — a janela de 30 sessões começa na primeira decisão real; o critério não muda.
**Status em 24/11/2026:** **implementação validada, aceitação pendente**. Reverificação no HEAD
`239685c` com o journal oficial e o lago real (sessão 2026-11-23, 723 sessões, `model_version=2`):
**0/30 sessões de diário** e **0/10 previsões avaliadas**; faltam
**30 sessões com decisão real** e **10 previsões distintas avaliadas automaticamente**. O dono definiu
“30 dias” como **30 sessões de pregão consecutivas**, não dias corridos. A regressão encontrou e
corrigiu um defeito de cache do service worker no commit `9d1f961`. Contrato em
`docs/contratos/f7.md`; evidências em `docs/relatorios/2026-11-24-f7.md`.

| ID | Tarefa | Est. |
|---|---|---|
| F7.1 | decisões sem posição (ex.: "não entrei") no mesmo PostgreSQL + avaliação automática da previsão no batch | 1.5 h |
| F7.2 | formulário de registro no mobile | 1.5 h |
| F7.3 | relatório de calibração: acerto das **previsões estruturadas** (§6.12) por métrica e horizonte, com `n`; sem classe de sinal nem taxa do F1b (ADR-023/024 — o sinal não passou e não é base de comparação) | 1.5 h |

**Progresso registrado (não é aceitação do dono)**
- [x] migration F7 `0002` + `0003`, decisão/previsão/avaliação append-only, índices únicos e triggers;
- [x] `POST/GET /api/journal`, detalhe, calibração paginada e autenticação antes do corpo;
- [x] lote `b3o evaluate`, integrado ao `prepare`/`prepare-watch`, primeiro pregão posterior e `void` explícito;
- [x] formulário/lista/calibração mobile-first, rascunho, 401/409 e `NetworkOnly`;
- [x] smokes e regressões técnicos, cobertura campo↔glossário, builds idênticas e navegador sem erros.

**Aceitação F7**
- [ ] 30 sessões de pregão consecutivas com decisão real, sem lacuna (**0/30** na janela 08/10–23/11/2026; faltam 30)
- [ ] ≥ 10 previsões distintas avaliadas automaticamente (**0/10**; faltam 10)
- [x] relatório mostra o acerto pessoal por métrica/horizonte com `n` e o que ficou `void`, sem comparar com classe de sinal (ADR-024)

---

# F8 — Interface com shadcn + Tailwind

**Objetivo:** substituir o CSS artesanal por componentes shadcn e utilitários Tailwind,
preservando o contrato visual, os gráficos SVG e a responsividade já validados.
**Estimativa:** 1,5 sessão · **Depende de:** F6 e F7 — **exceção autorizada pelo dono em 24/11/2026 (ADR-044)** para migrar F8.2/F8.3 em paralelo, mantendo F6/F7 pendentes.

| ID | Tarefa | Est. |
|---|---|---|
| F8.1 | Configurar shadcn no Vite/React e inventariar componentes/tokens reutilizáveis | 45 min |
| F8.2 | Migrar Carteira/detalhe, modais, formulários, tabelas e estados para shadcn + Tailwind | 1 h |
| F8.3 | Migrar as demais telas e remover o CSS artesanal redundante | 45 min |
| F8.4 | Regressão visual/funcional em 412, 1280 e 1440 px; lint, typecheck, cobertura e builds | 30 min |

**Progresso em 24/11/2026:**
- [x] F8.1 configurada (`components.json`, alias `@`, primitives Button/Input/Select/Table/Dialog);
- [x] revisão tipográfica desktop aprovada e aplicada por tokens `@theme` + utilitários `lg:` (ADR-043);
- [x] F8.2 migrar Carteira/detalhe, modais, formulários, tabelas e estados — commit `1230b69`;
- [x] F8.3 migrar as demais telas e remover CSS artesanal redundante — commit `54e7489` (146 regras sem referência removidas);
- [x] fecho Tailwind — commits `cd61e4e` e `3e2c3b5`, 18 arquivos migrados, `styles.css` 110 linhas, `styles-view.css` 390 e classes compartilhadas em `frontend/src/lib/classes.ts` (ADR-046);
- [x] F8.4 regressão visual/funcional em 412, 1280 e 1440 px — avaliação manual do dono aprovada em 25/11/2026 na app 8092, sem problemas registrados por rota/estado; referência canônica da migração `57f5f84`. O fecho não rodou nova comparação pixel a pixel (relatório F8).

F6 e F7 continuam pendentes de aceitação real (ADR-047); a autorização paralela está registrada na ADR-044. O fecho da F8 não inicia nem altera essa contagem.

**Aceitação da revisão tipográfica (ADR-043)**
- [x] 1280 e 1440 px: corpo 16, título 36, bloco 16, lede 15, rótulos 13, métrica 20, herói 28, tabela 14/13, cadeia 14/13, gráfico 12, busca 14/12,5, builder 13/14 e modal 16/22; sem overflow/truncamento fora das regiões de tabela.
- [x] 412 px sem mudança de tamanho/line-height; alvos ≥ 44 px.
- [x] shadcn sem `text-sm` herdado; sans de sistema, mono tabular, sem zoom/scale/CSS arbitrário.
- [x] lint/typecheck/cobertura, duas builds limpas idênticas e console limpo.

**Aceitação F8**
- [x] componentes shadcn cobrem os padrões interativos sem perder acessibilidade ou foco (F8.2: diálogos/formulários; F8.3: ordem e contorno de foco idênticos ao legado)
- [x] Tailwind é a camada principal de layout/espaçamento/tipografia; CSS global só para tokens, base e as exceções da ADR-046: `styles.css` 110 linhas e `styles-view.css` 390 linhas (`.chart*`, `.ruler*`, `.table-wrap`/`--scroll`, `.screen-table`, `.liquidity-table`, `.position-flags`); classes compartilhadas em `frontend/src/lib/classes.ts`
- [x] zero regressão de contrato, número, gráfico, offline ou alvo de toque ≥ 44 px — avaliação manual aprovada; offline reexercitado página + service worker (`b3o-f8-offline-final/result.json`: navegação e `/api/screen` do cache; sonda `/api/health?probe=1`, `/api/positions` e `/api/journal` com `network_error`; nenhum deles em `caches`); alvos < 44 px = 0 em 412/1280/1440; console 0; `mcp_smoke` 60/60 após ajuste à ADR-045
- [x] duas builds limpas idênticas e navegador sem erros de console — 10 arquivos idênticos; `npm run check` e cobertura 26/63/45 verdes; `structure_smoke` 93/93; `liquid_smoke` 23/24 idêntico na referência `57f5f84` por fixture fixa em 23/11 contra `/api/s` na última sessão (limite registrado no relatório)

### F8.5 — consolidação e expansão da migração shadcn

Plano executado em `docs/planejamento-migracao-shadcn.md`, sem reabrir F6/F7/F9 nem alterar backend, dados, fórmulas, API, rotas ou `model_version`.

- [x] **F8.5.0 — baseline e guardas:** referência `a796afa`, lago `2026-11-24`/`model_version=2`/724 sessões e 48 estados aceitos.
- [x] **F8.5.1 — fundação Radix:** imports unificados em `radix-ui`, dependências individuais removidas e 48 estados sem regressão.
- [x] **F8.5.2 — Tooltip, ToggleGroup e Alert:** teclado/toque/foco/Escape, aparência e envelope de erro preservados; comparação determinística 48/48 **PASS**, interações **PASS** (Accordion múltiplo fica para F8.5.4), suplemento **PASS**, cobertura 26/63/45 e lago com 191 hashes idênticos. Revisão independente: **PASS**.
- [x] **F8.5.3 — tabelas e variantes dos controles:** 48 estados, 24 checks de tabela e suplemento F6/F7 PASS; zero diferença de geometria/fonte/cor, lago idêntico e revisão independente **PASS**.
- [x] **F8.5.4 — pilotos comportamentais:** Select nativo mantido; Checkbox Radix e Accordion múltiplo adotados; 62 checks × 3 larguras, 61 checks de Checkbox, 36 de tabelas e teclado em navegador real **PASS**; zero pageerror. Revisão independente: **PASS**.
- [x] **F8.5.5 — validação e fechamento:** check/cobertura 26/63/45, duas builds limpas idênticas (10 arquivos), interações 62×3, tabelas 36, alvos 18 e offline 20 **PASS**; lago 2026-11-24/`model_version=2`/724 sessões e 191 hashes idênticos. Revisão independente: **PASS**.

---

# F9 — Níveis de linguagem: Expert × Leigo

**Pedido do dono (24/11/2026):** permitir escolher uma linguagem mais expert ou mais leiga. No modo
leigo, os termos devem ser menos abreviados e ter mais explicações/tooltips.
**Status:** implementação concluída; **validação final executada em 28/11/2026: 6/7 critérios aceitos**; falta só a prova offline no aparelho (o navegador embutido do app recusa registrar o service worker). Não reabre F6/F7 nem altera a aceitação de uso real. Evidência: `data/out/f9-validacao-20261128/`.
**Prompt de execução:** `docs/prompts/f9.md` (orquestração com subagentes Hy4 flash Free).

**Objetivo:** mudar apenas a camada de apresentação do PWA, mantendo os mesmos números, unidades,
ordens, rotas e contratos da API.
**Estimativa:** 3 h · **Depende de:** F8. Não depende da aceitação de uso de F6/F7.

| ID | Tarefa | Est. |
|---|---|---|
| F9.1 | Preferência global de linguagem, com seletor acessível e persistência local por aparelho (`localStorage`); default **Expert**, valor inválido cai no default | 30 min |
| F9.2 | Dicionário único de apresentação por campo/semântica: rótulo, sigla, explicação curta e rótulo expandido; reaproveitar `metricKeys.ts`, `HelpTip`, `MetricModal` e `docs/glossario.md` | 45 min |
| F9.3 | Aplicar os dois perfis em Hoje, Ticker, Série, Carteira, Diário, Aprender, builder, tabelas, gráficos, modais, flags e mensagens recorrentes | 1 h |
| F9.4 | Ajuda contextual no modo Leigo: uma frase curta por termo/métrica, com a ficha completa do glossário sob demanda; sem esconder informação essencial atrás de hover | 30 min |
| F9.5 | Regressão dos dois perfis em 412/1280/1440 px, teclado/toque, offline, cobertura e builds; documentar o contrato na spec §10 | 15 min |

**Regras de escopo**
- **Expert:** preserva a linguagem concisa atual (IV, RV, VRP, Δ, Θ, ν, RR25, BFLY25 etc.); a ajuda
  continua disponível pelos componentes existentes.
- **Leigo:** expande o termo antes da sigla (ex.: “Volatilidade implícita (IV)”, “Volatilidade realizada
  (RV)”, “Prêmio de volatilidade (VRP)”) e acrescenta explicação curta em português. A sigla não
  desaparece: ela continua sendo a ponte com o glossário e com o vocabulário do app.
- A preferência é global, vale em todas as rotas e sobrevive a reload, atualização do PWA e uso offline.
  Não há conta, backend, sincronização entre aparelhos nem gravação no journal.
- Textos curtos ficam num mapa de apresentação único; **definições completas continuam somente em
  `docs/glossario.md`**, servidas por `/api/glossary`. Nada de `if` de linguagem espalhado pelos componentes.
- Tooltip existe para **hover, foco e toque**, com fechamento por Escape e sem conteúdo essencial
  exclusivamente hover. O modal de métrica continua sendo a explicação completa.
- Campos da API, chaves do glossário, fórmulas, unidades e `model_version` **não mudam**; segue 2.
  Trocar de perfil não pode mudar nenhum número nem criar escrita em `data/`.

**Aceitação F9**
- [ ] um seletor global alterna Expert/Leigo sem reload; a escolha persiste após reload e offline, e um
      valor inválido/ausente abre em Expert
- [x] no Leigo, todos os termos recorrentes mapeados usam rótulo expandido e têm ajuda curta; no Expert,
      os rótulos atuais permanecem reconhecíveis e a ficha completa continua acessível
- [x] a ajuda abre por hover, teclado e toque, fecha por Escape, preserva o foco e não depende de hover;
      alvos de toque ≥ 44 px
- [x] Hoje, Ticker, Série, Carteira, Diário, Aprender, builder, gráficos, tabelas, flags e modais respeitam
      o perfil escolhido, sem overflow, truncamento ou colisão em 412/1280/1440 px
- [x] `npm run coverage` continua verde nos dois perfis; todo campo aponta para o mesmo slug do glossário,
      independentemente do rótulo visível
- [x] os payloads e números exibidos são idênticos nos dois perfis; `model_version` segue 2 e `data/` não
      recebe escrita
- [x] `lint`, `tsc --noEmit`, duas builds limpas idênticas, smokes existentes e console do navegador passam;
      spec §10 documenta os dois perfis e o default

**Validação final (28/11/2026)** — navegador embutido do app em `http://127.0.0.1:8083`, teclado real:
- Seletor: troca sem reload (marcador da página sobrevive), grava `b3o:language`, sobrevive a reload; `xyz` e ausente abrem em Expert. **Offline não provado aqui**: o navegador embutido recusa registrar o service worker (`/sw.js` responde 200 a `fetch`, o registro falha com "unknown error when fetching the script"). A preferência é `localStorage`, sem rede; a prova offline fica para o aparelho.
- Rótulos: Leigo expande ("Preço de fechamento (spot)", "Volatilidade implícita (IV) no dinheiro (ATM)", "Prêmio de volatilidade (VRP)"); Expert mantém os curtos ("Fechamento", "Volatilidade implícita 30d"). Cartão → ficha certa do glossário nos 4 testados.
- Ajuda: hover, foco por Tab e toque abrem a dica; Escape fecha e mantém o foco; Enter abre a ficha com foco no "Fechar"; Escape devolve o foco ao cartão. Alvos ≥ 44 px em 6 telas × 2 perfis (412 px): zero abaixo.
- Telas: Hoje, Ticker, Série, Carteira, Diário, Aprender × Expert/Leigo × 412/1280/1440 — zero overflow da página, zero erro de JS; só a agulha da régua (`ruler__needle`) excede a própria caixa, igual nos dois perfis (desenho, já existente).
- Números: idênticos nos dois perfis em todas as telas (Hoje 1.007 números); no Ticker só difere texto explicativo ("D-1" × "último pregão", nota com "0,5"). Só GET na API — nenhuma escrita. O `model_version` do lake é 5 por causa da F10; a F9 não muda backend.
- Estático: `lint` e `tsc` limpos; duas builds limpas idênticas (10 arquivos); `coverage` 26 tocáveis / 63 no mapa / 45 verbetes.
- Smokes: MCP 62/62, estrutura 93/93, liquidez 24/24, carteira 49/49, diário 43/43 — depois de atualizar quatro smokes que tinham envelhecido (nenhum por causa da F9): medianas do `screen` de 19/11 cravadas no modelo 2 (agora 31,146/−32,477, n=36, conferidas no Parquet); `model_version = 2` cravado (agora lido do health); a série consultada sem a data da liquidez; o 503 `app_token_missing` que a ADR-045 aboliu; e o timeout de 5 s no `/api/health`, que hoje leva **4,5–5,0 s**.

---

# F10 — Benchmark externo de métricas

**Pedido do dono (25/11/2026) e revisão (26/11/2026):** comparar **todas** as métricas de mercado
com referências consolidadas e fazer nosso algoritmo produzir valores iguais a elas sempre que
inputs, contrato e metodologia forem equivalentes. Divergência real reproduzida vira correção;
diferença de metodologia, liquidez ou dado externo não vira ajuste cego.

**Estado real em 27/11/2026:**
- **F10.1 concluído:** “OpçõesBR” não é `opcoes.net.br`; B3Lab usa `r` contínua e `T = du/252`;
  o montador público do OBM não aceita perna de ação; o seletor do opcoes.net.br usa
  `quotesMode=UP`, `#vAAAA-MM-DD` e espera do DataTable. O `fields[]` do agregado OBM confirmou
  `skew_25d_30d_ratio` como put 25Δ menos put 50Δ, levadas a 30 dias corridos, com peso por
  negócios — **não é RR25**. Evidência: `data/bench/f10_1-verificacoes.md` e brutos P3.
- **Capturas P3/P4/P5 executadas** para a sessão 25/11, com manifests, hashes e brutos preservados.
- **P6/P7 produziram JSON intermediário** sobre o lago real. **P6-B fechado e commitado em
  `8b2a07c`**; o output novo é `data/out/benchmark-2026-11-25-p6b-stale.json`, preservado no
  `model_version=2` e portanto anterior à correção do gamma.
- **Correção do gamma reproduzida e histórico recalculado:** 32/32 séries B3Lab com
  `gamma_externo / gamma_api = 100`. A config subiu para `model_version=3` e o backfill
  integral terminou com **exit 0 em 26/11/2026**
  (`data/out/f10-model3-backfill-20261126-run1.json`): 725 sessões (2024-01-02 a
  2026-11-25), `metrics_series` 7.800.617 linhas (2024 2.093.270 / 2025 2.618.212 /
  2026 3.089.135) e `metrics_underlying` 117.341 linhas (40.488 / 39.569 / 37.284),
  todas `model_version=3`, zero NULL e contagens pré/pós idênticas. Rank/percentil/z
  recalculados de forma independente em PETR4, VALE3 e BBAS3: diferença máxima 0.
  PETRX449 2026-12-18: gamma 0,10116443874196744 na métrica, 0,101164 na API,
  0,1012 no B3Lab e 0,001012 no campo antigo; straddle PETR4 do P5: 15,690665
  contra 0,156907 antes. O P6-B `stale` e as estruturas P5 permanecem no modelo 2.
  Ainda não há veredito F10: em 27/11 a 4A fechou e o gate liberou, o P6/P7 rodou
  em r2 e o F10.6 foi redigido, mas F10.7 não começou e nenhum checkbox da Aceitação
  F10 foi marcado (ADR-052).
- **Gate de saúde: bloqueado em 26/11, liberado em 27/11/2026 (4A fechada).** Até
  26/11, API e CLI em 2026-11-26, `model_version=3`, `ingest_model_version=3`,
  `model_version_mismatch=false`, `age_sessions=0`, mas
  `last_error=source_unavailable` por ReadTimeout no BDI/OI (`oi_unavailable=true`).
  O diagnóstico manual de 26/11 devolveu 407 bytes com "Nenhum resultado" (hash
  `F3EA4924B4CFE1CB4F87DF7711E2903E962E18295456839B8AFE8B09D22A77C9`): isso não
  autorizava afirmar que o BDI avançara para 26/11. Em 27/11, um único `prepare`
  (exit 0, sem retry, COTAHIST 304) trouxe o OI de 26/11 (**37.906 séries**) e
  limpou `last_error` (agora `null`) e `oi_unavailable` (agora `false`), com
  `age_sessions=0` e modelo 3/3: **todos os 10 critérios PASS** (`data/out/f10-4a-gate-2026-11-27-fecho.json`, `.md` e manifesto).
  Nenhum checkbox da Aceitação F10 é marcado.
- **4B fechada (commit `c8dfbe9`) e 4C documental fechada** (registry `data/out/f10-reuse-registry-2026-11-25-run4.json`, `f10-gap-register-2026-11-25-run4.md` e provas `-run4`); **4A fechada em 27/11/2026** (10 critérios do gate PASS).
- **F10.6 auditado/conforme em 27/11/2026** (`data/out/benchmark-2026-11-25.md`, SHA-256 `5B303231DBEFB4B2109BBA6786A3BA436FD78411634585668CD589E5A9096AB4`; manifesto `data/out/benchmark-2026-11-25-f10.6-manifest.json`). **F10 encerrado como descritivo em 27/11/2026** (decisão do dono): aceite formal **0/9**, nenhum checkbox marcado, nenhuma tolerância criada retroativamente e critério 1 pendente por tolerâncias não declaradas. **F10.7 não iniciado.**
- **F10.7 iniciado em 28/11/2026 — 2º bug interno corrigido (ADR-053, modelo 4).** `exp_move_1s_30d`, `forward_30d` e `implied_div_yield_30d` eram do 1º vencimento, não de 30 du (spec §6.10); o F10.6 os havia classificado como metodologia. Commit `9309e8d`; backfill integral exit 0 (727 sessões, 7.826.975 séries, 117.681 papéis, todos modelo 4); conferência independente em 6 papéis (forward ≤ 1,1e-7 rel., dividendo ≤ 6,9e-5 p.p., expected move ≤ 4,9e-7). Comparador r3 (`data/out/benchmark-2026-11-25-model4-r3.json`, SHA-256 `c5010d80…3efe`): só as 15 células das três métricas mudaram; expected move máx. |d| 0,0343 → **0,0067**, forward 1,059 → **0,186 R$**. Adendo `data/out/benchmark-2026-11-25-adendo-model4.md` (o F10.6 auditado não foi editado). Aceitação F10 continua sem checkbox marcado.
- **Estrutura a termo unificada (ADR-054/055, 28/11/2026).** O `term` da API passou a ler a tabela `metrics_term` gravada pelo pipeline (forward aceito, straddle, expected move por vencimento) em vez de reconstruir forward e straddle com outra regra. Lago inteiro: 60.685/60.685 expected moves e 24.341/24.341 forwards `_30d` reproduzidos da tabela (pior 4e-16); `model_version` segue 4 (séries e papéis com o mesmo sha256).
- **Captura de aceite 27/11/2026 (ADR-056): 12/20 gates passam — Aceitação F10 continua sem checkbox.** Comparador `data/out/benchmark-2026-11-27-model4.json` (sha256 `e8f97556…`), gates `data/out/benchmark-2026-11-27-gates.{json,md}` (sha256 `a294b3bf…`). Falham A3 (`du`), A4 (estilo A/E), A6 (volume/negócios), B1/B3/B6 (B3Lab em 6/3/2 de 26 séries), D3 (ITUB4 rv60), D5 (VRP PETR4, resíduo −1,0000000010e-6). Classificação: **A4 = `bug_interno`** (regra do token, ver AGENTS armadilha 6); A3 = pré-registro errado (o `−1` de 25/11 era a data da captura, 26/11) + 24/12 e 31/12/2027 que o OBM conta como dia útil (`metodologia`); A6 = o COTAHIST trunca `trades` em 5 dígitos (B3SA3 113.724 → 13.698, BOVA11 120.834 → 20.793) e o OBM agrega algo além do lote `010` (+0,02–0,3% de volume; `dado_externo`); D5 = arredondamento de 6 casas nos três insumos (tolerância pré-registrada apertada demais, não bug); B1/B3/B6 e D3 sem causa reproduzida (o teórico interno bate o fechamento em 26/26, B2). Limiar nenhum foi mudado.
- **Modelo 5 (ADR-057, estilo A/E) no lake em 28/11/2026 — Aceitação F10 continua sem checkbox.** `prepare --year` 2024–2026 + backfill integral exit 0: 727 sessões, `metrics_series` 7.826.975, `metrics_underlying` 117.681, `metrics_term` 705.371, tudo `model_version = 5` e zero NULL (evidência `data/out/f10-model5-backfill-20261128-run1.json`, sha256 `7a683a4d…`). Health 8083: modelo 5/5, `mismatch=false`, `last_error=null`, sessão 27/11. Conferência por fora (VALE3/BBSE3 27/11): 126 calls `VALE` = `A`, forward só E/E = `metrics_term` (VALE3 18/12 57,597959; era 57,575 no modelo 4). **Comparador rápido: prova de equivalência NÃO rodou** — a captura de 27/11 é do modelo 4 e a prova de reuso falha no P4 (6/26 séries VALE3 18/12; P3 e P5 passam), então o comparador recusa reusá-la. Isso também impede o retrato descritivo de 27/11 no modelo 5; os dois exigem captura nova (P-L: 27/11 não é recapturada). **Otimização do backfill (`perf/metrics-backfill`, `21b50c9`): `RESULT=IDENTICAL`** na prova curta (41 sessões, 9/9 partições; 225 → 130 s) e na integral (727 sessões, 9/9 partições com o mesmo sha256 do lake oficial; **4.491,7 → 3.352,2 s**, setup 9 min → 52 s). Merge no `main` com OK do dono (`2591189`).
- **Pré-registro v2 (ADR-058) e investigação no dado histórico (28/11/2026).** A3/A6/D5 ganharam regra nova, julgada só a partir de 30/11 (19 gates). **D3 explicado**: o OBM só publica o provento mais recente; com o OHLC do OBM e as datas ex do B2, a rv60 de ITUB4 bate o interno em 2,2e-7. O `bench_gates.py` passou a comparar exclusão de provento **por evento**, como o registro já exigia (ITUB4 e B3SA3 saem `metodologia`, com as datas). **B1/B3/B6 explicados**: bug da nossa captura — a B3Lab sobrescrevia a taxa digitada com a SELIC pré-preenchida (13,65); com isso as 10 divergências se reproduzem (57/58 preços, 58/58 deltas e thetas). `bench_b3lab.py` agora lê de volta e redigita os campos; prova ao vivo 28/28. Nenhum bug interno nas métricas. **Outliers C1–C4 de 27/11 classificados (regra 5 do registro): 166 = 158 `metodologia` + 8 `dado_externo`, zero `bug_interno`** — a causa dominante é série muito dentro do dinheiro, onde a IV depende do forward de cada construção (taxa de outlier 9,1% × 0,4% no OBM e 33,1% × 2,1% no opcoes.net entre séries sensíveis e não sensíveis, medida em todas as séries). Premissa do dono: corrigir algoritmo usa o dado histórico; captura nova só julga o aceite.

**Escopo da retomada (27/11/2026):** com o P6-B fechado e o recálculo integral do modelo 3
concluído, auditar a prova real e montar a matriz de divergências sobre o lago reescrito;
reproduzir independentemente cada possível bug interno e corrigir o que for real (nova mudança
de fórmula exige novo `model_version` e novo backfill integral), fechar a recaptura/lacuna 4A —
inclusive o bloqueio externo do BDI/OI — e somente então gerar o F10.6 (4B e 4C documental já
fecharam). **Em 27/11: 4A fechada e gate verde, P6/P7 r2 gerado e F10.6 redigido; restam F10.7
(correções de bug, se houver) e a Aceitação F10, sem nenhum checkbox marcado.** **Em 28/11: tolerâncias pré-registradas em `docs/f10-tolerancias.md` (ADR-056); o aceite será julgado numa captura nova, depois de o comparador aplicar os gates — 25/11 não conta.** Recapturas são
permitidas apenas para a mesma sessão do lake e sem sobrescrever brutos ou backups. Não reabre
F6/F7/F9 nem altera a aceitação de uso real.

**Objetivo:** atingir **aderência numérica** às referências de mercado até a precisão publicada,
sem transformar um site opaco em dono da verdade. O relatório deve separar claramente:
`metodologia`, `liquidez`, `dado_externo` e `bug_interno`.
**Estimativa:** 2–4 sessões (~7–12 h) · **Depende de:** F1, F3 e F4. É independente de F9 e da aceitação de uso de F6/F7.
**Prompt de execução:** `docs/prompts/f10-aderencia-numerica.md`.

### Contrato de aderência

- **B3Lab é a referência primária para preço teórico e gregas Black-Scholes** quando recebe
  exatamente os mesmos `S/F`, `K`, `T`, `r`, `σ` e `q`. O alvo é igualdade até a precisão
  exibida pela calculadora (4 casas) e tolerância numérica explicitada no relatório.
- **OBM é a referência primária para dados de mercado equivalentes**: fechamento, strike,
  vencimento, prêmio, IV, forward/agregados, OHLC, curva e estruturas. Campos diretos devem
  coincidir após normalização de unidade; diferenças de construção são classificadas, não
  forçadas.
- **opcoes.net.br é a segunda referência** para grade, IV e cabeçalho. O cabeçalho VH/CALLs/PUTs
  permanece descritivo enquanto a metodologia não for confirmada; a coluna `Vol. Impl. (%)` é
  fração e deve ser multiplicada por 100.
- **Tolerância é por métrica e fixada antes da comparação**: campo direto usa a precisão da fonte;
  calculadora usa meia unidade da última casa exibida; métrica recalculada usa tolerância
  numérica declarada. O relatório publica `n`, mediana, P90, máximo e outliers.
- **Correção interna exige reprodução independente** no dado interno. Não se altera fórmula,
  unidade ou calendário apenas para igualar o site. Se a fórmula mudar, `model_version` sobe e
  todo o histórico é recalculado; rank/z nunca misturam modelos.

## F11 — convenções e sensibilidade da IV (pedido do dono, 29/11/2026)

**Objetivo:** tornar explícito, na API e na tela, onde a nossa IV/gregas diferem dos sites por
convenção (não por erro): sensibilidade ao forward, dividendo implícito, IV no padrão dos sites.
Nenhuma fórmula gravada muda; `model_version` segue 5.

- [x] **F11.1** Flag "IV sensível ao forward": `s = |Δ|·1%·F/vega` (vega por 1 ponto de IV); flag quando `s > 5`; na `QueryService`; exposta em `chain`, `series` e builder; PWA marca a IV com ajuda curta no Leigo; verbete. Conferir PETRM654 (27/11, K/S 1,51) e uma ATM. **Feito (ADR-061):** campo `iv_fwd_sensitivity_pts` + flags `iv_forward_sensitive`/`sensitivity_spot_fallback`/`sensitivity_unavailable` em `chain`, `series` (última linha) e builder (por perna), na leitura, sem gravar nada. Conferido por DuckDB direto: PETRM654 s = 8,210030 (API 8,21003, IV 108,5%); PETRL447 (ATM, 18/12) 5,438273 = API. Achado: ATM não dá < 1 — `s ≈ 1,25/√T` no dinheiro, então a ~16 pregões do vencimento já passa de 5.
- [x] **F11.2** Dividendo implícito por vencimento (`S − F·DF` em R$/ação e yield anual) no `term` e na tabela de estrutura a termo; verbete. Conferir PETR4 2027-02-19 em 27/11 ≈ R$ 0,49, ≈ 5,47% a.a. **Feito (ADR-062):** `implied_div_pv_brl = S − F·DF` e `implied_div_yield_pct = −100·ln(DF·F/S)/T` (contínuo) + `flags` por vencimento em `term` (na leitura, sem gravar; `model_version` 5), `DF` na convenção do pipeline (`du = round(t×252)`). Conferido por DuckDB direto: PETR4 19/02/2027 (54 du, spot 42,14) R$ 0,491247 e 5,472127% a.a. = API; 15/01/2027 −0,044614 / −0,860172, coerente com o `implied_div_yield_30d` gravado (−0,868092). Tabela de vencimentos da tela do papel ganha as duas colunas; verbete "Dividendo implícito por vencimento".
- [x] **F11.3** "IV no padrão dos sites" (referência): mesmo fechamento com `F = S·e^(rT)`, `r` da curva DI, `T = du/252`; ao lado da nossa na série e na cadeia; verbete. Conferir contra OBM 27/11 perto do dinheiro. **Feito (ADR-063):** `iv_site_pct` (Black-76 do mesmo fechamento com `F = S/DF`, `du = round(t×252)`, `S` = fechamento à vista) na leitura, em `chain` (por linha) e `series` (última linha); flags `no_spot`/`no_rates`/`below_intrinsic_site`/`iv_site_unavailable`; linha na cadeia expandida e métrica na série; verbete "IV no padrão dos sites". Conferido por script independente (719 séries OBM de 27/11): API = cálculo próprio (PETRB432 48,7331, PETRN497 35,8236, ITUBA437 28,2102, B3SAA17 47,8275). Perto do dinheiro (`|Δ_OBM|` 0,3–0,7, n = 193): P90 de |·−OBM| cai de 2,369 (nossa) para 0,920 (site); a mediana sobe de 0,265 para 0,377 — resultado misto, hipótese (curva/`T` do OBM) na ADR.
- [x] **F11.4** Convenções no glossário (theta dia útil × B3Lab dia corrido; delta descontado × OBM N(d1); skew 25Δ do OBM ≠ RR25; RV só bate com as mesmas datas ex). **Feito (ADR-064):** ficha "Convenções e comparação com outros sites" + notas "Convenção" em Delta, Theta, Skew e RV; "Forward implícito" corrigido (lê `metrics_term`). Só texto; parser e perfis inalterados (um `body_md` serve Expert e Leigo).
- [x] **F11.5** Pré-aquecer o cache do `/api/health` ao subir a app (ADR-060). Medido na 8083 (lake em cache do SO, 29/11/2026): startup 1,71 s → 1,64 s; 1º `/api/health` imediato 1,64 s → 1,07 s (pega o aquecimento em andamento); após 20 s, 0,25 s (2º = 0,27 s); JSON idêntico antes/depois.
- [x] **F11.6** Desconto com taxa efetiva (ADR-065, modelo 6): `ln DF = −ln(1+r)·du/252`; backfill integral; conferir PETR4 19/02 (dividendo implícito) e `iv_site_pct` × OBM depois do backfill. **Feito (29/11/2026):** backfill exit 0 em 910,6 s (727 sessões, 7.826.975 séries, 117.681 papéis, 705.371 vencimentos, tudo modelo 6); `prepare` grava `ingest_model_version` 6, health sem mismatch. PETR4 19/02/2027 (27/11): dividendo implícito **R$ 0,414578** e **4,613857% a.a.** (antes 0,491247 / 5,472127; conferido por fora com o mesmo `F` e `DF = (1+r)^(−54/252)`: 0,4146 / 4,614); forward inalterado (42,887727). `iv_site_pct` × OBM perto do dinheiro (n = 193): mediana **0,120**, P90 1,372 (antes 0,377 / 0,920); API = script independente (PETRB432 49,291477, VALEA606 30,798144, BOVAA181 20,970198). Efeito colateral: a trava de carry do forward (ADR-020, `F` acima da curva > +5% a.a.) passou a comparar com o juro certo e corta mais — `iv_atm_30d` em **22.594** linhas (antes 24.299), `forward_30d` 22.626 (antes 24.341), séries com IV 3.685.450 (antes 3.782.629). PETR4, VALE3, ITUB4, BOVA11, BBAS3, BBDC4, PRIO3 e ABEV3 mantêm o número em 27/11.
- [x] **F11.7** Teto de carry do forward acima da curva +5% → +6% a.a. (ADR-066, modelo 7), decidido pelo dono depois de medir que o excesso positivo é ruído transitório sem quebra em 5. **Feito (29/11/2026):** backfill exit 0 (1.141 s); séries com IV 3.799.344 (m6 3.685.450, m5 3.782.629); `iv_atm_30d` em 23.634 linhas (m6 22.594, m5 24.299); 27/11 confere 145 + 15 = 160 vencimentos com forward; 5 smokes verdes (mcp 62/62 com as referências de 19/11 do modelo 7: IV 31,112 / VRP −32,511, n = 36).

## F12 — acabamento pós-F11 (pedido do dono, 29/11/2026)

- [x] **F12.1** Verbete "IV ATM 30d" diz "30 pregões (~6 semanas)" e a API expõe `iv_atm_30cd` (30 dias corridos) de comparação com sites. **Feito (ADR-067):** `iv_atm_30cd` + `iv_atm_30cd_flags` no `underlying`, na leitura, a partir do `iv_atm` do `term` (τ corridos/365, variância total linear entre os vencimentos em volta; `no_30cd_bracket`); verbete novo, nota de convenção em "IV ATM 30d" e na ficha de convenções; métrica na tela do papel. Conferido em 27/11 (modelo 7; API = interpolação própria): PETR4 31,782 × OBM 32,021 (−0,239; a 30d do painel −1,457), VALE3 31,842 × 32,243 (−0,401; −1,306), ITUB4 27,759 × 28,188 (−0,429; −0,851), BOVA11 22,481 × 22,277 (+0,204; −0,769).
- [x] **F12.2** Números de referência do F4 no AGENTS.md atualizados para o modelo 7. **Feito:** PETR4 19/11, 18/12 (du 20): nó 13,71%, DF **0,989855** (API e DuckDB `1,1371^(−20/252)`; era 0,989178), forward `metrics_term` 4316,925926 ¢ = API 43,169259 (inalterado); payoff da coberta (4.109,00 / 41,09 / 4.109 / 207) inalterado.
- [x] **F12.3** Ruff limpo em `backend/scripts/f1_acceptance.py`. **Feito:** 6 erros corrigidos sem mudar comportamento (`zip(..., strict=False)`: pares consecutivos de tamanhos diferentes por construção); `ruff check src scripts` limpo; o script roda e dá os mesmos resultados (RR25 75/145, saltos 29/7, r±100 bp max 7,196 / banda 0,199).
- [x] **F12.4** Ajuda (InfoTip) do theta e do delta abre a ficha "Convenções e comparação com outros sites". **Feito:** o `MetricModal` (padrão existente, sem componente novo) mostra o bloco "Convenção" do verbete e, quando ele existe (theta, delta, RR25, RV, IV ATM 30d), o atalho "Comparar com outros sites" (`inlineLink`, 44 px) troca o conteúdo do mesmo modal para a ficha `convencoes-e-comparacao-com-outros-sites`, com "Voltar ao verbete"; texto nos dois perfis, números iguais. Validado no navegador em 412/1280/1440 × Expert/Leigo (delta na cadeia de PETR4, theta na série PETRM654).

## F13 — cadeia única de opções (pedido do dono, 29/11/2026)

**Objetivo:** remover o filtro “Com negócio suficiente / Todas”, mostrar a grade do vencimento com paginação progressiva e tornar a liquidez visível por perna, sem transformar volume em recomendação. Nenhuma fórmula gravada muda; `model_version` continua 7.

- [x] **F13.1** `chain` ganha `offset`, `include_without_delta` e `sort="liquidity"` na `QueryService`, HTTP e MCP; defaults antigos preservados; `meta.next_offset` navega as páginas de até 60. **Feito:** VALE3 15/01/2027 (27/11) = 117 no total, páginas 60 + 57, 3 líquidas na primeira e 21 sem delta preservadas; `max_rows=0`, offset negativo e sort inválido → 400. Evidência: `data/out/f13-chain-20261129/api-report.json` e `mcp-report.json`.
- [x] **F13.2** PWA remove os dois botões, carrega a grade progressivamente e inclui séries sem IV/delta; VALE3 15/01/2027 (27/11) fecha **117 séries / 71 strikes**. **Feito:** primeira página mostra 60 opções / 34 strikes; “Mostrar mais” fecha 117 / 71, sem filtro no caminho.
- [x] **F13.3** Put e call mostram `negócio suficiente` ou o motivo principal; strikes com 2 pernas líquidas vêm antes dos com 1 e dos com 0, empate por strike. **Feito:** os três strikes líquidos (56,89 / 58,89 / 62,39) abrem a lista; cada lado tem marcador próprio e o detalhe expandido explica o motivo.
- [x] **F13.4** Dropdown de vencimento: Leigo mostra data + IV no dinheiro, sem ticker; Expert preserva o ticker ATM como referência técnica. **Feito:** Leigo `15/01/2027 · IV no dinheiro 30,9%`; Expert `15/01/2027 · ATM VALEA601 · IV 30,9%`.
- [x] **F13.5** `npm run lint` + `tsc --noEmit`, build no container, API/MCP e smokes existentes verdes; navegador em 412/1280/1440 × Expert/Leigo, zero erro de console e overflow do documento. **Feito:** build + cobertura do glossário (51 verbetes); smokes MCP 62/62, liquidez 24/24, estruturas 93/93, carteira 49/49, diário 43/43; seis combinações de viewport/perfil com zero erro e `scrollWidth == width`. Evidência: `data/out/f13-chain-20261129/ui-report.json` e capturas PNG.

## F14 — HTTPS no próprio processo (pedido do dono, 30/11/2026)

**Objetivo:** o projeto responder HTTPS sozinho, sem depender de um proxy para falar TLS,
mantendo um processo e uma porta (D15) e sem tocar no Funnel da 443 de outro projeto.

- [x] **F14.1** `app`/`dev` sobem `uvicorn --ssl-*` na 8443 com certificado de `tailscale cert` em `certs/` (bind read-only, fora do git); `scripts/https-cert.ps1` emite/renova (`-Status`, `-Force`, `-NoRestart`) e reinicia o app; `test`/`bench` recebem `B3_HTTP_URL`/`B3_MCP_URL` em `https://${B3_TLS_DOMAIN}:8443`; healthcheck em HTTPS sem verificação (loopback, certificado do nome da tailnet); `tailscale serve` passa a usar `https+insecure://127.0.0.1:8443` com a 443 do `realestate` intacta. **Feito (ADR-074):** `curl --resolve <domínio>:8443:127.0.0.1 https://<domínio>:8443/api/health` → **200** com `ssl_verify_result=0`; `http://127.0.0.1:8443` → **conexão vazia** (não há queda para HTTP); via serve → 200; `GET /` 200 `no-store` com carimbo `2026-11-27`; healthcheck `healthy`; **`mcp_smoke` 62/62, `structure_smoke` 93/93, `liquid_smoke` 24/24**; `-Status` → expira 2027-02-18 (79 dias) e `-Force` devolve `Public cert unchanged` do `tailscale cert`.
- [ ] **F14.2** Renovação agendada do certificado (90 dias, não se renova sozinho): `schtasks` diário rodando `scripts/https-cert.ps1`. **Pendente:** o comando está no `README.md`; sem ele a data-limite é ~2027-02-18.

## F15 — contexto do papel para o agente (pedido do dono, 01/12/2026)

**Objetivo:** dar ao agente, para **qualquer papel do universo**, o contexto que falta para ler uma
opção com honestidade: série de preço ajustada por proventos, indicadores gráficos, distribuição dos
retornos, beta, vol implícita passada × realizada depois, movimento no resultado, proventos, eventos
datados à frente, custo de liquidez em pontos de vol, atividade em opções e aluguel — tudo
**descritivo** (ADR-023/034), EOD, calculado em Python e exposto numa tool MCP nova `context`.
Nenhuma fórmula de opções muda: `model_version` continua **8**; as tabelas novas têm `stock_version`
próprio (ADR-077). Sem UI nesta fase.

**Fonte da verdade:** `docs/contratos/f15.md` (fórmulas, schemas, donos de arquivo, flags).
**Como executar:** `docs/prompts/f15.md` (passo a passo por pacote, para agentes executores).

**F15.0/F15.1 — fontes medidas em 01/12/2026** (`data/out/f15ctx-fontes-2026-12-01.json`):
PTAX/SGS 1 **ok** (19 pontos em nov/2026, 30/11 = 5,5501; sem datas ou > 10 anos → HTTP 406);
proventos B3 **ok** (JSON em lista de 1 objeto, labels reais, `DESDOBRAMENTO` 400 → preço ×0,2,
units ausentes, JCP bruto); aluguel BDI **ok** (`BTBLendingOpenPosition`/`BTBLoanBalance`, janela
D-21, taxa tomador em %); setor CVM **ok mas fora da F15**; agenda macro **partial** (só URLs
oficiais — datas entram no YAML do F15.12 apenas se lidas na página). Nenhuma fonte `fail`: o
caminho do lake (fonte b) segue para F15.2/4/5/6/7/8/9/10/13–17.

| ID | Tarefa | Depende de | Est. |
|---|---|---|---|
| F15.0 | Sondagem das fontes externas no container (`probe_sources.py`) | — | 1 h 30 |
| F15.1 | Revisar o contrato com o resultado da sondagem; cortar o que a fonte não sustenta | F15.0 | 30 min |
| F15.2 | `QueryService.stock_bars_many` (OHLC + `avg` + `qty` + `volume`, `010`→`020`) | — | 45 min |
| F15.3 | Ingestão de proventos declarados → `corporate_actions` | F15.0, F15.1 | 2 h |
| F15.4 | `derive/adjust.py`: série ajustada por escala + provento, sem look-ahead | F15.2 | 2 h |
| F15.5 | `derive/technical.py`: indicadores gráficos | F15.4 | 2 h |
| F15.6 | `derive/distribution.py`: distribuição, beta, câmbio | F15.4 | 1 h 30 |
| F15.7 | `derive/vol_context.py`: IV passada × RV depois, movimentos no resultado | F15.4 | 2 h |
| F15.8 | `derive/dividends.py`: TTM, declarados, projetados | F15.3 ou `strike_events` | 1 h |
| F15.9 | `derive/options_activity.py`: volume de calls/puts | — | 45 min |
| F15.10 | `store/stock.py` + `metrics/stock.py` + estágio 9d do `prepare` + `b3o stock-metrics` + backfill | F15.4–F15.6, F15.8, F15.9 | 3 h |
| F15.11 | Aluguel pelo BDI → `lending` + campos em `metrics_stock` | F15.0, F15.10 | 2 h |
| F15.12 | PTAX (SGS) → `fx`; `macro_calendar.yaml` com fonte oficial por linha | F15.0 | 1 h 30 |
| F15.13 | `QueryService.context`, `roundtrip_vol_pts` em `chain`/`series`, bloco `f15` do `health` | F15.7, F15.10 | 3 h |
| F15.14 | `context_payload`, rota `/api/t/{ticker}/context`, tool MCP `context` | F15.13 | 1 h |
| F15.15 | `context_smoke.py`, `f15_recalc.py` (independente), `mcp_smoke` com 9 tools | F15.14 | 2 h |
| F15.16 | Spec §15, verbetes, ADR-077…082, `AGENTS.md` | todas | 2 h |
| F15.17 | Revisão independente (outro agente, read-only) contra o contrato | F15.16 | 1 h |
| F15.18 | bloco `stock` no `underlying` e `include_stock` no `screen` (pedido do dono) | F15.13/F15.15 | feito em 01/12/2026 |

**Estado em 01/12/2026 (relatórios `docs/relatorios/2026-12-01-f15.md` e `…-f15-revisao.md`):**
F15.0–F15.16 implementados e medidos. O bloqueio da prova do atalho `K_d` foi resolvido: a causa do
`adx14` era **empate exato de preço** (não arredondamento acumulado) e a correção é tolerância
relativa de `1e-12` nas comparações de DM e de gap (**ADR-083**), com normalização em
`directional_index`. `scripts/f15_slow_path.py` prova o atalho em **46 casos, pior 3,80e-13** contra
1e-9; o caminho lento do `adjust_late_publication` está implementado e provado com um provento
republicado em memória. O `prepare` exercitou 7b/8b/8c/9d, e o estágio 9d foi provado apagando as
269 linhas de 2026-11-30 (regravou em **13,9 s** na v3/v4 — 11,7 s na primeira medição, §10.4 — com
o mesmo sha do backfill). `f15_recalc.py` fecha
em **2,49e-14**. `metrics_series`/`underlying`/`term` com sha256 **idêntico**; `model_version` 8.

**F15.17 — revisão independente (01/12/2026):** revisor read-only contra o contrato reprovou com
**4 achados altos** (`docs/relatorios/2026-12-01-f15-revisao.md`). Os quatro foram corrigidos no
código e os médios/baixos relevantes também; como a fórmula mudou, `STOCK_VERSION` foi para **3** e
depois para **4** (re-revisões `2026-12-01-f15-revisao-2.md` — R1/R2/R5 — e `…-revisao-3.md` —
R3/R4/R7/R8 e N1–N5 → ADR-086 e correções de leitura/smoke), e o backfill foi refeito sem `metrics_*`
de opções:
1. `GET /api/t/{t}/context?sections=price` estourava `KeyError` → 500: o payload agora publica
   `events_ahead` (lista vazia quando a seção não foi pedida) e `meta.truncated` passou a usar o
   total **pré-corte**.
2. O estágio 7b (`corporate_actions`) estava sob `if universe:` **antes** da liquidez preencher o
   universo e nunca rodava: passa a usar o universo do `prepare_state`.
3. A escala **declarada** (`split`/`bonus` com `price_factor`, fonte (b) do §4.1) era filtrada fora
   em `_declared_events`; voltou, e `amount_brl == 0` deixou de ser ausência.
4. `unexplained_gap` só marcava a barra: agora anula os campos cuja janela contém a barra (§4.1.8),
   **exceto** gap de mercado — ≥ 5 papéis no mesmo dia (o choque de 2026-10-26 tem 45; as outras 7
   sessões com gap do lake têm **1 papel cada**: 2024-08-15, 2024-08-27, 2024-09-03, 2025-02-14,
   2025-06-04, 2026-06-26, 2026-08-19 — **8 sessões / 52 linhas** no dia) —, porque a ADR-034 já
   ratificou que aquele dia é dado real (**ADR-084**).
Também corrigidos: `events_ahead` de sessão passada rotulava resultado futuro como `actual`;
`rv_shock_date`/`rv_shock_share_pct` ausentes da seção `vol`; `vol_rel_20` em `changes` como razão
(é diferença); `mcp_smoke` com `stock_version` fixo em 1; janela de opções incompleta virando zero
em `opt_volume_rel_20`; `health.f15.stock_metrics.mismatch` com tabela vazia; e as flags
`warmup_short`, `window_short`, `flat_window`, `universe_is_current`, `roundtrip_unavailable` e
`macro_calendar_missing`, que a spec listava e o código não emitia. A leitura de `metrics_stock` no
`context` passou a filtrar por ticker no DuckDB (era a tabela inteira a cada chamada).

**Pendente para fechar a F15:** ~~confirmar o backfill da versão 4~~ (feito: **177.004 linhas / 728
sessões / 271 papéis / 110,0 s**, tudo `stock_version 4`; `metrics_series`/`underlying`/`term` com
sha idêntico; `--date` 2× = byte do backfill — **`efe890777b956329…`** na partição de 2026, igual nas
de 2024/2025; `f15_slow_path --all` pior **3,80e-13** com `close_adj × close_brl` **7,1e-15**;
`f15_recalc` **2,49e-14**; `BOVA11 beta_252` **0,9913**; flags de janela na v4:
`flat_window` 157 → **29** e `warmup_short` 22.728 → **22.754**, ADR-086);
~~rebuild da imagem e religar `app`/`prepare-watch`~~ (feito; `health.f15` com versão 4, mismatch
false, `f15_failures []`); o estágio **7b** passou a rodar (universo do `prepare_state`) e a linha
`proventos 1871 evento(s) declarado(s) · 292 ISIN sem par · 8 rótulo(s) novo(s)` aparece no `prepare`
(`docs/relatorios/2026-12-01-f15.md` §11.4–§11.5); **os 6 smokes estão medidos** (§11.6: 14/14,
84/84, 93/93, 24/24, 49/49, 43/43) e as re-revisões estão em
`docs/relatorios/2026-12-01-f15-revisao-{2,3}.md`. Decisões deixadas explícitas: **ADR-084** (gap de
mercado × idiossincrático, memória do backfill), **ADR-085** (`max_drawdown` exige 253 barras;
nomes de percentil mantidos; `IBOV11` em pontos nos campos `_brl` — **pendência do dono**) e
**ADR-086** (flags de janela antes do anulamento por gap, alcance dos indicadores recursivos e
contagem do gap no dia nas provas).

**Aceitação F15** (marcar só quando o critério passar no dado real):
- [x] F15.0 gravou `data/out/f15ctx-fontes-2026-12-01.json` com status, formato, janela histórica e colunas de cada fonte; nenhuma fonte `fail` (macro `partial`, registrada no contrato §3.6)
- [x] `b3o stock-metrics --backfill` termina com exit 0 no lake inteiro; toda linha tem `stock_version` = versão do código (**4** desde ADR-086; era 1 na primeira rodada, 2 desde ADR-083 e 3 na revisão 1); `model_version` de `metrics_*` segue 8 e nenhuma linha dessas tabelas mudou (sha256 de `metrics_series/underlying/term` idêntico antes/depois; 177.004 linhas em 728 sessões)
- [x] o `prepare` (e o `prepare-watch`) grava `metrics_stock` da sessão nova sem rodar backfill; fonte externa fora do ar vira falha de estágio no `health`, não derruba o ciclo (prova: 269 linhas apagadas de 2026-11-30, `b3o prepare` gravou **269 linhas em 13,9 s** na v3/v4 (11,7 s na primeira medição) com o mesmo sha do backfill; estágios 7b/8b/8c/9d exercitados em `b3o prepare`)
- [x] série ajustada conferida em 3 papéis com provento conhecido (um deles VALE3): o fator de cada data ex bate com `1 − D/C_prev` calculado à mão; nenhum ajuste usa provento publicado depois da sessão (prova: `scripts/f15_slow_path.py --all`, 46 casos, pior **3,80e-13**; caminho lento do `adjust_late_publication` provado com evento republicado em memória — `div_ttm` cai exatamente R$ 0,29642144 e a razão dos `ret_20d` = `f_total/f_outros` = 0,9902663331013041)
- [x] `f15_recalc.py` (sem importar `b3o`) reproduz, para PETR4, VALE3 e ITUB4 na última sessão, `rsi14`, `atr14_pct`, `adx14`, `bb_pct_b`, `beta_252`, `skew_252`, `max_drawdown_252_pct` e `div_yield_ttm_pct` com diferença ≤ 1e-6 (medido: pior **2,49e-14**)
- [x] `context` responde para todos os papéis do universo da última sessão em < 3 s cada (medido no `context_smoke`), com envelope, `stock_version` (igual ao `health` quando o papel tem linha em `metrics_stock`; `null` + `stock_metrics_missing` quando o papel não teve barra na sessão — contrato §6) e teto de 200 KB; ticker inexistente → `ticker_not_found` (medido em 01/12/2026: **14/14 critérios PASS** em **816,0 s**, **271** papéis, pior **1,86 s**, maior **6.244 bytes**, `sem_linha=2` — CPOF11/HBCR11 sem barra em 30/11 → `null` + `stock_metrics_missing`, `metrics_stock` 269 = 271 − 2; com linha, `stock_version` = `health` (4 × 4); `sections=price` 200 com `events_ahead []` e `events_horizon_days=45`; `HTTP == MCP` com 0 divergências)
- [x] `iv_vs_rv_fwd` não usa janela aberta: para uma sessão `d`, nenhuma `s` com menos de 30 barras até `d` entra (verificado no smoke) — **medido: `n=216` = esperado `216`, abertas `29`**; a âncora são as últimas **252 barras do papel** (contrato §4.5.1), não as 252 datas com IV
- [x] `roundtrip_vol_pts` aparece em `chain` e `series`; conferido à mão em 3 séries (`spread/vega`): PETRX419 **0,61374**, PETRL44 **0,804865**, PETRM427 **1,11971** (mão 0,613741676 / 0,804872159 / 1,119716339 — a diferença é o `vega_brl` de 6 casas no JSON). Era **bug**: o `SeriesDetail` calculava e o `series_payload` não serializava
- [x] `mcp_smoke` verde com 9 tools; `structure_smoke`, `liquid_smoke`, `positions_smoke` e `journal_smoke` seguem verdes — **medido em 01/12/2026: `mcp_smoke` 84/84 (70 + 14 da F15.18; 9,3 s na rodada de 70) com as 9 tools (health, screen, underlying, chain, series, events, positions, structure_eval, context), e os 14 critérios novos cobrem a exposição do bloco `stock` no `underlying` e do `include_stock` no `screen`; `structure_smoke` 93/93 em 22,9 s; `liquid_smoke` 24/24 em 1,6 s; `positions_smoke` 49/49 em 16,4 s; `journal_smoke` 43/43 em 15,1 s**
- [x] nenhum texto de tool, campo ou verbete usa vocabulário preditivo (grep por "sinal", "compra", "venda", "alvo", "probabilidade", "caro", "barato" no diff: as 8 ocorrências são avisos que **negam** — “nenhum campo é alvo, probabilidade, nota, ranking ou taxa de acerto”, “sem fração de positivos”, “comparação entre papéis é ranking e fica fora” — mais o “spread de compra e venda” do bid/ask)
- [x] todo campo novo tem verbete no glossário (37 verbetes no `# Nível 4`); spec §15 e ADR-077…086 escritas; descobertas sobre o dado no `AGENTS.md`
- [x] revisão independente (F15.17) sem achado aberto de severidade alta — `docs/relatorios/2026-12-01-f15-revisao-2.md` e `…-revisao-3.md`: veredito literal **"SEM ACHADO ABERTO DE SEVERIDADE ALTA"** nas duas rodadas (os 4 altos fechados; os médios 5/6 e os baixos R3/R4/R7/R8/N1–N5 foram corrigidos na retomada 3 — §11.5 do relatório)

## F16 - cobertura, custo e executabilidade (02/12/2026)

**Objetivo:** fazer o produto **medir** o que diz medir — cobertura da sessão, origem do forward,
custo de execução, liquidez da perna — e entregar o motor de P&L de posição como biblioteca
descritiva. **Fonte:** `docs/plano-cobertura-e-execucao.md` (contrato original). **Fase F
(protocolo de hipótese pré-registrada) ficou fora por decisão do dono:** é calendário e amostra
prospectiva, não código desta rodada. `model_version` sobe **8 → 9** só pela Fase A; as fases
0/C/D/E não gravam no lake.

### Ordem e dependências (copiada do plano)

| Ordem | Fase | Depende de | Por que nessa posição | Estado |
|---|---|---|---|---|
| 1 | **0 — visibilidade** | — | Barata; sem ela o resto é invisível | entregue |
| 2 | **A — bracket 30d** | 0 | Desbloqueia toda métrica de IV | entregue (modelo 9) |
| 3 | **B — dados** | — | Independente; OI sustenta DTL e Fase D | parcial |
| 4 | **C — custo** | — | Independente; pré-requisito de E | entregue |
| 5 | **D — executabilidade** | B (OI), C | Pré-requisito de E | entregue |
| 6 | **E — motor** | C, D | O trabalho maior | entregue como biblioteca |
| 7 | **F — protocolo** | E | Começa em paralelo: é calendário, não código | **fora** (decisão do dono) |

### O que foi entregue

- **Fase 0:** `Health.coverage` dentro do cálculo cacheado do `health` (a chave agora dá `stat` no
  `raw_cotahist` do ano), `QueryService.coverage(refdate)`, `ScreenBundle`/`ScreenSummary.coverage`
  e rodapé no `b3o screen`/markdown; piso `IV_ATM_COVERAGE_LOW_PCT = 10,0` e flag de sessão
  `iv_atm_coverage_low`.
- **Fase A:** escada do forward do modelo 9 — 3+ pares intacto; exatamente 2 pares com carry a
  ±2,0 p.p. a.a. (`two_pairs`); 0/1 par (ou 2 rejeitado) por carry da curva (`carry`, `q = 0`);
  forward de paridade rejeitado continua `null` + `forward_outlier`. A2 não foi necessária.
- **Fase B:** OI defasado segue `null` + `oi_unavailable` (decisão do dono); `lending`
  `Nenhum resultado` deixa de ser `bad_data` (`published = False`, dia pendente); IPCA ref. 12/2026
  corrigido para **2027-01-12** com `valid_until` novo.
- **Fase C:** `derive/cost.py` puro + config `costs:` com `source`/`as_of`; opção 0,1340% e à vista
  0,0300% sobre o financeiro; registro incluído; corretagem R$ 0,00 declarada; slippage proxy; ida e
  volta = 2 travessias; spread cheio; `cost` e `net_*` no `structure_eval`.
- **Fase D:** bloco `executability` sempre presente; `liquid_only` default `false` vira gate e
  devolve `no_executable_legs` (HTTP 409); motivo por perna; `n_liquid_series` lido de
  `metrics_series`; `size_above_volume` é proxy e não bloqueia.
- **Fase E:** `derive/strategy.py` puro (`strategy_version = 1`): `PositionSpec`/`LegSpec`,
  `PositionPath`/`LegPath`, `daily_pnl`, `pnl_at_expiry`, `metrics`, `capacity`,
  `position_vega_brl`, `cost_breakeven_vol_points` e as três baselines canônicas. Sem rota/tool/CLI.

### Aceitação — estado honesto

- [x] **Fase 0 — cobertura visível.** `health` mostra `underlying`/`series`/`raw_series` e a flag;
  `screen` mostra o rodapé. Medição de aceitação (antes do modelo 9): 01/12 **7/171**,
  30/11 **57/169**, `is_liquid` **94/11.631**, `raw_series` **11.633**. No lake de hoje (modelo 9) o
  mesmo campo mostra **46/171** e **111/169** — a diferença é a Fase A, não regressão. Nenhum campo
  existente mudou de valor por causa da Fase 0.
- [x] **Fase A — cobertura mediana ≥ 80.** Mediana **31 → 84** papéis; pior sessão **5 → 40**
  (2025-03-10, 40/150); **0** sessões com ≤ 10 (antes **74**); máximo **127**; por ano 2024 **77**,
  2025 **84**, 2026 **96**; 2025-12-02 **7 → 58/164**. `no_30d_bracket` continua em **63.469**
  papel-sessões.
- [ ] **Fase A — "zero mudança de número" nas sessões que já tinham valor.** **Parcial.** Ficaram
  idênticos `iv_atm_30d`, `vrp`, rank/percentil, `rr25` e a IV das séries existentes. Mudaram em
  poucos papéis `ts_slope_30_90` (VALE3 −3,231139 → −2,835436), `forward_30d`/
  `implied_div_yield_30d` (BBDC4) e `exp_move_1s`/straddle do termo, porque o bracket de 30/90 dias
  passou a incluir vencimento que ganhou forward; `rr25` de HAPV3 virou `null` (vencimento sem 5
  strikes na banda). É a regra do plano (fórmula mudou → `model_version` novo + backfill), mas o
  critério literal "zero mudança" **não** foi cumprido.
- [x] **Fase B — OI e `days_to_liquidate`.** O OI de **2026-12-01** está publicado (**38.434 séries,
  3.041.224 bytes**); o `prepare` de 02/12 ingeriu a sessão e `b3o metrics --date 2026-12-01`
  (7 s) incorporou o OI que chegou depois da métrica: `days_to_liquidate` **171/171** em 01/12
  (era 0/171) e **169/169** em 30/11, com `iv_atm_30d` inalterado (46/171). 02/12 e 28/11 ainda
  respondiam `Nenhum resultado` na verificação.
- [ ] **Fase B — `lending` sem `bad_data` por duas sessões.** **Parcial.** Código corrigido (`published=False`,
  sem escritor, dia pendente); falta a **segunda** sessão para fechar o critério.
- [ ] **Fase B — `macro_calendar.stale = false`.** **Não cumprido.** IPCA ref. 12/2026 corrigido
  para **2027-01-12**, `valid_until = 2027-01-12`, **41 dias**; o limiar é **60 dias**, então
  `stale = true` permanece. Pendência do dono (esperar o IBGE ou rever o limiar).
- [x] **Fase C — custo reproduzido à mão.** PETRL44, 100 ações, prêmio R$ 88,00: **R$ 7,32384**
  (spread R$ 7,00 + tarifas R$ 0,23584 + slippage R$ 0,088), **8,3225%** do prêmio, diferença **0**;
  `PETRA454` (`bid = 0`) → `null` + `["cost_incomplete","no_book"]`; config ausente → `null` +
  `cost_not_configured`; só ação → `no_premium`.
- [x] **Fase D — gate devolve exatamente as líquidas.** PETR4 em 01/12: **6 entre 603**
  (`PETRA45`, `PETRL436`, `PETRL44`, `PETRL464`, `PETRM427`, `PETRX653`); ITUB4 **340/0** →
  `no_executable_legs` quando há perna de opção; nenhum caminho devolve perna ilíquida sem
  `illiquid_leg`.
- [x] **Fase E — payoff e posição batem campo a campo.** Cinco formas × `structure_eval` com
  diferença **0.0** em todos os pontos publicados; 100 PETRL44 30/11 → 01/12 bruto R$ 9,00, custos
  R$ 1,64536 + R$ 3,66192, líquido **R$ 3,69272**; perna sem negócio `mark_stale` (marca 61,00, P&L
  0); pós-vencimento `settled_at_expiry` (177,00); break-even put caixa **3,5558106272030536 pts** e
  straddle **6,655181363331618 pts**; baseline ATM K **42,41**, capacidade **9.679,546762589927×**.
  Varredura de identificadores: zero vocabulário preditivo.
- [x] **Docs e tipos:** glossário `# Nível 5` (22 verbetes), spec §16–§21 e remissões em §6.2/§6.4,
  ADR-087…092, este bloco, `AGENTS.md` e tipos do frontend.

### Pendências do dono (não são tarefa de código desta rodada)

1. **Macro `stale`:** aguardar o IBGE publicar fevereiro/2027 ou rever o limiar de 60 dias; a regra
   atual não muda e não se inventa data.
2. **`lending` por duas sessões:** o critério só fecha com o segundo ciclo sem `bad_data`.
3. **Diário/F:** 30 sessões consecutivas com decisão e ≥ 10 previsões avaliadas; a Fase F só começa
   com pré-registro escrito e commitado antes da execução.
4. **Reabrir ou não o portão:** o F1b segue **não passou** (ADR-023/024); nada da F16 autoriza
   reabrir. A decisão é do dono, com ADR nova e amostra fora da amostra.

---

## F17 — tudo que a decisão precisa, numa leitura (pedido do dono, 02/12/2026)

**Objetivo:** o b3o entrega **toda informação relevante para decidir** uma operação de swing em
opções — sem dizer qual. Continua descritivo (ADR-023/024): nenhum campo é sinal, alvo,
probabilidade ou nota. Muda o que falta, não o que já existe: `model_version` só sobe se uma tarefa
gravar fórmula nova em `metrics_*`.

**Por que agora (medido na leitura de 01/12/2026, sessão do agente):** para responder "o que olhar
amanhã" foram precisas **8 chamadas** e ~**260 KB**; o `screen` lista em ordem alfabética 271 papéis
dos quais **116** não têm opção, e os **23** com série líquida (soma **92** de **94** `is_liquid`)
só aparecem lendo as 5 páginas. A `chain` não traz volume, negócios nem posição em aberto da série;
o VRP de **46/46** papéis está negativo (mediana **−46,8**, z entre −2 e −4) porque rv30/rv60 ainda
contêm o choque de 26/10 (rv20 de BOVA11 **23,2** × IV **21,8**); o calendário macro está `stale`
com Copom/FOMC em 09/12.

### As perguntas da decisão e onde cada resposta mora

| # | Pergunta | Hoje | Falta (tarefa) |
|---|---|---|---|
| 1 | O dado é confiável hoje? | `health`, `coverage`, flags | macro sem atualização (F17.7) |
| 2 | Consigo entrar e sair? | `is_liquid`, spread, `roundtrip_vol_pts`, custo F16 | volume, negócios 5d e OI **por série** (F17.2) |
| 3 | O que o mercado precifica? | IV 30d, termo, smile, `exp_move` | IV do semanal e do mensal mais próximos no `screen` (F17.3); movimento implícito até cada evento (F17.6) |
| 4 | O que está acontecendo de fato? | rv20/30/60, `stock`, `context` | leitura limpa da janela contaminada (F17.4) |
| 5 | Isso é alto ou baixo para o papel? | percentil da IV | percentil de skew, borboleta e termo (F17.5) |
| 6 | O que vem pela frente? | `events_ahead` por papel | data ex antes do vencimento na série (F17.2); agenda única do universo (F17.9) |
| 7 | O que mudou desde ontem? | `context.changes` por papel | variação d/d de IV, skew e OI no `screen` (F17.8) |
| 8 | O que eu já tenho? | `positions`, diário | entra no `brief` (F17.9) |

| ID | Tarefa | Depende de | Est. |
|---|---|---|---|
| F17.0 | [x] Contrato `docs/contratos/f17.md`: cada campo novo com fórmula, unidade, flag de ausência e verbete | — | 2 h |
| F17.1 | `screen`: `has_options`, `min_liquid_series`, `fields` (recorte de colunas) e `sort` só por chave neutra (`ticker`, `n_liquid_series`, `next_event_date`) | F17.0 | 1 h 30 |
| F17.2 | `chain`/`series`: `volume_brl`, `trades`, `trades_5d`, `oi_qty` (unidade do ativo-objeto), `oi_change_1d`/`_5d`, `oi_refdate`, flag `ex_div_before_expiry` (provento **declarado** com data ex ≤ vencimento) | F17.0 | 3 h |
| F17.3 | `screen`/`underlying`: `iv_atm_front_weekly`, `iv_atm_front_monthly`, com `du`, `n_liquid_strikes` e `exp_move_1s` de cada um, lidos de `metrics_term` | F17.0 | 2 h |
| F17.4 | `vrp_rv20` (IV − rv20) e, por janela, `rv_shock_exits_on` (sessão em que o dia de choque sai da janela de 20/30/60) — sem excluir o dia (ADR-034) | F17.0 | 2 h |
| F17.5 | `rr25_pct_252`, `bfly25_pct_252`, `ts_slope_pct_252` (mesma regra do percentil da IV: só modelo corrente, janela completa ou `null` + `warmup_short`) | F17.0 | 2 h |
| F17.6 | Movimento implícito até o evento: variância a termo entre os vencimentos que cercam cada evento de `events_ahead` (resultado, Copom, FOMC, IPCA) e o movimento realizado nas N ocorrências anteriores do mesmo tipo; `null` + `no_event_bracket` sem par de vencimentos | F17.0, F17.3 | 4 h |
| F17.7 | Calendário macro: leitura das páginas oficiais já listadas no YAML no `prepare-watch`; data só entra se lida na fonte; `health` com erro `macro_calendar_expired` quando vencer | — | 3 h |
| F17.8 | `screen.changes`: Δ1d de `iv_atm_30d`, `rr25`, `n_liquid_series` e OI total do papel, contra a sessão anterior do lake | F17.2, F17.5 | 1 h 30 |
| F17.9 | Tool MCP + rota `brief`: saúde e cobertura, posições abertas, papéis com série líquida (com F17.3/F17.4), agenda do universo nos próximos N pregões e `changes`; ordem fixa e declarada, sem ranking por métrica | F17.1–F17.8 | 3 h |
| F17.10 | Verbetes, spec, ADRs, `AGENTS.md`, smokes (`mcp_smoke` com 10 tools, `brief_smoke`), recálculo independente de 1 campo por tarefa | todas | 3 h |
| F17.11 | Revisão independente (outro agente, read-only) contra o contrato | F17.10 | 1 h |

**Fora da F17 sem decisão do dono (cada uma pede ADR):**
- ordenar o `screen` por IV, VRP ou percentil — é ranking entre papéis (ADR-024; F15 deixou fora);
- distribuição histórica de P&L de estruturas — fica a um passo do sinal barrado no F1b (P-L);
- probabilidade de lucro, densidade neutra ao risco — anti-objetivo;
- preço vivo — regra 2; se entrar, só para marcação, nunca em IV/forward/grega;
- notícias e fundamentos — anti-objetivo.

**Aceitação F17** (marcar só quando o critério passar no dado real):
- [ ] `screen?has_options=true&min_liquid_series=1` em 2026-12-01 devolve exatamente os papéis com `n_liquid_series ≥ 1` (referência da leitura: **23** papéis, soma **92**; a diferença para os **94** `is_liquid` do `coverage` precisa ser explicada — série de papel fora do universo — antes de marcar); sem parâmetros, o `screen` sai byte a byte igual ao de antes
- [ ] `chain` de PETR4 18/12 traz `volume_brl` igual a `raw.volume/100` e `oi_qty` igual à linha do CSV do BDI da mesma série, conferidos à mão em 3 séries; série sem OI → `null` + `oi_unavailable`, nunca 0
- [ ] `iv_atm_front_monthly` de PETR4 em 01/12 = `iv_atm` do 18/12 em `metrics_term` (**33,461781**); `iv_atm_front_weekly` = 11/12 (**35,465998**), com o 04/12 sem IV registrado como motivo, não pulado em silêncio
- [ ] `rv_shock_exits_on` de BOVA11 para a janela de 20 confere com a contagem à mão de pregões a partir de 2026-10-26 no calendário do lake
- [ ] percentis F17.5 reproduzidos por script independente (sem importar `b3o`) em PETR4/VALE3/BBAS3 com diferença ≤ 1e-9
- [ ] F17.6 em VALE3/PETR4 para o Copom de 09/12: variância a termo recalculada à mão a partir dos dois vencimentos que cercam a data; evento sem par de vencimentos → `null` + `no_event_bracket`
- [ ] calendário macro: `stale`/`next_event` pela sessão do lake (não pelo relógio), cobertura por tipo no `health`, `macro_refresh.py` só acrescenta data lida na fonte oficial (sondagem gravada); `stale = false` depende do IBGE publicar e do limiar (pendência 1 da F16) — não se marca por data digitada
- [ ] `brief` responde em < 10 s e < 60 KB, com `as_of_session`/`model_version`, e substitui as 8 chamadas da leitura de 01/12 (mesmos números, conferidos campo a campo)
- [ ] grep sem vocabulário preditivo nos campos, tools e verbetes novos; todo campo novo com verbete
- [ ] revisão independente sem achado alto aberto

**Estado da F17 (02/12/2026):** F17.0 `c3bfa15`/`fc2ca79` (contrato, com `exits_on = p + W − 1` e
janela do percentil de skew em 252 sessões / ≥ 60 valores); P1 (F17.1/F17.2) `d274ee1`; P2
(F17.3–F17.5) `1105724`; P3 (F17.6, F17.7 e o ajuste do percentil) commitado em 02/12/2026. Faltam
P4 (F17.8, F17.9, a correção do `rv20_pts` do `context` e a **fórmula revista do `implied_move_pct`** — contrato §6.4) e P5 (F17.10/F17.11). O que ficou de fora
da F17 entrou na **F18**, por decisão do dono.

---

## F18 — todos os ajustes que ficaram fora da F17 (decisão do dono, 02/12/2026)

**Objetivo:** fechar as lacunas de dado, os achados laterais e a interface da F17, e abrir as
expansões que o plano tinha deixado fora (ordenação por métrica, probabilidade neutra ao risco,
histórico de estruturas, preço vivo, notícias e fundamentos) — **com fonte medida antes de
qualquer código** e com as regras do `AGENTS.md` intactas: o Python calcula, nenhum número nasce de
LLM, EOD é o dado das métricas, falha explícita, `model_version` sobe a cada fórmula.

**Pré-requisito:** F17 inteira fechada (P3–P5). A F18 começa pelo portão de fontes (F18.0) e pelas
ADRs (F18.1); **item sem fonte medida é cortado e registrado**, nunca preenchido à mão.

**Contrato:** `docs/contratos/f18.md` (escrito na F18.1, com o resultado da sondagem).

### F18.0 — portão de fontes (antes de tudo)

Sondagem **de dentro do container** (`podman compose run --rm test python - < probe.py`), um
registro por fonte em `data/out/f18-fontes-AAAA-MM-DD.json` com `status` (`ok`/`partial`/`fail`),
URL, formato, janela histórica, colunas, latência e uma amostra. Nenhuma fonte entra sem `ok` ou
`partial` com o limite escrito.

| # | Necessidade | Fonte candidata (oficial primeiro) | O que medir | Se falhar |
|---|---|---|---|---|
| S1 | OI publicado depois do COTAHIST | BDI `arquivos.b3.com.br/bdi` — status de publicação da tabela `OpenPositionsEquities` (AGENTS: "consulte o status, não force data pelo calendário") | endpoint de status, horário típico de `Published`, se dá para sondar a cada hora | segue manual (`b3o metrics --date`) e o `health` avisa |
| S2 | número de negócios acima de 99.999 | BDI — tabela diária de negócios por instrumento (procurar no catálogo do BDI uma tabela com `TckrSymb` + quantidade de negócios) | colunas, janela, se bate com o COTAHIST abaixo de 99.999 | mantém `trades_truncated` e o volume como fonte |
| S3 | IPCA de 2027 | IBGE `servicodados.ibge.gov.br/api/v3/calendario` (produto IPCA) | datas futuras publicadas, formato | segue a página do produto (só datas lidas) |
| S4 | payroll (EUA) | `api.bls.gov` (API pública) ou o calendário do DOL; a página `bls.gov/schedule` deu 403 | resposta ao container, datas futuras | fica fora, registrado |
| S5 | notícias/fatos relevantes | CVM `dados.cvm.gov.br/dados/CIA_ABERTA/DOC/IPE/` (fatos relevantes, comunicados, avisos) | arquivo por ano, colunas (CNPJ, data de entrega, categoria, assunto, link), atraso de publicação | corta notícias |
| S6 | fundamentos | CVM DFP/ITR **demonstrações** (`…/DOC/DFP/DADOS/` e `…/ITR/DADOS/`, membros BPA/BPP/DRE/DFC/DVA) — o lake já usa só o índice | contas (receita, lucro líquido, PL, dívida bruta, caixa), versões, consolidado × individual | corta fundamentos |
| S7 | preço vivo (só marcação) | B3 `cotacao.b3.com.br/mds/api/v1/instrumentQuotation` (AGENTS: sem timestamp); brapi `api/quote` (só spot) | timestamp/atraso declarado, limite de chamadas, cobertura de opções | **sem timestamp confiável = corta** (regra 2: preço sem hora não marca nada) |
| S8 | skew com mais cobertura | lake (sem fonte nova): medir quantas papel-sessões teriam `rr25` usando o vencimento mais próximo com ≥ 5 strikes na banda, não só o primeiro | ganho de cobertura por ano | mantém a regra atual |

**Critério F18.0:** JSON gravado com as 8 linhas; o `docs/contratos/f18.md` corta ou limita cada
item conforme o status; nada da F18 usa fonte sem registro ali.

### F18.1 — ADRs das decisões do dono

**Escritas em 02/12/2026:** ADR-093…096 (F17) e ADR-097…105 (F18) em `docs/decisoes.md`. Na F18.1 cada uma é revista com o resultado do F18.0 (fonte que falhou → ADR marcada "cortada"). Uma ADR por expansão, cada uma com o limite que mantém as regras: ordenação por métrica
(apresentação, não recomendação — revisa a ADR-024 nesse ponto); probabilidade neutra ao risco
(rótulo obrigatório "medida neutra ao risco, não é previsão"); histórico de estruturas
(pré-registro escrito e commitado **antes** de rodar, amostra fora da amostra, sem otimizar
parâmetro no mesmo dado — P-L); preço vivo (tabela separada do lake, nunca entra em IV, forward,
grega ou métrica; só marcação da Carteira); notícias (dado CVM, sem resumo ou sentimento por LLM);
fundamentos (contas da CVM, fórmula em Python, verbete por indicador). Atualizar **Anti-objetivos**
e o `AGENTS.md` com o que foi reaberto.

### Tarefas

| ID | Tarefa | Depende de | Est. |
|---|---|---|---|
| F18.0 | Portão de fontes S1–S8 | F17 | 3 h |
| F18.1 | Contrato `f18.md` + ADRs + Anti-objetivos | F18.0 | 2 h |
| **Lacunas de dado** | | | |
| F18.2 | OI tardio: o `prepare-watch` consulta o status do BDI e, quando o OI da sessão já com métrica é publicado, roda o recálculo da sessão (`metrics --date`) uma vez; `health` mostra `oi_pending_session` | S1 | 3 h |
| F18.3 | Negócios sem truncamento: tabela do BDI → `trades_full` na `chain`/`series`/liquidez quando a fonte cobre; senão `trades_truncated` continua | S2 | 3 h |
| F18.4 | Calendário macro: o YAML mora **dentro da imagem** (`src/b3o/data`), então o `macro_refresh.py` da F17.7 roda à mão no `test`; mover a agenda para um arquivo no lake (`/data/macro_calendar.yaml`, com o da imagem como semente) e ligar o refresh no `prepare-watch`, só para IPCA (IBGE `/api/v3/calendario/9256`, filtrando `produto_id`) e FOMC (HTML do Fed). **Payroll cortado (S4 `fail`); Copom sem leitor automático (fonte não sondada)** — `f18.md` §2 | S3 | 2 h |
| F18.5 | Skew com cobertura maior: `rr25`/`bfly25` no vencimento de hoje quando ele tem `rr25`, senão no de `|t − 30/252|` mínimo com `rr25` (ADR-104 revista; `skew_maturity`/`skew_t` gravados; `front_*` continua do ATM) → **`model_version` 10** + backfill integral; valores das sessões que já tinham `rr25` no mesmo vencimento ficam iguais | S8 | 4 h |
| **Achados laterais** | | | |
| F18.6 | Parar de calcular e gravar `signal_class` (coluna fica nula; junto com o backfill do F18.5, sem backfill próprio) | F18.5 | 1 h |
| F18.7 | `series.history[].close_brl` passa a ser o fechamento da barra (hoje é o `mid` da métrica); `mid_brl` continua o gravado | — | 1 h |
| F18.8 | Docstring do `screen` (`max_rows=0`) e `api.ts` com `roundtrip_vol_pts` em `ChainRow`/`SeriesDetail` | — | 30 min |
| **Interface (PWA)** | | | |
| F18.9 | Tela **Manhã** (rota nova) sobre o `brief`: saúde, carteira, papéis com série líquida, agenda e mudanças | F17.9 | 4 h |
| F18.10 | Hoje: filtro "com série líquida" e ordem por liquidez (F17.1); blocos `fronts`/`vol_clean`/`changes` na tabela | F17 | 3 h |
| F18.11 | Ticker: vencimentos reais, saída do choque, percentis de skew, `event_moves`, notícias e fundamentos (quando existirem) | F17, F18.15/16 | 4 h |
| F18.12 | Cadeia: volume, negócios, OI e ΔOI, aviso de data ex antes do vencimento, probabilidade neutra ao risco (F18.14) | F17.2, F18.14 | 3 h |
| **Expansões (com ADR)** | | | |
| F18.13 | Ordenação do `screen` por métrica (`iv_atm_30d`, `iv_pct_252`, `vrp_rv20_pts`, `rr25_pct_252`, `days_to_liquidate`), asc/desc, com nota fixa de que a ordem é apresentação | F18.1 | 1 h 30 |
| F18.14 | Probabilidade neutra ao risco por série (`p_itm_rn = N(±d2)` do Black-76 com a IV da série) e por estrutura (probabilidade de terminar acima do breakeven com a IV ATM do vencimento) no `chain`/`structure_eval`; verbete com o rótulo | F18.1 | 3 h |
| F18.15 | Histórico de estruturas: pré-registro em `docs/preregistro/f18-estruturas.md` (estruturas, delta, prazo, regra de saída, amostra 2024–2025 × 2026) commitado antes; depois `b3o struct-history` com o motor da F16 (`derive/strategy.py`) → distribuição de P&L líquido de custo por estrutura e papel; sem taxa de acerto como classe | F18.1, F16 | 6 h |
| F18.16 | Notícias: ingestão IPE da CVM → tabela `filings` (CNPJ→papel pelo mapa do F0), eventos no `context.events_ahead`/passados e no `brief` (data, categoria, assunto, link) | S5, F18.1 | 4 h |
| F18.17 | Fundamentos: ingestão DFP/ITR → `fundamentals` por papel e trimestre (receita, lucro, margem, dívida líquida, PL, ROE, P/L com o preço EOD); seção `fundamentals` no `context` | S6, F18.1 | 6 h |
| ~~F18.18~~ | ~~Preço vivo para marcação~~ — **cortada** no F18.0 (S7 sem hora da cotação e sem opção; ADR-101) | — | — |
| **Fecho** | | | |
| F18.19 | Glossário, spec, `AGENTS.md`, tipos, smokes (`mcp_smoke` com as tools novas), recálculo independente por tarefa, validação da UI no navegador (zero erro de console) | todas | 4 h |
| F18.20 | Revisão independente (outro agente, read-only) | F18.19 | 1 h |

**Aceitação F18** (marcar só quando o critério passar no dado real):
- [x] F18.0: `data/out/f18-fontes-*.json` com S1–S8; cada item da F18 aponta para a linha da fonte ou foi cortado no contrato — **feito (03/12/2026):** `data/out/f18-fontes-2026-12-03.json` (S1/S5/S6/S8 `ok`, S2/S3 `partial`, S4/S7 `fail`), `docs/contratos/f18.md` §1–§2 (preço vivo e payroll cortados, Copom sem leitor), ADR-097…105 revistas
- [x] F18.2: numa sessão em que o OI chegou depois do `prepare`, o `days_to_liquidate` da sessão é preenchido sem comando manual (log do watch), com `iv_atm_30d` inalterado — **feito (03/12/2026):** o watch (atalho "nada novo", COTAHIST 304) sondou o BDI e reparou **2026-12-02**: log `oi tardio 2026-12-02: BDI publicado (38886 linha(s), status Republished (errata)) — OI importado (38886 série(s)) e metrics recalculada (166 papel(is))`; `days_to_liquidate` **0 → 166/166**; `metrics_series`/`metrics_term` da sessão **EXCEPT ALL 0/0**, `iv_atm_30d` **0/0** e todas as outras colunas de `metrics_underlying` **0/0** contra o retrato anterior (`data/out/f18-2-2026-12-03/before.json` e `compare.json`, script `backend/scripts/f18_2_proof.py`, sem importar `b3o`); no momento do reparo a partição inteira de `metrics_series` deu **0/0** — o reparo seguinte (11/05) tirou `t_estimated` de 2 séries IBOV daquela sessão antiga com valor igual (AGENTS, F18.2), por isso o script compara a sessão-alvo. `health.oi_pending_session` passou de **2026-12-02** para **2026-11-05** (também reparada no ciclo seguinte: 44.730 séries, 164 papéis) e depois **2026-11-04**, onde o BDI responde `pageCount 0` e a sessão fica pendente.
- [x] F18.3: `trades_full` igual ao COTAHIST em 3 séries abaixo de 100 mil e maior que 100 mil em B3SA3/BOVA11 (referência: B3SA3 27/11 = 113.724 no BDI/OBM); `trades_truncated` refeita a partir do BDI (a regra `= 99999` da F17 nunca dispara — `f18.md` §2) — **feito (03/12/2026):** tabela `trades_bdi` com as **21 sessões** da janela (315.552 linhas; primeira carga em blocos de 5 sessões), `trades_full` na `chain`/`series`/`liquid` e `trades_full_unavailable` sem linha; B3SA3 **113.724** (COTAHIST 13.698), BOVA11 **120.834** (20.793); PETRL44 **829**, PETRL436 **332**, PETRX449 **268** (iguais ao COTAHIST); prova independente `data/out/f18-3-2026-12-03/f18-3-proof.json` (`backend/scripts/f18_3_proof.py`, sem `b3o`, baixa o CSV do BDI e confere a API), `health.f15.trades_bdi` sem lacuna; smokes mcp 91/91, liquid 24/24, brief 30/30, context 14/14, f17_recalc 51/51
- [x] F18.4: datas novas no YAML com URL oficial por linha, lidas pelo script; nenhuma digitada — **feito (03/12/2026):** agenda em **`/data/macro_calendar.yaml`** (semente da imagem copiada no primeiro uso) e refresh no `prepare-watch` **1×/dia** (`macro_refresh_state.json`), log `agenda 0 data(s) nova(s) · IPCA ok · FOMC ok · valid_until 2027-01-12`; só IPCA (IBGE API, `produto_id 9256`) e FOMC (HTML do Fed), Copom sem leitor e payroll cortado; prova `data/out/f18-4-2026-12-03/f18-4-proof.json` (`backend/scripts/f18_4_proof.py`): agenda de teste capenga → **26 datas novas**, cada uma presente na fonte baixada de novo e com a URL oficial, linha de Copom e IPCA antigo preservadas byte a byte, `valid_until` subiu, segunda rodada do dia pulada, YAML real do lake com 36 eventos todos com URL
- [x] F18.5 (+ F18.6): modelo 10 no lake inteiro (backfill exit 0, **730 sessões**, 508,9 s, RSS 2.154 MB); cobertura de `rr25` **10.330 → 19.979** linhas (**8,740386% → 16,904566%**, +9.649, referência S8 8,74% → 16,9%) — por ano: 2024 7,18→13,42%, 2025 8,78→17,22%, 2026 10,35→20,28%; **todas** as papel-sessões com `rr25` no modelo 9 ficam com `rr25`/`bfly25` iguais (`EXCEPT ALL` 0/0 nos dois sentidos), e os três campos `front_*` também (`EXCEPT ALL` 0/0 em todas as linhas); `signal_class` nulo em 118.187/118.187 linhas. Prova `backend/scripts/f18_5_proof.py` e `data/out/f18-5-2026-12-03/{before,compare}.json`, sem importar `b3o` — **feito (03/12/2026)**
- [ ] F18.6–F18.8: `signal_class` nulo em todo o modelo 10; `close_brl` do histórico = `raw.close` em 3 pontos; `tsc --noEmit` verde
- [ ] F18.9–F18.12: telas no navegador em 412/1280 px sem overflow e com zero erro de console; cada número da tela igual ao da API
- [x] F18.13: ordem por métrica igual a ordenar a resposta sem ordem à mão; nota de apresentação presente — **feito (03/12/2026):** prova independente `backend/scripts/f18_13_proof.py` (stdlib, sem `b3o`) com **28/28** comparações (7 chaves × 2 sentidos × 2 sessões: 02/12 com `iv_count=48`, 269 linhas, e 11/05 com `iv_count=103`, 285 linhas; **7.756** linhas comparadas), `null` no fim e empate por `underlying` conferidos em todas; `meta.sort_note` exata em todas as páginas ordenadas. Não-regressão **6/6** respostas byte a byte iguais (default `offset=0/60/240`, sem parâmetro, e o legado `sort=n_liquid_series` `offset=0/240`; ex.: 42.518 B, sha `BEF2D6F90FFC…`). Bordas: 119 linhas com `days_to_liquidate` nulo no fim, 5 grupos de empate em `n_liquid_series`, `has_options=false` (119 linhas, IV toda nula) em ordem alfabética estável; `sort`/`order` inválidos (inclusive `p_itm_rn`, `ASC`, `Desc` e `" desc "`) → **400 bad_request** com a lista em HTTP e MCP; `summary.filter.order` publica o valor efetivo em `asc`/`desc`; a chave `vrp_rv20_pts` é a diferença dos componentes já publicados (`rounded_public`/`public_difference` de `api.serialize`, a mesma função de `jsonable`). MCP e HTTP devolveram JSON idêntico com `sort=iv_atm_30d&order=asc`; smokes mcp **91/91**, brief **30/30**, `prepare-watch` parado e religado. Evidência em `data/out/f18-13-2026-12-03/{prova.json,prova.md}`. **`frontend/src/api.ts` (tipo de `meta.sort_note`) fica pendente para o F19.2.**
- [x] F18.14: `p_itm_rn` recalculado à mão em 3 séries (N(d2) com F, K, σ, t gravados) com diferença ≤ 1e-6 — **feito (03/12/2026):** prova independente `backend/scripts/f18_14_proof.py` (sem importar `b3o`; CDF própria com `math.erfc`) em `data/out/f18-14-2026-12-03/{prova.json,prova.md}`. Escolha determinística pelo `/api/screen`/`chain` (3 papéis e 3 vencimentos distintos, call com book PETRL419W1, put com book VALEX553W2, série sem book ITUBL433): piores |Δ| **5,70e−7 / 5,98e−7 / 1,06e−7** contra a API (6 casas). Estruturas reais de PETR4 04/12 (coberta 41,34/above/0,658601; straddle 40,92/below/0,226132 e 42,90/above/0,201708) conferidas com insumos **brutos** do lake (|Δ| ≤ 4,2e−7) e lado validado pelo payoff a ±1 ¢. Propriedade call+put=1: desvio **0** com a mesma `d2` em 12 pares; com a IV de cada série o desvio é 0,180179 (ruído de paridade, registrado no AGENTS). Ausências: `no_iv` (PETRX444W1), `no_forward`+`no_iv` e `no_atm_iv` (ITUBX384W1; **0** séries com IV em vencimento sem forward — caso isolado não existe). Não-regressão: `screen`/`tickers`/`prices` byte a byte iguais (14.771/712/722 B; sha `A89F1861…`/`E3CF71ED…`/`AAD1E74E…`), `health` idêntico fora o carimbo de parede `as_of`, `chain`/`structure` só com as chaves novas, `iv`/gregas com **0** diferença, `model_version` 10 e `structure_version` 1. Smokes mcp **91/91**, structure **93/93**, liquid **24/24**; `tsc --noEmit` + `npm run lint` limpos; `prepare-watch` parado e religado. **Lacuna de contrato:** `metrics_term` não tem `iv_atm` (o valor é a seleção `_atm_row` de `TermRow.iv_atm`) e §6.2 só prevê `no_iv` — `no_forward` é flag nova.
- [ ] F18.15: pré-registro commitado com data anterior ao primeiro `struct-history`; P&L de 3 trades da amostra conferido campo a campo com o motor da F16
- [ ] F18.16/F18.17: 3 documentos IPE e 3 contas DFP/ITR conferidos contra o arquivo da CVM; papel sem mapa → `null` + `filings_unmapped`/`fundamentals_unmapped`
- [x] F18.18: **cortada no F18.0** (S7 `fail`, ADR-101); nada a implementar
- [ ] F18.19/F18.20: smokes verdes, verbetes de todo campo novo, revisão sem achado alto aberto

---

## F19 — funil do universo: ficha de entrada, filtros salvos e histórico condicional (pedido do dono, 03/12/2026)

**Objetivo:** o dono parte de **todas** as opções do universo e chega a poucas séries com regras
**dele**, cada uma com os números da entrada numa linha só, e consegue medir no histórico se as
regras dele já funcionaram. Continua descritivo (ADR-023/024): o b3o não escolhe a série, não dá
nota e não chama nada de "barato". A ordem e o corte vêm de parâmetros e filtros que o dono
escreveu.

**Por que agora (medido na conversa de 03/12/2026):** para escolher uma série de PETR4 o agente
precisou de `brief` (104 KB, estourou o limite e foi lido por `jq`), `underlying` e `chain`, e ainda
calculou à mão breakeven e custo do tempo. O argumento "IV abaixo da rv20" foi usado sem lembrar
que o F1b reprovou exatamente esse sinal (`cheap` 49,8%, abaixo da base). Só **48** dos 166 papéis
com opção têm `iv_atm_30d` e só **93** séries são `is_liquid` na sessão de 02/12.

**Pré-requisito:** F18.13 (ordem por métrica, apresentação) e F18.14 (`p_itm_rn`) **antes** do pacote
A — a ficha usa os dois. F18.15 (histórico de estruturas) é **absorvida** pelo pacote C: o motor e
o pré-registro são os mesmos, com a condição do filtro no lugar da amostra incondicional.

**Contrato:** `docs/contratos/f19.md`, escrito no F19.0, com fórmula, unidade, flag de ausência e
verbete de cada campo. Regras do §0 da F17 e da F18 continuam valendo.

### Decisões do dono antes do código (viram ADR-106…111 no F19.0)

| # | Pergunta | Proposta | ADR |
|---|---|---|---|
| D1 | Preço de entrada da ficha | `ask` da série (quem compra paga o ask); sem book → `close` + flag `entry_from_close`; lado vendido usa `bid` | 106 |
| D2 | O MCP pode gravar? | Sim, **só** filtro salvo (tool `filter_save`), pelo mesmo `QueryService` que serve o `POST /api/filters`; continua append-only no PostgreSQL. Lake segue `read_only` | 107 |
| D3 | Linguagem do filtro | Lista de condições `{field, op, value}` ligadas por **E**; `op ∈ {<, <=, >, >=, =, between, in}`; `field` só da lista branca do contrato; sem OU, sem expressão livre (v1) | 107 |
| D4 | Ordem da ficha por métrica | Permitida como apresentação (estende ADR-099/F18.13), com nota fixa na resposta | 106 |
| D5 | Histórico condicional | Só com pré-registro commitado antes; amostra 2024–2025 × 2026; base incondicional obrigatória ao lado; sem taxa de acerto como classe | 108 |
| D6 | Cobertura da IV | Fallback de vencimento para `iv_atm_30d` → **`model_version` 11** + backfill, só se a sondagem S9 mostrar ganho ≥ 20 papéis | 109 |
| D7 | Faixas de liquidez | `liquidity_tier` A/B/C calculado na leitura; `is_liquid` não muda | 110 |
| D8 | IV relativa | contra BOVA11 já; contra setor só com fonte de setor sondada (S10) | 111 |

### Pacotes (um pacote = um agente = um commit + push)

Ordem e paralelismo: **F19.0** sozinho → **A** e **D-sondagem** e **E1** em paralelo → **B** →
**C** (precisa de B) e **D-backfill** (sozinho na VM) → **F** (interface) → **G** (fecho).

| Pacote | ID | Tarefa | Depende de | Est. |
|---|---|---|---|---|
| **0** | F19.0 | Contrato `f19.md` + ADR-106…111 com as respostas D1–D8 + sondagens S9 (ganho de cobertura da IV no lake) e S10 (fonte de setor: classificação setorial da B3) gravadas em `data/out/f19-fontes-*.json` | F18.13, F18.14 | 3 h |
| **A** ficha | F19.1 | `derive/entry_sheet.py` puro: por série, `entry_price_brl`, `breakeven_brl`, `breakeven_move_pct` (breakeven ÷ spot − 1), `breakeven_move_sigma` (÷ `exp_move_1s` do mesmo vencimento em `metrics_term`), `theta_pct_premium` (θ ÷ preço de entrada), `elasticity` (Δ·S ÷ preço), `roundtrip_cost_pct` (de `derive/cost.py`), `p_itm_rn` (F18.14), `du` | F19.0 | 3 h |
| | F19.2 | `QueryService.entry_sheets`: todas as séries da sessão (padrão `liquidity_tier ≤ B`), com `events_before_expiry` (resultado, Copom, FOMC, IPCA, data ex), fluxo (`oi_qty`, `oi_change_5d_qty`, `trades_5d`, `trades_full`) e filtros por parâmetro (`tickers`, `side`, `du_min/max`, `delta_min/max`, `max_breakeven_sigma`, `max_theta_pct`, `tier`); `sort` neutro (`ticker`, `maturity`) ou por métrica com `meta.sort_note`; paginação antes do teto de 60 KB | F19.1 | 4 h |
| | F19.3 | `GET /api/entry-sheets` + tool MCP `entry_sheet`; verbetes (Nível 7 — funil); `entry_sheet_smoke.py`; recálculo independente de `breakeven_move_sigma` e `theta_pct_premium` em 3 séries (script sem `b3o`) | F19.2 | 3 h |
| **B** filtros | F19.4 | Migration Alembic `0004`: `saved_filter` (id, nome, versão, `definition` jsonb, `created_at`, `archived_at`) append-only — editar = nova versão; validação da lista branca de campos (`screen`, `stock`, `vol_clean`, `skew_pct`, `entry_sheet`) com erro `400` listando os válidos | F19.3 | 3 h |
| | F19.5 | `derive/filters.py` puro (avalia a definição sobre linhas já montadas) + `QueryService.filter_matches(filter, date)` com nível do filtro (`underlying` ou `series`); `GET/POST /api/filters`, `GET /api/filters/{id}/matches`; tools MCP `filters` (listar/avaliar) e `filter_save` (D2) | F19.4 | 4 h |
| | F19.6 | Lote: o `prepare-watch`, depois das métricas da sessão, avalia os filtros ativos e grava `filter_hit` (filtro, versão, sessão, papel/série) no PostgreSQL; `brief` ganha `filters` com os acertos da sessão e o que é novo desde a anterior; `health` mostra `filters_evaluated_session` | F19.5 | 3 h |
| **C** histórico | F19.7 | Pré-registro `docs/preregistro/f19-<filtro>.md` por filtro: estruturas fixas (call ATM ~30 du, put ATM ~30 du, ação), entrada no fechamento da sessão do acerto, saída fixa (vencimento **ou** N sessões **ou** +X/−Y declarados), deduplicação (1 entrada por papel a cada N sessões), amostra 2024–2025 × 2026, `n` mínimo. Commit **antes** de qualquer execução | F19.6 | 2 h |
| | F19.8 | `b3o filter-history --filter <id> --prereg <arquivo>` com o motor `derive/strategy.py`: avalia o filtro sessão a sessão no lake (sem olhar o futuro), monta as trilhas e devolve a distribuição do P&L líquido de custo (n, mediana, quartis, pior, melhor, `void`) por estrutura e amostra, **lado a lado com a base incondicional** (mesmas estruturas em todas as sessões dos mesmos papéis); grava `data/out/filter-history-<id>-<sha do prereg>.json` | F19.7 | 6 h |
| | F19.9 | Tool MCP `filter_history` só **lê** o resultado gravado (não roda sob demanda); resposta traz o sha do pré-registro e a nota "distribuição passada, não previsão" | F19.8 | 2 h |
| **D** cobertura | F19.10 | Sondagem S9 (no F19.0) decide. Se passar: `iv_atm_30d` com fallback para o vencimento de `|t − 30/252|` mínimo com cruzamento ATM e ≥ 5 strikes, `iv_atm_maturity` e flag `iv_atm_fallback_maturity` gravados → **modelo 11** + backfill integral com `app` e `prepare-watch` parados; papel-sessões que já tinham `iv_atm_30d` ficam iguais (`EXCEPT ALL` 0/0) | F19.0 | 4 h |
| | F19.11 | `liquidity_tier` na leitura (D7): A = `is_liquid`; B = ≥ 1 negócio em 5 sessões, book dos dois lados, spread ≤ 20%; C = resto; em `chain`, `series`, `entry_sheet` e `liquid` | F19.0 | 2 h |
| **E** relativa | F19.12 | `iv_rel_bova_pts` (IV ATM 30d do papel − a do BOVA11) e `iv_rel_bova_pct_252` (percentil do próprio diferencial) no `screen` com `include=relative` e no `context` | F19.0 | 2 h |
| | F19.13 | Se S10 passar: mapa papel→setor no lake e `iv_rel_sector_pts` (contra a mediana do setor com ≥ 3 papéis com IV); senão cortado e registrado | F19.12, S10 | 3 h |
| **F** interface | F19.14 | PWA: tela **Funil** (ficha com filtros, ordem e faixa), tela **Filtros** (criar/versionar/ver acertos e histórico gravado) e bloco de filtros na **Manhã** (F18.9) | B, C | 6 h |
| **G** fecho | F19.15 | Glossário, spec, `AGENTS.md` (armadilhas de cada pacote), tipos do front, `mcp_smoke` com as tools novas, `brief` ainda < 60 KB | todos | 3 h |
| | F19.16 | Revisão independente (outro agente, read-only) contra o contrato | F19.15 | 1 h |

**Fora da F19 (cada um pede ADR própria):** alerta no celular (Web Push, backlog); condição com OU
ou expressão livre; rodar `filter-history` sob demanda pelo MCP; qualquer campo chamado de sinal,
nota, alvo ou chance de lucro; otimizar parâmetro de filtro olhando o resultado do histórico
(anti-objetivo: ajustar ruído).

**Aceitação F19** (marcar só quando o critério passar no dado real):
- [x] F19.0: ADR-106…111 com a resposta do dono; `f19-fontes-*.json` com S9 e S10; contrato com verbete de cada campo — **feito e revisado (03/12/2026):** ADR-106/107/108/109/110/111 nas linhas 1356/1367/1378/1388/1407/1417 de `docs/decisoes.md`; `data/out/f19-fontes-2026-12-03.json` (script `backend/scripts/f19_probe.py`, sem `b3o`): **S9: 15 papéis na regra estrita (`forward_method ∈ {crossing, two_pairs}`, cruzamento ATM, ≥ 5 strikes) em 02/12/2026 < gatilho ≥ 20 → F19.10 cortado**, `model_version` fica em 10; 1.434/1.712/1.453 papel-sessões (2024/2025/2026). Leituras não autorizadas: forward por qualquer método 66 papéis (7.258/7.553/6.775) e sem exigir forward 66 (7.474/7.785/7.055); os 15 estão contidos nos 66. **Correção registrada:** o texto anterior dizia que 15 "também passava" — falso. S10 **`partial`**, com o dono **autorizando a coleta automatizada** e aceitando o risco dos termos: 353 códigos, 11 setores, 163/269 papéis, 45/48 com IV, 6 setores com ≥ 3; F19.13 segue com refresh semanal e `sector_snapshot_on` na resposta. `docs/contratos/f19.md` declara 43 campos (40 vigentes e 3 do F19.10 cortado), lista branca de 46 em 5 grupos e checklist de 28 verbetes para a F19.15; breakeven corrigido para call `K+P` / put `K−P`. `metrics_*`/`derive/` e `model_version` (10) intactos; `app`/`prepare-watch` parados na sondagem e religados.
- [x] F19.1–F19.3: `entry_sheet` de 02/12 com as 93 séries `is_liquid` presentes no tier A; `breakeven_move_sigma` e `theta_pct_premium` recalculados por fora em PETRA456, PETRL14 e uma série de VALE3 com diferença ≤ 1e-9; resposta < 60 KB por página; `screen` sem parâmetro novo byte a byte igual; `chain`/`series`/`liquid` idênticos exceto `liquidity_tier`/`liquidity_tier_flags`, exigidas pela §3.4/ADR-110 — **feito e medido (03/12/2026):** **93/93** séries `is_liquid` no tier A (`entry_sheet_smoke`, contagem DuckDB independente); recálculo sem `b3o` em **PETRA456, PETRL14, VALEL1**, **6/6** comparações com **|Δ| = 0** (`data/out/f19-a-2026-12-03/recalc.json`); página de 60 linhas com eventos tem **59.983 B** (55 linhas, `next_offset` honesto; 20 linhas = 21.030 B); `screen` (offset 0/60 e `sort=iv_atm_30d&order=asc`) **3/3 sha256 idênticos**; `chain`/`series`/`liquid` idênticos **removendo só as duas chaves novas** (13/13: 0 chaves perdidas, 0 valores alterados). Baseline pós-correção em `data/out/f19-e2-fixes/baseline/` (o antigo, `data/out/f19-a-2026-12-03/`, vira histórico). `entry_sheet_smoke` **28/28**, `mcp_smoke` 93/93, `brief_smoke` 30/30. Sem `metrics_*`/`model_version` novo (10).
- [x] F19.4–F19.6: filtro de exemplo (`ret_20d_pct < -15`, `rsi14 < 35`, `n_liquid_series >= 3`) devolve na sessão 02/12 o mesmo conjunto de uma consulta DuckDB feita à mão; nova versão não apaga a anterior; o `prepare-watch` grava `filter_hit` sem comando manual (log); campo fora da lista branca → `400` com a lista — **feito e medido (04/12/2026):** migration **0004** aditiva (`saved_filter`/`filter_hit` append-only, `subject` como chave de unicidade, triggers da 0001 reutilizados; head `0004_f19_filters`, 8 tabelas no schema e up/down em schema descartável PASS) e avaliador puro `derive/filters.py` (46 campos em 5 grupos, `null` nunca casa, `iv` do contrato lido de `iv_pct`, texto só `=`/`in`, 400 com a lista completa no `hint`). `QueryService.filter_matches(_many)` usa o universo do `screen_bundle(session)` (nunca `prepare_state.universe`): **269** papéis, **150** `ok` em 02/12. O filtro de exemplo devolve **1 acerto: PETR4**, `filter_values` `ret_20d_pct = -17.550779`, `rsi14 = 34.221767`, `n_liquid_series = 7`, igual à consulta DuckDB à mão (`data/out/f19-b-2026-12-04/manual_query.json`); `POST signal_class` → **400 bad_request** com os cinco grupos; v2 do mesmo nome não apaga a v1 (`history=true` → `[2,true],[1,false]`, a v1 continua avaliando PETR4). O `prepare-watch` gravou `filter_hit` **sem comando manual** no atalho 304 do ciclo (`filtros 4 · 460 linhas · sessão 2026-12-03`, repetição 0; **469** linhas na tabela; `health.filters_evaluated_session = 2026-12-03`, `saved=4`, `hits=443`; brief **49.447 B**, ordem `health>positions>filters>liquid>agenda>notes`). Custo com 4 filtros (um nível série, 5.999 linhas de ficha): **1,71 s frio / 1,05 s quente** — sem cache. Provas: `filter_smoke` **50/50**, `journal_smoke` 44/44, `mcp_smoke` 99/99 (13 tools, 6 seções), `brief_smoke` 33/33, `entry_sheet_smoke` 28/28; recálculo independente sem `b3o` (`f19_b_proof.py`) com **|Δ| = 0** em PETR4, SBSP3 e A1MD34 (`adjust_source=none`). `model_version` **10**; `metrics_series`/`metrics_term` 2026 com sha idêntico; `metrics_underlying` mudou só pelo OI tardio da F18.2 (recálculo `metrics --date` estável). Evidência em `data/out/f19-b-2026-12-04/`.
- [x] F19.7–F19.9: pré-registro com data de commit anterior ao primeiro `filter-history` (`git log`); P&L de 3 entradas conferido campo a campo com o motor da F16; base incondicional presente; nenhum acerto usa dado posterior à sessão (prova por permutação, como no F1b) — **feito e medido (04/12/2026):** pré-registro `docs/preregistro/f19-exemplo.md` commitado em **`2d7c83f` / 2026-12-04T14:42:04-03:00**, sha256 `faf98c90…` igual nas três pontas (disco, blob do git e `prereg.sha256`), **antes** do primeiro run (18:10:38Z); fixa a **v1** `09d3367f…` (a v2 `4b116e67…` é a ativa e não foi usada). `b3o filter-history` leu o filtro por id+versão, conferiu a definição canônica (`b3302d37…`) e rodou **731 sessões em 97 s**; JSON `244a5c56…` (20.892 B) e trilhas `5f0ceff9…` (274.284 linhas) determinísticos em 4 execuções. Condicional (n · mediana R$): 2024-2025 call 14 · −21,95, put 14 · −40,70, ação 25 · +12,97; 2026 call 12 · −47,12, put 16 · −32,31, ação 32 · −2,65; base incondicional presente nos 6 blocos (10.049/6.278/26.805 e 3.887/2.279/15.601). Recálculo independente sem `b3o` de **3 entradas + 3 distribuições** com pior **|Δ| = 2,3e−13**; permutação **20/20** truncamento, **50/50** seleção invariante, **50/50** mediana sensível, **20/20** hits do passado, controle negativo **0**; `base_paper_missing = 0`; tool MCP só lê o arquivo (sha, duas amostras, nota “distribuição passada, não previsão”); `mcp_smoke` **107/107**, `brief_smoke` 33/33, `health` inalterado. Desvios registrados sem maquiar: `exit_beyond_lake = 16` (o lake tinha **9** sessões depois de 19/11 — 20/11 é feriado e a 10ª só em 04/12; o void já estava pré-registrado e a amostra não foi mudada) e `n_below_min` em 4/6 blocos condicionais (12–16; flag, não corte). `cost_missing` domina os voids porque o book de fechamento tem um lado só (~66% das opções), regra pré-registrada. `model_version` **10**, nada escrito no lake. Evidência em `data/out/f19-c-2026-12-04/`.
- [x] F19.10: **cortado** — S9 na regra estrita deu **15 papéis em 02/12/2026 contra o gatilho ≥ 20** (não passa); o dono escolheu cortar sem baixar o limiar. Nada sobe de versão: **`model_version` fica em 10**, sem backfill, sem `iv_atm_maturity`/`iv_atm_fallback_maturity` e sem `EXCEPT ALL` a conferir; razão e as três leituras em `docs/contratos/f19.md` §1–§2 e ADR-109.
- [x] F19.11–F19.13: `liquidity_tier` A = `is_liquid` em 100% das séries de 02/12; `iv_rel_bova_pts` de PETR4 = 30,169578 − 21,81259 (sessão 02/12) — **F19.11 e F19.12 medidos (03/12/2026), F19.13 medido (04/12/2026, commit `eebd6e7`); linha fechada.** Tier em 02/12: **A 93 / B 174 / C 10.886** nas 11.153 séries, igualdade exata A ↔ `is_liquid` por `(ticker, maturity)` (0 divergências nos dois sentidos) e 11.153/11.153 linhas idênticas entre a função e a reimplementação independente; spread **20% é B** (inclusive, `ALOSL320`); o tier entrou em `chain`, `series`, `liquid` e `entry_sheet` e as respostas antigas só ganharam `liquidity_tier`/`liquidity_tier_flags`. `iv_rel_bova_pts` de PETR4 = **30,169578 − 21,81259 = 8,356988** (pct 33,6; n 250) em `screen?include=relative` e `context?sections=relative`; o percentil reusa `derive/vrp.percentile_inclusive` e a prova com a fórmula antiga dá **84/84** com |Δ| = 0. **F19.13 medido (04/12/2026):** mapa oficial da B3 com **353 códigos · 11 setores · 45 subsetores · 86 segmentos** (sha256 `603CE83A…F598D`, 16.114 B; `snapshot_on 2026-12-04`, `snapshot_source fetch_date` — o XLSX não tem data interna nem `Last-Modified`), `sector_refresh` semanal com pulo provado (`skip_logic` 4/4) e gancho nos **dois** caminhos do watch (linha `setor mapa já atualizado (snapshot 2026-12-04)` no ciclo 304). `iv_rel_sector_pts` em 02/12: PETR4 **−8,505529** (n 5), ITUB4 **−6,595246** (n 12), B3SA3 **+8,615119** (n 12), EMBJ3 **0,0** (n 3); ABEV3/HYPE3 `sector_too_small`, PETR3 `no_paper_iv`, BOVA11/SMAL11 `sector_unmapped`; `sector_snapshot_on` presente em 60/60 linhas de `screen?include=relative` e em todo `context?sections=relative` (inclusive com valor `null`); `health.f15.sector_map` com `codes 353`/`status ok`. Prova independente 37/37 (mapa × XLSX 353/353, mediana recalculada por fora, pior |Δ| 1,26e-7), puras 12/12 e caminho degradado 7/7; `mcp_smoke` 107/107, `context_smoke` 14/14, `brief_smoke` 33/33. Sem regressão: 10 endpoints byte a byte iguais, só `health` +204 B (`f15.sector_map`), partições `metrics_*` com sha igual e **`model_version` 10** (sem backfill). Evidência em `data/out/f19-13-2026-12-04/`.
- [x] F19.14: telas em 412/1280 px sem overflow, zero erro de console, número da tela igual ao da API — **feito e medido (04/12/2026, ADR-112):** rotas `funil.tsx` e `filtros.tsx` + bloco de filtros na **Hoje** (`FilterBlock`; a Manhã/F18.9 não existe e **não** foi inventada — decisão registrada). Backend: `GET /api/filters/{id}/history` chama `payloads.filter_history_payload` (mesma função da tool, sem SQL nova) e `_STATUS_BY_CODE` ganhou `filter_history_missing: 404`/`ambiguous_filter_history: 409`/`filter_history_corrupt: 500`; `/api/filters*` virou `NetworkOnly` no service worker (provado: depois de `caches.delete('b3o-api')` só `/api/health` volta). `npm run check` + `build` verdes no serviço `web`; `mcp_smoke` **107/107**, `entry_sheet_smoke` **28/28**. Medido no navegador (iframe same-origin, 412×900 e 1280×900): `/`, `/funil` e `/filtros` com **overflowX=false** (397/397 e 1265/1265), rolagem só dentro de `.table-wrap` (353/843 no Funil em 412; 1221/1221 no desktop) e **zero erro de console** no carregamento das três rotas. Números iguais aos da API (`data/out/f19-f-2026-12-04/api-checks.json`): Funil **270/57**, `tier=A` **79**, `side=P&du 20–45&|Δ| 0,35–0,65` **19**, `tickers=PETR4` **42**, nota de ordem literal; primeira linha ordenada por σ (PETRL414) com entrada **2,90**, breakeven **42,06**, **1,62%**, **0,237σ**, θ **−1,86%**, custo **10,71%**, tier B, DU **11**; ficha ABEVB159 com 0,90/16,82/5,32%/0,515/−1,14%/11,345/12,59%/**0,6044**/50/OI **1.015.500**/ΔOI **−26.700**/37/**7**/IV 20,64%/Δ 0,6394; Filtros com **5 ativos / 7 versões**, acertos de `f19-b-serie` **391** (`papers_evaluated 149`, `series_evaluated 5911`) e histórico de `f19-b-exemplo` v1 com **2024-2025 14/−21,95 · 14/−40,70 · 25/+12,97** e **2026 12/−47,12 · 16/−32,31 · 32/−2,65**; Hoje com **0/9/391/43/140** linhas, iguais a `matches.meta.total` e ao `brief.filters` (0/9/391). Criação provada no navegador (**`f19-f-ui` v1** gravado, lista 5 ativos) e erro provado (campo fora da lista → **400** com o `hint` dos 46 campos na tela). Nota honesta: abrir o histórico de um filtro **sem** arquivo gravado devolve `404 filter_history_missing` (estado vazio honesto na tela) e o Chromium registra a requisição 404 no console, como em qualquer rota 404. `model_version` **10**, `stock_version` **4**, lake intacto; evidência em `data/out/f19-f-2026-12-04/` (`acceptance.md`, `api-checks.json`, 5 capturas).
- [x] F19.15–F19.16: smokes verdes, grep sem vocabulário preditivo nos campos e verbetes novos, revisão sem achado alto aberto — **feito e medido (04/12/2026, commit `c534539`):** F19.15 entregou **27 verbetes** do Nível 8 (o checklist tem 29 títulos e 2 †; os 2 são do F19.10, cortado — ADR-109), spec §23, contrato §3.1–§3.7 e os tipos do front; `npm run coverage` **43 campos tocáveis · 80 no mapa · 197 verbetes**, cada slug conferido no **detalhe** (`/api/glossary/{slug}`), não no índice (corta em 60). Smokes: `mcp_smoke` **107/107**, `brief_smoke` **33/33**, `entry_sheet_smoke` **28/28**, `filter_smoke` **50/50**; `brief` **49.447 B** (< 60 KB); grep de vocabulário preditivo sem ocorrência nos campos e verbetes novos. **Revisão independente F19.16: nenhum achado ALTO**; os 8 baixos foram fechados — "‹ Anterior" do Funil passou a usar **pilha de offsets** (a página física é 45–59 linhas, `offset − 60` errava), spec 13→**14 tools**, `AGENTS.md` "Armazenamento" (o lake inclui `sector_map` da F19.13 e a consulta só faz `SELECT`; o journal guarda `saved_filter`/`filter_hit` além das tabelas F6/F7, `filter_hit` gravado pelo watch sem HTTP; `archived_at` sempre `NULL`), contrato §3.1 (`direction`/`max_rows` nos parâmetros; `oi_change_unavailable` e `cost_incomplete`/`no_premium` como flags), §3.2 (`archived_at`), §3.3 (`base_incondicional` × `base_mesmos_papeis`), §3.5 (flags do setor no bloco `relative`; BOVA11 contra si mesmo dá percentil 100, degenerado e honesto) e §3.6/§3.7 (Hoje, não a inexistente Manhã — ADR-112; 29 títulos/2 †/27 entregues). Navegador (412/1280, `localhost:8083`): `/funil` **1–57 de 270** → "Próxima" **58–113** (56 linhas) → "Anterior" volta a **1–57 de 270** com a mesma primeira série **ABEVB159** e **57 tickers únicos** (sem repetir linha nem rótulo); `/`, `/funil` e `/filtros` com **0 erro de console**, Hoje com **5 ativo(s)** e **0/9/391/43/140** linhas iguais a `meta.total`. `npm run check`+`build` verdes no serviço `web`, imagem `app` reconstruída e no ar. `model_version` **10**, `stock_version` **4**, lake intacto; relatório em `data/out/f19-g-2026-12-04/revisao-f19.16.md`.

---

## F20 — base de evidência para testar hipótese de lucro (PROPOSTA, 05/12/2026 — aguarda dono)

**Objetivo:** dar ao dono amostra, dado e método para que uma hipótese "estrutura X na condição C
dá P&L líquido positivo" possa ser testada e, na maioria dos casos, rejeitada com confiança. Não
reabre o sinal do F1b (ADR-023, P-L) e não cria campo preditivo.

**Contrato:** `docs/contratos/f20.md`, escrito para ser executado por agente sem contexto: regras
(§0), diagnóstico (§1), ordem (§2), frentes de dado (§3), métricas de evidência (§4), protocolo
com validação selada (§5), resultado das sondagens (§6), 16 pacotes passo a passo com arquivos,
assinaturas, armadilhas e aceite (§7) e decisões D1–D10 (§8).

**Sondagens feitas em 05/12/2026** (`backend/scripts/f20_probe.py`,
`data/out/f20-fontes-2026-12-05.json`):
- S11: COTAHIST 2015–2023 passa no validador atual sem regra nova (2.228 sessões, 6,95 M linhas de
  opção); armadilha nova: 280 linhas com OHLC fora de ordem em 2020.
- S12/S12b: **721 das 732 sessões do lake usam Selic plana**; a curva DI x pré histórica existe no
  arquivo TaxaSwap da B3 desde 2015 (144/144 meses; 279/279 vértices iguais ao lake em
  2026-12-04). Erro da Selic plana: até 4,4 p.p. no prazo de 1 ano → proposta de modelo 11.
- S13: CVM 2015–2023 com o layout atual; FCA 2015–2017 sem código de negociação (mapear pelos FCAs
  de 2018+); 12/15 papéis líquidos com 4 resultados/ano.
- S14: proventos em dinheiro declarados só desde 2024-05/2025-12; escala tem histórico.
- S15: Copom 95 reuniões desde 2015 (API de atas do BCB); FOMC 2015–2020 nas páginas históricas do
  Fed; IPCA só desde 2017 (2015–2016 sem fonte).

**Próximo passo:** F20.0 — o dono responde D1–D10 (ADR-118…). Nenhum código antes disso.

---

## Fontes (medidas em 26/11/2026)

| Fonte | Acesso | O que entrega | Restrição |
|---|---|---|---|
| **OBM** — `obm.com.br` | Público, sem login. As páginas carregam JSON de `/api/v1/…` | Cadeia por vencimento (`/opcoes/{T}`, JSON `/api/v1/opcoes/{T}?venc=AAAA-MM-DD`: `premio`, `bid`, `ask`, `spread_ratio`, `vi_ratio`, Δ Γ Θ ν ρ, `oi`, `volume`, `liq`, `du`); agregado (`/api/v1/opcoes/{T}/agregado-diario`: `iv_atm_30d/60d/90d_ratio`, `skew_25d_30d_ratio`, OI e volume do papel); `vi-historico` (VI ATM de 252 sessões); `/opcoes/{t}/volatilidade` (smile, VI ATM por vencimento, superfície); `/acoes/{t}` (OHLC diário de 1 ano com `volume_financial` e `trades_count`, embutido no payload RSC); `/tesouro-direto/curva` (ETTJ prefixada ANBIMA em du/252); `/calendario-dividendos` (proventos por data ex); `/opcoes/montador` (payoff no servidor: custo, breakeven, lucro/perda máximos, gregas somadas, choque de tempo e vol, exercício A/E) | **Só o último pregão**: `?date=`/`?data=` são ignorados. `robots.txt` bloqueia `/api/` para robôs: o script abre as **páginas públicas** e guarda o JSON que elas já carregam, sem chamar `/api/v1` direto. A API oficial (`api.obm.com.br`, chave grátis) não tem dataset de opções. |
| **opcoes.net.br** — distinto de **OpçõesBR** (`opcoesbr.com.br`, F10.1) | Público, sem login, para a grade e o cabeçalho | Grade `/opcoes/bovespa/{T}` (DataTable `#tblListaOpc`: tipo, **estilo `Mod.` A/E**, strike, último, negócios, volume, IV, Δ, Γ, Θ R$, **Θ %**, ν, coberto/travado/descoberto); cabeçalho com VH e IV calls/puts com rank, percentil, mín e máx; calculadora B&S `/calculadora-Black-Scholes` | **Só o último pregão**; forçar `quotesMode=UP` ("Último pregão"), nunca `RT`. Selecionar `#vAAAA-MM-DD` e esperar a contagem do DataTable estabilizar. A metodologia "ATM de 4 séries / RV30 em 21 retornos" pertence a `opcoesbr.com.br`, não a este site. Tabela de volatilidades por ação, histórico, skew e simulador pedem login — **fora** do plano. |
| **B3Lab** — `b3lab.com.br/calculadora-black-scholes` | Público, sem login, cálculo no navegador | Preço teórico, IV e as 5 gregas a partir de S, K, vencimento (data, dias corridos ou **dias úteis**), r, σ e q; campos React com id terminando em `-spot`, `-strike`, `-rate`, `-sigma`, `-dividend-yield` | Black-Scholes com `q`: Black-76 equivale a `S = F`, `q = r`. **F10.1 confirmou `r` contínua e `T = du/252`**; o "30 dias corridos" exibido é só tradução do prazo. A **grade pública não serve**: em 25/11 usava spot 40,55 (fechamento 41,36) e só 3 vencimentos. |
| **OpLab** | — | Só referência de produto/convenções | Dado ao vivo e métricas proprietárias não entram na comparação. |

## Matriz de cobertura

**Direto** = a fonte publica o número. **Recalculado** = dado externo + fórmula reimplementada no script de
benchmark, fora de `backend/src/b3o` (confere dado e código, não metodologia de terceiro — o relatório marca
assim). **Descritivo** = regra diferente; só se descreve, sem gate numérico.

| Métrica | Fonte principal | Segunda fonte | Tipo |
|---|---|---|---|
| Spot / fechamento | OBM (OHLC) | opcoes.net.br | direto |
| Strike, vencimento, du | OBM (`du`) | opcoes.net.br (`d.u.`) | direto |
| Estilo A/E | opcoes.net.br (`Mod.`) | — | direto |
| Prêmio, bid/ask, `spread_pct` | OBM (`premio`, `bid`, `ask`, `spread_ratio`) | opcoes.net.br (último) | direto |
| `iv` por série | OBM `vi_ratio` | opcoes.net.br; B3Lab invertendo o prêmio | direto |
| `delta`, `gamma`, `vega_brl`, `theta_brl`, `rho` | OBM | opcoes.net.br (sem ρ); B3Lab com os nossos inputs | direto |
| `theta_pct` | opcoes.net.br | B3Lab | direto |
| `iv_atm_30d` | OBM `iv_atm_30d_ratio` | opcoes.net.br (cabeçalho; metodologia pública não confirmada) | direto |
| Estrutura a termo (IV ATM por vencimento) | OBM `/volatilidade` | — | direto |
| `ts_slope_30_90` | OBM (`iv_atm_30d` e `iv_atm_90d`) | — | recalculado |
| Smile | OBM `/volatilidade` | opcoes.net.br (IV por strike) | direto |
| `rr25` | 25Δ recalculado do smile do OBM com a nossa definição | `skew_25d_30d_ratio` do OBM (put−put, 30 dias corridos; descritivo) | recalculado; skew do OBM não é RR25 |
| `bfly25` | smile do OBM nos pontos 25Δ | smile do opcoes.net.br | recalculado |
| `iv_rank_252`, `iv_pct_252` | OBM (rank + `vi-historico`) | opcoes.net.br (rank/percentil, calls e puts separados) | direto + recalculado |
| `rv20`, `rv30`, `rv60` (Yang-Zhang) | OHLC do OBM + Yang-Zhang reimplementado | opcoes.net.br VH (fechamento a fechamento) | recalculado; VH só descritivo |
| Pregão dominante (`rv_shock_day`) | OHLC do OBM | — | recalculado |
| `vrp`, `vrp_z_252` | IV ATM do OBM − RV recalculada; z com histórico real IV−RV30 por data | — | recalculado; sem 252 pontos, `null` + flag |
| `exp_move_1s_30d` | straddle ATM + `forward_30d` interno; spot só como fallback sinalizado | — | recalculado |
| DF / curva | ETTJ prefixada ANBIMA (via OBM) | — | direto (fonte independente da DI da B3) |
| `forward_30d` | S·e^{rt} − VP dos proventos (ETTJ + calendário do OBM) | — | recalculado |
| `implied_div_yield_30d` | proventos com data ex na janela (calendário do OBM) | — | recalculado |
| Volume, negócios | OBM (`volume_financial`, `trades_count`) | opcoes.net.br | direto |
| OI coberto/descoberto/total | OBM `oi` | opcoes.net.br (coberto, travado, descoberto) | direto |
| `days_to_liquidate` | OI e volume do OBM | — | recalculado |
| `is_liquid` | OBM `liq` | — | descritivo |
| Preço teórico | B3Lab (`S = F`, `q = r`) | calculadora do opcoes.net.br | direto |
| Estrutura (F4): prêmio líquido, breakeven, perda/ganho máximo, gregas somadas, cenário tempo × vol | montador do OBM — trava de alta, trava de baixa, straddle, put caixa | — | direto |
| Venda coberta (perna de ação) | montador público do OBM **não aceita perna de ação** (F10.1) | — | `unsupported_external` |
| P&L da posição, exposição delta em R$ | `premio` e `delta` do OBM × quantidade | — | recalculado |

**Fora do benchmark:** Diário, previsão, desfecho e calibração pessoal (não são métricas de mercado; nenhuma
fonte publica equivalente — verificação por recontagem interna) e `signal_class` (fora do produto, ADR-023).

## Execução

- **Amostra:** 5 papéis (PETR4, VALE3, BOVA11, B3SA3, ITUB4), 2 vencimentos mensais por papel (o do smile e o
  seguinte), todas as séries com cotação nos dois sites; calls/puts europeias líquidas no gate de IV/Gregas.
- **A captura depende do dia; a comparação não.** OBM e opcoes.net.br só mostram o último pregão. A captura
  lê `/api/health` e **aborta** se a data de qualquer fonte for diferente da sessão do lake; grava os dados
  brutos com URL e horário de acesso. A comparação roda depois, quantas vezes for preciso, sobre o que foi gravado.
- **Scripts** (em `backend/scripts/`, sem suíte de testes — ADR-019):
  - `bench_capture.py` — Playwright; OBM (cadeia, agregado, `vi-historico`, volatilidade, OHLC, ETTJ,
    proventos) e opcoes.net.br (grade por vencimento + cabeçalho) → `data/bench/AAAA-MM-DD/`.
  - `bench_b3lab.py` — Playwright; preenche a calculadora com os inputs das nossas séries (F, DF, du/252, σ)
    e grava as saídas. Não depende da sessão.
  - `bench_structures.py` — Playwright; monta no montador do OBM as estruturas de referência e grava o resultado.
  - `bench_compare.py` — sem Playwright, no serviço `test`; lê o bruto e o nosso lado pela `QueryService`/`/api`,
    casa por `(ticker, vencimento, strike)` e lado, normaliza unidades (`vi_ratio` × 100, Θ por dia corrido/útil,
    ν por 1 ponto/1%, ação × contrato) e escreve **JSON intermediário** para o relatório futuro.
  - `bench_recalc.py` — funções puras, sem importar `b3o`, com docstrings citando o glossário e a unidade;
    recalcula as métricas da matriz para a comparação futura. Nesta retomada não gera relatório final.
- **Container:** os três scripts de Playwright rodam num serviço `bench` do compose (profile próprio, imagem
  oficial `mcr.microsoft.com/playwright/python`). Playwright **não** entra no `pyproject.toml` do produto.
- **Volume:** uma captura por sessão, poucas dezenas de páginas, sem paralelismo.

| ID | Tarefa | Est. |
|---|---|---|
| F10.1 | **Verificações concluídas em 26/11/2026:** OpçõesBR ≠ opcoes.net.br; B3Lab usa `r` contínua e `T=du/252`; OBM não aceita perna de ação; seletor do opcoes.net.br usa `quotesMode=UP`/`#vAAAA-MM-DD`; `skew_25d_30d_ratio` definido pelo `fields[]` como put 25Δ − put 50Δ a 30 dias corridos, com peso por negócios | 45 min |
| F10.2 | `bench_capture.py` + serviço `bench`; capturar a sessão do lake com guarda de data | 1 h 30 |
| F10.3 | `bench_b3lab.py` e `bench_structures.py` | 1 h |
| F10.4 | `bench_compare.py`: IV por série/ATM/smile/termo, Gregas e preço — `n`, mediana, P90 e máximo das diferenças (pontos de vol para IV) | 1 h 30 |
| F10.5 | Recalculados: RV Yang-Zhang, `rv_shock_day`, VRP/z, rank/percentil, `rr25`/`bfly25`, `ts_slope_30_90`, forward, dividendo implícito, DF, `days_to_liquidate`, expected move, P&L/exposição | 1 h 30 |
| F10.6 | Relatório em `data/out/benchmark-AAAA-MM-DD.md`: matriz preenchida (fonte, URL, data de acesso, `n`, mediana, P90, máximo), tolerância por métrica, outliers, classificação (`metodologia`, `liquidez`, `dado_externo`, `bug_interno`) e lista de bugs reproduzidos | 1 h |
| F10.7 | Corrigir os bugs internos reproduzidos, revalidar cada correção no lago real e, se houver mudança de fórmula, subir `model_version` e recalcular todo o histórico antes do veredito final | 1–3 h |

### Estado dos mecanismos (retomada de 27/11/2026)

| Pacote | Arquivo | Estado |
|---|---|---|
| P1 / F10.1 | `data/bench/f10_1-verificacoes.md` + brutos P3 | Verificações concluídas; `skew_25d_30d_ratio` definido pelo `fields[]` do OBM |
| P2 / F10.2 (infra) | `compose.yaml`, `Dockerfile.bench` | Concluído e commitado (`826690e`) |
| P3 | `backend/scripts/bench_capture.py` + `data/bench/2026-11-25/` | Captura real executada para 25/11; 190 artefactos manifestados |
| P4 | `backend/scripts/bench_b3lab.py` + `data/bench/2026-11-25/b3lab/` | Captura real executada; 32 séries com inputs/outputs |
| P5 | `backend/scripts/bench_structures.py` + `data/bench/structures-2026-11-25-petr4/` | Captura real executada; 3 estruturas comparáveis e 2 ausências ratificadas |
| P7 | `backend/scripts/bench_recalc.py` | Executado no JSON intermediário; funções puras, sem `b3o` |
| P6 | `backend/scripts/bench_compare.py` + JSON de revisão | Fechado e commitado (`8b2a07c`); output novo `data/out/benchmark-2026-11-25-p6b-stale.json`, preservado no modelo 2 |
| Gamma / backfill | correção em `metrics/series.py` + `config.yaml` | Reprodução 32/32 concluída; config e lago em modelo 3; backfill integral exit 0 em 26/11 (725 sessões, 7.800.617 séries, 117.341 underlyings, rank/z com diferença 0) |
| P6/P7 r2 (27/11) | `data/out/benchmark-2026-11-25-model3-r2.json` | Execução única, exit 0, modelo 3; SHA-256 `60334C530D6B2B06A65D8AA2154C76BCE7A1474A0B3E56419DF567495AD00636`; output antigo `EDE9F99A…DBAE` preservado; 5.895 comparações / 5.474 `unavailable`; DTL atualizados |
| 4A / gate (27/11) | `data/out/f10-4a-gate-2026-11-27-fecho.json` + manifesto | 10 critérios PASS: único `prepare` exit 0 (304 no COTAHIST), OI 26/11 com 37.906 séries, `last_error=null`, `oi_unavailable=false`, `age_sessions=0`, modelo 3/3 |
| F10.7 / modelo 4 (28/11) | `metrics/pipeline.py`, `metrics/underlying.py`, `data/out/f10-model4-backfill-20261128-run1.json`, `benchmark-2026-11-25-model4-r3.json` | Campos `_30d` levados a 30 du (ADR-053); backfill exit 0; registry `run5-model4` P3/P4/P5 pass; r3 exit 0 |
| Captura e relatório | `data/bench/`, `data/out/` | Brutos preservados; 4B fechada (`c8dfbe9`) e 4C documental fechada (registry/provas `-run4`); 4A fechada em 27/11; F10.6 redigido (`5B303231…AB4`, manifesto `benchmark-2026-11-25-f10.6-manifest.json`); F10.7 não iniciado; nenhum checkbox marcado |

**Aceitação F10** — decisão do dono em 27/11/2026: **F10 encerrado como descritivo**; relatório `data/out/benchmark-2026-11-25.md` (SHA-256 `5B303231DBEFB4B2109BBA6786A3BA436FD78411634585668CD589E5A9096AB4`) **auditado/conforme**. Aceite formal **0/9** — nenhum checkbox marcado, nenhuma tolerância criada retroativamente e critério 1 pendente por tolerâncias não declaradas. F10.7 não iniciado.
- [ ] toda métrica de mercado da matriz tem ao menos uma referência externa no relatório (direta ou
      recalculada), com alvo de aderência e tolerância declarados; as que ficam fora aparecem com o motivo
- [ ] toda comparação usa a mesma sessão e o mesmo contrato; spot/forward, strike, vencimento, estilo,
      taxa, prazo e unidade estão declarados, com fonte, URL e data de acesso externas
- [ ] IV por série/ATM/smile/termo tem duas referências EOD na amostra, com estatística de diferença e
      outliers individuais explicados
- [ ] preço teórico e Gregas são conferidos com inputs idênticos na calculadora; diferenças de unidade
      (por ação/contrato, por dia corrido/dia útil, por 1 ponto/1% de vol) não são confundidas com erro
- [ ] métricas com construção equivalente atingem igualdade até a precisão publicada da referência;
      divergências além da tolerância estão explicadas e, quando forem bug interno, corrigidas e revalidadas
- [ ] métricas recalculadas aparecem marcadas como tal; IV rank/percentil, RV e VRP só têm gate numérico
      quando a construção é equivalente (VH do opcoes.net.br × Yang-Zhang fica descritivo)
- [ ] as cinco verificações do F10.1 estão respondidas e registradas
- [ ] toda divergência material tem causa classificada; bug interno só vira correção após reprodução
      independente no dado interno — nunca há ajuste cego apenas para igualar o site externo
- [ ] relatório e brutos salvos fora do git; Playwright, scraping, serviço pago ou cotação ao vivo não viram
      dependência do produto; se um bug mudar fórmula, `model_version` sobe e o histórico é recalculado inteiro

---

## Grafo de dependências

```
F0 ──> F1 ──> F1b ──> F2 ──> F3 ──> F4 ──> F5 ──> F6 ──> F7 ──> F8 ──> F9
              portão

F1 + F3 + F4 ──> F10   (benchmark externo; independente de F9)
```

O F1b é o portão: se o sinal não se sustenta, nada depois dele é construído sem revisão.

---

## Definition of Done (toda tarefa)

- [ ] roda no dado real de 2026, não só em fixture
- [ ] roda dentro do container (`podman compose run --rm …`), sem depender de nada instalado no host
- [ ] fórmula e parser com **1 número conferido à mão** por caminho independente (não há suíte de testes — ADR-019)
- [ ] falha de forma explícita (erro ou `null` + flag), nunca zero silencioso
- [ ] `health` não mente sobre a idade do dado
- [ ] se mudou fórmula → `model_version` subiu, testes atualizados, recálculo documentado
- [ ] se descobriu algo sobre o dado → anotado no `AGENTS.md`

---

## Validação manual (complementa os testes)

| O quê | Como |
|---|---|
| Contagem de linhas | `GROUP BY refdate` no TXT vs no Parquet |
| Legs | 5 tickers com ajuste conhecido + 1 evento de escala |
| IV | paridade call E × put E; benchmark externo F10 (OBM + opcoes.net.br; B3Lab para preço/Gregas) |
| Forward | OTM-only vs ITM-only, mesma data |
| ATM 30d | série de 60 dias, procurar descontinuidade em rolagem |
| Payoff | desenhar no papel e comparar com `structure_eval` |
| P&L | extrato da corretora vs Carteira |

---

## Ambiente

Tudo pelo compose. `podman` aqui é só o motor; o `compose.yaml` é padrão e roda em `docker compose` também (ver `docs/decisoes.md`, ADR-001).

```powershell
cd C:\Users\wakim\Projects\b3-opcoes

podman compose config                                    # valida o compose
podman compose build                                     # imagem runtime + dev
podman compose run --rm test b3o health                     # saúde do lake (o serviço `test` é o container de ferramentas; não há testes — ADR-019)
podman compose run --rm test ruff check src                  # lint
podman compose run --rm prepare                          # baixa e deriva
podman compose run --rm app b3o health                    # saúde do lake
podman compose up -d app                                  # 127.0.0.1:8443 (HTTPS + /mcp)
podman compose up -d prepare-watch                         # serviço padrão: prepare ao iniciar e a cada hora (ADR-036)
podman compose --profile dev up dev                        # backend com --reload
```

| Variável | Uso |
|---|---|
| `B3_DATA_DIR` | raiz do lake no container (`/data`, volume nomeado — ADR-072) |
| `B3_TLS_DOMAIN` | nome da tailnet do certificado (ex.: `host.tailnet.ts.net`); **obrigatório** desde a ADR-074 |
| `B3_TLS_PORT` | porta TLS publicada no host (default `8443`; a app no container é sempre `:8443`) |
| `APP_TOKEN` | token das escritas |
| `TZ` | `America/Sao_Paulo` no container (só log; a data vem do arquivo) |

Porta: `8443` (app + `/mcp`), **TLS no próprio processo** (`uvicorn --ssl-*`, certificado de
`scripts/https-cert.ps1`), publicada em `127.0.0.1`, exposta só pela tailnet.

**Diagnóstico rápido** (quando o container "não vê" um arquivo): `podman machine ssh` e conferir o mount; no Windows os arquivos do bind aparecem como `nobody:root`, o que é esperado.

---

## Riscos do plano

| Risco | Sinal | Ação |
|---|---|---|
| F0 virar uma semana | contagem não fecha | parar tudo e resolver; sem isso nada acima vale |
| Universo pequeno demais | relatório F0.11 com < 8 papéis | aceitar: o produto é um painel de poucos papéis, não um funil |
| Sinal sem valor | F1b sem diferença entre classe e `none` | rever o sinal antes de F2; não otimizar limiar no mesmo dado |
| Curva DI indisponível | `rate_source` = fallback | seguir com Selic e marcar; revisar em F1 |
| Grade esparsa demais | maioria `sparse_chain` | reduzir universo a papéis com ≥ 8 strikes |
| PWA não instalar | sem service worker | checar HTTPS e `manifest` antes de seguir |
| Escopo crescer | tarefa fora do plano | vai para `BACKLOG.md` |
| Bind mount do Windows degradar a ingestão | `prepare` acima de ~15 min só para 2026 | ler em streaming, testar `podman machine set --cpus/--memory`; última instância: volume nomeado para `raw/` com cópia |
| Container sem rede para B3/CVM | `fetch` com timeout e nenhum download | testar `podman run --rm alpine wget` antes de escrever parser |

---

## Anti-objetivos (não fazer agora)

> **Reaberto pela F18 (decisão do dono, 02/12/2026), cada item com ADR e limite:** probabilidade neutra ao risco (ADR-099), notícias como documentos IPE da CVM (ADR-102) e fundamentos das DFP/ITR (ADR-103). **Preço vivo continua anti-objetivo:** a reabertura (ADR-101) foi cortada no F18.0 em 03/12/2026 — nenhuma fonte com hora da cotação e cobertura de opção. O restante continua valendo.

- Intraday, book em tempo real, WebSocket, **qualquer preço vivo** (F18.18 cortada no portão de fontes)
- ~~Fundamentos, notícias~~ — reabertos pela F18 só como dado da CVM (ADR-102/103), sem resumo ou sentimento por LLM
- Densidade neutra ao risco, PoP como chance de lucro, prêmio de exercício antecipado (a F18.14 expõe só `p_itm_rn`, rotulada "medida neutra ao risco, não é previsão" — ADR-099)
- Múltiplos usuários, permissões, billing
- App nativo, biblioteca de gráfico (os gráficos continuam em SVG)
- SSR ou framework full-stack no frontend
- Otimização de parâmetros do funil no mesmo dado do backtest

