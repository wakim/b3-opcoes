# Prompt — retomada da F15 (2ª continuação, a partir de 01/12/2026)

Você é o **orquestrador e integrador** da F15 no projeto `b3-opcoes`
(`C:\Users\wakim\Projects\b3-opcoes`, branch `main`, runner `podman compose`).

Leia, nesta ordem, **antes de editar**:

1. `docs/relatorios/2026-12-01-f15-revisao.md` — a revisão independente (F15.17) que **reprovou**
   a fase com 4 achados altos e o que cada um exige;
2. `docs/relatorios/2026-12-01-f15.md` — o relatório de execução, inclusive a §10 (resolução do
   bloqueio do `K_d`);
3. `docs/contratos/f15.md` inteiro — fonte da verdade (fórmulas, schemas, donos de arquivo, flags);
4. `PLAN.md`, seção F15 (estado + aceitação) e `AGENTS.md` inteiro.

---

## 1. Estado de partida (leia antes de rodar qualquer coisa)

- **HEAD:** `79747b5` (`F15.16`). Depois dele há correções da revisão **não commitadas** no working
  tree (`backend/src/b3o/...`, `backend/scripts/...`, `PLAN.md`).
- `AGENTS.md` e `README.md` têm alteração **do dono** e não podem entrar em commit nem ser
  sobrescritas (no último commit do AGENTS.md a seção F15 foi stageada sem a linha do dono, via
  `git hash-object -w` + `git update-index --cacheinfo`; o working tree preserva a alteração dele).
- **`STOCK_VERSION` = 3**, `model_version` = **8** (intocado). O backfill da versão 3 foi disparado
  e pode ter sido interrompido pela pausa: **confirme antes de seguir**.
- O `prepare-watch` está **parado** (`podman compose stop prepare-watch` foi executado).
- O app está no ar com a imagem **antiga** (sem o glossário Nível 4 e sem as correções de
  `payloads`/`service`).

## 2. Primeiro passo: fechar o backfill da versão 3

```powershell
podman compose ps
podman compose run --rm test python scripts/f15_hash_metrics.py > data/out/f15ctx-hash-v3-check.json
podman compose run --rm test b3o stock-metrics --backfill        # se ainda não terminou, rode inteiro
podman compose run --rm test b3o stock-metrics --date 2026-11-30  # 2x: mesmo sha
podman compose run --rm test python scripts/f15_hash_metrics.py > data/out/f15ctx-hash-v3-after.json
```

Exija: **177.004 linhas, 728 sessões, 271 papéis**, todas com `stock_version = 3`;
`metrics_series`/`metrics_underlying`/`metrics_term` com sha256 **idêntico** ao de
`data/out/f15ctx-hash-v3-before.json`; `--date` 2× com o **mesmo sha do backfill** (comparação de
bytes só vale depois da correção do `schema=` no merge — se divergir, é regressão).

Depois:

```powershell
podman compose run --rm test python scripts/f15_slow_path.py --all   # ≤ 1e-9 em todas as colunas
podman compose run --rm test python scripts/f15_recalc.py            # ≤ 1e-6 (última sessão)
```

A prova `--all` agora aplica o **mesmo anulamento** de `unexplained_gap` do pipeline (§4.1.8) e o
conjunto de "gap de mercado" vem da própria tabela; se falhar, **pare e relate** (não afrouxe a
tolerância).

## 3. Segundo passo: imagem e app

O código e o glossário só valem dentro da imagem (`ADR-073`, código copiado):

```powershell
podman compose build app
podman compose up -d app prepare-watch
curl.exe -s http://localhost:8083/api/health
```

Confira em `data.f15`: `stock_metrics.stock_version = 3`, `mismatch = false`, `f15_failures = []`,
`last_refdate = 2026-11-30`. Depois exercite o **estágio 7b**, que nunca rodou de verdade:

```powershell
podman compose --profile jobs run --rm prepare
```

Tem de aparecer a linha `proventos N evento(s) declarado(s)` (antes ele era pulado pelo `if universe:`)
e `health.f15.corporate_actions.rows > 0`.

## 4. Terceiro passo: smokes (e a contagem nova do `mcp_smoke`)

```powershell
podman compose run --rm test python scripts/context_smoke.py
podman compose run --rm test python scripts/mcp_smoke.py
podman compose run --rm test python scripts/structure_smoke.py
podman compose run --rm test python scripts/liquid_smoke.py
podman compose run --rm test python scripts/positions_smoke.py
podman compose run --rm test python scripts/journal_smoke.py
```

- **Meça e registre** a contagem do `mcp_smoke` (agora são **9 tools**; o "62/62" do AGENTS/PLAN é
  velho) e confirme que o critério de `stock_version` passou a comparar com o `health`, não com `1`.
- `context_smoke` roda ~271 papéis × 2 chamadas (HTTP + MCP) e leva ~20 min; o critério é < 3 s por
  papel, envelope, `stock_version` e ≤ 200 KB. Se a app estiver sendo reiniciada no meio, ele morre
  com `Server disconnected` — rode sozinho.
- **Caso novo obrigatório no `context_smoke`:** `GET /api/t/PETR4/context?sections=price` tem de
  devolver **200** (era 500; a correção está no working tree e precisa de teste que a cubra).

## 5. Quarto passo: documentação que falta (F15.16 residual)

1. `docs/contratos/f15.md`: §4.1.8 com a exceção de **gap de mercado** (≥ 5 papéis no mesmo dia,
   ADR-084) e o anulamento por janela; §4.2 com `warmup_short`/`window_short`/`flat_window`
   emitidas; §4.11 com `vol_rel_20` como **diferença**; §3.1 com `STOCK_VERSION` 3; §9.1 com o
   universo do 7b vindo do `prepare_state`.
2. `docs/spec.md` §15: os mesmos pontos + `rv_shock_date`/`rv_shock_share_pct` na seção `vol` +
   `meta.truncated` real.
3. `docs/decisoes.md`: **ADR-084** (gap de mercado não anula campo; gap idiossincrático anula) com
   os números medidos (26/10 = 45 papéis; outros 22 dias = 1–2; 68 linhas no total). Registrar
   também as decisões que ficaram explícitas: `max_drawdown_252_pct` exige **253** barras (o §4.3
   fala em mínimo 120 para as janelas de retorno); nomes `atr14_pct_pct_252`/`vol_rel_20_pct_252`
   ficam como estão (percentil de um múltiplo, unidade duplicada aceita) ou são renomeados — decidir
   e escrever; `IBOV11` publica nível do índice em campos `_brl` — **decisão do dono**, registrar
   como pendência, não mudar sozinho.
4. `docs/glossario.md`: ajustar o parágrafo do `meta` (o `in_universe` está em `data`, não no
   `meta`) e o verbete de `changes` (`vol_rel_20` é diferença). Regenerar a imagem depois (o
   `/api/glossary` serve a cópia da imagem).
5. `AGENTS.md`: acrescentar à seção F15 as armadilhas novas medidas — o `if universe:` que matava o
   7b, o filtro `kind in CASH_KINDS` que matava a escala declarada, o gap de mercado ×
   idiossincrático, o `sections=price` que dava 500 e o `meta.truncated` que era sempre falso.
6. `PLAN.md`: marcar/atualizar a aceitação com a evidência medida e **registrar a contagem nova do
   `mcp_smoke`**.

## 6. Quinto passo: re-revisão (F15.17)

Peça ao **mesmo revisor** (sessão nova, read-only) uma re-revisão fechada nos 4 achados altos e nos
médios que foram corrigidos, contra `docs/relatorios/2026-12-01-f15-revisao.md`. Só marque o
critério "revisão independente sem achado aberto de severidade alta" quando o relatório novo disser
isso. O que **não** for corrigido tem de virar decisão escrita (ADR), nunca sumir do relatório.

## 7. Commit e push

Commit por pacote verde, mensagens no padrão do projeto (`F15.10: …`, `F15.16: …`), sem
`AGENTS.md`/`README.md` do dono. No fim:

```powershell
git push origin main
```

## 8. Proibições (valem para você e para subagentes)

- Não subir `model_version` (segue **8**) nem alterar `metrics_series/underlying/term`.
- Não tocar em arquivos congelados do contrato §2 (`metrics/pipeline.py`, `metrics/series.py`,
  `metrics/underlying.py`, `derive/`/`ingest/` pré-existentes, `store/metrics.py`, `store/lake.py`,
  `config.yaml`, `frontend/`, `backend/pyproject.toml`, `backend/uv.lock`, `Dockerfile`,
  `compose.yaml`, journal/migrations).
- Não criar `tests/`; não adicionar dependência.
- Nada preditivo em campo, flag, texto de tool ou verbete (sem `signal_class|premium|acerto|ranking|
  caro|barato|recomend`).
- Runner oficial é `podman compose`; nada roda no Python/Node do host.
- Toda fórmula nova exige **1 número conferido à mão** por caminho independente, anotado no
  relatório.
- **Pare e relate** se: a prova do `K_d` voltar a falhar > 1e-9; o backfill passar de 30 min;
  `metrics_*` de opções mudar de sha; `beta_252` de BOVA11 × IBOV11 sair de 0,9–1,1; ou aparecer
  alteração alheia em arquivo de pacote.
