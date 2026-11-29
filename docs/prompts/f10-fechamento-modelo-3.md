# Prompt — fechar o F10 no modelo 3 com a sessão de referência 25/11/2026

Copie este arquivo para uma nova sessão do OpenCode, com o diretório do projeto
`C:\Users\wakim\Projects\b3-opcoes`.

Este prompt substitui o estado esperado de `docs/prompts/f10-aderencia-numerica.md`, que ainda
fala em modelo 2 e sessão 25/11 como sessão atual. O objetivo é **concluir o F10**, não apenas
produzir outro JSON intermediário.

---

## 1. Estado herdado

Depois do `run02` de 26/11/2026:

- branch `main`;
- HEAD `2cdb98c17c4ceb283ff6e733c9c6bf163d24acac`;
- `origin/main` `8b2a07c3a4b91beb91245562016b0fcabc870b93`;
- working tree esperado:

```text
 M AGENTS.md
?? backend/scripts/download_bdi_manual.ps1
?? docs/prompts/f10-aderencia-numerica.md
?? docs/prompts/f10-bdi-oi-2026-11-25-proxima-tentativa.md
?? docs/prompts/f10-fechamento-modelo-3.md
?? docs/relatorios/2026-11-26-investigacao-bdi-oi.md
```

- lago em `2026-11-26`, com 726 sessões;
- `model_version=3` e `ingest_model_version=3`;
- backfill integral do modelo 3 concluído;
- gamma já corrigido e reproduzido em 32/32 séries B3Lab;
- OI de 25/11 ainda ausente;
- `oi_unavailable=true`;
- `last_error=source_unavailable` por `ReadTimeout` no BDI/OI de 25/11;
- `prepare-watch` parado, `Exited (137)`;
- o `run02` teve exit 0, mas falhou no objetivo de ingestão;
- o gate F10 continua bloqueado.

Evidência do `run02`:

- `data/out/bdi-normal-prepare-20261126-223115-run02-final.json`
- SHA-256 `07637B523A5F705FAC21BBBB263B712B7B76F2B5112B3F9FA20FFD570C84D0C6`.

O P6-B preservado é retrato do modelo 2:

- `data/out/benchmark-2026-11-25-p6b-stale.json`
- 19.504.273 bytes;
- SHA-256 `67429C376F9B17FE06F53DEB30A4513023B39E367BBF3CB6BCBFD05632964362`.

### Sobre 4A/4B/4C

A documentação anterior cita “recapturas/lacunas 4A/4B/4C”, mas **não define esses IDs em lugar
nenhum**. Não invente uma definição retroativa. Para esta retomada, use os seguintes IDs
operacionais e registre a definição no relatório de lacunas:

- **4A — saúde e OI de 25/11:** liberar o gate de saúde sem importar CSV manualmente;
- **4B — comparação histórica 25/11 no modelo 3:** permitir reler a sessão 25/11 depois de o lago
  ter avançado para 26/11, sem misturar sessões nem modelos;
- **4C — cobertura externa e reuso/recaptura dos brutos:** resolver as capturas modelo 2, as
  páginas ausentes e as referências que não podem ser recapturadas para 25/11.

---

## 2. Leituras obrigatórias

Leia integralmente, nesta ordem:

1. `PLAN.md`, especialmente F10 e a Aceitação F10;
2. `AGENTS.md`;
3. `docs/spec.md`;
4. `docs/decisoes.md`, especialmente ADR-019, ADR-023/024, ADR-034, ADR-051 e ADR-052;
5. `docs/glossario.md`;
6. `docs/prompts/f10-aderencia-numerica.md`;
7. `docs/prompts/f10-bdi-oi-2026-11-25-proxima-tentativa.md`;
8. `docs/relatorios/2026-11-26-investigacao-bdi-oi.md`;
9. `data/bench/f10_1-verificacoes.md`;
10. `backend/scripts/bench_capture.py`;
11. `backend/scripts/bench_b3lab.py`;
12. `backend/scripts/bench_structures.py`;
13. `backend/scripts/bench_compare.py`;
14. `backend/scripts/bench_recalc.py`;
15. os manifests ativos de P3/P4/P5 e o JSON intermediário preservado.

Não siga as expectativas antigas de health do prompt F10 original. O baseline desta sessão é o
estado descrito na seção 1.

---

## 3. Regras não negociáveis

- Python calcula; agente interpreta; dono decide. Nenhum número de relatório nasce de LLM.
- Não importar manualmente o CSV recuperado de 25/11.
- Não forçar data no `prepare`, na API ou na captura.
- Não sobrescrever brutos, manifests, backups ou JSONs preservados.
- Não editar um manifesto modelo 2 para fingir que ele foi capturado no modelo 3.
- Não chamar `/api/v1` do OBM diretamente nem contornar a UI pública.
- Não tratar put caixa ou venda coberta como disponíveis: valem ADR-051.
- Não usar `latest_positions` como substituto de OI.
- Não alterar fórmula, unidade, calendário ou construção histórica sem reproduzir bug interno por
  caminho independente.
- Se uma fórmula mudar, subir `model_version`, registrar a decisão e recalcular todo o histórico.
- Não marcar checkbox do F10 antes de o critério passar.
- Não usar `reset`, `checkout` ou `clean` para descartar trabalho herdado.
- Todo comando oficial roda em container.

---

## 4. Baseline obrigatório

Antes de qualquer escrita no lago, execute e preserve integralmente:

```powershell
git status --short
git branch --show-current
git rev-parse HEAD
git rev-parse origin/main
GET http://127.0.0.1:8083/api/health
podman compose run --rm app b3o health
podman compose ps --all
```

Confira também os SHA-256 das evidências preservadas listadas neste prompt. Salve o baseline em
caminho novo sob `data/out/`, por exemplo:

```text
data/out/f10-fechamento-modelo3-AAAAMMDD-HHMMSS-baseline.json
```

Se houver divergência inesperada, pare e relate. Não concilie sessões nem descarte mudanças.

---

## 5. Etapa 4A — liberar o gate de saúde

### 5.1 Se o gate já estiver verde

Se `2026-11-25` já estiver em `oi_available_dates`, `oi_unavailable=false`, `last_error=null`,
modelos `3/3`, `mismatch=false` e `age_sessions=0`, não execute outro `prepare`. Registre a
condição já satisfeita.

### 5.2 Se o gate continuar bloqueado

Este prompt autoriza **no máximo um ciclo normal** nesta sessão:

```powershell
podman compose run --rm prepare
```

Proibido:

- passar argumento de data;
- forçar 25/11 ou 26/11;
- executar `prepare --watch`;
- iniciar ou reiniciar `prepare-watch`;
- importar o CSV manualmente;
- alterar timeout, payload, retry ou parser do BDI;
- limpar `last_error` na mão;
- tentar uma segunda vez se esta falhar.

Preserve saída integral, timestamps, duração, exit code e hashes em caminhos novos. Se o ciclo
falhar no objetivo, o gate permanece bloqueado. Você pode continuar o trabalho offline de 4B/4C,
mas **não pode gerar o F10.6 nem marcar aceite**.

### 5.3 Se o OI de 25/11 entrar depois de as métricas já existirem

O `prepare` incremental calcula métricas das sessões novas; ele não necessariamente recalcula
25/11 só porque o OI atrasado chegou. Depois de um gate verde, atualize explicitamente a sessão
de referência:

```powershell
podman compose run --rm app b3o metrics --date 2026-11-25
```

Antes e depois, preserve:

- contagens de `metrics_series` e `metrics_underlying` de 25/11;
- `model_version`;
- rank/percentil/z de PETR4, VALE3 e BBAS3;
- `days_to_liquidate` de pelo menos um papel conferido por cálculo independente
  `Σ OI / quantidade média 20d`.

Não faça backfill integral se nenhuma fórmula mudou. Se o OI não entrar, `days_to_liquidate` de
25/11 continua `null` e o gate não libera.

---

## 6. Etapa 4B — comparação histórica de 25/11 no modelo 3

Hoje o lago está em 26/11. O comparador P6 exige que o health atual seja exatamente 25/11 e
`/api/s` não aceita data. Por isso o P6 preservado não pode ser simplesmente “rodado de novo” no
modelo 3.

### 6.1 Contrato read-only da série

Implemente suporte histórico opcional, sem alterar o comportamento default:

- `QueryService.series(ticker, maturity, days=60, date=None)`;
- `date=None` continua usando a última sessão;
- `date=2026-11-25` usa essa sessão como corte, consulta `refdate <= date` e devolve
  `as_of_session=2026-11-25`;
- `payloads.series_payload` repassa a data;
- `GET /api/s/{ticker}/{maturity}?date=AAAA-MM-DD` aceita a data;
- por consistência, a tool MCP `series` pode receber `date: str | None = None`, mantendo o default;
- documento em `docs/spec.md` (§7 e §9).

Não é mudança de fórmula: `model_version` continua 3.

Valide no dado real:

```text
GET /api/s/PETRL44/2026-12-18
GET /api/s/PETRL44/2026-12-18?date=2026-11-25
```

A segunda resposta deve:

- declarar `as_of_session=2026-11-25`;
- ter `last.date=2026-11-25` se houve negócio da série nessa sessão;
- não misturar a linha de 26/11;
- preservar gregas e strikes do modelo 3.

### 6.2 Guardas do comparador

Atualize `bench_compare.py`:

- `fetch_series` deve enviar `date=args.date`;
- `/api/screen` e `/api/t` já recebem a data; valide também `as_of_session` das respostas;
- o health atual pode estar **em 26/11 ou depois**, mas nunca antes de 25/11;
- o modelo atual deve ser inteiro, sem `model_version_mismatch` e sem `last_error`;
- cada endpoint deve devolver exatamente `as_of_session=2026-11-25`;
- health antes e depois precisam ter o mesmo modelo e a mesma sessão atual; se o lago avançar
  durante a comparação, aborte;
- o JSON novo deve registrar separadamente:

```text
reference_date = 2026-11-25
comparison_model_version = 3
health_current_session = 2026-11-26
```

A guarda dura de sessão permanece para os endpoints. O que muda é apenas a distinção entre
“sessão atual do lago” e “sessão histórica de referência”.

### 6.3 Validação do contrato

- `podman compose run --rm test ruff check src scripts/bench_compare.py`;
- `podman compose run --rm app b3o health`;
- `podman compose run --rm test python scripts/mcp_smoke.py` — 53/53;
- `podman compose run --rm test python scripts/structure_smoke.py` — 93/93;
- `git diff --check`;
- se frontend/types mudarem, `npm run lint` e `tsc --noEmit` no container.

Rebuilde as imagens afetadas antes de testar a API. Não inicie `prepare-watch`.

---

## 7. Etapa 4C — brutos, modelos e cobertura externa

### 7.1 Inventário de lacunas

Produza um registro novo, por exemplo:

```text
data/out/f10-gap-register-2026-11-25.md
```

No mínimo, trate:

1. cinco páginas `obm_vi_historico_*` com `page_http_error` no P3;
2. manifests P3/P4/P5 declarando modelo 2 enquanto o lago está em modelo 3;
3. `/api/s` histórico, resolvido em 4B;
4. OI/DTL de 25/11, resolvido em 4A;
5. rho ausente na API interna;
6. IV do B3Lab usada como input, não como output comparável;
7. theta/vega do OBM ausentes ou com unidade não confirmada;
8. DF/VRP-z/DTL externos ausentes por insumo ou metodologia;
9. put caixa e venda coberta ausentes por ADR-051;
10. rank/percentil do OBM e cabeçalho do opcoes.net.br com metodologia não equivalente.

Cada item precisa de: evidência, impacto na matriz, tentativa de fechamento, classificação e
veredito. Nenhuma célula fica “pendente” sem dono e motivo.

### 7.2 Reuso dos brutos de 25/11

Os sites OBM e opcoes.net.br só mostram o último pregão. Não os force a mostrar 25/11 e não use
uma captura de 26/11 como se fosse 25/11.

Hashes de referência:

| Artefato | SHA-256 |
|---|---|
| `data/bench/2026-11-25/benchmark-2026-11-25.json` | `BC6F514334A187FAADBA173C0B481ED90B819031E1B701E4A5F6F775FA4D994F` |
| `data/bench/2026-11-25/manifest.json` | `70ABD59C62D523FE3BC248672F31DF3F7345E652FBD0E03A63D9570F196BE7ED` |
| `data/bench/2026-11-25/b3lab/manifest.json` | `A4A6F56CB2CE645DD14B163D86AB8E24C74A139C3C9358F763EFCF57FBA04DAA` |
| `data/bench/structures-2026-11-25-petr4/manifest.json` | `9D8EBB80C18D7C3D5239907CEBF0BFDCA4963E01278AB2702F3EFC864DD01AC9` |
| `data/bench/f10-gamma-repro-20261126-run5.json` | `8AA7E30DD06514D2FE3F1F3644E60C7168C49696099B55DE29E7BAF1561613A4` |

Regras de reuso:

- **P3:** o bruto de mercado é independente do `model_version` interno. Pode ser reutilizado se
  sessão, hashes e artefatos baterem. Registre `capture_model_version=2` e
  `comparison_model_version=3`; não edite o manifesto original.
- **P4/B3Lab:** recalcule `F`, `DF`, `t`, `du` e `sigma` no modelo 3 para 25/11 e compare com os
  inputs capturados. Só reutilize a saída externa se os inputs forem equivalentes e a prova
  ficar registrada. Se algum input mudou, faça captura nova da calculadora em diretório novo.
- **P5:** recalcule o baseline interno das estruturas no modelo 3. Reutilize a saída OBM somente
  se pernas, quantidades, strikes, spot e demais inputs baterem com o plano preservado. Se a
  UI pública não puder mais reproduzir 25/11, marque `dado_externo`/indisponível; não invente
  número.
- Qualquer reuso precisa de metadados novos com `reused_from`, hash, sessão, modelo de captura,
  modelo de comparação e prova de equivalência. Manifestos antigos permanecem intocados.

### 7.3 Recapturas permitidas

- B3Lab pode ser recapturado com inputs do modelo 3, pois a calculadora não depende da sessão.
- Páginas de histórico do OBM podem ser tentadas novamente pela UI pública, mas só entram se a
  referência de 25/11 for comprovada.
- OBM/opcoes.net.br de último pregão não podem ser usados para falsificar uma recaptura de 25/11.
- Nenhuma credencial, serviço pago ou acesso autenticado pode ser introduzido.

---

## 8. Reexecução do P6/P7 no modelo 3

Gere um output novo, por exemplo:

```text
data/out/benchmark-2026-11-25-model3.json
```

Comando-base, após 4B e a resolução dos manifests:

```powershell
podman compose run --rm test python scripts/bench_compare.py --date 2026-11-25 --output /data/out/benchmark-2026-11-25-model3.json
```

Preserve o P6-B `stale`. Não o sobrescreva.

Antes de olhar diferenças, fixe por métrica:

- unidade interna e externa;
- inputs;
- tolerância;
- precisão publicada;
- regra de ausência.

Confirmações obrigatórias:

- gamma B3Lab deixa de ser candidato ×100 e passa a bater direto até a precisão de 4 casas
  (meia unidade = `0,00005`);
- as 32 séries continuam com `gamma_externo / gamma_api = 100` apenas como evidência histórica do
  bug; no modelo 3 a razão correta é aproximadamente 1;
- preço, delta, theta e vega do B3Lab mantêm tolerância de calculadora;
- IV por série tem OBM e opcoes.net.br como referências EOD;
- RV20/30/60 e `rv_shock_day` são recalculados por `bench_recalc`;
- rank/percentil, VH e skew do OBM só têm gate numérico se a construção for equivalente;
- `days_to_liquidate` só é comparado com OI real de 25/11;
- estruturas seguem ADR-051 e a metodologia de grade do OBM.

Se aparecer novo bug interno:

1. reproduza por caminho independente;
2. identifique a causa exata;
3. corrija em pacote pequeno;
4. valide no lago real;
5. se mudou fórmula, suba `model_version` e faça backfill integral;
6. repita o benchmark com output novo.

Não ajuste fórmula apenas para igualar metodologia externa.

---

## 9. Relatório F10.6

Somente com o gate de saúde verde e o P6/P7 modelo 3 validado, gere:

```text
data/out/benchmark-2026-11-25.md
```

O relatório precisa ter:

- matriz completa da seção F10 do `PLAN.md`;
- fonte, URL, data de acesso e sessão de referência;
- unidade bruta e normalizada;
- inputs;
- `n`, mediana, P90, máximo e outliers;
- tolerância fixada antes da comparação;
- classificação `metodologia`, `liquidez`, `dado_externo` ou `bug_interno`;
- antes/depois do gamma;
- prova do backfill modelo 3;
- fechamento explícito de 4A/4B/4C;
- ausências ratificadas e limitações;
- veredito por métrica;
- commits das correções.

`data/out/` fica fora do git. O relatório não é commitado.

---

## 10. Aceitação e encerramento

Use os nove critérios da Aceitação F10 do `PLAN.md`. Não declare F10 concluído enquanto qualquer
um estiver pendente.

Depois de todos passarem:

1. atualize o estado real do F10 em `PLAN.md`;
2. marque somente os critérios comprovados;
3. atualize `AGENTS.md` com armadilhas novas e números medidos;
4. registre ADR se houve decisão de contrato ou metodologia;
5. commite por pacote verde e faça push para `origin main`;
6. preserve todos os brutos e JSONs.

Resposta final obrigatória:

- veredito por métrica;
- referências e tolerâncias;
- divergências classificadas;
- bugs reproduzidos e corrigidos;
- commits e hashes dos JSONs;
- `model_version` final e situação do backfill;
- health/git finais;
- critérios F10 aprovados e pendentes;
- caminho do F10.6;
- situação de 4A/4B/4C.

---

## 11. Pare e pergunte somente se

1. houver mudança inesperada no working tree ou no health;
2. uma referência exigir conta, credencial, serviço pago ou contrato;
3. uma correção exigir decisão de produto que o `PLAN.md` não cobre;
4. houver conflito entre fontes de verdade documentadas;
5. um backfill integral não couber no ambiente ou ameaçar dados preservados;
6. o OI continuar bloqueado depois do único ciclo normal autorizado — nesse caso, entregue o
   trabalho offline feito, mas mantenha o gate e o F10 bloqueados.
