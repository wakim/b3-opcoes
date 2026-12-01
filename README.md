# Opções B3 — dados, agente e painel

Ferramenta pessoal de apoio à decisão em opções de ações da B3. Ingestão diária dos arquivos públicos da B3 (EOD), métricas derivadas calculadas em Python, servidor MCP para um agente de IA e PWA instalável no celular.

**O princípio:** o Python calcula, o agente interpreta, o humano decide. Nenhum número exibido ou citado é produzido por modelo de linguagem.

---

## Estado

| | |
|---|---|
| Planejamento | ✅ completo — spec v0.7, direção visual, log de decisões (ADR-001…068) |
| Código | 🟢 **F0–F5 e F8 completos**; **F6 e F7 implementados e validados tecnicamente, aceitação do dono pendente**; F9 (Expert/Leigo) implementada; F10 encerrado como descritivo; F11/F12 (convenções contra sites, sensibilidade da IV, dividendo implícito, IV no padrão dos sites, desconto com taxa efetiva) entregues. Lake 2024–2026 (727 sessões até 27/11/2026), `model_version=7`, painel descritivo, API/MCP, PWA offline, Carteira e Diário/calibração. F1b: o sinal **não passou** (ADR-023); nada preditivo é construído. |
| Fase atual | **Uso de F6/F7** — F6 aguarda reconciliação de 2 posições; F7 aguarda 30 pregões de uso e ≥ 10 previsões avaliadas |
| Runtime | 🐳 tudo em container (`compose.yaml`); runner no host: `podman compose` |
| Repositório | `git@github.com:wakim/b3-opcoes.git` (SSH), só o branch `main` — push por pacote |

O trabalho segue o [`PLAN.md`](PLAN.md), fase por fase. O caminho oficial de execução é `podman compose`; no host ficam Podman, `git` e (para publicar o PWA) Tailscale.

---

## Mapa dos documentos

| Arquivo | Para quê |
|---|---|
| [`PLAN.md`](PLAN.md) | **comece aqui**: fases, tarefas, estimativas, critérios de aceitação |
| [`docs/spec.md`](docs/spec.md) | fonte da verdade técnica: schema, fórmulas, tools, rotas, convenções |
| [`docs/arquitetura.html`](docs/arquitetura.html) | porquê das decisões, com diagramas (abrir no navegador) |
| [`docs/glossario.md`](docs/glossario.md) | conteúdo da aba "Aprender": 3 níveis, "erro comum" por métrica |
| [`docs/ui-mobile.html`](docs/ui-mobile.html) | mockup navegável do PWA |
| [`docs/ui-mockup.html`](docs/ui-mockup.html) | mockup desktop (tabela larga da cadeia) |
| [`AGENTS.md`](AGENTS.md) | regras e armadilhas do dado, para quem (ou o que) mexer no código |
| [`docs/decisoes.md`](docs/decisoes.md) | **log de decisões**: o que foi decidido sem o dono, com padrão adotado, motivo e ponto de revisão |
| [`docs/relatorios/`](docs/relatorios) | pareceres e autos-relatórios das sessões (inclui o da F5-PreB) |
| [`docs/prompts/`](docs/prompts) | prompts de execução autônoma por fase (`f0-f1b`, `f3`, `f4`, validações) |
| [`BACKLOG.md`](BACKLOG.md) | o que fica para depois, e por quê |

---

## Estrutura

```
backend/     Python: pyproject.toml, uv.lock, config.yaml, src/b3o/, scripts/
frontend/    Node/Vite — SPA servida estática pelo FastAPI (F5-A)
data/        lake Parquet (fora do git); journal operacional no volume PostgreSQL
docs/        spec, decisões, contratos, glossário, relatórios
compose.yaml · Dockerfile · PLAN.md · AGENTS.md · README.md
```

Backend e frontend são projetos separados, cada um com seu lock e seu build; o que os
liga é o `compose.yaml` (e, em produção, o mesmo processo FastAPI servindo `/api` e `/mcp`).

---

## A ideia em uma tela

```
B3 (COTAHIST + OI + curva DI) + CVM (datas de resultado)
        │  prepare (1×/dia, condicional)
        ▼
Parquet + DuckDB  ──►  QueryService  ──┬──►  MCP  ──►  agente
                                       └──►  HTTP ──►  PWA (celular)
```

Duas portas, **uma** camada de consulta. Se as duas divergirem, a ferramenta perde a razão de existir.

---

## Como vai rodar

Tudo em container. O host precisa de **Podman com `podman compose`** (aqui) ou Docker (`docker compose` funciona igual, o `compose.yaml` é padrão) e `git`. Nada de Python/Node instalados no host no caminho oficial. O acesso padrão é **local, HTTP, sem certificado**: `http://localhost:8083` (ADR-075). TLS e Tailscale são opcionais.

```powershell
podman compose run --rm prepare                          # baixa e deriva (1×/dia)
podman compose run --rm test b3o health                  # estado do lake e da versão do cálculo
podman compose run --rm test b3o screen --date 2026-11-19 # painel descritivo (sem classe de sinal)
podman compose run --rm test b3o metrics --date 2026-11-19
podman compose run --rm test b3o evaluate --date 2026-11-23       # avalia previsões pendentes do Diário
podman compose run --rm test b3o struct --date 2026-11-19 `
  --underlying PETR4 --leg "option:PETRL44:short:100" --leg "stock:PETR4:long:100" --capital 5000
podman compose up -d app                                 # app + MCP (/mcp) em http://localhost:8083
# prova do MCP/HTTP (container → app); o compose injeta B3_MCP_URL/B3_HTTP_URL
podman compose run --rm test python scripts/mcp_smoke.py
podman compose run --rm test python scripts/structure_smoke.py
podman compose run --rm test python scripts/liquid_smoke.py
podman compose run --rm test python scripts/positions_smoke.py       # schema PostgreSQL descartável
podman compose run --rm test python scripts/journal_smoke.py         # schema PostgreSQL descartável
```

### Acesso local: `http://` e `https://` na MESMA porta (8083)

O `b3o.localserve` (ADR-076) aceita os dois protocolos no mesmo socket: olha o
primeiro byte, termina o TLS quando é handshake e repassa HTTP em claro para o
uvicorn em loopback. As duas URLs são a mesma app:

- `http://localhost:8083` — sem certificado; `localhost` é contexto seguro
  (PWA e service worker funcionam).
- `https://localhost:8083` — TLS com o certificado de `certs/` (local ou tailnet).

```powershell
podman compose up -d app
# PWA/API: http://localhost:8083  e  https://localhost:8083  (MCP em /mcp)
podman compose run --rm test python scripts/mcp_smoke.py   # HTTP via app:8083
```

A **8080 do host é do Funnel de outro projeto** (`realestate`): nunca publique o
b3o nela. Não existe mais a porta 8443.

**Certificado local, sem tailnet** — `scripts/local-cert.ps1` emite uma CA própria
e um certificado com SAN para `localhost`, `127.0.0.1`, `::1`, `app` e
`host.containers.internal`, grava a cadeia em `certs/` e o bundle `ca-bundle.pem`.
A CA **não** é instalada no store por padrão (o Windows exige confirmação visual):

```powershell
pwsh scripts/local-cert.ps1            # emite/renova certs/localhost-local.*
pwsh scripts/local-cert.ps1 -Install   # uma vez, num terminal visível: confia na CA
# .env:
#   B3_TLS=1
#   B3_TLS_CERT=localhost-local
podman compose up -d app
# URL: https://localhost:8083   (sem -Install o navegador avisa da CA própria)
```

Sem instalar a CA, o `https://` abre com o aviso do navegador e o `http://`
continua normal. Clientes Python podem usar `SSL_CERT_FILE=certs/ca-bundle.pem`.

**Tailnet (opcional)** — remova `B3_TLS_CERT` do `.env` para usar o certificado
da tailnet (`scripts/https-cert.ps1`, `certs/<B3_TLS_DOMAIN>.crt|.key`) e aponte
a Serve para o próprio multiplexador (ele fala TLS na 8083):

```dotenv
B3_TLS=1
B3_TLS_DOMAIN=desktop-vlp5tqv.tail5745cb.ts.net
B3_MCP_ALLOWED_HOSTS=desktop-vlp5tqv.tail5745cb.ts.net,desktop-vlp5tqv.tail5745cb.ts.net:*
```

```powershell
pwsh scripts/https-cert.ps1
podman compose up -d app
tailscale serve --bg --https=8443 https+insecure://127.0.0.1:8083
# URL: https://desktop-vlp5tqv.tail5745cb.ts.net:8443
```

O certificado da tailnet vale **90 dias e não se renova sozinho**: agende o script
(1×/dia) para não perder o PWA nem o MCP. Ele só reemite quando faltam menos de 21
dias e reinicia o `app` (o uvicorn lê o arquivo no start):

```powershell
schtasks /Create /TN "b3o-cert" /SC DAILY /ST 09:00 /F `
  /TR "pwsh -NoProfile -File C:\Users\wakim\Projects\b3-opcoes\scripts\https-cert.ps1"
```

**Não use `tailscale funnel` para o b3o:** a leitura não tem autenticação e o Funnel
abriria o painel para a internet. No celular, o acesso exige HTTPS: ligue o
Tailscale e abra a URL da tailnet, ou use o certificado local numa rede de confiança.
No iPhone (Safari), use Compartilhar → “Adicionar à Tela de Início”; no Android
(Chrome), use o menu → “Instalar app”/“Adicionar à tela inicial”. Abra pelo ícone,
confira o carimbo da sessão e repita o teste offline: ative o modo avião, feche e
reabra o app pelo ícone; o shell deve abrir com “sem rede — última sessão …” e o
carimbo `offline`, sem `D-n`.

O header tem o seletor **Expert / Leigo**. O padrão é Expert; a escolha fica salva apenas
naquele navegador (`b3o:language`) e sobrevive a reload, atualização e uso offline. No Leigo,
os termos aparecem por extenso antes da sigla e ganham ajuda curta; a ficha completa continua
no glossário do app.

`b3o struct` (e `POST /api/structure` / tool `structure_eval`) **avalia a estrutura dada** —
payoff, breakevens, prêmio líquido, perda/ganho máximo, capital comprometido, gregas e 45
cenários. É cálculo, não gravação: não vira posição nem journal, e **não sugere, compara ou
ordena** estruturas (ADR-028). `quantity` é em **ações** (1 contrato = 100), não em contratos.

`b3o backtest` continua existindo como **registro histórico do portão** (F1b): o sinal de
reversão do VRP **não passou** (ADR-023) e **não** é exposto no MCP nem usado como insumo de
decisão. A etapa F1c foi cancelada antes da coleta e seu código/CLI foi removido (ADR-068);
o backtest F1b volta a cobrir todo o lago, sem corte de cegueira.

Frontend: **Vite + React + TypeScript + TanStack Router/Query** (SPA pura), em `frontend/`. Build no serviço `web`:

```powershell
# build oficial (no container node:26-slim) — gera frontend/dist, servido pelo FastAPI
podman compose --profile build run --rm web
# lint + checagem de tipos (também no container)
podman compose --profile build run --rm --entrypoint sh web -c "npm run lint && npm run typecheck"
# cobertura campo↔glossário (precisa do app no ar; default http://app:8083)
podman compose --profile build run --rm --entrypoint sh web -c "npm run coverage"
# dev server opcional (não é o caminho oficial de build)
podman compose --profile dev up web-dev
```

A SPA tem seis rotas file-based em `frontend/src/routes/`: Hoje, Carteira, Diário,
Aprender e os drill-downs Ticker/Série. Carteira registra posições; o Diário registra
decisões sem posição, previsões estruturadas e calibração pessoal por métrica/horizonte.
As escritas usam `X-App-Token`; as leituras ficam na tailnet.
A Ticker traz o **builder de estrutura** inline (prêmio, breakevens, perda/ganho máximo, capital,
gregas, payoff e cenários vêm do `POST /api/structure`; nada é calculado em TS) e o app é um
**PWA** (`vite-plugin-pwa`): precache do shell, `NetworkFirst` em `/api`, banner offline com a
última sessão persistida. Hoje tem a busca de papel (`/api/tickers`) no topo e o bloco **Liquidez**:
top de papéis por séries líquidas + séries mais negociadas por volume (`/api/liquid`), sem recomendação.

A aba Aprender já abre a ficha do verbete inline, em **accordion independente**
(vários verbetes podem ficar abertos; ADR-033, relatório em
`docs/relatorios/2026-11-23-f5-pre-b.md`). O `MetricSheet` das telas de métrica é
componente à parte, previsto para F5-B.

Os serviços e as regras do ambiente estão na spec (§4.1) e em [`PLAN.md`](PLAN.md#ambiente).
