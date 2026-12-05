# Opções B3 — dados, agente e painel

Ferramenta pessoal de apoio à decisão em opções de ações da B3. Ingestão diária dos arquivos públicos da B3 (EOD), métricas derivadas calculadas em Python, servidor MCP para um agente de IA e PWA instalável no celular.

**O princípio:** o Python calcula, o agente interpreta, o humano decide. Nenhum número exibido ou citado é produzido por modelo de linguagem.

O produto é um **painel descritivo**: o sinal de reversão do prêmio de volatilidade foi testado e não passou (ADR-023), então nada aqui classifica, recomenda ou prevê.

---

## A ideia em uma tela

```
B3 (COTAHIST + OI + curva DI + negócios) + CVM (resultados, documentos) + agenda macro
        │  prepare / prepare-watch (condicional, a cada hora)
        ▼
Parquet + DuckDB  ──►  QueryService  ──┬──►  MCP  ──►  agente
                                       └──►  HTTP ──►  PWA (celular)
```

Duas portas, **uma** camada de consulta. Se as duas divergirem, a ferramenta perde a razão de existir.

- **Lake** (Parquet particionado por ano, num volume nomeado): cotações brutas, pernas e eventos de strike, curva de juros, posições em aberto, métricas por série, por vencimento e por papel. Escrito só pelo `prepare`.
- **Journal** (PostgreSQL, append-only): posições da Carteira, decisões e previsões do Diário, filtros salvos e seus acertos.
- **`model_version`**: toda mudança de fórmula sobe a versão e recalcula o histórico inteiro.

---

## Mapa dos documentos

| Arquivo | Para quê |
|---|---|
| [`docs/spec.md`](docs/spec.md) | fonte da verdade técnica: schema, fórmulas, tools, rotas, convenções |
| [`docs/arquitetura.html`](docs/arquitetura.html) | porquê das decisões, com diagramas (abrir no navegador) |
| [`docs/glossario.md`](docs/glossario.md) | verbetes de cada métrica, servidos na aba "Aprender" |
| [`docs/direcao.md`](docs/direcao.md) | direção visual: paleta, tipografia, regras |
| [`docs/ui-mobile.html`](docs/ui-mobile.html) · [`docs/ui-mockup.html`](docs/ui-mockup.html) | mockups de estrutura das telas |
| [`docs/contratos/`](docs/contratos) | contratos de API e de dado por área |
| [`docs/decisoes.md`](docs/decisoes.md) | log de decisões (ADRs) |
| [`AGENTS.md`](AGENTS.md) | regras e armadilhas do dado, para quem (ou o que) mexer no código |

---

## Estrutura

```
backend/     Python: pyproject.toml, uv.lock, config.yaml, src/b3o/, scripts/
frontend/    Vite + React + TypeScript — SPA servida estática pelo FastAPI
data/        relatórios locais (fora do git); o lake vive no volume b3o-lake
docs/        spec, decisões, contratos, glossário
scripts/     certificados (local e tailnet)
compose.yaml · Dockerfile · AGENTS.md · README.md
```

Backend e frontend são projetos separados, cada um com seu lock e seu build; o que os liga é o `compose.yaml` e o mesmo processo FastAPI servindo `/api`, `/mcp` e o `dist` do frontend.

---

## Como rodar

Tudo em container. O host precisa de **Podman com `podman compose`** ou Docker (`docker compose` funciona igual; o `compose.yaml` é padrão) e `git`. Nada de Python/Node no host. O acesso padrão é local: `http://localhost:8083`.

```powershell
podman compose up -d app prepare-watch                    # app + MCP (/mcp) e atualização horária do lake
podman compose run --rm prepare                           # roda a ingestão uma vez, à mão
podman compose run --rm test b3o health                   # estado do lake e da versão do cálculo
podman compose run --rm test b3o screen --date 2026-11-19 # painel descritivo
podman compose run --rm test b3o metrics --date 2026-11-19
podman compose run --rm test b3o struct --date 2026-11-19 `
  --underlying PETR4 --leg "option:PETRL44:short:100" --leg "stock:PETR4:long:100" --capital 5000
```

Verificação contra o app no ar (o compose injeta `B3_MCP_URL`/`B3_HTTP_URL`):

```powershell
podman compose run --rm test python scripts/mcp_smoke.py
podman compose run --rm test python scripts/structure_smoke.py
podman compose run --rm test python scripts/positions_smoke.py   # schema PostgreSQL descartável
podman compose run --rm test python scripts/journal_smoke.py     # schema PostgreSQL descartável
```

O projeto não tem suíte de testes: a validação é rodar no dado real e conferir números por um caminho independente (ver `AGENTS.md`).

### Frontend

```powershell
podman compose --profile build run --rm web                                                  # build oficial → frontend/dist
podman compose --profile build run --rm --entrypoint sh web -c "npm run lint && npm run typecheck"
podman compose --profile build run --rm --entrypoint sh web -c "npm run coverage"            # campo ↔ glossário
podman compose --profile dev up web-dev                                                      # dev server opcional
```

### HTTP e HTTPS na mesma porta (8083)

O `b3o.localserve` aceita os dois protocolos no mesmo socket: olha o primeiro byte, termina o TLS quando é handshake e repassa HTTP em claro para o uvicorn em loopback.

- `http://localhost:8083` — sem certificado; `localhost` é contexto seguro (PWA e service worker funcionam).
- `https://localhost:8083` — TLS com o certificado de `certs/` (local ou tailnet).

**Certificado local** — `scripts/local-cert.ps1` emite uma CA própria e um certificado com SAN para `localhost`, `127.0.0.1`, `::1`, `app` e `host.containers.internal`. A CA não é instalada no store por padrão:

```powershell
pwsh scripts/local-cert.ps1            # emite/renova certs/localhost-local.*
pwsh scripts/local-cert.ps1 -Install   # uma vez, num terminal visível: confia na CA
# .env:
#   B3_TLS=1
#   B3_TLS_CERT=localhost-local
podman compose up -d app
```

Clientes Python podem usar `SSL_CERT_FILE=certs/ca-bundle.pem`.

**Tailnet (opcional)** — sem `B3_TLS_CERT`, o app usa o certificado da tailnet (`scripts/https-cert.ps1`, `certs/<B3_TLS_DOMAIN>.crt|.key`):

```dotenv
B3_TLS=1
B3_TLS_DOMAIN=<máquina>.<tailnet>.ts.net
B3_MCP_ALLOWED_HOSTS=<máquina>.<tailnet>.ts.net,<máquina>.<tailnet>.ts.net:*
```

```powershell
pwsh scripts/https-cert.ps1
podman compose up -d app
tailscale serve --bg --https=8443 http://127.0.0.1:8083
```

O certificado da tailnet vale 90 dias e não se renova sozinho: agende o `https-cert.ps1` (1×/dia). **Não use `tailscale funnel`**: a leitura não tem autenticação. A porta 8080 do host pertence a outro projeto; não publique o b3o nela.

No celular: iPhone (Safari) → Compartilhar → "Adicionar à Tela de Início"; Android (Chrome) → menu → "Instalar app".

---

## O que o app mostra

- **Hoje** — busca de papel, painel descritivo do universo (com e sem opções), bloco de liquidez e acertos dos filtros salvos.
- **Ticker** — preço, volatilidade implícita × realizada, estrutura a termo, cadeia de opções e o **builder de estrutura** (payoff, breakevens, prêmio, perda/ganho máximo, capital, gregas e cenários; tudo vem do `POST /api/structure`, nada é calculado em TS).
- **Série** — detalhe de uma opção.
- **Funil** e **Filtros** — ficha de entrada filtrável, filtros salvos (versionados) e o histórico de cada filtro.
- **Carteira** — registro de posições.
- **Diário** — decisões, previsões estruturadas e calibração pessoal.
- **Aprender** — glossário de todas as métricas.

O seletor **Expert / Leigo** no header troca a linguagem (termos por extenso e ajuda curta no Leigo); a escolha fica salva no navegador. O app é um **PWA**: funciona offline com a última sessão persistida.

A avaliação de estrutura (`b3o struct`, `POST /api/structure`, tool `structure_eval`) é cálculo, não gravação: não vira posição nem journal, e **não sugere, compara ou ordena** estruturas. `quantity` é em **ações** (1 contrato = 100).
