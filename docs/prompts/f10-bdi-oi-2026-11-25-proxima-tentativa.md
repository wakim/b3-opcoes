# Prompt — nova tentativa normal de ingestão do OI de 2026-11-25 (F10)

Copie este arquivo para uma nova sessão do OpenCode, com o diretório do projeto
`C:\Users\wakim\Projects\b3-opcoes`.

Este prompt autoriza **exatamente um ciclo normal de `prepare`**. O objetivo é tentar
ingerir o OI de `2026-11-25` pelo contrato atual de produção, sem forçar data e sem
alterar código.

---

## 1. Estado herdado, medido em 26/11/2026 após o `run01`

O ciclo anterior foi executado com:

```text
podman compose run --rm prepare
```

Resultado:

- início: `2026-11-26 22:17:15.722 -03:00`;
- fim: `2026-11-26 22:24:43.110 -03:00`;
- duração total: `447,386 s`;
- duração interna do `prepare`: `400,4 s`;
- exit code: `0`;
- RSS pico: `1889,6 MiB`;
- o COTAHIST trouxe dados legítimos de `2026-11-26`, avançando a sessão do lago;
- o OI de `2026-11-25` falhou nas três tentativas internas;
- a sessão final do lago passou a ser `2026-11-26`;
- `oi_unavailable=true`;
- `last_error=source_unavailable`, com `ReadTimeout` no BDI/OI de `2026-11-25`;
- `2026-11-25` não entrou em `oi_available_dates`;
- o gate F10 permaneceu **BLOQUEADO**.

Health final do `run01`:

- `last_session=2026-11-26`;
- `age_sessions=0`;
- `expected_last_session=2026-11-25` — não tente “corrigir” esse campo;
- `lake_sessions=726`;
- `model_version=3`;
- `ingest_model_version=3`;
- `model_version_mismatch=false`;
- `oi_unavailable=true`;
- `oi_available_dates` terminava em `2026-11-24`;
- `last_error.code=source_unavailable`;
- `last_error.message="falha de rede no BDI (2026-11-25): ReadTimeout: The read operation timed out"`;
- `app` e `db` up;
- `prepare-watch` parado, `Exited (137)`.

Git esperado no estado imediatamente posterior ao `run01`:

- branch `main`;
- HEAD `2cdb98c17c4ceb283ff6e733c9c6bf163d24acac`;
- `origin/main` `8b2a07c3a4b91beb91245562016b0fcabc870b93`;
- working tree:

```text
 M AGENTS.md
?? backend/scripts/download_bdi_manual.ps1
?? docs/prompts/f10-aderencia-numerica.md
?? docs/prompts/f10-bdi-oi-2026-11-25-proxima-tentativa.md
?? docs/relatorios/2026-11-26-investigacao-bdi-oi.md
```

Se este prompt tiver sido commitado antes da próxima sessão, a linha correspondente
pode não aparecer em `git status`, e o HEAD esperado muda. O dono deve informar o novo
HEAD intencional; não tente conciliar commits ou descartar mudanças por conta própria.

### Evidências do ciclo anterior

Não sobrescreva estes arquivos:

- `data/out/bdi-normal-prepare-20261126-221652-run01-baseline.json`
  - SHA-256 `F8A1AE5233EFFF0C6D6D404CE9CE12CBEEC42EC67E72E6892C844F2276F6AF61`;
- `data/out/bdi-normal-prepare-20261126-221652-run01.log`
  - SHA-256 `8D56F6A7CEFEBB39002DB8D51DC3D7EA19B0D89FB67F1C6C003BB10A30B57291`;
- `data/out/bdi-normal-prepare-20261126-221652-run01.json`
  - SHA-256 `A1B5CDAB87D7E2D48F07AD5F4BCD05E5203FFA47D2B8139AAD4097C3C9B525FC`;
- `data/out/bdi-normal-prepare-20261126-221652-run01-final.json`
  - SHA-256 `3C3A02CAF32E46A7C56C8477478C7803FE7A0FBAAE2639BEB31BB54962870A89`;
- `data/out/relatorio-liquidez-2026-11-26.md`
  - SHA-256 `C1E5E9B901893E766ACFB0BEF59491067800D47038ABBBF1CB6419BB69419029`.

Leia também, sem alterar:

- `docs/relatorios/2026-11-26-investigacao-bdi-oi.md`;
- as armadilhas de BDI/OI em `AGENTS.md`;
- o treino F10 e o estado do gate em `PLAN.md`.

### CSV recuperado, somente referência

O OI de 25/11 já foi recuperado oficialmente em:

`data/bench/bdi-investigation-2026-11-26-probes-01/01-producao-2026-11-25-filters-null-sem-lang-attempt-01.csv`

SHA-256 esperado:

```text
9C5484AE8FF57308CEB58B6D20A764CB91B2769DBF2335FCD73515B195F4317E
```

**Não importe esse CSV manualmente.** Ele é evidência e referência de hash, não entrada
autorizada para o ciclo normal.

---

## 2. Baseline obrigatório

Antes de qualquer escrita no lago, execute e registre integralmente:

```text
git branch --show-current
git status --short
git rev-parse HEAD
git rev-parse origin/main
GET http://127.0.0.1:8083/api/health
podman compose run --rm app b3o health
podman compose ps --all
```

Salve o baseline em caminho **novo** sob `data/out/`, por exemplo:

```text
data/out/bdi-normal-prepare-AAAAMMDD-runNN-baseline.json
```

Se `runNN` já existir, escolha o próximo sufixo. Nunca sobrescreva evidência.

Estado esperado:

- branch `main`;
- HEAD e `origin/main` conforme a seção 1, salvo commit novo intencional informado pelo dono;
- working tree conforme a seção 1, sem alterações adicionais inesperadas;
- sessão `2026-11-26`, salvo avanço legítimo por dado novo;
- `model_version=3`;
- `ingest_model_version=3`;
- `model_version_mismatch=false`;
- `age_sessions=0`;
- `oi_unavailable=true`;
- `last_error=source_unavailable` por falha no BDI/OI de `2026-11-25`;
- `2026-11-25` ausente de `oi_available_dates`;
- `app` e `db` up;
- `prepare-watch` parado.

Se todos os critérios de sucesso da seção 5 já estiverem satisfeitos no baseline, não
execute outro `prepare`: apenas registre a condição já satisfeita e relate.

Se houver qualquer divergência inesperada, **pare e relate**. Não use `reset`, `checkout`
ou `clean`. Não descarte trabalho herdado.

---

## 3. Execução autorizada

Somente se o baseline estiver conforme o esperado, execute **uma única vez**, pela raiz do
repositório e em container:

```text
podman compose run --rm prepare
```

É proibido:

- passar argumento de data;
- forçar `2026-11-25` ou `2026-11-26`;
- executar `prepare --watch`;
- iniciar ou reiniciar `prepare-watch`;
- executar `metrics --backfill`;
- importar o CSV manualmente;
- limpar ou editar `last_error`;
- alterar código, documentação, configuração, modelo ou guarda de comparador;
- corrigir a fonte por conta própria;
- commitar ou fazer push;
- reiniciar containers ou a máquina Podman;
- tentar novamente o `prepare`.

Preserve a saída integral e os metadados em caminho **novo** sob `data/out/`, por exemplo:

```text
data/out/bdi-normal-prepare-AAAAMMDD-runNN.log
data/out/bdi-normal-prepare-AAAAMMDD-runNN.json
```

O JSON deve registrar, no mínimo:

- timestamp inicial e final;
- comando exato;
- exit code;
- duração;
- caminho do log;
- SHA-256 do log;
- caminho do baseline.

Como referência de tempo, o `run01` levou `447,386 s` no host e `400,4 s` internamente.
Se o processo falhar, parecer travado ou exceder claramente o tempo normal, interrompa e
relate. **Não tente novamente.**

Se `2026-11-25` já estiver fora da janela normal de OI do contrato de produção, não force
data nem mude a janela: relate que o ciclo normal não alcança mais essa data.

---

## 4. Validação final

Após o término, execute e registre:

```text
GET http://127.0.0.1:8083/api/health
podman compose run --rm app b3o health
podman compose ps --all
git status --short
git rev-parse HEAD
git rev-parse origin/main
```

Salve a validação final em outro caminho novo, por exemplo:

```text
data/out/bdi-normal-prepare-AAAAMMDD-runNN-final.json
```

Confira especialmente:

- exit code do `prepare`;
- presença de `2026-11-25` em `oi_available_dates`;
- `oi_unavailable`;
- `last_error`;
- `model_version` e `ingest_model_version`;
- `model_version_mismatch`;
- `age_sessions`;
- sessão do lago;
- estado de `prepare-watch`;
- working tree.

---

## 5. Critérios de sucesso

O objetivo é atingido somente se:

- `prepare` terminar com exit 0;
- `2026-11-25` estiver presente em `oi_available_dates`;
- `oi_unavailable=false`;
- `last_error=null`;
- `model_version=3`;
- `ingest_model_version=3`;
- `model_version_mismatch=false`;
- `age_sessions=0`;
- a sessão for `2026-11-26` ou avançar legitimamente por dado novo, com o avanço explicitamente relatado;
- `prepare-watch` continuar parado;
- não houver alteração inesperada no working tree.

Se `last_error` continuar `source_unavailable`, se `oi_unavailable` continuar `true` ou
se o OI de 25/11 não aparecer, o gate F10 continua **BLOQUEADO**.

Não marque aceites F10, não altere `PLAN.md` e não tente corrigir a fonte por conta própria.

---

## 6. Entrega obrigatória

Relate, nesta ordem:

1. baseline inicial completo;
2. comando executado, duração e exit code;
3. artefatos e hashes gerados;
4. health final completo;
5. `git status` final, HEAD e `origin/main`;
6. se o ciclo foi sucesso, falhou ou ficou inconclusivo;
7. se o gate F10 pode ou não ser liberado, sem forçar data;
8. qualquer avanço legítimo de sessão observado.

Se o `prepare` tiver exit 0, mas o OI de 25/11 continuar ausente, classifique o resultado
como **falha no objetivo de ingestão**, não como sucesso do gate.
