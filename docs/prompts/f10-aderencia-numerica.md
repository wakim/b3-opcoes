# Prompt — executar o F10 por aderência numérica às referências de mercado

Copie este arquivo para uma nova sessão do OpenCode, com o diretório do projeto `b3-opcoes`.
Ele foi escrito para o modo de orquestração: o agente principal integra, valida, commita e faz push;
subagentes recebem briefs pequenos e não editam arquivos concorrentes.

---

Você é o **orquestrador e integrador** do F10. Execute a fase inteira sem pedir confirmação a cada passo,
mas pare nas condições listadas no fim.

**Pasta:** `C:\Users\wakim\Projects\b3-opcoes`  
**Runner oficial:** `podman compose`  
**Branch:** `main`  
**Modelo autorizado para correções pequenas:** `opencode-go/hy4-flash-free`, variante padrão.

## 1. Objetivo

O dono quer que nosso algoritmo produza valores iguais aos de sites consolidados de mercado,
sempre que a comparação for legítima.

Isso significa:

- buscar **aderência numérica**, não apenas registrar divergências;
- usar B3Lab, OBM e opcoes.net.br como referências conforme a matriz do `PLAN.md`;
- corrigir o algoritmo interno quando a divergência for bug reproduzido;
- não alterar fórmula apenas para igualar uma metodologia opaca ou diferente;
- quando a fórmula mudar, subir `model_version` e recalcular todo o histórico;
- gerar o relatório F10.6 somente depois das correções e revalidações.

O princípio continua: **Python calcula, agente interpreta, humano decide**. Nenhum número pode nascer de LLM.

## 2. Baseline e primeira ação

Antes de qualquer trabalho, rode nesta ordem:

```powershell
git status --short
git log --oneline -8
git log --oneline origin/main..HEAD
git diff --check
```

Depois:

```powershell
GET http://127.0.0.1:8083/api/health
podman compose ps
podman compose logs --tail 40 prepare-watch
```

Estado esperado:

- health em `2026-11-25`, `model_version=2`, `age_sessions=0`;
- `prepare-watch` saudável e ocioso;
- nenhum relatório F10.6;
- `PLAN.md` e `docs/prompts/f10-aderencia-numerica.md` podem estar modificados como baseline desta atualização de plano;
- `backend/scripts/bench_compare.py` pode ainda estar modificado se o P6-B não tiver sido commitado;
- nenhum outro arquivo inesperado deve ser sobrescrito.

Se health estiver em outra sessão/modelo ou houver mudança inesperada, **pare e relate**. Não tente
conciliar datas, limpar arquivos, resetar ou descartar diff.

## 3. Leituras obrigatórias

Leia integralmente, nesta ordem:

1. `PLAN.md`, especialmente F10 e a Aceitação F10;
2. `AGENTS.md`;
3. `docs/glossario.md`;
4. `docs/spec.md`;
5. `docs/decisoes.md`, especialmente ADR-019, ADR-023/024, ADR-034 e ADR-051;
6. `data/bench/f10_1-verificacoes.md`;
7. `backend/scripts/bench_compare.py`;
8. `backend/scripts/bench_recalc.py`;
9. manifests ativos:
   - `data/bench/2026-11-25/manifest.json`;
   - `data/bench/2026-11-25/b3lab/manifest.json`;
   - `data/bench/structures-2026-11-25-petr4/manifest.json`;
   - `data/bench/structures-2026-11-25-petr4/plan.json`;
10. JSONs intermediários existentes em `data/bench/2026-11-25/`, sem sobrescrever nenhum deles;
11. este prompt.

Ignore backups/tmp apenas para descoberta, mas não os apague.

## 4. Preservação de dados

O JSON principal é artefato preservado:

- `data/bench/2026-11-25/benchmark-2026-11-25.json`;
- 35.171.880 bytes;
- SHA-256 `bc6f514334a187faadba173c0b481ed90b819031e1b701e4a5f6f775fa4d994f`.

Nunca o regrave. Trials, backups, manifests e brutos também são preservados.

Se precisar de um JSON novo, escolha um sufixo ainda inexistente. Se um caminho já existir, inspecione
antes de decidir; não sobrescreva. `data/` e `data/out/` ficam fora do git.

## 5. Hierarquia das referências

### 5.1 B3Lab — preço teórico e gregas

É a referência primária para Black-Scholes quando recebe exatamente os mesmos inputs:

- `S/F`, `K`, `T`, `r`, `σ` e `q`;
- `r` contínua;
- `T = du/252`;
- `q` explícito;
- saída exibida com 4 casas.

O alvo é igualdade até a precisão publicada, com tolerância numérica declarada. Diferenças de
dia corrido/dia útil, por 1 ponto/1% de vol ou por ação/contrato devem ser normalizadas antes de
qualquer conclusão.

### 5.2 OBM — dados de mercado equivalentes

É a referência primária para:

- fechamento, strike, vencimento e prêmio;
- IV por série e agregados;
- OHLC, curva ETTJ e proventos;
- forward e métricas recalculadas com inputs equivalentes;
- estruturas cuja metodologia esteja declarada.

Campos diretos devem coincidir após normalização. `skew_25d_30d_ratio` é put 25Δ menos put 50Δ,
levadas a 30 dias corridos, com peso por negócios; **não é RR25**.

### 5.3 opcoes.net.br — segunda referência

Use para grade, IV por série e cabeçalho VH/CALLs/PUTs.

- A coluna real é `Vol. Impl. (%)` e contém fração; multiplique por 100.
- O cabeçalho permanece descritivo enquanto a metodologia não for confirmada.
- Não confunda opcoes.net.br com opcoesbr.com.br.

### 5.4 Tolerância

Fixe a tolerância por métrica **antes** de comparar:

- campo direto: precisão da fonte;
- calculadora: meia unidade da última casa exibida;
- métrica recalculada: tolerância numérica explicitada;
- sempre publique `n`, mediana, P90, máximo e outliers.

## 6. Trabalho obrigatório

### Etapa A — fechar o P6-B, se ainda estiver pendente

Confirme se `backend/scripts/bench_compare.py` já foi commitado.

Se não estiver:

1. revise o diff inteiro;
2. confirme as guardas de sessão/modelo, extração validada do OBM e flags de metodologia;
3. execute estático, sintético e negativo descritos no prompt anterior;
4. rode o comparador real para um output novo;
5. audite os números de referência;
6. somente então commite `fix(f10): endurece guardas do comparador` e faça push.

Não declare F10 concluído nessa etapa.

### Etapa B — construir a matriz de divergências

A partir do JSON intermediário válido, produza uma matriz por métrica contendo:

- fonte, artefacto, URL e data de acesso;
- sessão e `model_version`;
- unidade bruta e normalizada;
- inputs usados;
- `n`, mediana, P90 e máximo das diferenças;
- tolerância;
- classificação preliminar: `metodologia`, `liquidez`, `dado_externo` ou `bug_interno`.

Separe:

- dados diretos;
- cálculos com inputs idênticos;
- métricas recalculadas;
- campos descritivos sem metodologia confirmada.

### Etapa C — reproduzir cada possível bug interno

Para todo outlier material:

1. confirme sessão, contrato e unidade;
2. reproduza o número por caminho independente;
3. compare com a implementação interna;
4. identifique a causa exata;
5. só classifique como bug se a reprodução sustentar a conclusão.

Não abra correção para:

- diferença de metodologia declarada;
- tick/ruído de fechamento;
- livro largo ou um lado só;
- grade do OBM em breakeven/máximo;
- dado externo ausente ou metodologia não confirmada.

### Etapa D — corrigir bugs internos reproduzidos

O orquestrador não implementa correções diretamente.

Para cada defeito real:

1. escreva um brief pequeno com arquivo, sintoma, causa reproduzida, correção esperada e validação;
2. dispare **um** subagente HY4 Flash por vez;
3. não permita edição concorrente no mesmo arquivo;
4. revise o diff inteiro novo;
5. execute validação no lago real;
6. commite e faça push por pacote verde.

Escopo permitido após evidência:

- `backend/src/b3o/derive/`;
- `backend/src/b3o/metrics/`;
- `backend/src/b3o/query/` e API, se o campo precisar ser exposto;
- `backend/scripts/bench_compare.py` e `bench_recalc.py`;
- `docs/glossario.md`, `docs/spec.md`, `docs/decisoes.md` e `AGENTS.md` quando a definição, decisão ou armadilha mudar;
- `PLAN.md` apenas para refletir o resultado real.

Nenhuma correção pode violar a regra da `QueryService` única.

### Etapa E — recalcular quando a fórmula mudar

Se a correção alterar fórmula, unidade, calendário ou construção histórica:

1. suba `model_version`;
2. registre a decisão e o motivo;
3. recalcule **todo** o histórico;
4. confirme que rank, percentil e z não misturam modelos;
5. repita o benchmark com o novo modelo;
6. preserve os JSONs anteriores como evidência.

### Etapa F — relatório F10.6

Somente após as correções e revalidações, gere:

`data/out/benchmark-AAAA-MM-DD.md`

O relatório deve conter:

- matriz completa de cobertura;
- fonte, URL, data de acesso e sessão;
- unidade e inputs;
- tolerância e estatísticas;
- antes/depois de cada correção;
- outliers e classificação;
- bugs reproduzidos e commits correspondentes;
- limitações e ausências ratificadas;
- veredito por métrica;
- confirmação de `model_version` e recálculo integral quando aplicável.

Não commite o relatório: `data/out/` é artefato local.

## 7. Pontos que já exigem investigação

Não trate estes como bugs automaticamente; investigue e classifique:

- gamma interno raw `0.001012` vs. B3Lab `0.1012`: candidato ×100 existe, mas a causa precisa ser reproduzida;
- theta B3Lab por dia corrido vs. interno por dia útil;
- vega/rho B3Lab por 1% e rho parcial com `q` fixo;
- API interna não expõe rho;
- rank/percentil interno difere do VI histórico do OBM;
- z do VRP externo pode ficar `null` por falta de 252 pontos IV−RV30;
- expected move interno difere do recálculo com `forward_30d` e straddle;
- DTL externo fica `null` quando OI falta; `latest_positions` não substitui OI;
- breakeven/máximo da grade do OBM é metodologia externa;
- put caixa e venda coberta permanecem ausentes pelas flags ratificadas.

## 8. Validação obrigatória

Sem suíte de testes (ADR-019). Valide no dado real e por caminho independente.

Comandos mínimos, pela raiz:

```powershell
podman compose --profile bench config --quiet
podman compose --profile bench run --rm -e PYTHONPYCACHEPREFIX=/tmp/b3o-pycache bench python -m py_compile /scripts/bench_capture.py /scripts/bench_b3lab.py /scripts/bench_structures.py
podman compose run --rm -e PYTHONPYCACHEPREFIX=/tmp/b3o-pycache test python -m py_compile scripts/bench_recalc.py scripts/bench_compare.py
podman compose run --rm test ruff check scripts/bench_capture.py scripts/bench_b3lab.py scripts/bench_structures.py scripts/bench_recalc.py scripts/bench_compare.py
git diff --check
```

Se `backend/src/b3o/` mudar:

```powershell
podman compose run --rm test ruff check src
podman compose run --rm test b3o health
podman compose run --rm test b3o metrics --backfill
```

Ajuste os comandos ao pacote, mas sempre dentro do container.

Para cada fórmula alterada, confira pelo menos um número à mão por caminho independente e registre
a medição no `AGENTS.md`.

## 9. Critérios de aceitação

Use a Aceitação F10 do `PLAN.md`. Além dela:

- nenhuma divergência material sem classificação;
- nenhuma correção sem reprodução independente;
- nenhuma fórmula alterada só para igualar site;
- inputs idênticos antes de comparar;
- unidades normalizadas antes de calcular diferença;
- `model_version` e recálculo integral comprovados quando a fórmula mudou;
- JSON principal e brutos preservados;
- F10.6 gerado somente no fim;
- nenhum checkbox marcado antes de o critério passar.

## 10. Git e commits

- Um commit por pacote verde;
- mensagem no formato `tipo(escopo): resultado`;
- push para `origin main` depois de cada pacote;
- subagentes não commitam nem façam push;
- nunca use reset, checkout ou clean para descartar trabalho herdado;
- normalize CRLF antes do commit.

## 11. Pare e pergunte somente se

1. houver mudança inesperada no working tree ou no health;
2. a referência exigir conta, credencial, serviço pago ou contrato;
3. a correção exigir decisão de produto que o `PLAN.md` não cobre;
4. houver conflito entre duas fontes de verdade documentadas;
5. um recálculo integral não couber no ambiente ou ameaçar dados preservados.

## 12. Resposta final obrigatória

Informe:

- veredito do F10 por métrica;
- referências e tolerâncias usadas;
- divergências classificadas;
- bugs internos reproduzidos e corrigidos;
- commits e hashes dos JSONs;
- `model_version` final e situação do recálculo;
- estado final de git/health;
- quais critérios da Aceitação F10 passaram e quais permanecem pendentes;
- caminho do relatório F10.6, se ele foi gerado.

Não declare F10 concluído enquanto qualquer critério da Aceitação F10 estiver pendente.
