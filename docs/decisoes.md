# Decisões

Log das decisões tomadas **sem o dono no circuito**. Existe por um motivo só: autonomia não pode virar memória invisível. Toda escolha que a spec não cobre entra aqui, com o padrão adotado, o motivo e **quando** ela precisa ser revista.

Regra: **decisão registrada não bloqueia a execução.** O padrão vale a partir do momento em que é escrito; a revisão é periódica, não um portão. Só o que está marcado como **🔒 irreversível** espera o dono.

---

## Como registrar

```md
## ADR-0NN — título curto no imperativo
- **Data:** AAAA-MM-DD · **Status:** provisória | ratificada | revista
- **Custo de reverter:** barato | médio | caro
- **Contexto:** o que forçou a decisão (1–3 linhas).
- **Decisão:** o padrão adotado, concreto (nome de arquivo, valor, biblioteca).
- **Por quê:** o critério usado — sempre "menor escopo v1" e "mais reversível" empatam primeiro.
- **Consequência:** o que passa a ser verdade, inclusive o que fica pior.
- **Revisar em:** F1b | F3 | F5 | depois de 30 dias de uso | nunca
```

Critérios de desempate, nesta ordem:

1. A spec vence. Se a spec não diz, o `PLAN.md` vence. Se nenhum dos dois diz, menor escopo.
2. Mais reversível vence o mais elegante.
3. Dado real vence suposição — mas **medir** custa tempo: se a medição levar mais de 30 min, adote o default e registre a dúvida.
4. Nada entra que exija dinheiro, conta, credencial ou decisão jurídica. Isso **para** e vira pergunta.

---

## ADR-001 — Motor de containers: Podman rodando compose padrão

- **Data:** 2026-11-22 · **Status:** ratificada pelo dono · **Custo de reverter:** baixo
- **Contexto:** o projeto passou a exigir stack 100% em container. O host Windows **não tem `docker` no PATH**; tem Podman 6.1.4 com `podman compose` funcional (provider externo `docker-compose.exe` v5.8) e bind mount `C:\` ↔ container verificado nos dois sentidos.
- **Decisão:** o artefato versionado é `compose.yaml` **padrão** (nada exclusivo de Podman). O runner documentado aqui é `podman compose`; em qualquer outra máquina, `docker compose` roda o mesmo arquivo sem edição.
- **Por quê:** instalar Docker Desktop exigiria licença/admin e duplicaria motor já funcionando. O compose padrão mantém o projeto portátil.
- **Consequência:** os documentos falam `podman compose`. Nunca usar `podman-compose` (o pacote Python) nem recurso que o compose padrão não tenha. `podman compose` é mais lento no primeiro pull.
- **Revisar em:** se o host ganhar Docker; ou se algum recurso do compose não funcionar no provider.

## ADR-002 — Imagens e estágios

- **Data:** 2026-11-22 · **Status:** provisória · **Custo de reverter:** baixo
- **Contexto:** precisa de uma imagem para rodar a app e uma para rodar teste/lint, sem levar `pytest` para produção; e um estágio Node para o `web/dist`.
- **Decisão:** `python:3.15-slim` como base; `uv` copiado de `ghcr.io/astral-sh/uv`; estágios `deps` → `runtime` (sem dev deps) e `dev` (com dev deps); estágio `web` com `node:26-slim` gerando `dist`, que o estágio final copia para `/app/web/dist`. `uv sync --frozen`.
- **Por quê:** imagem final pequena, um único `uv.lock` manda nas duas, e o build do frontend não exige Node no host.
- **Consequência:** `uv.lock` é versionado (removido do `.gitignore`). `podman compose run --rm app pytest` **falha de propósito** — teste é no serviço `test`.
- **Revisar em:** F5.0 (quando o `web/` existir).

## ADR-003 — Volumes: um bind (dado) e volumes nomeados (ambiente)

- **Data:** 2026-11-22 · **Status:** provisória · **Custo de reverter:** baixo
- **Contexto:** no bind mount do Windows os arquivos aparecem como `nobody:nobody`, modo `666`, e a vigilância de arquivo é lenta.
- **Decisão:** `./data:/data` é o único bind de dado. `.venv`, `node_modules` e caches de ferramenta ficam em volumes nomeados. Código (`src/`, `tests/`, `config.yaml`, `web/`) pode ser bind no perfil `dev`.
- **Por quê:** dado precisa sobreviver a `compose down` e ser visível no host; ambiente não precisa (e sofre no bind).
- **Consequência:** `data/` continua no host e no `.gitignore`; `data/.gitkeep` mantém a pasta. Trocar `pyproject.toml` exige `podman compose build`, não só restart.
- **Revisar em:** F5.

## ADR-004 — Dependências do backend

- **Data:** 2026-11-22 · **Status:** provisória · **Custo de reverter:** médio
- **Decisão:** `httpx` (download condicional, timeout, retry), `typer` (CLI), `pydantic` v2 (contratos), `numpy` + `pyarrow` + `duckdb` (cálculo e lake), `pyyaml` (config), `mcp` SDK para o Streamable HTTP (F3). Dev: `pytest`, `ruff`. **Sem** `pandas`, **sem** `scipy` (Brent é implementável em ~20 linhas e o teste cobre), **sem** `requests`.
- **Por quê:** `pandas` duplica o que DuckDB + numpy já fazem e esconde o custo de memória; `scipy` é ~30 MB para uma função.
- **Consequência:** qualquer biblioteca nova precisa de justificativa curta aqui antes de entrar.
- **Revisar em:** F1 (se o Brent/numpy apertar) e F3 (SDK `mcp`).

## ADR-005 — Nomenclatura de camadas e módulos

- **Data:** 2026-11-22 · **Status:** provisória · **Custo de reverter:** médio
- **Decisão:** `src/b3o/{ingest,derive,store,query,api,cli}/`; fórmulas puras em `derive/` (recebem número, devolvem número); I/O em `ingest/` e `store/`; **toda** leitura de dado passa por `query/service.py::QueryService`.
- **Por quê:** a regra "uma camada de consulta" só sobrevive se houver um lugar óbvio onde ela mora.
- **Consequência:** um teste de arquitetura (`test_sem_sql_fora_do_service`) varre `src/` procurando `duckdb.connect`/`execute(` fora de `store/` e `query/service.py` e falha se achar. Isso entra no F0.1b, antes de existir SQL — barato agora, caro depois.
- **Revisar em:** F3.

## ADR-008 — Dependências sempre na última versão estável

- **Data:** 2026-11-22 · **Status:** ratificada pelo dono (diretiva na sessão) · **Custo de reverter:** baixo
- **Contexto:** o dono definiu como pré-requisito permanente do projeto: bibliotecas e imagens de base sempre atualizadas ("sempre ter as bibliotecas atualizadas").
- **Decisão:** a cada sessão que mexa em dependências (ou ao abrir fase nova), auditar `pyproject.toml` + `uv.lock` + imagens do `Dockerfile` contra as últimas versões estáveis; subir floors e regerar `uv.lock` (workaround do container — AGENTS.md); rebuild + `pytest`/`ruff` verdes antes de commit. Se uma versão nova quebrar, voltar a floor da culpada e registrar aqui.
- **Por quê:** diretiva do dono; manutenção contínua evita dívida de upgrade gigante no fim.
- **Consequência:** `uv.lock` muda com frequência (diff grande e semântico — sempre commit separado `chore(deps): …`); Python sobe para 3.15 (duckdb tem wheel abi3 cp312+, numpy/pyarrow/pydantic-core têm cp315) e Node sobe para 26 (LTS ativa, a mais nova); pacotes que não sobem sem quebrar ficam registrados aqui com o motivo.
- **Revisar em:** a cada sessão que tocar dependências.

## ADR-009 — Caminho do lake: `data/<tabela>/year=YYYY` (sem prefixo `lake/`)

- **Data:** 2026-11-22 · **Status:** provisória · **Custo de reverter:** médio (mover partições)
- **Contexto:** P-A dizia `data/lake/<tabela>/year=YYYY`; o contrato da Onda B especificou (e B1/B3/B4/B5 implementaram) `data/<tabela>/year=YYYY` direto — `raw_cotahist`, `rates_di`, `earnings`, `open_interest` etc. como filhos imediatos de `data_dir`.
- **Decisão:** adotar o caminho plano (o contrato da onda venceu o detalhe de pasta do P-A). Registra-se aqui para o P-A não voltar a criar dúvida.
- **Por quê:** um nível de nesting a menos, `B3_DATA_DIR` já é o "lake" (o único conteúdo de `/data` são as tabelas + `ingest_state.json` + `raw/`), e todas as ondas B já gravaram nesse layout com testes.
- **Consequência:** `ingest_state.json` continua em `data/ingest_state.json` (esquema do `.gitkeep`); `data/raw/` continua como cache de downloads. Mover para `data/lake/` exigiria regenerar partições — só se o dono pedir.
- **Revisar em:** se o dono quiser o prefixo de volta (questão estética, não funcional).

## ADR-010 — Divergências do pacote earnings (B4), registradas na revisão da Onda B

- **Data:** 2026-11-22 · **Status:** provisórias · **Custo de reverter:** baixo
- **Contexto:** a revisão da Onda B aprovou o B4 com quatro desvios do contrato/espec que são justificados mas não estavam registrados (autonomia não pode virar memória invisível).
- **Decisões:**
  1. `build_earnings(itr_zip, dfp_zip, fca_zip, tickers, last_session)` aceita `Path | Sequence[Path]` por dataset (o contrato §5 desenhou `itr_dir`; a forma de lista serve o backfill e o DFP corrente+anterior). **A assinatura do código vence**; este ADR a torna oficial.
  2. `data/earnings/part-0.parquet` **sem** `year=YYYY` (tabela pequena, ~3,7 k linhas) — exceção documentada ao ADR-009.
  3. **Folga de 1 sessão no backtest:** `earnings.py:492` publica `actual` quando `DT_RECEB <= last_session` — mas o resultado sai **após o fechamento** (spec §6.14: o pregão afetado é o SEGUINTE). Não é look-ahead de execução (a data já era pública), mas o recorte "janela contém resultado" do F1b deve tratar `DT_RECEB` como evento do **pregão seguinte**; registrar no contrato do F1b.
  4. `datetime.now(_tz)` em `earnings.py:846` é carimbo de download (`downloaded_at` da meta), mesma exceção documentada do `fetch.py` — o teste de arquitetura ganha whitelist explícita (arquivo: `fetch.py`, `earnings.py`) para a garantia ser real.
- **Consequência:** dívida de consistência registrada (não bug): `earnings.py` reimplementa ~250 linhas de download condicional do `fetch.py` e mantém `_replace` privado em paralelo ao `b3o.fsutil` — consolidar quando o arquivo for tocado de novo.
- **Revisar em:** C1 (usa `paths()` e `last_session`), F1b (folga de sessão).

## ADR-011 — Runtime: AGENTS (22/11) supera a spec §4.1 em Python e Node

- **Data:** 2026-11-22 · **Status:** provisória · **Custo de reverter:** médio (rebaixar imagem)
- **Contexto:** a spec §4.1 fixa `python:3.12-slim` / `node:22-slim`; o dono editou o `AGENTS.md` em 22/11 exigindo **Python 3.15** e **`node:26-slim`**. As duas fontes conflitam na versão de runtime.
- **Decisão:** vale o `AGENTS.md` (vontade mais recente do dono). `requires-python = ">=3.15"`, `python:3.15-slim` (3.15.2), `node:26-slim`, `ruff target-version = "py315"`; `uv.lock` regerado no container (workaround do bind). A spec §4.1 fica **desatualizada de propósito** e será corrigida na próxima revisão dela.
- **Por quê:** runtime não é "atualização de biblioteca" (ADR-008) nem escolha do agente; é diretiva escrita do dono. Um conflito silencioso entre duas fontes de verdade é pior que a divergência declarada.
- **Consequência:** build do zero medido em **62,8 s** (critério F0: < 5 min), 276 testes e `ruff` verdes em 3.15.2; `duckdb` vem em wheel `abi3 cp312+`, numpy/pyarrow/pydantic-core têm wheel cp315 — nenhum pacote caiu para build de fonte.
- **Revisar em:** próxima revisão da spec (§4.1 e §10.1).

## ADR-012 — Diagnóstico do `prepare` mora em sidecar (`prepare_state.json`), não no `ingest_state`

- **Data:** 2026-11-22 · **Status:** provisória · **Custo de reverter:** baixo
- **Contexto:** o C1 precisava gravar `counts_by_market` (D3), o último erro, as falhas de fonte, o pico de RSS, o retrato de rates/OI/earnings/liquidez e a duração do `prepare`. O `ingest_state.json` da Onda B é schema **fechado** (`store/state.py` recusa chave desconhecida, `unknown = set(raw) - _STATE_KEYS` → erro explícito) e é justamente o arquivo cuja integridade a Onda B testa.
- **Decisão:** o `prepare` grava dois arquivos em `data/`: `ingest_state.json` (contrato da Onda B, intocado) e `prepare_state.json` (sidecar versionado, `PREPARE_STATE_VERSION = 1`, escrita atômica via `b3o.fsutil.replace_file`). O `health` lê o sidecar para os campos de diagnóstico; ausente/ilegível degrada para `null`, nunca zero.
- **Por quê:** abrir o schema do state para diagnóstico misturaria "verdade do dado" com "telemetria do job" e obrigaria a reescrever os testes da Onda B. Menor escopo e reversível.
- **Consequência:** existem dois JSONs de estado (o `health` é a visão única); quem apagar o sidecar perde telemetria, não dado. Consolidar num schema único quando o `ingest_state` for revisto (F2/F3).
- **Revisar em:** F2 (quando o `screen` passar a ler o universo do state).

## ADR-013 — Furos do contrato da Onda E fechados na abertura (tipo de entrada, ATM sem curva, duas estatísticas de IV)

- **Data:** 2026-11-22 · **Status:** provisória · **Custo de reverter:** baixo
- **Contexto:** o contrato `docs/contratos/onda-e.md` citava `OptionQuote` e `CurveInput` sem defini-los, dava a `atm_by_expiry` uma curva que a aritmética de smile não usa, e definia só uma de duas métricas que a spec §5.3 pede (`iv_rank_252` **e** `iv_pct_252`). Deixar assim faria dois implementadores inventarem tipos diferentes.
- **Decisão:** (1) um tipo único `SmilePoint` em `atm.py` (ticker, maturity, strike ¢, t, iv_pct, delta, flags), importado por `checks.py`; (2) `atm_by_expiry(chain, forward)` **sem** curva — `t` já vem no ponto; (3) `iv_rank_252` = posição min–max, `iv_percentile_252` = percentil inclusivo, `vrp_z` = desvio amostral (n−1), todas fatiando 252 internamente; (4) banda de skew em `|Δ|`, interpolação linear em Δ; (5) tolerâncias de `checks` relativas à variância ATM (`5%`), não absolutas; (6) `expected_move_1s` devolve fração.
- **Por quê:** nome de campo/tipo divergente é o bug mais caro do projeto; e a regra "fórmula pura recebe número" obriga a tirar calendário/curva de `derive/`.
- **Consequência:** o `PLAN` não nomeia `ts_slope_30_90`; fica definido na Onda F como `iv_atm(90d) − iv_atm(30d)` em vol points (contango positivo), `null` + flag quando não há vencimento para 90d.
- **Revisar em:** F2 (quando o `screen` exibir as métricas e o glossário ganhar os verbetes `iv_rank`/`iv_percentile`).

## ADR-014 — Pipeline de métricas: tabelas, taxa por sessão (Selic plana) e classe de sinal no F1

- **Data:** 2026-11-22 · **Status:** provisória · **Custo de reverter:** médio (recalcular o histórico) · **Revisar em:** portão do F1b
- **Contexto:** ao abrir a Onda F quatro furos apareceram: (1) `legs` não carrega preço nem `underlying`, e `ticker → papel` só existia em memória; (2) `rates_di` tem **uma** data (o proxy da B3 publica 20 sessões) e o backtest precisa de 2024–2026; (3) o portão depende das **classes de sinal** que o PLAN põe no F2; (4) `mid`/preço por ação precisa decidir onde o `FATCOT` entra.
- **Decisão:**
  1. `metrics_*` re-juntam `legs` × `raw_cotahist` por `(ticker, refdate)` e resolvem o papel pelo ISIN contra o spot do mesmo dia; `strike`/`distribution_id` do leg persistido vencem (fronteira de leg).
  2. Curva por sessão: PRE da B3 quando existe; senão o fallback **Selic plana** que o `ingest/rates.py` do B3 já implementa (`selic_flat`, SGS 11 anualizada, nós `du = 1…756`), preenchido **em lote** por `ingest/selic.py` com **uma** chamada ao SGS para o intervalo. Sem curva → `iv=None` + `no_rates` (nunca `DF=1`). `prepare --year` de ano fechado não pode clobber `last_session`/`counts_by_date` do lake inteiro.
  3. `derive/signal.py` (classes da §6.9) entra no **F1**, não no F2: sem classe não há portão.
  4. Preço por ação = preço ÷ `quote_factor` (FATCOT) no pipeline; a tabela guarda ¢/ação e IV em %; o R$ de contrato fica para o F4.
  5. `iv_pct_252` da série é calculado na gravação com `leg_id → deque(252)` cronológico (window SQL violaria a regra de consulta única).
  6. A data ex usada no Yang-Zhang é a do `strike_events` de provento (é a primeira sessão com mudança contígua de strike — proxy honesto, documentado na flag).
- **Por quê:** o backtest não roda sem taxa em toda sessão nem sem classe; e preço em unidade errada é o erro mais caro do projeto.
- **Consequência:** `prepare` passa a fazer uma chamada ao BCB (só dias úteis, série pública sem token); `rate_source` vira atributo **por sessão** em `metrics_underlying`; recalcular `model_version` implica refazer o histórico inteiro (`--backfill`).
- **Revisar em:** F2 (quando o `screen` consumir as tabelas) e no portão (a Selic plana pode explicar parte do erro de forward/IV).

## ADR-015 — Calendário futuro: dia útil menos feriado (validado contra 221/221 sessões de 2026)

- **Data:** 2026-11-22 · **Status:** provisória · **Custo de reverter:** baixo · **Revisar em:** primeiro `prepare` com sessão de 20/11/2026
- **Contexto:** `TradingCalendar` é derivado das sessões do lake (P-C) e por isso **só conhece o passado**. O arquivo termina em 19/11/2026 e há vencimentos até **17/11/2028**; sem extensão, todo vencimento futuro devolveria `business_days = 0` → `T = 0` → `iv_expired` em 100% da grade. Aproximar por dias corridos erraria ~4% em T de 30d (≈0,7 vol point), grande o bastante para contaminar o VRP do portão.
- **Decisão:** `derive/calendar.py` (puro) calcula as sessões de um intervalo: usa as datas conhecidas quando existem e, fora delas, **dia útil menos feriado**. Feriados: fixos (01/01, 21/04, 01/05, 07/09, 12/10, 02/11, 15/11, 20/11, 25/12) + móveis derivados da Páscoa (Carnaval −48/−47, Sexta Santa −2, Corpus Christi +60) + dias sem negócio (24/12, 31/12). `easter_sunday` pelo algoritmo de Meeus (puro, testável).
- **Por quê:** a regra foi **medida**, não suposta: entre 02/01 e 19/11/2026 ela reproduz as 221 sessões do arquivo com zero divergência (nem sobra nem falta). É o único caminho que não exige manter tabela de feriados por ano nem aproximar tempo por dias corridos.
- **Consequência:** feriado municipal/atípico futuro (ou 20/11/2026, ainda não verificável) desloca `T` em 1 dia — o pipeline marca `t_estimated` nas maturities depois da última sessão do lake, para o número não se passar por exato. Teste de referência: fixture com as 221 datas de 2026.
- **Revisar em:** próximo `prepare` (confirmar 20/11) e na virada de ano (feriados móveis de 2027).

## ADR-016 — Repositório no GitHub e push por pacote (diretiva do dono, 22/11/2026)

- **Data:** 2026-11-22 · **Status:** ratificada pelo dono na sessão · **Custo de reverter:** baixo
- **Contexto:** o termo da sessão dizia "sem push (não há remote)". O dono criou `github.com/wakim/b3-opcoes` e pediu o envio do que existe e a manutenção do plano atualizado.
- **Decisão:** `origin = git@github.com:wakim/b3-opcoes.git`, branch `master`, autenticação por SSH (`id_ed25519` do perfil, já autorizada — `ssh -T git@github.com` devolve `Hi wakim!`). Push depois de cada pacote verde; `data/` e `out/` continuam ignorados (dado e relatório não versionam).
- **Por quê:** pedido explícito do dono; o motivo original do "sem push" (ausência de remote) deixou de existir.
- **Consequência:** o `PLAN.md`, este log e o `AGENTS.md` passam a ser a memória pública do projeto; segredo continua só em `.env` (fora do git) e não há credencial em arquivo versionado.
- **Revisar em:** se o dono quiser outro fluxo (branch por sessão, PR).

## ADR-017 — Preço para IV/forward é o fechamento do negócio (não o mid do book)

- **Data:** 2026-11-22 · **Status:** provisória · **Custo de reverter:** médio (recalcular o histórico)
- **Contexto:** o contrato da Onda D e o da C falavam em "mid" para IV e forward (`ParaityQuote.call_mid`). Medição em 3 datas × 5 ações: o book de fechamento da B3 é largo e velho — PETRX44 (K=4316, 18/12) tinha `70/167` e fechamento 157 ¢; o mid (118,5) dá IV 24,8% e o fechamento dá 32,8%, e o call do mesmo strike fecha em 158 ¢ (IV 32,84%).
- **Decisão:** a série/forward/ATM usam o **`close`** (último negócio do dia) como preço de inversão. `best_bid`/`best_ask` continuam guardados e alimentam **só** a classificação de liquidez (§6.9) e as flags (`one_sided`, `wide_spread`). O `mid` fica para `structure_eval` (F4), onde o que importa é o preço executável.
- **Por quê:** paridade E/E com fechamento dá mediana 1,2 vol point contra 4,8 com mid; o fechamento é uma transação real, o book de fim de dia é uma foto de intenções.
- **Consequência:** `metrics_series.mid` passa a carregar o `close` (documentado no schema); quem quiser o mid lê `trades`/book da tabela bruta. Recalcular se o dono preferir mid.
- **Revisar em:** F4 (estruturas) e no primeiro dia com book realmente líquido.

## ADR-018 — Paridade E/E: critério do PLAN não é atingível (ratificado 23/11/2026)

- **Data:** 2026-11-22 · **Status:** **ratificada pelo dono em 23/11/2026** · **Custo de reverter:** baixo (é critério, não código)
- **Contexto:** o PLAN pede `|IV_call − IV_put|` com mediana ≤ 0,5 e P90 ≤ 1,5 vol point nos pares E/E ATM ±10%. Medido com a melhor convenção de preço (fechamento, ADR-017): **mediana 1,22 / P90 5,14** (19/11, n=140), **1,09 / 6,33** (13/11, n=173) e **1,84 / 16,96** (15/10, n=202). A causa é física: vega no ATM de 20 dias ≈ 4,8 ¢ por ponto de vol, então **1 centavo** de diferença entre call e put já é 0,21 vol point; o tick da B3 é 1 ¢ e os fechamentos das duas pernas vêm de negócios em horários diferentes.
- **Medição independente de 23/11 (revisão do F1, v2 recalculado, `parity_layers.py`):** todos os pares E/E ATM ±10% com `trades>0` nas duas: **1,137/4,459 (n=137)**, **0,966/5,713 (n=166)**, **1,789/12,117 (n=181)** — confirma o ADR-018. **A proposta original de duas camadas NÃO fecha**: com book nos dois lados `spread ≤ 5%` há **zero pares** nas três datas (o book de fechamento da B3 é largo); com `spread ≤ 5%` e negócio nas duas há só **11/5/21 pares** e mediana **1,24/0,80/1,29** — ainda acima de 0,5. Ou seja, a camada (a) não é mensurável com estabilidade e a camada (b) falharia o próprio P90≤8 em 15/10.
- **Decisão ratificada:** **paridade E/E deixa de ser critério binário de aceitação** e passa a ser **evidência descritiva obrigatória** no relatório de validação: para cada data, publicar `n`, mediana, P90 e o recorte exato (e a fração com book/spread estreito). O que ela precisa provar — que `forward`, taxa e preço estão certos — já é provado de forma mais forte pela **conferência à mão** (IV de 125 séries PETR4 por bissecção própria, max `1,97e−14` em fração; forward por paridade idêntico ao gravado). Não se inventou novo limiar para "passar": removeu-se um gate que o dado não pode sustentar, com os números expostos.
- **Consequência:** critério 1 do PLAN marcado `[x]` como "ratificado — evidência descritiva", com a medição ao lado (não com "passa no limiar original").
- **Revisar em:** F2, se o `screen` passar a exibir paridade; ou se a B3 mudar o book de fechamento.

## ADR-019 — O projeto não tem suíte de testes (diretiva do dono, 22/11/2026)

- **Data:** 2026-11-22 · **Status:** ratificada pelo dono na sessão · **Custo de reverter:** baixo (o histórico do git tem tudo)
- **Contexto:** o projeto nasceu com "toda fórmula e o parser têm teste" e chegou a 523 testes em `tests/`. O dono decidiu, com o produto ainda em formação, que **testes não fazem sentido neste estágio**.
- **Decisão:** `tests/` foi **removido** do repositório; `pytest` saiu de `pyproject.toml`/`uv.lock` e do caminho oficial; o serviço `test` do compose vira **container de ferramentas** (roda `b3o`, `python`, `ruff`); `.gitattributes` perde as regras de fixture. O que substitui o teste:
  1. **rodar no dado real** (`prepare`, `health`, `metrics`, `backtest`) e conferir 1 número à mão por caminho independente;
  2. **auditoria independente** de dado (recálculo por fora do código, como a do F0);
  3. **falha explícita** (`null` + flag) em vez de zero silencioso;
  4. **`model_version`** + recálculo inteiro quando a fórmula muda.
- **Por quê:** diretiva do dono; o custo de manter uma suíte grande num produto cujas fórmulas ainda estão mudando não se pagava.
- **Consequência:** os critérios do `PLAN.md` que dizem "pytest verde" ficam **revogados** (o texto fica como registro); as armadilhas do `AGENTS.md` passam a ser a única proteção contra regressão de dado — por isso medição nova entra lá com número. Reintroduzir teste exige pedido do dono.
- **Revisar em:** quando o produto estabilizar (F4/F5) ou se um erro de fórmula escapar para um número exibido.

## ADR-020 — Superfície: calibração dos validadores, `inconsistent` informativo e carry assimétrico (`model_version` 2)

- **Data:** 2026-11-22 · **Status:** provisória · **Custo de reverter:** caro (recalcular 722 sessões, ~26 min)
- **Contexto:** a primeira rodada real do pipeline (19/11/2026) marcou **47% das séries como `inconsistent`** com as tolerâncias do contrato (0,05 vol point), o que **excluía o strike ATM** do smile e dava `iv_atm_30d` 29,83 na PETR4 em vez do valor conferido à mão (32,84). Ao mesmo tempo, a sanidade de carry simétrica do forward (`|ln(F/S)/T − r| ≤ 5%`) cortava papel de dividendo alto (BBAS3, `q ≈ 7,3% a.a.`).
- **Decisão:**
  1. `butterfly_tol = 0,25` (25% da variância total ATM) e `monotonicity_tol = 1,0` vol point, com validação só em `|ln(K/F)| ≤ 0,10` — calibrados no ruído de tick medido (ADR-018), não "até passar";
  2. **`inconsistent` é flag informativa**: não tira o strike do **ATM** (que precisa dos dois vizinhos de F) e tira só do **skew/butterfly**;
  3. carry do forward **assimétrico**: `F` acima da curva é rejeitado (+5% a.a.); dividendo implícito até **25% a.a.**; fora disso `forward_outlier`, vencimento sem `F`;
  4. `days_to_liquidate` = Σ OI ÷ **quantidade** média do à vista 20d (não volume financeiro);
  5. `model_version` sobe para **2** e o histórico é recalculado inteiro.
- **Por quê:** o número que o produto exibe tem que ser o mesmo que se confere à mão; e regra simétrica em carry confunde dividendo com erro de cotação.
- **Consequência:** `inconsistent` caiu de 47% para 6,5% (19/11) e 10,0% no período; PETR4 volta a 31,43 no 30d (interpolação entre 32,84 em 18/12 e 30,96 em 15/01); BBAS3 recupera o ATM. O skew usa só as séries sem flag — quem quiser filtrar mais, filtra a flag.
- **Revisar em:** F2 (quando o `screen` exibir RR/BFLY) e no portão.

## ADR-021 — Critérios 5, 6 e 7 do F1: ruído de fechamento e doc desatualizada (ratificado 23/11/2026)

- **Data:** 2026-11-23 · **Status:** ratificada pelo dono · **Custo de reverter:** baixo (são critérios, não código)
- **Contexto:** a revisão independente do F1 mediu pela primeira vez os critérios 3–6 no dado real e encontrou:
  - **critério 5** (ATM 30d sem salto > 2 vol points em dia de rolagem): **7 saltos em dias de rolagem** em 2026 (28/01 +2,11 · 23/03 −3,06 · 08/04 −3,74 · 12/05 −2,91 · 22/07 +4,78 · 28/08 +2,27 · 01/09 +2,75). O script oficial checa todos os dias e acha 26; restringindo a rolagem (o que o PLAN pede) ainda falha.
  - **critério 6** (RR25 da PETR4 negativo em ≥ 80% dos dias): **72/143 = 50,3%**, mediana −0,007, em 2026. Em 19/11 o valor é −1,60 (bate com o relatório de 22/11) — o sinal existe no dia, mas não é persistente no fechamento.
  - **critério 7** (nenhuma série `inconsistent` entra no smile): o ADR-020 tornou a flag informativa — ela fica no ATM e sai só do skew/butterfly. O PLAN está desatualizado, não o código.
- **Decisão ratificada:**
  1. Os critérios 5 e 6 passam a ser **informativos**, não gates de aceitação: a oscilação do ATM e do RR25 no fechamento da B3 é ruído de preço (tick de 1 ¢, book velho) mais o choque real de mercado de 2026-10-26 (ADR-034), não erro de fórmula — as conferências à mão (IV, forward, gregas, RV, VRP, rank/percentil) batem todas. Publicar os números e o `n` em `out/`/relatório; **não** suavizar ATM nem trocar a banda de skew para "passar" (isso seria P-L + `model_version` 3 sem evidência de defeito).
  2. O critério 7 do PLAN é reescrito para refletir o ADR-020: "`inconsistent` não entra no **skew/butterfly**; continua no ATM, que precisa dos dois vizinhos de F".
  3. O critério 4 do PLAN é mantido, mas a medição oficial passa a reportar **também** o `max|ΔIV|` na banda validada `|ln(K/F)| ≤ 0,10` (medido **0,199**, n=68; em `|K−F|/F ≤ 5%` é 0,053, n=34): o valor literal 7,196 vem de opções a 67–82% de moneyness, fora do domínio que o modelo usa. Nenhum limiar é alterado.
- **Consequência:** F1 pode ser marcado `[x]` com **ressalva explícita**, e a Onda G segue com os limiares pré-registrados intactos. O relatório do portão deve mencionar os 346 `premium_cheap` de 26/10. *Corrigido pelo ADR-034:* não são artefato de dado — 26/10 é choque real de mercado — e nenhum deles entrou no backtest (não havia 20 sessões futuras).
- **Revisar em:** portão do F1b (se o sinal não se sustentar, voltar aqui antes de mexer em qualquer limiar) e F2 (quando RR/BFLY aparecerem na tela).

## ADR-022 — F1b: convenções do `rv_fwd20`, do recorte e da estatística (implementador)

- **Data:** 2026-11-23 · **Status:** provisória · **Custo de reverter:** baixo (recarregar o backtest, ~1 min)
- **Contexto:** a spec §6.13 e o contrato onda-fg §2 fixam *o quê* medir (Yang-Zhang das 20 sessões seguintes, `edge = iv_atm_30d − rv_fwd20`, classes gravadas), mas não fecham quatro detalhes de *como*: o número de barras do Yang-Zhang, o mercado, o que fazer sem barra na ponta da janela e a definição do recorte informativo da data-armadilha.
- **Decisão:**
  1. `rv_fwd20` reusa `derive/realized.yang_zhang_vol` com **`window = 21` barras** (a barra-base de `data` + as 20 futuras) → **20 retornos**, exatamente as 20 sessões `data+1 … data+20`. `window=20` daria 19 retornos — off-by-one que a spec não pede.
  2. Usa o **mesmo mercado** (`underlying_market`, `010`/`020`) da linha de métrica, via método novo `QueryService.spot_bars_in_market` — nunca mistura lote padrão com fracionário na mesma série de RV.
  3. Fator de escala acumulado nas barras **anteriores** ao evento (`corporate_events.event_factor_series`); gap de provento excluído pelas `ex_div_dates` do B2. A exclusão **puxa barras mais para trás** (a janela não encolhe — mesma convenção do `rv20/30/60` do pipeline); lookback de 120 dias corridos para a barra-base e o pullback.
  4. Descarte **contado por motivo**: sem 20 sessões futuras no lake; sem barra na sessão final da janela (`data+20`); Yang-Zhang sem barras suficientes. Medido: 420 sem sessões futuras, 0 sem barra na ponta, 0 RV falhou (os 37 papéis com z são líquidos).
  5. Recorte informativo da trap: janela de RV **passada** = 30 sessões até `data` (rv30) **ou futura** = 20 sessões seguintes; `2026-10-26` dentro dela marca a observação. **Só informativo** — o veredito usa o período completo (pré-registrado).
  6. Estatística: mediana `statistics.median`; P10/P90 por **interpolação linear** entre ranks (convenção `linear`); taxas em %. `signal_backtest(signal_class, ticker=None)` é pura em `derive/backtest.py` (F2/F3 consome depois).
- **Por quê:** menor escopo e mais reversível; tudo reaproveita o Yang-Zhang e o ajuste de escala já validados à mão no F1, sem reimplementar fórmula (que exigiria `model_version` 3).
- **Consequência:** o `rv_fwd20` de papel que não negocia na sessão `data+20` sai (honesto, contado); a janela pode estender-se um pouco antes de `data` quando faltam barras intermediárias ou há provento — documentado no relatório. Nenhuma fórmula de `derive/realized.py` mudou.
- **Revisar em:** ratificação do portão (ADR-023) e F2 (quando `signal_backtest` virar tool).

## ADR-023 — F1b: o portão NÃO PASSA — RATIFICADO: parar no portão (Opção 1)

- **Data:** 2026-11-23 · **Status:** **ratificada pelo dono em 23/11/2026 — Opção 1 (parar no portão)** · **Custo de reverter:** médio (repensar F2+ se o sinal for trocado)
- **Ratificação (23/11/2026):** o dono escolheu a **Opção 1 — parar no portão**, após parecer independente (`docs/relatorios/2026-11-23-validacao-f1b.md`, **APROVADO**) confirmar que o NÃO PASSA se reproduz por fora com diferença 0 em 6.773 observações, sem look-ahead e com critérios intactos. **O sinal de reversão do VRP está falsificado neste dado:** as duas classes têm acerto **abaixo da base `none`** (rich 42,3% vs 43,7%; cheap 49,8% vs 56,3%) — valor negativo, não falha marginal. O dado mostra *momentum/clustering* de vol, não reversão. **F2+ não será construído sobre este sinal.** O produto pode seguir como **painel descritivo** (IV/RV/VRP/gregas/liquidez/estrutura) sem alegação preditiva. Um futuro estudo de *momentum* só é honesto **fora da amostra**, com critérios pré-registrados às cegas (não um re-run nestes dados — P-L). A Opção 3 (mudar limiar no mesmo dado) permanece proibida.
- **Contexto:** o backtest rodou no histórico real (2024-01-02→2026-11-19, 722 sessões, `model_version=2`, 6.773 observações válidas após aquecimento de 252 sessões por papel, que começa em 2025-02-13). As três provas de que o resultado *pode estar errado* passaram: permutar o `rv_fwd20` muda o resultado (rich 42,3%→67,3%, mediana −1,41→+7,84); o z recalculado por fora bate exato e não vaza futuro; um `rv_fwd20` da PETR4 (2025-02-20) conferido à mão por Yang-Zhang independente bate com diferença 0. **O veredito abaixo é mecânico sobre os critérios pré-registrados; a decisão de seguir/parar não é do implementador (P-L).**
- **Medição (período completo, como pré-registrado):**
  | Classe | n | Acerto | Mediana edge | Base `none` | Margem | Veredito |
  |---|---:|---:|---:|---:|---:|---|
  | `premium_rich` | 617 | 42,3% | −1,41 | 43,7% (edge>0) | −1,4 p.p. | **NÃO PASSA** |
  | `premium_cheap` | 498 | 49,8% | +0,00 | 56,3% (edge<0) | −6,5 p.p. | **NÃO PASSA** |
  Nenhuma classe bate acerto ≥ 55%, mediana no sinal certo (≥ +1 / ≤ −1) nem margem ≥ +5 p.p. sobre `none`. `skew_anomaly` (n=29) e `event_pressure` (n=1117) só relatam distribuição.
- **Leitura (até 10 linhas):** a tese de reversão do VRP não se sustenta neste dado EOD da B3. Quando a IV está cara vs a RV passada (`premium_rich`), a RV futura tende a ser **ainda mais alta** (acerto 42,3%, abaixo da base 43,7%; mediana de edge negativa) — ~~vol clustering/momentum, não reversão~~. O `premium_cheap` tem 33 obs com 2026-10-26 na janela (acerto 100%, mediana −32,8); **sem** elas, o cheap cai para 46,2% de acerto e mediana +0,17 — também não passa. O produto não deve seguir para F2+ sem o dono decidir.
  **Leitura corrigida pelo ADR-034 (23/11/2026):** 26/10 não é "split sem ajuste" nem artefato — é choque **real** de mercado (IBOV −14,35%, sem evento corporativo, forward por paridade no spot novo). A margem negativa do `premium_rich` vem inteira de 142 observações anteriores ao choque (acerto 0%, mediana −68,29), com a IV alta porque o evento estava agendado; fora delas o `rich` tem 54,9% contra a base de 45,0% (mediana +0,84) — também não passa nos critérios, mas "momentum de vol" e "valor negativo" não são leituras sustentadas. O veredito e a Opção 1 não mudam.
- **Proposta (o dono escolhe, não o implementador):**
  1. **Parar no portão (default P-L):** não construir F2+ sobre este sinal; repensar a tese antes de continuar.
  2. **Mudar limiar com justificativa *a priori*** (ex.: exigir `vrp` maior, ou tenor casado diferente) **e validar num período fora da amostra** — proibido otimizar no mesmo dado (P-L); qualquer mudança de fórmula sobe `model_version` e recalcula o histórico.
  3. **Trocar o sinal:** testar uma tese de *momentum* de vol (a direção que o dado mostra) em vez de reversão, com novos critérios pré-registrados antes de olhar o resultado.
- **Consequência (ratificada):** `PLAN.md` F1b marcado `[x]` com a evidência (medição + decisão registrada); `AGENTS.md` registra "o sinal NÃO PASSA — parar no portão" (não "passou"). O relatório completo está em `data/out/backtest.md` (fora do git). **F2 em diante fica suspenso** até a tese ser repensada; nenhum funil/ranking é construído sobre o sinal falsificado.
- **Revisar em:** se o dono quiser retomar o produto preditivo (estudo de momentum fora da amostra, pré-registrado às cegas) ou redefinir o produto como painel descritivo.

## ADR-024 — F2 descritivo: sem classe de sinal, sem ranking preditivo

- **Data:** 2026-11-23 · **Status:** ratificada pelo dono (pedido para iniciar o F2 na modalidade descritiva) · **Custo de reverter:** baixo (é uma tela/relatório; não toca fórmula nem `model_version`)
- **Contexto:** o ADR-023 (Opção 1) suspendeu o F2+ preditivo e autorizou seguir como painel descritivo. O F2 do PLAN, como escrito, dependia das classes de sinal (`premium_rich`/`premium_cheap`/…) e da taxa histórica da classe — tudo falsificado pelo portão. Construí-lo literalmente violaria a decisão.
- **Decisão:**
  1. O F2 passa a ser **descritivo**: `QueryService.screen(date)` devolve uma linha por papel do universo líquido com IV ATM 30d, IV rank/percentil, RV20/30/60, VRP, z, RR25, BFLY25, exp. move, `days_to_liquidate`, nº de séries líquidas, próximo resultado (`actual`/`estimated`) e flags; papel sem dado sai com **motivo** explícito.
  2. **`signal_class`, taxa de acerto e qualquer rótulo preditivo não aparecem** na saída (CLI nem relatório). O campo continua gravado em `metrics_underlying` por compatibilidade do lake; a tela simplesmente não o usa.
  3. A ordenação é **determinística e neutra** (alfabética por papel). Não há score, nota nem posição de ranking; "componentes por coluna" valem como leitura, não como pontuação.
  4. `b3o screen --date` grava `data/out/screen-AAAA-MM-DD.md` (P-T) com tabela + ficha por papel.
  5. As tarefas e a aceitação do F2 foram reescritas no `PLAN.md` (F2d.1–F2d.4); o F2 original fica preservado em bloco suspenso.
- **Por quê:** é o caminho já ratificado no ADR-023; entrega valor de leitura (o que o dado diz hoje) sem repetir a alegação que o portão derrubou.
- **Consequência:** F3 (MCP) passa a expor `screen` descritivo; o `signal_backtest` continua existindo como registro histórico do portão, **não** como coluna do funil. Qualquer reintrodução de ranking preditivo exige novo ADR e novo portão.
- **Revisar em:** quando o painel estiver no F5 (UI) ou se o dono decidir retomar o produto preditivo (estudo de momentum fora da amostra).

## ADR-025 — `health` honesto sobre `model_version` (F3.0)

- **Data:** 2026-11-23 · **Status:** provisória (orquestrador) · **Custo de reverter:** baixo
- **Contexto:** `b3o health` lia `model_version` do `ingest_state` e mostrava **1** enquanto `metrics_underlying`/`metrics_series` estão em **2** (o `prepare` não roda desde o bump para v2; medido em 23/11/2026). Com o F3 expondo o `health` ao agente via MCP, o número viraria mentira visível.
- **Decisão:** `Health.model_version` passa a ser o **maior** `model_version` das tabelas derivadas (`metrics_underlying` ∪ `metrics_series`), lido com parâmetros nomeados. Os campos novos dizem o resto: `ingest_model_version` (o que o `ingest_state` diz), `model_version_mismatch` (divergência) e `model_version_source`/`model_version_note` (de onde veio e por quê). Sem tabela derivada, o fallback para o `ingest_state` é explícito — nunca uma versão inventada.
- **Por quê:** a versão que importa é a que produziu o número que o painel mostra; o `ingest_state` é retrato do último `prepare`. Não se mexeu em `prepare`/`_update_state` (fora do escopo e sem necessidade).
- **Consequência:** `b3o health` passa a mostrar `2` com `mismatch: true` e a nota da divergência; nenhuma fórmula muda e `model_version` do lake continua 2.
- **Revisar em:** quando o `prepare` rodar de novo (o `ingest_state` se alinha sozinho) ou se o dono quiser reconciliar os dois de vez.

## ADR-026 — F3: FastAPI + MCP Streamable HTTP, uma `QueryService` e o envelope de resposta

- **Data:** 2026-11-23 · **Status:** provisória (orquestrador) · **Custo de reverter:** médio (troca de SDK/transporte)
- **Contexto:** o F3 precisava da API e do MCP no mesmo processo, sobre a mesma `QueryService` (spec §7/§8), com `max_rows`, teto de 200 KB e erro `{code,message,hint}`. O `compose.yaml` já chamava `uvicorn b3o.api:app`, mas o módulo não existia.
- **Dependências (ADR-008, última estável; `uv lock` no container):** `fastapi 0.165.0`, `uvicorn 0.54.0`, `mcp 2.3.0` (SDK oficial; transporte Streamable HTTP e cliente `mcp.Client`). O `uv.lock` foi regerado dentro do container pelo workaround do bind (copiar para `/tmp`, `uv lock`, copiar de volta).
- **Decisão:**
  1. `backend/src/b3o/api/`: `app.py` (FastAPI), `state.py` (uma instância no lifespan), `payloads.py` (construtores compartilhados por HTTP e MCP), `serialize.py` (envelope, limites, erro) e `mcp_server.py` (as 6 tools).
  2. **HTTP e MCP chamam as mesmas funções** de payload — o mesmo JSON é o critério de contrato, não uma coincidência.
  3. O app MCP é montado em `/` com `streamable_http_path="/mcp"` (montar em `/mcp` com caminho `/` devolvia 307 para `/mcp/`). O **lifespan do app montado não roda sozinho**: o lifespan do FastAPI executa `mcp_app.router.lifespan_context(mcp_app)`.
  4. `stateless_http=True` (leitura pura, sem sessão de servidor) e `TransportSecuritySettings(allowed_hosts=…)` para `127.0.0.1`, `localhost` e `host.containers.internal` (o default recusa Host fora de localhost com 421).
  5. Envelope `{as_of_session, model_version, data, meta}`; `meta.total/returned/truncated` (e `meta.lists` quando há mais de uma tabela). `max_rows` padrão **20**, teto **60**; o teto de **200 KB** trunca a lista principal pelo maior prefixo que cabe, sem cortar linha.
  6. O compose publica `${B3_APP_PORT:-8080}:8080`; o default continua 8080 (o host desta sessão tem outro projeto local nessa porta — a app dentro do container é sempre `:8080`).
- **Por quê:** o SDK oficial é o caminho mais curto para Streamable HTTP com cliente de fumaça; a montagem no mesmo processo garante a regra "uma camada de consulta"; o envelope único evita divergência entre bordas.
- **Consequência:** `podman compose up -d app` sobe HTTP + `/mcp`; o smoke `backend/scripts/mcp_smoke.py` prova `tools/list`, os números e a igualdade MCP×HTTP. Rotas de escrita/journal/positions/structure continuam fora (F4/F5).
- **Revisar em:** F5 (PWA/Tailscale: incluir o host `*.ts.net` no `allowed_hosts`) ou se o SDK mudar a API de montagem/lifespan.

## ADR-027 — F3: `signal_backtest` fora do MCP; leitura reconstrói forward/exp_move do termo

- **Data:** 2026-11-23 · **Status:** provisória (orquestrador) · **Custo de reverter:** baixo (é exposição/leitura; não toca fórmula)
- **Contexto:** a spec §7/§8 lista `signal_backtest`, mas o ADR-023/024 parou no portão e redefiniu o produto como descritivo. Além disso, a estrutura a termo precisa de `forward`/`exp_move` por vencimento, que **não** estão gravados (só o forward 30d e o exp_move 30d de `metrics_underlying`).
- **Decisão:**
  1. **`signal_backtest` não é exposto** no F3 (nem HTTP nem MCP). Ele continua como registro histórico do portão (`docs/relatorios/2026-11-23-validacao-f1b.md`, `data/out/backtest.md`); expô-lo convidaria a leitura preditiva que o ADR-023 falsificou. O `PLAN.md` F3 foi ajustado.
  2. `term.forward_brl` é reconstruído **na leitura** por paridade dos `mid`s gravados, chamando `derive.forward.forward_by_parity` (a mesma função pura do pipeline); `forward_method` diz `crossing`/`ols`/`none`. `term.exp_move_1s` usa `derive.dist.expected_move_1s` sobre o straddle ATM do vencimento (constante 1,25 da §6.10).
  3. Nenhuma métrica gravada é recalculada nem reescrita; `model_version` continua **2**. A reconstrução é determinística sobre o dado do lake e falha explícita (`null` + método `none`) quando não há par honesto.
  4. Campos de preço das leituras novas levam sufixo `_brl` (P-R: unidade no nome); o rascunho do prompt listava `bid/ask/mid/close/strike` sem sufixo. `ScreenRow` mantém os nomes do contrato do F2 (`spot_brl`, `forward_30d`).
- **Por quê:** expor `signal_backtest` contradiria o ADR-024; deixar `forward`/`exp_move` nulos empobreceria a estrutura a termo sem necessidade, já que os insumos e as funções puras existem e são os mesmos do cálculo gravado.
- **Consequência:** o termo é descritivo e reproduzível; quem precisa do número oficial de 30d continua lendo `summary.forward_30d`/`exp_move_1s_30d`. `docs/glossario.md` registra a diferença.
- **Revisar em:** se o dono pedir o backtest como leitura histórica explícita (nova rota read-only, com aviso do portão) ou no F4 (estruturas), que reusa o forward do termo.

## ADR-028 — F4: `structure_eval` descritivo — unidades, payoff, capital e cenários

- **Data:** 2026-11-23 · **Status:** provisória (orquestrador) · **Custo de reverter:** baixo (cálculo on-demand; nada é gravado)
- **Contexto:** a spec §7 fixa `structure_eval(legs, date=None, capital=None, scenarios=True)` e proíbe margem e PoP/RND; o ADR-017 fixa o preço de inversão (fechamento) e o ADR-023/024 fixam o produto como descritivo. O que não estava fechado: a **unidade de `quantity`**, o que entra no "prêmio líquido", o sinal da perda/ganho máximo, o que é "capital comprometido", a grade de cenários e como versionar a matemática nova sem tocar `model_version`.
- **Decisão:**
  1. `quantity` é **número inteiro de ações** (1 contrato = 100). Preço por ação = `metrics_series.mid` da sessão (ADR-017); perna de ação = fechamento do `010`/`020`. **Nenhum lote é inventado e nada é multiplicado por 100.**
  2. A ação entra no cálculo como perna de valor terminal `s` e fluxo de abertura `preço_da_sessão × quantity`. Isso faz `net_premium_brl` ser o **fluxo líquido de entrada**: positivo = débito pago, negativo = crédito recebido. A coberta tem breakeven `S₀ − prêmio da call`, como à mão.
  3. `max_loss_brl`/`max_gain_brl` são **magnitudes ≥ 0** (0 = "não perde"/"não ganha"); o sinal vive no payoff e nos cenários. `null` **só** quando ilimitado, junto de `unbounded_loss`/`unbounded_gain`.
  4. `capital_committed_brl` = débito líquido em estrutura de débito; perda máxima em estrutura de crédito/risco definido; `null` quando ilimitado. **Sem margem** (não está no dado; aproximação errada é pior que ausência). `capital` informado é orçamento: `capital_over: true` quando o comprometido passa dele — **não é erro**.
  5. Breakevens são **raízes lineares por segmento** em `s ≥ 0`, inclusive no trecho ilimitado (`slope∞ = Σ sinal×quantity` sobre ação e calls); perda/ganho máximo = mínimo/máximo do payoff nos kinks + `s = 0`, com o limite assintótico quando a inclinação não é zero.
  6. Cenários: grade fixa de **45 pontos** = 5 spots (`0,8–1,2 × S`) × 3 choques de IV (`−5/0/+5` pts) × 3 horizontes (`0/7/15` dias úteis). Opção reaprecificada com **Black-76 de `derive/iv.py`**, `F' = F·S'/S`, `σ' = (iv_pct + choque)/100`, `T' = max(t − dias/252, 0)`; em `T' = 0` vale o intrínseco; `DF` restante sai da curva da sessão (`log_df_interp_or_none`). Insumo faltando → **`scenarios = null`** + `scenarios_unavailable` e a causa (`forward_unavailable`/`no_rates`/`no_iv`); o payoff no vencimento continua.
  7. `structure_version = 1` no módulo, **separado de `model_version`** (que segue 2): a matemática nova é pura, on-demand, e não recalcula nem regrava métrica. `POST /api/structure` é **cálculo, não gravação** — não há estrutura persistida, journal ou posição nesta onda.
  8. Faixa `mid ± ½ spread` (PLAN F4.1) por perna de opção quando os dois lados do book existem; sem book → `null` (nunca 0). A perna de ação fica sem faixa nesta onda (o `_spot_brl` lê o close).
- **Por quê:** menor escopo e mais reversível; tudo reusa as funções puras já validadas (`iv`, `greeks` via leitura, `forward`, `conventions`, `dist`); unidade em ações é a única que não inventa contrato; e o "sem margem" é explícito da spec.
- **Consequência:** a tool **avalia a estrutura dada** — não sugere, não compara, não ordena; `signal_class` não é lido. O resumo do CLI e o payload HTTP/MCP saem do **mesmo** `payloads.structure_payload` (o número não pode divergir entre bordas). Erros novos (`bad_legs`, `underlying_mismatch`, `maturity_mismatch`) entram no mapa de status do envelope (400) e os de dado seguem 404.
- **Revisar em:** F5 (builder da UI) e F6 (posições — onde o preço de entrada deixa de ser o da sessão e vira `entry_brl`).

## ADR-029 — F5: stack do frontend e versões auditadas (ADR-008)

- **Data:** 2026-11-23 · **Status:** provisória (orquestrador) · **Custo de reverter:** baixo (lock + scaffold)
- **Contexto:** o F5.0 precisava fixar a stack da SPA. ADR-008 exige a última **estável** de cada biblioteca; o host não tem Node, então a auditoria foi feita com `npm view <pkg> version` **dentro do `node:26-slim`**.
- **Decisão:** React **19.3.1**, `react-dom` 19.3.1, `@tanstack/react-router` **1.170.46**, `@tanstack/router-plugin` **1.169.0**, `@tanstack/react-query` **5.108.4**, Tailwind **4.3.5** + `@tailwindcss/vite` 4.3.5, Vite **8.3.8**, ESLint **10.15.0**, `@eslint/js` 10.0.1, `typescript-eslint` **8.74.0**, `eslint-plugin-react-hooks` 7.1.1, `globals` 17.14.0, `@types/react`/`@types/react-dom` 19.3.0. **TypeScript 5.9.3**, não o `latest` 7.0.2: o `typescript-eslint` estável mais novo declara peer `typescript >=4.8.4 <6.1.0`, e a única versão compatível com TS 7 é a canary `8.74.1-alpha.0` (não estável). 5.9.3 é a última 5.x estável que fecha a cadeia sem `--legacy-peer-deps`. `package-lock.json` versionado; build com `npm ci`; `node_modules` no volume nomeado `b3o-node-modules`.
- **Por quê:** ADR-008 (última estável) aplicado com o critério de **compatibilidade entre estáveis**; forçar TS 7 exigiria downgrade do lint para alpha, o que é mais frágil que ficar uma major atrás no compilador.
- **Consequência:** `npm run lint` e `tsc --noEmit` limpos no container; avisos `[MODULE_LEVEL_DIRECTIVE] "use client"` do Rolldown (Vite 8) são cosméticos em SPA pura (não há RSC). `routeTree.gen.ts` é versionado para que `tsc --noEmit` funcione em checkout limpo.
- **Revisar em:** quando houver `typescript-eslint` estável compatível com TS 7 (então subir o compilador); ou F5-B se alguma lib travar.

## ADR-030 — F5: um processo, dispatcher `/mcp` × SPA, cache e `X-App-Token` adiado

- **Data:** 2026-11-23 · **Status:** provisória (orquestrador) · **Custo de reverter:** médio (montagem do app)
- **Contexto:** o app MCP é montado em `/` (`streamable_http_path="/mcp"`) desde o F3. Montar `StaticFiles` também em `/` faria um engolir o outro. Além disso, `@app.middleware("http")` usa `BaseHTTPMiddleware`, que quebra streaming — e os smokes F3/F4 (53/53, 93/93) têm de continuar intactos.
- **Decisão:**
  1. Um **dispatcher ASGI** montado em `/` decide por caminho: `/mcp*` → `mcp_app`; resto → `dist` do Vite. Rotas `/api` registradas **antes** do mount. Nenhum segundo processo/servidor.
  2. SPA fallback: caminho sem extensão (inclusive `/t/PETR4`) → `index.html`; asset com extensão inexistente → **404** (nunca o shell). `index.html` `no-store`; `/assets/*` `immutable`; `/api` (sucesso **e** erro) `no-cache`. `GZipMiddleware` é ASGI puro — seguro para o MCP.
  3. O carimbo `sessão AAAA-MM-DD · D-1` vem de `/api/health` na tela; o dispatcher também injeta a última sessão do lake no `<meta name="b3o-session">` do `index.html` (uma leitura no lifespan), para um `GET /` já trazer o carimbo sem JS.
  4. `dist` ausente → **503 `frontend_missing`** com dica do build, nunca página em branco. Caminho por env `B3_FRONTEND_DIR` (fora do `config.yaml`, que tem quatro chaves fechadas — `bad_config` se mudar).
  5. **`X-App-Token` fica para o F6**: nesta versão não existe rota de escrita, então não há o que proteger. `POST /api/structure` continua sendo cálculo puro.
- **Por quê:** menor escopo e mais reversível; o dispatcher resolve a armadilha do mount sem tocar no transporte MCP nem no envelope.
- **Consequência:** HTTP e MCP seguem na mesma porta e na mesma `QueryService`; `mcp_smoke.py` 53/53 e `structure_smoke.py` 93/93 inalterados. Static servido pelo FastAPI, sem servidor no frontend.
- **Revisar em:** F6 (introduzir `X-App-Token` junto da primeira rota que grava); F5-D (`allowed_hosts` com `*.ts.net`).

## ADR-031 — F5: glossário com fonte única e parser puro

- **Data:** 2026-11-23 · **Status:** provisória (orquestrador) · **Custo de reverter:** baixo (um arquivo de parser)
- **Contexto:** `/api/glossary` e `/api/glossary/{key}` precisam servir verbetes sem duplicar conteúdo em Python. `.dockerignore` exclui `docs/` e `*.md`, então o arquivo não entraria na imagem. A spec §9 prevê "verbete + exemplo com o dado da sessão" — injetar o número do dia no texto é uma fonte nova de divergência.
- **Decisão:**
  1. Fonte única `docs/glossario.md`; `.dockerignore` re-inclui só esse arquivo (`docs/*` + `!docs/glossario.md` **depois** do `*.md`) e o Dockerfile o copia para `/app/docs/glossario.md`. Caminho por env `B3_GLOSSARY_PATH`; ausência → `503 glossary_missing`.
  2. `api/glossary.py` é **puro**: `parse_glossario(texto) -> verbetes`. A leitura do arquivo fica na borda (`payloads._load_glossary`). `# Nível N` troca o nível; `## Título` abre verbete; `key` = slug (minúsculas, sem acento, pontuação → `-`): "IV ATM 30d" → `iv-atm-30d`, "Preço (spot / fechamento)" → `preco-spot-fechamento`.
  3. **Desvio declarado da spec §9:** nesta versão **não** há injeção de exemplo da sessão no `body_md` — o texto é servido como está. A ficha com "o número de hoje" é trabalho da F5-B (sheet de métrica).
  4. O verbete "Taxa histórica do sinal" está marcado "**Fora do produto**" no próprio `glossario.md` (ADR-023/024): o parser o **omite** para que o glossário servido seja descritivo. Os 30 restantes são servidos. As palavras "caro/barato" que aparecem nos verbetes de IV rank/z-score/estrutura a termo são **prosa explicativa pré-existente** ("caro para este papel, no seu próprio histórico", com o aviso "contexto, não gatilho"), não classe de sinal nem recomendação — o arquivo não foi editado.
- **Por quê:** uma fonte só evita divergência entre doc e API; parser puro é testável no texto; omitir o verbete fora do produto cumpre o ADR-024 sem reescrever o documento do dono.
- **Consequência:** `/api/glossary` devolve `{key, title, level}` (30 verbetes, ≤ 60); `/api/glossary/{key}` devolve `{key, title, level, body_md}`; chave desconhecida é `404 not_found`. Nenhum número da sessão entra no texto.
- **Revisar em:** F5-B (sheet de métrica com o número do dia) e se o dono quiser o verbete do portão no app (decisão dele, ADR-023).

## ADR-032 — F5: cliente tipado escrito à mão, `fetch` único

- **Data:** 2026-11-23 · **Status:** provisória (orquestrador) · **Custo de reverter:** baixo (um arquivo)
- **Contexto:** os endpoints do F3/F4 devolvem `dict` genérico, então `/api/openapi.json` não traz schema útil para geração de tipos. A stack precisa de um contrato único entre API e UI.
- **Decisão:** `frontend/src/lib/api.ts` é o **único** arquivo com `fetch` e com os tipos (`Envelope<T>`, `Health`, `Screen*`, `Underlying`/`Term`/`Smile`/`History`, `ChainRow`, `SeriesDetail`, `Events`, `Structure`, `TickerRow`, `Glossary*`), escritos à mão a partir do OpenAPI + contratos onda-i/onda-j. `apiGet` trata status HTTP, envelope de erro (`ApiError` com `code`/`message`/`hint`) e avisa quando `meta.truncated`; `apiPost` existe apenas para o cálculo de `POST /api/structure`. `VITE_API_BASE` default vazio (mesma origem). TanStack Query no `__root`: 60 s para leitura de sessão, 1 h para glossário/tickers.
- **Por quê:** gerador não agregaria valor sobre `dict`; um único arquivo torna divergência de contrato impossível de esconder e é onde o grep de `fetch` procura.
- **Consequência:** nenhum componente chama `fetch` direto; erros `not_found` e de rede viram estados explícitos na tela (F5.3).
- **Revisar em:** se as rotas passarem a declarar modelos Pydantic com schema (aí gerar a partir do OpenAPI passa a valer a pena).

## ADR-033 — F5-PreB: ficha do Aprender em accordion independente

- **Data:** 2026-11-23 · **Status:** ratificada pelo dono · **Custo de reverter:** baixo (um arquivo)
- **Contexto:** a ficha do verbete abria no fim da página. O prompt da sessão recomendava bottom sheet, mas aceitava expandir/colapsar inline mediante ADR curto; o dono preferiu **accordion independente** — vários verbetes abertos ao mesmo tempo para comparar definições.
- **Decisão:** `aprender.tsx` guarda um `Set<string>` de chaves abertas. Cada verbete é um `EntryRow` com `aria-expanded`/`aria-controls` e um painel `role="region"` sempre no DOM, com `hidden={!open}`; o corpo vem de `EntryDetail`, uma `useQuery` por chave com `staleTime` 1 h. Sem backdrop, sem trava de `overflow`, sem focus trap e sem `position: fixed`. O componente `Sheet` da primeira passagem foi removido.
- **Por quê:** para consulta, comparar duas fichas vale mais que a garantia de `scrollY` inalterado do sheet; o accordion também remove toda a maquinaria de modal — menos código e nenhum estado de foco para manter.
- **Consequência:** a explicação aparece logo abaixo do verbete tocado; se ele estiver no fim da viewport, é preciso um pequeno scroll para ler. Vários painéis abertos deixam a lista longa — custo aceito da comparação. `plain()` continua removendo `>`, `---` e links (B2 fechada).
- **Revisar em:** F5-B, se o padrão de leitura pedir um sheet de métrica com o número do dia.

## ADR-034 — 2026-10-26 é choque real de mercado, não artefato de dado (corrige ADR-021/023)

- **Data:** 2026-11-23 · **Status:** provisória (reavaliação pedida pelo dono) · **Custo de reverter:** baixo (texto; nenhuma fórmula, `model_version` segue 2)
- **Contexto:** desde 22/11 o projeto tratava 26/10/2026 como "data-armadilha" ("split sem ajuste", "RV inflada", "346 `premium_cheap` são artefato"). A reavaliação de 23/11 (só leitura do lake, DuckDB por fora do pipeline) mostrou que o diagnóstico estava errado.
- **Evidência:**
  1. **Índice:** `IBOV11` 204.890 → **175.492 pts (−14,35%)** em 26/10, e segue caindo (167.938 em 30/10).
  2. **Câmbio:** BDRs e ETF de S&P sobem no mesmo dia — AAPL34 +6,3%, MSFT34 +9,1%, IVVB11 +9,0%; VALE3 (exportadora) +4,0%.
  3. **Amplitude e unicidade:** 45 papéis abriram a ≤ 0,60 do fechamento anterior (2º pior dia em 2024–2026: 8) e 163 fecharam a ≤ 0,80, entre 1.328 papéis contíguos com fechamento anterior > R$ 1.
  4. **Persistência:** B3SA3 23,65 → 15,07 (fech.) → 14,28 em 19/11; CYRE3, XPBR31, RENT3 seguem em 0,52–0,55 do preço de 23/10. Nada reverte.
  5. **As opções concordam com o preço novo:** o forward por paridade de 26/10 acompanha o spot novo (B3SA3 15,21 × 15,07; MGLU3 5,36 × 5,30; BBAS3 17,37 × 17,47). Desdobramento sem ajuste deixaria as opções precificando o spot antigo. "0 strikes mudaram, 0 eventos B2" é prova de que **não houve evento corporativo**, não de artefato.
  6. **Event crush da IV:** IV ATM 30d antes → depois: B3SA3 73 → 40, BBAS3 59 → 38–44, BOVA11 38 → 22, PETR4 42 → 31 — evento agendado precificado e realizado. A data é a segunda-feira seguinte ao 2º turno da eleição (25/10/2026); a causa não está no dado.
- **O que continua suspeito (não verificável no COTAHIST):** 23 papéis abriram a exatamente 0,49–0,51 do fechamento anterior, 12 deles com abertura = mínima do dia — padrão de leilão de abertura no limite de preço. O Yang-Zhang usa a abertura e amplia a RV: rv20 de 19/11 YZ × fechamento-a-fechamento — B3SA3 261 × 169, BBAS3 159 × 131, PETR4 61 × 44, BOVA11 69 × 60, CYRE3 273 × 224 (MGLU3 é o inverso: 277 × 344). A RV é alta **de verdade** em qualquer estimador.
- **Impacto no painel:** de 26/10 a 19/11, ~86 de ~170 papéis com métrica têm rv20 > 100%; mediana rv20 ≈ 100 (set/2026: 36) e mediana VRP ≈ −31 pts (set/2026: +5). O número é correto pela definição, mas dominado por um dia e sem aviso na tela. Pelos cálculos: a rv20 normaliza 1–2 pregões depois do próximo `prepare`; a rv30 (VRP) no início de dezembro; a rv60 no fim de janeiro; rank/z de 252 sessões carregam o evento por um ano.
- **Impacto no portão (recálculo por fora com `load_observations`, mesmas 6.773 observações):** os 346 `premium_cheap` posteriores a 26/10 **nunca entraram no backtest** (sem 20 sessões futuras). O que entrou foram observações **anteriores** cuja RV futura contém o choque:

  | Recorte | `premium_rich` | `premium_cheap` | `none` edge>0 |
  |---|---|---|---|
  | todas (oficial) | n 617 · 42,3% · med −1,41 | n 498 · 49,8% | 43,7% |
  | janela contém 26/10 | n 142 · **0%** · med **−68,29** | n 33 · 100% | n 132 · 0% |
  | janela não contém | n 475 · **54,9%** · med **+0,84** | n 465 · 46,2% | 45,0% |

- **Decisão:**
  1. 26/10/2026 passa a ser registrado como **choque real de mercado**. Os textos de "artefato"/"split sem ajuste" foram corrigidos (AGENTS, ADR-021/023, docstrings, título do recorte no `b3o backtest`) e os relatórios históricos ganharam nota de correção, sem reescrever o que diziam.
  2. **O veredito do portão não muda:** pelos critérios pré-registrados, no período completo, as duas classes NÃO PASSAM, e a Opção 1 (ADR-023) segue ratificada. **A leitura muda:** a margem negativa do `premium_rich` vem inteira de 142 observações (23% da classe) em que a IV estava alta porque o evento estava agendado. Fora delas o `rich` fica +9,9 p.p. acima da base, mas também não passaria (54,9% < 55%; mediana 0,84 < 1). "Momentum de vol" e "valor negativo" não são leituras sustentadas. O `premium_cheap` falha de verdade (−8,8 p.p. fora do choque).
  3. Excluir o choque depois de ver o resultado é escolher dado (P-L). "`premium_rich` sem evento binário agendado na janela" é **hipótese nova**: só vale pré-registrada e fora da amostra.
  4. Os nomes `TRAP_DATE`/`trap_in_rv_window` ficam por compatibilidade (renomear não muda número).
  5. **Descasamento de prazo do portão (registrado na mesma revisão):** `iv_atm_30d` é IV de **30 dias úteis** (`T = 30/252`, ≈ 6 semanas), e o desfecho é `rv_fwd20`, a RV dos **20** pregões seguintes. O `glossario.md` (verbete VRP) diz que tenores diferentes "fabricam VRP". Como estava pré-registrado (spec §6.13), o veredito **não** se refaz nesta amostra (P-L). **Regra para qualquer estudo futuro:** IV de N pregões contra a RV dos N pregões seguintes, com N fixado antes de olhar o dado.
- **Consequência:** nenhuma fórmula, tabela ou `model_version` muda. Fica pendente, fora deste ADR: flag por linha no `screen` quando a janela de RV contém um dia extremo de mercado (e talvez a RV fechamento-a-fechamento ao lado), além de cobrir `rich`/`none` no recorte do relatório do backtest (hoje só `cheap`).
- **Revisar em:** F5-B (como o painel mostra RV/VRP nas próximas sessões) e em qualquer estudo novo de sinal.

## ADR-035 — Aviso de pregão dominante na RV (`rv_shock_day`), calculado na leitura

- **Data:** 2026-11-23 · **Status:** provisória (pedido do dono depois do ADR-034) · **Custo de reverter:** baixo (leitura; nada gravado, `model_version` segue 2)
- **Contexto:** depois de 26/10/2026, a RV/VRP/z de metade do universo contam a história de um único pregão (ADR-034), e a tela não dizia isso.
- **Decisão:**
  1. Função pura `derive.realized.dominant_day(ohlc, window, ex_div_dates)`: retornos **fechamento-a-fechamento** das últimas 30 barras (a janela da `rv30`, que entra no VRP), com o mesmo fator de escala e a mesma exclusão de data ex da RV; devolve o pregão de maior `r²` e a fração `r²_max / Σr²` (momento não centrado). Menos de 10 retornos → `None`.
  2. `QueryService.screen_bundle` preenche `rv_shock_date` e `rv_shock_share_pct` (0–100) em toda linha `ok` (uma leitura só para o universo) e acrescenta a flag `rv_shock_day` quando a fração é ≥ **50%**. Com retornos normais i.i.d. em 29 pregões, o maior dia responde em média por ~20%; metade é cauda extrema. É **aviso de leitura**, não limiar de sinal, e não exclui nada.
  3. O resumo do `screen` ganha `rv_shock_count` e `rv_shock_dates`. Como o `underlying` reusa a linha do `screen`, o Ticker herda os campos. Há verbete novo ("Pregão dominante na RV"). Na tela: aviso no Hoje, marca `†` no prêmio de volatilidade, métrica + aviso no Ticker. A fração é exibida com **piso** (49,97% não pode aparecer como "50%" sem a flag).
  4. Fechamento-a-fechamento, e não Yang-Zhang: a pergunta é "um movimento de preço domina a janela?". A decomposição abertura/intradiário do Yang-Zhang é outra questão (aberturas a ~0,50 em 26/10, ADR-034).
- **Medido em 19/11/2026:** **116 de 163** papéis `ok` sinalizados (115 por 26/10, 1 por 20/10). B3SA3 91,8% · BBAS3 88,0% · BOVA11 86,6% · MGLU3 82,3% · ITUB4 74,7% sinalizados; ABEV3 49,97% e PETR4 31,9% não; VALE3 14,8% (16/11). `screen_bundle` inteiro em 1,7 s.
- **Consequência:** nenhuma métrica gravada muda. Até a próxima rodada do `prepare`, o aviso fica em quase todo o universo; ele some sozinho quando 26/10 sai da janela de 30 pregões (início de dezembro).
- **Revisar em:** F5-C (se o aviso deve aparecer também na Série) e se o dono quiser estender o aviso à rv60/rank/z (janelas mais longas, que carregam o choque por mais tempo).

## ADR-036 — `prepare-watch` padrão, horário, com métricas incrementais

- **Data:** 23/11/2026 · **Decidido pelo dono** (pedido explícito).
- **Antes:** `prepare-watch` no profile `watch` (não subia no `compose up`), uma vez por dia às 21:30; e o `prepare` **não** calculava `metrics_*` — com o watch ligado, o bruto atualizava e a tela ficava no dia anterior até alguém rodar `b3o metrics --date`.
- **Decisão:**
  1. `prepare-watch` sem profile, `restart: unless-stopped`; roda **ao iniciar** e a cada `--interval` minutos (default 60, env `B3_WATCH_INTERVAL_MIN`). Um ciclo que levanta exceção é registrado e o laço segue.
  2. No watch, o ciclo **pula** quando: COTAHIST 304 **e** `ingest_state.sha256` = sha do zip **e** mesmo `model_version` **e** o último prepare sem falha de fonte **e** `metrics_underlying` cobre `last_session`. Medido: 0,2–0,3 s por ciclo pulado. Fonte com falha (rates/OI/earnings) força o ciclo completo na hora seguinte — é assim que o watch re-tenta.
  3. O `prepare` ganhou o estágio `metrics` (depois da liquidez): calcula **só** as sessões do lake posteriores à última em `metrics_underlying`, buscando a curva DI de sessões de recuperação que não a têm. Recusa com falha explícita (`metrics_missing` / `model_version_mismatch`) quando o histórico está vazio ou é de outro modelo — o backfill inteiro (~26 min) continua sendo `b3o metrics --backfill` manual, para não misturar modelos no rank (regra 6).
- **Medido no primeiro ciclo completo (23/11/2026):** COTAHIST de 2026 já trazia a sessão **2026-11-23** às 21:35 (o arquivo saiu com `Last-Modified` 00:23 GMT do dia 24) — "D-1" não é regra rígida; prepare inteiro 320 s, RSS pico 1.762 MiB, estágio metrics 48 s para 1 sessão (167 papéis, 11.014 séries).
- **Consequências:** o watch reconstrói o ano a cada arquivo novo (~5 min, ~1,7 GiB) com o `app` ligado na mesma máquina de 3,7 GiB. O `prepare` de um ano fechado (`--year`) não recalcula métricas daquele ano. O carimbo `b3o-session` do `index.html` é lido no lifespan do `app` (a tela usa `/api/health`, que é ao vivo).
- **Revisar em:** 30 dias de uso (RAM do watch concorrente com o app; intervalo).

## ADR-037 — F5-D: Serve 8443 only-tailnet, allowlist por ambiente e ícone iOS

- **Data:** 2026-11-24 · **Status:** ratificada pelo dono (Android confirmado) · **Custo de reverter:** baixo (exposição + metadados; nenhuma fórmula)
- **Contexto:** a spec D12 escolhe `tailscale serve`, mas este host já usa a 443 com **Funnel público** para outro projeto (`realestate` → `127.0.0.1:8080`). O b3o tem leitura sem autenticação; publicá-lo por Funnel ampliaria o painel para a internet. Além disso, o `TransportSecuritySettings` do MCP só aceitava hosts locais e devolvia **421** para o hostname `*.ts.net`. O PWA também ainda não tinha o `apple-touch-icon` de 180 px exigido pelo iOS.
- **Decisão:**
  1. O b3o roda em `127.0.0.1:8083` e é publicado por `tailscale serve --bg --https=8443 http://127.0.0.1:8083`. A Serve **coexiste** com o Funnel: `tailscale serve status` mostra `8443 (tailnet only)` para o b3o e `443 (Funnel on)` para o `realestate`. A 443 não foi alterada; **nunca** usar Funnel para o b3o sem decisão do dono.
  2. `B3_MCP_ALLOWED_HOSTS` é uma lista separada por vírgulas, lida por `b3o.api.app._mcp_allowed_hosts()` e acrescentada aos defaults locais. O `.env` fica fora do git e informa o hostname com e sem porta (`host,host:*`). Nenhum hostname de deploy fica no código; Host não listado continua **421**.
  3. O gerador de ícones passa a produzir `apple-touch-icon.png` **180×180** com o mesmo desenho grafite + agulha. `index.html` ganha `apple-touch-icon` e os três metadados iOS; o ícone entra no precache. Manifest, nome e `standalone` não mudam.
  4. Nenhuma métrica, fórmula, SQL, journal ou `model_version` muda. O app segue `model_version 2`.
- **Evidência (24/11/2026):** HTTPS 200; `/api/health` local = HTTPS (`2026-11-23`, `age_sessions 0`, `model_version 2`); `mcp_smoke` **53/53** local e HTTPS; `structure_smoke` **93/93** local e HTTPS; Host `nao-autorizado.example` → **421 Invalid Host header**; PWA com 1 registro, controller ativo, precache + `b3o-api` (6 entradas, sonda fora do cache); offline com servidor parado serviu o shell, banner “sem rede — última sessão 2026-11-23” e carimbo “offline” sem `D-n`; retorno online com 289 linhas e zero erros de console. `data/` inalterado (202 arquivos, SHA-256/tamanho/mtime).
- **Consequência:** a URL pronta é `https://desktop-vlp5tqv.tail5745cb.ts.net:8443`. O dono confirmou em 24/11/2026 que o **Android está instalado e funcionando**, incluindo o ciclo offline/online. As capturas não foram anexadas, mas a confirmação explícita fecha F5.9 e a aceitação de celular no `PLAN.md`.
- **Revisar em:** confirmação da instalação no celular ou mudança do hostname/porta da tailnet.

## ADR-038 — F5-E: liquidez como descoberta descritiva, não ranking preditivo

- **Data:** 2026-11-24 · **Status:** provisória · **Custo de reverter:** baixo (uma consulta read-only e um bloco de UI)
- **Contexto:** a busca de papel exige saber o ticker. O dono pediu um ponto de partida por liquidez no Hoje, sem transformar volume/IV/VRP em recomendação. O `screen` já tinha contagens de séries líquidas; o top de séries por volume ainda não existava.
- **Decisão:**
  1. O bloco **Liquidez** fica abaixo do aviso de pregão dominante e acima de “Com opções”. A aba **Papéis** ordena no cliente `n_liquid_series DESC`, `n_expiries DESC`, `n_series DESC`, `ticker ASC`, mostra top 10 e “Ver todos”. É apresentação dos campos do `screen`, não número novo.
  2. `GET /api/liquid?date=&limit=` nasce na mesma `QueryService`, read-only. Filtra `metrics_series.is_liquid` gravado (§6.9), resolve opção→papel pelo ISIN e ordena por volume financeiro do COTAHIST DESC, `trades DESC`, `ticker ASC`. `volume_brl = volume / 100` (FATCOT já aplicado); bid/ask/spread seguem o `chain`.
  3. A aba **Séries mais negociadas** consome o top 20 do endpoint e abre `/s/{ticker}/{maturity}`. `meta.total` é contado antes do corte; `limit` usa o teto canônico de 60 e o envelope mantém o teto de 200 KB.
  4. Nenhuma métrica é gravada ou recalculada; `model_version` continua 2. Não há tool MCP nova nesta onda, preservando o catálogo/smoke de sete tools.
- **Por quê:** líquidez responde “o que consigo negociar hoje?” sem alegar retorno ou vantagem. A ordem é declarada, reversível e auditável; o Python continua dono do número.
- **Consequência:** a nota “ordenado por liquidez; não é recomendação” permanece visível. Nada de “melhores”, score, estrela, caro/barato ou acerto. Carteira/Diário continuam placeholders até F6.
- **Revisar em:** se o dono quiser filtro por papel, contrato MCP ou ordenação por volume também no card de papéis.

## ADR-039 — F5-F: escala tipográfica desktop sem tocar no mobile

- **Data:** 2026-11-24 · **Status:** superada pela ADR-043 · **Custo de reverter:** baixo (dois blocos CSS + documento de direção)
- **Contexto:** a base de 13,5 px e os rótulos de 11 px funcionam no celular, mas ficam pequenos no monitor a 100%. O dono pediu legibilidade desktop sem zoom e sem alterar o mobile.
- **Decisão:**
  1. Um bloco `@media (min-width: 1024px)` em `styles.css`/`styles-view.css` eleva a base para **15 px**, título de tela para **32 px**, rótulos/notas para **12 px**, valores para **18/24 px**, tabela para **12,5/12 px**, cadeia para **13/12 px**, eixos/legendas para **11 px**, busca para **12,5/11,5 px**, builder para **12/13 px** e modal para **15/20 px**.
  2. O corte < 1024 px não recebe nenhuma sobrescrita: tamanhos e alvos de toque continuam idênticos. Não usar `zoom`, `transform: scale` ou aumento de espaço vertical.
  3. `docs/direcao.md` registra a escala desktop. Cor, matiz, raio, espaçamento e hierarquia não mudam.
- **Por quê:** melhorar leitura sem redesenhar; media query mantém o comportamento mobile já validado e torna a exceção auditável.
- **Consequência:** nenhum componente, número, dado ou `model_version` muda. A validação compara computed styles antes/depois em 412, 1280 e 1440 px.
- **Revisar em:** após uma semana de uso no monitor ou se o dono preferir outra densidade.

## ADR-043 — F8: revisão aprovada da tipografia desktop com tokens Tailwind

- **Data:** 2026-11-24 · **Status:** ratificada pelo dono · **Custo de reverter:** baixo (tokens + utilitários)
- **Contexto:** o dono considerou o texto desktop pequeno. A escala do ADR-039 (base 15, título 32, rótulos 12) fica substituída; o mobile < 1024 px não muda. A revisão também vale para os primitives shadcn da F8, que não podem herdar `text-sm`.
- **Decisão:**
  1. `@theme` centraliza a nova escala em px: corpo 16, título de tela 36, título de bloco 16, lede 15, rótulos/notas 13, métrica 20, herói 28, tabela 14/13, cadeia/detalhe 14/13, gráfico 12, busca 14/12,5, builder 13/14 e modal 16/22.
  2. Line-heights: corpo 1,5; tabela 1,4; títulos 1,15. A aplicação desktop usa exclusivamente utilitários `lg:`; os blocos `@media (min-width: 1024px)` de tipografia foram removidos.
  3. Button, Input, Select, Table e Dialog gerados pelo shadcn usam os mesmos tokens. Sans de sistema e mono tabular continuam; hierarquia por tamanho e cor, sem peso extra, caixa alta ou tracking.
  4. Nenhum `zoom`, `transform: scale` ou tamanho arbitrário espalhado. A validação é feita em 1280, 1440 e 412 px, incluindo overflow, truncamento, console e alvos de toque.
- **Por quê:** atende ao pedido explícito de legibilidade a 100% sem redesenhar a interface e move a escala para um contrato único, reutilizável pela F8.
- **Consequência:** o ADR-039 fica superado. `docs/direcao.md` registra a revisão aprovada e o relatório da F8 guarda a evidência. Nenhum número, fórmula, dado ou `model_version` muda.
- **Revisar em:** depois de uma semana de uso no monitor ou se o dono pedir outra densidade.

## ADR-040 — F6: journal append-only por eventos e escritas com token

- **Data:** 2026-11-24 · **Status:** **superada pela ADR-041** · **Custo de reverter:** médio (schema novo e API de escrita)
- **Contexto:** a spec §14 pede `position`/`position_leg`, abertura/fechamento só pela app e marcação EOD. O projeto já declarava `journal.db` append-only; atualizar `status`/`closed_at` na linha da posição contradiria essa regra.
- **Decisão:**
  1. `journal.py` é o único repositório SQLite. Abertura insere `position`, `position_leg`, evento `open` e `prediction` opcional; fechamento insere somente evento `close`. Status e sessão de fechamento são derivados do evento. Triggers bloqueiam `UPDATE`/`DELETE` nas quatro tabelas.
  2. GET não cria `journal.db`; a primeira escrita cria schema/triggers. Caminho default `<B3_DATA_DIR>/journal.db`, override `B3_JOURNAL_PATH`.
  3. `POST /api/positions*` exige `X-App-Token` igual a `APP_TOKEN`; sem token no servidor → `503 app_token_missing`, token inválido → `401 unauthorized`. Leitura fica liberada na tailnet. O token do PWA fica no `localStorage`.
  4. `kind` é derivado das pernas; `quantity` é em ações. Preço/strike/IV/delta de entrada vêm do lake. O journal consolida opção como `call`/`put`; a API devolve `type: option` + `option_side`.
  5. Marcação, P&L, gregas, breakevens e flags são calculados na `QueryService`/funções puras. Marca ou grega ausente → agregado `null` + flag, nunca parcial silencioso. `model_version` continua 2.
  6. A tool MCP `positions` é read-only e compartilha o payload HTTP. Não existe tool de escrita.
- **Limite declarado:** ex-dividendo futuro não existe no COTAHIST; `event_in_window` cobre vencimento/evento conhecido na janela, sem inventar data futura.
- **Consequência:** F6 persiste exposição sem quebrar a regra de uma camada de consulta do lake. A reconciliação com duas posições reais da corretora continua sendo prova do dono.
- **Revisar em:** F7 (avaliação da previsão sem UPDATE, provavelmente evento de avaliação) ou se o dono quiser múltiplos usuários.

## ADR-041 — F6: journal PostgreSQL, Alembic e volume nomeado

- **Data:** 2026-11-24 · **Status:** provisória · **Custo de reverter:** médio (dump/restore e API de escrita)
- **Contexto:** o SQLite do journal recebeu `disk I/O error` no bind virtiofs do Windows. O arquivo oficial `data/journal.db` nunca existiu; portanto não há dado para migrar. O lago analítico continua Parquet/DuckDB e não muda.
- **Decisão:**
  1. O journal operacional usa **PostgreSQL + SQLAlchemy Core + Alembic**. `backend/migrations/versions/0001_f6_initial.py` é a única migration inicial; nenhuma rota cria schema. `app` e `dev` executam `alembic upgrade head` antes do uvicorn.
  2. `DATABASE_URL` aponta para o serviço `db` em `app`, `dev` e `test`. O banco não publica porta no host. O volume nomeado `b3o-postgres` é montado em `/var/lib/postgresql` (layout PostgreSQL 18+); `data/` continua só com lake/raw.
  3. Abertura e fechamento continuam transacionais e append-only, com `SELECT ... FOR UPDATE` e índices únicos parciais para no máximo um evento `open` e um `close` por posição. Triggers bloqueiam UPDATE/DELETE/TRUNCATE nas quatro tabelas.
  4. GET não cria schema nem posição. Sem schema migrado, a falha é `storage_error` explícito; com schema vazio, devolve lista vazia e totais zero. Escritas seguem exigindo `X-App-Token`.
  5. UI e smokes usam schema PostgreSQL temporário com `search_path` próprio (ou banco descartável), nunca o schema oficial. O script de smoke não aceita caminho de arquivo e não apaga banco/volume.
  6. Volume não é backup. A cópia operacional é `pg_dump` do banco (formato custom, sem senha no comando versionado) com retenção fora do volume e restauração periódica em banco descartável. A automação/retenção do dump fica pendente até o dono escolher o destino; não se afirma backup executado.
- **Por quê:** PostgreSQL no volume nomeado evita o bind virtiofs, oferece lock transacional real para o fechamento concorrente e mantém a separação entre dado operacional e lago analítico.
- **Consequência:** `APP_TOKEN` continua só no `.env`; logs e documentação nunca o revelam. A migration inicial não precisa migrar SQLite. `model_version` continua inalterado.
- **Revisar em:** F7 (avaliação de previsão por evento) ou quando houver destino de backup/múltiplos usuários.

## ADR-042 — F7: decisão e avaliação como eventos append-only

- **Data:** 2026-11-24 · **Status:** provisória · **Custo de reverter:** médio (schema/API novos)
- **Contexto:** a spec §6.12 pede previsão avaliável, e o prompt F7 exige decisões sem posição,
  avaliação no lote EOD e estado corrente sem UPDATE. A migration F6 já é imutável.
- **Decisão:**
  1. `decision` é o próprio evento append-only da decisão. `prediction` continua semente imutável;
     `status`/`observed` legados ficam `pending`/`null`. `prediction_evaluation` guarda observado,
     status e motivo de `void`; a leitura deriva o evento mais recente.
  2. `0002_f7_journal` acrescenta `decision_id` e o `CHECK` de um pai; `0003_f7_prediction_parent`
     torna `prediction.position_id` nullable. A abertura F6 espelha uma decisão `entry` vinculada,
     pois a previsão de posição também entra na calibração.
  3. Idempotência da decisão por `client_decision_id` + fingerprint; avaliação por índice único
     `(prediction_id, session)` e lock. Triggers bloqueiam UPDATE/DELETE/TRUNCATE nas seis tabelas.
  4. O lote usa o primeiro pregão real posterior a `evaluate_on`. Métrica ausente vira `void` com
     motivo; fechar posição não cancela previsão. `prepare-watch` aplica Alembic e roda o lote após
     métricas verdes.
  5. Calibração pessoal agrega por métrica + horizonte, com `n`, `hit`, `miss`, `void` e taxa sobre
     `hit + miss`. Não compara com o F1b, não ranqueia e não recomenda (ADR-023/024).
- **Por quê:** preserva a história auditável e permite medir as afirmações do dono sem fabricar
  desfecho ou transformar o produto em sinal.
- **Consequência:** a aceitação F7 depende de uso real (30 dias e ≥ 10 previsões avaliadas), não da
  implementação. `model_version` continua 2.
- **Revisar em:** aceitação de uso real ou se o dono quiser múltiplos usuários.

## ADR-044 — F8: migração shadcn/Tailwind em paralelo com F6/F7 pendentes

- **Data:** 2026-11-24 · **Status:** ratificada pelo dono · **Custo de reverter:** médio (migração de UI)
- **Contexto:** o PLAN declara F8 dependente de F6 e F7, mas as duas fases estão tecnicamente
  implementadas e aguardam aceitação de uso real: duas reconciliações de corretora e 30 sessões de
  diário com 10 previsões. Em 24/11/2026 o dono autorizou explicitamente migrar F8.2/F8.3 em paralelo,
  sem esperar essa aceitação longitudinal.
- **Decisão:**
  1. F8.2/F8.3 podem avançar agora como exceção à dependência do PLAN. F6 e F7 continuam
     **implementação validada, aceitação pendente**; nenhum checkbox de uso é marcado.
  2. A migração é somente de interface: primitives shadcn + utilitários Tailwind. Contratos HTTP,
     cálculos, dados, gráficos SVG, `model_version`, journal e regras offline/`NetworkOnly` não mudam.
  3. Preservar acessibilidade e comportamento já validado: foco, trap, Escape, retorno de foco,
     estados busy, 401/409, rascunho, alvos ≥ 44 px e viewports 412/1280/1440.
  4. Entregar em pacotes separados (F8.2 e F8.3), com regressão técnica e navegador real antes de
     marcar qualquer aceitação F8.
- **Por quê:** separa a dívida visual da aceitação longitudinal do produto e permite melhorar a
  interface sem fabricar uso real nem reabrir o sinal F1b.
- **Consequência:** o PLAN registra a exceção e o progresso real. F8 só será aceita quando seus quatro
  critérios próprios passarem; F6/F7 permanecem independentes.
- **Revisar em:** conclusão de F8.2/F8.3 ou quando F6/F7 forem aceitas.

## ADR-007 — Validador: fatal é estrutural; linha torta se pula e se conta

- **Data:** 2026-11-22 · **Status:** provisória · **Custo de reverter:** baixo
- **Contexto:** o contrato da Onda A definia `ok = … and not bad_width and not bad_numeric`, mas o COTAHIST 2026 real tem exatamente **1 linha de 246 bytes** (linha 2.087.780; `FR0T5L`, mercado 017: `corp_name` em UTF-8 — `Â` — dentro do arquivo latin-1; todos os offsets posteriores deslocados). Com o `ok` estrito, o `prepare` reprovaria para sempre num arquivo perfeitamente utilizável.
- **Decisão:** `ok` = só condições estruturais (header, contagem do trailer, zip ilegível). Problema por linha (largura/numérico/data/tipreg) é **registrado, pulado na ingestão e contado**; contagens expostas no `health`. A linha de mercado não-ingerido (017) nem chega ao lake por causa do filtro de mercados. `errors` fica reservado a I/O/zip.
  **Precisão medida na revisão do F0 (22/11/2026):** o `parse_line` **levanta** em linha de largura errada, e `iter_cotahist` só a ignora quando o campo de mercado (`l[24:27]`) está inteiro e fora dos mercados ingeridos — é o caso da linha de 246 bytes (017). Uma linha torta em mercado **ingerido** aborta o `prepare` de propósito: é corrupção de cotação real, não linha de mercado descartado. Não há, em 2024/2025/2026, nenhuma linha assim (as três passadas do validador dão 1 / 0 / 0 de largura).
- **Por quê:** spec §11 ("rejeitar linha torta contando, não silenciando") + P-E; o critério "nenhuma linha de largura errada passa" refere-se a **entrar no lake**, não a abortar o arquivo.
- **Consequência:** o `prepare` não morre por linha torta; em contrapartida, o `health` precisa mostrar as contagens de linhas puladas (senão vira zero silencioso disfarçado).
- **Revisar em:** fim do F0 (auditoria de dado).

## ADR-006 — Backfill começa por 2026

- **Data:** 2026-11-22 · **Status:** provisória · **Custo de reverter:** barato
- **Contexto:** a spec pede backfill de 2024–2026 (A5) e o plano exige validação no dado real de 2026.
- **Decisão:** primeiro 2026 sozinho, ponta a ponta, até os critérios do F0 passarem; só então baixar 2024 e 2025, em ordem decrescente. 2026 é reconstruído inteiro a cada `prepare`.
- **Por quê:** 2024/2025 são arquivos fechados e imutáveis — não ensinam nada sobre o parser que 2026 não ensine, e triplicam o tempo de cada iteração.
- **Consequência:** o `health` mostra as três partições separadamente; "faltando 2024" não é erro.
- **Revisar em:** F1b (o backtest precisa das três).

---

## Decisões pré-autorizadas (defaults de fábrica)

Já valem sem nova entrada no log. Se a execução precisar de uma delas, apenas **use** — e cite o número na mensagem de commit ou no relatório.

| # | Situação | Default |
|---|---|---|
| P-A | Onde mora o dado derivado | `data/lake/<tabela>/year=YYYY/*.parquet`; `model=vN` só depois do F1 |
| P-B | Formato do `config.yaml` | chaves planas, nomes iguais aos campos do código; segredo nunca no YAML (vai em `.env`) |
| P-C | Data de referência | a **última** do arquivo; nunca `date.today()` |
| P-D | Fuso | `America/Sao_Paulo`; datas internas são `date`, borda ISO com offset |
| P-E | Erro que não é bug | fonte indisponível → `null` + flag + entrada no `health`, código `source_unavailable`, nunca exceção que mata o `prepare` |
| P-F | Log | `logging` padrão em JSON uma linha por evento, nível por `LOG_LEVEL`; sem `structlog` |
| P-G | CLI | `typer`; todo comando aceita `--date` e imprime resumo de uma tela; exit ≠ 0 em falha |
| P-H | Teste | `pytest` sem plugin exótico; fixture com recorte real do COTAHIST (10 linhas, arquivo pequeno versionado) além do arquivo grande |
| P-I | Parser | streaming linha a linha, `latin-1`, largura 245, `int64` em centavos; rejeitar linha torta contando, não silenciando |
| P-J | Validação externa falhou (brapi fora, rate limit) | registrar em `decisoes.md` e seguir com a validação interna (paridade call E × put E), que é a principal |
| P-K | Universo < 8 papéis | aceitar o produto como painel de poucos papéis (risco já previsto no plano); **não** afrouxar o corte de liquidez |
| P-L | Sinal do F1b fraco | parar no portão, escrever `out/backtest.md` e a leitura em `decisoes.md`; **não** otimizar limiar no mesmo dado |
| P-M | Curva DI indisponível | fallback em cascata, `rate_source` gravado e exibido; não bloquear |
| P-N | OI indisponível | `oi = null` + `oi_unavailable`; `days_to_liquidate = null` |
| P-O | Dependência nova | só se a alternativa for > 50 linhas de código próprio; registrar ADR curto |
| P-R | Nome de campo | inglês com unidade (`iv_pct`); nunca abreviação obscura |
| P-S | Commit | um commit por pacote de trabalho, mensagem `tipo(escopo): resultado`; sem push (não há remote) |
| P-T | Arquivo de saída | `out/` (ignorado pelo git), sempre Markdown com data no nome quando for relatório (`out/backtest-2026-11-22.md`) |

## Quando **parar** e perguntar

Só estas quatro coisas interrompem a execução autônoma:

1. algo exige **dinheiro, conta, credencial ou contrato** (ex.: brapi Pro, certificado, domínio);
2. o critério de uma fase **falha e a correção muda a spec** (fórmula, convenção de tempo, schema publicado);
3. o dado não existe na fonte depois de todos os fallbacks previstos (ex.: OI **e** curva DI indisponíveis no mesmo dia);
4. decisão que apaga ou reescreve trabalho do dono (docs de planejamento, direção visual, mockups).

Em qualquer outro caso: adote o default, registre, siga.

## Pauta de revisão

| Quando | O que revisar |
|---|---|
| Fim do F0 | ADR-002/003/005/006 + relatório de liquidez (define o universo real) |
| Fim do F1b | P-L e o resultado do portão: o sinal segue? |
| Fim do F3 | ADR-004 (SDK `mcp`), ADR-005 (camadas), formato das respostas |
| Antes do F5.0 | ADR-003 (volumes do frontend) e a direção visual, se a primeira tela pedir ajuste · **Node**: resolvido em 22/11/2026 — `node:26-slim` (ADR-008) |
| 30 dias de uso | todas as provisórias que sobrarem |

## ADR-045 — Escritas abertas: `X-App-Token` opcional

- **Data:** 2026-11-24 · **Status:** ratificada pelo dono · **Custo de reverter:** baixo (descomentar `APP_TOKEN` no `.env` e recriar o `app`)
- **Contexto:** o pedido de token ("Liberar escritas") era atrito sem ganho no arranjo atual: o `app` só escuta em `127.0.0.1` e a tailnet expõe a 8443 **só para a tailnet** (`tailscale serve`), cujo único usuário é o dono. O dono decidiu controlar o acesso pela rede por enquanto.
- **Decisão:**
  1. `APP_TOKEN` vazio ou ausente = escritas (`POST /api/journal`, `/api/positions*`) **abertas**. Com `APP_TOKEN` definido, o comportamento da ADR-040 volta inteiro (`401 unauthorized` sem o cabeçalho certo). O `503 app_token_missing` deixa de existir.
  2. `GET /api/health` publica `writes_require_token` (só no HTTP; não é dado do lake, não entra na tool MCP). O PWA esconde o `TokenGate` e o "Trocar token" quando é `false`; se o servidor responder 401, o pedido de token volta.
  3. A porta padrão do host no compose passa de 8080 para **8083**: a 8080 deste host é o alvo do **Funnel público** (443) do `realestate`. Sem o `.env`, o b3o subiria na 8080 e, com o outro projeto parado, ficaria na internet com escrita aberta.
- **Risco aceito:** qualquer coisa que alcance a porta do `app` (aparelho na tailnet, processo local) grava no journal append-only, sem desfazer. Nunca apontar `tailscale funnel` para o b3o enquanto esta ADR valer.
- **Revisar em:** novo usuário/aparelho na tailnet, deploy público ou identidade pelo cabeçalho `Tailscale-User-Login`.

## ADR-046 — F8: o que fica em CSS global depois da migração Tailwind

- **Data:** 2026-11-24 · **Status:** ratificada pelo dono em 25/11/2026, após avaliação manual da app 8092 · **Custo de reverter:** baixo (CSS de exceção isolado)
- **Contexto:** o critério F8 pedia "CSS global só para tokens e base". Depois da F8.3, `styles-view.css` ainda tinha 1.097 linhas (cartões de posição, formulários, Diário, TokenGate e utilitários compartilhados `.note`/`.quiet`/`.num`/`.block-*`). A migração final levou tudo o que é layout, espaço, tipografia e cor de componente para utilitários; uma parte não é razoável em utilitário sem virar CSS escrito dentro de `className`.
- **Decisão:**
  1. `styles.css` (110 linhas) = `@import "tailwindcss"`, tokens `@theme`, variáveis da paleta e `@layer base` só com seletores de elemento (`*`, `html/body`, `a`, `button`, `main`). Nenhuma classe de componente.
  2. `styles-view.css` (390 linhas, `@layer components`) guarda **somente** as exceções, cada uma com motivo:
     - gráficos SVG `.chart*` — `stroke`, `stroke-dasharray`, `vector-effect: non-scaling-stroke`, `fill`, tooltip ancorado com media query própria;
     - régua/agulha `.ruler*` — o triângulo da agulha é `::after` com bordas;
     - tabelas `.table-wrap`, `.table-wrap--scroll`, `.screen-table` — primeira coluna e cabeçalho sticky sobre `border-collapse: separate`, com `z-index` cruzado (cabeçalho 2, canto 4, corpo 1);
     - `.liquidity-table` — hover e foco em `tbody tr`/`td` descendentes;
     - `.position-flags` — separador `" · "` em `::after` entre irmãos.
  3. Classes compartilhadas viraram constantes em `frontend/src/lib/classes.ts`, com o valor **efetivo** do legado (as duas folhas somadas, a última vencendo); contexto que zera margem usa a variante `*Base`. Variantes `lg:` continuam no elemento.
  4. Dependência implícita por seletor (`[.position-card_&]:mb-[12px]` no `MetricGrid`) virou prop explícita (`inCard`).
- **Por quê:** essas regras dependem de seletor estrutural, pseudo-elemento ou propriedade SVG; escrevê-las como `[&_tbody_tr:hover_td]:…` esconderia o mesmo CSS num atributo mais difícil de ler e revisar.
- **Consequência:** o critério F8 passa a ler "Tailwind é a camada principal de layout/espaçamento/tipografia; CSS global só para tokens, base e as exceções da ADR-046". Classe nova em `styles-view.css` precisa caber numa dessas categorias. A equivalência foi sustentada pela regressão técnica da F8.3 e pela avaliação manual do dono na 8092, aprovada em 25/11/2026; o fecho não exigiu nem executou nova comparação pixel a pixel. A referência canônica da migração continua sendo `57f5f84` (relatório F8).
- **Revisar em:** se o Tailwind ganhar utilitário para `vector-effect`/sticky cruzado, ou se um novo gráfico entrar.

## ADR-047 — F0–F8 construídos; F6/F7 aceitam só no uso real

- **Data:** 2026-11-24 · **Status:** ratificada pelo dono e reconciliada com a aceitação da F8 em 25/11/2026 · **Custo de reverter:** nenhum (é estado, não mudança)
- **Contexto:** F0–F5 e F8 estão aceitas; F6 e F7 têm implementação validada (smokes, navegador, migrations, lote de avaliação), mas os critérios restantes exigem uso: P&L conferido com a corretora em 2 posições reais (F6) e 30 sessões de pregão consecutivas com decisão real + ≥ 10 previsões avaliadas automaticamente (F7). O dono ainda não opera opções. A F9 é um novo pedido de apresentação, continua planejada e não faz parte deste fecho.
- **Decisão:**
  1. A construção de **F0–F8 está concluída**. Nenhuma funcionalidade nova, fórmula, contrato, dado ou `model_version` (segue 2) muda para "fechar" F6/F7. A F9 permanece planejada, sem checklist de aceitação marcado.
  2. F6 e F7 ficam no estado **"implementação validada, aceitação no uso real"**. A contagem começa quando o dono registrar a primeira posição/decisão no journal oficial (8083).
  3. O que conta como aceitação **não muda**: F6 = P&L batendo com o extrato da corretora em 2 posições; F7 = 30 sessões de pregão consecutivas com decisão real, sem lacuna, e ≥ 10 previsões distintas avaliadas pelo lote. Smokes e schemas descartáveis não contam.
  4. Defeito encontrado durante o uso entra como correção pontual (com o mesmo rito de validação), não reabre a construção.
- **Por quê:** separar "pronto para usar" de "provado no uso" evita marcar checkbox com dado fabricado e evita inventar trabalho de construção enquanto a prova depende do calendário.
- **Consequência:** `PLAN.md` → "Retomar em" = começar a usar F6/F7 (decisão diária no Diário + 2 posições reais para reconciliar), com a F9 preservada como trabalho planejado. Revisão das ADRs provisórias na pauta "30 dias de uso".
- **Revisar em:** primeira posição real aberta, ou 30 sessões depois da primeira decisão.

## ADR-048 — tipografia global +40% com fator central

- **Data:** 2026-11-25 · **Status:** provisória — aplicada e aguardando avaliação final do dono · **Custo de reverter:** baixo (uma variável e os `calc()` de tipografia)
- **Contexto:** o dono pediu aumento de fonte em todo o PWA. Depois da primeira rodada de +20%, esclareceu que queria **40% acima do original**. O projeto fixa tamanhos em px nos componentes, tokens desktop, gráficos e tabelas; mudar apenas o `body` ou o `rem` raiz não atinge toda a interface e ampliaria espaçamento por engano.
- **Decisão:**
  1. `--font-scale: 1.4` em `:root` é a única fonte da escala. Mobile, desktop, componentes, gráficos, régua, tabelas, modais e forms usam `calc(<base>px * var(--font-scale))`.
  2. Os tokens `--text-*` de `@theme` também usam o fator; `--text-xs` é sobrescrito para que a exceção do primitive Button não fique menor. O `line-height` fixo de 20 px da tabela de liquidez acompanha a fonte.
  3. Espaço, raio, ícones, larguras e geometria dos gráficos não escalam. Não usar `zoom`, `transform: scale` nem aumentar o `rem` raiz.
  4. `docs/direcao.md` registra os novos valores: corpo mobile 18,9 px, corpo desktop 22,4 px, título desktop 50,4 px e gráfico desktop 16,8 px.
- **Validação:** `npm run check` e cobertura 26/63/45 verdes; duas builds limpas com 10 arquivos idênticos; 15 capturas de rota e 24 estados interativos em 412/1280/1440 px, zero overflow horizontal do documento e zero erro de console. `data/`, API, fórmulas e `model_version` (2) não mudaram.
- **Por quê:** um fator único atende ao pedido e permite ajustar a densidade depois sem procurar tamanhos espalhados.
- **Consequência:** nenhum número exibido ou contrato muda. A aprovação visual final continua com o dono; se pedir outro valor, altera-se somente `--font-scale` e atualizam-se os valores documentados.
- **Revisar em:** retorno do dono sobre a legibilidade em uso real.

---

## ADR-049 — F9: apresentação Expert × Leigo com persistência local

- **Data:** 2026-11-25 · **Status:** provisória — implementada; validação final e ratificação do dono pendentes · **Custo de reverter:** baixo (contexto/dicionário/seletor)
- **Contexto:** o dono pediu um perfil global de linguagem no PWA. A tradução não pode mudar números, campos, fórmulas, ordem, API, journal ou `model_version`; a ficha completa também não pode ser duplicada no frontend.
- **Decisão:**
  1. `LanguageProvider` em `frontend/src/lib/language.tsx`, acima do `AppShell`, com chave `b3o:language` e valores exatos `expert`/`leigo`; ausente, inválido, corrompido ou storage bloqueado cai para **Expert**.
  2. `frontend/src/lib/presentation.ts` é o único dicionário de apresentação: rótulo Expert, rótulo Leigo, ajuda curta, variantes nomeadas e `glossaryKey` opcional. Não há `if (mode === 'leigo')` espalhado pelas rotas.
  3. `LanguageToggle` usa o `ToggleGroup` já validado, seleção única, ignora valor vazio, fica no header e não invalida/refaz queries.
  4. `Metric`/`GlossaryMetric`/`MetricModal` recebem chave semântica opcional e retraterocompatível; o slug continua vindo de `metricKeys.ts`, nunca do rótulo visível. `HelpTip` e `InfoTip` resolvem ajuda pelo dicionário sem ganhar lógica de perfil.
  5. Gráficos recebem textos já resolvidos; legendas internas vêm do dicionário sem mudar geometria, eixos, pontos ou cálculo.
- **Por quê:** atende ao pedido de leitura mais simples sem criar segunda fonte de verdade ou acoplar apresentação a dado. A persistência é por aparelho, sem conta, backend ou sincronização.
- **Consequência:** nenhum número, unidade, payload, rota, journal ou `model_version` muda; segue **2**. A F9 não retoma o sinal F1b nem marca F6/F7 como aceitas. A ratificação do dono continua pendente.
- **Revisar em:** primeiro uso real dos dois perfis ou se o dono pedir sincronização entre aparelhos.

## ADR-050 — gráfico do papel e eixo de pregão no gráfico da série

- **Data:** 2026-11-25 · **Status:** provisória — implementada a pedido do dono, salvo ratificação · **Custo de reverter:** baixo (rota de leitura + componente)
- **Contexto:** o dono perguntou se fazia sentido ter gráfico de cotação da opção e do papel. Medição no lake de 2026 (vencimentos já expirados): a mediana de pregões com negócio por série é 10–14 (PETR4, VALE3, BBAS3, BOVA11, MGLU3); os 20 contratos de maior volume por papel negociam em 56% (BBAS3) a 96% (VALE3) dos pregões; 51.463 de 224.567 séries de 2026 (23%) trocam de `leg_id` no meio da vida. O gráfico da série existente usava o índice do ponto como eixo e ligava pernas diferentes.
- **Decisão:**
  1. `GET /api/t/{t}/prices` (só HTTP, mesma `QueryService`): fechamento `010` nas últimas `days` sessões **do calendário do lake** (sessão sem negócio = `null`, não some). Desdobramento/grupamento do B2 aplicado às barras anteriores ao evento (mesma regra da RV); **provento não é descontado** — o preço mostrado é o negociado, e a data ex vira marca.
  2. Marcas: `dividend`/`scale`/`indeterminate` (B2), `earnings` (CVM) e `gap` = abertura ≥ 40% acima/abaixo do fechamento anterior, sem evento do B2 no dia, com piso de R$ 1 e negócio na sessão anterior. O pregão dominante da RV (`rv_shock_date`) é marcado pela tela a partir do `summary`.
  3. Papel sem nenhuma opção do ISIN na janela sai com `no_event_coverage`: o B2 não enxerga desdobramento dele (BKNG34 06/04/2026, razão 0,039, é exatamente esse caso).
  4. Série: cada ponto ganha `session_index` (posição no calendário do lake desde o 1º ponto), `leg_id` e `strike_brl` da data. A tela usa o pregão como eixo, tracejado nas lacunas, **quebra a linha** na troca de perna e marca a troca.
  5. Sem candle, média móvel ou indicador técnico: o painel é descritivo (ADR-023/024).
- **Por quê:** contexto visual do que a tela já mostra (choque de 26/10, proventos, resultados) sem número novo; a escala é aplicada porque sem ela SBSP3 mostraria queda de 80% em 29/04/2026 que não aconteceu.
- **Consequência:** nenhuma fórmula muda; `model_version` segue **2**. Cada página de `prices` custa ~1,6 s (leituras pequenas do lake); a tela faz 5 páginas com `staleTime` de 10 min. Não há tool MCP `prices` nesta versão.
- **Revisar em:** se o dono quiser o preço ajustado por provento (retorno total) ou a série de preço no MCP.

## ADR-051 — P5/F10: put caixa sem controle público no OBM, ausência ratificada

- **Data:** 2026-11-26 · **Status:** ratificada pelo dono · **Custo de reverter:** baixo (uma decisão de ausência; nenhum número externo é fabricado e nenhuma fórmula, contrato, dado ou `model_version` muda)
- **Contexto:** decisão explícita do dono em 2026-11-26. A inspeção de DOM, ARIA, JavaScript público e teclado da UI pública do montador do OBM mostrou que não existe controle legítimo para montar uma put caixa de uma perna sozinha (e o montador público também não aceita perna de ação para a venda coberta — F10.1 alínea (d)). Obter as saídas exigiria artifício — manipular React, usar `qty=0`, criar perna sintética ou chamar `/api/v1` do OBM diretamente —, todos proibidos.
- **Decisão:**
  1. Aceitar a ausência explícita `no_public_single_leg_control` para a put caixa: a estrutura fica com `outputs: null`, motivo explícito e `external_output_valid=false`. O mecanismo P5 pode ser commitado nesse estado.
  2. A venda coberta permanece `unsupported_external` (montador público sem perna de ação), com o baseline bruto do `POST /api/structure`, sem spot sintético e sem tentativa de contorno.
  3. Esta decisão **não** marca P5/F10 como aceitos e **não** fecha nenhum critério do `PLAN.md`. A comparação futura (P6) não pode inventar número externo para essas duas estruturas: ausência registrada continua ausência.
  4. Continuam proibidos: manipular React, usar `qty=0`, criar perna sintética e chamar `/api/v1` do OBM diretamente. A guarda de sessão lê somente os dois endpoints públicos carregados pela página.
  5. A guarda de sessão do montador deve validar **positivamente** `classes[asset_class="Opções"].last_real_date` e `sources[source="b3_option_prices"].reference_date` contra a sessão do lake. A mera presença da data em fonte acessória, ou em outra classe/fonte, não é prova e não autoriza a captura.
  6. Breakevens e máximos do OBM podem vir da grade de payoff de passo 0,50 e são **metodologia externa**, não bug interno. No straddle observado: `net_cost` **379**, `max_loss` externo **-360** na grade contra **-379** analítico. Ambos são preservados, cada qual com sua origem (`be_source`/`max_source = grade_do_obm` ou `analitico`); a reconstrução da grade é conferida antes de comparar com o analítico, com tolerância de meia grade.
  7. O campo `spot` default **40** do OBM é parâmetro bruto da UI e não substitui o spot do lake em nenhum cálculo, preço ou normalização.
- **Por quê:** o produto não pode fabricar número externo para estruturas que a fonte pública não oferece — falha explícita (`null` + flag) vale mais que preenchimento artificial (P-N). A guarda positiva impede que uma data acessória disfarce sessão desatualizada. Registrar a origem `grade_do_obm` dos breakevens/máximos evita abrir bug interno para diferença que pertence à metodologia do site.
- **Consequência:** o mecanismo P5 pode ser commitado com a put caixa ausente e a venda coberta `unsupported_external`; a matriz do F10 fica com duas células externas vazias **por decisão do dono**, não por captura pendente. Nenhum checkbox do `PLAN.md` é marcado, o F10 não é concluído e `model_version` segue **2**. Não houve captura, navegador, rede externa, relatório final nem escrita em `data/`/`out/` nesta decisão.
- **Revisar em:** se o OBM passar a expor controle público legítimo para perna única (put caixa) ou perna de ação; ou quando a captura/comparação do F10 for autorizada.

## ADR-052 — gamma por R$1 de forward e modelo 3 com recálculo integral

- **Data:** 2026-11-26 · **Status:** correção e recálculo integral concluídos; gate de saúde e veredito F10 pendentes · **Custo de reverter:** médio (mudança de unidade de fórmula e `model_version` novo)
- **Contexto:** o P6-B foi fechado e commitado em `8b2a07c`; o output novo `data/out/benchmark-2026-11-25-p6b-stale.json` preserva a comparação feita com o lago em `model_version=2`. A comparação B3Lab com inputs idênticos expôs gamma interno 100× menor que o externo, e o agregador de estruturas do P5 herdou essa unidade errada.
- **Causa reproduzida:** `greeks_black76` recebe `F` em centavos e devolve gamma por centavo. `metrics/series.py` já convertia `theta_brl`/`vega_brl`/`rho` de centavos para reais dividindo por 100, mas deixava `gamma` cru; a API e o agregador de estruturas consumiam esse valor como se estivesse por R$1.
- **Evidência:**
  1. **32/32 séries B3Lab** com `gamma_externo / gamma_api = 100` dentro da tolerância `1e-9` do script de reprodução (`all_ratios_near_100=true`; razão mín. 99,99999999999999 e máx. 100,00000000000001). Evidência preservada em `data/bench/f10-gamma-repro-20261126-run5.json`.
  2. **PETRX449, 25/11:** `F = R$ 41,592692`, `K = R$ 40,41`, `t = 0,06746`, `DF = 0,990814`, `σ = 0,33737992`. Gamma da API **0,001012**; B3Lab **0,1012**; diferença finita independente **0,101164667**; `gamma_api × 100 = 0,1012`.
  3. **Straddle PETR4 do P5:** pernas `PETRA424` e `PETRM424`, quantidade 100, gamma bruto **0,000790** e **0,000779**. O agregado antigo é **0,156907**; com gamma por R$1 nas pernas, o agregado novo medido é **15,690665**.
  4. **Recálculo integral concluído em 26/11/2026:** `b3o metrics --backfill` terminou com **exit 0**; evidência em `data/out/f10-model3-backfill-20261126-run1.json`. Calendário de **725 sessões**, 2024-01-02 a 2026-11-25. `metrics_series` com **7.800.617 linhas** (2024 **2.093.270**, 2025 **2.618.212**, 2026 **3.089.135**) e `metrics_underlying` com **117.341 linhas** (2024 **40.488**, 2025 **39.569**, 2026 **37.284**). Todas as linhas com `model_version=3`, **zero NULL** e contagens pré/pós idênticas. Rank/percentil/z recalculados independentemente para PETR4, VALE3 e BBAS3 (janelas completas de 252 pontos, sem helper do projeto): **diferença máxima 0** contra o gravado. PETRX449, vencimento 2026-12-18: gamma **0,10116443874196744** na métrica e **0,101164** na API, contra **0,1012** do B3Lab (4 casas) e **0,001012** do campo antigo.
- **Decisão:**
  1. O gamma publicado é a **variação do delta por ação para cada R$1 de variação de `F`/forward**. A fronteira de métricas grava `gamma = greeks.gamma * 100.0`: converter a unidade de `F` de centavos para reais multiplica a segunda derivada por 100.
  2. `theta_brl`, `vega_brl` e `rho` continuam divididos por 100 na mesma fronteira, porque são valores em reais por ação; `theta_pct` é adimensional e não muda.
  3. A correção sobe `model_version` para **3** e o histórico derivado foi **recalculado integralmente** (evidência acima), como exige a regra de que rank/z não misturam modelos.
- **Por quê:** gamma é a segunda derivada em relação a `F`: mudar a escala da variável de centavos para reais inverte o fator em relação às gregas de preço. A reprodução externa e a diferença finita independente confirmam a unidade, sem ajustar fórmula para igualar um site.
- **Consequência:** o output P6-B `data/out/benchmark-2026-11-25-p6b-stale.json` e as estruturas P5 preservadas são retrato do **modelo 2**; o lago atual já é **modelo 3** após o backfill integral. Ainda assim o **F10 segue sem aceitação**: o gate de saúde está bloqueado — API e CLI em 2026-11-25, `model_version=3`, `ingest_model_version=3`, `model_version_mismatch=false`, `age_sessions=0`, mas `last_error=source_unavailable` por **ReadTimeout no BDI/OI** (`oi_unavailable=true`). O diagnóstico manual de 26/11 devolveu **407 bytes** com "Nenhum resultado" e hash `F3EA4924B4CFE1CB4F87DF7711E2903E962E18295456839B8AFE8B09D22A77C9`; isso não afirma que o BDI avançou para 26/11. Recapturas/lacunas **4A/4B/4C** e o **F10.6** permanecem pendentes. Nenhum checkbox da Aceitação F10 é marcado.
- **Revisar em:** quando o bloqueio externo do BDI/OI cessar e a comparação puder ser reexecutada sobre o lago modelo 3, com as recapturas/lacunas 4A/4B/4C fechadas e o F10.6 gerado.


## ADR-053 — campos `_30d` do papel levados a 30 dias úteis (modelo 4)

- **Data:** 2026-11-28 · **Status:** correção e recálculo integral concluídos; comparador F10 a reexecutar · **Custo de reverter:** médio (mudança de fórmula e `model_version` novo)
- **Contexto:** revisão do F10.6 (`data/out/benchmark-2026-11-25.md`). O relatório classificou como "metodologia" as divergências de `forward_30d` (até 1,06 R$), `implied_div_yield_30d` (até 5,36 p.p.) e `exp_move_1s_30d` (razão interno/externo ~0,77 em todos os 5 papéis).
- **Causa reproduzida:** `metrics/pipeline.py` gravava nos três campos o valor do **vencimento da frente** (`atm.front`, o maior `t ≤ 30/252`) sem levar a 30 dias, contra a spec §6.10 ("30d para a métrica do papel"). PETR4 em 25/11/2026: `exp_move_1s_30d = 0,086134` e `forward_30d = 41,592692` eram exatamente os valores de 18/12/2026 (du 17) na estrutura a termo. O prazo efetivo do "30d" variava de 0 a 30 du conforme o calendário de vencimentos. O benchmark agravava: o forward externo era a 30 du e o straddle externo era o de 15/01 — nenhum dos lados comparava o mesmo prazo.
- **Decisão:**
  1. `forward_30d`: `ln(F/S)` linear em `t` entre o maior `t ≤ 30/252` e o menor `t ≥ 30/252` com forward por paridade.
  2. `exp_move_1s_30d`: `em² = (1,25 × straddle/S)²` (variância total) linear em `t` entre os vencimentos em volta com straddle, raiz no fim — a mesma interpolação do `iv_atm_30d`.
  3. `implied_div_yield_30d = r(30 du) − ln(F_30/S)/T`, `T = 30/252`, `r` do ln(DF) da curva no nó de 30 du.
  4. Sem vencimentos dos dois lados → `null` + `no_30d_bracket`. Nunca extrapola. `model_version` sobe para **4** e o histórico é recalculado inteiro.
- **Evidência:**
  1. Backfill `b3o metrics --backfill` exit 0 em 28/11/2026 (10:45→11:03, 1.042,8 s): **727 sessões** (2024-01-02 a 2026-11-27), `metrics_series` **7.826.975** linhas e `metrics_underlying` **117.681**, todas `model_version=4`, zero NULL de versão; 2024/2025 com as mesmas contagens do modelo 3 (2.093.270/40.488 e 2.618.212/39.569). Evidência: `data/out/f10-model4-backfill-20261128-run1.json` (SHA-256 `88d92b68…bcc3`).
  2. Cobertura no lago inteiro: `forward_30d`/`implied_div_yield_30d` em **24.341** linhas (≈ `iv_atm_30d`, 24.299), `exp_move_1s_30d` em **60.685**; `no_30d_bracket` em **93.340**. A cobertura cai em relação ao modelo 3 porque o número sem prazo deixou de ser gravado — é o comportamento certo (P-N), não perda.
  3. Conferência independente em 25/11/2026 (`data/out/f10-model4-backfill-20261128/independent-check-2026-11-25.json`, tolerâncias fixadas antes): PETR4, VALE3, BOVA11, B3SA3, ITUB4 e BBAS3 — forward pior **1,1e-7 relativo** (term da API + interpolação à mão), dividendo pior **6,9e-5 p.p.** (curva lida direto do Parquet), expected move pior **4,9e-7** pela regra do pipeline (strike mais perto de F, `mid` do `metrics_series` × ISIN do COTAHIST). PETR4: forward 41,85 (antes 41,59), expected move 10,77% (antes 8,61%), dividendo 3,79% a.a. (antes 5,36%).
- **Achado lateral (não corrigido aqui):** o `exp_move_1s` por vencimento do `term` (F3) escolhe o straddle pela linha de |Δ| ≈ 0,5, e o pipeline pelo strike mais perto de F. Em 25/11 a diferença a 30 du chega a 0,009 (ITUB4 0,0949 × 0,1040). São duas regras para o mesmo verbete; unificar é decisão do dono.
- **Benchmark:** a captura OBM só tem 15/01 e 19/02 (ambos > 30 du), então o straddle externo não tem prazo em volta de 30 du. A referência do `exp_move_1s_30d` passa a ser a IV ATM 30d do OBM levada ao mesmo construto (`1,25 · 2 · (2N(σ√T/2) − 1)`, flags `from_obm_iv_atm_30d`/`assumes_df_f_over_s_one`); o dividendo implícito externo ganha `external_announced_dividends_only` (o forward externo é carry com proventos anunciados).
- **Revisar em:** quando o comparador modelo 4 for reexecutado e o F10.6 atualizado.

## ADR-054 — uma regra de straddle para o expected move (term = pipeline)

- **Data:** 2026-11-28 · **Status:** aplicada (decisão do dono: "unificar straddle") · **Custo de reverter:** baixo (só leitura)
- **Contexto:** a ADR-053 mostrou duas regras para o mesmo verbete. O pipeline (`metrics/pipeline.py::_atm_straddle`, base do `exp_move_1s_30d` gravado) usa call + put no **strike mais perto de F** com as duas pernas no dia. O `term` do F3 (`query/service.py::_term_rows`) usava o strike da linha de **|Δ| ≈ 0,5**. Em 25/11/2026, levando cada um a 30 du, ITUB4 dava 0,0949 (term) × 0,1040 (gravado), e o `exp_move_1s` por vencimento na tela não reproduzia a métrica do papel.
- **Decisão:** o `term` passa a usar a regra do pipeline (`_atm_straddle_brl`: strike mais perto do forward de paridade, spot sem forward; só strikes com call **e** put de `mid` positivo; desempate pelo menor strike). Vencimento com `t = 0` fica com `exp_move_1s = null` (no dia do vencimento o straddle é só intrínseco). O `iv_atm`/`atm_strike_brl` do `term` **não muda**: continua a linha de |Δ| ≈ 0,5.
- **Por quê esta e não a outra:** o verbete diz "sai direto do preço da trava ATM, sem modelo"; o strike pelo forward não depende de IV/Δ (o |Δ| exige IV invertida, ausente em vencimento ilíquido), e é a regra que já está no histórico gravado — trocar o pipeline exigiria novo modelo e backfill para nada.
- **`model_version`:** **não sobe.** O `term` é reconstruído na leitura e não é gravado; nenhuma linha de `metrics_*` muda e rank/z não são afetados.
- **Evidência:** `data/out/f10-model4-backfill-20261128/straddle-rule-check.json` — `exp_move_1s` do `term` levado a 30 du × `exp_move_1s_30d` gravado, tolerância 1e-6 fixada antes: **77/96** papéis exatos em 25/11 e **84/109** em 27/11 (antes da mudança, ITUB4 errava 0,009).
- **Resíduo (não resolvido aqui):** 41 das 44 divergências são papéis em que o **pipeline rejeitou o forward** do vencimento (`< 3` pares utilizáveis ou carry fora da faixa da ADR-020 → `forward_outlier`, straddle pelo spot), enquanto o `term` reconstrói e exibe o forward de paridade sem essas guardas (ECOR3 27/11: term 0,238 × gravado 0,302). As 3 restantes (MRVE3, RADL3, VIVA3 em 25/11) vêm da montagem dos pares (o pipeline escolhe a série europeia e o maior volume por strike; o `term` fica com a última linha do strike). É a mesma causa: o `term` tem um forward próprio. Unificar exige que o `term` leia o forward/straddle que o pipeline usou — decisão do dono.

## ADR-055 — estrutura a termo gravada pelo pipeline (`metrics_term`); a API não reconstrói forward

- **Data:** 2026-11-28 · **Status:** aplicada (decisão do dono: "gravar o term no pipeline") · **Custo de reverter:** médio (tabela nova + leitura)
- **Contexto:** depois da ADR-054, o `exp_move_1s` do `term` ainda divergia do `exp_move_1s_30d` gravado em 19/96 papéis (25/11) e 25/109 (27/11). Causa: o `term` reconstruía o forward por paridade a partir dos `mid`s **sem** as guardas do pipeline (≥ 3 pares utilizáveis, carry plausível da ADR-020, par europeu/maior volume por strike) e exibia forward onde o pipeline o rejeitou (ECOR3 27/11: forward 7,87 exibido, rejeitado como `forward_outlier`). Duas implementações da mesma regra (regra 3 do AGENTS).
- **Decisão:**
  1. O pipeline grava `data/metrics_term/year=YYYY/part-0.parquet` (spec §5.3b): por vencimento, o forward **aceito** (ou `null` + flag), o método, o strike e o preço do straddle e o `exp_move_1s`.
  2. O `term` da API (`underlying`/`t/{ticker}`) e o forward das estruturas F4 leem essa tabela. A reconstrução por paridade na leitura sai do `QueryService`; vencimento sem linha gravada sai com forward `null`, método `none`, sem expected move.
  3. `iv_atm`/`atm_strike_brl`/contagens do `term` continuam como estavam (seleção sobre as séries gravadas).
- **`model_version`:** **não sobe** — nenhuma fórmula muda; `metrics_series`/`metrics_underlying` saíram com o **mesmo sha256** na regravação de 25/11 (`5eae234f6a77…`/`3618547ed23e…`). A tabela nova é preenchida pelo backfill.
- **Consequência visível:** onde o pipeline rejeitou o forward, o `term` passa a mostrar `forward_brl = null` (antes mostrava o número sem guarda); estruturas F4 nesses vencimentos ficam sem forward.
- **Evidência:** ver AGENTS (F10) e `data/out/f10-model4-backfill-20261128/straddle-rule-check-term-table.json`.

## ADR-056 — tolerâncias F10 pré-registradas; aceite só em captura nova

- **Data:** 2026-11-28 · **Status:** registrado (pedido do dono: "declarar as tolerâncias agora") · **Custo de reverter:** baixo (documento)
- **Contexto:** o F10.6 ficou sem aceite porque o contrato manda fixar tolerância **antes** da comparação e nenhuma foi declarada; o dono decidiu em 27/11 não criar tolerância retroativa.
- **Decisão:** `docs/f10-tolerancias.md` fixa, por métrica, gate (construção equivalente) ou alarme de outlier (construção não equivalente), cada um com a base — precisão da fonte, arredondamento da API ou medição registrada antes de 25/11. **A sessão de 25/11 não conta para o aceite** (os limiares foram escritos depois de ver r2/r3). O aceite é julgado na primeira sessão capturada depois deste registro, sem recaptura para melhorar resultado e sem mexer em limiar depois (P-L).
- **Observação registrada junto:** o OBM publica `du` = interno − 1 (não conta o dia do vencimento). Corrigir a IV do OBM por essa diferença piora a aderência em 25/11 (mediana \|d\| 0,42 → 0,69 p.p. em 15/01): o `du` exibido não explica a diferença de IV.
- **Pendente:** implementar no comparador os gates que ele ainda não aplica (lista no documento) e então capturar a sessão nova.

## ADR-057 — estilo A/E pelo sufixo depois da raiz (modelo 5)

- **Data:** 2026-11-28 · **Status:** aplicada (decisão do dono: "Vamos ajustar") · **Custo de reverter:** alto (prepare dos 3 anos + backfill)
- **Contexto:** o gate A4 da captura de aceite de 27/11 (ADR-056) falhou em 35/828 séries, todas calls VALE marcadas `E` pelo lake e `A` pelo opcoes.net. A regra da armadilha 6 decidia por `token.endswith("E")`; numa raiz que já termina em `E` (`VALE`, `WEGE`, `BBSE`…), o token da **americana** é a raiz pura e termina em `E`. Em 27/11 a VALE3 tem 126 calls com token `VALE` e 104 com `VALEE`, todas gravadas `E`. Em 2026: 18 raízes, ~10.900 séries de call.
- **Decisão:** `E` se o **sufixo** do token depois da raiz termina em `E` (`token[len(raiz):]`), senão `A`. Preserva `BRAVA` (A) / `BRAVAE` (E) e todos os casos que já estavam certos.
- **`model_version`:** **4 → 5.** O estilo entra no forward (par europeu preferido, ADR-020/§6.2) e na consolidação dos legs; `raw_cotahist` dos 3 anos é refeito por `prepare --year` e as métricas, por backfill integral.
- **Aceite F10:** 27/11 não é recapturado (P-L); a correção é julgada numa sessão seguinte.

## ADR-058 — pré-registro v2 de A3, A6 e D5 (vale a partir de 30/11/2026)

- **Data:** 2026-11-28 · **Status:** aplicada (decisão do dono: "Sim, pré-registro"), escrita **antes** da captura de 30/11 · **Custo de reverter:** baixo (`bench_gates.py`)
- **Contexto:** na captura de 27/11 (ADR-056), A3, A6 e D5 falharam por erro do próprio registro, não do número. **A3:** a regra `du_OBM = du_interno − 1` supunha que o OBM não conta o dia do vencimento; na verdade o OBM conta a partir da **data da captura** (25/11 capturada em 26/11 → −1; 27/11 capturada no sábado 28/11 → igual) e conta 24/12 e 31/12/2027 como dia útil (+2 nos vencimentos de 2028). **A6:** o campo de negócios do COTAHIST tem 5 dígitos e trunca acima de 99.999 (B3SA3 113.724 → 13.698), e o OBM soma volume e negócios que não estão no COTAHIST — nem o fracionário (`010+020` passa do OBM) nem o `021` (vazio nesses papéis em 27/11) fecham a diferença de +0,015–0,32%. **D5:** a tolerância 1e-6 é menor que o arredondamento de 6 casas dos três insumos (resíduo de PETR4 −1,0000000010e-6).
- **Decisão (v2, `docs/f10-tolerancias.md` § "Pré-registro v2"):**
  - **A3 (gate):** `du_OBM = du_interno − (sessões B3 em (sessão, data da captura]) + (24/12 e 31/12 úteis de anos posteriores ao da sessão em (captura, vencimento])`, em 100% dos vencimentos. A data da captura é o `accessed_at` (BRT) do artefato. Conferida só como explicação: 208/208 em 25/11 e 210/210 em 27/11 (`data/out/f10-capture-2026-11-27/a3_rule_check.txt`); a regra antiga dava 162/208 e 0/210.
  - **A6 (alarme, sem gate):** volume financeiro com alarme `|d|/volume_OBM > 1%` (o máximo medido em 27/11 foi 0,32%); negócios viram descritivo com a flag `cotahist_trades_truncated` (externo > 99.999). Motivo: não há fonte equivalente — o COTAHIST não reproduz o que o OBM agrega.
  - **D5 (gate):** `|d_vrp − (d_iv − d_rv30)| ≤ 1,5e-6` (+1e-12 de float): três insumos × meia unidade da 6ª casa (5e-7).
- **Aplicação:** `bench_gates.py` usa a v2 para sessões `≥ 2026-11-30` e a v1 antes disso. **25/11 e 27/11 continuam julgadas pela v1** (P-L): nada é reavaliado. Nos outros 17 gates nenhum limiar muda. Com a A6 virando alarme, o total de gates cai de 20 para 19.
- **Não resolve:** B1/B3/B6 (B3Lab) e D3 (ITUB4 rv60) continuam sem causa reproduzida.

## ADR-059 — F1c: teste fora da amostra, pré-registrado, do `premium_rich` sem evento na janela (cancelada)

- **Data:** 2026-11-28 · **Status:** **cancelada pelo dono em 29/11/2026, antes do início da amostra (ADR-068)** · **Custo de reverter:** baixo
- **Arquivamento:** o pré-registro abaixo fica preservado como histórico e **não vigora**. A hipótese era apenas uma etapa de desenvolvimento; os módulos e comandos foram removidos e o backtest F1b deixou de aplicar o corte de cegueira. Nenhuma sessão da amostra foi coletada ou julgada.
- **Contexto:** a ADR-034 mostrou que, fora das 142 observações anteriores ao choque de 2026-10-26, o `premium_rich` teve 54,9% (n 475, mediana +0,84) contra base 45,0% — não passa — e declarou "`rich` sem evento binário agendado na janela" **hipótese nova, que só vale pré-registrada e fora da amostra**. Este ADR é esse registro. Nenhum dado que vai julgá-la existe hoje.
- **Hipótese (H1):** numa sessão `t` em que o papel tem `signal_class = premium_rich` (gravada em `metrics_underlying`; spec §6.9: `vrp_z_252 ≥ +1,5` e `vrp ≥ +4`) e **não há evento binário agendado em `(t, t+30]`**, a RV dos 30 pregões seguintes fica abaixo da IV — `edge = iv_atm_30d(t) − rv_fwd30(t) > 0` — com frequência e magnitude acima da base. **H0:** a classe filtrada não se distingue da base (qualquer um dos critérios abaixo falha).
- **Classe:** só `premium_rich`. **`premium_cheap` não entra:** a ADR-034 mostrou que ele falha de verdade fora do choque (46,2% contra 55,0%) e não há hipótese nova sobre ele; testar as duas classes dobraria a chance de um "passou" por acaso. O `status` conta o `cheap` só como número de observações.
- **Prazo do desfecho — muda do F1b (justificativa registrada agora):** `rv_fwd30` (Yang-Zhang das **30** sessões seguintes, `window = 31` barras, mesmas convenções do F1b: mercado da linha de métrica, fator de escala nas barras anteriores, gap de provento excluído com pullback), e não `rv_fwd20`. Motivo: a ADR-034 item 5 registrou que `iv_atm_30d` é IV de 30 dias úteis e fixou, **para qualquer estudo futuro**, "IV de N pregões contra a RV dos N pregões seguintes, com N fixado antes de olhar o dado". `N = 30` é o único N que casa com a IV gravada sem fórmula nova; a janela de evento usa o mesmo N. *Revisável pelo dono só até 2026-11-29.*
- **Evento binário agendado na janela (definição operacional, só o que está no lake):**
  1. **Resultado trimestral/anual da CVM:** linha `kind = actual` de `data/earnings` do papel cuja `DT_RECEB`, levada ao **pregão seguinte** do calendário do lake (folga do ADR-010: o documento sai depois do fechamento), cai em `(t, t+30]`. É a data **real** de entrega, conhecida quando a janela amadurece; o `estimated` não serve porque o lake guarda só o retrato do último `prepare`, não o que se sabia em `t`. Consequência aceita: resultado que atrasa para fora da janela conta como "sem evento" (ele de fato não ocorreu na janela).
  2. **Evento de mercado:** lista **fechada** `MARKET_EVENT_SESSIONS`, **vazia**. Não há eleição nacional entre 2026-11-30 e o prazo (2028-05-31) — a próxima é em 2030-10-06; a municipal (out/2028) cai depois do prazo. Reunião de Copom/FOMC fica **fora**: cai em praticamente toda janela de 30 pregões (o filtro deixaria de filtrar) e não é o tipo de evento da ADR-034. Nenhuma data é acrescentada depois do registro.
  3. **Papel sem calendário** (nenhuma linha em `data/earnings`: `earnings_unmapped` — ETF, unit/BDR sem elo no FCA, `CSNA3`/`MBRF3`/`CMIN3`): **excluído com motivo**, nunca "sem evento".
- **Base de comparação:** `none` **elegível** (mesmo filtro de evento e de mapeamento), mesmas sessões, taxa de `edge > 0`. A base sem filtro seria injusta: tirar o resultado da janela baixa a RV de qualquer classe, e a margem mediria o filtro, não o `rich`. A `none` sem filtro sai no relatório só como descritivo.
- **Critérios — os do F1b, sem mudar limiar, mais um de amostra:** (1) `n ≥ 50` `premium_rich` elegíveis com RV válida; (2) **≥ 10 episódios independentes** — episódio = sequência de observações do mesmo papel a ≤ 30 pregões uma da outra (dois episódios do mesmo papel têm janelas de RV sem sobreposição); (3) acerto (`edge > 0`) **≥ 55%**; (4) mediana do `edge` **≥ +1,0** ponto de vol; (5) acerto **≥ base + 5 p.p.** Passa só se os cinco passarem.
- **Regra de parada (determinística, só contagens):** a amostra são as sessões `≥ 2026-11-30` com as 30 sessões seguintes já no lake (maduras). `D*` = a **primeira** sessão de observação em que o acumulado até ela tem `n ≥ 50`, `≥ 10` episódios **e** `≥ 120` sessões de observação (4 janelas sem sobreposição). Se isso não fechar até **2028-05-31**, `D*` = última sessão `≤ 2028-05-31`, julgada quando o lake passar dessa data — e `n`/episódios abaixo do mínimo **não passam**. O julgamento usa só observações com `refdate ≤ D*`: rodar o `judge` mais tarde não muda a amostra.
- **Regra original de cegueira (revogada pela ADR-068):** `b3o f1c status` mostrava só contagens (maduras por classe e motivo, pendentes, episódios, data estimada); `b3o f1c judge` recusava com `f1c_not_ready` (exit 2) antes de `D*` amadurecer; `b3o f1c inspect` recusava data `≥ 2026-11-30` e lia só o lake anterior; o `b3o backtest` (F1b) ignorava sessões `≥ 2026-11-30`, inclusive dentro da RV futura. Consulta DuckDB por fora que calculasse `edge`/acerto da amostra antes do julgamento também era espiar.
- **Sobreposição:** observações do mesmo papel em dias vizinhos compartilham até 29 de 30 pregões da janela — o `n` bruto superestima a informação. Entra na leitura de três formas: o critério de episódios, o mínimo de 120 sessões e a tabela de blocos de 30 sessões no relatório (leitura, não critério). Um "passa" com poucos episódios é evidência fraca, e o relatório diz quantos são.
- **Choques futuros:** nenhum dado é excluído depois de visto. Outro choque de mercado na amostra entra (a lista de eventos de mercado é fechada e vazia).
- **`model_version`:** a amostra é julgada inteira com **um** modelo, o vigente no `judge` (hoje 7, ADR-066). Se o modelo mudar durante a coleta, o histórico é recalculado inteiro (`b3o metrics --backfill`, regra 6) antes do julgamento; o `judge` recusa (`model_version_mismatch`) amostra mista ou diferente do `config.yaml`. Mudança de modelo **depois** do julgamento não reabre o veredito. O `judge` também recusa `earnings_stale` (calendário CVM com `estimated` já vencido, isto é, `prepare` velho).
- **Consequência do veredito:** **passar não libera F2+** nem reintroduz sinal na tela (ADR-023/024): só autoriza o dono a decidir, com novo ADR. **Não passar encerra a hipótese** — não se testa variação dela.
- **Estimativa de prazo (contas):**
  - *Pela frequência do F1b:* 475 `premium_rich` em 403 sessões sem o choque na janela (2025-02-13 → 2026-10-21, menos as 18 sessões com 26/10 na janela) = **1,18/sessão**. Fração elegível medida no lake atual (modelo 5, `N = 30`, 2025-04-15 → 2026-09-10, 352 sessões maduras sem 26/10 na janela, só contagens): 125 de 356 `rich` maduros = **35,1%** (146 com resultado na janela, 85 sem mapa). Taxa ≈ 1,18 × 0,351 ≈ **0,41/sessão** → `50 / 0,41 ≈ 122` sessões (> 120) → `D*` ≈ **2027-05-31**, e o `judge` fica permitido ≈ **2027-07-12** (+30 pregões): **~7,5 meses**.
  - *Ressalva (mesma contagem, por mês):* os 125 elegíveis se concentram — 95 em ago–set/2026, antes da eleição. De abr/2025 a jul/2026 foram **30 em 324 sessões (0,093/sessão)**; nesse ritmo, 50 levam ~540 sessões, mais que as 373 até o prazo, e o esperado no prazo é ~35 → julgamento pelo prazo em ≈ **2028-07-13** com `n < 50` → **NÃO PASSA por amostra**. Os 125 formaram 27 episódios em 17 papéis (47 sessões distintas). O risco de o teste encerrar sem poder afirmar nada é real; foi aceito para não afrouxar o `n` do F1b.
- **Implementação original (removida pela ADR-068):** `backend/src/b3o/derive/f1c.py` (constantes, elegibilidade, parada e veredito — puro), `backend/src/b3o/metrics/f1c.py` (carregador via `QueryService`) e `b3o f1c status|judge|inspect`. O `judge` gravaria `data/out/f1c-julgamento.md` e `.json` (fora do git). Nenhuma fórmula de métrica mudava; `model_version` seguia 5.
- **Revisar em:** regra original revogada pela ADR-068 em 29/11/2026; não há `D*` nem julgamento.

## ADR-060 — pré-aquecimento do cache do `/api/health` no startup (F11.5)

- **Contexto:** o cache por `stat` (commit 86a0184) deixa as chamadas seguintes em ~0,3–0,6 s, mas a 1ª depois de subir a app pagava o cálculo inteiro (4,5–14 s medidos em 28/11, lake frio).
- **Decisão:** o lifespan dispara uma thread daemon (`health-warmup`) que chama `QueryService.health()` uma vez; o lifespan não a espera, então o startup não atrasa. Exceção na thread é logada (`log.exception`) e a 1ª chamada HTTP calcula normalmente. O cálculo ganhou `_health_compute_lock`: chamada concorrente com o aquecimento espera o cálculo em andamento e reaproveita o resultado (rechecagem do cache dentro do lock) em vez de calcular em dobro. Cada cálculo abre sua própria conexão DuckDB (`duckdb.connect()` por uso), então não há conexão compartilhada entre threads. O `lake_calendar()` do lifespan (carimbo do HTML) é leitura barata e distinta; não foi unificada.
- **Medido (8083, 29/11/2026):** com o lake já no cache de página do SO o cálculo cai para ~1,6 s (não os 14 s do lake frio), então o ganho observado é pequeno: 1º health imediato 1,64 s → 1,07 s; após o aquecimento 0,25 s; startup 1,71 s → 1,64 s; JSON idêntico. O ganho cheio aparece em lake frio.
- **Não muda** fórmula, `model_version` nem conteúdo do `Health`.

## ADR-061 — flag "IV sensível ao forward" na leitura (F11.1)

- **Contexto:** a classificação dos 166 outliers de IV contra OBM e opcoes.net (F10, 27/11/2026) mostrou que a divergência está em séries cujo valor é quase todo intrínseco, onde o vega é pequeno diante do delta e qualquer diferença de forward move dezenas de pontos de IV. Medido nas séries casadas (calculado antes de olhar a diferença): com `s > 5`, OBM **9,1%** de outliers (18/198) contra **0,4%** (2/521); opcoes.net **33,1%** (59/178) contra **2,1%** (11/520). O painel mostrava essa IV sem aviso.
- **Decisão:** a `QueryService` calcula, **na leitura**, `s = |Δ| · 1% · F / vega` em **pontos de IV por 1% de forward** (`derive/sensitivity.py`, puro). `Δ` é o `delta` gravado (descontado, `DF·N(d1)`), `vega` é `vega_brl` (R$/ação por **1 ponto** de vol; conferido em `derive/greeks.py` e `metrics/series.py`: `∂V/∂σ × 0,01 ÷ 100`), `F` é o forward do vencimento em `metrics_term` (ADR-055), em R$. Mesma definição de `data/out/f10-outliers-2026-11-27/sensitivity.py`. Flag `iv_forward_sensitive` quando `s > 5` (limiar já usado pelo F10; **não** foi ajustado a nenhum dado novo).
- **Campo:** `iv_fwd_sensitivity_pts` (`_pts` = pontos de vol; "fwd" abrevia forward), `null` quando indisponível. Flags na lista `flags` existente: `iv_forward_sensitive`; `sensitivity_spot_fallback` (sem forward gravado para o vencimento, usa o fechamento do papel na sessão — o forward real difere do spot só pelo carry); `sensitivity_unavailable` (série com IV mas sem delta, vega > 0 ou nenhum dos dois preços). Série sem IV fica `null` sem flag nova (ela já é `null` na IV). Nada vai para o lake; `model_version` segue 5, sem backfill.
- **Onde:** `chain` (por linha), `series` (a **última linha** da série, na data dela — a série pode não ter negociado na sessão; sem histórico por ponto), `structure_eval` (por perna: `legs[].iv_fwd_sensitivity_pts` e `legs[].flags`, só as flags desta medida). As tools MCP herdam: mesmas funções de payload. PWA: asterisco (sem cor, sem pill) depois da IV na cadeia, na tela de série e na lista "IV por perna" do builder; linha "Sensibilidade da IV ao forward" abre o verbete; ajuda curta no Leigo, texto técnico no Expert; números iguais nos perfis.
- **Fato medido que corrige a expectativa inicial:** `s` depende do prazo. No dinheiro, `s ≈ 1,25/√T`; com 14–20 pregões até o vencimento uma opção ATM já fica em ~5 (PETR4 18/12 em 27/11: PETRL447 **5,44**, PETRX444 **5,15**, PETRL480 4,26), e a esperada "ATM < 1" só vale para prazos de anos. Isso **não** é erro: o mesmo delta/vega, com forward 1% diferente, move a IV ~5 pontos. O texto Leigo diz "muito dentro do dinheiro" e acrescenta "perto do vencimento acontece também no dinheiro". Em 27/11, na cadeia do PETR4 18/12 (todas, |Δ| 0–1, 60 primeiras linhas) 24 ficam sinalizadas. Se o dono achar a marca barulhenta perto do vencimento, a alternativa é um limiar que dependa do prazo — decisão futura, não tomada aqui.
- **Conferido por caminho independente** (DuckDB direto no Parquet, 27/11/2026): PETRM654 (put 15/01/2027, K/S 1,51) `s` = 8,210030 (API 8,21003), IV 108,5%; PETRL447 5,438273 (API 5,438273); PETRM284 (put OTM 15/01/2027) 0,973639; PETRB447 (call ATM 19/02/2027, 54 du) 2,861662.
- **Revisar em:** ao decidir o F11.3 (IV no padrão dos sites): lá a mesma medida explica quando as duas IV divergem.

## ADR-062 — dividendo implícito por vencimento na estrutura a termo (F11.2)

- **Contexto:** o painel só mostrava o dividendo implícito de **30d** do papel (`implied_div_yield_30d`, ADR-053). O F10 já tinha lido o provento esperado de um vencimento isolado à mão (PETR4 19/02: 5,47% a.a. ≈ R$ 0,49) para explicar um outlier de IV; faltava a leitura direta, por vencimento, onde o dono olha a estrutura a termo.
- **Decisão:** derivado **na leitura** (`QueryService._term_rows`), nunca gravado: `model_version` segue 5, sem backfill. Para cada vencimento com forward em `metrics_term` (ADR-055 — a API não reconstrói forward): `du = round(t × 252)`, `ln DF = log_df_interp_or_none(du, curva)` (a convenção do pipeline: interpolação linear do `ln DF` em DU, curva `b3_reference` antes de `selic_flat`, % a.a.), `implied_div_pv_brl = S − F·DF` (R$/ação em **valor presente**; `derive.dist.implied_div_pv`) e `implied_div_yield_pct = −100·(ln DF + ln(F/S))/T`. Essa forma é **algebricamente a mesma** de `implied_div_yield_pct` do pipeline (`r − 100·ln(F/S)/T` com `r = −100·ln DF/T`); a única diferença é que o campo do papel interpola `ln(F/S)` a 30 du entre dois vencimentos e aqui cada vencimento usa o próprio `F`, `T` e `DF`. É taxa **contínua**, não efetiva.
- **Campos novos em `TermRow`** (`/api/t/{t}` seção `term`, tool `underlying`, `/api/t/{t}/...` que usa o termo): `implied_div_pv_brl`, `implied_div_yield_pct` e `flags`. `flags` = as de `metrics_term` (`forward_few_pairs`, `forward_outlier`, `no_otm_crossing`, `american_call_itm`…, antes não expostas) + as do cálculo: `expired` (vencimento da própria sessão: sem prazo para anualizar), `no_forward`, `no_spot` (sem fechamento à vista), `no_rates` (sem curva ou `du` acima do último nó). Qualquer uma deixa os dois campos `null`; nunca zero. O `structure_eval` e a `series` seguem chamando `_term_rows` sem o cálculo (campos `null`, sem flag de dividendo): só o `underlying` os preenche.
- **PWA:** a tabela de vencimentos da tela do papel (com e sem IV) ganha duas colunas — "Div. impl. (R$/ação)" e "Div. impl. (% a.a.)", no Leigo "Dividendo esperado (R$/ação e % a.a.)" —, cabeçalho com ajuda curta (InfoTip) e verbete "Dividendo implícito por vencimento". Célula `null` mostra "—" com as flags no `title`/leitor de tela. A tabela já tem scroll horizontal próprio (`stickyFirst={false}`); o teto de largura subiu de 420 para 720 px.
- **Conferido por caminho independente** (DuckDB direto em `metrics_term` + `rates_di` + COTAHIST, PETR4, 27/11/2026, spot R$ 42,14): vencimento 19/02/2027 (54 du) **R$ 0,491247** e **5,472127% a.a.**, igual à API até 6 casas e ao 5,47% / R$ 0,49 que o F10 mediu; 15/01/2027 (31 du) −0,044614 / −0,860172; 18/12 (15 du) −0,027943 / −1,113627; 11/12 (10 du) 0,143026 / 8,567604; 04/12 (5 du) 0,008659 / 1,035748. Coerência com o 30d: o `implied_div_yield_30d` gravado do papel é **−0,868092**, entre os −1,11 (15 du) e −0,86 (31 du) dos vencimentos que o interpolam. Nenhuma divergência de convenção com o F10.
- **Limites, do dado e não do código:** (a) o forward vem de fechamentos de opção de book largo — 1 ¢ de call × put move o provento; (b) vencimento curto amplifica a taxa anual (R$ 0,14 em 10 du = 8,6% a.a.); (c) pode sair negativo (carry acima da curva); (d) 21 dos 27 vencimentos do PETR4 em 27/11 não têm forward (`forward_few_pairs`) → `null`. Nada disso é erro: o verbete diz.
- **Revisar em:** se o dono quiser o dividendo **anunciado** ao lado (calendário de proventos externo), hoje fora do lake; e se quiser yield efetivo em vez de contínuo.

## ADR-063 — IV no padrão dos sites, como referência (F11.3)

- **Contexto:** o F10 mostrou que a divergência de IV contra OBM e opcoes.net vem do forward: os sites usam `F = S·e^(rT)` (spot + juros, sem dividendo esperado) e o produto usa o forward da paridade, que já embute o provento esperado. O F11.1 mede quando a IV é sensível a isso; faltava mostrar, ao lado, o número que o outro site mostraria.
- **Decisão:** a `QueryService` calcula **na leitura** `iv_site_pct`: o **mesmo fechamento** que a nossa IV inverte (ADR-017: `mid` gravado = fechamento, já dividido por `quote_factor`), com a **mesma** `implied_vol_detail` (Brent, tolerância 1e-6) mas `F = S/DF`, `DF` da curva DI em `du = round(t×252)` (`log_df_interp_or_none`, `_dedup_curve`, a convenção do pipeline), `T = du/252` e o mesmo `DF` no desconto; `S` = fechamento à vista da sessão (a mesma fonte do F11.2/F11.1, `_spot_brl`). Função pura `derive/iv_site.py`; call americana segue a convenção atual do produto (tratada como europeia) — só o forward muda. Nada é gravado; `model_version` segue 5; sem backfill.
- **Onde:** `chain` (campo `iv_site_pct` por linha, só nas linhas devolvidas) e `series` (última linha, topo do payload); MCP herda; o builder não mostra. Flags na lista `flags`: `no_spot`, `no_rates` (sem curva ou `du` além do último nó), `below_intrinsic_site` (sob `F = S/DF` o preço fica abaixo do intrínseco descontado: é a própria diferença de convenção, esperada em ITM profunda de papel que paga provento — BOVA11 call K 100/122/140 com `BOVA11` a 174,01 na série de 15/01/2027; `null`, nunca zero) e `iv_site_unavailable` (não convergiu/fora do alcance). Série vencida: `null` sem flag nova (já tem `iv_expired`).
- **PWA:** linha "IV (convenção sites: spot+juros)" no detalhe expandido da cadeia (uma por lado) e métrica na tela da série; no Leigo "Volatilidade no padrão de outros sites", ajuda "Calculada como OBM e opcoes.net: sem os proventos que o mercado espera. Serve só para comparar." Números iguais nos perfis. Verbete "IV no padrão dos sites" explicita que é referência, não métrica do produto.
- **Conferido por caminho independente** (`data/out/f11-3-iv-site/compare.py`, sem importar `b3o`: DuckDB direto no lake, Black-76 e bisseção próprios, curva DI e interpolação reescritas; 27/11/2026, 719 séries das 5 ações capturadas do OBM nos vencimentos 15/01 e 19/02/2027): a API bate com o cálculo próprio — PETRB432 **48,733089** (independente 48,7331), PETRN497 **35,823615** (35,8236), ITUBA437 **28,210173** (28,2102), B3SAA17 **47,827548** (47,8275); nossa IV idem (52,994645, 30,205704…). 3 séries sem `iv_site` (BOVAA99/122/14, calls ITM profundas): `below_intrinsic_site` na API, igual ao script.
- **Aproximação ao OBM — resultado misto, registrado como medido.** Perto do dinheiro (`|Δ_OBM|` 0,3–0,7, n = **193**): `|nossa − OBM|` mediana **0,265**, P90 **2,369** pontos; `|site − OBM|` mediana **0,377**, P90 **0,920**. Com K/S 0,9–1,1 (n = **326**): nossa mediana 0,281 / P90 1,863; site 0,384 / P90 1,149. **A cauda cai a menos da metade (P90 −61%; diferenças > 2 pontos: 24 → 3; dentro de 0,5 ponto: 60,6% → 67,9%), mas a mediana não cai — sobe ~0,1 ponto.** Por papel (mediana / P90 de |·−OBM|, nossa × site): PETR4 0,204/3,79 × 0,169/0,312; VALE3 0,204/0,848 × 0,467/0,621; ITUB4 0,217/0,286 × 0,242/0,333; BOVA11 0,283/1,245 × 0,495/0,717; B3SA3 0,624/1,573 × 1,325/2,091 (aqui piora). Mediana assinada `site − OBM` +0,014 contra `nossa − OBM` −0,075 no agregado, mas BOVA11 −0,318, VALE3 −0,293 e ITUB4 −0,162 ficam mais abaixo do OBM com a convenção dos sites: **hipótese** — resíduo de ~0,2–0,4 ponto por outra curva de juros do OBM e por `T`/`du` (o OBM conta `du` a partir da captura, AGENTS), e provento anunciado que o OBM desconta de `S` em alguns papéis; não testada aqui. Exemplos: PETRB432 (call, 19/02, K/S 0,97) OBM 48,669, nossa 52,995, site 48,733; PETRB434 OBM 27,809, nossa 31,995, site 27,823; PETRN497 (put) OBM 35,590, nossa 30,206, site 35,824. Contraexemplo: B3SAM194 (put K/S 1,11) OBM 45,246, nossa 44,566, site 43,093 (piora). Leitura: a iv_site reproduz o OBM onde o forward da paridade carrega provento esperado (PETR4 19/02), e não ganha nas séries sem esse efeito; é coerente com o F11.1, não substitui a nossa IV.
- **Revisar em:** se o dono quiser reproduzir o OBM também no resíduo (curva e `T` do site), que é outra convenção e outra captura; hoje a referência fica na diferença de forward.

## ADR-064 — convenções vivem no glossário, uma ficha-índice mais notas curtas (F11.4)

- **Contexto:** o F10 mostrou que as divergências restantes contra OBM, opcoes.net e B3Lab são de convenção (theta por dia corrido, delta `N(d1)` sem `DF`, "skew 25Δ" do OBM, datas ex da RV), e o F11.1–F11.3 deram à tela as ferramentas de leitura. Faltava dizer isso ao usuário, nos dois perfis.
- **Decisão:** só texto em `docs/glossario.md`, fonte única. (1) Nova ficha **"Convenções e comparação com outros sites"** (nível 3) com um parágrafo por número (painel × site × como comparar; sem tabela, porque a tela do Aprender renderiza texto puro), ligando **Sensibilidade da IV ao forward**, **Dividendo implícito por vencimento** e **IV no padrão dos sites**; (2) nota curta "Convenção" nos verbetes **Delta**, **Theta**, **Skew e risk reversal** e **Volatilidade realizada (RV)**; (3) correção do verbete **Forward implícito**, que dizia "reconstruído na leitura" (desatualizado desde a ADR-055: a API lê `metrics_term`).
- **Dois perfis sem formato novo:** o parser (`api/glossary.py`) e o PWA servem um único `body_md` por verbete; o perfil Leigo só troca rótulos de campo (`language.tsx`/`presentation.ts`), não o texto das fichas. Não há campo "leigo" por verbete e não se criou: as notas começam pela frase direta ("o theta do painel é por dia útil…") e o detalhe técnico vem depois. Parser, `metricKeys.ts` e API não mudam; `model_version` segue 5.
- **Números conferidos no código/AGENTS:** delta `DF·N(d1)` (`derive/greeks.py`), `rr25 = iv_call_25 − iv_put_25` (`derive/skew.py`), theta ÷ 252 (`greeks.py`), B3Lab Θ/365 e ITUB4 rv60 47,81023 × 47,97345 (AGENTS, F10).
- **Revisar em:** se o dono quiser ajuda contextual (InfoTip) que abra a ficha de convenções a partir do campo de theta/delta, ou um texto próprio do Leigo — hoje a ficha é única.

## ADR-065 — desconto com taxa efetiva (modelo 6)

- **Data:** 29/11/2026. **Decisão do dono** ("Sim, corrigir"), depois da investigação das divergências contra os sites.
- **Contexto:** a curva DI x pré da B3 (`b3_reference`) e a Selic anualizada (`selic_flat`, `(1+t)^252 − 1`) são taxas **efetivas** ao ano, base 252. A spec §6.0 dizia "taxa efetiva" e, na mesma tabela, `DF = exp(−r·T)`; o código seguia a segunda (`ln DF = −r·du/252` em `derive/conventions.py::_curve_arrays` e `discount_factor`). Com o DI a 13,65%, o juro contínuo implícito saía 13,65% em vez de **12,80%** (+0,85 p.p. em todo prazo).
- **Evidência (27/11/2026, `data/out/f11-sites-discrepancias/`):** com a taxa convertida, a `iv_site_pct` (ADR-063) passa a reproduzir o OBM perto do dinheiro (`|Δ_OBM|` 0,3–0,7, n = 193): mediana de \|site − OBM\| **0,377 → 0,120**; VALE3 0,467 → 0,044, BOVA11 0,495 → 0,070, ITUB4 0,242 → 0,128 — o OBM desconta com taxa efetiva. PETR4 e B3SA3 pioram (0,169 → 0,529; 1,325 → 1,681): o forward que o OBM usou fica acima de `S/DF` por valor **constante** em todos os vencimentos (+R$ 0,073 e +R$ 0,092), isto é, outro preço do papel do lado do OBM, não provento nem taxa.
- **Decisão:** `ln DF = −ln(1 + r/100)·du/252` (o mesmo em `discount_factor`); `model_version` 5 → **6**, backfill integral (regra 6). `bench_recalc.py` (recálculo independente do F10) segue a mesma convenção. O dividendo implícito (`r − ln(F/S)/T`, com `r = −ln DF/T` contínuo) e todo DF do pipeline, da API e do F4 herdam a correção.
- **Efeito esperado (PETR4 19/02/2027, 27/11, forward fixo):** dividendo implícito R$ 0,491 → **R$ 0,415** e 5,47% → **4,61%** a.a.; todo `implied_div_yield` cai ~0,86 p.p.; IV no dinheiro muda ~0,02 ponto (mais em série muito dentro do dinheiro). Números medidos depois do backfill no PLAN (F11.6).
- **Medido depois do backfill (29/11/2026):** exit 0, 910,6 s, 727 sessões, tudo modelo 6. PETR4 19/02/2027: R$ 0,414578 e 4,613857% a.a. (era 0,491247 / 5,472127); `iv_atm_30d` de PETR4 30,596066 → 30,564385; `implied_div_yield_30d` −0,868092 → −1,725159; forward igual. `iv_site_pct` × OBM: mediana 0,120 (era 0,377). **Efeito colateral não previsto:** a trava de carry do forward (ADR-020: rejeita `ln(F/S)/T` acima de `r + 5%`) passou a usar o juro contínuo certo (~0,85 p.p. menor), então o teto efetivo caiu de ~r_cont+5,85 para r_cont+5. `iv_atm_30d` existe em 22.594 linhas (era 24.299, −7%), `forward_30d` em 22.626 (era 24.341), séries com IV 3.685.450 (era 3.782.629), `forward_outlier` +93.013 linhas. Os papéis líquidos (PETR4, VALE3, ITUB4, BOVA11, BBAS3, BBDC4, PRIO3, ABEV3) mantêm o número em 27/11. O limiar foi reavaliado na ADR-066 (+6%, modelo 7).
- **Não feito (medido, fica para revisar):** a curva da B3 conta 24/12 e 31/12 como dias úteis (conferido nos 281 nós de 27/11: +1 depois de 24/12, +2 depois de 31/12, +2 por virada de ano; nenhum outro feriado diverge). O `DF` continua lido no `du` de pregão (`round(t×252)`); ler no `du` da curva mudaria o `DF` em ~0,1% depois de 31/12 (PETR4 19/02: R$ 0,415 → 0,457) e afastaria do OBM (mediana 0,120 → 0,312), que conta como nós. `T` da volatilidade fica em pregões de qualquer forma.
- **Revisar em:** se o dono quiser o `DF` no calendário da curva (acima).

## ADR-066 — teto de carry do forward acima da curva: +5% → +6% a.a. (modelo 7)

- **Data:** 29/11/2026. **Decisão do dono** ("Subir para +6%"), depois da medição abaixo.
- **Contexto:** a ADR-020 rejeita o forward por paridade quando `ln(F/S)/T − r > +5% a.a.` (F acima da curva). Com o juro corrigido na ADR-065 (r contínuo ~0,85 p.p. menor), o teto efetivo caiu e o `iv_atm_30d` sumiu em 1.705 papel-sessões (24.299 → 22.594).
- **Medição (`data/out/f11-carry-limiar/`, pipeline instrumentado sem gravar, 243 sessões = 1 a cada 3, 42.938 forwards):** o modelo 5 aceitava 31.130, o modelo 6 aceitava 30.353 (874 cortados a mais, 2,8%, sobretudo 11–42 du; mediana 7,6 centavos acima de `S·e^(rT)`, 0,15–1% relativo). O excesso positivo é **transitório em qualquer faixa**: no mesmo papel/vencimento 3 pregões depois, o excesso volta a ~+1 p.p. A fração que ainda está acima de 5% sobe aos poucos — 19% (faixa 3–5), 21% (5–6), **28% (6–7)**, 37–39% (≥ 10) — e os cortados a mais do modelo 6 se comportam como os aceitos de 3–5% (mediana depois +0,59 × +0,24 p.p.; aceitos depois 71% × 75%). Não há quebra natural em 5; a primeira mudança visível fica entre 6 e 7.
- **Decisão:** `FORWARD_CARRY_TOL = 0,06` (o lado do dividendo segue em 25% a.a.); `model_version` 6 → **7**, backfill integral.
- **Medido depois do backfill (exit 0, 1.141 s, 727 sessões, tudo modelo 7):** séries com IV **3.799.344** (m5 3.782.629, m6 3.685.450); `iv_atm_30d` em **23.634** linhas (m5 24.299, m6 22.594); `forward_30d` 23.668; `metrics_term` com forward 97.639 (m6 94.543). Conferência independente em 27/11: a sondagem prevê 145 vencimentos aceitos pelo carry com o teto de 6%; o `metrics_term` tem 160 com forward = 145 + os 15 vencimentos do próprio dia (sem checagem de carry), igual ao modelo 6 (131 + 15 = 146). `screen` de 19/11: IV mediana 31,111954 e VRP −32,510636, n = 36 (m6 n = 34). PETR4 27/11 não muda do modelo 6 (`iv_atm_30d` 30,564385; 19/02 R$ 0,414578 / 4,613857%).
- **Revisar em:** se o dono quiser tolerância em preço (centavos) em vez de % a.a. — o ruído medido é de horário entre o fechamento do papel e o das opções, não de taxa.

## ADR-067 — IV ATM a 30 dias corridos, só leitura, para comparar com sites (F12.1)

- **Data:** 29/11/2026. **Decisão minha, sem o dono.**
- **Contexto:** o `iv_atm_30d` do produto é a 30 **pregões** (`t = 30/252`, ~42 corridos, ADR-053); o OBM publica a IV no dinheiro a 30 dias **corridos**. Com a curva inclinada a diferença típica era ~1 ponto, e o verbete dizia "30 dias" sem separar as duas.
- **Decisão:** campo `iv_atm_30cd` (% a.a.) + `iv_atm_30cd_flags` no payload do `underlying` (seção `summary`), calculado na leitura a partir do `iv_atm` por vencimento do `term` (mesmos pontos). Tempo em dias corridos/365; variância total `iv²·τ` interpolada linear em `τ` entre o último vencimento com `τ ≤ 30/365` e o primeiro `> 30/365`; `iv = √(var/τ*)`. Vencimento do próprio dia e sem IV ficam fora; sem os dois lados → `null` + `no_30cd_bracket`. Nada gravado, `model_version` 7 inalterado; o `iv_atm_30d` do painel não muda (é o que rank, VRP e história usam).
- **Medido (27/11/2026, modelo 7, API × interpolação própria em Python sobre o `term`: iguais até 6 casas):** PETR4 31,782032 × OBM 32,021 = −0,239 (a 30d do painel: 30,564 → −1,457); VALE3 31,841583 × 32,243 = −0,401 (−1,306); ITUB4 27,759433 × 28,188 = −0,429 (−0,851); BOVA11 22,481367 × 22,277 = +0,204 (−0,769). Vencimentos em volta: 21 e 49 corridos nos quatro.
- **Revisar em:** se o dono quiser o prazo corrido também no histórico/rank (exigiria gravar → mudança de modelo).

## ADR-068 — cancelar e remover a etapa F1c

- **Data:** 2026-11-29 · **Status:** aplicada (pedido do dono: "remover a f1c do código, isso foi apenas uma etapa de desenvolvimento") · **Custo de reverter:** baixo
- **Contexto:** a ADR-059 foi registrada em 28/11/2026 com início previsto para 30/11/2026. O dono cancelou a etapa antes dessa data; o lake ainda termina em 27/11/2026 e nenhuma sessão da amostra foi coletada ou julgada.
- **Decisão:** remover `derive/f1c.py`, `metrics/f1c.py`, o subcomando `b3o f1c` (`status`, `judge`, `inspect`) e suas dependências. O `b3o backtest` do F1b deixa de filtrar sessões `≥ 2026-11-30` e volta a usar todo o calendário do lago. A F1c sai das tarefas e do estado ativo do `PLAN.md`, do `README.md` e do `AGENTS.md`.
- **Histórico:** a ADR-059 permanece como pré-registro arquivado, com status cancelado; seus números e regras não são executados nem reaproveitados como evidência. Isso preserva a trilha sem manter uma funcionalidade que o dono descartou.
- **Consequência:** nenhuma fórmula de métrica muda; `model_version` continua **7** e não há backfill. O filtro de cegueira era só de leitura do backtest, não uma versão de modelo. F1b permanece como registro histórico do portão; o produto continua descritivo (ADR-023/024).
- **Revisar em:** nunca, salvo novo pedido explícito do dono para retomar a hipótese.

## ADR-069 — cadeia única paginada e liquidez por perna

- **Data:** 2026-11-29 · **Status:** aplicada (pedido do dono: unificar “Com negócio suficiente / Todas”, seguir recomendação de dropdown e ordenação).
- **Contexto:** o filtro `strict` da tela misturava liquidez com faixa `|Δ| 0,25–0,75`; o `all` usava `0–1`, ainda excluía séries sem Δ e cortava a resposta em 60 linhas. O dropdown mostrava `atm_ticker` como se houvesse uma opção por vencimento. Medição VALE3 em 27/11: 15/01 tem **117 séries / 71 strikes / 3 líquidas**; os seis vencimentos com IV usam uma série ATM que **não** atende `is_liquid`. Volume puro também não serve de liquidez: `VALEM641` teve R$ 1.575.081 de volume e spread de 16,39%, enquanto a líquida `VALEA606` teve R$ 261.305.
- **Decisão:** `chain` ganha paginação por `offset`, `include_without_delta` e `sort="liquidity"`; defaults preservam o contrato antigo. A PWA carrega páginas de 60 progressivamente, sem filtro de liquidez, e ordena strikes por número de pernas `is_liquid` (2 → 1 → 0), empate por strike. Put e call exibem o marcador e o motivo principal separadamente. No dropdown, Leigo vê data + IV no dinheiro; Expert vê também o ticker ATM como referência técnica.
- **Consequência:** nenhuma fórmula gravada muda, `model_version` continua **7**, sem backfill. A ordem é descritiva, não score nem recomendação; volume não entra no desempate. A regra de “negócio suficiente” ganha verbete no glossário.
- **Validação:** API e MCP fecham 117 séries em 60 + 57; smokes MCP 62/62, liquidez 24/24, estruturas 93/93, carteira 49/49 e diário 43/43; seis combinações 412/1280/1440 × Expert/Leigo com zero erro de console e overflow. Relatórios locais em `data/out/f13-chain-20261129/`.
- **Revisar em:** se o dono quiser ordenar dentro dos grupos por volume ou negócios de 5 sessões; isso exigirá critério explícito e novos campos de leitura, não alteração silenciosa da regra.

## ADR-070 — gregas de spot fixo, sem `quote_factor` duplicado e sem look-ahead de provento (modelo 8)

- **Data:** 2026-11-30 · **Status:** aplicada (pedido do dono: auditar as métricas e corrigir o que divergisse do cálculo de mercado).
- **Contexto:** auditoria independente do lake de 27/11 (modelo 7). RV 20/30/60, IV ATM 30d e VRP reproduzem com diferença 0 em PETR4, VALE3, BOVA11, ITUB4, BBAS3 e B3SA3. Três defeitos de fórmula:
  1. **Gregas com forward fixo.** `greeks_black76` derivava o Black-76 mantendo `F` parado: `Δ = DF·N(d1)`, `Θ` sem o custo de carregamento e `ρ = −T·V`. Para opção de ação o hedge é o papel, e a derivada certa é com o **spot** parado. Em 27/11: **3.375/3.375 calls com rho negativo**; theta de call 19–68% menor que o de spot fixo (PETR4 15/01 −0,028 × −0,041; BOVA11 dez/27 −0,020 × −0,062) e de put 28–600% maior; delta de BOVA11 dez/27 0,447 × 0,506. O benchmark B3Lab não pegou porque foi alimentado com `r = q` (spot = forward), caso em que as duas convenções coincidem.
  2. **`quote_factor` dividido duas vezes.** O preço já entra por ação (`close ÷ FATCOT`) e `theta_brl`/`vega_brl`/`rho` eram divididos de novo pelo fator: nas séries com FATCOT 100 (IBOV; RAIZ no passado) saíam 100× menores, e `theta_brl` contradizia o `theta_pct` da própria linha.
  3. **Look-ahead do provento.** `american_call_ex_div` (série) e `call_ex_div` (paridade) olhavam provento entre a sessão e o vencimento; o B2 só conhece o provento depois da data ex. A flag caía de ~1.400/mês (jul/2026) para **0** a partir de 24/11: o histórico excluía séries que a sessão do dia mantinha, e a contagem de pares utilizáveis do forward (`MIN_FORWARD_PAIRS`) aceitava call americana ITM quando não havia provento futuro no lake.
- **Decisão:** (1) gregas de opção de ação com spot fixo e provento esperado fixo em valor presente (`F = (S − D)/DF`, coerente com o `implied_div_pv` da ADR-062): `Δ = N(d1)`/`−N(−d1)`, `Γ = φ(d1)/(DF·F·σ√T)`, `Θ = −DF·F·φ·σ/(2√T) ∓ r·K·DF·N(±d2)`, `ρ = ±T·K·DF·N(±d2)`, `ν` igual; sem provento é Black-Scholes. O preço e a IV não mudam (Black-76 sobre o forward da paridade). Conferido contra diferença finita de `V(S)` com `D` fixo: erro ≤ 5e-7. (2) `greeks_black76` perde o parâmetro `quote_factor`. (3) Sem calendário de proventos futuros, a regra é a mesma nas duas pontas: call americana com Δ > 0,85 sai do smile (`american_call_itm`); na paridade, call americana só conta como par utilizável se OTM (`strike > spot`, a mesma referência do `forward.py`); `call_ex_div` fica sempre `False`.
- **Consequência:** `model_version` **7 → 8** e backfill integral. O delta maior desloca a banda `|Δ|` da cadeia, o ATM do `term` (`|Δ|` ≈ 0,5), o 25Δ do skew e o delta agregado de estrutura/carteira (agora coerente com a ação, Δ = 1). Ver a seção **Validação** para o efeito medido.
- **Validação (30/11/2026):** `b3o metrics --backfill` exit 0 em 12 min 43 s; `metrics_series` **7.826.975**, `metrics_underlying` **117.681**, `metrics_term` **705.371** linhas, todas `model_version = 8` (contagens iguais às do modelo 7). Recálculo independente (DuckDB + fórmulas fechadas, fora do pipeline, séries filtradas pelo ISIN do papel) de 1.928 séries de PETR4/VALE3/BOVA11/BBAS3 em 27/11: diferença máxima **2e-15** em Δ/Γ/Θ/ν/ρ. Rho em 27/11: **3.336** calls positivas e **3.101** puts negativas, zero com o sinal trocado. FATCOT ≠ 1: `theta_brl` e `theta_pct` coerentes (dif. 9e-8). `american_call_itm` estável no ano (4.865 em ago, 6.447 em out) e `american_call_ex_div` zerado. Efeito no papel em 2026 contra o snapshot do modelo 7 (`data/out/f14-model8-greeks-20261130/`): **360** papel-sessões (~1%) perdem `iv_atm_30d` — um vencimento em volta de 30 du ficou com < 3 pares utilizáveis, porque a call americana ITM, que o `forward.py` sempre descartou, deixou de contar no mínimo (ex.: PRIO3 13/11, 15/01 sem forward → `iv_extrapolated`; em 19/11, EGIE3/ENEV3/HAPV3/TAEE11, e a mediana do `screen` vai a 31,404/−32,511 com n=32); **20** mudam de valor (mediana 0,18 ponto, máx. 8,4; PETR4 23/09 44,44 → 41,61); zero ganham. `rr25` muda em 4.278 de 4.513 (mediana 0,10 ponto) pelo 25Δ de spot; PETR4/VALE3/BOVA11/ITUB4/BBAS3 de 27/11 mantêm IV ATM, VRP e forward idênticos. Smokes: MCP 62/62 (referência do `screen` atualizada), estruturas 93/93, liquidez 24/24, carteira 49/49, diário 43/43.
- **Revisar em:** se houver calendário de proventos **anunciados** com data (fonte pública datada antes da data ex), a exclusão da call americana pode voltar a depender de provento — só com a data de anúncio ≤ sessão.

## ADR-071 — backfill de métricas lê de cópia local e publica cada partição uma vez

- **Data:** 2026-11-30 · **Status:** aplicada (pedido do dono: investigar e otimizar o `b3o metrics --backfill` sem mudar número gravado).
- **Contexto:** o mesmo backfill integral (727 sessões, HEAD `2a18bd6`, mesma entrada) mediu 760, 1.418 e 2.963 s em rodadas seguidas, com saída byte-idêntica. A causa é o `podman.exe machine server9p`, que serve o bind `./data` no Windows: cada operação de metadado (`stat`/`open`) custa ~30 ms e **vaza ~18 handles**, que só voltam com `podman machine stop/start`; o custo cresce com os handles acumulados e, a partir de ~2,3 M, `readdir` no bind dá `EIO`. Bytes transferidos não vazam. Cada backfill vazava **1,12 M handles** (~62 mil aberturas): ~10 consultas DuckDB por sessão sobre os Parquets do ano e 37 blocos × 3 tabelas regravando a partição inteira do ano no bind. Linha de base confiável (VM recém-reiniciada e após 1 backfill): **791 s / 789 s**.
- **Decisão:** quando o run tem mais de um bloco de escrita (`--backfill` longo), (1) as tabelas de entrada do `QueryService` (`raw_cotahist`, `legs`, `rates_di`, `open_interest`, `strike_events`, `earnings`, 271 MB) são copiadas para o disco local do container (`b3o.store.stage.stage_inputs`, ~1 s) e o cálculo usa um `QueryService` sobre a cópia — mesma camada de consulta, outro `data_dir`; (2) cada bloco é validado e gravado num spool local (`MetricsSpool.add`), e no fim cada `(tabela, ano)` é publicado **uma vez** no bind pelo mesmo `_merge_partition` (DuckDB `ORDER BY` → lotes de 100 000 → `ParquetWriter` zstd) com as datas recalculadas trocadas. Run de um bloco (`--date`, incremental do `prepare-watch`) segue o caminho antigo.
- **Consequência:** backfill integral **433 s / 451 s** (−43 %), **15 mil** handles por run (74× menos). **Prova:** as 9 partições (3 anos × `metrics_series`/`metrics_underlying`/`metrics_term`) com sha256 idêntico ao do código antigo sobre a mesma entrada, em duas rodadas e duas cópias independentes do lake (`prove_identical.py` → `RESULT=IDENTICAL`); `--date 2026-11-27` sobre o resultado continua idempotente. Mudança de I/O: `model_version` não sobe. Falha antes da publicação deixa o lake inteiro no estado anterior (antes deixava o ano com blocos novos e antigos misturados); o spool usa ~400 MB de `/tmp` e é apagado no fim. O restante é cálculo (IV por Brent ~29 %, validação ~17 %); trocar o Brent pelo `implied_vol_many` (Newton) mudaria o último bit da IV e foi descartado.
- **Revisar em:** se o lake sair do bind 9p (volume nomeado ou outra máquina), o staging vira cópia desnecessária de ~1 s — pode ficar; se o Podman corrigir o vazamento, os números de linha de base mudam, não a decisão.

## ADR-072 — lake em volume nomeado; só `out/` e `bench/` no bind do Windows

- **Data:** 2026-11-30 · **Status:** aplicada (pedido do dono) · **Custo de reverter:** baixo (copiar o volume de volta para `./data` e restaurar `./data:/data` no compose)
- **Contexto:** o bind `./data:/data` (ADR-003) passa pelo 9p da máquina Podman Hyper-V, que custa ~30–60 ms por operação de metadado, vaza handles (ADR-071), não substitui arquivo existente com `os.replace` (EACCES), falha em `mv` de diretório e dá `EIO` quando degrada — recuperável só com `podman machine stop/start`.
- **Decisão:** o lake vai para o volume nomeado `b3o-lake` (xfs da VM) montado em `/data` em `app`, `prepare`, `prepare-watch`, `test`, `dev` e `bench`. Ficam em bind só `./data/out:/data/out` (relatórios) e `./data/bench:/data/bench` (brutos de benchmark), que o dono abre no Windows. `B3_DATA_DIR=/data` e o código não mudam; `data/tmp` (área de escrita atômica) fica **dentro** do volume, para o rename não cruzar dispositivo.
- **Migração:** `app`/`prepare-watch` parados, `tar` de `./data` (sem `out`, `bench`, `tmp`, `journal`) para o volume em 10 s; **56/56 arquivos com sha256 idêntico** (1008 MB). `b3o metrics --date 2026-11-27` no volume reproduz os mesmos sha256 de partição do bind (`13c4e0f198aa…`, `a89ecdc1dc41…`, `c7e3906024c5…`). Health depois: `last_session` 2026-11-27, modelo 8, sem mismatch, `last_error` nulo; `prepare-watch` ciclou (304, 0,2 s).
- **Medido (mesma sessão, VM sem reiniciar):** `metrics --date` 14 → **9 s**; `chain` PETR4 0,54 → **0,17 s**; `/api/t/PETR4` 1,24 → **0,52 s**; `/api/screen` 0,55 → **0,28 s**; `b3o health` CLI 2,26 → 2,06 s (dominado por cálculo). Com a VM recém-reiniciada o bind ainda não tinha handles acumulados; a vantagem do volume cresce com o uso.
- **Consequência:** o lake não aparece mais no Explorer; inspecionar é por container (`podman compose run --rm test …`). Backup: `podman volume export b3-opcoes_b3o-lake -o b3o-lake.tar`. `compose down` preserva o volume; **`compose down -v` apaga o lake** (reconstruível por `prepare --year` 2024–2026 + `metrics --backfill`, ~1 h). A cópia antiga em `./data/*` no host fica parada e desatualizada — não é lida por nenhum serviço. O staging da ADR-071 vira cópia desnecessária de ~1 s; fica.
- **Revisar em:** troca de máquina/runner, ou se o Podman passar a servir o bind sem 9p.

## ADR-073 — ambiente: imagem única, restart, healthcheck, PostgreSQL com major fixo e COTAHIST ordenado por data

- **Data:** 2026-11-30 · **Status:** aplicada (pedido do dono) · **Custo de reverter:** baixo
- **Contexto:** depois da ADR-072, a revisão do compose achou: `app` e `prepare-watch` construíam **duas imagens** do mesmo alvo (`b3-opcoes-app`, `b3-opcoes-prepare-watch`), e um podia rodar código mais velho que o outro; só o `prepare-watch` tinha política de restart — quando a VM reiniciou em 30/11, `app` e `db` ficaram fora; o `app` não tinha healthcheck; `postgres:latest` sobe de major sozinho e o volume não abre sem `pg_upgrade`; o `raw_cotahist` era gravado na ordem do arquivo da B3 (por instrumento, armadilha 4), então nenhum `refdate = ?` podia podar row group.
- **Decisão:**
  1. `x-runtime` declara `image: localhost/b3o-runtime:latest`; `test`/`dev` usam `localhost/b3o-dev:latest`. O prefixo `localhost/` impede o Podman de procurar em docker.io.
  2. `restart: unless-stopped` em `app` e `db` (o `prepare-watch` já tinha; `prepare` é one-shot e não tem).
  3. Healthcheck do `app`: `GET /api/health?probe=1` por `urllib` (30 s, timeout 15 s, `start_period` 60 s — a 1ª chamada monta o Health inteiro, ~2 s).
  4. `postgres:19` — o major que está no volume `b3o-postgres` (`PG_VERSION` = 19, conferido). A tag do major segue recebendo patches. **Exceção à política "sempre latest" (ADR-008) para o banco**: subir de major é decisão consciente, com dump/restore ou `pg_upgrade`.
  5. `write_cotahist_year` grava em streaming como antes e, antes de publicar, reescreve o tmp ordenado por `refdate, tpmerc, ticker, maturity, strike, distribution_id` e, no desempate, todas as colunas (ordem total → sha256 determinístico), via DuckDB (`memory_limit` 900 MB, spill em `/tmp`) → `ParquetWriter` snappy com o schema canônico. Contagem conferida de novo depois da ordenação.
- **Prova (cópia do lake, `data/out/adr073-proof/`):** `prepare --year` 2024/2025/2026 com o código novo (exit 0) e comparação por multiconjunto (`EXCEPT ALL` nos dois sentidos) contra o lake oficial: `raw_cotahist` (2.579.247 / 3.134.513 / 3.605.783 linhas), `legs` e `strike_events` com **zero** linha a mais ou a menos. `metrics --backfill` (exit 0, 428 s) sobre a cópia: as **9 partições de métricas com sha256 idêntico** ao oficial. Row groups 26/32/37 → 42/51/59 (o leitor do DuckDB entrega lotes menores que 100 000), agora com faixas de `refdate` **sem sobreposição**. As partições ordenadas da prova foram publicadas no lake oficial (sha256 `dec129f2…`, `d45c17db…`, `de59ab57…`).
- **Medido:** ler um dia do `raw` 2026 5 → **3 ms**; `QueryService.options_on(2026-11-27)` 109 → **96 ms**; `b3o health` sem mudança (2,1–2,3 s, cálculo). **O ganho é pequeno** — depois da ADR-072 o DuckDB já varria o ano em 5 ms; o dono decidiu manter pela organização (dia contíguo no arquivo). O `prepare --year 2026` da prova levou 485 s contra ~320 s em rodadas anteriores, mas incluiu rede (OI/taxas) e não isola o custo da ordenação — medir no próximo arquivo novo.
- **Consequência:** consumidor do `raw_cotahist` não pode depender da ordem física (nenhum dependia: `build_legs` e o B2 agrupam e ordenam). Mudança de I/O: `model_version` não sobe. Mudou código do backend → `podman compose build app` reconstrói a imagem dos três serviços de runtime; depois `podman compose up -d app prepare-watch`.
- **Revisar em:** novo major do PostgreSQL; se o `prepare` ficar lento por causa da ordenação.

## ADR-074 — TLS no próprio processo (uvicorn --ssl-*) e `tailscale serve` falando https com a app

- **Data:** 2026-11-30 · **Status:** aplicada e **alterada pela ADR-075** (o TLS passou a ser opt-in; o padrão voltou a ser HTTP local) · **Custo de reverter:** médio (voltar `ports`/`command` do compose, `tailscale serve --https=8443 http://127.0.0.1:8083`)
- **Contexto:** desde a ADR-037 o HTTPS era terminado só pelo `tailscale serve` (8443 → `http://127.0.0.1:8083`); a aplicação falava HTTP puro. O dono pediu TLS no projeto, escolhendo explicitamente `uvicorn --ssl-*` em vez de proxy/edge externo.
- **Decisão:**
  1. O `app` (e o `dev`) sobe `uvicorn b3o.api:app --port 8443 --ssl-certfile /certs/<domínio>.crt --ssl-keyfile /certs/<domínio>.key`. Um processo, uma porta (D15 preservado): **não** existe mais listener HTTP — `http://127.0.0.1:8443` responde conexão vazia, e isso é a prova de que não há queda silenciosa para HTTP.
  2. Certificado = `tailscale cert` para o nome da tailnet (`B3_TLS_DOMAIN` no `.env`), gravado em `certs/` (bind read-only em `/certs`, fora do git). Script único: `scripts/https-cert.ps1` (`-Status`, `-Force`, `-NoRestart`); renova quando faltam menos de 21 dias e reinicia o `app` porque o uvicorn lê o arquivo no start.
  3. A porta do host passa a ser `B3_TLS_PORT` (default 8443), publicada **só em `127.0.0.1`**. Quem expõe continua sendo o `tailscale serve`, agora com upstream `https+insecure://127.0.0.1:8443` — TLS de novo no loopback, porque o certificado é do nome `*.ts.net` e `127.0.0.1` não casa com o hostname. A 443 (Funnel público do `realestate`) não foi tocada; `tailscale serve --https=8443 off` remove só o handler do b3o.
  4. `test` e `bench` recebem `B3_HTTP_URL`/`B3_MCP_URL` = `https://${B3_TLS_DOMAIN}:${B3_TLS_PORT}`. O nome `*.ts.net` resolve e a cadeia valida de dentro do container (medido: TLS 1.3, certifi aceita) — os smokes usam verificação normal, sem `--insecure`.
  5. Healthcheck do `app` passa a ser `https://127.0.0.1:8443/api/health?probe=1` com contexto sem verificação (loopback do próprio container, hostname do certificado é o da tailnet).
- **Prova (30/11/2026, sessão 2026-11-27, modelo 8):** `curl --resolve <domínio>:8443:127.0.0.1 https://<domínio>:8443/api/health` → **200**, `ssl_verify_result=0` (certificado validado); `http://127.0.0.1:8443/api/health` → **000 / empty reply** (sem HTTP); via serve (`https://<domínio>:8443`) → **200**; `GET /` → 200 `no-store` com `<meta name="b3o-session" content="2026-11-27">`; healthcheck do container `healthy`; **`mcp_smoke` 62/62, `structure_smoke` 93/93, `liquid_smoke` 24/24**. `scripts/https-cert.ps1 -Status` → expira 2027-02-18 (79 dias); `-Force` chamou o `tailscale cert` e ele devolveu "Public cert unchanged" (ele só reemite abaixo do `--min-validity`, então não há risco de estourar o limite do CA).
- **Consequência:** o certificado vale 90 dias e **não se renova sozinho** (diferente do serve, que renova o dele). Sem `scripts/https-cert.ps1` agendado, em ~2027-02-18 o PWA e o MCP passam a recusar a conexão; o script sai com código 2 (`-Status`) quando faltam menos de 21 dias. O `B3_APP_PORT`/8083 deixou de existir; o `B3_TLS_DOMAIN` é obrigatório no `.env` (sem ele o uvicorn falha ao abrir `/certs/.crt`). Não há chave privada no git (`certs/` no `.gitignore`), mas no bind do Windows os arquivos aparecem como `nobody` modo 666 — aceitável nesta máquina de um usuário, não em host compartilhado.
- **Revisar em:** se o dono quiser um único salto (app na borda, sem serve), o caminho é remover só `tailscale serve --https=8443` e publicar a porta no IP da tailnet — decisão separada porque muda a URL do celular; ou se o certificado for automatizado de outra forma (proxy com ACME).

---

## ADR-075 — HTTP local é o padrão; TLS vira opt-in (`B3_TLS=1`)

- **Data:** 2026-12-01 · **Status:** aplicada e **alterada pela ADR-076** (as duas portas viraram uma: HTTP e HTTPS na 8083) · **Custo de reverter:** baixo (voltar `ports`/`command`/`healthcheck` do compose e `B3_TLS=1`)
- **Contexto:** a ADR-074 trocou o HTTP por TLS na 8443 e removeu o listener de 8083. Na prática o uso local quebrou: o PWA/bookmark em `http://localhost:8083` continuava abrindo pelo **cache do service worker**, mas todo `/api` falhava `net::ERR_FAILED` (origem sem listener) e a tela repetia o hint de `VITE_API_BASE` — parecia API fora do ar, e a API respondia normalmente (`/api/s/BOVAM175/2027-01-15` → 200). Em paralelo existia trabalho não commitado para um certificado local (`scripts/local-cert.ps1`, CA própria com SAN para `localhost`/`app`), que exige instalar CA e manter certificado.
- **Decisão:**
  1. O `app` volta a falar **HTTP** por padrão, em `127.0.0.1:${B3_APP_PORT:-8083}` → `:8080` no container. `http://localhost` é **contexto seguro**, então PWA, service worker e escrita funcionam sem certificado e sem tailnet.
  2. O TLS da ADR-074 continua disponível, agora **opt-in** com `B3_TLS=1`: comando condicional, uvicorn `--ssl-*` na 8443. Sem `B3_TLS` a 8443 **não tem listener** (conexão recusada — falha explícita).
  3. Os dois certificados são intercambiáveis: `B3_TLS_CERT=localhost-local` + `scripts/local-cert.ps1` (sem tailnet) ou o cert da tailnet em `certs/<B3_TLS_DOMAIN>.crt|.key` + `scripts/https-cert.ps1`.
  4. Healthcheck condicional: HTTP em `127.0.0.1:8080` no padrão; HTTPS em `127.0.0.1:8443` com contexto sem verificação quando `B3_TLS=1`.
  5. Smokes (`test`/`bench`) usam `http://app:8080` por padrão; o `app` ganhou `app,app:*` na allowlist do MCP para aceitar esse Host. Com `B3_TLS=1`, `B3_HTTP_URL`/`B3_MCP_URL` sobrescrevem no `.env`.
- **Prova (01/12/2026, sessão 2026-11-30, modelo 8):** `GET http://localhost:8083/api/health` → **200**; `/api/screen` → **271 papéis, ok 151** (era 0 antes da correção do EXDEV); a mesma URL `http://localhost:8083/s/BOVAM175/2027-01-15` que mostrava o hint de API passa a renderizar a série com **zero** erro de console, sessão `2026-11-30`, ainda com o service worker antigo controlando a página; `mcp_smoke` **62/62** por `http://app:8080/mcp`; healthcheck do container `healthy`.
- **Prova do certificado local (01/12/2026, 11:09):** `scripts/local-cert.ps1` gerou CA `b3o-local-ca` (SKI) e folha `CN=localhost` (AKI, SAN `localhost`/`127.0.0.1`/`::1`/`app`/`host.containers.internal`/`host.docker.internal`/`*.ts.net`, válida até 2028-12-01) com cadeia em `certs/localhost-local.crt` e bundle `certs/ca-bundle.pem`. `curl --ssl-no-revoke --cacert certs/b3o-local-ca.crt https://localhost:8443/api/health?probe=1` → **200**, `ssl_verify_result=0`; sem a CA, schannel recusa por revogação desconhecida (CA própria não tem CRL). A CA foi instalada em `Cert:\CurrentUser\Root` (thumbprint `B5DF…`) e `-Status` passou a reportar `True`, mas o curl/schannel do Windows **ainda** devolve `CRYPT_E_NO_REVOCATION_CHECK` — só passa com `--ssl-no-revoke`; clientes Go/Node/Python não checam CRL por default. Com `SSL_CERT_FILE=/certs/ca-bundle.pem`, `httpx` de dentro do compose → **200** em `https://app:8443` e `mcp_smoke` → **62/62 critérios PASS**, sem `--insecure`.
- **Consequência:** o uso diário é local e não depende de tailnet nem de certificado; a 8443 fica reservada ao TLS opt-in. No celular, fora de `localhost`, o service worker exige HTTPS — aí é preciso `B3_TLS=1` e um certificado que cubra o hostname usado (o cert local cobre `localhost`, `127.0.0.1`, `::1`, `app`, `host.containers.internal`; **não** cobre IP de LAN). A 8080 do host continua sendo o Funnel de outro projeto e nunca deve receber o b3o.
- **Revisar em:** se o uso no celular voltar a ser requisito, decidir entre DNS+CA local cobrindo o IP da LAN, tailnet (ADR-074) ou um proxy com ACME.

---

## ADR-076 — HTTP e HTTPS na MESMA porta 8083 (multiplexador `b3o.localserve`)

- **Data:** 2026-12-01 · **Status:** aplicada (pedido do dono: "quero o http e HTTPS funcionando na porta 8083") · **Custo de reverter:** baixo (voltar `command`/`ports`/`healthcheck` do compose e remover `b3o/localserve.py`)
- **Contexto:** a ADR-075 deixou HTTP local na 8083 e TLS opt-in na 8443. O dono pediu HTTP **e** HTTPS na mesma porta 8083. Uvicorn (como qualquer servidor HTTP) escuta um protocolo por socket: TLS e HTTP no mesmo número de porta não coexistem sem inspeção do primeiro byte.
- **Decisão:**
  1. `b3o/localserve.py` é um multiplexador: escuta `0.0.0.0:8083` no container, lê 1 byte e:
     - `0x16` (TLS ClientHello) → termina TLS via `ssl.SSLObject` + `MemoryBIO` com o certificado de `certs/` e repassa HTTP em claro;
     - outro byte (método HTTP) → repassa em claro.
     Nos dois casos o backend é o uvicorn em `127.0.0.1:8080` (loopback), que continua sendo a única instância da app.
  2. No modo padrão o próprio `localserve` sobe o uvicorn no mesmo loop (uma imagem, um processo); o `dev` usa `--no-backend` e mantém `uvicorn --reload`.
  3. `B3_TLS=1` liga o lado TLS com o certificado local (`B3_TLS_CERT=localhost-local`) ou o da tailnet (`B3_TLS_DOMAIN`); `B3_TLS=0` deixa o mesmo socket só HTTP.
  4. A porta publicada é só `127.0.0.1:8083`; **8443 deixa de existir**. Healthcheck bate em `https://127.0.0.1:8083` (B3_TLS=1) ou `http://127.0.0.1:8083`; smokes usam `http://app:8083` e/ou `https://app:8083` (o SAN do certificado local cobre `app`).
  5. O `Host` é preservado (não reescrevemos cabeçalhos): a allowlist do MCP continua valendo.
- **Prova (01/12/2026, sessão 2026-11-30, modelo 8):**
  - Probe isolado (`--listen-port 18083 --backend-port 18080`): HTTP **200** e HTTPS **200** com `ssl.create_default_context(cafile=b3o-local-ca.crt)` no mesmo socket; `mcp_smoke` **62/62** em `http://…/mcp` e **62/62** em `https://…/mcp` (sem `--insecure`).
  - Compose final: `GET http://localhost:8083/api/health` → 200; `GET https://localhost:8083/api/health` → 200 **com verificação** (CA local confiável no Windows); `/s/BOVAM175/2027-01-15` abre nas duas origens com **zero** erro de console e sessão `2026-11-30`; `mcp_smoke` **62/62** por `http://app:8083/mcp`.
- **Consequência:** o endereço é um só (`localhost:8083`) e aceita os dois esquemas; HTTP não exige certificado e não há porta extra para lembrar. HTTPS exige a CA local confiável para não avisar (o `scripts/local-cert.ps1 -Install` é interativo). O shim adiciona um processo/socket e um ponto de terminação TLS em Python — não é proxy de borda e escuta só onde o compose publica. WebSocket/SSE do MCP passam porque o encaminhamento é byte a byte; HTTP/2 não é anunciado.
- **Revisar em:** se aparecer requisito de HTTP/2 ou de terminação TLS por SNI/host, trocar o shim por um roteador dedicado; ou se o custo de manter o multiplexador superar o ganho, voltar a duas portas (ADR-075).

## ADR-077 — métricas de papel em tabela própria, com `stock_version` (o `model_version` das opções não sobe)

- **Data:** 2026-12-01 · **Status:** aplicada · **Custo de reverter:** baixo (apagar `metrics_stock`/`corporate_actions`/`lending`/`fx` e o estágio 9d; nada de opção depende delas)
- **Contexto:** a F15 precisa de ~60 colunas por `(sessão, papel)` — série ajustada, indicadores, distribuição, beta, proventos, aluguel, atividade em opções — que não existem em `metrics_series`/`metrics_underlying`/`metrics_term`. Gravá-las nas tabelas existentes obrigaria a mexer em `model_version` (8) e a refazer o backfill de opções por um dado que não é de opção.
- **Decisão:**
  1. Tabelas novas `metrics_stock`, `corporate_actions`, `lending`, `fx`, com o mesmo layout das métricas (`<tabela>/year=AAAA/part-0.parquet`), merge por `refdate` e escrita atômica no diretório de destino.
  2. `STOCK_VERSION` é a versão da F15, constante em `store/stock.py` (reexportada por `metrics/stock.py` para não criar ciclo de import com `query/service.py`). Começou em **1**; hoje **2** (ADR-083). Mudou fórmula → sobe a versão → `b3o stock-metrics --backfill` com o `prepare-watch` parado.
  3. Universo = `prepare_state.universe` **atual** ∪ {`IBOV11`}, aplicado a todas as sessões em que o papel tem barra; leitura de data passada leva `universe_is_current`.
- **Por quê:** menor escopo e mais reversível; o histórico de opções fica intocado (medido: sha256 de `metrics_series`/`underlying`/`term` idêntico antes/depois do backfill).
- **Consequência:** viés de sobrevivência — papel que saiu do universo atual não tem histórico em `metrics_stock` (fica `stock_metrics_missing`, nunca zero). Backfill completo custa ~110 s (177.004 linhas, 728 sessões, 271 papéis). `health.f15.stock_metrics.mismatch` acusa versão trocada e o incremental recusa gravar mistura de versões.
- **Revisar em:** quando o produto precisar de universo por sessão (hoje `prepare_state` é um retrato só) ou de métricas de papel fora do universo atual.

## ADR-078 — série ajustada por escala e provento, sem look-ahead; provento é evento de preço, não fundamento

- **Data:** 2026-12-01 · **Status:** aplicada · **Custo de reverter:** médio (recalcular `metrics_stock` inteiro ao mudar qualquer regra do ajuste)
- **Contexto:** indicadores gráficos e beta exigem série contínua. Há duas fontes de escala (fator do B2 em `strike_events`; `corporate_actions` declarado) e duas de provento em dinheiro (declarado da B3; `delta_strike` do B2, que é **magnitude** em centavos). As duas discordam em alguns papéis.
- **Decisão:**
  1. Ordem do algoritmo do contrato §4.1: barras brutas → `f_e = 1 − D_e / C_raw_prev(e)` (com o fator de escala do mesmo dia, se houver) calculado para **todos** os eventos antes de aplicar qualquer fator → provento acima de 30% do preço não é ajustado (`dividend_suspicious`) → visibilidade (`ex_date <= d` **e** `published_on <= d`) → produto por sufixo (a barra do evento já está na escala nova) → `K_d`.
  2. Provento declarado vence o do B2 na mesma data (soma dos declarados); divergência acima de R$ 0,01 marca `dividend_source_mismatch` e **não** é "consertada".
  3. `K_d` = produto dos eventos posteriores à sessão; a série como se via em `d` é a final dividida por `K_d` (campos invariantes idênticos, `_brl` divididos). Exceção: `published_on > ex_date` → caminho lento (ADR-083).
  4. `unexplained_gap` em `|ln(O_t/C_{t−1})| > ln(1,5)` sem evento na data; a janela que contém a barra sai `null`.
  5. Provento entra como **evento de ajuste de preço e de calendário** — nada de fundamento (P/L, dividend yield como tese): o yield TTM é descritivo, na escala da sessão.
- **Por quê:** a spec §6.6/§4.1 já fixava a precedência declarada > B2 e a magnitude do `delta_strike` (AGENTS); a ordem "todos os `f_e` antes de aplicar" é a única que não depende da ordem de iteração.
- **Consequência:** o JCP declarado é **bruto** e responde pela maior parte dos 12.481 `dividend_source_mismatch` do backfill; a soma bruta torna `div_ttm_brl` ~0,4% acima do B2 (VALE3 2026-08: R$ 1,7954 líquido contra R$ 1,76 do B2, R$ 0,04 não explicados).
- **Revisar em:** quando o dono decidir usar JCP líquido (muda `STOCK_VERSION`), ou se a B3 passar a publicar quantidade por ação que feche com o B2.

## ADR-079 — proventos declarados pelo endpoint não oficial da B3, com o que foi medido

- **Data:** 2026-12-01 · **Status:** aplicada · **Custo de reverter:** baixo (parar o estágio 7b; `strike_events` continua cobrindo provento)
- **Contexto:** a F15 precisa de data de publicação (para não usar dado futuro) e de eventos de escala de papéis sem opção — o B2 só datava o que tinha série líquida e nunca dava `published_on`.
- **Decisão:** `ingest/corporate_actions.py` lê `…/listedCompaniesProxy/CompanyCall/GetListedSupplementCompany/{b64}`, que devolve **JSON puro, lista com 1 objeto**, chaves `cashDividends`/`stockDividends`/`subscriptions`. Datas `DD/MM/AAAA`, números com vírgula. Tabela `corporate_actions` com chave natural `(isin, kind, last_date_prior, amount_brl, factor)` e merge que nunca apaga (série histórica reprodutível). `price_factor = 100/(100+factor)` para `DESDOBRAMENTO`/`BONIFICACAO`; `GRUPAMENTO` fica `null` + `unknown_factor_convention` (convenção não medida); rótulo fora da tabela → `other` + `unknown_labels`, guardando `label_raw`.
- **Por quê:** é a única fonte pública com `approvedOn` (publicação) e com `factor` de evento de ação; medido: 7 chamadas seguidas devolveram 200, sem 403/429.
- **Consequência:** units (TAEE11/KLBN11) **não aparecem** — só ISIN de ON/PN; `ticker` é resolvido por ISIN no `raw_cotahist` e 286 linhas ficam com `ticker` nulo (`unmapped` no `health`). `totalNumberShares` existe e **não é free float** (não usar). O endpoint não é oficial: pode sumir, e aí o provento volta a depender do B2.
- **Revisar em:** se o endpoint mudar/quebrar, ou se a CVM/B3 publicar um arquivo estável de proventos com publicação.

## ADR-080 — aluguel pelo BDI: `BTBLendingOpenPosition` + `BTBLoanBalance`, janela D-21, sem backfill

- **Data:** 2026-12-01 · **Status:** aplicada · **Custo de reverter:** baixo (parar o estágio 8c; `lent_*` fica `null` + `lending_unavailable`)
- **Contexto:** "quanto do papel está alugado" não existe no COTAHIST. O BDI publica posições em aberto e empréstimos registrados, mas só nos últimos 21 dias e **sem** nome de tabela no `open_interest.py`.
- **Decisão:** nomes vindos de `GET /bdi/table/classifications` (`BTBLendingOpenPosition`, `BTBLoanBalance`), export CSV pelo mesmo POST do OI. `lent_qty` = `Saldo em quantidade do ativo` (ações, não contratos) de `BTBLendingOpenPosition`; `lend_rate_pct` = `Taxa tomador — Média ponderada` de `BTBLoanBalance` (já em %, `4,29%`). A linha **"Total"** de `BTBLendingOpenPosition` (a palavra está na coluna `Mercado`, índice 5) é descartada — somar todas as linhas **dobra** a quantidade (PETR4 236.201.388 → 472.402.776). `lent_days_to_cover` usa a média de `qty` das 20 sessões do lake, divisor 20 (convenção do F0.11); `lent_chg_*` usa datas da **fonte**.
- **Por quê:** é a única fonte pública com posição por série; somar por modalidade sem a linha Total é a leitura correta do arquivo (medido em 4.250 linhas).
- **Consequência:** fora da janela D-21 a fonte não existe: `lend_*` fica `null` + `lending_unavailable` (168.331 linhas do backfill — ausência honesta, não erro). Sem backfill além da janela.
- **Revisar em:** se o BDI ampliar a janela ou publicar histórico; enquanto isso, o `lent_chg_20d_pct` só existe quando a fonte tem as duas datas.

## ADR-081 — PTAX pelo SGS 1 em janelas curtas; agenda macro em YAML com fonte oficial por linha

- **Data:** 2026-12-01 · **Status:** aplicada · **Custo de reverter:** baixo
- **Contexto:** o beta cambial precisa de dólar diário; o calendário macro não tem API única e as páginas oficiais divergem em formato.
- **Decisão:** `ingest/fx.py` lê `api.bcb.gov.br/dados/serie/bcdata.sgs.1/dados` **sempre com `dataInicial` e `dataFinal`** e janelas ≤ ~10 anos (sem datas ou intervalo maior devolve **HTTP 406**); ponto decimal (`5.5501`), nunca `replace(".", "")`; sessão sem ponto usa o último valor anterior (convenção da Selic). `data/macro_calendar.yaml` (dentro de `src/`) só recebe data **lida em página oficial**, com `source` por evento e `valid_until` = a maior data que **todos** os tipos cobrem; `stale` é calculado fora do cache do `health` (depende do relógio).
- **Por quê:** 406 é falha explícita que o contrato exige (`SourceFailure` com dica), não zero; e data de calendário não pode ser inferida.
- **Consequência:** o YAML de hoje cobre FOMC 2026/2027, Copom 2027, IPCA 11/12/2026 e 14/01/2027 — **payroll fora** (BLS responde 403 ao `httpx`) e `valid_until: 2027-01-14` deixa `macro_calendar.stale = true` (é a verdade). `fx` tem 728 sessões / 732 pontos do SGS.
- **Revisar em:** quando o BLS/IBGE aceitarem requisição automatizada, ou quando o YAML precisar de 2027 H2.

## ADR-082 — tool `context`: seções, limites e o que ficou fora por decisão (ADR-024)

- **Data:** 2026-12-01 · **Status:** aplicada · **Custo de reverter:** baixo (remover a tool e a rota)
- **Contexto:** o agente precisa situar um papel antes de comentar uma opção. O risco é a leitura virar previsão — o portão do F1b já mostrou que esse uso como regra de decisão não passa (ADR-023).
- **Decisão:** `QueryService.context(ticker, date=None, sections=ALL_CONTEXT_SECTIONS, horizon_days=45)` com 11 seções (`price`, `technical`, `distribution`, `market`, `vol`, `dividends`, `events_ahead`, `options_activity`, `lending`, `history_position`, `changes`); HTTP `GET /api/t/{ticker}/context` e tool MCP `context` chamam o mesmo `context_payload`. Listas ≤ 8 (`earnings_moves`), ≤ 12 (proventos) e ≤ 60 (`events_ahead`, a `list_key` do truncamento); teto de 200 KB; `stock_version` **dentro de `data`** (o `envelope()` não muda). `iv_vs_rv_fwd` devolve `n`, mediana, p25 e p75 — **nunca** fração de positivos (seria taxa de acerto), com o rótulo "descritivo: janelas já fechadas; o mesmo teste como sinal não passou (ADR-023)". `history_position` compara o papel **com ele mesmo** (252 sessões); comparação entre papéis ficou **fora** (é ranking, ADR-024 item 3). `earnings_implied` devolve movimento absoluto implícito, com o rótulo "não é previsão".
- **Por quê:** uma camada de consulta só (HTTP == MCP, provado no `context_smoke`), nenhum campo novo é alvo/probabilidade, e o texto da tool diz explicitamente "não use para prever preço nem para escolher operação".
- **Consequência:** `events_ahead` é a única lista que pode truncar (flag no meta); papel sem `metrics_stock` na sessão responde `null` + `stock_metrics_missing`, não 500; `macro_calendar.stale` aparece na seção `events_ahead` como contexto, não como aviso de operação.
- **Revisar em:** se o dono pedir comparação entre papéis (exige revogar o item 3 da ADR-024 explicitamente) ou uma seção nova (cada uma precisa de verbete e de campo no smoke).

## ADR-083 — invariância à escala dos indicadores: empates de preço com tolerância relativa e caminho lento do `adjust_late_publication`

- **Data:** 2026-12-01 · **Status:** aplicada (sobe `STOCK_VERSION` para 2) · **Custo de reverter:** médio (volta a `STOCK_VERSION` 1 e o backfill; a prova do `K_d` volta a falhar)
- **Contexto:** a prova do atalho `K_d` (contrato §4.12) falhou em `adx14` com **1,1668746570521193e-3** (PETR4 2025-06-13) e em `open_gaps_60` com **1** (ITUB4 2025-02-03). Diagnóstico: o preço do lake é centavo inteiro vezes fator de ajuste, então `H_t−H_{t−1}` empatar exatamente com `L_{t−1}−L_t` e `L_t` tocar `H_{t−1}` são eventos **comuns** (3 empates em ~500 barras de PETR4); a comparação estrita decidia o empate pelo último bit da multiplicação pelo fator, e o Wilder de DX propagava o degrau (1,2e-3 depois de ~100 barras). Normalizar a série por uma constante positiva — feito dentro de `directional_index` — **não** resolve sozinho: o empate continua existindo nas duas escalas.
- **Decisão:**
  1. `directional_index` divide `H/L/C` pelo primeiro fechamento finito positivo (constante, sem unidade) antes de TR/DM/DX/ADX; os campos `_brl` continuam na unidade da série.
  2. Empate de DM com diferença **relativa** ≤ `1e-12` (`DM_TIE_RTOL`) vale 0 nos dois lados — é a regra "senão 0" do contrato §4.2, agora decidida sem depender do último bit. O mesmo no `open_gaps_60` (`GAP_TIE_RTOL`): tocar o extremo do dia anterior não é gap.
  3. Caminho lento do §4.1.6 implementado em `metrics/stock.py`: sessão `d` com `ex_date <= d < published_on` recalcula `adjust_bars(as_of=d)` + vetores, lê a posição de `d` (nunca a última barra) e **não** divide por `K_d`; a linha leva `adjust_late_publication`.
- **Por quê:** a tolerância só muda o caso em que os dois preços são iguais até 1e-12 relativo — dois preços distintos distam pelo menos um tick (~1e-4 relativo), então nenhum empate real muda de lado; e o caminho lento é a definição do contrato para o dado torto, não uma escolha.
- **Prova (01/12/2026):** `scripts/f15_slow_path.py --all` com PETR4, VALE3, ITUB4 (provento) e SBSP3 (escala), 46 sessões: pior diferença **3,801403636316536e-13** contra tolerância 1e-9, `close_brl` idêntico em todas; antes da correção o mesmo conjunto dava 1,17e-3. Caminho lento exercitado com um provento real republicado 8 dias depois em memória: `div_ttm_brl` cai exatamente os R$ 0,29642144 do provento e a razão dos `ret_20d` (lento/atalho) = `f_total/f_outros` = 0,9902663331013041 (diff 0). Backfill: 177.004 linhas, 728 sessões, 107,7 s, `metrics_*` com sha256 idêntico; `--date` 2× reproduz o byte do backfill.
- **Consequência:** `adx14`/`±DI` e `open_gaps_60` mudam em ~1e-3 e ±1 unidade nas sessões com empate — por isso a versão sobe e a tabela inteira é recalculada. O merge da partição passou a ler com `schema=` explícito: sem isso o filho da lista `flags` saía `element` no `--date` e `item` no backfill (bytes diferentes, valores iguais) — **sha256 de partição não prova valor**; a prova de valor é `EXCEPT ALL` nos dois sentidos ou o `f15_slow_path`.
- **Revisar em:** se aparecer outro indicador com comparação de preço quantizado (a tolerância vale só onde foi medida), ou se a B3 publicar de fato `published_on > ex_date` e o caminho lento começar a rodar no incremental.

## ADR-084 - `unexplained_gap` anula por janela, mas gap de mercado não anula; escala declarada de volta (`STOCK_VERSION` 3)

- **Data:** 2026-12-01 · **Status:** aplicada (sobe `STOCK_VERSION` para 3) · **Custo de reverter:** médio (volta à versão 2 e refaz o backfill; os campos contaminados por salto idiossincrático voltam a ser publicados)
- **Contexto:** a revisão independente da F15 (F15.17, `docs/relatorios/2026-12-01-f15-revisao.md`, achados 3 e 4) mediu dois desvios do contrato §4.1: (a) `_declared_events` filtrava `kind in CASH_KINDS`, então `split`/`bonus`/`reverse_split` de `corporate_actions` — a fonte de **escala** declarada do §4.1 — nunca entravam e o ramo de `price_factor` do `_events_for` era código morto; (b) `unexplained_gap` só marcava a barra do dia e publicava normalmente retornos, RSI, ATR, ADX, %B, beta, skew, drawdown e os níveis `_brl` das 252 barras — 68 linhas com a flag, cada uma contaminando até 252 sessões seguintes.
- **Decisão:**
  1. `_declared_events` devolve qualquer linha declarada com `ticker` e `ex_date` não nulos; o filtro de **dinheiro** (`dividend`/`jcp`/`income`) fica no `_events_for`, onde o `CashEvent` é montado. `amount_brl == 0` deixa de ser tratado como ausência (`is not None`).
  2. Todo campo cuja **janela documentada** (§4.2–§4.4; `_FIELD_WINDOWS` em `metrics/stock.py`) contém a barra de `unexplained_gap` sai `null` **com a mesma flag**, até a barra sair da janela.
  3. **Exceção — gap de mercado:** se ≥ **5 papéis** têm `unexplained_gap` na **mesma sessão** (`MARKET_GAP_MIN_PAPERS`), o salto é movimento do mercado e o campo **não** é anulado; a flag continua na linha do dia. No lake (01/12/2026): **8 sessões** com gap — 2026-10-26 com **45 papéis** (choque real, ADR-034) e **7 sessões com 1 papel cada**. A definição usada é a do §4.1.8 do ajuste (`|ln(O_t/C_{t−1})| > ln 1,5` sem evento) aplicada à série ajustada, contada por sessão — não é o critério de "abertura ≤ 0,60" da ADR-034 (que dá os mesmos 45 em 26/10, mas mede outra coisa).
  4. A atividade em opções (§4.7) passou a ser calculada por sessão (`_options_activity_by_session`): lê `options_on(dia)`, chama `options_activity` por papel do universo e descarta as linhas — guardar as linhas das 748 sessões (12.202/dia) estourava a memória da VM sem swap (exit 137, `global_oom`).
  5. `context` lê `metrics_stock` filtrada por ticker no DuckDB (`read_metrics_stock(..., ticker=...)`), e não a tabela inteira por requisição.
  6. `context_payload` publica `events_ahead` (lista vazia) mesmo quando a seção não é pedida e leva o total **pré-corte** para `meta.truncated`; `events_ahead` de sessão passada rotula resultado futuro como `estimated`; `vol` repassa `rv_shock_date`/`rv_shock_share_pct`; `changes.vol_rel_20_x` é **diferença**; as flags `warmup_short`, `window_short`, `flat_window`, `universe_is_current`, `roundtrip_unavailable` e `macro_calendar_stale` passaram a ser emitidas onde a spec manda; `health.f15.stock_metrics.mismatch` é `false` com a tabela vazia (ausente tem código próprio).
- **Por quê:** a janela é o alcance com que a barra entra no número — publicar o número com uma barra impossível dentro é zero silencioso disfarçado; mas anular o universo inteiro por 252 sessões por causa do choque de 26/10 seria apagar dado real que a ADR-034 ratificou e que o produto usa para contexto. Separar gap **idiossincrático** (papel sem evento) de gap **de mercado** é a distinção que o dado sustenta: 45 papéis num dia contra 1 em cada uma das outras 7 sessões.
- **Prova (01/12/2026):** backfill `b3o stock-metrics --backfill` com a `app` parada: **177.004 linhas · 728 sessões · 271 papéis · 112,9 s**, tudo `stock_version = 3` (a v4, com a ordem das flags de janela, refez em **110,0 s** — ver ADR-086); `metrics_series`/`underlying`/`term` com sha256 **idêntico** ao de antes (`f15ctx-hash-v3-before.json`); `--date 2026-11-30` 2× e o backfill com o **mesmo** sha na partição de 2026 (`ba78553e98b46ff9…`) e nas de 2024/2025; `f15_slow_path.py --all` **46 casos, pior 3,80e-13** (tolerância 1e-9) e `close_adj_brl × close_brl` pior **7,1e-15**; `f15_recalc.py` pior **2,49e-14** (tolerância 1e-6); `BOVA11 beta_252` = **0,9912750926495772**. Flags do backfill v3→v4: `unexplained_gap=1243`, `window_short=66089`, `warmup_short=22728→22754`, `flat_window=157→29`, `dividend_source_mismatch=12481`, `lending_unavailable=168331`, `benchmark_missing=100223`. `--date` 2× e o backfill da v4 com o mesmo sha (`efe890777b956329…` em 2026).
- **Consequência:** 1.243 linhas têm campo anulado por gap idiossincrático (janela de até 253 barras) e 26/10 não anula nada. O número de linhas com a flag cai de **68 (v2) para 52 (v3/v4)**: a escala declarada explica **16** delas (23 sessões → 8). Números de referência da sessão 2026-11-30 (PETR4/VALE3/ITUB4) **não mudaram** com a versão 3 nem com a 4. `STOCK_VERSION` próprio continua sem tocar `model_version` (8).
- **Revisar em:** se aparecer um segundo dia de choque com ≥ 5 papéis (a regra é por sessão e não tem memória), ou se o dono decidir tratar 26/10 como caso especial explícito em vez de regra geral.

## ADR-085 - arestas do contrato F15 deixadas explícitas: nomes de percentil, `max_drawdown` com 253 barras e `IBOV11` em pontos

- **Data:** 2026-12-01 · **Status:** aplicada (nomes e janela) + 1 pendência do dono · **Custo de reverter:** baixo (é documentação; renomear campo de API exige mudar `context` + glossário + smoke)
- **Contexto:** a revisão da F15 apontou três arestas do contrato §3.1/§4.3/§1.11 (achados 12, 13 e 20) que não são bug de cálculo, mas ambiguidade entre contrato e código. Nenhuma delas muda número; as duas primeiras foram decididas por escrito, a terceira é decisão do dono.
- **Decisão:**
  1. **`max_drawdown_252_pct` exige 253 barras** (o contrato §4.3 diz "janela de 252 retornos; mínimo 120", mas o próprio campo pede "as últimas 253 barras" — 252 retornos precisam de 253 preços). Com 120–252 barras o campo sai `null` (conservador) e `window_short` diz por quê. Não se calcula sobre janela parcial: um drawdown de janela curta não é comparável com o de 252.
  2. **Os nomes `atr14_pct_pct_252` e `vol_rel_20_pct_252` ficam como estão.** O sufixo é `{campo}_pct_252` ("percentil do campo em 252 sessões"); no `atr14_pct` isso duplica a unidade no nome, mas renomear agora quebraria o contrato §6/§15.8, o glossário e o `context_smoke` por um ganho cosmetico — e o nome continua dizendo a verdade: o campo é `atr14_pct`, o número é um percentil. Se o dono quiser `_rank_252`/`_pos_252`, é uma mudança de contrato (e de API) a fazer de uma vez, com o glossário.
  3. **`IBOV11` publica o nível do índice em campos `_brl` (`close_brl`, `high_252_brl`, `low_252_brl`, donchian)** — **pendência do dono, não mexida aqui.** O índice está em **pontos** (o fechamento de 175.492 não é R$ 175.492) e o `AGENTS.md` já registra isso; o contrato §1.11 diz que o `IBOV11` "só recebe campos de preço/técnicos", sem definir a unidade. As opções são `null` nos `_brl` do índice (perde-se o donchian do Ibovespa) ou manter o nível em pontos com rótulo/flag própria. Enquanto o dono não decidir, o número fica como está: é o benchmark do beta e os campos `_brl` dele não entram em comparação entre papéis (§4.10 mantém comparação entre papéis fora da fase).
- **Por quê:** aresta ambígua não documentada é rediscutida a cada revisão; e renomear campo de API sem decisão do dono é o tipo de mudança gratuita que quebra consumidor.
- **Consequência:** `context` da `IBOV11` devolve `close_brl = 175.492…` (pontos) até a decisão; `max_drawdown_252_pct` fica `null` em papel com 120–252 barras (com `window_short`). Nenhuma linha da tabela mudou por causa desta ADR.
- **Revisar em:** quando o dono decidir a unidade do índice (é a única pendência) ou quando algum consumidor precisar de `max_drawdown` em janela curta.

## ADR-086 - rótulo de janela antes do gap, alcance dos indicadores recursivos e prova do atalho

- **Data:** 2026-12-01 · **Status:** aplicada (sobe `STOCK_VERSION` para 4) · **Custo de reverter:** baixo (volta à 3 e refaz o backfill; as flags de janela voltam a ser decididas depois do anulamento)
- **Contexto:** a re-revisão da F15 (`docs/relatorios/2026-12-01-f15-revisao-2.md`, R1, R2 e R5) mostrou três coisas que a revisão 1 não pegou: (a) as flags `window_short`/`warmup_short`/`flat_window` eram decididas **depois** do anulamento por gap, então um `bb_pct_b` anulado pelo gap ganhava `flat_window` ("desvio-padrão zero") — medido: **128 de 157** linhas com `flat_window` também tinham `unexplained_gap`; (b) RSI, ATR, ADX/`±DI` e MACD são Wilder/EMA recursivos sobre a série inteira, então a "janela" de `_FIELD_WINDOWS` é o aquecimento publicado, não o alcance da barra; (c) o `f15_slow_path.py` contava "gap de mercado" pelas linhas **gravadas com a flag** (que incluem as contaminadas) em vez do dia do gap, divergindo do pipeline.
- **Decisão:**
  1. As três flags de janela passam a ser decididas **antes** do anulamento por gap: a flag diz o motivo do `null` (janela curta, aquecimento, desvio zero) e o gap tem a própria flag. `flat_window` caiu de **157 → 29** linhas no backfill da v4; `warmup_short` subiu de 22.728 → **22.754** (as linhas com RSI publicado e < 100 barras que o gap anulava deixavam de receber a flag).
  2. Os indicadores **recursivos** mantêm a janela declarada como aquecimento e **não** são anulados "para sempre" depois de um gap. Dois números, medidos com a fórmula declarada: **peso da barra** `n` atrás = `α(1−α)^(n−1)` e **cauda** (tudo o que é mais velho que `n`) = `(1−α)^n`. RSI/ATR/ADX (`α=1/14`): em 28 barras a barra pesa **0,966%** e a cauda **12,56%**; em 100 barras, **4,65e-5** e **6,05e-4**. MACD (`α=2/27`): em 26 barras a barra pesa **1,08%** e a cauda **13,5%**; em 34 barras, **0,58%** e **7,30%**. Anular indefinidamente puniria o histórico inteiro de um papel por um salto — e o número com cauda de 0,06% (100 barras) é mais honesto do que `null` para sempre. O resíduo é **declarado** aqui e no contrato §4.2; não é tolerância inventada, é a matemática do filtro.
  3. `scripts/f15_slow_path.py` conta o gap no **dia do gap**, por papel, como o pipeline (`_FIELD_WINDOWS`/`MARKET_GAP_MIN_PAPERS`), e não pelas linhas contaminadas.
- **Por quê:** flag que diz o motivo errado é pior que flag ausente — o consumidor lê "janela sem variação" onde a causa é um salto sem evento. E duas contagens diferentes da mesma regra (pipeline × prova) é como a prova passa a não provar nada.
- **Prova (01/12/2026, v4):** backfill **177.004 linhas · 728 sessões · 271 papéis · 110,0 s**, tudo `stock_version 4`; `metrics_series`/`underlying`/`term` com sha256 **idêntico**; `--date 2026-11-30` 2× e o backfill com o **mesmo sha** nas partições de 2024/2025/2026 (`efe890777b956329…` em 2026); `f15_slow_path --all` **46 casos, pior 3,801403636316536e-13** e `close_adj × close_brl` **7,105427357601002e-15**; `f15_recalc` **2,48e-14**; `BOVA11 beta_252` **0,9912750926495772**. Reconciliação do gap: **8 sessões** (26/10 com 45 papéis + 7 com 1) e **52 linhas**; com a fonte de escala morta (v2) eram **23 sessões / 68 linhas** — as **16 linhas** a mais eram salto de `split`/`bonus` sem evento do B2, que a v3 explica.
- **Consequência:** números de referência (PETR4/VALE3/ITUB4) **não mudam** — a v4 só mexe em flags. Restam três observações registradas, sem mudança de código: (i) `opt_volume_brl` da sessão continua `0.0` quando `options_on(day)` falha (a média virou `null` + `insufficient_history`, o volume do dia não — `no_call_volume` acompanha); (ii) o caminho lento pode ter gap que só existe na série lenta e não é anulado (hoje inalcançável: nenhum provento do lake tem `published_on > ex_date`); (iii) `market_gaps` depende do `prepare_state.universe` — um backfill futuro com universo menor pode reclassificar um dia antigo (coerente com o viés de sobrevivência do §3, mas é a única decisão da tabela que não é função só do lake).
- **Revisar em:** se aparecer um papel com gap e janela que justifique anular o recursivo (aí a decisão precisa de número, não de opinião); ou se o dono quiser o `opt_volume_brl` da sessão indisponível como `null` (muda contrato §4.7 e a flag).

## ADR-087 — F16: cobertura, custo e executabilidade (fases 0–E; F fora)

- **Data:** 2026-12-02 · **Status:** aplicada (decisão do dono: executar `docs/plano-cobertura-e-execucao.md` até a Fase E; F fora) · **Custo de reverter:** médio (o modelo 9 exige backfill; as demais são leitura/campos novos)
- **Contexto:** a verificação de 02/12/2026 mostrou que o produto descrevia bem e **não media** parte do que dizia medir: em 01/12, `iv_atm_30d` existia para **7 de 171** papéis, `days_to_liquidate` para **0 de 171** e havia **94 séries líquidas em 11.631**. A queda não aparecia no `health`; não havia conceito de custo; e nenhuma estrutura era checada contra a liquidez da perna.
- **Decisão:**
  1. Executar as fases **0 (visibilidade), A (escada do forward), B (dados), C (custo), D (executabilidade) e E (motor)**. A **Fase F** (protocolo de hipótese pré-registrada) fica **fora**: é calendário (30 sessões de diário e ≥ 10 previsões avaliadas), não código desta rodada, e o dono não a autorizou.
  2. **Piso de cobertura:** `IV_ATM_COVERAGE_LOW_PCT = 10,0` (% de linhas de papel com `iv_atm_30d`), declarado **antes** da Fase A e não reajustado depois do resultado (P-L). A flag é de sessão (`iv_atm_coverage_low`) e não anula campo de papel.
  3. **Critério de valor, não de cobertura:** subir cobertura aceitando forward ruim contaminaria IV, VRP, rank e z de uma vez. Por isso a Fase A só liga a escada quando o forward é rotulado (`two_pairs`/`carry`) e o forward de paridade rejeitado continua `null`; o piso não é razão para afrouxar a sanidade.
  4. O marco é **F16**, como proposto no plano; ele não reabre o portão F1b (ADR-023) nem a alegação preditiva.
- **Consequência:** a sessão passa a dizer quanta métrica tem (`coverage`), o forward diz de onde veio (`forward_method`/flags), a estrutura diz quanto custa e se as pernas existem, e o motor mede P&L descritivo. `model_version` sobe **8 → 9** só pela Fase A; as fases 0/C/D/E não gravam no lake.
- **Revisar em:** quando o dono decidir sobre a Fase F e o protocolo pré-registrado; ou se o piso de 10% precisar de revisão **antes** de nova medição (não depois).

## ADR-088 — escada do forward: 2 pares com carry a ±2 p.p., carry rotulado e restatements com modelo 9

- **Data:** 2026-12-02 · **Status:** aplicada (modelo 9, backfill integral) · **Custo de reverter:** alto (volta ao modelo 8 e refaz o backfill; a cobertura de `iv_atm_30d` volta ao penhasco)
- **Contexto:** `iv_atm_30d` caía de 57 para 7 papéis quando o vencimento seguinte a 30 dias não tinha forward (`forward_few_pairs`): `atm_interpolate_30d` só usa vencimento com `atm_iv`, e `atm_iv` exige forward aceito. O mesmo degrau acontecia um ano antes (2025-12-01 60 → 2025-12-02 7).
- **Decisão:**
  1. Com **3+ pares**, o caminho antigo fica intacto (cruzamento/OLS + `_carry_plausible`).
  2. Com **exatamente 2 pares**, o cruzamento é aceito só se o carry implícito ficar a **±`TWO_PAIR_CARRY_TOL = 0,02`** (2,0 p.p. a.a.) do carry da curva (`|ln(F/S)/T + ln(DF)/T| ≤ 0,02`). Método `two_pairs`, flag `forward_two_pairs`. O 2 p.p. é declarado antes da execução, não calibrado no resultado (P-L).
  3. Com **0/1 par** (ou 2 rejeitado), o forward é o **carry da curva com `q = 0`**: `F = S/DF = S·exp(−ln DF)`, método `carry`, flag `forward_from_carry`. `log_df` é negativo; `S·exp(ln DF)` daria o desconto, não o carry.
  4. **Nunca substituir** forward de paridade rejeitado por `_carry_plausible`: esse fica `null` + `forward_outlier`. A escada só preenche falta de par.
  5. A2 (vizinho mais próximo) **não foi necessária**: `atm_interpolate_30d` já usava o vizinho válido mais próximo; faltava o forward da ponta.
- **Restatements aceitos:** `iv_atm_30d`, `vrp`, rank/percentil, `rr25` e a IV das séries existentes ficaram **idênticos**; mudaram em poucos papéis `ts_slope_30_90` (VALE3 −3,231139 → −2,835436), `forward_30d`/`implied_div_yield_30d` (BBDC4) e `exp_move_1s`/straddle do termo, porque o bracket de 30/90 dias passou a incluir vencimento que ganhou forward; `rr25` de HAPV3 virou `null` (`skew_maturity = atm.front` mudou para vencimento sem 5 strikes na banda). É a regra do plano: fórmula mudou → `model_version` novo + backfill inteiro, sem misturar modelos no rank.
- **Medido (02/12/2026):** backfill **729 sessões, 545,5 s**, tudo modelo 9; `metrics_series` **7.850.808** (5.931.470 com IV); `metrics_term` **707.428** (`carry` 566.114, `crossing` 76.716, `none` 42.818, `ols` 17.230, `two_pairs` 4.550); `no_30d_bracket` 63.469 papel-sessões. Cobertura mediana **31 → 84** papéis (piso ≥ 80), pior sessão **5 → 40** (2025-03-10, 40/150), **0** sessões com ≤ 10 (antes 74), máximo **127**. Por ano: 2024 **77**, 2025 **84**, 2026 **96**. 2025-12-02 **7 → 58/164**.
- **Revisar em:** se o dono quiser `q` diferente de zero no carry (exigiria fonte de dividendo esperado) ou tolerância em preço em vez de % a.a.; nenhuma das duas sem medição nova.

## ADR-089 — tabela de custo oficial da B3, registro incluído, corretagem declarada e slippage proxy

- **Data:** 2026-12-02 · **Status:** aplicada (config `costs:` + `derive/cost.py`) · **Custo de reverter:** baixo (remover o bloco `costs:` faz o custo sair `null` + `cost_not_configured`)
- **Contexto:** não havia conceito de custo no código; `spread_brl` era coluna, não custo. Comparar estruturas sem custo é aritmética sobre preços que não se consegue negociar.
- **Decisão:**
  1. Tabela **oficial** da B3, conferida por fora em **02/12/2026**, com `source` e `as_of` no config: opções **0,0370%** negociação + **0,0275%** liquidação + **0,0695%** registro = **0,1340%** sobre o prêmio; à vista **0,00500%** + **0,02240%** (CCP) + **0,0026%** (TTA) = **0,0300%** sobre o financeiro. Fontes: `https://www.b3.com.br/pt_br/produtos-e-servicos/tarifas/listados-a-vista-e-derivativos/renda-variavel/tarifas-de-acoes-e-fundos-de-investimento/opcoes-de-acoes/` e `…/a-vista/`.
  2. **Registro entra** e é o maior dos três em opção: em PETRL44 com R$ 88,00, R$ 0,12232 contra R$ 0,06512 de negociação e R$ 0,04840 de liquidação (**51,9%** do bloco). Omitir seria subestimar o custo por um fator ~2.
  3. **Corretagem = R$ 0,00 por contrato de 100 ações** é **premissa declarada** do dono, não tarifa da B3 e não medição; `source` própria no config. Trocar por `null` faz o custo inteiro sair `null` + `cost_not_configured`.
  4. **Slippage** é **proxy declarado**: 0,05% do financeiro quando o pedido cabe no volume da série, 0,50% quando não cabe. Não é medição de impacto e não é zero no caso líquido.
  5. **Ida e volta = 2 travessias** (`ROUND_TRIP_CROSSINGS = 2`): emolumentos, corretagem e slippage duas vezes; spread **cheio** × quantidade (metade na entrada, metade na saída). `one_way_total_brl` publica a travessia única.
  6. **Nunca zero silencioso:** tarifa ausente → `None` + `cost_not_configured`; book de um lado → `None` + `no_book`; volume ausente → `None` + `volume_missing`; qualquer componente desconhecido deixa `total_brl = null` + `cost_incomplete`. `quantity <= 0` é `ValueError`.
- **Prova (PETR4, 01/12/2026):** PETRL44, 100 ações, prêmio R$ 88,00 → **R$ 7,32384** (spread R$ 7,00 + tarifas R$ 0,23584 + slippage R$ 0,088), **8,3225%** do prêmio; conta à mão campo a campo com diferença **0**. PETRA454 (`bid = 0`) → spread/total `null` + `["cost_incomplete", "no_book"]`. Estrutura só de ação → `no_premium`.
- **O que o módulo não faz:** preço de saída, impacto no book, exercício (a B3 cobra pela tabela de ações à vista) e IR. Custo de exercício e de rolagem ficam para outra fase.
- **Revisar em:** quando a B3 mudar a tabela (o `as_of` obrigatório é o alarme); ou se o dono trocar a corretagem/premissa de slippage.

## ADR-090 — executabilidade: gate opt-in, 409 `no_executable_legs` e proxy de volume que não bloqueia

- **Data:** 2026-12-02 · **Status:** aplicada (bloco `executability`, `liquid_only`, 409) · **Custo de reverter:** baixo (remover o gate e o bloco)
- **Contexto:** 94 séries líquidas em 11.631. Qualquer estrutura montada com séries sem book é ficção, mas o marcador `is_liquid` já existia e não bloqueava nada; papel com `n_liquid_series = 0` não tinha resposta própria.
- **Decisão:**
  1. `structure_eval` devolve **sempre** o bloco `executability`: por perna `is_liquid` (marcador §6.9 **gravado**, sem recalcular), `reason` (ordem da própria regra: `strike_zero`, `not_in_session`, `few_trades_5d`, `no_book`, `wide_spread`, `no_trade_today`, `illiquid_unknown`), `requested_brl`, `volume_brl`, `size_fits_volume`; no agregado `all_legs_liquid`, `executable`, `n_liquid_series` e `flags`.
  2. `liquid_only` (corpo do `POST /api/structure`, parâmetro da tool e `--liquid-only` do CLI) é **default `false`** e transforma o marcador em gate. Com `true`, perna de opção fora da §6.9 ou papel com `n_liquid_series = 0` e estrutura com opção → `no_executable_legs`, **HTTP 409** (conflito entre o pedido e o que a sessão permite, não erro interno).
  3. Papel sem série líquida **só bloqueia quando há perna de opção**: estrutura só de ação não depende da grade de opções.
  4. `size_above_volume` é **proxy de capacidade da sessão**, não impacto estimado, e **não bloqueia**: pedido acima do volume do dia é executável ao longo de mais sessões.
  5. `n_liquid_series` vem de `metrics_series` (mesma regra §6.9 gravada), nunca de `n_liquid_strikes` do termo nem de strikes distintos.
- **Prova (01/12/2026):** PETR4 **6 séries líquidas entre 603** (`PETRA45`, `PETRL436`, `PETRL44`, `PETRL464`, `PETRM427`, `PETRX653`); o gate aceita exatamente essas. ITUB4 **340 séries / 0 líquidas** → `no_executable_legs` quando há opção. Nenhum caminho devolve estrutura com perna ilíquida sem `illiquid_leg`.
- **Revisar em:** se o dono quiser o gate ligado por default (quebraria consumidor atual) ou o `size_above_volume` bloqueando (exigiria regra de impacto, que não existe).

## ADR-091 — dados da sessão: OI `null` + `oi_unavailable`, `Nenhum resultado` no aluguel e a data do IPCA

- **Data:** 2026-12-02 · **Status:** aplicada (OI e aluguel) + **1 pendência do dono** (limiar do macro) · **Custo de reverter:** baixo
- **Contexto:** a Fase B encontrou OI e aluguel parados em 30/11, `days_to_liquidate` 100% nulo e `macro_calendar` `stale`. A causa do OI era atraso de publicação (a sessão de 01/12 foi publicada depois do `prepare` de 01/12 22:42), não falha de fonte; o `bad_data` do aluguel era classificação errada de uma resposta vazia legítima.
- **Decisão:**
  1. **OI defasado continua `null` + `oi_unavailable`** (decisão do dono). **Não** se usa a última data disponível e **não** existe `oi_lag_sessions`: `days_to_liquidate` não atravessa sessão. O `health.oi_available_dates` diz a última data publicada.
  2. **`lending`:** as duas tabelas vazias com `Nenhum resultado` **não são** `bad_data`; `LendingResult.published = False`, o escritor **não é chamado** e o dia fica pendente para o próximo ciclo. `bad_data` é só o corpo com header e zero linha **sem** o marcador (export/parse torto).
  3. **`macro_calendar`:** a data do IPCA de referência 12/2026 foi corrigida de 2027-01-14 para **2027-01-12**, lida na página oficial do IBGE em 02/12/2026; `valid_until = 2027-01-12`, **41 dias**. O limiar de `stale` é **60 dias**, então `stale = true` **permanece** — o limiar não é atingível sem uma data oficial de fevereiro/2027.
  4. **A decisão do limiar fica com o dono:** esperar a publicação do IBGE ou rever os 60 dias. A regra não muda até a decisão; não se inventa data para cumprir critério.
- **Medido:** OI de **2026-12-01** publicado (38.434 séries, 3.041.224 bytes); **02/12** e **28/11** respondiam `Nenhum resultado` no momento da verificação. O `prepare` seguinte importa o OI publicado sem retry manual; a métrica da sessão, porém, só o consome com `b3o metrics --date` (medido: `days_to_liquidate` **0/171 em 01/12** contra **169/169 em 30/11** logo após o backfill). Rodado o `--date` (7 s), a sessão fechou **171/171** com `iv_atm_30d` inalterado (46/171).
- **Consequência:** `oi_available_dates` inclui a sessão quando a fonte publicou; quando não, o `health` explica com `oi_unavailable`, não com zero. O aluguel volta a andar sozinho no ciclo seguinte. O macro segue avisando `stale` com número, não com texto genérico.
- **Revisar em:** quando o IBGE publicar fevereiro/2027 (aí `valid_until` avança e `stale` cai) ou quando o dono decidir outro limiar.

## ADR-092 — motor de estratégia: uso descritivo do histórico, nenhuma regra escolhida e nenhuma nota

- **Data:** 2026-12-02 · **Status:** aplicada (biblioteca pura `derive/strategy.py`, `strategy_version = 1`) · **Custo de reverter:** baixo (o módulo não grava nada e não tem consumidor de produção)
- **Contexto:** o único backtest existente mede **rótulo** (`edge` futuro tem sinal certo?), não **estratégia** (a posição dá lucro depois do custo?). São objetos diferentes. O dono autorizou usar o histórico 2024–2026 **só para validação descritiva**, sem escolher regra olhando resultado.
- **Decisão:**
  1. O motor é puro e **não grava no lake**: `strategy_version` é a versão da matemática on-demand, como `structure_version`; não existe `model_version` de estratégia.
  2. Entrega `PositionSpec`/`LegSpec`, `PositionPath`/`LegPath`, `daily_pnl` (marcação por fechamento, custo de entrada/saída, hedge de delta opcional **com custo zero declarado**), `pnl_at_expiry`, `metrics` (P&L líquido, Sharpe, drawdown, P5, hit rate, turnover, capacidade), `capacity`, `position_vega_brl`, `cost_breakeven_vol_points` e as três baselines canônicas (`short_straddle`, `long_straddle`, `covered_call`).
  3. **Nenhuma regra foi escolhida** olhando o resultado; nenhuma saída ordena, sugere, pontua ou classifica estrutura por atratividade. Não se lê `signal_class` nem qualquer saída preditiva. Reabrir hipótese exige ADR e amostra fora da amostra (ADR-023/024).
  4. **Resolução de 1 ponto de vol** (`VOL_RESOLUTION_PTS = 1,0`) precisa acompanhar qualquer número medido por fechamento (ADR-018). `null` quando falta amostra, nunca zero silencioso.
- **Prova (01/12/2026, `scripts/f16_strategy_proof.py`):** payoff de cinco formas × `structure_eval` com diferença **0.0** em todos os pontos publicados; posição estática 100 PETRL44 (30/11 → 01/12) bruto R$ 9,00, custos R$ 1,64536 + R$ 3,66192, líquido **R$ 3,69272** (mão = motor); perna sem negócio marca 61,00 com `mark_stale` e P&L 0; pós-vencimento marca o intrínseco 177,00 com `settled_at_expiry`; break-even put caixa **3,5558106272030536 pts** e straddle **6,655181363331618 pts**; baseline ATM 18/12 K **42,41**, capacidade **9.679,546762589927×**. Varredura de identificadores: **zero** `ranking`, `score`, `recomend`, `sugest`, `best_`, `signal_class`, `premium_rich` e `premium_cheap`.
- **Consequência:** existe um objeto auditável para comparar uma heurística com a baseline dela **depois** do custo, sem transformar o histórico em confirmação. Não há rota HTTP, tool MCP nem CLI do motor nesta fase; a interface é script.
- **Revisar em:** quando o dono quiser expor o motor (rota/tool/CLI), ou quando houver protocolo pré-registrado (Fase F) para usar o histórico fora da amostra.

## ADR-093 — F17: a leitura da decisão é calculada na consulta, sem gravar fórmula nova

- **Data:** 2026-12-02 · **Status:** aplicada (P1 `d274ee1`, P2 `1105724`) · **Custo de reverter:** barato
- **Contexto:** o dono pediu que o b3o entregue toda informação relevante para decidir. Responder "o que olhar amanhã" exigiu 8 chamadas e ~260 KB (`docs/contratos/f17.md`).
- **Decisão:** os campos da F17 (filtros do `screen`, fluxo por série, `fronts`, `vol_clean`, `skew_pct`, `event_moves`, `changes`, `brief`) são calculados no `QueryService` a partir das tabelas existentes. `metrics_*` não muda, `model_version` fica **9** e `STOCK_VERSION` fica **4**. Toda resposta antiga, sem os parâmetros novos, sai byte a byte igual; campo novo em linha é aditivo e o `screen` só ganha bloco com `include=`. A ordem do `screen` só aceita chave neutra (`ticker`, `n_liquid_series`).
- **Por quê:** mais reversível; nenhum backfill; não mistura modelo no rank.
- **Consequência:** cada chamada paga o cálculo (medido: `screen?include=fronts,vol_clean,skew_pct` 0,93 s com 60 linhas). OI da sessão mais recente sai `null` + `oi_unavailable` até o BDI publicar.
- **Revisar em:** se o custo de leitura passar de 10 s em alguma rota, ou quando um campo virar insumo de métrica gravada.

## ADR-094 — F17: saída do choque em `p + W − 1` e percentil de skew em 252 sessões com ≥ 60 valores

- **Data:** 2026-12-02 · **Status:** aplicada no contrato (`fc2ca79`); percentil em implementação (P3) · **Custo de reverter:** barato
- **Contexto:** o contrato original dizia que o choque sai da janela de `W` em `p + W` e que o percentil exigia os 252 valores não nulos mais recentes. Medido no P2: (1) Yang-Zhang com `W` barras usa `W − 1` observações; perturbar a barra do choque muda a rv até `p + W − 2` e não muda em `p + W − 1`; (2) `rr25`/`bfly25` têm só 166–211 valores em 3 anos nos papéis líquidos, e a regra deixava o percentil nulo em 268 de 269 papéis.
- **Decisão:** `exits_on = p + W − 1`, mais 1 sessão por data ex dentro da janela (o código conta barras sem ex-div). Percentil de skew = valores não nulos dentro das 252 sessões do lake, exigindo **≥ 60** (mesmo piso do `_pct_252` do `context`), com `n_obs` publicado.
- **Por quê:** o campo tem que dizer o que o código faz; percentil sempre nulo não informa.
- **Consequência:** o percentil de skew usa janela mais curta que o da IV; quem compara os dois precisa do `n_obs`.
- **Revisar em:** F18.5 (skew com mais cobertura, modelo 10).

## ADR-095 — F17: movimento implícito até o evento pela variância a termo, sem previsão

- **Data:** 2026-12-02 · **Status:** provisória (P3) · **Custo de reverter:** barato
- **Contexto:** a decisão de swing depende de quanto o mercado precifica até Copom, FOMC, IPCA e resultado.
- **Decisão:** sessão de efeito por tipo (IPCA e FOMC no dia; Copom e resultado na sessão seguinte, resultado com `timing_assumed`); par de vencimentos com IV que cerca o efeito; `w = σ2²t2 − σ1²t1`; `implied_move = sqrt(w − σ1²(t2 − t1))` quando positivo, senão `null` + `no_excess_variance`; realizado nas até 8 ocorrências anteriores com o fechamento ajustado. Texto e verbete dizem que é o movimento de 1 desvio atribuído pela estrutura a termo, **não** previsão nem probabilidade.
- **Por quê:** é a medida padrão de mercado, calculável só com o que o lake tem.
- **Consequência:** evento sem dois vencimentos com IV em volta fica `null`; macro tem poucas ocorrências passadas no YAML (`few_occurrences`).
- **Revisar em:** depois de 30 dias de uso, comparando o implícito com o realizado.
- **Revisão de 03/12/2026 (P4) — vol de base do intervalo seguinte:** a fórmula original, `x = w − σ1²(t2 − t1)`, reduz algebricamente a `(σ2² − σ1²)·t2` e dá `null` sempre que o termo está invertido (σ do 1º vencimento ≥ σ do 2º); medido em 02/12: todos os eventos de VALE3 e PETR4 saíam `no_excess_variance`. Regra nova: `σ_base` = vol a termo do intervalo `(T2, T3]` (`σ_base² = (σ3²t3 − σ2²t2)/(t3 − t2)`), com `T3` = próximo vencimento com IV e `t > 0`; se uma sessão de efeito de outro evento da lista (earnings/copom/fomc/ipca do `events_ahead`, 45 dias) cair em `(T2, T3]`, ou `σ_base² ≤ 0`, ou não houver `T3`: `null` + `no_base_interval`. `x = w − σ_base²(t2 − t1)`; `implied_move = 100·√x` se `x > 0`, senão `null` + `no_excess_variance`. Campos novos `base_vol_pct` e `maturity_3`. **Status: provisória, `model_version` e lake intactos (só leitura).** Números medidos em 02/12/2026: conferência à mão do Copom de 09/12 (sessão de efeito 10/12) bate com a API em 6 casas — VALE3 T1 04/12, T2 11/12, T3 18/12, `fwd_vol` 29,901534, `base_vol` 29,954198, x = −6,25e−6 → `null` (`no_excess_variance`); PETR4 `fwd_vol` 30,454370, `base_vol` 33,007816, x = −3,2e−4 → `null`. Ou seja, a revisão **não** produz número para VALE3/PETR4 nessa data (o semanal de 11/12 tem vol menor que o de 18/12): `null` é a leitura honesta de "a estrutura a termo não atribui excesso ao evento". No `brief` (29 papéis com série líquida, 87 eventos em 10 pregões): 18 com `implied_move_pct` (ex.: BOVA11, Copom/FOMC/IPCA = 1,117%), 12 `no_excess_variance`, 3 `no_base_interval`, 54 `no_event_bracket` (papel sem 2 vencimentos com IV em volta).

## ADR-096 — F17: calendário macro pela sessão do lake e atualização só de fonte oficial

- **Data:** 2026-12-02 · **Status:** provisória (P3) · **Custo de reverter:** barato
- **Contexto:** `stale` e `next_event` usavam `date.today()` (contra a regra "a data vem do arquivo"), e o YAML era mantido à mão.
- **Decisão:** `stale`/`next_event` pela última sessão do lake; cobertura por tipo no `health`; `macro_calendar_expired` quando `valid_until < sessão`; `scripts/macro_refresh.py` só acrescenta data lida na fonte oficial (sondagem gravada em `data/out/f17-macro-fontes-*.json`); falha vai para `f15_failures` sem derrubar o ciclo. O limiar de 60 dias **não** muda.
- **Por quê:** nenhuma data inventada; o limiar é decisão do dono (pendência 1 da F16).
- **Consequência:** `stale` continua `true` enquanto o IBGE não publicar o IPCA de 2027.
- **Revisar em:** F18.4 ou quando o dono rever o limiar.

## ADR-097 — F18: o dono reabre anti-objetivos, com portão de fontes antes de qualquer código

- **Data:** 2026-12-02 · **Status:** ratificada pelo dono (direção); implementação pendente · **Custo de reverter:** médio
- **Contexto:** o dono decidiu incluir tudo o que ficou fora da F17: lacunas de dado, achados laterais, interface e as expansões que o plano tratava como anti-objetivo.
- **Decisão:** a F18 começa pela sondagem de fontes S1–S8 (`data/out/f18-fontes-*.json`). Item sem fonte `ok`/`partial` é **cortado e registrado**, nunca preenchido à mão. As regras do `AGENTS.md` continuam: o Python calcula, nenhum número nasce de LLM, EOD é o dado das métricas, falha explícita, `model_version` sobe a cada fórmula. Cada expansão tem a sua ADR (098–105) com o limite que a mantém dentro dessas regras.
- **Por quê:** "fonte antes de código" foi o que segurou o projeto até aqui (F0, F15.0).
- **Consequência:** a lista de Anti-objetivos do `PLAN.md` passa a apontar o que foi reaberto.
- **Revisar em:** fim da F18.
- **Revisão F18.1 (03/12/2026, sondagem `data/out/f18-fontes-2026-12-03.json`):** S1, S5, S6, S8 `ok`; S2, S3 `partial`; S4 e S7 `fail`. Cortados: preço vivo (ADR-101) e payroll. Copom sem leitor automático (fonte não sondada). Limites por item em `docs/contratos/f18.md` §1–§2.

## ADR-098 — ordenação do `screen` por métrica é apresentação (revisa a ADR-024 neste ponto)

- **Data:** 2026-12-02 · **Status:** ratificada pelo dono; implementação na F18.13 · **Custo de reverter:** barato
- **Contexto:** a ADR-024 deixou o `screen` em ordem alfabética para não virar ranking.
- **Decisão:** `sort` aceita `iv_atm_30d`, `iv_pct_252`, `vrp_rv20_pts`, `rr25_pct_252` e `days_to_liquidate`, asc/desc, com nota fixa no `meta`: "ordem de apresentação; não é recomendação nem classe de sinal". Sem score composto, sem corte "top N", sem combinar métricas.
- **Por quê:** ordenar por uma métrica é o que o usuário faria com a tabela na mão; o limite está em não criar nota.
- **Consequência:** a ADR-024 continua valendo para classe de sinal e score; só a ordem é liberada.
- **Revisar em:** se surgir pedido de score composto (exige reabrir o portão F1b).
- **Revisão F18.1 (03/12/2026, sondagem `data/out/f18-fontes-2026-12-03.json`):** sem fonte externa; mantida. `null` no fim da ordem, empate por papel (`f18.md` §6.1).

## ADR-099 — probabilidade neutra ao risco, com rótulo obrigatório

- **Data:** 2026-12-02 · **Status:** ratificada pelo dono; implementação na F18.14 · **Custo de reverter:** barato
- **Contexto:** "PoP" era anti-objetivo porque se lê como chance real de lucro.
- **Decisão:** `p_itm_rn = N(±d2)` do Black-76 com a IV, o forward e o `t` gravados da série; por estrutura, a probabilidade neutra ao risco de terminar além do breakeven com a IV ATM do vencimento. O nome termina em `_rn`, o verbete e a tool dizem "medida neutra ao risco, não é previsão", e nada é ordenado por ela.
- **Por quê:** é número de modelo, reproduzível à mão, e o mercado inteiro usa; o risco é de leitura, que o rótulo cobre.
- **Consequência:** a probabilidade herda o smile ignorado (IV de uma série ou ATM); o verbete diz isso.
- **Revisar em:** depois de 30 dias de uso.
- **Revisão F18.1 (03/12/2026, sondagem `data/out/f18-fontes-2026-12-03.json`):** sem fonte externa; mantida (`f18.md` §6.2).

## ADR-100 — histórico de estruturas só com pré-registro e amostra fora da amostra

- **Data:** 2026-12-02 · **Status:** ratificada pelo dono; implementação na F18.15 · **Custo de reverter:** médio
- **Contexto:** a ADR-092 deixou o motor da F16 sem rota e sem uso do histórico para escolher regra; o F1b mostrou o custo de olhar o resultado antes da hipótese.
- **Decisão:** `docs/preregistro/f18-estruturas.md` (estruturas, delta, prazo, regra de saída, custo, amostra 2024–2025 de desenvolvimento e 2026 fora da amostra) é commitado **antes** do primeiro `b3o struct-history`. A saída é distribuição de P&L líquido de custo por estrutura e papel, com resolução de 1 ponto de vol; sem classe, sem "melhor estrutura", sem otimizar parâmetro no mesmo dado (P-L).
- **Por quê:** é a única forma de o histórico informar sem virar confirmação.
- **Consequência:** mudar parâmetro depois de ver o resultado exige pré-registro novo e amostra nova.
- **Revisar em:** fim da F18 e a cada pré-registro novo.
- **Revisão F18.1 (03/12/2026, sondagem `data/out/f18-fontes-2026-12-03.json`):** sem fonte externa; mantida. Job roda com `app`/`prepare-watch` parados (memória da VM).

## ADR-101 — preço vivo só para marcar a Carteira, fora do lake

- **Data:** 2026-12-02 · **Status:** **cortada** em 03/12/2026 (fonte S7 falhou) · **Custo de reverter:** barato
- **Contexto:** a regra 2 do `AGENTS.md` diz que preço vivo, se existir, nunca entra em IV, grega, forward ou estrutura.
- **Decisão:** só entra fonte com **hora da cotação** e atraso declarado; sem isso o item é cortado. Tabela `live_quotes` separada do lake; a Carteira mostra a marcação viva com a hora; nenhum módulo de `metrics/` ou `derive/` lê a tabela (prova por grep na aceitação).
- **Por quê:** preço sem hora não marca nada; misturar com EOD quebraria o rank e o histórico.
- **Consequência:** a marcação viva e a EOD podem divergir no mesmo dia; a tela mostra as duas.
- **Revisar em:** F18.0 (se a fonte falhar, esta ADR vira "cortada").
- **Revisão F18.1 (03/12/2026, sondagem `data/out/f18-fontes-2026-12-03.json`):** **CORTADA.** S7 `fail`: `cotacao.b3.com.br` devolve a hora da resposta, não da cotação; brapi sem token cobre 4 ações, nenhuma opção, com `regularMarketTime` igual entre papéis (lote). A regra 2 do `AGENTS.md` fica como estava. Reabrir exige fonte com hora da cotação e cobertura de opção, sondada.

## ADR-102 — notícias são documentos IPE da CVM, sem resumo ou sentimento por LLM

- **Data:** 2026-12-02 · **Status:** ratificada pelo dono, condicionada à fonte S5 · **Custo de reverter:** barato
- **Decisão:** ingestão do IPE (fatos relevantes, comunicados, avisos) em `filings`, ligada ao papel pelo mapa CNPJ→ticker do F0; o produto mostra data de entrega, categoria, assunto e link. Nenhum texto é resumido, classificado ou pontuado por LLM no pipeline; papel sem mapa → `null` + `filings_unmapped`.
- **Por quê:** fonte oficial e auditável; regra 1 (nenhum número nasce de LLM).
- **Consequência:** sem notícia de imprensa; só o que a companhia protocolou.
- **Revisar em:** F18.0.
- **Revisão F18.1 (03/12/2026, sondagem `data/out/f18-fontes-2026-12-03.json`):** S5 `ok`, mantida com limite: só metadados + link; o arquivo anual chega com dias de atraso (03/12: última entrega 28/11) e o atraso é exposto (`filings_source_as_of`).

## ADR-103 — fundamentos calculados das demonstrações DFP/ITR da CVM

- **Data:** 2026-12-02 · **Status:** ratificada pelo dono, condicionada à fonte S6 · **Custo de reverter:** médio
- **Decisão:** ingestão das demonstrações (BPA/BPP/DRE/DFC) da última versão entregue até a sessão (sem look-ahead, mesma regra da `VERSAO` do calendário de resultados); indicadores em Python com fórmula e verbete (receita, lucro, margem, dívida líquida, PL, ROE, P/L com o preço EOD). Consolidado quando existir, senão individual, com flag. BDR/ETF/unit sem mapa → `null` + `fundamentals_unmapped`.
- **Por quê:** a CVM é a mesma fonte do calendário de resultados, já medida.
- **Consequência:** banco e seguradora têm plano de contas diferente; indicador que não se aplica é `null` com flag, não zero.
- **Revisar em:** F18.0.
- **Revisão F18.1 (03/12/2026, sondagem `data/out/f18-fontes-2026-12-03.json`):** S6 `ok`, mantida com limite: contas fixas só nos níveis padronizados; dívida bruta só quando `DS_CONTA` confirma (senão `null` + `debt_account_unmapped`); `ESCALA_MOEDA` normalizada.

## ADR-104 — skew no primeiro vencimento com ≥ 5 strikes na banda; fim do `signal_class`

- **Data:** 2026-12-02 · **Status:** ratificada pelo dono; implementação na F18.5/F18.6 · **Custo de reverter:** caro (backfill)
- **Contexto:** `rr25`/`bfly25` só existem em 166–211 sessões de 3 anos nos papéis líquidos, porque a banda exige 5 strikes no vencimento curto; `signal_class` ainda é calculado e gravado sem consumidor (ADR-023/024).
- **Decisão:** o skew passa a usar o primeiro vencimento com ≥ 5 strikes na banda, gravando `skew_maturity`; `signal_class` deixa de ser calculado (coluna nula). Sobe para **`model_version` 10** com backfill integral; nas sessões em que o vencimento do skew não muda, `rr25`/`bfly25` ficam iguais ao modelo 9.
- **Por quê:** a regra 6 manda subir versão e recalcular tudo; juntar as duas mudanças evita dois backfills.
- **Consequência:** skew de vencimentos diferentes entre sessões; o campo `skew_maturity` diz qual.
- **Revisar em:** F18.0 (medição S8 decide se o ganho de cobertura compensa).
- **Revisão F18.1 (03/12/2026, sondagem `data/out/f18-fontes-2026-12-03.json`):** S8 `ok`. **Regra revista:** fica o vencimento de hoje quando ele tem `rr25`; senão, o de `|t − 30/252|` mínimo com `rr25`. "Primeiro vencimento com ≥ 5 strikes" mudaria o vencimento em 350 das 10.330 papel-sessões que já têm `rr25`; a regra revista muda 0 e ganha os mesmos +9.649 (cobertura 8,74% → 16,9%). Grava `skew_maturity`/`skew_t` e flag `skew_fallback_maturity`; `front_*` continua do ATM.
- **Fecho F18.5/F18.6 (03/12/2026):** implementada no modelo 10 com backfill integral (**730 sessões**, exit 0). A prova independente (`backend/scripts/f18_5_proof.py`, sem `b3o`) compara o snapshot do modelo 9 com o lake novo: cobertura de `rr25` **10.330 → 19.979** (8,740386% → 16,904566%, +9.649), `rr25`/`bfly25` **iguais** nas 10.330 papel-sessões que já tinham valor (`EXCEPT ALL` 0/0), os três `front_*` iguais em todas as 118.187 linhas (`EXCEPT ALL` 0/0) e `signal_class` nulo em todas. Números em `data/out/f18-5-2026-12-03/compare.json`.

## ADR-105 — OI publicado depois do `prepare` é incorporado automaticamente

- **Data:** 2026-12-02 · **Status:** ratificada pelo dono, condicionada à fonte S1 · **Custo de reverter:** barato
- **Contexto:** o BDI publica o OI depois do COTAHIST; hoje o `days_to_liquidate` da sessão fica nulo até alguém rodar `b3o metrics --date` (F16).
- **Decisão:** o `prepare-watch` consulta o status de publicação do BDI; quando o OI de uma sessão que já tem métrica é publicado, roda o recálculo daquela sessão **uma vez**. `health` mostra `oi_pending_session`. A data nunca é forçada pelo calendário (AGENTS).
- **Por quê:** o recálculo é idempotente e já foi provado sem mudar IV (F16).
- **Consequência:** a mesma sessão pode ter `days_to_liquidate` nulo de manhã e preenchido à noite.
- **Revisar em:** F18.0.
- **Revisão F18.1 (03/12/2026, sondagem `data/out/f18-fontes-2026-12-03.json`):** S1 `ok`, mantida com limite: o status do BDI é por capítulo e `Republished` não é ausência — a prova de publicação é a página 1 da tabela com `pageCount > 0`, sondada no ciclo do `prepare-watch`.
- **Revisão F18.2 (03/12/2026):** o export CSV do BDI ficou preso para a sessão **02/12** (`ReadTimeout` em 3 tentativas de 120 s e numa sonda de 240 s), enquanto a **mesma tabela** pela página JSON respondeu 39 páginas de 1.000 linhas em **37 s** com os mesmos valores do CSV já gravado (3 séries conferidas). O importador passou a ter um plano B de **transporte** (página JSON → mesmos `OIRow`/`save_open_interest`); o `0` do JSON vira `null` porque o CSV escreve `-` (medido: zero zeros numéricos no lake inteiro). O caminho normal continua o CSV do `prepare`.

## ADR-106 — ficha de entrada: preço executável no `ask`/`bid`, ordem por métrica é apresentação

- **Data:** 2026-12-03 · **Status:** ratificada pelo dono (D1 e D4); implementação nas F19.1–F19.3 · **Custo de reverter:** barato
- **Contexto:** a ficha de entrada precisa de um preço que o usuário poderia ter pago/recebido na sessão, não de um meio de book largo e velho (ADR-017); e o funil pede ordem por métrica sem transformar ordem em recomendação.
- **Decisão (D1):** `entry_price_brl` = **`ask` da série** (quem compra paga o ask); sem book (`ask` ausente ou `≤ 0`) → **`close`** com a flag **`entry_from_close`**; no **lado vendido** o preço de entrada é o **`bid`**, pela mesma regra de ausência. A ficha não usa `mid` para inverter nada e não consulta preço vivo.
- **Decisão (D4):** a ordem da ficha **por métrica** é permitida como **apresentação** (estende a ADR-098/F18.13 ao `entry_sheet`), com `sort` neutro (`ticker`, `maturity`) ou por métrica e **`meta.sort_note`** fixa na resposta. `p_itm_rn` continua fora das chaves de ordem (ADR-099).
- **Por quê:** o book de fechamento da B3 é largo e frequentemente de um lado só; usar o `close` sem aviso fingiria execução. Ordenar é o que o usuário faria à mão; o limite está em não criar nota.
- **Consequência:** a ficha pode ter `entry_price_brl` nulo + flag quando não há `ask`/`bid` nem `close`; a nota de apresentação viaja em toda resposta ordenada por métrica.
- **Proibido, em todas as letras:** preço vivo; campo chamado sinal, nota, alvo ou chance de lucro; chamar série de "barata" ou "cara" como julgamento; ordem que classifique papel por mérito; `p_itm_rn` como chave de ordem.
- **Revisar em:** F19.15 ou se o dono mudar a convenção de preço de entrada.

## ADR-107 — MCP pode gravar só filtro salvo, pela mesma `QueryService`; filtro é lista de condições ligadas por E

- **Data:** 2026-12-03 · **Status:** ratificada pelo dono (D2 e D3); implementação nas F19.4–F19.6 · **Custo de reverter:** médio
- **Contexto:** a regra histórica era "Diário é HTTP-only" e o lake é imutável; o dono pediu para salvar filtros também pelo agente, sem abrir escrita de negócio no MCP.
- **Decisão (D2):** o MCP **PODE gravar**, mas **somente filtro salvo**, pela tool **`filter_save`**, chamando a **mesma `QueryService`** do `POST /api/filters`. O **PostgreSQL segue append-only** (editar filtro = nova versão, `archived_at` nunca apaga a anterior); o **lake segue `read_only`**. Nenhuma outra tool MCP escreve.
- **Decisão (D3):** a linguagem do filtro é uma **lista de condições `{field, op, value}` ligadas por E**; `op ∈ {<, <=, >, >=, =, between, in}`; `field` **só da lista branca do contrato `f19.md`**, com nível `underlying` ou `series`; **sem OU e sem expressão livre na v1**. Campo fora da lista branca → `400` listando os válidos.
- **Por quê:** uma camada de consulta (regra 3 do `AGENTS.md`); gravar pelo mesmo serviço mantém HTTP e MCP com a mesma validação e o mesmo jsonb.
- **Consequência:** as ferramentas de leitura (`filters`) continuam sem efeito colateral; `filter_save` é a única exceção de escrita via MCP e não toca em `metrics_*`.
- **Proibido, em todas as letras:** qualquer gravação via MCP que não seja filtro salvo; `UPDATE`/`DELETE` em `saved_filter` ou em `filter_hit`; escrita no lake; condição com OU, expressão livre, campo de métrica fora da lista branca; tool de escrita do Diário.
- **Revisar em:** F19.15 ou se o dono pedir OU/expressão livre (pedido novo sai da F19 — ver `PLAN.md`).

## ADR-108 — histórico condicional só com pré-registro commitado antes, base ao lado e sem taxa de acerto

- **Data:** 2026-12-03 · **Status:** ratificada pelo dono (D5); implementação nas F19.7–F19.9 · **Custo de reverter:** médio
- **Contexto:** a F1b reprovou o sinal de VRP e o portão ficou fechado (ADR-023); medir o filtro do dono no histórico sem pré-registro repetiria o erro de olhar o resultado antes da hipótese.
- **Decisão:** `docs/preregistro/f19-<filtro>.md` com estruturas fixas, entrada no fechamento da sessão do acerto, saída fixa declarada, deduplicação e `n` mínimo é **commitado antes** de qualquer execução; a amostra é **2024–2025 (desenvolvimento) × 2026 (fora da amostra)**; a saída é a **distribuição do P&L líquido de custo** (n, mediana, quartis, pior, melhor, `void`) por estrutura, **lado a lado com a base incondicional** das mesmas estruturas nos mesmos papéis. A tool MCP `filter_history` **só lê** o arquivo gravado (não roda sob demanda) e traz o sha do pré-registro e a nota "distribuição passada, não previsão".
- **Por quê:** é a única forma de o histórico informar sem virar confirmação; a base incondicional impede que um recorte pareça bom só porque o período foi bom.
- **Consequência:** mudar parâmetro depois de ver o resultado exige pré-registro novo e amostra nova (P-L); nenhuma classe do portão F1b é reaproveitada.
- **Proibido, em todas as letras:** taxa de acerto como classe, "melhor filtro", nota ou alvo; otimizar limiar no mesmo dado; rodar `filter-history` sob demanda pelo MCP; usar dado posterior à sessão do acerto.
- **Revisar em:** a cada pré-registro novo e no fecho F19.

## ADR-109 — fallback de vencimento para `iv_atm_30d` depende do gatilho medido na sondagem S9

- **Data:** 2026-12-03 · **Status:** ratificada pelo dono (D6); **gatilho S9 medido na regra estrita: NÃO PASSOU (15 < 20)**; F19.10 **cortada pelo dono em 03/12/2026** · **Custo de reverter:** caro (backfill)
- **Contexto:** só 48 dos 166 papéis com métrica em 02/12/2026 têm `iv_atm_30d`; o dono condicionou a mudança de cobertura a um ganho mensurável, não a uma estimativa.
- **Decisão:** se — e somente se — a sondagem S9 mostrar **ganho ≥ 20 papéis distintos em 02/12/2026**, a F19.10 grava `iv_atm_30d` com fallback para o vencimento de **`|t − 30/252|` mínimo com cruzamento ATM e ≥ 5 strikes**, `iv_atm_maturity` e a flag `iv_atm_fallback_maturity`, em **`model_version` 11 + backfill integral**. As papel-sessões que já tinham `iv_atm_30d` ficam iguais (`EXCEPT ALL` 0/0). Se S9 não der o gatilho, **F19.10 não roda, nada sobe de versão** e o item é cortado no contrato.
- **Por quê:** a regra 6 do `AGENTS.md` manda subir versão e recalcular tudo quando a fórmula muda; o gatilho evita backfill sem ganho.
- **Revisão F19.0 e decisão do dono (03/12/2026, `data/out/f19-fontes-2026-12-03.json`, script `backend/scripts/f19_probe.py`, sem `b3o`):** a medição tem três leituras; **a estrita é a que vale**:

  | Leitura | Papéis em 02/12/2026 | Papel-sessões 2024/2025/2026 | Gatilho ≥ 20 |
  |---|---:|---|---|
  | estrita (`forward_method ∈ {crossing, two_pairs}`, cruzamento do ATM, ≥ 5 strikes) | **15** | 1.434 / 1.712 / 1.453 | **NÃO PASSA** |
  | forward por qualquer método (`carry`/`ols` incluídos) | 66 | 7.258 / 7.553 / 6.775 | passa |
  | sem exigir forward (strike ATM com IV, ≥ 5 strikes) | 66 | 7.474 / 7.785 / 7.055 | passa |

  Os 15 da regra estrita estão **contidos** nos 66 (`|estrita ∩ ampla| = 15`, `|estrita − ampla| = 0`). **Correção registrada:** a redação anterior afirmava que "a variante de 15 também passava" e que "o veredito não mudava" — isso era **falso**: 15 é menor que 20. O dono escolheu a leitura estrita e **cortar o item, sem baixar o limiar** (P-L). Na leitura não autorizada, 118 papel-sessões de 02/12 tinham IV nulo e um exemplo conferido à mão era ABCB4 (15/01/2027, F 2513,530592 ¢, 12 strikes, `w₀` 0,007112259 → 25,300263%).
- **Consequência:** **F19.10 NÃO roda**, nada sobe de versão e **`model_version` fica em 10**; o item entra na seção de cortes do `docs/contratos/f19.md` com a razão numérica. Nenhum campo de `metrics_*` muda neste pacote.
- **Proibido, em todas as letras:** subir `model_version` sem backfill integral; mexer em fórmula gravada fora da F19.10; ajustar o limiar de 5 strikes ou o gatilho de 20 papéis depois de ver o resultado (P-L); reescrever o veredito como "passou".
- **Revisar em:** só com decisão nova do dono, pré-registro e nova sondagem em dado fora da amostra — nunca rebaixando o limiar no mesmo dado.

## ADR-110 — `liquidity_tier` A/B/C calculado na leitura; `is_liquid` não muda

- **Data:** 2026-12-03 · **Status:** ratificada pelo dono (D7); implementação na F19.11 · **Custo de reverter:** barato
- **Contexto:** a regra de série líquida da spec §6.9 (`spread_pct ≤ 10`, book dos dois lados, ≥ 5 negócios em 5 sessões) é estrita e deixa poucas séries; o dono quer faixas para o funil sem redefinir o que já está gravado.
- **Decisão:** **`liquidity_tier` A** = `is_liquid` (o campo gravado, inalterado); **B** = ≥ 1 negócio em 5 sessões, book dos dois lados e spread ≤ 20%; **C** = resto. Calculado **na leitura** (sem `model_version`, sem gravação em `metrics_*`) e exposto em `chain`, `series`, `entry_sheet` e `liquid`. O default da ficha é `tier ≤ B`.
- **Por quê:** o dono pediu faixas de apresentação/filtro, não uma nova definição de liquidez oficial.
- **Consequência:** uma série do tier B ou C não é `is_liquid`; os consumidores antigos que filtram por `is_liquid` não mudam.
- **Proibido, em todas as letras:** reescrever `is_liquid`; gravar `liquidity_tier` em Parquet; usar o tier como recomendação, nota ou classificação de mérito.
- **Revisar em:** F19.15; mudar os limites do tier B exige decisão nova do dono.

## ADR-111 — IV relativa: contra BOVA11 já; contra setor só com fonte sondada

- **Data:** 2026-12-03 · **Status:** ratificada pelo dono (D8); BOVA11 implementado na F19.12, **setor autorizado pelo dono em 03/12/2026** para a F19.13 · **Custo de reverter:** barato
- **Contexto:** "IV abaixo da rv20" foi usado na conversa sem lembrar que o F1b reprovou exatamente esse sinal; IV relativa é descrição de posição, não julgamento de caro/barato.
- **Decisão:** `iv_rel_bova_pts` = IV ATM 30d do papel − a do BOVA11, e `iv_rel_bova_pct_252` = percentil do próprio diferencial, no `screen?include=relative` e no `context`. Contra **setor** só se a sondagem S10 achar fonte **oficial** de classificação setorial; **se S10 falhar, o item de setor é cortado e registrado**. Nunca derivar setor de nome ou ticker.
- **Revisão F19.0 (03/12/2026, `data/out/f19-fontes-2026-12-03.json`):** S10 = **`partial`** (não `fail`). Fonte encontrada e respondendo: `GetDownloadIndustryClassification/<b64>` da SPA de Empresas Listadas da B3 → HTTP **200**, **16.114 bytes**, XLSX com **353 códigos**, **11 setores**, colunas `SETOR / SUBSETOR / SEGMENTO / EMISSOR / CÓDIGO / SEGMENTO DE NEGOCIAÇÃO`. Cobertura: **163/269** papéis do `prepare_state`; **45/48** papéis com IV em 02/12 (sem setor: **BOVA11, IBOV11, SMAL11** — ETF/índice, que a fonte de empresas não classifica); **6 setores** com ≥ 3 papéis com IV. A URL estática é de **15/09/2022**; a oficial declara atualização semanal e **veda coleta automatizada**.
- **Autorização do dono (03/12/2026):** S10 é `partial`, não `fail`; o dono **autorizou explicitamente a coleta automatizada** da classificação setorial da B3, **aceitando o risco** de a página oficial vedar coleta automatizada inclusive por IA. Fonte: `GET https://sistemaswebb3-listados.b3.com.br/listedCompaniesProxy/CompanyCall/GetDownloadIndustryClassification/<b64 de {"language":"pt-br"}>` (XLSX em `application/octet-stream`, **353 códigos**, **11 setores**, código = **raiz de 4 letras**, `PETR` cobre PETR3/PETR4). Periodicidade: **semanal**, acompanhando a atualização declarada pela fonte. Cobertura medida: **163/269** papéis do `prepare_state`, **45/48** dos que têm IV em 02/12, **6 setores** com ≥ 3 papéis com IV. **A data do snapshot tem de aparecer na resposta** (`sector_snapshot_on`). Nada de setor é derivado de nome ou de ticker; papel sem setor sai `null` + flag (ETF/índice, ex.: BOVA11, IBOV11, SMAL11), nunca setor inventado.
- **Consequência:** a parte BOVA11 segue e a F19.13 está autorizada a gravar o mapa papel→setor no lake e a expor `iv_rel_sector_pts` contra a mediana do setor com ≥ 3 papéis mapeados **e com IV**. A autorização cobre a coleta; não autoriza reescrever o que a fonte publicou.
- **Proibido, em todas as letras:** inventar setor; derivar setor de nome ou ticker; publicar a IV relativa sem a data do snapshot; tratar "IV relativa negativa" como "barato"; usar a classe de sinal do portão F1b.
- **Revisar em:** se a fonte mudar de endereço, de formato ou parar de responder (re-sondar antes de reativar); a autorização de coleta automatizada é do dono e pode ser revogada.

## ADR-112 — F19.14: bloco de filtros na Hoje (a Manhã fica para depois) e o histórico pelo HTTP

- **Data:** 2026-12-04 · **Status:** decidida com o dono nesta sessão (pergunta feita antes de codar) · **Custo de reverter:** barato
- **Contexto:** a linha F19.14 do PLAN pede "bloco de filtros na **Manhã** (F18.9)", mas a tela Manhã **não existe** (nenhuma rota, `fetchBrief` sem consumidor, F18.9 aberta). Construir a Manhã inteira dentro do pacote de interface da F19 seria escopo novo de 4 h e mudaria a aceitação da linha.
- **Decisão do dono:** o bloco de filtros entra na **Hoje** (`index.tsx`), como componente autossuficiente (`FilterBlock`), e a tela Manhã (F18.9) fica para um pacote futuro — quando existir, o componente muda de lugar sem mudar de código. **Não** se inventa rota `/manha`.
- **Fonte do bloco:** `GET /api/filters` (versões ativas) + `GET /api/filters/{id}/matches?max_rows=1` (só para `meta.total`), e não `brief.filters`. Motivo medido: `GET /api/brief` custa ~3,3 s e ~50 KB por visita (a Hoje abriria a agenda e a carteira sem precisar) e a contagem de `matches` é a **mesma** do `filter_hit` da sessão (avaliador e universo únicos: 0/9/391 conferidos contra `brief.filters` em 03/12/2026). O bloco deixa de mostrar `new_since_previous`, que só existe no brief; quando a Manhã nascer, ela pode usar `brief.filters` sem duplicar regra.
- **Histórico pelo HTTP:** `GET /api/filters/{id}/history` entra em `api/app.py` chamando `payloads.filter_history_payload` (a mesma função da tool `filter_history`), sem SQL nova e sem rodar o comando. `_STATUS_BY_CODE` ganha `filter_history_missing: 404`, `ambiguous_filter_history: 409` e `filter_history_corrupt: 500` (antes caíam no 500 genérico).
- **PWA:** `/api/filters*` passa a `NetworkOnly` **antes** da rota genérica `/api/` (mesmo motivo de `positions`/`journal`): um GET cacheado não pode esconder um filtro recém-gravado. Provado com `caches.delete('b3o-api')` + reload: só `/api/health` volta ao cache.
- **Consequência:** a linha F19.14 fecha com Funil, Filtros e o bloco na Hoje; `F18.9` continua aberta e **não** foi marcada.
- **Proibido:** apresentar `matches` como taxa de acerto, nota ou recomendação; criar rota Manhã sem decisão do dono; gravar `POST /api/filters` sem token quando `APP_TOKEN` existe.
- **Revisar em:** quando a F18.9 for construída (mover o bloco) e se o `brief` ganhar `sections=` (aí o bloco pode voltar a ler `brief.filters`).

## ADR-113 — um só "movimento implícito do resultado": `earnings_implied` repassa a fórmula do `event_moves`

- **Data:** 2026-12-04 · **Status:** decidida pelo dono (auditoria de fórmulas, achado 1) · **Custo de reverter:** barato
- **Contexto:** a auditoria de 04/12 (`data/out/audit-formulas-2026-12-04/veredito.md`) mediu dois números para o mesmo resultado na mesma resposta do `context`: `vol.earnings_implied` (F15, `derive/vol_context.py`, `(σ2²−σ1²)·t2` com escala absoluta √(2/π)) e `event_moves` (F17, ADR-095 revista, 1 desvio). PETR4 04/03/2027: **6,09% × 10,24%**; em 15 de 49 papéis um lado é `null` e o outro tem número. A revisão da ADR-095 já tinha declarado a fórmula da F15 defeituosa.
- **Decisão do dono:** **unificar**. `earnings_implied` passa a repassar a conta do `event_moves` (ADR-095 revista, 1 desvio, mesmas flags de ausência). Uma fórmula, um helper; o campo da F15 continua existindo para não quebrar consumidor, mas o número é o mesmo do `event_moves` para o mesmo evento.
- **Consequência:** muda número exibido no `context` (F15); não toca `metrics_*` nem `model_version`. Contrato `docs/contratos/f15.md` e glossário atualizados.
- **Proibido:** duas fórmulas para o mesmo movimento implícito; preencher um lado com o outro quando a fórmula diz `null`.
- **Revisar em:** se o dono decidir remover o campo da F15.

## ADR-114 — IV ATM por vencimento é a de `derive/atm.py`; a série de |Δ|≈0,5 deixa de ser "ATM"

- **Data:** 2026-12-04 · **Status:** decidida pelo dono (auditoria de fórmulas, achados 2 e 6) · **Custo de reverter:** médio
- **Contexto:** o `term` da API publicava como "IV ATM" a IV da série de |Δ| mais próximo de 0,5 (`query/service._atm_row`), não a ATM interpolada em ln(K/F) que gera `iv_atm_30d` (`derive/atm.py`). Em 03/12: mediana 0,73 pt, P90 4,58, até 27 pts (CSAN3 19/03/2027 54,88 × 27,75); no `iv_atm_30cd` até 15 pts (GGBR4 51,56 × 36,54). `iv_atm_30cd`, `event_moves`, `earnings_implied` e `p_breakeven_rn` liam essa IV; e em 98 de 214 vencimentos o `exp_move_1s` vinha de outro strike.
- **Decisão do dono:** a IV ATM por vencimento publicada e consumida na leitura é a **de `derive/atm.py`** (a mesma regra do pipeline). `iv_atm_30cd`, `event_moves`, `earnings_implied` e `p_breakeven_rn` passam a lê-la. O `atm_ticker`/`atm_side` continuam como identificação da série de referência quando existirem, sem ser chamados de "a IV ATM".
- **Consequência:** muda número exibido no termo, no contexto e na probabilidade de breakeven; calculado na leitura, sem gravar em `metrics_*` e sem subir `model_version`. Glossário deixa de dizer "~1 ponto de prazo".
- **Proibido:** duas IVs ATM diferentes para o mesmo vencimento na mesma resposta; recalcular ATM com outra regra.
- **Revisar em:** se a IV ATM por vencimento passar a ser gravada em `metrics_term` (aí com `model_version` e backfill).

## ADR-115 — cenários com horizonte rolam o forward com o prazo

- **Data:** 2026-12-04 · **Status:** decidida pelo dono (auditoria de fórmulas, achado 3); altera `docs/contratos/onda-j.md` §3.6 · **Custo de reverter:** barato
- **Contexto:** os cenários de 7/15 dias faziam `F' = F·s'/S` (forward do prazo inteiro) e descontavam com o DF do prazo restante: todo cenário com horizonte saía deslocado pelo carry não decorrido. PETR4 19/11, spot parado, sem choque: coberta 15d **78,14 → 95,85**; até R$ 44,88 por estrutura de 100 ações. O horizonte 0 estava certo.
- **Decisão do dono:** **rolar o forward**: `F' = s'·e^{(r−q)T'}`, com o carry `(r−q)` tirado do próprio vencimento (`ln(F/S)/T`, coerente com F, S e DF gravados) e `T'` o prazo restante após o horizonte. Horizonte 0 continua idêntico.
- **Consequência:** muda número de cenário com horizonte > 0; `(S,0,0)` continua 0; payoff, breakeven e extremos não mudam.
- **Proibido:** reintroduzir o forward do prazo inteiro em cenário com horizonte.

## ADR-116 — sensibilidade da IV ao forward com `DF·|Δ|`; `pnl_pct` da carteira em %

- **Data:** 2026-12-04 · **Status:** decidida pelo dono (auditoria de fórmulas, achados 5 e 7) · **Custo de reverter:** barato
- **Contexto:** (5) `iv_fwd_sensitivity_pts` usava o Δ de spot `N(d1)` depois que a ADR-070 tirou o `DF` do delta; a derivada do preço em relação ao **forward** é `DF·N(d1)`, então a sensibilidade saía 1/DF maior (até +29%; 24 de 8.213 séries de 03/12 trocavam a flag `iv_forward_sensitive`). (7) `pnl_pct` da carteira era fração (0,05 = 5%) num campo `_pct`, enquanto o histórico de filtro publica `pnl_pct` em %.
- **Decisão do dono:** (5) sensibilidade com `DF·|Δ|`; (7) `pnl_pct` passa a ser **em %**, e o valor antigo em fração continua disponível com nome explícito (`pnl_frac`) para o PWA migrar.
- **Consequência:** muda número exibido; não toca `metrics_*` nem `model_version`. O PWA deixa de multiplicar por 100.
- **Proibido:** campo `_pct` em fração.

## ADR-117 — prioridade da curva por sessão segue a cascata do ingest (`di1_futures` entre PRE e Selic)

- **Data:** 2026-12-05 · **Status:** decidida pelo dono (auditoria de fórmulas, achado 11) · **Custo de reverter:** barato
- **Contexto:** `RATE_SOURCE_PRIORITY` (`derive/conventions.py`, fonte única desde a auditoria E) só listava `b3_reference` e `selic_flat`. Uma sessão com ajustes de DI1 **e** Selic usaria a Selic plana, ao contrário da cascata do ingest (`ingest/rates.py`: PRE → DI1 → Selic). Medido em 05/12/2026: 11 sessões `b3_reference`, 721 `selic_flat`, 0 `di1_futures`, **0** sessões com duas fontes.
- **Decisão do dono:** `{"b3_reference": 0, "di1_futures": 1, "selic_flat": 2}`, a mesma ordem do ingest.
- **Consequência:** nenhum número muda hoje. `metrics --date` de 2026-11-18 e 2026-12-04 com o código antigo e com o novo dão o mesmo sha em `metrics_series`/`underlying`/`term` 2026. O `model_version` continua 10.
- **Proibido:** uma ordem de prioridade diferente da cascata do ingest.
