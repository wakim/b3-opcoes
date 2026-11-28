# F10 — fechar o modelo 5 (estilo A/E) e validar o comparador rápido

Prompt de continuação, escrito em 28/11/2026. Leia antes: `AGENTS.md` (ordem de leitura e convenções; tudo em container, `MSYS_NO_PATHCONV=1` no Git Bash, sem suíte de testes), `PLAN.md` § F10, `docs/f10-tolerancias.md` (ADR-056) e `docs/decisoes.md` ADR-057.

## Onde paramos

1. **Captura de aceite de 27/11 (ADR-056): 12/20 gates.** Resultado em `data/out/benchmark-2026-11-27-gates.{json,md}` e no PLAN (commit `4968404`). O A4 (estilo A/E) revelou um bug interno.
2. **Bug do estilo corrigido (ADR-057, modelo 5).** `backend/src/b3o/ingest/parse.py` `style_of`: agora decide pelo **sufixo depois da raiz** (`token[len(raiz):].endswith("E")`). Antes, raiz terminada em `E` (VALE, WEGE, BBSE, CYRE, MRVE, EGIE, TAEE…) com token = raiz pura (americana) era gravada `E`. `backend/config.yaml` está em `model_version: 5`.
3. **`prepare --year` 2024, 2025 e 2026 rodaram com exit 0** (16:50–16:56 de 28/11). Conferência por fora: a regra reescrita em SQL bate com o `style` gravado em **7.878.987/7.878.987** linhas de opção, zero divergência (`data/out/f10-model5-style-20261128/independent_style.py`, `style-check.txt`). Calls que passaram de E para A: 2024 **90.783**, 2025 **114.304**, 2026 **140.360**; puts e `null` iguais (antes: `f10-style-pre-counts.txt`). VALE3 27/11: 126 calls com token `VALE` = `A`, 104 `VALEE` = `E`.
4. **Backfill integral das métricas (modelo 5) concluído com exit 0** às 18:11 de 28/11 (75 min; `data/out/f10-model5-style-20261128/run.log` e `backfill.log`): 727 sessões, `metrics_series` **7.826.975**, `metrics_underlying` **117.681**, `metrics_term` **705.371**, contagens iguais às do modelo 4. sha256: série `4c5013f46920…`, papel `152d594b2f66…`, termo `4602839926b3…`. Ainda falta conferir no lake se está tudo `model_version = 5` e sem NULL (passo 1).
5. **O `prepare-watch` está PARADO** (`podman stop b3-opcoes-prepare-watch-1`). A `app` ainda roda a imagem antiga (modelo 4).
6. **Comparador otimizado** (`backend/scripts/bench_compare.py`; foi validado só por análise estática, nunca rodou contra a API):
   - Uma chamada `/api/t/{papel}/chain` por (papel, vencimento), com `liquidity=all`. Como a cadeia não pagina (60 linhas no máximo), ele divide a faixa de |Δ| ao meio até caber.
   - Série que não vier na cadeia vai para `/api/s` como antes (preserva `internal_stale` com a data e o 404).
   - `--workers` (padrão 4, máximo 8); `--legacy-series-fetch` mantém o caminho antigo.
   - Em `payload` vai a linha da cadeia, não o histórico de 60 dias; nenhum gate lê o histórico.
   - Estatísticas de chamada e tempo em `sources.api.series_fetch`.
   - Estimativa para 27/11: ~950 chamadas em vez de 1.695.
   - Ressalva: o `model_version` da cadeia é o máximo do lake, o do `/api/s` é o da linha. Isso só importa com o lake em modelos misturados.
   - Prova de equivalência: `data/out/f10-bench-compare-speed/equivalence.py` (compara os dois JSONs; tem que dar `n_differences = 0`).

7. **Otimização do backfill de métricas, no branch `perf/metrics-backfill`** (commit `21b50c9`, no GitHub, **não** está no `main`). Mexe em `backend/src/b3o/metrics/pipeline.py` e `backend/src/b3o/query/service.py`, sem mudar fórmula e sem subir `model_version`:
   - spot em lote (`spot_bars_many`), em vez de varrer o COTAHIST uma vez por papel;
   - soma de negócios de 5 pregões com cache por sessão (`option_trades_on`), em vez de `series_history` a cada dia;
   - `log_df` memorizado;
   - OHLC ajustado preparado uma vez por papel.

   O subagente mediu em memória, contra o `main`, 3 trechos (início do lake, virada do ano, escala do SBSP3): linhas idênticas por `repr`, float bit a bit, e tempo de **353,8 → 29,6 s**, **242,8 → 21,6 s** e **247,3 → 18,9 s**. A estimativa para o backfill inteiro é de ~80 para ~40–50 min, mas não foi medida. **A prova por disco não rodou.** Diagnóstico e scripts em `data/out/f10-metrics-speed/` (`profile_day.txt`, `prove_identical.py`, `selftest_prove.py`, `run_proof.sh`).

## O que fazer, nesta ordem

1. **Backfill.** Leia `data/out/f10-model5-style-20261128/run.log`.
   - Se tiver `backfill exit=0`: siga.
   - Se não tiver: confira com `podman ps` se não há container `test-run` de metrics ainda vivo. Então rode em segundo plano `MSYS_NO_PATHCONV=1 podman compose run --rm test b3o metrics --backfill`, com log, uma vez só (~45 min; uma linha por bloco, 37 blocos). Não conclua que travou só pelo tempo.
   - Depois confira no lake: `metrics_series`, `metrics_underlying` e `metrics_term` todos `model_version = 5` e sem NULL; contagens de linhas e sessões (727) iguais às do modelo 4 (`metrics_series` 7.826.975, `metrics_underlying` 117.681, `metrics_term` 705.371); e se a contagem mudou, explique por quê.
2. **Imagens.** `podman compose build app prepare-watch && podman compose up -d app prepare-watch`. Depois `/api/health` (porta 8083) tem que mostrar `model_version=5`, `ingest_model_version=5`, `model_version_mismatch=false`, `last_error=null` e `last_session` igual à do lake.
3. **Conferir o efeito do modelo 5 por fora**, em 1–2 papéis afetados (VALE3, BBSE3):
   - o `chain` mostra as calls `VALE…` com token `VALE` como `A`;
   - o forward de 27/11 do vencimento mais próximo de VALE3 é recalculado por paridade só com pares E/E, à mão em DuckDB, e bate com o `metrics_term`;
   - diga quanto o forward e a `iv_atm_30d` de VALE3 mudaram entre o modelo 4 e o 5.

   Registre tudo no `AGENTS.md`: atualize o bullet "A regra do estilo erra em raiz que termina em `E`" com "corrigido (ADR-057, modelo 5)" e os números novos. **Não** toque nas 3 linhas do dono sobre o BDI que já estão modificadas e sem commit no `AGENTS.md`: faça commit só dos seus trechos.
4. **Prova de equivalência do comparador**, no lake modelo 5 já estável. Use o mesmo `--input-dir /data/bench/2026-11-27` da execução original (comandos de referência: `data/out/f10-capture-2026-11-27/`).
   - Primeiro, em segundo plano, o legado, ~85 min: `MSYS_NO_PATHCONV=1 podman compose run --rm test python scripts/bench_compare.py --date 2026-11-27 --input-dir /data/bench/2026-11-27 --legacy-series-fetch --output /data/out/f10-bench-compare-speed/legacy.json`.
   - **Só depois que o legado terminar**, o novo com `--workers 4` e `--output /data/out/f10-bench-compare-speed/new.json`. Não rode os dois ao mesmo tempo: a `app` é uma só e a máquina tem 3,7 GiB.
   - Por fim: `MSYS_NO_PATHCONV=1 podman compose run --rm --no-deps test python /data/out/f10-bench-compare-speed/equivalence.py /data/out/f10-bench-compare-speed/legacy.json /data/out/f10-bench-compare-speed/new.json --output /data/out/f10-bench-compare-speed/diff.json`.
   - Critério: `n_differences = 0`. Diferenças em `health_before`/`health_after` não contam. Qualquer outra é bug do caminho novo, e o legado vale até ser corrigido.
   - Registre o tempo e as contagens de chamadas das duas execuções.
5. **Gates de 27/11 no modelo 5 (só descritivo).** Rode `bench_gates.py` sobre o `new.json` com saída nova (o script se recusa a sobrescrever), para ver o A4 e o que mais mudou. **Isto não é aceite:** pelo P-L, 27/11 não é recapturado nem rejulgado. O aceite do modelo 5 é numa sessão nova, com captura nova (`bench_capture`/`bench_b3lab`/`bench_structures`) e os mesmos limiares, sem mudar nenhum. Pergunte ao dono antes de capturar.
6. **Provar e integrar a otimização do backfill** (depois dos passos 1–5; o lake oficial em modelo 5 é a referência).
   - `git switch perf/metrics-backfill`. Rode da raiz `sh data/out/f10-metrics-speed/run_proof.sh short` (~15–25 min): o código de referência é o do `main` (`REF_COMMIT`, padrão `main`) e o novo é o da árvore. Depois rode `full` (~45–60 min; backfill inteiro num lake copiado, comparado com `/data`).
   - Critério: `RESULT=IDENTICAL` ou `RESULT=CONTENT_IDENTICAL` nas três tabelas. Qualquer `DIFF` impede a integração: a otimização não entra e você relata a primeira divergência.
   - Registre o tempo por bloco das duas versões e confira quanto disco os lakes copiados ocupam; apague `lake-short`/`lake-new` depois da prova, só com o OK do dono.
   - Se passar: merge no `main`, rebuild da `app` e do `prepare-watch`, push, e uma armadilha no AGENTS (`spot_bars` por papel custava ~9 min de setup; `stat` no bind 9p ~60 ms cada).
   - Rode um backfill pesado de cada vez: nunca dois juntos, nem junto com o comparador.
7. **Documentar e enviar.**
   - Atualize no PLAN § F10 o modelo 5, a prova do comparador e o retrato de 27/11 no modelo 5.
   - Coloque no AGENTS as armadilhas novas: cadeia sem paginação; custo fixo de ~2,5 s por chamada da API.
   - Commit por pacote e push para `origin main` (SSH).
   - Nenhum checkbox da Aceitação F10 é marcado.

## Pendências que continuam abertas (não resolver sem reproduzir por fora)

- **Falhas na calculadora B3Lab:** preço teórico em 6/26 séries (B1), delta em 3/26 (B3), theta em 2/26 (B6). O teórico interno bate o fechamento em 26/26. A hipótese de a B3Lab arredondar os valores digitados explica só uma parte.
- **ITUB4, volatilidade realizada de 60 dias (D3):** diferença de 0,16 ponto, com dividendo excluído dos dois lados. Hipótese: as datas excluídas não são as mesmas.
- **Erros de pré-registro**, que só se corrigem com um novo registro julgado numa sessão seguinte:
  - A3 (`du`): o OBM conta a partir da data da captura e conta 24/12 e 31/12/2027 como dias úteis;
  - A6 (volume/negócios): o COTAHIST corta `trades` acima de 99.999, e o OBM agrega algo além do lote `010`;
  - D5 (VRP): a tolerância de 1e-6 é menor que o arredondamento de 6 casas dos três insumos.
