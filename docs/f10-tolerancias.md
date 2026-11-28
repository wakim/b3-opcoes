# F10 — tolerâncias de aderência (pré-registro)

**Registrado em 28/11/2026**, a pedido do dono, **antes** de qualquer captura externa da sessão usada para o aceite. Atende o "Contrato de aderência" do `PLAN.md` (tolerância por métrica, fixada antes da comparação) e o critério 1 da Aceitação F10.

## Regra de uso (o que vale para o aceite)

1. **A sessão de 25/11/2026 não conta para o aceite.** Estas tolerâncias foram escritas depois de ver os resultados r2/r3 daquela sessão; aplicá-las ali seria escolher limiar no mesmo dado (P-L). Os números de 25/11 continuam descritivos.
2. **O aceite é julgado numa captura nova**, da primeira sessão capturada depois deste registro, com o mesmo `bench_capture`/`bench_b3lab`/`bench_structures`, o mesmo comparador e o `model_version` vigente. A captura não pode ser repetida para "melhorar" um resultado: se uma fonte falhar, a métrica fica `unavailable` com motivo.
3. **Nenhum limiar abaixo é alterado depois da captura nova.** Se um limiar se mostrar errado, a mudança é um novo pré-registro, julgado numa sessão seguinte.
4. Cada tolerância tem a sua **base**: precisão publicada pela fonte, arredondamento da nossa API, ou medição registrada no `AGENTS.md` **antes** de 25/11. Onde não há construção equivalente, a métrica é **descritiva** (sem gate), com o motivo — conforme o PLAN ("IV rank/percentil, RV e VRP só têm gate numérico quando a construção é equivalente").
5. **Outlier** é toda diferença acima do limiar de alarme da linha; todo outlier precisa de causa classificada (`metodologia`, `liquidez`, `dado_externo`, `bug_interno`). Bug interno só vira correção depois de reprodução independente (ADR-052/053).

## A. Campos diretos (mesma origem B3 — igualdade até a precisão da fonte)

| Métrica | Referência | Gate | Base |
|---|---|---|---|
| Spot / fechamento | OBM OHLC | \|d\| ≤ R$ 0,005 em **100%** dos papéis | fonte e lake em centavos (meio centavo) |
| Strike | OBM cadeia, opcoes.net | chave exata em centavos | casamento por `(ticker, vencimento, strike, lado)` |
| Vencimento | OBM, opcoes.net | igualdade de data em 100% das séries casadas | campo de data |
| `du` | OBM `du` | `du_OBM = du_interno − 1` em 100% dos vencimentos | convenção observada (o OBM não conta o dia do vencimento; nós contamos — expira no fechamento, `AGENTS.md`). **Medido em 25/11:** corrigir a IV do OBM por essa diferença *piora* a aderência (mediana \|d\| de 0,42 para 0,69 p.p. em 15/01), então o `du` exibido não é o que o OBM usa na IV — a linha é só convenção, sem efeito em outra métrica |
| Estilo A/E | opcoes.net `Mod.` | igualdade em 100% das séries casadas com estilo nos dois lados | regra do token (armadilha 6) |
| Prêmio (fechamento) | OBM `premio`, opcoes.net último | \|d\| ≤ R$ 0,005 em 100% das séries casadas **com negócio na sessão** | centavo; série sem negócio no dia (preço de outra data) é `liquidez`, fora do gate |
| Volume, negócios | OBM `volume_financial`/`trades_count` | volume \|d\| ≤ R$ 0,005; negócios exatos | mesmo COTAHIST |
| OI total | OBM `oi` × BDI `Total de posições` | exato **se** a unidade do OBM for confirmada como ações; senão `unit_unknown`, descritivo | o BDI publica em ações do ativo-objeto (`AGENTS.md`, B5) |

## B. Calculadora B3Lab (inputs idênticos — meia unidade da casa exibida)

| Métrica | Gate | Base |
|---|---|---|
| Preço teórico (B3Lab) × preço teórico **interno** recalculado com os mesmos `F, K, T, r, σ` | \|d\| ≤ 0,00005 | B3Lab exibe 4 casas |
| Preço teórico interno × fechamento da série | \|d\| ≤ R$ 0,005 | a IV gravada inverteu o fechamento em centavos; mede a inversão, não a calculadora |
| Δ, Γ (por R$1), ν (por 1 ponto) | \|d\| ≤ 0,00005 | 4 casas |
| Θ | \|d\| ≤ 0,0000725 após converter dia corrido → dia útil (×365/252) | meia casa × 365/252 |
| ρ | descritivo | API não expõe ρ; B3Lab deriva com `q` fixo |

## C. IV e gregas de mercado (OBM, opcoes.net) — construção **não** equivalente

Taxa (ETTJ × DI), prazo e modelo dos sites não são os nossos nem estão publicados. **Sem gate de igualdade** (PLAN). Publica-se `n`, mediana, P90 e máximo por fonte e vencimento, e:

| Métrica | Alarme (outlier a explicar) | Base |
|---|---|---|
| IV por série | \|d\| > 5 pontos de vol | ruído de paridade E/E medido antes de 25/11 com o fechamento: P90 5,14 (19/11) a 6,33 (13/11) pontos (`AGENTS.md`, ADR-018) |
| Δ por série | \|d\| > 0,05 | o alarme de IV (5 pontos) move Δ em ~0,03 numa série de 25Δ com 30 d e σ ≈ 32% (`∂Δ/∂σ = −φ(d1)·d2/σ ≈ 0,67`); 0,05 cobre isso com folga. No ATM o efeito é ~0,004 |
| Γ, Θ, ν dos sites | descritivo | unidade não publicada (`unit_unknown`) |
| `iv_atm_30d` × OBM `iv_atm_30d_ratio` | \|d\| > 2 pontos | o OBM não publica o prazo (30 dias corridos × úteis) nem a regra do ATM. Base: o piso de ruído de **~1 ponto por fechamento** medido na paridade E/E (`AGENTS.md`, ADR-018); o ATM interpolado combina dois vencimentos, então 2 pontos é o dobro do piso |
| Smile / termo (IV ATM por vencimento) | mesmo alarme de IV por série | — |

## D. Recalculados sobre dado externo

| Métrica | Gate | Base |
|---|---|---|
| `rv20`, `rv30`, `rv60` (Yang-Zhang), `rv_shock_day` | \|d\| ≤ 5e-7 (ponto de vol / ponto percentual) quando os dois lados usam o mesmo conjunto de pregões | OHLC idêntico; a API arredonda em 6 casas (meia unidade = 5e-7). Janela com ex-dividendo excluído só de um lado (calendário externo sem o evento) é `metodologia`, fora do gate, com o evento nomeado |
| `vrp` | identidade: \|(d_vrp) − (d_iv_atm_30d − d_rv30)\| ≤ 1e-6 | VRP é derivado; a diferença tem que vir só dos insumos |
| `iv_rank_252`, `iv_pct_252` | descritivo | o externo usa o VI histórico bruto do OBM; o nosso, o `iv_atm_30d` gravado |
| `vrp_z_252` | descritivo | sem histórico externo de IV−RV30 |
| `rr25`, `bfly25`, `ts_slope_30_90` | descritivo; alarme \|d\| > 5 pontos | mesma fórmula sobre smile externo, IV não equivalente (seção C) |
| `forward_30d` | alarme quando o carry implícito `ln(F_int/F_ext)/T` sai da faixa da ADR-020 (> +5% a.a. ou < −25% a.a.) | externo = carry ETTJ + proventos **anunciados**; interno = paridade. A diferença esperada é o dividendo não anunciado |
| `implied_div_yield_30d` | fora do benchmark | o externo é ≈ 0 por construção (`external_announced_dividends_only`): não testa o interno |
| DF / curva | descritivo | API não expõe DF (`df_internal_api_missing`); ETTJ ≠ DI |
| `exp_move_1s_30d` | descritivo; alarme se \|d\|/em > 2 × \|d_iv_atm_30d\|/iv_atm_30d + 0,01 | a referência externa é a IV ATM 30d do OBM levada ao construto (ADR-053); o erro relativo deve acompanhar o da IV ATM |
| `days_to_liquidate` | \|d\| relativo ≤ 1e-6 contra recálculo independente no lake | já declarado e usado na prova §5.3 (27/11) |
| P&L / exposição Δ em R$ | identidade ≤ 1e-9 | aritmética sobre prêmio × quantidade |

## E. Estruturas (montador OBM, 100 ações por perna)

| Métrica | Gate | Base |
|---|---|---|
| Prêmio líquido | \|d\| ≤ R$ 0,50 | meio centavo × 100 ações |
| Breakeven, perda/ganho máximo | \|d\| ≤ 0,25 (R$/ação) no breakeven; máximos comparados na mesma grade | o montador calcula numa grade de 0,50 (ADR-051) |
| Gregas agregadas | descritivo | o montador não as publica |
| Venda coberta, put caixa | fora (`unsupported_external`, `no_public_single_leg_control`) | ADR-051 |

## Implementação pendente no comparador (antes da captura nova)

O `bench_compare.py` atual não aplica todos os gates acima. Falta, sem mudar nenhum limiar: comparar `du` (OBM), estilo A/E (opcoes.net), volume/negócios e OI; calcular o preço teórico **interno** com os inputs do B3Lab (hoje o lado interno é o fechamento); separar prêmio de série sem negócio na sessão; aplicar os gates/alarmes e publicar `pass`/`fail` por linha desta tabela. Mudar o comparador é permitido; mudar limiar não.

## Pré-registro v2 (ADR-058, 28/11/2026) — vale a partir da sessão de 30/11/2026

Escrito **antes** da captura de 30/11, a pedido do dono, para os três erros de registro vistos em 27/11. Substitui só as linhas abaixo; as sessões de 25/11 e 27/11 continuam julgadas pela tabela original (regra de uso 3). `bench_gates.py` aplica a v2 para sessões `≥ 2026-11-30`.

| Linha | Métrica | v1 (até 27/11) | v2 (a partir de 30/11) | Base |
|---|---|---|---|---|
| A3 | `du` | `du_OBM = du_interno − 1` | **gate:** `du_OBM = du_interno − L + X` em 100% dos vencimentos; `L` = sessões B3 em (sessão, data da captura], `X` = dias 24/12 e 31/12 úteis de anos posteriores ao da sessão em (captura, vencimento] | o OBM conta a partir da data da captura (`accessed_at`, BRT) e conta 24/12 e 31/12/2027 como úteis; a B3 não tem pregão neles. Explica 208/208 (25/11) e 210/210 (27/11) |
| A6 | volume do papel | \|d\| ≤ R$ 0,005 | **alarme** \|d\|/volume_OBM > 1%, sem gate | o OBM agrega negócios fora do COTAHIST (`010+020` passa, `021` vazio; +0,015–0,32% em 27/11): `dado_externo` |
| A6b | negócios do papel | exato | **descritivo**, flag `cotahist_trades_truncated` quando o externo passa de 99.999 | o campo do COTAHIST tem 5 dígitos |
| D5 | `vrp` | identidade ≤ 1e-6 | **gate:** identidade ≤ 1,5e-6 (+1e-12 de float) | três insumos arredondados em 6 casas: 3 × 5e-7 |

## O que este registro não faz

- Não marca nenhum item da Aceitação F10.
- Não muda fórmula, `model_version` nem dado.
- Não reavalia 25/11 com estes limiares.
