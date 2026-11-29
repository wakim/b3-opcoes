# Investigação BDI / Open Interest — 26/11/2026

## 1. Conclusão executiva

O OI de **25/11/2026 está publicado e é recuperável pelo contrato de produção existente**, sem forçar a sessão do lago. Um probe local já preservado obteve HTTP 200, `text/csv`, **2.939.752 bytes** e SHA-256 `9C5484AE8FF57308CEB58B6D20A764CB91B2769DBF2335FCD73515B195F4317E`, em **47,373889 s**.

A evidência sustenta **latência/instabilidade transitória do endpoint de export**, não mudança do contrato de produção. O payload de produção com `Filters:null` recuperou 25/11; o controle de 24/11 e o export no formato da UI também sofreram timeout, portanto a comparação não isola `Filters`, `lang`, `Accept` ou `User-Agent`.

**O gate continua bloqueado.** Nenhum `prepare`, `prepare --watch`, `metrics --backfill`, importação de CSV ou reinício foi executado. Na verificação final de health preservada na fonte, `last_error` continuava `source_unavailable` por `ReadTimeout` e `oi_unavailable=true`. Recuperar a fonte não equivale a ingeri-la nem a liberar aceite do F10.

**Recomendação:** não alterar ingestão, timeout, payload ou contrato agora. Um ciclo normal futuro do `prepare-watch` só deve ser tentado com autorização do dono; o artifact de bench não deve ser importado manualmente para forçar o gate.

## 2. Escopo read-only e baseline

### 2.1 Fontes lidas integralmente

- `data/out/bdi-investigation-2026-11-26.md` — relatório-base factual.
- `AGENTS.md` — seções Open Interest/BDI e Armadilhas do F10.
- `data/bench/bdi-investigation-2026-11-26-probes-01/manifest.json` — metadados, requests, respostas, durações e hashes dos probes.
- `data/bench/bdi-investigation-2026-11-26-ui-evidence-01/manifest.json` — evidência consolidada da UI oficial.

Os fatos da UI foram fornecidos pelo orquestrador e já estavam consolidados no manifest acima. Esta etapa **não repetiu** a inspeção da UI nem refez os probes.

### 2.2 Escopo executado nesta consolidação

- Somente leitura local, hashes e verificações Git.
- Nenhuma requisição de rede, inclusive nenhum GET de health; o health final registrado abaixo é o último preservado na fonte.
- Nenhum parseio ou importe do CSV; nenhuma alteração no lago.
- Nenhuma edição de código, scripts, `PLAN.md`, `docs/spec.md`, `docs/decisoes.md`, ADR ou checkbox F10.
- Escritas autorizadas e realizadas:
  - novo relatório versionado em `docs/relatorios/2026-11-26-investigacao-bdi-oi.md`;
  - edições direcionadas em `AGENTS.md` para registrar as armadilhas de BDI/OI e atualizar a nota do gate F10.

### 2.3 Baseline inicial

| Item | Estado inicial |
|---|---|
| Caminho do relatório versionado | inexistente; criado sem sufixo alternativo |
| Git HEAD | `2cdb98c17c4ceb283ff6e733c9c6bf163d24acac` |
| `origin/main` | `8b2a07c3a4b91beb91245562016b0fcabc870b93` |
| `git status --short` | somente os dois untracked preexistentes abaixo |
| Health final preservado na fonte | sessão `2026-11-25`; modelos `3/3`; `age_sessions=0`; gate bloqueado |

Os dois arquivos untracked preexistentes, preservados sem alteração, são:

```text
?? backend/scripts/download_bdi_manual.ps1
?? docs/prompts/f10-aderencia-numerica.md
```

## 3. Linha do tempo

Horas locais de Brasília (UTC−3); instantes dos probes também preservados em UTC nos manifests.

| Horário local | Evidência |
|---|---|
| `20:59:29` | Manifesto `blocked-browser-unavailable-2cdb98c1`: navegador indisponível naquela etapa, zero requisições e health com conexão recusada. |
| não preservado | UI oficial abriu sem login; a CSP bloqueou um script inline do Cloudflare, mas a interface carregou. |
| não preservado | `workdays?date=2026-11-26` mostrou 20 sessões, de 26/10 a 26/11, incluindo 24, 25 e 26. Isso prova calendário, não publicação. |
| não preservado | Consulta JSON da tabela de 25/11: HTTP 200 em `523490 ms`; UI com dados e **373 páginas**. |
| não preservado | Consulta JSON da tabela de 24/11: HTTP 200 em `1410328 ms`; UI com dados e **368 páginas**. |
| não preservado | Status de 26/11: `Publishing`; a UI recuou para 25/11. Status de 25/11: `Published`, `errata=true`. |
| não preservado | Botão Export CSV da UI: POST pendente e abortado pela navegação; sem retry, status final, headers ou corpo preservados. |
| `21:37:54.227896` | Início do probe de produção de 25/11 (`00:37:54.227896Z`). |
| `21:38:41.623352` | Produção 25/11 concluída: HTTP 200, CSV íntegro, `47,373889 s`. |
| `21:38:41.623365`–`21:44:41.788334` | Produção 24/11: duas tentativas com `ReadTimeout` após aproximadamente 180 s cada; nenhum corpo. |
| `21:44:41.788346`–`21:50:41.935857` | UI-export 25/11: duas tentativas com `ReadTimeout` após aproximadamente 180 s cada; nenhum corpo. |
| `21:54:32` | Baseline de health da consolidação anterior: sessão 25/11, modelos 3/3, idade 0, OI indisponível e `source_unavailable`. |
| `21:57:34` | Criação do manifesto novo de evidência da UI. |
| `22:02:40` | Verificação final de health/Git preservada no relatório-base; nenhuma ingestão ou mudança de código. |
| `22:09:11` | Início desta consolidação documental, sem novas requisições. |

Os timestamps das observações da UI não foram preservados, exceto os campos `lastUpdateDate` da fonte. Não se deve inferir fuso para esses campos.

## 4. UI oficial: 24/11, 25/11 e 26/11

| Data | Consulta JSON da UI | Resultado observado | Status de publicação |
|---|---|---|---|
| `2026-11-24` | `/bdi/table/OpenPositionsEquities/2026-11-24/2026-11-24/1/100` | HTTP 200 `application/json`; `1410328 ms`; dados e **368 páginas** | não preservado |
| `2026-11-25` | `/bdi/table/OpenPositionsEquities/2026-11-25/2026-11-25/1/100` | HTTP 200 `application/json`; `523490 ms`; dados e **373 páginas** | `Published`, `errata=true`; capítulo 34; `lastUpdateDate=2026-11-26T10:20:50.283` |
| `2026-11-26` | navegação para a data | recuou para 25/11 e requisitou a tabela de 25/11 | `Publishing`; capítulo 34; `lastUpdateDate=2026-11-26T20:40:23.273` |

O calendário `workdays` ofereceu 26/11, mas o status observado era `Publishing`. **Calendário não prova publicação.** O fallback da UI para 25/11 é compatível com esse status e não autoriza forçar 26/11.

Os corpos completos e hashes das respostas JSON da UI não foram preservados. As contagens de páginas e os tempos acima vêm do manifest de evidência, não de uma reconstrução desta etapa.

## 5. Payload oficial da UI × payload de produção

### 5.1 Export CSV da UI oficial

- URL: `https://arquivos.b3.com.br/bdi/table/export/csv?lang=en-US`
- Corpo exato, 104 bytes:

```json
{"Name":"OpenPositionsEquities","Date":"2026-11-25","FinalDate":"2026-11-25","ClientId":"","Filters":{}}
```

- `Accept: application/json`
- `User-Agent`: Chrome `152.0.7977.167`
- Resposta observada: pendente e abortada pela navegação; sem status final, headers, corpo ou hash.

O corpo `{}` da consulta JSON da tabela **não é** o contrato do export CSV.

### 5.2 Produção

- URL: `https://arquivos.b3.com.br/bdi/table/export/csv`
- Corpo exato, 106 bytes:

```json
{"Name":"OpenPositionsEquities","Date":"2026-11-25","FinalDate":"2026-11-25","ClientId":"","Filters":null}
```

- SHA-256 do corpo: `AD01E53172D17499583361E75431BB1CFB210049CD040407F9217416485C4F13`
- `Accept: text/csv, */*`
- `User-Agent`: Chrome `131.0.0.0`
- Sem `lang` na query.

### 5.3 Probe de produção de 25/11

Arquivo de metadados:
`data/bench/bdi-investigation-2026-11-26-probes-01/01-producao-2026-11-25-filters-null-sem-lang-attempt-01.json`

| Campo | Valor |
|---|---|
| Início / fim UTC | `2026-11-27T00:37:54.228044+00:00` / `2026-11-27T00:38:41.617788+00:00` |
| Duração | **47,373889 s** |
| Resposta | HTTP `200 OK`, `text/csv`, sem redirects |
| Corpo | `01-producao-2026-11-25-filters-null-sem-lang-attempt-01.csv` |
| Tamanho | **2.939.752 bytes** |
| SHA-256 | **`9C5484AE8FF57308CEB58B6D20A764CB91B2769DBF2335FCD73515B195F4317E`** |
| BOM | UTF-8 (`EF BB BF`) |
| Quebras | 37.289 LF; zero CRLF; zero CR solto |
| Marcadores textuais | `Instrumento financeiro=true`; `TckrSymb=false`; `Nenhum resultado=false` |

O CSV foi inspecionado apenas textualmente na investigação original: primeiras/últimas linhas, BOM e contagem de LF. Não houve parseio nem importe no lago.

### 5.4 Controles com timeout

| Controle | Tentativas | Duração por tentativa | Resultado |
|---|---:|---:|---|
| Produção 24/11, `Filters:null`, sem `lang` | 2 | `180,087496 s` e `180,070096 s` | `ReadTimeout`; zero bytes; nenhum header ou corpo |
| UI-export 25/11, `Filters:{}` + `?lang=en-US` | 2 | `180,029564 s` e `180,102564 s` | `ReadTimeout`; zero bytes; nenhum header ou corpo |

A resposta de 25/11, quando veio, levou 47,374 s. Os controles também expiraram; portanto a diferença entre sucesso e timeout **não isola** `Filters`, `lang`, `Accept` ou UA. Não houve resposta 4xx que sustentasse rejeição do payload de produção.

## 6. Interpretação: latência, não mudança de contrato

A classificação principal é **timeout do cliente diante de latência transitória do endpoint de export**.

- **25/11:** publicação atrasada foi refutada pela UI com dados, status `Published` e export de produção HTTP 200.
- **24/11:** a UI mostrou dados e 368 páginas; a não recuperação do export direto não prova ausência de publicação.
- **26/11:** o status observado era `Publishing`; a UI recuou para 25/11.
- **Contrato:** o mesmo corpo de produção com `Filters:null` recuperou 25/11. A diferença `{}` versus `null` não pode ser culpada porque o UI-export também sofreu timeout.
- **Rede/CDN:** há `ReadTimeout`, não status HTTP de falha preservado. Headers Cloudflare mostram presença da camada, não falha comprovada.
- **Causa fina da lentidão:** inconclusiva; os dados não separam espera de origem, aplicação B3, CDN ou rede do cliente.

Não alterar timeout, retry, payload ou parsing com base apenas nesta comparação.

## 7. `Nenhum resultado` e intervalos manuais

Consultas manuais com `Date != FinalDate` que retornaram `Nenhum resultado` **não provam que a data não foi publicada**.

- 25/11 tinha UI com dados e foi recuperado por consulta de data única.
- O diagnóstico manual de 26/11 retornou 407 bytes, `Nenhum resultado`, SHA-256 `F3EA4924B4CFE1CB4F87DF7711E2903E962E18295456839B8AFE8B09D22A77C9`; isso também não prova que o BDI avançou para 26/11.
- O request/corpo completo do intervalo manual não está preservado nesta consolidação; não se inventa a semântica exata do vazio.

O `Nenhum resultado` é um estado de resposta, não um certificado de ausência de publicação. Antes de diagnosticar data, consulte o status `Published`/`Publishing` e a UI.

## 8. OI de 25/11, lago e gate

**Fonte recuperável:** sim, para 25/11, pelo contrato de produção e sem forçar data.

**Lago atualizado:** não. A sessão preservada continua `2026-11-25`; `oi_available_dates` termina em `2026-11-24`; 25/11 não aparece como disponível no health. Nenhum artifact de bench foi importado.

**Gate liberado:** não. O último health preservado continua com:

```text
as_of_session: 2026-11-25
model_version: 3
ingest_model_version: 3
model_version_mismatch: false
age_sessions: 0
last_error.code: source_unavailable
last_error.message: falha de rede no BDI (2026-11-25): ReadTimeout: The read operation timed out
oi_unavailable: true
```

A recuperação do CSV muda o diagnóstico da fonte, mas não o estado operacional do lago. Recapturas/lacunas 4A/4B/4C e F10.6 continuam pendentes; nenhum aceite F10 passa.

## 9. Recomendação ao dono

1. **Manter o gate bloqueado e não marcar aceites F10.**
2. **Não alterar a ingestão agora:** nem payload, `Filters`, `lang`, `Accept`, UA, timeout, retry ou parser.
3. Se o dono autorizar, deixar um **ciclo normal futuro** do `prepare-watch` tentar novamente, sem forçar data e sem importar manualmente o CSV de bench.
4. Conferir o health depois desse ciclo. Somente uma execução normal bem-sucedida pode alterar `last_error`/`oi_unavailable` e atualizar o lago.
5. Se o timeout voltar, coletar nova evidência antes de propor ajuste de timeout ou contrato.
6. Não usar o PDF como validação deste fechamento.

## 10. Limitação do PDF

- URL fornecida pelo dono: `https://arquivos.b3.com.br/bdi/download/bdi/2026-11-25/BDI_02_20261125.pdf`.
- URL linkada pela UI: `https://arquivos.b3.com.br/bdi/download/bdi/2026-11-25/BDI_02_20261125_en-Us.pdf`.
- A navegação resultou em “became a download”; nenhum arquivo foi preservado.
- Não há status HTTP final, `content-type`, tamanho, bytes ou SHA-256 do PDF.
- Nenhum novo request de PDF foi feito.

O PDF não pode corroborar publicação, conteúdo ou integridade neste fechamento.

## 11. Artefatos e hashes verificados

Hashes calculados localmente com SHA-256 sobre os arquivos existentes; nenhum artifact foi sobrescrito.

| Arquivo | Bytes | SHA-256 |
|---|---:|---|
| `data/out/bdi-investigation-2026-11-26.md` | 24.324 | `696099C8EA25C133F6C65F8F7A6D7A40BCB8D93598E44F0834FE55FBF3958F3A` |
| `data/bench/bdi-investigation-2026-11-26-probes-01/manifest.json` | 17.774 | `87AF151D5AC0604CCC5ED71AAB13FFCD63603A1D3312FA9B8F41E37688745870` |
| `data/bench/bdi-investigation-2026-11-26-ui-evidence-01/manifest.json` | 8.020 | `C7D07A9D971DC359C937692D62204177097770F2F792CDD1126680A8D27EEA1B` |
| `.../01-producao-2026-11-25-filters-null-sem-lang-attempt-01.json` | 5.049 | `5BC6886B19F3C1BA93857F7E680105EA5A39554D0F80B3D6B2AC7A4BC346C326` |
| `.../01-producao-2026-11-25-filters-null-sem-lang-attempt-01.csv` | 2.939.752 | `9C5484AE8FF57308CEB58B6D20A764CB91B2769DBF2335FCD73515B195F4317E` |
| `.../02-producao-2026-11-24-filters-null-sem-lang-attempt-01.json` | 1.780 | `3CDB91943FD931A55DBBB10D8C0D4214ACB7ACFEF1DA1C6E028B4F5B2CFECE3B` |
| `.../02-producao-2026-11-24-filters-null-sem-lang-attempt-02.json` | 1.781 | `9B6CD2D0A332F3FFF3FA3F987C57DE82AA88B7080D8669F08B115452625F1923` |
| `.../03-ui-2026-11-25-filters-vazio-lang-en-us-attempt-01.json` | 1.800 | `FBE9A8851FBB040E826EEA1B1A5C30AB895C7F2422236FA2870138657B997A0B` |
| `.../03-ui-2026-11-25-filters-vazio-lang-en-us-attempt-02.json` | 1.801 | `FEAB1BE6B6D0B5FFD6DBC9446CEFAA8C94A06A822F9FC905CC557ABDD06A4886` |
| `data/bench/bdi-investigation-2026-11-26-blocked-browser-unavailable-2cdb98c1/manifest.json` | 2.582 | `32FCE304DF3C960F2B8069350212B6655D559968210C6142DD7C9C83B0EC7D76` |

Nos caminhos abreviados `.../`, o diretório é `data/bench/bdi-investigation-2026-11-26-probes-01/`.

O SHA-256 deste relatório versionado é calculado após a escrita e entregue separadamente ao orquestrador, sem autorreferência no conteúdo.

## 12. Health e Git finais

### 12.1 Health final preservado na fonte

Verificação preservada: `2026-11-26T22:02:40.4703336-03:00`.

```text
GET http://127.0.0.1:8083/api/health -> HTTP 200
as_of_session: 2026-11-25
model_version: 3
ingest_model_version: 3
model_version_mismatch: false
age_sessions: 0
last_session: 2026-11-25
lake_sessions: 725
data.as_of: 2026-11-26T20:07:15.486054-03:00
last_error.code: source_unavailable
last_error.message: falha de rede no BDI (2026-11-25): ReadTimeout: The read operation timed out
oi_unavailable: true
oi_available_dates: 2026-11-06, 2026-11-09, 2026-11-10, 2026-11-11, 2026-11-12, 2026-11-13, 2026-11-16, 2026-11-17, 2026-11-18, 2026-11-19, 2026-11-23, 2026-11-24
```

Por proibição de rede desta etapa, o health não foi consultado novamente. O estado acima é o último documento nas fontes locais.

### 12.2 Git final desta entrega

```text
git diff --check
(sem erros)

git diff --stat
 AGENTS.md | 5 ++++-
 1 file changed, 4 insertions(+), 1 deletion(-)

git status --short
 M AGENTS.md
?? backend/scripts/download_bdi_manual.ps1
?? docs/prompts/f10-aderencia-numerica.md
?? docs/relatorios/2026-11-26-investigacao-bdi-oi.md

git rev-parse HEAD
2cdb98c17c4ceb283ff6e733c9c6bf163d24acac

git rev-parse refs/remotes/origin/main
8b2a07c3a4b91beb91245562016b0fcabc870b93
```

HEAD e `origin/main` não mudaram. Os dois untracked preexistentes continuam presentes e não foram alterados. Nenhum código, script, `PLAN.md`, ADR, `docs/spec.md` ou `docs/decisoes.md` foi modificado; nenhum commit, push, lint, teste ou build foi executado.
