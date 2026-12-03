# F19 — prompts por pacote (um agente por pacote)

Plano: `PLAN.md` → seção F19. Contrato: `docs/contratos/f19.md` (existe a partir do pacote 0).
Cole o **bloco comum** e, abaixo dele, o bloco do pacote. Um agente por vez em pacotes que
dependem um do outro; os marcados "paralelo" podem rodar juntos.

## Bloco comum (vai em todo prompt)

```
Projeto b3-opcoes (C:\Users\wakim\Projects\b3-opcoes). Antes de qualquer código leia, nesta ordem:
PLAN.md (seção F19 e a tarefa do seu pacote), docs/contratos/f19.md (se existir), docs/spec.md
nas seções citadas, AGENTS.md (regras e armadilhas) e docs/decisoes.md (ADR-023, 024, 099, 104
e 106 em diante).

Regras que não se quebram:
- O Python calcula; nenhum número nasce de LLM. Nada de campo chamado sinal, nota, alvo ou chance
  de lucro. A F19 é descritiva: filtros e ordens vêm de parâmetros do dono.
- Uma camada de consulta: HTTP e MCP chamam o mesmo QueryService.
- Ausência = null + flag nomeada, nunca 0. Data da sessão vem do lake, não do relógio.
- Resposta sem parâmetro novo sai byte a byte igual à de antes.
- Fórmula gravada nova em metrics_* sobe model_version com backfill integral (só o F19.10 faz isso).
- Sem tests/ (ADR-019): valide no dado real e entregue um script de recálculo independente
  (não importa b3o) para pelo menos um campo do pacote, com o resultado em data/out/f19-<pacote>-*/.
- Tudo roda em container (podman compose, da raiz). Job pesado com app e prepare-watch parados.
- Todo campo novo tem verbete em docs/glossario.md e tipo no frontend/src/api.ts quando for exposto.

Ao terminar: rode a aceitação do pacote no PLAN.md e marque [x] só o que passou, com o número
medido; registre armadilhas novas no AGENTS.md; commit do pacote e push para origin/main.
Se a aceitação não passar, não marque; escreva o que falta.
```

## Pacote 0 — contrato, ADRs e sondagens (sozinho)

```
Tarefa F19.0. Pré-requisito: F18.13 e F18.14 marcadas no PLAN.md; se não estiverem, pare e avise.
1. Escreva ADR-106…111 em docs/decisoes.md a partir da tabela D1–D8 da F19, com a resposta do dono
   (pergunte a ele qualquer decisão sem resposta; não decida sozinho).
2. Sondagem S9 (só lake): conte, por ano, quantas papel-sessões ganham iv_atm_30d com o fallback
   de vencimento do F19.10 e quantos papéis distintos isso dá em 02/12/2026. Script em
   backend/scripts/f19_probe.py.
3. Sondagem S10: fonte oficial de classificação setorial da B3 (URL, formato, colunas, cobertura
   do universo). Status ok/partial/fail.
4. Grave data/out/f19-fontes-AAAA-MM-DD.json e escreva docs/contratos/f19.md: cada campo com
   fórmula, unidade, flag de ausência, onde aparece e verbete; lista branca de campos do filtro;
   cortes conforme S9/S10.
```

## Pacote A — ficha de entrada (paralelo com D-sondagem e E1)

```
Tarefas F19.1, F19.2, F19.3. Função pura em backend/src/b3o/derive/entry_sheet.py; leitura em
QueryService.entry_sheets; rota GET /api/entry-sheets; tool MCP entry_sheet. Reaproveite
derive/cost.py (custo), metrics_term (exp_move_1s por vencimento), o p_itm_rn da F18.14 e os
campos de fluxo da F17.2/F18.3. Meça o tamanho da resposta: teto 60 KB por página.
```

## Pacote B — filtros salvos (depois de A)

```
Tarefas F19.4, F19.5, F19.6. Migration Alembic 0004 (append-only, como o journal da F7; leia as
armadilhas do F7 no AGENTS.md). Avaliador puro em derive/filters.py. Tools MCP filters e
filter_save (ADR-107). Integração no prepare-watch e no brief. Prove o filtro de exemplo da
aceitação contra uma consulta DuckDB escrita à mão.
```

## Pacote C — histórico condicional (depois de B)

```
Tarefas F19.7, F19.8, F19.9. Comece pelo pré-registro do filtro de exemplo e faça o commit dele
ANTES de escrever ou rodar o filter-history. Use o motor derive/strategy.py sem mudar a semântica
dele. Base incondicional obrigatória. Prova de ausência de look-ahead por permutação, no mesmo
método do F1b (docs/relatorios/2026-11-23-validacao-f1b.md). Não ajuste parâmetro do filtro
depois de ver o resultado.
```

## Pacote D — cobertura (sondagem no pacote 0; backfill sozinho na VM)

```
Tarefas F19.10 (só se S9 passou e a ADR-109 aprovou) e F19.11. F19.10 sobe model_version para 11
e roda o backfill integral com app e prepare-watch parados (armadilhas da F18.5 no AGENTS.md).
Prova EXCEPT ALL 0/0 nas papel-sessões que já tinham iv_atm_30d. F19.11 é leitura, sem versão.
```

## Pacote E — IV relativa (E1 em paralelo com A)

```
Tarefas F19.12 e, se S10 passou, F19.13. Campos no screen (include=relative) e no context.
Confira iv_rel_bova_pts de PETR4 em 02/12/2026 com a conta à mão da aceitação.
```

## Pacote F — interface (depois de B e C)

```
Tarefa F19.14. Siga docs/direcao.md (agulha na régua, sem cor fora do gráfico) e as armadilhas de
frontend do AGENTS.md. Valide no navegador em 412 e 1280 px com zero erro de console e confira
cada número da tela contra a API.
```

## Pacote G — fecho e revisão

```
F19.15 por um agente; F19.16 por outro agente, read-only, que recebe só o contrato e o diff da
F19 e lista achados por gravidade. Achado alto volta para o pacote dono antes de fechar.
```
