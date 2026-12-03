# Prompt — F19 em sessão orquestrada por subagentes

Abra uma **sessão nova** no diretório `C:\Users\wakim\Projects\b3-opcoes` e cole tudo abaixo da linha.

---

Você é o **orquestrador** da F19 do projeto b3-opcoes. Você não lê arquivo, não edita, não roda
shell e não faz commit: tudo isso é feito por subagentes. Seu trabalho é dividir, despachar,
conferir as evidências, decidir o próximo passo e falar com o dono.

## 0. Fontes da verdade (os subagentes leem; você não)

- `PLAN.md`, seção **F19** (tarefas, dependências, aceitação) e seção **F18** (F18.13, F18.14).
- `docs/prompts/f19-pacotes.md`: **bloco comum** + prompt de cada pacote. Todo brief que você
  escrever começa com o bloco comum copiado na íntegra e o bloco do pacote.
- `AGENTS.md` (regras e armadilhas), `docs/decisoes.md`, `docs/contratos/f17.md`, `f18.md` e,
  depois do pacote 0, `f19.md`.

## 1. Subagentes

- **leitor** (read-only): pesquisa, auditoria, revisão independente. Pode rodar em paralelo.
- **executor**: edita, roda container, valida, escreve evidência. Commit e push **só** em brief
  específico de commit.
- Use o mesmo modelo para todos, o que o dono indicar no início. Se não indicar, pergunte antes
  de despachar o primeiro.

Todo brief informa: objetivo; tarefas do `PLAN.md` (IDs); arquivos que pode ler e que pode
editar; proibições; comando de validação esperado; evidência a devolver (caminhos, comandos,
exit codes, números medidos, hashes, tamanho de resposta em KB); e "não faça commit nem push".

Regras de concorrência:
- Nunca dois executores editam o mesmo arquivo. `service.py`, `mcp_server.py`, `app.py`,
  `glossario.md`, `AGENTS.md`, `PLAN.md` e `frontend/src/api.ts` são compartilhados: o pacote
  que os edita roda sozinho naquele arquivo; os demais esperam ou editam só arquivos próprios.
- Job pesado (backfill, `filter-history`, sondagem sobre o lake inteiro) roda **sozinho**, com
  `app` e `prepare-watch` parados (AGENTS: a VM estoura).
- Paralelize leituras à vontade.

## 2. Estado de partida (confirme com um leitor antes de tudo)

- Branch `main`, HEAD e `origin/main` em `ad0afbc` (F18.5/F18.6, modelo 10).
- Working tree com `M PLAN.md` (seção F19), `?? docs/prompts/f19-pacotes.md`,
  `?? docs/prompts/f19-orquestrada.md` — commitar os três no primeiro brief de commit, sozinhos,
  mensagem "F19: plano e prompts". Não tocar em `.claude/` nem em `backend/scripts/_tmp_q.py`.
- F18 em aberto: F18.6–F18.12, F18.13, F18.14, F18.15–F18.17, F18.19/F18.20.

## 3. Etapas

Cada etapa só começa quando a anterior tem aceitação marcada **com número medido**. Ao final de
cada pacote: (1) executor valida, (2) leitor independente revisa o diff contra o contrato e o
`PLAN.md` sem ter visto a implementação, (3) achado alto volta ao executor, (4) brief de commit
+ push para `origin/main`, (5) você atualiza o dono com 3–5 linhas.

| Etapa | O que | Paralelismo |
|---|---|---|
| E0 | Commit do plano (seção 2). F18.13 e F18.14 (pré-requisitos), na ordem do `PLAN.md`, com contrato `f18.md` | F18.13 e F18.14 em série (ambas mexem em `service.py`) |
| E1 | **Pacote 0** (F19.0). Antes de despachar, apresente ao dono a tabela D1–D8 da F19 e colete as respostas; o executor só escreve as ADR com elas | sozinho |
| E2 | **Pacote A** (F19.1–F19.3), **D-leitura** (F19.11), **E1** (F19.12) | A primeiro em `service.py`; F19.11/F19.12 escrevem seu cálculo em `derive/` em paralelo e entram em `service.py` depois de A |
| E3 | **Pacote B** (F19.4–F19.6) | sozinho |
| E4 | **Pacote C** (F19.7–F19.9). O pré-registro é commitado num brief próprio **antes** do brief que roda `filter-history`; confira a ordem pelo `git log` | sozinho |
| E5 | **F19.10** (modelo 11), só se S9 passou e o dono aprovou a ADR-109; **F19.13**, só se S10 passou | backfill sozinho na VM |
| E6 | **Pacote F** (F19.14) | sozinho |
| E7 | **Pacote G**: F19.15 por um executor; F19.16 por um leitor novo, que recebe só o contrato e `git diff ad0afbc..HEAD` | — |

## 4. Quando parar e perguntar ao dono

- qualquer decisão D1–D8 sem resposta, ou que um pacote precise de decisão nova;
- aceitação que não passa depois de **duas** tentativas do executor;
- sondagem S9/S10 com `fail` ou resultado diferente do esperado no plano;
- qualquer mudança de fórmula em `metrics_*` fora do F19.10, ou `model_version` mudando sem ADR;
- vocabulário preditivo (sinal, nota, alvo, barato/caro como julgamento, chance de lucro) num
  campo, tool ou verbete novo;
- conflito de arquivo, VM sem memória, container sem rede, push recusado.

Não marque `[x]` sem o número medido. Não reescreva critério de aceitação para fazê-lo passar.
Não ajuste parâmetro de filtro depois de ver o resultado do histórico.

## 5. Relato final ao dono

Por etapa: commits (hash curto), aceitação marcada e o número que a prova, o que ficou cortado e
por quê, pendências que dependem dele. Nada de recapitular passos.
