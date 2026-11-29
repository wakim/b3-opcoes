# Prompt — continuar F10 em sessão orquestrada exclusivamente por subagentes Hy4 Flash Free

Copie este arquivo para uma **nova sessão** do OpenCode, com o diretório
`C:\Users\wakim\Projects\b3-opcoes`.

Esta sessão é **somente orquestradora**. Ela não pesquisa, não lê arquivos, não
edita código, não roda shell e não concilia evidências diretamente. Toda leitura,
pesquisa, execução de comando, escrita, revisão e commit/push deve ser feita por
subagentes.

---

## 0. Regra de orquestração

Use **somente** estes dois tipos de subagente:

- `explore`: pesquisa read-only, leitura integral, auditoria e revisão independente;
- `general`: comandos em container, edições, validação, geração de artefatos e commits.

**Todo subagente deve ser criado com o modelo explícito:**

```text
agent = explore | general
model = opencode-go/hy4-flash-free
```

Não substitua o modelo por outro. Se ele não estiver disponível, pare e pergunte ao
dono. Não use `default`, não omita `model` e não escolha outro modelo “equivalente”.

O orquestrador pode somente:

1. definir briefs pequenos e não sobrepostos;
2. lançar um subagente por vez quando houver disputa de arquivo;
3. paralelizar somente leituras/auditorias em arquivos distintos;
4. exigir evidência factual, caminhos, comandos, exit codes, hashes e números;
5. revisar os relatos dos subagentes e decidir o próximo pacote;
6. perguntar ao dono nas condições de parada deste prompt.

O orquestrador **não** deve chamar `read`, `grep`, `glob`, `shell`, `edit`, `write`,
`webfetch`, `websearch` nem qualquer ferramenta de código diretamente. Atualizações
de estado, `git status`, `git diff`, lint, build, smoke, commit e push passam por
subagentes `general`.

Cada brief deve informar:

- objetivo e escopo exato;
- arquivos que pode ler e arquivos que pode editar;
- proibições;
- comando/validação esperada;
- evidência que deve devolver;
- que **não deve commitar nem fazer push**, salvo quando o brief for especificamente
  de commit/push.

Nunca dois subagentes editam o mesmo arquivo ao mesmo tempo. Um revisor independente
deve ler o diff depois de cada pacote e antes do commit.

---

## 1. Estado herdado — não redescobrir, mas confirmar por subagente

### Git e working tree esperados

- branch `main`;
- HEAD `2cdb98c17c4ceb283ff6e733c9c6bf163d24acac`;
- `origin/main` `8b2a07c3a4b91beb91245562016b0fcabc870b93`;
- working tree inicialmente continha:

```text
 M AGENTS.md
?? backend/scripts/download_bdi_manual.ps1
?? docs/prompts/f10-aderencia-numerica.md
?? docs/prompts/f10-bdi-oi-2026-11-25-proxima-tentativa.md
?? docs/prompts/f10-fechamento-modelo-3.md
?? docs/relatorios/2026-11-26-investigacao-bdi-oi.md
```

Nesta retomada foram feitas **edições parciais ainda não validadas e não commitadas**:

```text
 M backend/scripts/bench_compare.py
 M backend/src/b3o/api/app.py
 M backend/src/b3o/api/mcp_server.py
 M backend/src/b3o/api/payloads.py
 M backend/src/b3o/query/service.py
 M docs/spec.md
```

Não descarte essas mudanças. Não use `reset`, `checkout`, `clean` nem restaure
arquivos inteiros. Trate-as como trabalho a revisar, completar ou corrigir em
pacote pequeno.

### Baseline e evidências preservadas

- `data/out/f10-fechamento-modelo3-20261127-103621-baseline.json`
  - SHA-256 `D97ACB7DAE51E1B290FC5C7DFBF465CF9A9BADC0F4F48490944E5BA9C32490A8`;
  - a primeira tentativa de health falhou porque o Podman ainda não estava acessível.
- `data/out/f10-fechamento-modelo3-20261127-105043-baseline-recovery.json`
  - SHA-256 `D8A74F5AC8DFDE9A3CDD1D75A0D7E005D8290C170724B0AA586A0131F943B3BA`;
  - health HTTP 200 e CLI exit 0 após subir somente `app`.
- `data/out/f10-fechamento-modelo3-20261127-prepare-run01.log`
  - SHA-256 `A593370CB1450B471EA4937DE910EF1984BF98C874DEC5C9381A713ECE0E3A92`.
- `data/out/f10-fechamento-modelo3-20261127-prepare-run01.json`.
- `data/out/f10-fechamento-modelo3-20261127-prepare-run01-final.json`
  - SHA-256 `84190CC6B47F70CF2D6D44794469DE28EB2B03F509598721B228AF444CBE7A75`.

O subagente de baseline deve recalcular todos os hashes e preservar uma nova
verificação em caminho ainda inexistente sob `data/out/`. Nunca sobrescrever esses
arquivos.

---

## 2. Resultado do único ciclo normal autorizado — 4A continua bloqueada

Foi executado **uma única vez**:

```text
podman compose run --rm prepare
```

Metadados:

- início `2026-11-27T10:56:08.0622949-03:00`;
- fim `2026-11-27T11:07:33.8034317-03:00`;
- duração host `685,741 s`;
- duração interna do prepare `683,3 s`;
- exit code `0`;
- RSS pico `1052 MiB`;
- `prepare-watch` **não** foi iniciado/reiniciado.

Resultado factual:

- COTAHIST 304; lago permaneceu em `2026-11-26`, com 726 sessões;
- OI de **25/11 entrou**: 37.286 séries;
- OI de **26/11 falhou** após três tentativas por `ReadTimeout`;
- health final: `as_of_session=last_session=2026-11-26`, `age_sessions=0`,
  `model_version=3`, `ingest_model_version=3`, `model_version_mismatch=false`;
- `oi_available_dates` agora termina em `2026-11-25`;
- `oi_unavailable=true`;
- `last_error=source_unavailable` por BDI/OI de **26/11**;
- `app` e `db` up; `prepare-watch` continua `Exited (137)`.

**Veredito 4A: parcial, gate BLOQUEADO.** O ciclo teve exit 0, mas falhou no objetivo
de saúde integral. A autorização para um segundo `prepare` foi consumida.

É proibido nesta nova sessão:

- rodar outro `prepare` ou `prepare --watch`;
- iniciar/reiniciar `prepare-watch`;
- forçar 25/11 ou 26/11;
- importar manualmente o CSV recuperado;
- alterar timeout, retry, payload ou parser do BDI;
- limpar `last_error` na mão;
- rodar `b3o metrics --date 2026-11-25` como se o gate estivesse verde;
- gerar F10.6 ou marcar qualquer aceite F10.

Se o dono quiser uma nova tentativa normal, isso exige autorização nova e explícita.
Até lá, 4B/4C podem avançar offline, mas P6/P7 válido e F10.6 continuam bloqueados.

---

## 3. Estado parcial de 4B — código provavelmente quebrado

As edições parciais tentaram implementar:

- `QueryService.series(ticker, maturity, days=60, date=None)`;
- `date=None` usa a última sessão; data explícita usa `_session(date)` e
  `refdate <= date`;
- `payloads.series_payload(..., date=...)`;
- `GET /api/s/{ticker}/{maturity}?date=AAAA-MM-DD`;
- tool MCP `series(..., date: str | None = None)`;
- documentação em `docs/spec.md` §7, §8 e §9.

Em `bench_compare.py` foram iniciadas:

- separação entre sessão atual do health e sessão histórica de referência;
- health atual nunca anterior a `--date`, modelo inteiro, sem mismatch e sem
  `last_error`;
- validação de `as_of_session` **e** `model_version` em `/api/screen`, `/api/t` e
  `/api/s`;
- `fetch_series` enviando `date=args.date`;
- campos novos `reference_date`, `comparison_model_version` e
  `health_current_session`;
- aborto se o health atual mudar de sessão/modelo entre antes e depois.

Também foi iniciada a adaptação do gamma para o modelo 3:

- remoção do candidato ×100 como comparação atual;
- `internal_values` passou a ler gamma direto;
- `GAMMA_NOTE` passou a explicar que ×100 é evidência histórica do modelo 2.

**Porém a adaptação do gamma ficou incompleta e pode deixar o script inválido.** O
primeiro subagente de código deve localizar e corrigir, sem reset:

- `build_series_comparisons` ainda pode conter
  `metrics = list(METRICS) + ["gamma_x100_candidate"]`;
- ainda podem existir `raw_field`/comentários/tratamento específico de
  `gamma_x100_candidate`;
- a chamada de `series_row` ainda pode passar `gamma_internal=...`, argumento que
  foi removido da assinatura;
- `internal_values` não possui mais a chave `gamma_x100_candidate`;
- comentários e notas ainda podem descrever o candidato como se fosse atual.

Não confie na inspeção resumida acima: mande um subagente ler o diff e o arquivo
inteiro, corrigir todos os resíduos e rodar `ruff`/`py_compile`.

---

## 4. Leituras obrigatórias — feitas por subagentes

O primeiro subagente `explore` deve ler integralmente, nesta ordem:

1. `PLAN.md`, especialmente F10 e Aceitação F10;
2. `AGENTS.md`;
3. `docs/spec.md`;
4. `docs/decisoes.md`, especialmente ADR-019, ADR-023/024, ADR-034, ADR-051 e ADR-052;
5. `docs/glossario.md`;
6. `docs/prompts/f10-aderencia-numerica.md`;
7. `docs/prompts/f10-bdi-oi-2026-11-25-proxima-tentativa.md`;
8. `docs/prompts/f10-fechamento-modelo-3.md`;
9. `docs/relatorios/2026-11-26-investigacao-bdi-oi.md`;
10. `data/bench/f10_1-verificacoes.md`;
11. `backend/scripts/bench_capture.py`;
12. `backend/scripts/bench_b3lab.py`;
13. `backend/scripts/bench_structures.py`;
14. `backend/scripts/bench_compare.py`;
15. `backend/scripts/bench_recalc.py`;
16. os manifests P3/P4/P5 e o JSON P6-B preservados.

Ele deve devolver um mapa factual de contratos, armadilhas, lacunas e arquivos que
podem ser tocados. Não deve editar nada.

---

## 5. Auditoria já conhecida dos brutos — revalidar, não repetir trabalho cego

Uma auditoria read-only anterior parseou integralmente os artefatos e não achou
corrupção. Um subagente deve reconfirmar os fatos abaixo antes de reutilizar qualquer
bruto.

### P3

- `data/bench/2026-11-25/manifest.json`;
- 190 artefatos: 185 `ok`, 5 `unavailable`;
- as cinco falhas são páginas `obm_vi_historico_*` com HTTP 500, 1.209 bytes cada,
  SHA `E1E19FBF6D0F8154BFC741431A962FA37465CDB540976C599EB88F6530BCEF15`;
- os JSON históricos correspondentes foram interceptados; a falha é da página UI;
- hash do manifesto:
  `70ABD59C62D523FE3BC248672F31DF3F7345E652FBD0E03A63D9570F196BE7ED`;
- todos os 190 hashes/tamanhos e 37 sidecars passaram;
- smile `2027-01-15`, próximo mensal `2027-02-19` nos cinco papéis;
- modelo de captura 2, sessão 25/11.

### P4/B3Lab

- 32 séries, 12 calls e 20 puts; `complete=true`;
- hash canônico dos registros:
  `072DDD2A94F43E6B353653B5EEE2AD3BE1CDFE9D80ED99E7A2A9D3BD126D08E`;
- todas as entradas/saídas e hashes passaram;
- gamma externo/API modelo 2 ≈ 100 nas 32 séries;
- PETRX449: B3Lab `0,1012`, API antiga `0,001012`, modelo 3 já medido `0,101164`;
- IV é input, não output; theta bruto é calendário; vega/rho por 1%; rho com q fixo;
- modelo de captura 2.

### P5

- cinco estruturas de PETR4, vencimento `2027-01-15`, 100 ações por perna;
- `straddle`, `trava_alta`, `trava_baixa`: externo capturado e validado;
- `put_caixa`: `no_public_single_leg_control` (ADR-051);
- `venda_coberta`: `unsupported_external` (ADR-051);
- gamma do straddle modelo 2 `0,156907`; modelo 3 `15,690665`;
- hash do manifesto:
  `9D8EBB80C18D7C3D5239907CEBF0BFDCA4963E01278AB2702F3EFC864DD01AC9`;
- plano e cinco records passaram hashes canônicos;
- modelo de captura/baseline 2.

### P6-B preservado

- `data/out/benchmark-2026-11-25-p6b-stale.json`;
- 19.504.273 bytes;
- SHA `67429C376F9B17FE06F53DEB30A4513023B39E367BBF3CB6BCBFD05632964362`;
- 12.960 linhas; 7.298 diferenças escalares; 5.662 sem diferença escalar;
- resumo recomputado com divergência zero;
- é retrato do modelo 2 e deve permanecer intocado.

---

## 6. Próximo pacote obrigatório — terminar e validar 4B

Use um subagente `general` para editar e um `explore` independente para revisar.

### Contrato histórico da série

Confirmar no dado real:

```text
GET /api/s/PETRL44/2026-12-18
GET /api/s/PETRL44/2026-12-18?date=2026-11-25
```

A segunda resposta deve:

- declarar `as_of_session=2026-11-25`;
- ter `last.date=2026-11-25` se houve negócio da série nessa sessão;
- não conter linha de 26/11;
- preservar gregas e strikes do modelo 3;
- manter o default anterior quando `date` é omitido.

Validar também a tool MCP `series` com e sem data.

### Guardas do comparador

- `/api/screen` e `/api/t` já recebem `date`; validar sessão **e modelo** em cada
  resposta/página;
- `/api/s` deve enviar `date=args.date`;
- health atual pode ser 26/11 ou depois, nunca anterior a 25/11;
- health atual deve ter modelo inteiro, `model_version_mismatch=false` e
  `last_error=null`;
- cada endpoint histórico deve devolver exatamente `as_of_session=25/11` e o modelo
  da comparação;
- health antes/depois devem ter o mesmo modelo e a mesma sessão atual;
- JSON novo deve registrar separadamente:

```text
reference_date = 2026-11-25
comparison_model_version = 3
health_current_session = 2026-11-26
```

**Não afrouxe a guarda de `last_error`.** Com o health atual bloqueado, o comparador
não deve produzir JSON modelo 3. Validação estática e de contrato são permitidas;
resultado P6/P7 não.

### Validação oficial

Depois de reconstruir as imagens afetadas, sem subir `prepare-watch`:

```text
podman compose run --rm test ruff check src scripts/bench_compare.py
podman compose run --rm test python -m py_compile scripts/bench_compare.py
podman compose run --rm app b3o health
podman compose run --rm test python scripts/mcp_smoke.py
podman compose run --rm test python scripts/structure_smoke.py
git diff --check
```

Critérios:

- `mcp_smoke` 53/53;
- `structure_smoke` 93/93;
- health real exit 0;
- API histórica correta;
- zero traceback;
- default da API preservado;
- `model_version` continua 3.

Se frontend/types forem tocados, rodar `npm run lint` e `tsc --noEmit` no container.
Não iniciar `prepare-watch`.

---

## 7. Pacote 4C — registro de lacunas e reuso modelo 3

### 7.1 Registro de lacunas

Criar caminho novo, por exemplo:

```text
data/out/f10-gap-register-2026-11-25.md
```

Tratar, no mínimo:

1. cinco páginas `obm_vi_historico_*` com `page_http_error`;
2. manifests P3/P4/P5 modelo 2 versus lago modelo 3;
3. `/api/s` histórico, resolvido em 4B;
4. OI/DTL de 25/11: OI entrou no lago, mas health integral segue bloqueada por 26/11;
5. rho ausente na API interna;
6. IV do B3Lab usada como input, não output comparável;
7. theta/vega do OBM ausentes ou com unidade não confirmada;
8. DF/VRP-z/DTL externos ausentes por insumo ou metodologia;
9. put caixa e venda coberta ausentes por ADR-051;
10. rank/percentil do OBM e cabeçalho do opcoes.net.br com metodologia não equivalente.

Cada item precisa de evidência, impacto na matriz, tentativa de fechamento,
classificação (`metodologia`, `liquidez`, `dado_externo` ou `bug_interno`), veredito,
dono e motivo. Nenhuma célula fica “pendente” sem dono e motivo.

### 7.2 Metadados novos de reuso

Criar metadados **novos**, sem editar manifests antigos. Cada reuso deve declarar:

```text
reused_from
source_file_sha256
session = 2026-11-25
capture_model_version = 2
comparison_model_version = 3
equivalence_proof
model3_backfill_artifact + hash
repo_head
```

Regras:

- **P3:** bruto de mercado é independente do modelo interno; reutilizar somente
  depois de reverificar sessão, 190 hashes e artefatos.
- **P4/B3Lab:** recalcular `F`, `DF`, `t`, `du`, `r` e `sigma` no modelo 3 para 25/11
  e comparar com os inputs capturados. Reutilizar output externo somente se todos
  os inputs forem equivalentes dentro de tolerância declarada. Se algum mudar,
  recapturar B3Lab em diretório novo.
- **P5:** recalcular o baseline interno das cinco estruturas no modelo 3, reusando os
  requests preservados. Reutilizar OBM somente se pernas, lados, quantidades,
  strikes, preços, spot, vencimento e demais inputs baterem. Ausências ADR-051
  permanecem ausências.
- **P6-B:** preservar como evidência stale; nunca sobrescrever ou editar.

O comparador pode ganhar suporte explícito a um registro de reuso novo, mas deve
continuar falhando sem `last_error=null` no health atual.

### 7.3 Recapturas permitidas

- B3Lab pode ser recapturado com inputs do modelo 3, pois a calculadora não depende
  da sessão;
- páginas de histórico do OBM podem ser tentadas pela UI pública, mas só entram se
  a referência 25/11 for comprovada;
- OBM/opcoes.net.br de último pregão não podem ser usados como 25/11;
- nenhuma credencial, serviço pago ou acesso autenticado;
- nunca chamar `/api/v1` do OBM diretamente nem contornar Turnstile;
- nunca manipular React, usar `qty=0`, criar perna sintética ou contornar a UI.

---

## 8. Backfill e modelo final

- `model_version` final continua **3** enquanto não houver nova fórmula;
- backfill integral do modelo 3 já concluído em 26/11;
- evidência `data/out/f10-model3-backfill-20261126-run1.json`;
- SHA-256 `656E15BB7D074808AC624A68320CD08DAF87E03106E6EFFFE786F0DE0B4442D1`;
- 725 sessões, 7.800.617 séries e 117.341 underlyings, todo modelo 3;
- rank/percentil/z independentes em PETR4/VALE3/BBAS3 com diferença zero.

Se aparecer novo bug que mude fórmula, unidade, calendário ou construção histórica:

1. reproduzir por caminho independente;
2. identificar causa exata;
3. **parar e perguntar ao dono** antes de subir `model_version` ou iniciar backfill;
4. somente após autorização, registrar ADR, subir versão e recalcular todo o histórico.

Nunca ajustar fórmula apenas para igualar metodologia externa.

---

## 9. Git, commits e preservação

- Um commit por pacote verde;
- mensagem `tipo(escopo): resultado`;
- push para `origin main` depois de cada pacote verde;
- commits/push também devem ser executados por subagente `general` em brief
  específico, após revisão independente;
- stage explícito dos arquivos do pacote; nunca `git add .` cego;
- não apagar, mover ou sobrescrever arquivos untracked herdados;
- não commitar `data/`, `data/out/` nem brutos;
- normalizar CRLF antes do commit;
- revisar o diff inteiro e `git diff --check` antes de cada commit;
- se `AGENTS.md` precisar ser atualizado, preservar as mudanças herdadas e separar
  claramente os hunks novos; se não for possível separar com segurança, pergunte
  ao dono antes de staging.

---

## 10. Ordem de execução recomendada

1. **Explore de baseline e leituras obrigatórias** — sem escrita.
2. **General de reparo 4B** — corrigir o diff parcial, sem commit.
3. **Explore de revisão independente 4B** — ler diff/código e apontar defeitos.
4. **General de build/smokes/API histórica** — preservar saídas e hashes novos.
5. **Explore de revisão das evidências** — confirmar 53/53, 93/93 e contrato real.
6. **General de commit/push 4B** — somente se tudo estiver verde.
7. **General de registro 4C** — gap register e metadados de reuso.
8. **Explore de auditoria dos metadados** — hashes, equivalência e ausências.
9. **General de integração 4C no comparador** — sem afrouxar health e sem gerar P6
   enquanto o gate estiver bloqueado.
10. **Explore de revisão final** — diff, docs, artefatos e estado real.
11. **General de commit/push 4C** — se verde.
12. **Relatório final do orquestrador**, baseado exclusivamente nos relatos e
    evidências dos subagentes.

---

## 11. Pare e pergunte somente se

1. o working tree ou o health divergirem do estado documentado;
2. o modelo `opencode-go/hy4-flash-free` não estiver disponível;
3. uma referência exigir conta, credencial, serviço pago ou contrato;
4. uma correção exigir decisão de produto não coberta pelo PLAN;
5. houver conflito entre fontes de verdade documentadas;
6. uma correção exigir novo `model_version` ou backfill integral;
7. o único ciclo normal já consumido deixar o gate bloqueado e alguém propuser
   contornar isso;
8. houver risco de sobrescrever trabalho herdado ou evidência preservada.

---

## 12. Entrega final obrigatória

A resposta final deve ser um resumo factual, sem números inventados, contendo:

- veredito por métrica que foi possível avaliar;
- referências, unidades e tolerâncias fixadas;
- divergências classificadas;
- bugs reproduzidos e corrigidos;
- commits e hashes dos JSONs novos;
- `model_version` final e situação do backfill;
- health/git finais;
- critérios F10 aprovados e pendentes;
- caminho do registro de lacunas e dos metadados de reuso;
- situação explícita de 4A/4B/4C;
- confirmação de que F10.6 **não** foi gerado enquanto o gate estiver bloqueado.

Não declare F10 concluído enquanto qualquer critério da Aceitação F10 estiver
pendente.
