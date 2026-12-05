# Spec — Opções B3 (dados + MCP + API + PWA)

**Status:** rascunho para revisão · **Versão:** 0.8 · **Fonte de dados:** B3 (COTAHIST + regulatórios), EOD, gratuita
**Consumo primário:** celular (PWA instalável) · **Secundário:** desktop responsivo e agente via MCP

## Changelog

| Versão | Mudança |
|---|---|
| 0.1 | Primeira spec: modelo de dados, derivação, QueryService, MCP, API, PWA, aceitação. |
| 0.2 | Fecha lacunas apontadas no review de 22/11: origem do OI e da curva DI, convenções de tempo, ações corporativas que não são dividendo, classes de sinal, `risk_budget` restaurado, catálogo único de tools (journal fora do MCP), contexto seguro do PWA, previsão estruturada, busca e seletor de vencimento no mobile, formulário do diário, aceitação de legs. |
| 0.3 | HTTPS via `tailscale serve` (D12). Posições antecipadas para o F4b (§14): modelo, marcação, gregas líquidas, alertas, uso pelo agente. IA do PWA reorganizada em 4 destinos + 2 drill-downs; `Aprender` ganha casa. Catálogo sobe para 18 tools de leitura. |
| 0.4 | Review de 22/11 (2): ajuste de strike classificado pela assinatura entre strikes — Δ constante = provento, razão constante = escala (desdobramento ≠ dividendo); estilo da opção (americana/europeia) lido do nome resumido do COTAHIST, medido em 2026; sinal do RR25 corrigido na aceitação; `risk_budget` sem margem (só perda máxima); MCP montado no FastAPI (uma porta); catálogo cai para 10 funções; saem RND/PoP, BAW, `quote_spot`, `counter_evidence`, `historical_analog` (vira `signal_backtest` com classes fixas); backtest do sinal (§6.13) antes da UI; ano corrente reconstruído inteiro a cada `prepare`; calendário de resultados derivado da CVM (histórico real + estimativa marcada); validação de IV sem OpLab (paridade entre europeias + referência externa só para PETR4); frontend em Vite + TanStack Router/Query (sem TanStack Start); testes automatizados entram na v1; critérios de aceitação só no `PLAN.md`. |
| 0.6 | **Alinhamento com as decisões de 22–23/11 (ADR-017…035)** — o produto é **descritivo** (ADR-023/024): classes de sinal continuam gravadas mas **fora do produto**; `signal_backtest`, `/api/backtest` e `/api/briefing` não são expostos (ADR-027); Hoje sem filtro por classe; `inconsistent` é informativa e sai só do skew/butterfly (ADR-020); preço de inversão é o fechamento (ADR-017); estilo medido corrigido (calls ~57/42); ticker com espaço à **direita**; `strike_adj_ind` sempre `0` em 2026; sem suíte de testes (ADR-019); descasamento de prazo do portão registrado (§6.13); aviso `rv_shock_day` (ADR-035). |
| 0.5 | **Stack inteira em container** (§4.1): `compose.yaml` + imagem multi-stage (Python runtime / dev, Node para o build), `podman compose` como runner oficial no host (compose padrão, compatível com `docker compose`), `./data:/data` como único bind mount, `.venv`/`node_modules` em volumes nomeados, `prepare-watch` como serviço. Nenhum comando oficial usa Python ou Node do host. |
| 0.7 | **F11/F12 (29/11/2026, ADR-060…067)** — §6.0: `DF = (1+r)^(−T)` com a taxa DI **efetiva** (era `exp(−r·T)`; modelo 6) e teto de carry do forward +6% a.a. (modelo 7); campos de leitura novos na API e no PWA (§9/§10): `iv_fwd_sensitivity_pts` + `iv_forward_sensitive`, `implied_div_pv_brl`/`implied_div_yield_pct` por vencimento, `iv_site_pct` (convenção spot+juros dos sites) e `iv_atm_30cd` (30 dias corridos, comparação); ficha de métrica com bloco "Convenção" e atalho para a comparação com outros sites. |
| 0.8 | **F15 (01/12/2026, ADR-077…083)** — §15: contexto do papel (série ajustada por escala e provento, indicadores gráficos, distribuição/beta, IV passada × RV futura, proventos, eventos à frente, atividade em opções, aluguel, custo de ida e volta em pontos de vol e posição no próprio histórico) em tabelas novas com `STOCK_VERSION` própria (1, hoje 2) sem mexer em `model_version` (8); tool MCP `context` + `GET /api/t/{ticker}/context`; empates de preço com tolerância relativa no ADX/`open_gaps_60` e caminho lento do `adjust_late_publication`; `roundtrip_vol_pts` em `chain`/`series`; bloco `f15` do `health`. |

---

## 1. Escopo

**Entra:** ingestão diária (COTAHIST + arquivos regulatórios + curva DI), calendário de resultados **derivado dos dados abertos da CVM** (§6.14), cálculo de IV/gregas/métricas, **backtest das classes de sinal**, funil, servidor MCP read-only, API HTTP, PWA com quatro destinos e camada educacional, diário de decisões, **posições**.

**Fora de escopo na v1 (explícito, não esquecido):**
intraday e qualquer preço vivo · OI com mais de 10 dias · fundamentos · notícias · densidade neutra ao risco / PoP · prêmio de exercício antecipado · margem · execução de ordens · recomendação de investimento.

**Princípio central:** o Python calcula, o agente interpreta, o humano decide. Nenhum número exibido ou citado é produzido por modelo de linguagem.

---

## 2. Decisões travadas

| # | Decisão | Origem |
|---|---|---|
| D1 | Universo automático por liquidez | owner |
| D2 | Funil e métricas 100% EOD; live nunca alimenta derivação | review adversarial |
| D3 | MCP read-only; escrita só no diário, e só via HTTP | review adversarial |
| D4 | IV por forward implícito (paridade) + Black-76, **só OTM** | review quant |
| D5 | ~~Gatilho do funil é z-score do VRP~~ — **suspenso**: o portão F1b não passou (ADR-023); o produto é descritivo e não tem gatilho (ADR-024). VRP, z e IV rank são leitura, não sinal | review quant · revisto 23/11 |
| D6 | ATM 30d interpolado em variância total | review quant |
| D7 | Série = `(ticker, vencimento)`; strike por data | medição no arquivo |
| D8 | Sem preço vivo na v1 (o endpoint não tem timestamp nem contrato) | review 0.4 |
| D9 | PWA responsivo, mobile-first | owner |
| D10 | Uma `QueryService`, duas portas (MCP e HTTP) | arquitetura |
| D11 | PWA servido por HTTPS (contexto seguro obrigatório) | review de lacunas |
| D12 | HTTPS via `tailscale serve` na rede privada; deploy público só depois | owner |
| D13 | Frontend: **Vite + React + TypeScript + TanStack Router/Query**, SPA pura, servida estática pelo FastAPI | owner, revisado 0.4 |
| D14 | Nenhuma lógica de servidor no frontend: FastAPI é o único backend (garantido pela stack, que não tem servidor) | arquitetura |
| D15 | Um processo, uma porta: MCP montado em `/mcp` no mesmo FastAPI | review 0.4 |
| D16 | O sinal é provado por backtest (§6.13) antes de existir UI — **feito: não passou** (ADR-023); a UI que existe é descritiva | review 0.4 · revisto 23/11 |
| D17 | Ajuste de strike classificado pela assinatura entre strikes (Δ constante × razão constante), nunca por limiar (§6.6) | medição no arquivo |
| D18 | A stack inteira roda em container (`compose.yaml`): host só precisa de Podman e `git`; nenhum comando oficial usa Python/Node do host (§4.1) | owner, 22/11 |

---

## 3. Assunções a confirmar

| # | Assunção | Default |
|---|---|---|
| A1 | Vencimentos cobertos | mensais + semanais |
| A2 | Opções de índice e ETF | fora da v1 como **precificação própria**; o painel descritivo mostra BOVA11 e a pseudo-linha `IBOV11` porque entram no corte de volume (excluir índice/BDR do universo é decisão pendente) |
| A3 | Capital e limite de risco | parâmetros por chamada |
| A4 | Diário | SQLite no volume de dados |
| A5 | Backfill | 3 anos (2024–2026) |
| A6 | Idioma | código/spec em inglês; UI e conteúdo em português |
| A7 | Offline | shell + última sessão em cache, com carimbo de sessão |
| A8 | Estilo das opções | **medido (2026, recontado em 22/11):** todas as puts são europeias; calls são ~57% americanas e ~42% europeias por série (62.958 A / 46.109 E; o "66/34" antigo estava errado), com os dois estilos no mesmo papel (`PETR` e `PETRE`). O estilo é atributo da série, lido do COTAHIST (§5.2) |
| A9 | Universo útil | definido pelo relatório de liquidez do F0; a expectativa é de 10–20 papéis, concentrados nos 1–2 primeiros vencimentos |

---

## 4. Runtime

**Tudo roda em container.** Não existe venv, `uv` nem Node *no host* como caminho oficial: o `compose.yaml` na raiz define os serviços e todo comando do projeto é `podman compose …`. O arquivo é compose padrão (sem sintaxe exclusiva) — `docker compose` roda igual em outra máquina; **neste host o motor é Podman**, porque não há Docker instalado. Ver `docs/decisoes.md`.

```
[prepare] one-shot
  1. COTAHIST_A{ano}.ZIP        condicional (ETag / If-Modified-Since → 304)
  2. OI: arquivo regulatório    condicional, diário (histórico de 10 dias na B3)
  3. Curva DI: taxas referenciais (fallback: ajustes de DI1; fallback: Selic flat)
  4. CVM dados abertos           semanal: índice ITR/DFP (datas de entrega) + FCA (ticker ↔ empresa)
  → validate → reconstrói a partição do ano corrente (atômico) → derive → ingest_state

[app] FastAPI long-lived (TLS), 127.0.0.1:8443
  /mcp    MCP Streamable HTTP            (agente, read-only)
  /api/*  JSON                            (PWA)
  /       estático de frontend/dist       (build Vite, gerado no estágio Node)
```

### 4.1 Serviços do `compose.yaml`

| Serviço | Profile | Imagem | Para quê |
|---|---|---|---|
| `app` | — | `target: runtime` | FastAPI + `/mcp` com TLS (`uvicorn --ssl-*`), `127.0.0.1:8443`, sem deps de dev |
| `test` | — | `target: dev` | container de ferramentas: `b3o …`, `python`, `ruff` (não há suíte de testes — ADR-019) |
| `dev` | `dev` | `target: dev` | `uvicorn --reload` com `backend/src/` e `backend/config.yaml` montados |
| `prepare` | `jobs` | `target: runtime` | one-shot `b3o prepare` |
| `prepare-watch` | — (padrão) | `target: runtime` | `b3o prepare --watch`, ao iniciar e a cada hora; `restart: unless-stopped` (ADR-036) |
| `web` | `build` | `node:26-slim` | `npm ci && npm run build` → `frontend/dist` (entra no F5.0) |
| `web-dev` | `dev` | `node:26-slim` | Vite em `127.0.0.1:5173`, proxy de `/api` (entra no F5.0) |

Regras do ambiente:

- O lake vive no volume nomeado `b3o-lake` em `/data` (`B3_DATA_DIR=/data`); só `./data/out` e `./data/bench` são bind (ADR-072). `.venv` e `node_modules` vivem em **volumes nomeados** — no bind mount do Windows eles não preservam modo e ficam lentos.
- `TZ=America/Sao_Paulo` no container; a data de referência continua vindo do arquivo, nunca do relógio.
- Porta publicada sempre em `127.0.0.1` no host: quem expõe é o `tailscale serve`. Desde a ADR-074 o `app` fala **TLS** (8443) com certificado de `tailscale cert` em `certs/`.
- `.env` opcional (`env_file` com `required: false`): `APP_TOKEN`, `B3_DATA_DIR`, `LOG_LEVEL`.
- `app`, `prepare` e `prepare-watch` compartilham a **mesma** imagem: um `model_version` só, sem duas cópias do cálculo.
- Limite do motor nesta máquina: 8 vCPU e ~3,7 GiB de RAM. Ingestão é streaming (nunca carregar o TXT inteiro em memória) e o pico de RSS entra no `health`.
- `frontend/dist` é gerado no container e servido pelo FastAPI; `frontend/` não tem servidor.

O COTAHIST anual do ano corrente chega **inteiro** a cada dia. Por isso não há append nem lógica de "sessão republicada": a partição do ano é reparseada e substituída por inteiro (segundos). A idempotência vem de graça.

**Ordem de falha:** cada fonte falha independente. Sem OI → `oi = null` e `days_to_liquidate = null`, com flag `oi_unavailable`. Sem curva DI → usa o fallback e grava `rate_source`, sem bloquear. Sem COTAHIST e sem lake → sai não-zero e o app não sobe.

**Contexto seguro (bloqueante para o PWA):** service worker e instalação exigem HTTPS ou localhost. Em `http://192.168.x.x` **não instala e o cache offline não funciona**.

Caminho escolhido: **`tailscale serve`** no host, apontando para a porta local da app, que
desde a ADR-074 fala **TLS** por conta própria (`uvicorn --ssl-*`, certificado de
`tailscale cert` em `certs/`, script `scripts/https-cert.ps1`):

```bash
# neste host a 443 é o Funnel público de outro projeto (ADR-037): use a 8443
tailscale serve --bg --https=8443 https+insecure://127.0.0.1:8443
# PWA em https://<host>.<tailnet>.ts.net:8443  (certificado válido, contexto seguro)
```

Sem Caddy, sem container extra. A app fica publicada em `127.0.0.1:8443` (dentro do
compose, `ports: ["127.0.0.1:8443:8443"]`) e só a tailnet a alcança. O certificado vale
90 dias e é renovado pelo script (`-Status` mostra os dias restantes), não pelo serve.
Funciona nos dois aparelhos, em qualquer rede.

Autenticação: leitura liberada na tailnet; **escrita** (`POST /api/*`) exige `X-App-Token` **só quando `APP_TOKEN` está definido** (guardado no `localStorage` após a primeira digitação); com `APP_TOKEN` vazio as escritas ficam abertas e o acesso é controlado pela rede (ADR-045). Deploy público futuro = a mesma app atrás de Caddy/HTTPS, com Basic auth (padrão do projeto Imoveis).

---

## 5. Modelo de dados

Parquet + DuckDB, particionado por `year`. Preços em **centavos inteiros** (`int64`; volume de série quente passa de R$ 21 M/dia e estoura `int32`).

### 5.1 `raw.cotahist`

`refdate`, `tpmerc` (010 à vista, 020 fracionário, 070 call, 080 put, 012/013 exercício), `ticker` (**trim** — o campo vem alinhado à esquerda com espaço à direita; AGENTS, armadilha 5), `corp_name`, `open/high/low/avg/close`, `best_bid`, `best_ask`, `trades`, `qty`, `volume`, `strike`, `strike_adj_ind`, `maturity`, `isin_underlying`, `distribution_id`.

> **Armadilha registrada:** o `isin` é do **ativo-objeto**, não da série. Nunca usar como chave. Medido em 2026: 220.282 tickers de opção, 51.830 (23,5%) com mais de um strike; dos que têm dois valores, 98% descendentes (provento) e 698 ascendentes (não-provento).

### 5.2 `core.series_leg`

Uma linha por `(ticker, refdate)`, com o *leg* (trecho entre ajustes).

| Coluna | Nota |
|---|---|
| `leg_id` | `{ticker}\|{maturity}\|{leg_index}` |
| `ticker`, `maturity`, `side` | side = C/P |
| `style` | `E` se o 1º token do nome resumido (`l[27:39]`) é a raiz do ticker + `E` (`PETRE`), `A` se é a raiz pura (`PETR`); senão `null` + flag `style_unknown` |
| `quote_factor` | `FATCOT` do COTAHIST (`l[210:217]`); preço por ação = preço ÷ fator |
| **`underlying`** | ticker do ativo-objeto, derivado do ISIN do ativo-objeto (`isin_underlying` → linha `010` com o mesmo ISIN); nunca nulo |
| `underlying_market` | `010` ou `020` — qual mercado forneceu o spot do dia (§6.1) |
| `leg_index` | incrementa a cada mudança de strike |
| `strike` | o do dia, em centavos |
| `mid`, `spread_abs`, `spread_pct` | `spread_pct = spread_abs / mid`; se bid ou ask = 0, `mid = close` e `spread_pct = null` + flag `one_sided`. **Em `metrics_series`, `mid` carrega o fechamento** (ADR-017): IV e forward invertem o `close`, nunca o meio do book |
| `trades`, `volume`, `oi` | `oi` vem de `core.open_interest` |
| `is_liquid` | regra §6.9 |

**Fronteira de leg** = mudança de `strike` **ou** mudança de `strike_adj_ind` **ou** mudança de `distribution_id`. Se os três divergirem, flag `leg_ambiguity` e o leg é cortado no primeiro sinal. *Medido em 2026:* `strike_adj_ind` é **sempre `0`** (3.570.794 linhas), então na prática a fronteira é `strike` e `distribution_id`.

### 5.3 `core.metrics_underlying`

`iv_atm_30d`, `iv_rank_252`, `iv_pct_252`, `rv20`, `rv30`, `rv60`, `vrp`, `vrp_z_252`, `rr25`, `bfly25`, `skew_maturity`, `skew_t`, `ts_slope_30_90`, `exp_move_1s_30d`, `implied_div_yield_30d`, `days_to_liquidate`, `forward_30d`, `rate_source`, `signal_class`, `flags[]`, `model_version`. `skew_maturity` (date) e `skew_t` (du/252) são do modelo 10 (F18.5); `signal_class` fica nulo em toda linha do modelo 10 (F18.6) e só existe para ler o histórico.

### 5.3b `core.metrics_term` (ADR-055)

Uma linha por `(refdate, underlying, maturity)`: `t` (du/252), `forward` (centavos por ação, `null` quando o pipeline não aceitou — flags `forward_few_pairs`, `forward_outlier` ou as de `derive.forward`), `forward_method` (`crossing` | `ols` | `none`), `straddle_strike` e `straddle` (centavos por ação; call + put no strike mais perto do forward aceito, spot sem forward), `exp_move_1s` (fração; `null` no vencimento do dia), `flags[]`, `model_version`. É a estrutura a termo **que o pipeline usou** para os campos `_30d`; o `term` da API e o forward das estruturas (F4) só a leem — a leitura não reconstrói forward.

### 5.4 `core.metrics_series`

`iv`, `delta`, `gamma`, `theta_brl`, `theta_pct`, `vega_brl`, `rho`, `iv_pct_252`, `flags[]` (`wide_spread`, `no_trade_5d`, `bfly_negative`, `sparse_chain`, `one_sided`, `iv_extrapolated`, `scale_event`, `american_call_itm`).

`american_call_itm`: call americana com Δ > 0,85 — a IV por modelo europeu pode estar contaminada pelo valor do exercício antecipado e a série fica fora do smile. Até o modelo 7 a regra era `american_call_ex_div` (ITM **e** provento até o vencimento), mas o provento futuro só existe no lake depois da data ex: era look-ahead no backfill (ADR-070).

### 5.5 Insumos externos e auxiliares

| Tabela | Origem | Frequência |
|---|---|---|
| `core.rates_di(refdate, du, rate_annual, source)` | B3 taxas referenciais (DI x pré) | diária |
| `core.open_interest(refdate, ticker, oi)` | arquivo regulatório *Posições em Aberto de Derivativos (Listado)* | diária, 10 dias na fonte |
| `core.dividends_implied(underlying, ex_date, amount_per_share, source)` | Δstrike (§6.6) | derivada |
| `core.corporate_events(underlying, date, kind, factor)` | evento de escala (desdobramento, grupamento, bonificação), detectado pela razão constante entre strikes (§6.6) | derivada |
| `core.earnings(underlying, ref_period, date, kind)` | CVM: ITR/DFP (`kind = actual`) ou projeção (`kind = estimated`), §6.14 | semanal |
| `core.ingest_state` | etag, last_modified, sha256, trailer, last_session, counts por data, model_version | diária |
| journal PostgreSQL | append-only: `decision`, `prediction` (§6.12), `position`, `position_leg` (§14); schema por Alembic (ADR-041) | por decisão |

---

## 6. Derivação

### 6.0 Convenções (sem elas, nada é reproduzível)

| Grandeza | Convenção |
|---|---|
| `T` em Black-76 | dias **úteis** entre data e vencimento ÷ **252** |
| Vencimento | último dia de negociação; expira no fechamento desse dia |
| `r` | DI, taxa efetiva anual, base 252; interpolar em **log-DF** por dias úteis |
| `DF` | `(1 + r)^(−T)`, isto é `ln DF = −ln(1 + r)·T` — `r` é **efetiva**; não usar `exp(−r·T)` com taxa efetiva (até o modelo 5 isso superestimava o juro em ~0,85 p.p.; ADR-065) |
| IV | anualizada em base 252 |
| Γ | variação do delta por **R$1 de `F`/spot**, por ação; `F` é o proxy do spot no Black-76 |
| Θ | por **dia útil**, em R$ e em % do prêmio |
| ν | R$ por ação por **1 ponto** de vol (o multiplicador do contrato vem de `fator de cotação`) |
| Arredondamento | nenhum no cálculo; arredondar só na serialização |

### 6.1 Spot do subjacente
Preferir mercado `010`; usar `020` só quando `010` não tiver negócio no dia. Registrar em `underlying_market`. Nunca somar os dois (é o mesmo papel em lotes diferentes).

### 6.2 Forward implícito
Paridade `C − P = DF·(F − K)`, apenas quotes **OTM** (call `K > F`, put `K < F`). A paridade só é exata entre europeias. As puts são todas europeias; nas calls, **preferir a série europeia** (`PETRE…`) quando houver, e aceitar a americana só OTM e sem ex-dividendo no prazo (prêmio de exercício desprezível). Séries com `american_call_ex_div` não entram.
Forward = strike de cruzamento (`C = P`, interpolado). Sem cruzamento na grade → OLS de `(C−P)` contra `K` nos OTM com `|K−F₀|/F₀ ≤ 15%`, `F = K₀ − (C−P)_{K₀}/slope`.
*Sanidade:* `F` OTM-only vs ITM-only não pode divergir mais de 0,5% do spot com sinal sistemático.

**Escada do forward (F16, modelo 9):** com 3+ pares, vale o caminho acima. Com exatamente 2 pares, o cruzamento só entra se o carry implícito ficar a ±2,0 p.p. a.a. do carry da curva (`two_pairs`); abaixo disso, o vencimento usa o carry da curva (`carry`), rotulado. O forward de paridade rejeitado por `_carry_plausible` **não** é substituído. Ver §17.

### 6.3 IV e gregas
Black-76 sobre `(F, K, T, DF, σ)`, inversão por Brent em `[1e-4, 5]`.
*Sanidade:* recomputar com `r ± 100 bp`; `max|ΔIV| < 0,25`.

As gregas são de **opção de ação, com spot fixo** (ADR-070, modelo 8): o preço é Black-76 sobre o forward da paridade, e o provento esperado entra fixo em valor presente (`F = (S − D)/DF`). Daí `Δ = N(d1)` / `−N(−d1)`, `Γ = φ(d1)/(DF·F·σ√T)`, `ν = DF·F·φ(d1)·√T`, `Θ = −DF·F·φ(d1)·σ/(2√T) ∓ r·K·DF·N(±d2)` e `ρ = ±T·K·DF·N(±d2)`, com `r = −ln(DF)/T` (contínua). Até o modelo 7 eram as de forward fixo (`DF·N(d1)`, `ρ = −T·V`). O gamma publicado é `∂Δ/∂S` por ação para **R$1 de variação do papel**: `greeks_black76` recebe `F` em centavos e devolve gamma por centavo; a fronteira em `metrics/series.py` grava `gamma = greeks.gamma * 100.0` (ADR-052). `theta_brl`/`vega_brl`/`rho` saem na moeda de `F` e são **divididos por 100** para virar reais por ação; o preço já entra por ação (`close ÷ FATCOT`), então nenhuma grega divide pelo `quote_factor` de novo (até o modelo 7 dividia: 100× menor nas séries de FATCOT 100). `theta_pct` é adimensional.

### 6.4 ATM 30d
Por vencimento: IV no strike `K = F` por interpolação de variância total `w = σ²T` em `log(K/F)`.
Entre vencimentos: interpolar `w` linearmente em `T`, avaliar em `T = 30/252`.
*Sanidade:* nenhum salto > 2 vol points em dia de rolagem.

**Escada do forward (F16, modelo 9):** o bracket de 30 dias usa o forward de cada ponta; quando a ponta de trás só fecha por `two_pairs` ou por `carry`, a linha do papel herda a flag correspondente. É o que devolveu cobertura nos degraus de calendário. Ver §17.

### 6.5 Realizada
Yang-Zhang sobre OHLC, janelas de 20, 30 e 60 sessões, base 252. Detectar gap overnight compatível com provento e excluir da janela.
**Desdobramento/grupamento:** o fator vem de `core.corporate_events` (§6.6), detectado pelo ajuste de strike das opções — não por heurística de retorno. **Ajustar a série do subjacente pelo fator** antes de qualquer RV. Sem isso, um desdobramento 1:3 gera três meses de RV falsa.
*Rede de segurança:* return overnight `|r| > 40%` sem evento correspondente → flag `unexplained_gap` no `health` (não ajusta nada sozinho). **Duas regras com o mesmo nome (auditoria de 04/12/2026):** (a) *health* — `realized.DEFAULT_GAP_THRESHOLD = 0,40` em `ln(O/C₋₁)`, mercado `010` sem ajuste, piso de fechamento anterior ≥ R$ 1,00, exige barra na sessão anterior do lake e é explicada por qualquer linha de `strike_events` na data; (b) *metrics_stock* — `adjust.GAP_LIMIT = ln 1,5 ≈ 0,4055` na série ajustada, explicada por escala ou provento declarado (§15.2), sem piso, e anula os campos da janela (§15.5, exceto gap de mercado ≥ 5 papéis). Os conjuntos diferem: no raw do lake, 1.224 overnights > 0,40, 1.150 > ln 1,5 e **74** entre os dois limiares (17 com fechamento anterior ≥ R$ 1). A flag não é renomeada (contrato); unificar limiar ou conjunto de eventos é decisão do dono, não correção de redação.

### 6.6 Provento implícito no strike
A classificação **não** pode usar um limiar de razão. Medido no COTAHIST 2026: provento grande sobre strike baixo dá razão de até 0,51 numa série (desconto constante em R$ sobre strike pequeno), e eventos de provento chegam a razão mediana 0,90 — a mesma faixa de uma bonificação de 10% (0,909).

A assinatura que separa os dois está **entre strikes do mesmo subjacente, na mesma data**:

| Assinatura | Classe | Efeito |
|---|---|---|
| `Δstrike` igual em todos os strikes (±1 centavo de arredondamento) | provento | `dividends_implied`: `amount = Δstrike × fator` |
| razão `strike_novo / strike_antigo` igual em todos os strikes (±0,1%) e `Δstrike` variando | evento de escala (desdobramento, bonificação, grupamento) | `corporate_events` com `factor = razão`; flag `scale_event`; **não** emite dividendo |
| as duas cabem (provento pequeno, razão > 0,99) | provento | — |
| nenhuma cabe, ou só 1 strike observado | indeterminado | `leg_ambiguity`; tentar a mesma data em outras séries do subjacente |

Regras de amostra:
- **Só mudanças contíguas** entram na classificação: a série precisa ter negociado no pregão anterior. O COTAHIST só lista série com negócio, e 70% das mudanças de strike em 2026 aparecem depois de uma lacuna — podem acumular mais de um evento, e **a data observada não é a data ex**.
- `ex_date` = primeira data com mudança contígua no subjacente. Mudança não contígua é atribuída aos eventos já classificados; se não fechar com a soma deles → `leg_ambiguity`.
- Validar contra `strike_adj_ind`; divergência → `leg_ambiguity`. *(Em 2026 o campo é sempre `0`: não há o que validar — AGENTS.)*
- Em 2026, das 274 datas-evento contíguas com ≥ 2 strikes: 268 provento, 3 escala, 3 indeterminadas (BBDC, variação de 2–3 centavos entre strikes); mais 13 com um só strike.
  *Nota de 23/11/2026 (contagem fechada na auditoria do C1):* o retrato acima é do arquivo até **22/10/2026**. Com o ano até 19/11 são **313 eventos** = 296 provento + 2 escala + 15 indeterminados (299 com ≥ 2 strikes, 14 com um só). A reconciliação item a item está no `AGENTS.md`, armadilha 2.

### 6.7 VRP
`vrp = iv_atm_30d − rv30` (tenor casado). `vrp_z = (vrp − média252) / desvio252`.

### 6.8 Skew
`RR25 = iv(25Δ call) − iv(25Δ put)` · `BFLY25 = ½·(iv25c + iv25p) − iv_atm`.
Mínimo de 5 strikes entre 20Δ e 80Δ; abaixo disso `null` + `sparse_chain`.

**Vencimento (F18.5, modelo 10, ADR-104 revista):** o skew usa o vencimento de hoje (`atm.front`, ou o mais próximo de 30/252) quando ele tem `rr25` calculável; senão, o vencimento com `rr25` calculável de `|t − 30/252|` mínimo (empate → menor `t`). Gravam-se `skew_maturity`/`skew_t` e a flag `skew_fallback_maturity` quando o escolhido não é o de hoje. `bfly25` usa o ATM do mesmo vencimento do skew. `front_maturity` continua sendo o da frente (ATM) e comanda `earnings_before_expiry` e os campos `front_*` — não muda no modelo 10. Medido no S8 e confirmado no backfill do modelo 10: cobertura de `rr25` sobe de **10.330 (8,740386%) para 19.979 (16,904566%)** das papel-sessões, com `rr25`/`bfly25` **iguais** nas 10.330 que já tinham valor (`EXCEPT ALL` 0/0) e os três campos `front_*` iguais em todas as linhas.

### 6.9 Liquidez e classes de sinal

**Série líquida:** `trades ≥ 5` em 5 sessões **e** `spread_pct ≤ 10` **e** `bid > 0` (e `ask > 0`). O escritor (`metrics/series.py`) exige ainda **negócio na própria sessão** (`trades > 0`); como `metrics_series` só tem linha em dia com negócio, a condição é redundante e o efeito medido é 0 série (02/12/2026), mas é uma divergência de redação entre código e spec, registrada na auditoria de 04/12/2026 (V5). `is_liquid` é sempre o valor **gravado**; nenhuma leitura o recalcula.
**Papel no funil:** volume financeiro médio 20d `≥ R$ 5 M`.
`days_to_liquidate = oi / média de quantidade (ações) 20d` (média de **20 sessões**, janela do código) — o OI vem em ações do ativo-objeto, não em reais (ADR-020).

Classes de sinal — **fora do produto** (ADR-023/024: o portão F1b não passou). Até o modelo 9 eram gravadas em `metrics_underlying.signal_class`; a **F18.6 (modelo 10) parou de calculá-las** e a coluna sai nula em toda linha nova (o histórico ≤ 9 continua legível). Nenhuma tela, rota, tool ou relatório as exibe ou filtra; `b3o backtest` conta linhas sem classe como descarte explícito. Reintroduzir exige novo ADR e novo portão pré-registrado fora da amostra:

| Classe | Regra |
|---|---|
| `premium_rich` | `vrp_z ≥ +1,5` **e** `vrp ≥ +4` |
| `premium_cheap` | `vrp_z ≤ −1,5` **e** `vrp ≤ −4` |
| `skew_anomaly` | `|rr25 − mediana252| > 2σ252` e grade com ≥ 5 strikes |
| `event_pressure` | `iv_atm(front) > iv_atm(back) + 2` |
| `none` | nenhuma das acima |

~~Classe com ≠ `none` é rara por construção… o ranking mostra a classe como coluna.~~ **Suspenso (ADR-024):** o `screen` é uma tabela descritiva em ordem alfabética, sem classe, sem nota e sem ranking.

**Resultado próximo:** se há data em `core.earnings` antes do vencimento de referência, a linha ganha `earnings_before_expiry: true`, a data e o `kind` (`actual` ou `estimated`, exibido como "previsto"). Não muda a classe — é o primeiro item de contexto do briefing.

### 6.10 Expected move e carry
`straddle_atm / spot` → `exp_move_1σ ≈ 1,25 × straddle/spot` (por vencimento; 30d para a métrica do papel).
`implied_div_yield = r − ln(F/S)/T`.

**Métrica do papel a 30 dias úteis (ADR-053, modelo 4).** `exp_move_1s_30d`, `forward_30d` e `implied_div_yield_30d` são levados a `T = 30/252` entre os dois vencimentos em volta (maior `t ≤ T` e menor `t ≥ T`), como o `iv_atm_30d`: `exp_move²` linear em `t` (variância total), `ln(F/S)` linear em `t` (carry constante) e `implied_div_yield_30d = r(30du) − ln(F_30/S)/T`, com `r(30du)` do DF da curva no nó de 30 du. Cada campo usa os vencimentos em que o próprio insumo existe (straddle ATM, forward por paridade). Sem bracket → `null` + `no_30d_bracket`; nunca extrapola e nunca usa o 1º vencimento cru (era o defeito do modelo ≤ 3).

Densidade neutra ao risco e PoP ficam **fora da v1**: a segunda derivada numa grade esparsa da B3 é ruído com cara de número (ver `BACKLOG.md`).

### 6.11 Validadores (filtram, não informam)
Butterflies ≥ `−tolerância`; variância total não-decrescente no mesmo strike; call decrescente / put crescente em K. Falha → `inconsistent`. **Revisto pelo ADR-020:** a flag é informativa — a série **continua no ATM** (que precisa dos dois vizinhos de F) e sai só do skew/butterfly; tolerâncias relativas à variância ATM (`butterfly_tol = 0,25`, monotonicidade 1 vol point, só em `|ln(K/F)| ≤ 0,10`).

### 6.12 Previsão estruturada (avaliável)
O diário não aceita texto livre como previsão. Schema:

```yaml
metric: iv_atm_30d | vrp | rr25 | spot | ...
operator: "<" | "<=" | ">" | ">="
value: 26.0
horizon_sessions: 5
evaluate_on: 2026-11-26
status: pending | hit | miss | void
observed: null
```

O batch avalia no dia seguinte a `evaluate_on` e grava `observed`/`status`. Sem isso, a calibração pessoal seria manual para sempre.

### 6.13 Backtest das classes de sinal
> **Status (23/11/2026):** executado — **NÃO PASSA** nas duas classes (ADR-023, parecer independente APROVADO). A margem negativa do `premium_rich` vem do choque real de mercado de 2026-10-26 (ADR-034). O produto parou no portão e segue descritivo (ADR-024). O texto abaixo é o desenho pré-registrado, mantido como registro.
>
> **Descasamento de prazo (registrado depois):** `iv_atm_30d` é IV de **30 dias úteis** (`T = 30/252`, ≈ 6 semanas), e o desfecho é a RV dos **20** pregões seguintes. O próprio glossário diz que tenores diferentes "fabricam VRP". Como foi pré-registrado, o veredito não se refaz nesta amostra; **qualquer estudo futuro casa os prazos** (IV de N pregões contra RV dos N pregões seguintes).

Pergunta: quando a classe disparou, a vol entregue depois confirmou o preço?

- Para cada `(papel, data)` do histórico (2024–2026, após as 252 sessões de aquecimento do z): `rv_fwd20` = Yang-Zhang das **20 sessões seguintes**, ajustada por evento de escala.
- Desfecho: `edge = iv_atm_30d(data) − rv_fwd20`. Para `premium_rich`, acerto = `edge > 0`; para `premium_cheap`, acerto = `edge < 0`.
- Relatório por classe e por papel: `n`, taxa de acerto, mediana e P10 de `edge`, comparados com a classe `none` (base).
- **Sem look-ahead:** o z na data usa só dados até a data; a validação embaralha o futuro e exige que o resultado mude (feito por script no parecer do F1b; não há suíte — ADR-019).
- **Sem otimização:** os limiares da §6.9 são fixados *a priori*. Mudar limiar exige justificativa escrita no `AGENTS.md` e um período fora da amostra.
- ~~Exposto como `signal_backtest(signal_class, ticker=None)`; o briefing e o agente citam a taxa histórica da classe.~~ **Não exposto** (ADR-027): existe só como `b3o backtest` (registro do portão).

### 6.14 Calendário de resultados (sem manutenção manual)
Fonte única: **dados abertos da CVM** (`dados.cvm.gov.br`), gratuitos, sem token.

- **Histórico (`kind = actual`):** índices anuais do ITR e da DFP (`itr_cia_aberta_AAAA`, `dfp_cia_aberta_AAAA`, desde 2010/2011). A data de resultado é a **data de entrega da primeira versão** do documento para cada data de referência. Em companhia listada, o ITR/DFP é entregue no dia da divulgação (em geral após o fechamento) — logo, o pregão afetado é o seguinte.
- **Futuro (`kind = estimated`):** a mesma data de referência do ano anterior, deslocada para o mesmo dia da semana; limitada pelo prazo regulatório (ITR: 45 dias após o trimestre; DFP: 3 meses após o exercício). Exibida como "previsto", nunca como data confirmada.
- **Confirmação opcional:** documentos do IPE (categoria "Calendário de Eventos Corporativos" ou comunicados) trazem a data anunciada, mas em PDF não estruturado — fora da v1; o campo `kind` já comporta `announced` se entrar depois.
- **Papel ↔ empresa:** FCA da CVM (valores mobiliários, com código de negociação) liga `PETR4` ao código CVM / CNPJ. Papel sem correspondência → `earnings = null` + flag `earnings_unmapped`.
- **Backtest:** a data `actual` permite medir se `event_pressure` e `premium_rich` antes de resultado se comportam diferente — entra como recorte no relatório do §6.13.
- *A confirmar no F0:* nomes exatos dos campos (a expectativa é `DT_RECEB`, `DT_REFER`, `VERSAO`, `CD_CVM` no ITR/DFP) e a tabela de códigos de negociação no FCA.

---

## 7. `QueryService`

Uma classe, um arquivo. Nenhuma query SQL fora dela. Todas as leituras devolvem `as_of_session` e `model_version`. **Estado em 23/11:** existem `health`, `screen`, `search_tickers`, `underlying`, `chain`, `series`, `events` e `structure_eval`; `signal_backtest` **não é exposto** (ADR-027); `positions`/`position` são do F6. Menos tools, sem sobreposição: agentes escolhem pior quando duas tools respondem a mesma pergunta.

```python
health()                                                -> Health
screen(date=None, max_rows=20, include_stock=False)     -> list[ScreenRow]
underlying(ticker, date=None,
           sections=("summary","term","smile","history","stock"),
           expiry=None, days=60)                        -> UnderlyingDetail
chain(ticker, expiry=None, date=None,
      delta_range=(0.25, 0.75), liquidity="strict",
      max_rows=60, offset=0, include_without_delta=False,
      sort="strike")                                      -> list[ChainRow]
series(ticker, maturity, days=60, date=None)             -> SeriesDetail   # resumo + histórico; date=None usa a última sessão, data explícita corta refdate <= date
prices(ticker, days=250)                                -> PricesDetail   # só HTTP; fechamento do papel + marcas (ADR-050)
structure_eval(legs, date=None, capital=None,
               scenarios=True)                          -> StructureResult # payoff, gregas, cenários, perda máxima
events(ticker)                                          -> Events          # vencimentos, ex-dividendo, eventos de escala, resultados
# signal_backtest(signal_class, ticker=None)            -> BacktestResult  # NÃO exposto (ADR-027)
positions(date=None)                                    -> Portfolio       # posições + agregados
position(id, date=None)                                 -> PositionDetail
```

- `underlying` substitui `underlying_summary`, `term_structure`, `smile` e `iv_history`; `sections` controla o tamanho da resposta. A seção `stock` (`data["stock"]`) traz os indicadores do papel gravados em `metrics_stock` na sessão (retornos, RSI14, ATR, ADX, beta, distâncias de 252 sessões, volume relativo e RV fechamento-a-fechamento), sem recálculo; papel sem linha sai com `stock_version: null` + `stock_metrics_missing`.
- `structure_eval` absorve cenários (spot × IV × dias) e orçamento de risco: perda máxima e capital comprometido. **Sem margem** — não está no dado, e aproximação errada é pior que ausência. Risco ilimitado → `max_loss_brl = null` + flag `unbounded_loss`.
- Evidência contrária à tese é trabalho do agente, com estas tools; não há função determinística para isso.

---

## 8. MCP

Streamable HTTP montado em `/mcp` no mesmo FastAPI (`https://127.0.0.1:8443/mcp`; TLS desde a ADR-074). Expõe as leituras **descritivas** da §7 (hoje: `health`, `screen`, `underlying`, `chain`, `series`, `events`, `structure_eval`; `positions` no F6), com os nomes canônicos (nomes antigos da doc de arquitetura — `option_chain`, `data_health`, `underlying_overview` — não existem). A tool `series` aceita `date: str | None`; o default continua sendo a última sessão e a data explícita é um corte histórico, nunca uma captura externa.

`positions` (F6) existe para o agente **conhecer a exposição que você já tem**. O produto não recomenda (ADR-024); a descrição de `screen` e de `structure_eval` instruirá o agente a chamar `positions` antes de **comentar** um papel; sem isso, ele sugeriria dobrar exposição em PETR4 sem saber que você já está vendido em vol.

Regras:

| Regra | Valor |
|---|---|
| `max_rows` padrão / teto | 20 / 60 |
| Teto de resposta | 200 KB; acima, truncar com `truncated: true` |
| Erros | `{"error": {"code", "message", "hint"}}` — nunca dado parcial |
| `screen` | componentes por coluna, sem score único |
| Unidades | sempre no nome do campo (`iv_pct`, `spread_brl`, `theta_pct`) |

**Não existe tool de escrita.** O diário é HTTP-only (§9).

---

## 9. API HTTP

| Rota | Serve | Cache |
|---|---|---|
| `GET /api/health` | `health()` | 30 s |
| `GET /api/screen?date=&include_stock=` | aba Hoje; `include_stock=true` acrescenta a cada linha da página o bloco `stock` (recorte de `metrics_stock`: `ret_20d_pct`/`rsi14`/`dist_high_252_pct` + `stock_version`/`flags`), sem mudar o payload quando ausente | 60 s |
| `GET /api/tickers?q=` | busca de papel | 1 h |
| `GET /api/t/{t}?sections=&exp=` | `underlying` (cabeçalho, métricas, gráficos) | 60 s |
| `GET /api/t/{t}/chain?exp=&delta=&liquidity=&max_rows=&offset=&include_without_delta=&sort=` | cadeia paginada; `sort="liquidity"` coloca strikes com mais pernas `is_liquid` primeiro; `include_without_delta=true` preserva séries sem Δ; cada linha traz `iv_fwd_sensitivity_pts` e as flags `iv_forward_sensitive`/`sensitivity_spot_fallback`/`sensitivity_unavailable` (ADR-061); também `iv_site_pct` (IV no padrão dos sites, ADR-063) | 60 s |
| `GET /api/t/{t}/events` | `events` | 1 h |
| `GET /api/t/{t}/prices?days=&offset=` | fechamento do papel por sessão do lake (escala do B2 aplicada, provento não descontado) + marcas; 60 pontos por página (ADR-050) | 60 s |
| `GET /api/s/{t}/{maturity}?date=` | `series` (resumo + histórico, com `underlying` resolvido pelo ISIN); sem `date`, última sessão; com `date`, corte histórico `refdate <= date` e `as_of_session=date` | 60 s |
| ~~`GET /api/backtest?class=&t=`~~ | não exposto (ADR-027) | — |
| `GET /api/glossary` · `GET /api/glossary/{key}` | lista e verbete; o número do dia vem da tela, não do texto (ADR-031) | 1 h |
| ~~`GET /api/briefing?date=`~~ | não existe; o relatório do dia é `b3o screen` → `data/out/` | — |
| `POST /api/structure` | `structure_eval`; cada perna traz `iv_fwd_sensitivity_pts` e `flags` (só as de sensibilidade, ADR-061) | — |
| `GET /api/positions` | aba Carteira (posições + agregados) | 60 s |
| `GET /api/positions/{id}` | posição com marcação, gregas e tese | 60 s |
| `POST /api/positions` | abre posição (grava journal + legs) | — |
| `POST /api/positions/{id}/close` | fecha (grava exit) | — |
| `POST /api/journal` | registra decisão (com previsão estruturada) | — |
| `GET /api/journal` | lista + desfecho | 30 s |

Gráficos recebem pontos já reduzidos (≤ 70).

---

## 10. PWA — quatro destinos e dois drill-downs

Mobile-first (412 px), breakpoints `≥ 600` (tablet, 2 colunas) e `≥ 1024` (desktop, menu lateral + tabela completa da cadeia).

**Linguagem:** o PWA tem perfil global **Expert × Leigo**, default **Expert**. A preferência fica em `localStorage` (`b3o:language`, valores `expert`/`leigo`), com leitura/escrita defensivas: ausente, inválido, corrompido ou storage bloqueado cai em Expert. A escolha sincroniza abas pelo evento `storage`, sem regravar a chave, sobrevive a reload/atualização/offline e não invalida nem refaz queries. O seletor acessível fica no header de todas as rotas. Um dicionário único de apresentação resolve rótulo, variante, ajuda curta e fallback explícito de códigos; no Leigo, o termo aparece expandido antes da sigla. `Metric`/`MetricModal` recebem a chave semântica, mas o slug do verbete continua vindo exclusivamente de `metricKeys.ts`. A ficha completa continua vindo só de `docs/glossario.md` via `/api/glossary`; os três níveis do glossário não são perfis de idioma.

Ticker e Série **não são destinos** — são navegação. Ficam fora da barra inferior, com botão de voltar, e a barra passa a ter quatro itens de verdade:

| Destino (bottom nav) | Conteúdo |
|---|---|
| **Hoje** | busca · tabela descritiva do universo (com opções / sem opções), em ordem alfabética, com motivo de exclusão · medianas · aviso de pregão dominante na RV (ADR-035). **Sem** filtro por classe, candidatos ou ranking (ADR-024) |
| **Carteira** | posições abertas · agregados (capital, P&L, Δ/Θ/ν líquidos) · tese vs realidade |
| **Diário** | lista de decisões · **formulário de registro** · previsão estruturada · desfecho |
| **Aprender** | glossário em **três níveis** (o 1 visível de saída), com ficha por métrica; a mesma ficha abre num **modal** ao tocar em qualquer métrica das outras telas |

| Drill-down (push, com voltar) | Conteúdo |
|---|---|
| **Ticker** | fechamento D-1 · 6 métricas · próximo resultado · **seletor de vencimento** · 4 gráficos · cadeia · builder de estrutura |
| **Série** | contrato, gregas, histórico com marcas de ajuste, últimos pregões |

**Sensibilidade da IV ao forward (F11.1, ADR-061):** `s = DF·|Δ|·1%·F/vega` (pontos de IV por 1% de forward; `DF` do vencimento da série pela curva DI, `du = round(t×252)`, `DF = 1` se `du <= 0`; sem curva → `null` + `sensitivity_unavailable`; ADR-116), calculada na `QueryService` a partir do `delta`/`vega_brl` gravados e do forward de `metrics_term` (spot como fallback, com flag); `s > 5` liga `iv_forward_sensitive`. Na API: `iv_fwd_sensitivity_pts` em cada linha da `chain`, na `series` (última linha, também o campo `iv_fwd_sensitivity_pts` no topo do payload; `flags` ganha as de sensibilidade) e por perna do `structure_eval`. No PWA: asterisco sem cor depois da IV (cadeia, série, lista "IV por perna" do builder) e linha "Sensibilidade da IV ao forward" que abre o verbete; ajuda curta no Leigo, texto técnico no Expert; os números são os mesmos nos dois perfis.

**IV ATM 30 dias corridos (F12.1, ADR-067):** referência de comparação, nunca gravada. Campo `iv_atm_30cd` (% a.a.) + `iv_atm_30cd_flags` no `data` do `underlying` (`GET /api/t/{t}`, tool `underlying`), derivado do `iv_atm` por vencimento do `term` (ADR-114: a ATM de `derive/atm.py`, calculada na leitura sobre o smile de `metrics_series` e o forward de `metrics_term`; vencimento sem ATM → `null` + flag de `atm.py` em `flags` do `TermRow`): τ = dias corridos/365, variância total `iv²·τ` interpolada linear em τ entre o último vencimento ≤ 30/365 e o primeiro > 30/365; sem os dois lados → `null` + `no_30cd_bracket`. No PWA: métrica na tela do papel, ao lado da IV ATM 30d (Expert "IV ATM 30 dias corridos (sites)"; Leigo "Volatilidade em 30 dias corridos, como outros sites"); mesmos números nos perfis. O `iv_atm_30d` do painel segue a 30 pregões.

**IV no padrão dos sites (F11.3, ADR-063):** referência de comparação, nunca gravada. Mesmo fechamento da nossa IV invertido com Black-76 e `F = S/DF` (spot da sessão, `DF` da curva DI em `du = round(t×252)`, sem dividendo), campo `iv_site_pct` (% a.a.) em cada linha da `chain` e no topo da `series` (última linha). `null` + flag: `no_spot`, `no_rates`, `below_intrinsic_site` (preço abaixo do intrínseco sob esse forward), `iv_site_unavailable`. No PWA: linha na cadeia expandida e métrica na tela da série, rotuladas como convenção externa (Expert "IV (convenção sites: spot+juros)"; Leigo "Volatilidade no padrão de outros sites"); mesmos números nos dois perfis; builder não a mostra.

**Dividendo implícito por vencimento (F11.2, ADR-062):** cada linha de `term` (seção do `underlying`) ganha `implied_div_pv_brl` (`S − F·DF`, R$/ação em valor presente), `implied_div_yield_pct` (`−100·ln(DF·F/S)/T`, % a.a. contínuo) e `flags` (as de `metrics_term` + `expired`/`no_forward`/`no_spot`/`no_rates`), derivados na `QueryService` do forward de `metrics_term` e da curva DI em `du = round(t×252)`; sem insumo, `null` + flag. No PWA, duas colunas na tabela de vencimentos da tela do papel e o verbete "Dividendo implícito por vencimento"; números iguais nos perfis.

### 10.1 Stack do frontend

| Peça | Escolha | Por quê |
|---|---|---|
| UI | **React** | ecossistema do TanStack |
| Build | **Vite** | dev server rápido, code splitting por rota, build em container Node |
| Linguagem | **TypeScript** | o contrato da API vira tipo; erro de campo aparece no editor, não no celular |
| Roteamento | **TanStack Router** (file-based) | 4 destinos + 2 drill-downs mapeiam em `routes/` |
| Dados | **TanStack Query** | cache por chave, revalidação, estado de offline explícito |
| Estilo | **Tailwind v4** | os tokens do mockup (variáveis CSS) portam direto |
| PWA | **vite-plugin-pwa** (Workbox) | manifest, precache do shell e estratégia `NetworkFirst` para `/api` |
| Lint/check | `eslint` + `tsc --noEmit` | mesma disciplina do projeto Imoveis |

**SPA pura, sem framework full-stack.** O dado é EOD e vem por `/api`; SSR não traria nada a um PWA de um usuário atrás da tailnet. TanStack Start em modo SPA foi descartado (v0.4): só acrescentava a chave de SPA que muda entre versões e a tentação de *server function*. Com Vite + Router puro, não existe servidor no frontend para alguém usar — a regra da `QueryService` única passa a ser garantida pela stack.

**Build sem Node no Windows:** o build oficial roda no container (`node:26-slim`), como no projeto Imoveis; o serviço `web` do compose gera `web/dist`, que o FastAPI serve. Para o ciclo de dev, hot reload de Vite dentro do Podman no Windows sofre com a vigilância de arquivos entre volumes: usar o serviço `web-dev` com `CHOKIDAR_USEPOLLING=1` (ou Node local via `fnm`, opcional e nunca como caminho oficial).

Regras:
- Alvo de toque ≥ 44 px; **nada depende de hover**.
- Cadeia: put · strike · call; toque expande OI/volume/IV/spread em R$; toque longo marca perna para a estrutura.
- **Builder de estrutura**: pernas escolhidas na cadeia aparecem num rodapé fixo com prêmio líquido e breakeven, alimentando `POST /api/structure`.
- Filtro de faixa (`ATM ±3`, líquidas, todas) aplicado **no servidor**.
- Carimbo `sessão AAAA-MM-DD · D-1` no topo de todas as telas.
- Contraste AA; gráficos em SVG inline (≈4 KB), sem biblioteca.
- **Camada educacional**: toque no nome de qualquer métrica abre ficha (o que é · erro comum · o número de hoje). Aba "Aprender" com os três níveis do glossário. Conteúdo em `docs/glossario.md`, servido por `/api/glossary`.
- Regra de cobertura: **nenhuma métrica aparece na tela sem verbete** — script de conferência (`npm run coverage`, F5-C) comparando os campos tocáveis com as chaves do glossário; não é suíte de testes (ADR-019).

Offline: precache do shell; *network-first* para `/api` com fallback ao cache da última sessão; banner permanente com a data; sem cache → erro explícito.

---

## 11. Operação

- `prepare` compara `ETag`/`Last-Modified` em cada fonte baixada; 304 → não baixa.
- Parse **sem assumir ordem** (o arquivo é ordenado por instrumento); ao final, reconciliar `count(distinct refdate)` e linhas por data contra o trailer.
- Ano corrente: reparsear o arquivo anual inteiro e **substituir a partição** do ano. Anos fechados são imutáveis. Escrita atômica: `tmp/` → `os.replace`; nunca substituir antes de validar.
- Se uma data já carregada mudar de conteúdo (sha por data em `ingest_state`), registrar em `health` — a substituição já cuidou do dado.
- `model_version` sobe a cada mudança de fórmula e o histórico é **recalculado inteiro**, sobrescrevendo as tabelas derivadas (não há `model=vN/` nem ponteiro — o rank nunca mistura modelos).
- **Validação (sem suíte de testes — ADR-019):** cada fórmula e o parser são conferidos **no dado real** e por um caminho independente (contagem por fora, valor recalculado à mão); a medição fica registrada no `AGENTS.md`. Antes de qualquer troca de `model_version`, rodar o pipeline no histórico e comparar com a medição registrada.
- **Agendamento (ADR-036):** o `prepare-watch` é serviço padrão do `compose up` (`restart: unless-stopped`): roda ao iniciar e a cada hora (`--interval`, env `B3_WATCH_INTERVAL_MIN`). Ciclo sem arquivo novo (COTAHIST 304 + lake já construído com o mesmo sha256, mesmo `model_version`, sem falha de fonte pendente e `metrics_underlying` na última sessão) só confere e dorme (~0,3 s). Arquivo novo reconstrói o ano e calcula `metrics_*` das sessões novas. O `prepare` one-shot (profile `jobs`) continua para uso manual.
- **Sem Python no host:** nenhum passo do pipeline depende de `uv`/Python/Node instalados fora do container. O host precisa de Podman e `git`.
- `health()` reporta: última sessão, idade, contagem por data, `rate_source`, fontes ausentes, inconsistências, último erro.

---

## 12. Aceitação por fase

Os critérios vivem **só no `PLAN.md`**, por fase. Duplicá-los aqui fez as duas cópias divergirem na v0.3.

---

## 13. Riscos abertos

| Risco | Mitigação |
|---|---|
| PWA exige HTTPS | D11; Tailscale no F5, testado antes de a UI crescer |
| Fonte de OI é frágil (10 dias, layout próprio) | tabela separada e nullable; `days_to_liquidate` cai para `null` |
| Curva DI pode faltar | fallback em cascata + `rate_source` visível |
| Grade esparsa em papel pequeno | `sparse_chain` → `null`, nunca extrapolar |
| Divergência tela × agente | `QueryService` única + `mcp_smoke.py` comparando MCP × HTTP no dado real |
| Desdobramento tratado como dividendo | assinatura entre strikes (§6.6) + conferência com eventos reais de 2026 (SBSP ×0,2, SIMH ×2) + ajuste antes de RV (§6.5) |
| Choque de mercado lido como defeito do dado | ADR-034 (26/10/2026); aviso `rv_shock_day` na tela (ADR-035) |
| Paridade com estilos misturados | estilo por série (A8); puts todas europeias; calls americanas com ex-dividendo fora do forward e do smile |
| Sinal sem valor | **materializado**: o portão não passou (ADR-023); produto descritivo (ADR-024) |
| Universo pequeno demais para um "funil" | relatório de liquidez no F0; o produto aceita ser um painel de poucos papéis |
| Posição registrada fora da app → P&L diverge | abrir/fechar só pela app; reconciliação semanal contra o extrato da corretora |

---

## 14. Posições (F6)

O funil não pode recomendar o que você já tem. Posição é a ponte entre a decisão e o resultado.

### 14.1 Modelo

`position(id, underlying, kind, opened_at, closed_at, status, capital_committed, notes)`
`position_leg(position_id, ticker, side, type, maturity, qty, entry_price, entry_strike)`

A perna é identificada pelo `ticker` + `maturity` (a série); o strike vigente vem do leg do dia, já que a B3 o ajusta por provento. `entry_strike` é só registro.

`kind` (coberta, trava de alta, trava de baixa, straddle, put caixa…) é **derivado** das pernas, não digitado.

Regra de ouro: **posição só nasce e morre pela app** (`POST /api/positions` e `/close`). Cada evento grava uma linha no journal PostgreSQL; na abertura, a previsão estruturada (§6.12) é opcional mas pedida pelo formulário — sem ela, a posição fica fora da calibração. Registro manual fora da app é o que faz o P&L divergir da corretora.

### 14.2 Marcação e derivados (EOD, nunca live)

- Cada perna marcada pelo `mid` do dia; sem book, `close`, com flag `one_sided`.
- `pnl_brl = Σ perna (mark − entry) × qty × sinal`; `pnl_pct = 100·pnl / capital_committed` (em %, ADR-116) e `pnl_frac = pnl / capital_committed` (fração).
- Gregas líquidas: `Δ` também em R$ de exposição (`Δ × qty × spot`), `Θ` em R$/dia, `ν` em R$/ponto.
- `breakeven[]`: raízes do payoff linear por partes no vencimento.
- `iv_at_entry` vs `iv_atual` por subjacente — é a medida direta de "a tese de vol se realizou".

### 14.3 Alertas determinísticos

| Flag | Regra |
|---|---|
| `near_expiry` | `≤ 5` dias úteis |
| `itm` | `\|Δ\| > 0,85` em alguma perna |
| `delta_drift` | `\|Δ_now − Δ_entry\| > 0,25` |
| `event_in_window` | ex-dividendo (Δstrike) ou vencimento dentro do prazo |
| `thesis_failed` | previsão vinculada com `status = miss` |
| `capital_over` | `capital_committed > limite` |

### 14.4 UI

Cartão por posição: pernas, P&L (R$ e %), Δ/Θ/ν líquidos, breakevens, dias para o vencimento, uma linha de **"tese vs realidade"** (`vrp_z na entrada → iv hoje`, previsão → observado) e as flags.
Detalhe: payoff atual e no vencimento, tabela por perna com marcação do dia.

### 14.5 Uso pelo agente

`positions()` é tool do MCP (posições + agregados), e as descrições de `screen` e `structure_eval` mandam o agente consultá-la antes de recomendar. Sem isso o agente sugere dobrar exposição que você já tem — o erro mais caro e mais fácil de cometer.

---

## 15. Contexto do papel (F15)

O funil e a tool de opção respondem "o que a grade diz"; o `context` responde "o que o papel fez, o que está datado à frente e quanto custa entrar e sair" — para o agente situar uma opção antes de comentá-la. **Descritivo**: nenhum campo é alvo, probabilidade, nota, ranking ou taxa de acerto (ADR-024). Indicador gráfico entra como descrição ("IFR 28", "6% abaixo da média de 200"), nunca como gatilho; reabrir previsão exige ADR nova e portão pré-registrado fora da amostra (ADR-023).

### 15.1 Tabelas e versão (ADR-077)

`metrics_stock` (uma linha por `(refdate, ticker)`), `corporate_actions`, `lending` e `fx`, todas em `<tabela>/year=AAAA/part-0.parquet` com merge por `refdate` e escrita atômica no diretório de destino.

**Versão própria:** `STOCK_VERSION` (constante em `store/stock.py`, reexportada por `metrics/stock.py`) gravada em cada linha como `stock_version`. O `model_version` das opções **não** sobe por causa da F15. Histórico: **1** = primeira versão (01/12/2026); **2** = invariância à escala do `adx14`/`±DI` e do `open_gaps_60` + caminho lento do `adjust_late_publication` (ADR-083); **3** = escala **declarada** (`split`/`bonus` de `corporate_actions`, fonte (b) do §15.2) de volta à série + anulação dos campos cuja janela contém a barra de `unexplained_gap` (ADR-084); **4** = as flags de janela (`window_short`/`warmup_short`/`flat_window`) são decididas **antes** do anulamento por gap (ADR-086). Mudou fórmula → sobe a versão → `b3o stock-metrics --backfill` com o `prepare-watch` parado.

**Universo:** `prepare_state.universe` **atual** ∪ {`IBOV11`}, aplicado a todas as sessões em que o papel tem barra. Viés de sobrevivência registrado: papel que saiu do universo não tem histórico; leitura de data passada leva `universe_is_current`.

### 15.2 Série ajustada (ADR-078)

Barras brutas do papel desde a 1ª sessão do lake. Fontes de escala: (a) `strike_events` `kind = scale` (fator do B2); (b) `corporate_actions` `split`/`reverse_split`/`bonus` com `price_factor` e `ex_date` que o B2 não tem. Fontes de provento em dinheiro: (a) `corporate_actions` `dividend`/`jcp`/`income` **somados por `(ticker, ex_date)`**; (b) `strike_events` `dividend` com `amount = delta_strike / 100` (**magnitude** em centavos). Na mesma data a soma declarada vence; `|declarada − B2| > R$ 0,01` marca `dividend_source_mismatch`.

Algoritmo (a ordem importa): `f_e = 1 − D_e / C_raw_prev(e)` para **todos** os eventos antes de aplicar qualquer fator (com o fator de escala do mesmo dia, se houver) → razão acima de 30% não é ajustada (`dividend_suspicious`) → visibilidade `ex_date <= d` **e** `published_on <= d` (`published_on` = `approved_on`, senão `last_date_prior`; para o B2, a própria data) → produto por sufixo, a barra do evento já na escala nova → `adjust_source` ∈ {`declared`, `strike_events`, `mixed`, `none`} → `qty` ajustado só por escala (`Q · 1/fator`), `volume` não muda.

**Gap sem explicação (§4.1.8 do contrato, ADR-084):** `|ln(O_t/C_{t−1})| > ln(1,5)` na série ajustada, sem evento de escala nem provento na data, marca `unexplained_gap` na linha de `t`; todo campo cuja **janela documentada** (§15.3/§15.4: 5/20/60/252/253 barras) contém a barra também sai `null` **com a mesma flag**, até a barra sair da janela (medido na v4: 1.243 linhas). **Exceção — gap de mercado:** quando ≥ **5 papéis** têm `unexplained_gap` na **mesma sessão**, o salto é movimento do mercado e o campo **não** é anulado (a flag fica). No lake há **8 sessões** com gap: 2026-10-26 com **45 papéis** (dado real ratificado pela ADR-034) e **7 sessões com 1 papel cada**; antes da escala declarada (v2) eram 23 sessões/68 linhas — as 16 linhas a mais eram salto de `split`/`bonus` sem evento do B2. Anular 252 sessões de todo o universo por causa do choque seria apagar o dado. Indicadores **recursivos** (RSI/ATR/ADX/MACD) usam a janela como aquecimento, não como alcance: o resíduo decai com `α(1−α)^(n−1)` e é declarado na ADR-086.

`K_d = escala_após(d) · Π{f_e : d < e <= L}` é **constante** para as barras até `d`: a série como se via em `d` é a final dividida por `K_d`, e todo campo invariante a escala (retornos, `_pct`, RSI, ADX, %B, beta, skew, drawdown) é idêntico nas duas. **Exceção:** provento com `published_on > ex_date` — a sessão `d` com `ex_date <= d < published_on` é recalculada pelo caminho lento (`adjust_bars(as_of=d)`, vetores novos, leitura na posição de `d`, sem dividir por `K_d`) e leva `adjust_late_publication` (ADR-083).

### 15.3 Indicadores gráficos (ADR-083)

Wilder = `α = 1/n` com semente = média simples do primeiro bloco de `n` valores finitos; EMA = `α = 2/(n+1)` com semente SMA. Tudo vetorizado sobre a série inteira, lido na posição de `d`.

| Campo | Fórmula | Mín. barras |
|---|---|---|
| `ret_Nd_pct` | `100·(C_t/C_{t−N} − 1)`, N ∈ {5, 20, 60, 252} | N+1 |
| `dist_smaN_pct` | `100·(C_t/SMA_N(t) − 1)`, N ∈ {20, 50, 200} | N |
| `smaN_slope_pct` | `100·(SMA_N(t)/SMA_N(t−5) − 1)`, N ∈ {50, 200} | N+5 |
| `rsi14` | Wilder(14) de ganho/perda; `P=0,G>0` → 100; `G=P=0` → 50 | 15 |
| `macd_pct`, `macd_signal_pct`, `macd_hist_pct` | `100·(EMA12−EMA26)/C`; EMA9 do nível; nível − EMA9 | 26 / 34 / 34 |
| `atr14_pct` | `100·ATR/C`, `TR = max(H−L, |H−C_{t−1}|, |L−C_{t−1}|)`, Wilder(14) | 15 |
| `adx14`, `plus_di14`, `minus_di14` | `±DM` (0 no empate), Wilder(14) de TR/±DM, `±DI = 100·DM_s/TR_s`, `DX`, ADX = Wilder(14) de DX | 28 |
| `bb_pct_b`, `bb_width_pct` | `s` populacional (ddof=0); `%B = (C−(m−2s))/(4s)`; largura `100·4s/m`; `s=0` → `null` + `flat_window` | 20 |
| `high_252_brl`, `low_252_brl`, `dist_*_252_pct`, `sessions_since_high_252` | máx/mín das últimas 252 barras **incluindo hoje** | 252 (menos: `window_short`) |
| `donchianN_high/low_brl` | máx/mín das N barras **anteriores** (exclui hoje) | N+1 |
| `open_gaps_60` | gaps abertos nas últimas 60 barras (`L_t > H_{t−1}` / `H_t < L_{t−1}`), nenhum retorno ao nível | 61 |
| `vol_rel_20`, `up_volume_share_20_pct` | `V_t/média(V_{t−20..t−1})`; `100·ΣV↑/ΣV` | 21 |
| `close_vs_avg_pct` | `100·(C_t/AVG_t − 1)` | 1 |

**Empates de preço (medido 01/12/2026):** `H/L/C` entram em `directional_index` divididos pelo primeiro fechamento finito positivo, e as decisões de empate usam tolerância **relativa** de `1e-12`: `|+DM − −DM| ≤ 1e-12·max(|+DM|,|−DM|)` vale empate (os dois 0) e `L_t > H_{t−1}` exige diferença acima de `1e-12·|H_{t−1}|`. Sem isso a mesma sessão mudava `adx14` em **1,17e-3** (PETR4 2025-06-13) e `open_gaps_60` em **1** (ITUB4 2025-02-03) entre a série final e a série como se via em `d` — o preço é centavo inteiro vezes fator de ajuste e o empate exato é comum.

**Flags de janela (emitidas na origem, §15.11):** `window_short` quando o papel tem menos de **252** barras na sessão (os campos de 252 saem com o que houver e a flag diz que a janela é curta); `warmup_short` quando o RSI é publicado (≥ 15 barras) mas ainda com menos de **100** barras — a semente do Wilder ainda pesa; `flat_window` quando `bb_pct_b` é `null` por desvio-padrão zero com ≥ 20 barras (não confundir com `insufficient_history`, que é janela curta). As três saem **antes** do anulamento por gap, para a flag dizer o motivo certo (ADR-086).

### 15.4 Distribuição e mercado

`r_t = ln(C_t/C_{t−1})` da série ajustada, janela de 252 retornos, mínimo 120: `skew_252`, `exkurt_252`, `freq_2sd_252_pct`/`freq_3sd_252_pct` (`σ` ddof=1; normal ≈ 4,55% / 0,27%), `max_drawdown_252_pct` (sobre 253 barras, ≤ 0; exige as 253 — com 120–252 barras sai `null` + `window_short`), `worst_day_252_pct`/`best_day_252_pct`, `overnight_var_share_60_pct` (`100·Σg²/Σr²`, `g = ln(O_t/C_{t−1})`, mín. 40), `rv_cc_30` (`100·√252·std(r, ddof=1)`, 30 retornos, mín. 20 — **não** é o Yang-Zhang do `rv30`) e `rv_cc_ex1_30` (sem o maior `|r|`).

Benchmark `IBOV11` (escala; índice não tem provento) — **primeiro a interseção de datas, depois os retornos**: `beta_252`/`corr_252`/`idio_vol_252` (252 pares, mín. 120), `beta_60` (mín. 40), `rs_N_pp` (excesso contra o IBOV no mesmo intervalo de datas), `beta_fx_252`/`corr_fx_252` com `x = ln(PTAX_t/PTAX_{t−1})`. Sem barra do IBOV na sessão → `benchmark_missing`; o `IBOV11` é esparso no histórico (12 barras em 2024, 65 em 2025, 221 em 2026), então beta antigo é `null` com razão.

### 15.5 Vol em contexto (na leitura, nunca gravado)

`iv_vs_rv_fwd`: para cada sessão das **últimas 252 barras do papel** (série ajustada; **não** as últimas 252 datas com IV) com `iv_atm_30d` e **≥ 30 barras do papel** em `(s, d]`, `rv_fwd(s)` dos 30 primeiros retornos após `s`; devolve `n`, mediana, p25, p75 de `iv − rv`, e `n` conta só as sessões que fecharam a janela (sessão com IV e menos de 30 barras do papel depois de `s` fica fora). **Nunca** fração de positivos (seria taxa de acerto). Rótulo: "descritivo: janelas já fechadas; o mesmo teste como sinal não passou (ADR-023)". `earnings_moves`: `100·(C_{E+1}/C_{E−1} − 1)` dos últimos 8 resultados já entregues + mediana do módulo. `earnings_implied`: desde 04/12/2026 (ADR-113) repassa a conta do `event_moves` para o próximo resultado (ADR-095 revista, 1 desvio, IV ATM por vencimento de `derive/atm.py`, ADR-114), com as mesmas flags de ausência; a fórmula antiga `(σ2² − σ1²)·t2` com escala `√(2/π)` saiu (rótulo "não é previsão"). Resultado futuro visto de `d` é sempre `estimated` (`earnings_estimated`) — inclusive quando o lake de hoje já traz o resultado como `actual`. A seção `vol` repassa `rv_cc_30`, `rv_cc_ex1_30` **e** `rv_shock_date`/`rv_shock_share_pct` do pregão dominante (a mesma leitura do `underlying`: um pregão com ≥ 50% da variância de 30 pregões, fechamento a fechamento).

### 15.6 Proventos

`div_ttm_brl` = soma, na escala de `d`, dos proventos visíveis com `ex_date` nas últimas 252 barras (cada `D_e` multiplicado pelos fatores de escala de `(e, d]`); `div_yield_ttm_pct = 100·div_ttm/close_brl`. Declarados à frente (`published_on <= d`, `ex_date` nula ou `> d`) vêm como `declared`; projetados repetem o calendário do ano anterior (mesmo dia da semana na mesma semana ISO; `estimated`, rótulo "repetição do calendário do ano anterior; não é anúncio"), só se a data estimada cai em `(d, d+120 dias]` e não há declarado a menos de 30 dias.

### 15.7 Atividade em opções e aluguel

Opções: linhas `070`/`080` da sessão com o papel resolvido **pelo ISIN**, deduplicadas por `(ticker, refdate)` ficando a de maior `volume`; `IBOV11` fica fora (opções de índice resolvem para ela). `call_volume_brl`/`put_volume_brl`/`opt_volume_brl`, `put_call_volume_ratio` (`call = 0` → `null` + `no_call_volume`), `opt_volume_rel_20` (média das 20 sessões anteriores do lake, sessão sem negócio = 0 no divisor). `trades` **nunca** é usado (trunca acima de 99.999).

Aluguel (ADR-080): `lent_qty` = ações em aberto na fonte, `lend_rate_pct` = taxa tomador média ponderada, `lent_days_to_cover = lent_qty / média de qty das 20 sessões do lake` (divisor 20), `lent_chg_5d_pct`/`lent_chg_20d_pct` em datas **da fonte**. Fora da janela D-21 do BDI: `null` + `lending_unavailable`.

### 15.8 Custo de ida e volta, posição no histórico e mudanças (leitura)

`roundtrip_vol_pts = spread_brl / vega_brl` (pontos de vol); `spread` nulo, `vega <= 0,0001` → `null` + `roundtrip_unavailable` **na linha** (as `flags` da `ChainRow` e as do `SeriesDetail`). Aparece em `chain` e em `series` (nesta, o bid/ask vêm do `raw_cotahist` da data da última linha, preço por ação = valor ÷ `quote_factor`, lado `<= 0` → `None`).
`history_position`: `pct_252(x) = 100·#{x_s <= x_d}/n` nas últimas 252 sessões com `x` não nulo (mín. 60) para `rsi14`, `atr14_pct`, `vol_rel_20`, `rv_cc_30` (de `metrics_stock`) e `rv30`, `vrp`, `rr25` (de `metrics_underlying`, só linhas do `model_version` da sessão, janela das últimas 252 linhas do papel; hoje presente com < 60 observações → `null` + `warmup_short`, como o `skew_pct` do screen). Comparação **entre papéis** é ranking e fica fora (ADR-024 item 3).
`changes`: diferença entre `d` e a sessão anterior do lake com linha do papel para `close_brl` (%), `iv_atm_30d`, `rr25`, `rv20` (pts) e `vol_rel_20` (**x**, `vol_rel_20(d) − vol_rel_20(d−1)`, não a razão entre as duas razões de volume), mais eventos novos (`corporate_actions` com `sessão anterior < approved_on <= d`, `strike_events` com `date = d`).

### 15.9 Pipeline e prova do atalho

Estágio **9d** do `prepare` (depois do 9b) e comando `b3o stock-metrics` (`--date`, `--backfill`). O estágio **7b** (`corporate_actions`) usa o universo do `prepare_state` (o do último prepare): o estágio 9 (liquidez) é quem preenche `universe` e roda **depois** dele — com o universo em memória (vazio nesse ponto) o 7b nunca rodava. Falha das fontes novas (`corporate_actions` 7b, `fx` 8b, `lending` 8c) vai para `prepare_state.f15_failures` e **não** para `failures` (o watch não reconstrói o ano por fonte nova fora do ar); falha do 9d vai para `failures`. `_up_to_date` exige `metrics_stock` com linha em `state.last_session`; tabela vazia → `stock_metrics_missing`, versão diferente → `stock_version_mismatch`.

**Memória do backfill:** a atividade em opções é calculada **sessão a sessão** (lê `options_on(dia)`, chama `options_activity` por papel do universo e descarta as linhas). Guardar as linhas de opção das 748 sessões (12.202 linhas por dia) estourava a VM sem swap (exit 137, `global_oom`). Backfill medido 01/12/2026 com a `app` parada: **177.004 linhas · 728 sessões · 271 papéis · 113 s**.

**Prova obrigatória do atalho** (`scripts/f15_slow_path.py`): 3 papéis com provento (PETR4, VALE3, ITUB4) e 1 com escala (SBSP3), 2 sessões antigas cada (mais `--all`), recalculando pelo caminho lento. Medido em 01/12/2026: **46 casos, pior 3,801403636316536e-13** contra tolerância 1e-9, `close_brl` idêntico em todas. Recálculo independente (`scripts/f15_recalc.py`, sem importar `b3o`): `rsi14`, `atr14_pct`, `adx14`, `bb_pct_b`, `beta_252`, `skew_252`, `max_drawdown_252_pct` e `div_yield_ttm_pct` de PETR4/VALE3/ITUB4 na última sessão com **pior 2,49e-14** (tolerância 1e-6).

### 15.10 Consulta, HTTP e MCP

`QueryService.context(ticker, date=None, sections=ALL_CONTEXT_SECTIONS, horizon_days=45)`; `ALL_CONTEXT_SECTIONS = (price, technical, distribution, market, vol, dividends, events_ahead, options_activity, lending, history_position, changes)`. HTTP `GET /api/t/{ticker}/context?date=&sections=&horizon_days=` (registrada **antes** do catch-all) e tool MCP `context` chamam o mesmo `context_payload`; `stock_version` vai **dentro de `data`** (o `envelope()` não muda). `sections=price` devolve `events_ahead: []` + `events_horizon_days` (mesmo sem pedir a seção) — o `envelope(..., list_key="events_ahead")` exige a chave, e antes dela faltar dava `KeyError` → 500. `meta.total` conta os eventos **antes** do corte em 60 e `meta.truncated` diz se houve corte (antes contava a lista já cortada e era sempre `false`). Listas: `earnings_moves` ≤ 8, proventos ≤ 12, `events_ahead` ≤ 60 (é a `list_key` do truncamento), teto de 200 KB. Ticker inexistente → `ticker_not_found`; seção desconhecida ou `horizon_days ∉ [1, 365]` → `bad_request`; `metrics_stock` sem a sessão → seções `null` + `stock_metrics_missing` (nunca 500). Texto da tool: "Não use para prever preço nem para escolher operação: nenhum campo é alvo ou probabilidade".

`health.f15`: `stock_metrics {last_refdate, rows_last, stock_version, mismatch}`, `corporate_actions {rows, last_seen_at, unmapped}`, `lending {last_refdate} | {error}`, `fx {last_refdate} | {error}`, `macro_calendar {valid_until, next_event, stale} | {error}`, `f15_failures`. O `stat` das partições novas e do YAML entra na chave do cache do `/api/health`; `macro_calendar.stale` (depende do relógio) é calculado fora do cache.

### 15.11 Flags

`insufficient_history`, `warmup_short`, `window_short`, `flat_window`, `benchmark_missing`, `fx_missing`, `dividend_suspicious`, `dividend_source_mismatch`, `adjust_late_publication`, `unexplained_gap`, `no_event_variance`, `no_event_bracket`, `earnings_estimated`, `no_call_volume`, `roundtrip_unavailable`, `lending_unavailable`, `macro_calendar_stale`, `macro_calendar_missing`, `stock_version_mismatch`, `stock_metrics_missing`, `universe_is_current`.

### 15.12 Fontes e limites medidos

| Fonte | O que entrega | Limitação registrada |
|---|---|---|
| PTAX (SGS 1) | `ptax_sell` diário | exige `dataInicial`/`dataFinal` e ≤ ~10 anos (fora disso HTTP 406); ponto decimal |
| Proventos B3 (`listedCompaniesProxy`) | declarados com `approvedOn` e `factor` | endpoint não oficial; units ausentes; JCP **bruto** |
| Aluguel (BDI) | posições em aberto e taxa tomador | janela **D-21**; linha "Total" dobra a quantidade; sem backfill |
| CVM (ITR/DFP/FCA) | calendário de resultados (já existente) | fora da F15 para fundamentos |
| Agenda macro (YAML) | FOMC, Copom, IPCA | só data lida em página oficial; payroll fora (BLS 403) |

### 15.13 Números de referência (sessão 2026-11-30, `STOCK_VERSION` 4)

PETR4: `rsi14` 34,217978255121366 · `atr14_pct` 4,293650270262283 · `adx14` 41,676000475840546 · `bb_pct_b` 0,2745405674970411 · `beta_252` 0,47134729677129483 · `skew_252` −0,38306345097282224 · `max_drawdown_252_pct` −32,05428954423593 · `div_yield_ttm_pct` 7,152343007410949. VALE3: `rsi14` 38,12651497060501 · `beta_252` 0,3722727708275046 · `div_ttm_brl` 5,6124929550000004 · `div_yield_ttm_pct` 9,743911380208333. ITUB4: `rsi14` 59,37058720877259 · `beta_252` 1,0641812494165037 · `div_yield_ttm_pct` 7,081181519276184. BOVA11 × IBOV11: `beta_252` 0,9912750926495772. Tabela: 177.004 linhas, 728 sessões, 271 papéis, 269 linhas na última sessão (papel do universo sem negócio no dia não gera barra), `stock_version` 4; `close_adj_brl × close_brl` na prova do atalho: pior 7,1e-15. Flags do backfill da v4: `unexplained_gap=1243`, `window_short=66089`, `warmup_short=22754`, `flat_window=29`, `dividend_source_mismatch=12481`, `lending_unavailable=168331`, `benchmark_missing=100223`.

---

## 16. Cobertura da sessão (F16)

**Problema que fecha:** a queda de `iv_atm_30d` de 57 para 7 papéis não aparecia em lugar nenhum. O `health` não tinha campo de cobertura e a sessão parecia normal.

### 16.1 `QueryService.coverage(refdate)`

Uma leitura por sessão (`refdate = ?`, partição do ano), devolvida no bloco `coverage` do `Health` e em `ScreenBundle`/`ScreenSummary` (rodapé do `b3o screen` e do markdown). Forma:

```text
coverage = {
  session: "AAAA-MM-DD",
  underlying: {rows, iv_atm_30d, vrp, forward_30d, days_to_liquidate} | {error: {code, message, hint}},
  series:     {rows, is_liquid} | {error: ...},
  raw_series: <int> | {error: ...},
  iv_atm_coverage_pct: <float> | null,
  iv_atm_coverage_low: <bool> | null,
}
```

- `underlying` = `count(*)`, `count(iv_atm_30d)`, `count(vrp)`, `count(forward_30d)` e `count(days_to_liquidate)` de `metrics_underlying` na sessão.
- `series` = `count(*)` e `count(*) FILTER (WHERE is_liquid)` de `metrics_series` na sessão.
- `raw_series` = `count(DISTINCT ticker) FILTER (WHERE tpmerc IN ('070','080'))` do `raw_cotahist` da sessão — o denominador da grade do dia, **diferente** de `series.rows`.
- `iv_atm_coverage_pct = 100 × iv_atm_30d / underlying.rows`, sem arredondar no cálculo (a serialização arredonda).

**Falha explícita:** tabela ausente ou sem linha na sessão vira `{"error": ...}` **naquele item**, nunca `0`. `raw_series = 0` só é devolvido quando a sessão **existe** no COTAHIST e nenhuma linha é de opção; sessão ausente é `no_session`. Um item com erro deixa `iv_atm_coverage_pct`/`iv_atm_coverage_low` em `null`, com o código no item.

**Piso declarado:** `IV_ATM_COVERAGE_LOW_PCT = 10.0` (% de linhas de papel com `iv_atm_30d`). `iv_atm_coverage_low = iv_atm_coverage_pct < 10.0`. O piso foi declarado **antes** de o modelo 9 rodar e **não** foi reajustado depois (P-L).

**Cache:** o bloco entra **dentro** do cálculo cacheado do `health`, não é segunda varredura na borda. A chave do cache (`_health_key`) inclui o `stat` do `raw_cotahist` do ano, além dos sidecars de estado e das partições de métrica/curva — sem isso, chegar arquivo novo sem métrica nova devolveria cobertura velha.

### 16.2 Números medidos (02/12/2026)

Antes do modelo 9: 2026-12-01 **7/171 = 4,09%** (`iv_atm_coverage_low = true`), 2025-12-02 **7/164 = 4,27%** (flag `true`); `is_liquid` **94/11.631** e `raw_series` **11.633** em 01/12. Depois do modelo 9: 2026-12-01 **46/171**, 2026-11-30 **111/169**, 2025-12-02 **58/164**. O piso de 10% não foi alterado; a sessão de 2025 continua marcada.

**O que nunca acontece:** cobertura ausente virar zero; `iv_atm_coverage_low` ser lido como julgamento de papel; `underlying.rows` ser comparado com `raw_series` como se fossem o mesmo denominador; a cobertura ser recalculada fora do cache do `health`.

---

## 17. Escada do forward (F16, modelo 9)

`model_version` **8 → 9** (a única mudança de fórmula da F16). O domínio de `forward_method` em `metrics_term` passa a ser `crossing | ols | two_pairs | carry | none`.

### 17.1 Regra, em ordem

1. **3+ pares utilizáveis** — caminho antigo intacto: cruzamento E/E (com o guarda de DF implícito `[0,5; 1,5]`) e, sem cruzamento, OLS com `MIN_OLS_PAIRS = 3`; o resultado passa por `_carry_plausible` (ADR-020/066). Forward de paridade rejeitado por carry → `null` + `forward_outlier`.
2. **Exatamente 2 pares** — o cruzamento é tentado, mas só vale se o carry que ele implica ficar a **±`TWO_PAIR_CARRY_TOL = 0,02`** (2,0 p.p. a.a.) do carry da curva:

   ```text
   implied = ln(F / S) / t
   curve   = −ln(DF) / t          # r contínuo da curva, dividendo zero
   |implied − curve| ≤ 0,02       # a.a.
   ```

   Aceito: `forward_method = "two_pairs"`, flag `forward_two_pairs`. Sem curva, sem `t` ou preço inválido, o teste falha e o passo 3 decide.
3. **0 ou 1 par, ou 2 rejeitado** — carry da curva, com dividendo esperado **zero**:

   ```text
   F = S / DF = S · exp(−ln DF)
   forward_method = "carry"        flag forward_from_carry
   ```

   `log_df` é **negativo**; `F > S` é o esperado. Sem curva ou `t ≤ 0`, o vencimento continua `null` + `forward_few_pairs`.

**Regra dura:** um forward de paridade que **existiu** e foi rejeitado por `_carry_plausible` **não** é substituído pelo carry — vira `null` + `forward_outlier`. A escada só preenche o vazio de **falta de par**, nunca "conserta" um número medido que a sanidade recusou.

### 17.2 Propagação e bracket de 30d

A `SeriesRow` herda `forward_two_pairs`/`forward_from_carry` do vencimento (`_maturity_series_flags`), e a linha do papel herda a origem das **duas pontas** do bracket de `iv_atm_30d` (`_atm_bracket_origin_flags`) — se qualquer ponta veio de carry, a IV do papel está ancorada em `q = 0` e a flag diz isso. Sem `iv_atm_30d`, não há âncora para descrever e a lista sai vazia.

**A2 não foi necessária:** `atm_interpolate_30d` já usava o vizinho válido mais próximo; o que faltava era o forward da ponta, não a escolha do vencimento.

### 17.3 O que mudou (restatements honestos)

Backfill integral: **729 sessões, 545,5 s**, tudo `model_version = 9`. `metrics_term` **707.428** linhas por método: `carry` **566.114**, `crossing` **76.716**, `none` **42.818**, `ols` **17.230**, `two_pairs` **4.550**. `metrics_series` **7.850.808** linhas, **5.931.470** com IV; `no_30d_bracket` continua em **63.469** papel-sessões.

Cobertura de `iv_atm_30d`: mediana de papéis **31 → 84** (piso acordado ≥ 80), pior sessão **5 → 40** (2025-03-10, 40/150), **zero** sessões com ≤ 10 (antes 74), máximo **127**. Por ano: 2024 mediana **77**, 2025 **84**, 2026 **96**. O degrau de calendário de 2025-12-02 subiu **7 → 58/164**.

Ficaram **idênticos**: `iv_atm_30d`, `vrp`, rank/percentil, `rr25` e a IV das séries existentes. Mudaram em **poucos papéis**, porque o bracket de 30/90 dias passou a incluir vencimento que ganhou forward: `ts_slope_30_90` (VALE3 −3,231139 → −2,835436), `forward_30d`/`implied_div_yield_30d` (BBDC4), `exp_move_1s` e o straddle do termo; `rr25` de HAPV3 virou `null` porque `skew_maturity = atm.front` passou a apontar para vencimento sem 5 strikes na banda. Isso é coberto pela regra do `model_version`: fórmula mudou → versão nova + backfill, sem misturar modelos.

**O que nunca acontece:** IV extrapolada (`iv_extrapolated` segue bloqueando); carry com dividendo diferente de zero; 2 pares aceitos sem a âncora de carry; forward de paridade rejeitado trocado por carry; `model_version` misturado no rank.

---

## 18. Dados da sessão (F16)

### 18.1 OI (open interest)

O BDI publica com atraso de publicação, não em D-1 garantido. Medido em 02/12/2026: o OI de **2026-12-01 já estava publicado** (38.434 séries, 3.041.224 bytes) — o `prepare` de 01/12 às 22:42 rodou antes da publicação. As sessões de **02/12** e **28/11** respondiam `Nenhum resultado` no momento da verificação.

**Decisão (dono):** OI defasado continua `null` + `oi_unavailable`. **Não** se usa a última data disponível: não existe `oi_lag_sessions`, e `days_to_liquidate` não atravessa sessão. O `health` diz a última data do OI em `oi_available_dates`; a ausência é explícita.

**Ordem importa:** o OI pode publicar **depois** do `metrics` da noite. Medido em 02/12/2026: `days_to_liquidate` ficou **0/171 em 01/12** e **169/169 em 30/11** logo após o backfill, porque a métrica de 01/12 foi calculada antes de o OI entrar. Um único `b3o metrics --date 2026-12-01` (7 s) trouxe **171/171**, com `iv_atm_30d` inalterado (46/171): o incremental do `prepare` só calcula sessões **posteriores** à última com métrica, então a sessão que já existe precisa do `--date`; isso não é OI inexistente.

**F18.2 — o OI tardio entra sozinho (ADR-105, `docs/contratos/f18.md` §3.1).** A cada ciclo (inclusive no atalho "nada novo" do watch) o `prepare-watch` procura a sessão mais recente **com métrica e sem OI** dentro da janela D-21 (`QueryService.oi_pending_session`, no calendário do lake, nunca pelo relógio). Para ela: sonda o status do capítulo do BDI (informativo) e a **página 1** da tabela (`POST …/OpenPositionsEquities/D/D/1/1`, `table.pageCount`). `pageCount > 0` é a única prova de publicação — o status é por capítulo e `Republished` com `errata` não é ausência (medido: 02/12 tinha 38.886 linhas nesse estado). Publicado → importa pelo **mesmo importador do `prepare`** (`fetch_open_interest`) e roda `metrics --date D` **uma vez**; a sessão sai da fila no ciclo seguinte. `pageCount = 0`, `Nenhum resultado` ou falha de rede → nada muda no ciclo e a sessão fica pendente (P-N); falha aqui não entra em `failures` e não força o watch a reconstruir o ano. O `health` expõe `oi_pending_session` (calculado do lake) e `oi_bdi_status` (texto do capítulo da última checagem, guardado no sidecar `prepare_state.oi_late`; o `health` não faz rede).

**Export CSV preso → página JSON (medido em 03/12/2026).** O export CSV do BDI pode ficar preso numa data: o CSV de **02/12** estourou `ReadTimeout` em 3 tentativas de 120 s (e numa sonda de 240 s), enquanto a **mesma tabela** pela página JSON respondeu 39 páginas de 1.000 linhas em **37 s**, com os mesmos valores do CSV de 01/12 em 3 séries (`PETRL436` 827.300, `PETRX393` 1.376.400, `PETRL44` 2.266.000). O `fetch_open_interest` tenta o CSV (caminho normal do `prepare`), depois a mesma tabela paginada (`/table/{Name}/{D}/{D}/{página}/1000`), alimentando os mesmos `OIRow` e `save_open_interest`. O JSON escreve `0` onde o CSV escreve `-`; como o lake inteiro (**702.937** linhas) não tem zero numérico em `covered_qty`/`uncovered_qty`/`oi`/`total_qty`, o transporte JSON trata `0` como `null` — reproduz o CSV, nunca zero silencioso.

### 18.1b Negócios sem truncamento (F18.3)

A tabela `trades_bdi` (`refdate`, `ticker`, `trades_full`, `source = bdi_consolidated`) vem de `ConsolidatedTradesEquities` do BDI ("Resumo de ações", janela **D-21**, SLA 08:00 do dia seguinte) e é preenchida pelo `prepare` (também no atalho "nada novo" do watch, para a primeira carga) para cada sessão da janela que ainda não tem linha. A primeira carga pega as 21 sessões disponíveis; daí em diante o histórico acumula, e o que é anterior à primeira carga **não** se reconstrói. O export CSV aceita **intervalo** (2 dias = 127.667 linhas em ~15 s; dia único = 64.316 linhas/5 MB em ~5–9 s) e o header muda: dia único tem 20 colunas sem a data; intervalo tem 21 com `Data do negócio` (`DD/MM/YYYY`). A página JSON é o plano B. `trades_full` é `null` + `trades_full_unavailable` na sessão sem linha; `trades` (COTAHIST) e `trades_5d` continuam como eram, sem misturar fontes. `trades_truncated` passa a exigir `trades_full ≥ 100.000` **e** `trades ≠ trades_full` (a regra antiga, `= 99999`, nunca disparava: o campo perde o dígito dos cem mil em vez de saturar). Medido em 27/11/2026: B3SA3 **113.724** no BDI contra 13.698 no COTAHIST, BOVA11 **120.834** contra 20.793; PETRL44 **829** nos dois.

### 18.2 `lending` (aluguel)

`Nenhum resultado` **não é `bad_data`**. A fonte devolve 200 com header e uma linha `Nenhum resultado` tanto para sessão ainda não publicada quanto para fora da janela D-21. Nesse caso `LendingResult.published = False`, **nada é gravado**, o dia fica pendente e o `prepare` seguinte tenta de novo.

O que **é** `bad_data` é o corpo com header e zero linha de dado **sem** o marcador — aí o export/parse mudou. A distinção está em `_no_data_marker` (primeiras 20 linhas, case-insensitive), não em posição fixa de header.

**Critério de aceitação pendente:** duas sessões seguidas sem `bad_data` de `lending`. Na medição de 02/12/2026 havia uma sessão; falta a segunda.

### 18.3 `macro_calendar`

A data do IPCA de referência **12/2026** foi corrigida de 2027-01-14 para **2027-01-12**, lida em 02/12/2026 na página oficial do IBGE (calendário de divulgações do IPCA; a página geral do portal listava só até 11/12/2026). `valid_until` passou a **2027-01-12**; de 02/12/2026 até lá são **41 dias**.

**F18.4 — a agenda mora no lake e o watch a atualiza 1×/dia (contrato §3.3).** O YAML passou de `src/b3o/data/macro_calendar.yaml` (imagem) para `<data_dir>/macro_calendar.yaml`; o da imagem é **semente**, copiada só quando o do lake não existe. O `prepare-watch` chama `b3o.ingest.macro.refresh_macro_calendar` a cada ciclo, mas o estado `macro_refresh_state.json` (`refreshed_on`) faz a sondagem acontecer **no máximo 1× por dia de parede**; depois disso não há rede. As únicas fontes automáticas são **IPCA** (`…/api/v3/calendario/9256`, filtro `produto_id == 9256`) e **FOMC** (HTML do Fed); **Copom não tem leitor** (SPA sem as datas no HTML) e **payroll foi cortado** (S4 `fail`). O merge **só acrescenta** `(data, tipo)` que falta e preserva a linha existente byte a byte (inclusive Copom) — nada é apagado ou editado; `valid_until` é o mínimo de cobertura do conjunto e só pode subir. Cada linha nova carrega a URL de onde veio (API do IBGE para IPCA; página do Fed para FOMC). Fonte fora do ar → nenhuma data inventada, status no relatório/estado e `f15_failures`, sem derrubar o ciclo. O script `backend/scripts/macro_refresh.py` é a execução manual da mesma rotina (sonda sempre; grava com `--apply`).

O `stale` é `(valid_until − hoje).days < 60` (recalculado fora do cache, porque depende do relógio) e continua **`true`**: 41 < 60. O limiar de 60 dias não é atingível sem uma data oficial de fevereiro/2027, que o IBGE ainda não publica. **Pendência do dono:** esperar a publicação ou rever o limiar; a regra não muda até a decisão.

**O que nunca acontece:** data de calendário inventada ou inferida; `Nenhum resultado` tratado como dado torto; OI de outra sessão usado como se fosse a atual; zero silencioso no lugar de `null` + flag.

### 18.4 F18.5/F18.6 — skew com mais cobertura e fim da classe (modelo 10)

Contrato §3.4 e ADR-104 revista (S8). A regra do skew está na §6.8: prefere o vencimento de hoje **quando ele tem `rr25` calculável**, senão o de `|t − 30/252|` mínimo entre os que têm. As duas mudanças andam juntas num backfill só: `model_version` 10 em `backend/config.yaml`, `skew_maturity`/`skew_t` novos em `metrics_underlying`, `signal_class` nulo em toda linha e contagem de classes removida do resumo do `b3o metrics`. `front_maturity` permanece a do ATM — `exp_move_1s_30d`, `forward_30d` e `implied_div_yield_30d` não mudam no modelo 10.

A prova independente é `backend/scripts/f18_5_proof.py` (snapshot antes do backfill, `compare` depois, sem importar `b3o`): exige `EXCEPT ALL` zero nos dois sentidos para `rr25`/`bfly25` nas papel-sessões que já tinham `rr25` e para os três campos `front_*` em todas as linhas, `signal_class` nulo e `model_version = 10`. Backfill em 03/12/2026: **730 sessões, 508,9 s, RSS 2.154 MB**, 118.187 linhas de papel, `skew_fallback_maturity` em 9.649 linhas. Os números medidos ficam em `data/out/f18-5-2026-12-03/{before,compare}.json`.

---

## 19. Custo de execução (F16)

### 19.1 Módulo e config

`backend/src/b3o/derive/cost.py` é **puro** (sem I/O, sem DuckDB, sem numpy): `round_trip_cost(legs, config) -> CostBreakdown`. A tabela vem de `config.yaml → costs:` (`CostConfig`/`FeeRates`), validada em `config.py`; `source` e `as_of` são **obrigatórios** para a tarifa ser usada. Sem o bloco, a config vazia devolve `total_brl = null` + `cost_not_configured` — nunca zero. `load_cost_config` lê só o bloco para a API; YAML torto vira `bad_config`, não custo zero.

Convenções de entrada (`CostInput`): `price_brl` **por ação** em R$ (opção: `mid` gravado ÷ `quote_factor`; ação: fechamento); `quantity` em **ações**; `volume_brl` é o volume **financeiro da série na sessão** (`raw.volume / 100`); `quote_factor` é informativo porque o preço já é por ação. `quantity <= 0`, `kind`/`side` inválido e preço não finito são `ValueError` (erro de forma, não dado ausente).

### 19.2 Componentes e fórmulas

| Componente | Base | Opção | Ação/ETF/BDR |
|---|---|---:|---:|
| `emolumentos_negociacao_brl` | financeiro da perna | 0,0370% | 0,00500% |
| `emolumentos_liquidacao_brl` | financeiro da perna | 0,0275% | 0,02240% (CCP) |
| `registro_brl` | financeiro da perna | 0,0695% | 0,0026% (TTA) |
| `corretagem_brl` | `quantity / 100 × R$` | R$ 0,00 (premissa) | R$ 0,00 (premissa) |
| `spread_brl` | `(ask − bid) × quantity` | book dos dois lados | book dos dois lados |
| `slippage_brl` | financeiro da perna | 0,05% (cabe) / 0,50% (não cabe) | idem |

- **Financeiro da perna** = `price_brl × quantity`; `notional_brl` no `LegCost` mostra a conta. `quote_factor` **não** entra de novo.
- **Ida e volta = 2 travessias** (`ROUND_TRIP_CROSSINGS = 2`): emolumentos, corretagem e slippage duas vezes; spread **cheio** × quantidade (metade na entrada, metade na saída). `one_way_total_brl` publica a travessia única. Premissa declarada: encerramento ao mesmo financeiro da abertura (não há preço de saída no EOD).
- **Spread:** só com `bid > 0`, `ask > 0` e `ask > bid`; senão `None` + `no_book` (book de um lado ou cruzado não tem metade de spread).
- **Slippage:** proxy declarado, não medição de impacto; `notional <= volume_brl` → `fit_pct`, senão `excess_pct`; volume ausente → `None` + `volume_missing`. Não é zero no caso líquido.
- **Total:** `total_brl = 2 × one_way_total_brl`; é `None` quando **qualquer** componente é desconhecido (`cost_incomplete`), nunca a soma parcial. `total_pct_of_premium = 100 × total / premium_brl`, com `premium_brl = Σ |preço × quantidade|` das pernas de **opção**; estrutura só de ação tem `no_premium`.
- `config` viaja no breakdown (`cost.config`) com `source`/`as_of` de cada componente — número sem procedência envelhece em silêncio.

### 19.3 Onde aparece

`structure_eval` devolve `cost` e os líquidos derivados na borda: `net_premium_with_cost_brl` (bruto + total), `net_max_loss_brl` (perda + total), `net_max_gain_brl` (ganho − total) e `net_payoff` (cada ponto do payoff − total). O `payoff` bruto continua visível. Sem `total_brl`, todo `net_*` é `null`. O CLI `b3o struct` e a tool `structure_eval` herdam o mesmo payload.

### 19.4 Prova (PETR4, 01/12/2026)

PETRL44, 100 ações, prêmio R$ 88,00: **R$ 7,32384** = spread **R$ 7,00** + tarifas **R$ 0,23584** (0,06512 + 0,04840 + 0,12232) + slippage **R$ 0,088**; **8,3225%** do prêmio; conta à mão campo a campo com diferença **0**. PETRA454 (`bid = 0`): `spread_brl = null`, `total_brl = null`, flags `["cost_incomplete", "no_book"]`. Estrutura só de ação: total calculado, percentual `null` + `no_premium`. Config ausente: `total = null` + `cost_not_configured`.

**O que nunca acontece:** custo estimado sem tabela; spread de um lado virando metade do book; slippage apresentado como impacto medido; total parcial publicado como total; `null` virando zero; exercício e IR cobrados (fora do escopo).

---

## 20. Executabilidade (F16)

O bloco `executability` acompanha **todo** `structure_eval` e o `POST /api/structure`/tool/CLI. Forma:

```text
executability = {
  all_legs_liquid: bool,
  executable: bool,
  n_liquid_series: int,
  legs: [{ticker, kind, is_liquid, reason, quantity_requested,
          requested_brl, volume_brl, size_fits_volume, flags}],
  flags: [ ... ],
}
```

- `is_liquid` é o marcador **gravado** da série (§6.9, `metrics_series`): o `structure_eval` não recalcula a regra. A perna de ação é sempre `is_liquid = true` (o que se mede nela é o volume).
- `n_liquid_series` = número de séries de opção do papel na sessão com `is_liquid` verdadeiro. É a mesma verdade que o `chain`/`screen` leem; não é `n_liquid_strikes` do termo.
- `requested_brl = price_brl × quantity`; `volume_brl = raw.volume / 100`; `size_fits_volume = requested_brl <= volume_brl` (`None` sem volume).
- `executable = all_legs_liquid and not (tem opção and n_liquid_series == 0)`.
- `reason` só existe na perna de opção fora da regra, na ordem: `strike_zero`, `not_in_session`, `few_trades_5d`, `no_book`, `wide_spread`, `no_trade_today`, `illiquid_unknown`. Ele **explica** a flag já gravada (`no_trade_5d`, `one_sided`, `wide_spread`); não refaz o limiar de spread nem a janela de 5 negócios.

**Gate `liquid_only`** (default **`false`**, campo do corpo do `POST /api/structure` e parâmetro da tool/CLI): quando `true`, perna de opção fora da §6.9 ou papel com `n_liquid_series = 0` e estrutura com opção → `SourceFailure code="no_executable_legs"`, **HTTP 409**. Papel sem série líquida **só bloqueia quando há perna de opção**: estrutura só de ação do mesmo papel continua executável. Com o gate desligado, a estrutura é avaliada com `illiquid_leg` e o bloco informa.

**`size_above_volume`** é flag por perna e no agregado; **não bloqueia** (proxy de volume da sessão, não impacto estimado). `volume_missing` acompanha quando a sessão não traz volume para o ticker.

**Prova (01/12/2026):** PETR4 tem **6 séries líquidas entre 603** (`PETRA45`, `PETRL436`, `PETRL44`, `PETRL464`, `PETRM427`, `PETRX653`); o gate aceita exatamente essas. ITUB4 tem **340 séries / 0 líquidas** → `no_executable_legs` quando há perna de opção.

**O que nunca acontece:** estrutura com perna ilíquida sem `illiquid_leg`; gate ligado por default; `size_above_volume` bloqueando; papel sem série líquida bloqueando estrutura só de ação; lista vazia sem motivo.

---

## 21. Motor de estratégia (F16)

`backend/src/b3o/derive/strategy.py` é **puro** e **não grava nada**: `strategy_version = 1` é a versão da matemática on-demand (como `structure_version`), nunca entra no `model_version`. Nesta fase não há rota HTTP, tool MCP nem CLI do motor: ele é biblioteca provada por `scripts/f16_strategy_proof.py`.

### 21.1 Entrada e trilha

- `LegSpec(ticker, kind, side, qty, quote_factor, maturity, style, option_side, strike_brl)`; `qty` em **ações**, 1 contrato = 100 é só rótulo (nada é multiplicado por 100).
- `PositionSpec(legs, underlying, session, label)`: todas as opções no **mesmo vencimento**; ticker repetido é `ValueError` (duas pernas da mesma série se anulariam).
- `PositionPath(sessions, spot_brl, legs)`: sessões estritamente crescentes, `spot_brl` do papel por sessão e uma `LegPath` por **opção** (a perna de ação é marcada pelo spot, uma fonte de preço só). `LegPoint(close_brl, iv_pct, delta, t)`; `close_brl = None` = não negociou.

### 21.2 Marcação e P&L

- `daily_pnl(spec, path, cost_entry_brl=None, cost_exit_brl=None, hedge_delta=False)` → `PnlPath` com `PnlRow` por sessão: `mark_brl = Σ sign×qty×marca`, `gross_pnl_brl` = variação da marca (+ P&L do hedge), `cost_brl` (entrada na 1ª, saída na última), `net_pnl_brl = gross − cost`, `delta`, `hedge_shares`, `hedge_pnl_brl`, `flags`.
- O dia de entrada vale **0** por construção (posição aberta no fechamento). `cost_missing` deixa `net_pnl_brl = null`; custo de saída sem entrada é `ValueError` (meia travessia não descreve a ida e volta); sem `cost_exit_brl`, a saída custa o mesmo que a entrada (premissa declarada).
- **Perna sem negócio:** última marca + `mark_stale` (nunca zero, nunca salto); spot ausente → `spot_stale`. Sessão depois do vencimento marca pelo **intrínseco** no spot da última sessão ≤ vencimento (`settled_at_expiry`; `settlement_spot_stale` se esse spot veio de marca velha).
- **Hedge de delta opcional:** `shares = −Σ sign×qty×Δ` (ação com Δ = 1), rebalanceado no fechamento; `hedge_mode = "delta_zero_cost"` e `hedge_cost_brl = 0.0` **declarados** (não há tabela de futuro na Fase C). Δ ausente numa sessão não rebalanceia e levanta `hedge_delta_missing`.
- **Vencimento:** `pnl_at_expiry(spec, path, spot_brl=None)` = `valor_terminal(s) − prêmio_líquido`, na **mesma ordem de pernas** de `derive/structure.py` — por isso a comparação com o `payoff` do `structure_eval` fecha em `0.0`, não em `1e-12`. `expiry_reached = False` → `before_expiry`.

### 21.3 Métricas e capacidade

`metrics(trades, capital_brl=None)` → `PnlMetrics`:

- **Sharpe** = média/desvio-padrão **amostral** (`n−1`) da série diária líquida concatenada × `√252`; dias com líquido desconhecido ficam fora e levantam `net_incomplete`.
- **Drawdown** = pior recuo da curva de P&L líquido acumulado (R$, começa em 0); `max_drawdown_pct` só com `capital_brl` (senão `null`, nunca zero).
- **P5** = 5º percentil (interpolação linear) do P&L líquido **por trade**; **hit rate** = fração de trades com líquido > 0 (empate não conta); **turnover** = Σ financeiro bruto de entrada; **capacidade** = menor `volume / financeiro` entre os trades.
- Amostra curta é declarada: `sample_short` com menos de 5 trades ou 20 dias; `no_trades` para lista vazia; `sharpe_unavailable`, `zero_variance`, `p5_unavailable`, `turnover_unavailable`, `capacity_unavailable` conforme o insumo.

`capacity(spec, prices_brl, volumes_brl)` → `Capacity(ratio, limiting_ticker, legs, flags)`: `ratio = volume_brl / (preço × qty)` por perna, limitado pela menor; proxy declarado, não impacto. Volume ausente → `None` + `volume_missing`.

`position_vega_brl(spec, vega_by_ticker)` = `Σ sign×qty×vega` (ação = 0; vega ausente numa opção → `None`). `cost_breakeven_vol_points(cost_brl, vega_brl, qty=1)` = `custo / |vega × qty|`, em **pontos de vol**; custo/vega ausente ou vega zero → `null` + `no_cost`/`no_vega`/`vega_zero`.

### 21.4 Baselines canônicas

`BASELINE_FAMILIES = ("covered_call", "long_straddle", "short_straddle")` (ordem alfabética, nunca por atratividade). `atm_leg`/`atm_straddle` usam a mesma chave do `_atm_row` (`|Δ|` mais perto de 0,5, desempate pelo strike perto do forward/spot); o straddle exige call e put no **mesmo strike** e minimiza `max(|Δc − ½|, |Δp + ½|)`. Sem par completo → `ValueError`. A baseline é a posição **incondicional** da família: não escolhe entrada, não ordena e não pontua. `BASELINES` mapeia família → construtor.

### 21.5 Prova e limites (01/12/2026)

Sessão PETR4 01/12, spot 41,79, forward 18/12 42,18222222222223; cinco formas (coberta, put caixa, trava de alta, trava de baixa, straddle) comparadas ponto a ponto com `structure.evaluate`: **todos os pontos publicados com diferença `0.0`** (43/43, 43/43, 44/44, 44/44, 44/44 pontos; breakevens com resíduo ≤ 4,55e-13, que é o float da raiz). Os números de 19/11 do AGENTS reproduzem (coberta 4.109,00 / 41,09 / 4.109 / 207; put caixa −72 / 40,19 / 4.019 / 72).

Posição estática: 100 PETRL44 de 30/11 (0,79) a 01/12 (0,88) → bruto **9,00**, custos **1,64536 + 3,66192**, líquido **3,69272** (mão = motor). Perna sem negócio: PETRA543 em 30/11 marca 61,00 com `mark_stale` e P&L 0. Pós-vencimento: PETRW439W4 em 30/11 marca o intrínseco 177,00 com `settled_at_expiry`. Break-even: put caixa **3,5558106272030536 pts**, straddle **6,655181363331618 pts**. Baseline ATM de 01/12: K **42,41** (`PETRL447`/`PETRX447`), capacidade do straddle vendido **9.679,546762589927×**. Painel de 3 trades: `sample_short`, `cost_missing`, `net_incomplete`, `capacity_unavailable` — amostra declarada, nenhum número inventado.

**Resolução:** 1 ¢ de inconsistência entre call e put custa ~0,21 ponto de vol no ATM de 20 dias (ADR-018); por isso `VOL_RESOLUTION_PTS = 1.0`: resultado medido por fechamento tem resolução de **1 ponto de vol**, e isso precisa ser dito junto do número.

**Uso do histórico:** 2024–2026 só para **validação descritiva**. Nenhuma regra foi escolhida olhando resultado; não há nota, ranking, score, sugestão, `signal_class` nem probabilidade. Reabrir hipótese exige ADR e amostra fora da amostra (ADR-023/024).

## 22. Leitura da decisão (F17)

Contrato: `docs/contratos/f17.md`. Decisões: ADR-093 (tudo calculado na consulta), ADR-094 (saída do choque e percentil de skew), ADR-095 (movimento implícito, revista em 03/12/2026), ADR-096 (calendário macro pela sessão). A F17 **não grava fórmula nova**: `metrics_series`, `metrics_underlying`, `metrics_term` e `metrics_stock` ficam com o mesmo sha256 antes e depois, `model_version = 9` e `STOCK_VERSION = 4` não mudam. Toda resposta existente, sem parâmetro novo, sai com os mesmos campos e valores; campo novo em `chain`/`series`/`underlying.summary` é aditivo e o `screen` só ganha bloco com `include=`. Tudo é descritivo (ADR-023/024): nenhum campo é sinal, alvo, probabilidade ou nota. Ausência é `null` + flag nomeada, nunca zero; a data da sessão vem do lake, nunca do relógio. Unidades no nome (`_brl`, `_pct`, `_pts`, `_qty`); vol em pontos percentuais, como no resto da API.

### 22.1 Filtros e ordem do `screen` (F17.1)

`GET /api/screen` e a tool MCP `screen` ganham: `has_options` (`true` = `n_expiries > 0`, `false` = `n_expiries = 0`, vazio = todas), `min_liquid_series` (inteiro ≥ 0, `n_liquid_series ≥` valor), `sort` (`ticker`, default, ou `n_liquid_series`: decrescente, desempate `n_expiries` desc, `n_series` desc, `underlying` asc), `fields` (recorte de colunas; `underlying`, `status`, `exclusion` e `flags` sempre vêm; nome desconhecido → `400 bad_request` com a lista válida) e `include` (`fronts`, `vol_clean`, `skew_pct`, `changes`). Filtro e ordem rodam **antes** da paginação (`meta.total` = total filtrado); `summary` continua do universo inteiro e ganha `summary.filter = {has_options, min_liquid_series, sort, matched}` só quando algum filtro foi usado. Não existe ordem por IV, VRP ou percentil. Medido em 02/12/2026: `has_options=true&min_liquid_series=1` → **29** papéis, soma de `n_liquid_series` **93**, igual ao `is_liquid` do `coverage` da sessão; em 01/12/2026, **23** papéis e soma **92**.

### 22.2 Fluxo por série em `chain` e `series` (F17.2)

Campos novos, referentes à sessão: `volume_brl` = `raw_cotahist.volume / 100` (linha de maior volume do ticker no dia; `FATCOT` já aplicado, nunca dividir de novo); `trades` = `raw_cotahist.trades` (flag `trades_truncated` agora vem do BDI: `trades_full ≥ 100.000` **e** `trades ≠ trades_full`; sem `trades_full` a flag não é calculável — `trades_full_unavailable` —, porque o COTAHIST perde o dígito dos cem mil em vez de saturar; F18.3, `docs/contratos/f18.md` §3.2); `trades_5d` = soma de `trades` do ticker nas 5 sessões do lake que terminam na sessão (nunca `null`; 0 é contagem real); `oi_qty` = `open_interest.total_qty` com `refdate = sessão` e o mesmo ticker (unidade do ativo-objeto, **não** contratos); `oi_refdate` (= sessão); `oi_change_1d_qty` e `oi_change_5d_qty` = `oi_qty` menos o da sessão anterior / de 5 sessões antes; `ex_div_before_expiry` = existe provento **em dinheiro** declarado (`corporate_actions`, `CASH_KINDS`) do ativo-objeto com `sessão < ex_date ≤ vencimento` e `published_on ≤ sessão` (sem olhar o futuro), com `ex_div_amount_brl` = soma bruta de `amount_brl` (JCP bruto). As flags destes campos saem em `flow_flags` (chave nova, lista; `flags` fica como era). Ausências: `volume_brl`/`trades` → `null` + `no_trade`; `oi_qty`/`oi_refdate` → `null` + `oi_unavailable` (OI de outra data **não** é usado); variação → `null` + `oi_change_unavailable`; `ex_div_before_expiry` → `null` + `corporate_actions_unavailable` quando a tabela não existe. Leitura em lote: uma consulta de raw para a janela de 5 sessões e uma de OI por sessão necessária, nunca uma por série. Medido em 01/12/2026 (PETRL436, 18/12): volume R$ 1.366.880,00, 423 negócios, 1.892 em 5 sessões, OI 827.300 ações (+75.600 em 1 sessão, +247.500 em 5).

### 22.3 Vencimentos reais mais próximos (`fronts`, F17.3)

Um vencimento é **semanal** se a maioria das séries tem ticker com `W\d+$` precedido de dígito (armadilha 6 do `AGENTS.md`); senão é **mensal**. `fronts = {weekly, monthly, skipped}`, com `weekly`/`monthly` = `{maturity, du, iv_atm_pct, atm_ticker, exp_move_1s, n_liquid_strikes, flags}` ou `null`; `du = round(t × 252)`; só `t > 0` (o vencimento do próprio dia entra em `skipped` com `iv_expired`). O front de cada tipo é o **primeiro** vencimento do tipo com `iv_atm` não nulo; cada anterior sem IV entra em `skipped` com a primeira flag do `TermRow` (ou `no_iv`). Os números são os do `underlying.term` (`TermRow`; `iv_atm_pct` é a ATM de `derive/atm.py`, ADR-114); nada é recalculado. Vive em `underlying.summary` e no `screen` com `include=fronts` (em lote: uma leitura de `metrics_series`/`metrics_term` da sessão para o universo). Referência (PETR4, 01/12/2026): semanal **2026-12-11** (35,465998), mensal **2026-12-18** (33,461781), 04/12 em `skipped` por `forward_outlier`.

### 22.4 Leitura da vol realizada com janela contaminada (`vol_clean`, F17.4)

`vol_clean = {vrp_rv20_pts, shock_date, exits_on, flags}`. `vrp_rv20_pts = iv_atm_30d − rv20` (pontos; `null` se faltar um). `shock_date` = o `rv_shock_date` da linha (dia dominante, ADR-035). `exits_on = {rv20, rv30, rv60}`: a sessão em que o choque deixa de afetar a rv de janela `W` = posição de `shock_date` no calendário do lake + `W − 1` (Yang-Zhang com `W` barras usa `W − 1` observações; ADR-094), mais 1 sessão por data ex dentro da janela; depois da última sessão usa o calendário estendido (dia útil menos feriado). `null` quando a data já saiu (flag `shock_outside_window`). Flags: `rv_window_gaps` (o papel não negociou em alguma sessão entre o choque e a sessão), `calendar_extended` (alguma saída cai depois da última sessão do lake). **O dia do choque nunca é excluído do cálculo** (ADR-034): só se anuncia quando ele sai. Medido em 02/12/2026 (BOVA11): `rv20` já saiu, `rv30` sai em 2026-12-08, `rv60` em 2027-01-25.

### 22.5 Percentil de skew (`skew_pct`, F17.5)

`rr25_pct_252`, `bfly25_pct_252` e `ts_slope_pct_252`, com `n_obs_rr25`, `n_obs_bfly25`, `n_obs_ts_slope` e `flags`, na mesma definição de `derive/vrp.iv_percentile_252`: valores **não nulos** do mesmo papel em `metrics_underlying`, `model_version` corrente, dentro das 252 sessões do lake que terminam na sessão (inclusive); percentil = `100 × #(x ≤ hoje) / n`; exige **≥ 60** valores (`rr25`/`bfly25` têm só 166–211 valores em 3 anos nos papéis líquidos — banda de 5 strikes —, por isso o piso não é 252). Menos de 60 → `null` + `warmup_short`; valor de hoje nulo → `null` sem flag nova. Em `underlying.summary` e no `screen` com `include=skew_pct`. Medido em 01/12/2026 (PETR4): 39,47 (76 obs.), 82,89 (76), 50,8 (250); recalculado por fora em PETR4, VALE3 e BBAS3 em 01/12 e 02/12 (`f17_recalc.py`).

### 22.6 Movimento implícito até o evento (`event_moves`, F17.6)

Seção `event_moves` no `context` (opt-in: `sections=event_moves`) para cada evento de `events_ahead` com kind em `{earnings, copom, fomc, ipca}`. **Sessão de efeito** `e`: `ipca` e `fomc` → a própria data; `copom` → a sessão seguinte; `earnings` → a sessão seguinte, com `timing_assumed`. **Par de vencimentos** (`iv_atm` = ATM de `derive/atm.py`, ADR-114; mesma conta do `vol.earnings_implied`, ADR-113, que repassa este bloco — `derive/event_move.py`): `T1` = último vencimento com `iv_atm` e `t > 0` que expira antes de `e`; `T2` = primeiro com `iv_atm` que expira em `e` ou depois; sem um dos dois → `null` + `no_event_bracket`. **Vol a termo**: `w = σ2²·t2 − σ1²·t1` (σ em fração, `t` em anos de 252); `fwd_vol_pct = 100·√(w/(t2 − t1))`. **Vol de base** (ADR-095, revisão de 03/12/2026): `σ_base² = (σ3²·t3 − σ2²·t2)/(t3 − t2)`, com `T3` = próximo vencimento com IV depois de `T2`, desde que nenhuma sessão de efeito de outro evento da lista (horizonte do `context`, 45 dias) caia em `(T2, T3]`; senão, ou com `σ_base² ≤ 0`, ou sem `T3`: `null` + `no_base_interval`. **Excesso** `x = w − σ_base²·(t2 − t1)`; `implied_move_pct = 100·√x` quando `x > 0`, senão `null` + `no_excess_variance`. A versão original (`x = w − σ1²(t2 − t1)`) reduzia a `(σ2² − σ1²)·t2` e dava `null` sempre que o termo estava invertido. É o movimento de 1 desvio que a estrutura a termo atribui ao evento acima da vol de um intervalo sem evento — **não** é previsão nem probabilidade. **Realizado**: `|ln(C_e/C_{e−1})|` em pontos percentuais, com o fechamento ajustado (F15), nas até 8 ocorrências **anteriores** à sessão (resultado = `actual` da CVM; macro = datas passadas do YAML): `past`, `past_median_pct`, `n_past`; `n_past < 3` → `few_occurrences`. Eventos cuja sessão de efeito cai no mesmo `(T1, T2]` repetem o mesmo `implied_move_pct` (não é repartido): `shared_bracket` + `shared_with` `[{date, kind}]`. Saída por evento: `{date, kind, status, effect_session, t1, t2, maturity_1..3, iv1_pct, iv2_pct, fwd_vol_pct, base_vol_pct, implied_move_pct, shared_with, past, past_median_pct, n_past, flags}`. Conferência à mão (02/12/2026, Copom de 09/12, efeito 10/12): VALE3 T1/T2/T3 = 04/12, 11/12, 18/12, `fwd_vol` 29,901534, `base_vol` 29,954198, `x` = −6,25e−6 → `null` (`no_excess_variance`); PETR4 `fwd_vol` 30,454370, `base_vol` 33,007816, `x` = −3,2152e−4 → `null`.

### 22.7 Calendário macro pela sessão (F17.7)

`stale` e `next_event` usam a **última sessão do lake**, não `date.today()`. O `health.f15.macro_calendar` ganha `by_kind = {copom, fomc, ipca}`, cada um com `covered_until` (última data do tipo na agenda). `stale` mantém a regra de 60 dias para `valid_until` (mudar o limiar é decisão do dono, pendência 1 da F16); `valid_until < sessão` → erro no bloco do `health` e flag `macro_calendar_expired` no `context`. `scripts/macro_refresh.py` (e a rotina `b3o.ingest.macro` que o `prepare-watch` chama 1×/dia) lê as fontes oficiais do YAML (IBGE e Fed; Copom não é parseável) e **só acrescenta data lida na fonte**, preservando a linha existente; fonte que não responde ou não é parseável é registrada (`data/out/f18-macro-fontes-AAAA-MM-DD.json` no modo manual) e vai para `f15_failures` sem derrubar o ciclo; gravação atômica do YAML do lake com backup e cabeçalho preservado.

### 22.8 O que mudou desde ontem (`changes`, F17.8)

`screen?include=changes` acrescenta a cada linha `changes = {previous_session, iv_atm_30d_pts, rr25_pts, n_liquid_series_delta, oi_total_change_qty, flags}`, contra a **sessão anterior do lake**. Diferença com um lado nulo → `null`; `oi_total_change_qty` = soma de `total_qty` das opções do papel por **ISIN** (nunca por prefixo de ticker), sessão menos anterior, `null` + `oi_unavailable` se faltar um dos dias. O ticker do OI é ligado ao ISIN pelo raw do ano da sessão e do anterior, só de séries vivas (`maturity ≥ sessão`), com o mesmo mapa nos dois dias (o OI lista séries que não negociaram no dia); o OI da sessão sem mapa soma em `summary.oi_unmapped`. Medido em 01/12/2026: PETR4 **+41.344.000** (era +27.566.400 com o mapa do raw do dia), VALE3 **+3.523.100**, BBAS3 **+1.952.100**. Correção junto: `context.changes.rv20_pts` lia `rv30`; passa a ler `rv20`. Medido em 02/12/2026 (PETR4): `rv20_pts` **−2,270151** (era −0,598875 com a rv30).

### 22.9 `brief` (F17.9)

Tool MCP `brief(date=None, horizon_sessions=10)` e `GET /api/brief` (inteiro de 1 a 30; fora disso `400 bad_request`). Seções em **ordem fixa**: `health` (sessão, `age_sessions`, `model_version`, `coverage`, `last_error`, `macro_calendar` por tipo, `oi_available`); `positions` (`totals` e lista compacta das posições abertas; falha do journal vira `null` + `journal_unavailable`); `liquid` (papéis com `n_liquid_series ≥ 1`, na ordem do §22.1 `sort=n_liquid_series`, com `spot_brl`, `iv_atm_30d`, `iv_pct_252`, `rv20`, `vol_clean`, `rr25`, `rr25_pct_252`, `fronts` sem `skipped`, `changes`, `next_earnings`, `flags` e `event_moves` compactos dos eventos dentro do horizonte, sem `past`, `t1`/`t2`, `status`, `maturity_1` nem `iv1/iv2`); `agenda` (vencimentos, macro, resultados e data ex declarada do universo nos próximos `horizon_sessions` pregões, um item por `(date, kind, label)` com `tickers`; `null` = todos); `notes` (avisos de **texto fixo por flag**, nunca opinião). Os números são os das rotas individuais. Limites: < 60 KB e < 10 s no app. Medido em 02/12/2026: cerca de 3,3 s e 52.222 B com o horizonte default (60.100 B com 30 pregões).

### 22.10 Prova

`backend/scripts/f17_recalc.py` (sem `import b3o`, DuckDB direto no Parquet) reproduz percentis de skew, `volume_brl`/`oi_qty`, `fronts`, `exits_on` e o `event_moves` do Copom; `backend/scripts/brief_smoke.py` confere o `brief` campo a campo contra as rotas individuais; `mcp_smoke.py` exige as 10 tools. A conferência dos critérios de aceitação fica em `data/out/f17-aceitacao-2026-12-03.md` (não versionado).

## 23. Funil, filtros salvos e histórico (F19)

Decisão do dono em 03/12/2026 (ADR-106…111) e contrato em `docs/contratos/f19.md`. A F19 é
**descritiva**: a ficha mostra o que o preço e o modelo dizem de cada série da sessão, e quem
filtra e ordena é o dono. Nada aqui escolhe série, dá nota ou chama algo de caro/barato/sinal.
`model_version` **continua 10** (o F19.10 foi cortado; ver §23.4).

### 23.1 Ficha de entrada (`/api/entry-sheets`, tool `entry_sheet`)

Uma linha por série da sessão, em R$ por ação, IV/RV em % a.a. e `t` em du/252. Campos:
`entry_price_brl` (`ask` comprado / `bid` vendido; sem book → `close` + `entry_from_close`),
`breakeven_brl` (**call `K+P`, put `K−P`**, nos dois sentidos), `breakeven_move_pct`,
`breakeven_move_sigma` (÷ `exp_move_1s` do **mesmo** vencimento), `theta_pct_premium` (θ por dia
útil ÷ preço), `elasticity` (Δ·S ÷ preço), `roundtrip_cost_pct` (ida e volta de
`derive/cost.py`), `p_itm_rn` (F18.14), `du`, `events_before_expiry` (`resultado`, `copom`,
`fomc`, `ipca`, `ex_div`), `oi_qty`/`oi_change_5d_qty`, `trades_5d`/`trades_full` e
`liquidity_tier`.

Filtros por parâmetro (`tickers`, `side`, `direction`, `du_min/max`, `delta_min/max` — o par
completo ou nenhum —, `max_breakeven_sigma`, `max_theta_pct` — teto do valor **com sinal** —,
`tier` máximo) e ordem `sort`/`order` valem **antes** da paginação. `sort` neutro (`ticker`,
`maturity`) não emite nota; `sort` por métrica emite `meta.sort_note` fixa (“ordem de
apresentação; não é recomendação nem classe de sinal”). A resposta cabe em **60 KB**: a página
física sai com 45–57 linhas mesmo pedindo 60, e `meta.next_offset` é o caminho honesto.

### 23.2 Filtros salvos (F19.4–F19.6, ADR-107)

`GET/POST /api/filters` e tools `filters`/`filter_save`. A definição é uma lista de
`{field, op, value}` ligada por **E** (`op ∈ {<, <=, >, >=, =, between, in}`); a lista branca
tem **46 campos** em 5 grupos (`screen`, `stock`, `vol_clean`, `skew_pct`, `entry_sheet`) e
campo fora dela devolve **400** com a lista completa no `hint`. `null` nunca casa. O **nível**
é derivado: `underlying` se todos os campos são de papel, `series` se algum é da ficha (misto
exige o papel e a série).

O journal é **append-only** (`saved_filter`/`filter_hit`, migration `0004`, triggers da 0001):
salvar o mesmo nome grava **versão nova**; não há `UPDATE`, `DELETE` nem arquivamento
(`archived_at` fica sempre `null`; “ativo” é a última versão do nome, derivado na leitura). A
unicidade do acerto é por **`subject`** (`papel` ou `TICKER|AAAA-MM-DD`), nunca por colunas
nulas.

Duas leituras que não se confundem: **acertos do filtro** (`GET /api/filters/{id}/matches`) são
as linhas da sessão que satisfazem a definição, calculadas na hora (universo do `screen` da
sessão, só `status="ok"`, com `filter_values`); **acerto de filtro** (`filter_hit`) é o
registro que o `prepare-watch` grava por `(filtro, versão, sessão, papel ou série)`, com
`UNIQUE` + `ON CONFLICT DO NOTHING`. O `brief` publica os acertos gravados em `filters.rows`
(`matched`, `new_since_previous`) e o `health` publica
`filters.evaluated_session`/`saved`/`hits_last_session`/`flags`.

### 23.3 Histórico condicional (F19.7–F19.9, ADR-108)

`b3o filter-history --filter <id> --prereg <arquivo>` avalia o filtro sessão a sessão, sem
olhar o futuro, com o motor de `derive/strategy.py` (o mesmo da F16), e grava
`data/out/filter-history-<id>-<sha do pré-registro>.json`. Cada estrutura (call ATM ~30 du, put
ATM ~30 du, ação) sai com `n`, mediana, p25, p75, mínimo, máximo e `void` por motivo, em R$ por
100 ações e em % do bruto, ao lado da **base incondicional** (mesmas estruturas em todas as
sessões dos mesmos papéis) e da base restrita aos mesmos papéis. Amostras fixas: **2024–2025**
(desenvolvimento) e **2026** (fora da amostra).

A tool `filter_history` e `GET /api/filters/{id}/history` só **leem o arquivo gravado** — não
rodam o comando, não leem o lake e não recalculam nada; `as_of_session`/`model_version` vêm do
arquivo. Não existe taxa de acerto, classe ou melhor filtro; a nota “distribuição passada, não
é previsão” é fixa.

### 23.4 Faixa de liquidez (F19.11, ADR-110)

`liquidity_tier` é calculado **na leitura** (sem `model_version`) e não muda `is_liquid`:
**A** = `is_liquid` (book dos dois lados, spread ≤ 10%, ≥ 5 negócios em 5 sessões); **B** = ≥ 1
negócio em 5 sessões, book dos dois lados e spread ≤ 20% (inclusive); **C** = o resto. A flag
`tier_unavailable` aparece quando não há dado de book/negócios; `tier_wide_spread` (20%) é
distinto de `wide_spread` (10%, §6.9). Viaja em `chain`, `series`, `liquid` e `entry_sheet`.

### 23.5 IV relativa (F19.12–F19.13, ADR-111)

`iv_rel_bova_pts` = `iv_atm_30d` do papel − a do **BOVA11** na mesma sessão (pontos de vol);
`iv_rel_bova_pct_252` = percentil inclusivo do próprio diferencial na janela de 252 sessões
(piso 60); `n_obs_iv_rel_bova` = sessões com diferencial válido. O benchmark é o BOVA11 — **não**
`IBOV11` (índice em pontos) nem `iv_atm_30cd` (30 dias corridos).

`iv_rel_sector_pts` = `iv_atm_30d` do papel − a **mediana do setor** com ≥ 3 papéis mapeados e
com IV; vem com `sector_snapshot_on` (data da coleta) e `null` + `sector_unmapped`/
`sector_too_small` quando não se aplica. **Regra: a IV relativa ao setor usa o mapa CORRENTE**
— o mapa papel→setor é um retrato semanal do lake (`sector_map/`), **não versionado por
sessão**; reprocessar uma sessão antiga usa o mapa de hoje, e é por isso que a data do snapshot
acompanha o número. Setor nunca é derivado de nome ou ticker (BOVA11/IBOV11/SMAL11 ficam sem
setor).

### 23.6 Interface e prova (F19.14–F19.16)

A PWA ganhou a tela **Funil** (`/funil`: filtros por parâmetro, ordem com a nota literal, ficha
da série com os campos da §23.1 e os verbetes do glossário), a tela **Filtros** (`/filtros`:
versões, criação append-only, acertos da sessão e histórico gravado) e o bloco de filtros na
**Hoje** (a tela Manhã/F18.9 não existe; ADR-112). A rota `GET /api/filters/{id}/history` existe
no HTTP desde a F19.14 (mesma função da tool) e `/api/filters*` é `NetworkOnly` no service
worker, para um GET cacheado não esconder um filtro recém-gravado.

`mcp_smoke.py` cobre as 14 tools (incluindo `entry_sheet`, `filters`, `filter_save` e
`filter_history`) e o `brief` segue < 60 KB; `npm run coverage` confere os campos tocáveis
contra o detalhe de cada verbete (`/api/glossary/{slug}`), não contra as 60 primeiras entradas
do índice.
