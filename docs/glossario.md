# Glossário — as métricas do painel

Este arquivo é o **conteúdo** que a aba "Aprender" e as fichas de cada métrica exibem no site. É escrito para quem entende o mercado mas está começando nas métricas de opções.

Cada entrada tem três partes:

- **O que é** — a definição, sem jargão desnecessário.
- **Erro comum** — o que quase todo mundo interpreta errado. É a parte mais importante.
- **No painel** — o número real de um caso, para ancorar a abstração.

## Como usar

As métricas estão em **oito níveis**. Não tente aprender os oito de uma vez: no nível 1 você já consegue ler a tela inteira e decidir se vale olhar. O nível 2 é o que transforma número em contexto. O nível 3 é para quando você já estiver operando e quiser entender por que a estrutura se move. Os níveis 4 e 5 são as fichas técnicas do contexto do papel (F15) e da cobertura, custo, executabilidade e motor (F16); o 6 é a leitura da decisão (F17), o 7 é a probabilidade neutra ao risco (F18.14) e o 8 é o funil, os filtros e o histórico (F19).

No primeiro acesso, o site mostra só o nível 1. Os demais aparecem quando você pedir.

---

# Nível 1 — o essencial

## Preço (spot / fechamento)

**O que é** — o último preço negociado da ação no pregão. No painel é sempre o fechamento de D-1, nunca o preço de agora.

**Erro comum** — tratar o fechamento como "o preço". Em papel ilíquido, o fechamento pode ser de um negócio isolado de horas antes; o preço "justo" está entre bid e ask. E, como todo o cálculo é EOD, o número envelhece: na abertura do dia seguinte ele já está errado.

**No painel** — `PETR4 41,18 · −1,04%` é o fechamento de 19/11. A tela diz `sessão 19/11 · D-1` justamente para você não confundir com hoje.

O gráfico "Fechamento do papel" mostra esse número pregão a pregão. Desdobramento e grupamento são ajustados para trás (senão a SBSP3 pareceria cair 80% em 29/04/2026); provento **não** é descontado — a data ex aparece como marca, e o degrau no preço é real.

## Prêmio, bid e ask

**O que é** — o prêmio é quanto custa a opção. `bid` é o que o mercado paga por ela; `ask` é o que o mercado pede. O **mid** é a média dos dois.

**Erro comum** — comparar o prêmio de duas opções sem olhar o vencimento. Uma put de 40 para daqui a um mês e outra para daqui a seis meses têm o mesmo strike e preços completamente diferentes — o que muda é o tempo.

**No painel** — `PETRZ400 mid 1,42 · bid 1,40 · ask 1,44`.

**No MCP (F3)** — `bid_brl`/`ask_brl` saem `null` quando o lake grava `0` (sem oferta) — `0,00` não é preço. O `mid_brl` que a API devolve é o **preço usado na IV**, que por ADR-017 é o fechamento dividido pelo fator de cotação (`metrics_series.mid`), não o mid do book; `close_brl` repete o mesmo número. O mid do book, quando existe, é `(bid + ask) / 2` calculado pelo consumidor.

## Spread

**O que é** — a distância entre bid e ask. É o custo implícito de entrar e sair: você compra pelo ask e vende pelo bid.

**Erro comum** — olhar só a porcentagem. Em prêmio de R$ 0,13, um spread de 15% é R$ 0,02 — e isso é irrelevante. Em prêmio de R$ 3,00, 15% é R$ 0,45, que come metade de um movimento. **O % esconde; o R$ mostra.** Por isso o painel exibe os dois.

**No painel** — `PETRZ400 spread R$ 0,04 · 3,1%` é bom. `PETRM48 R$ 0,04 · 31%` é péssimo, apesar de o valor absoluto ser o mesmo.

## Strike e vencimento

**O que é** — strike é o preço pelo qual você pode comprar (call) ou vender (put) a ação. Vencimento é o último dia do contrato.

**Erro comum** — achar que o strike é fixo para sempre. Na B3, o strike é **ajustado quando a empresa paga provento**, e o mesmo código de negociação passa a ter outro strike no meio da vida. Em 2026 isso aconteceu em 23,5% dos tickers de opção.

**No painel** — `PETRZ400` tinha strike 40,04 em 13/11 e 40,00 em 14/11: R$ 0,04 de dividendo. É a mesma série, mas nenhuma métrica atravessa essa data. O strike também muda em desdobramento e grupamento — aí a mudança é proporcional (metade, o dobro) e não é provento.

## Volatilidade implícita (IV)

**O que é** — a volatilidade que o preço da opção está "pedindo". É a resposta à pergunta: *com que volatilidade o mercado estaria precificando esta opção, se usássemos um modelo padrão?* É expressa ao ano, em %.

**Erro comum** — achar que IV alta significa "vai subir". Não significa direção nenhuma: significa que o mercado espera **movimento**, para qualquer lado. IV alta = opção cara, e o contrário de "a ação está cara".

**No painel** — `IV 28,4` quer dizer que o mercado precifica ~28,4% de oscilação anualizada. Compare com a realizada (22,1) antes de concluir qualquer coisa.

## Expected move

**O que é** — quanto o mercado espera que a ação ande até o vencimento, em %. Sai direto do preço do straddle ATM (call + put no mesmo strike), sem modelo.

**Erro comum** — ler como previsão. É uma **estimativa de dispersão**, não de direção, e o mercado erra com frequência — inclusive porque o número embute prêmio de risco.

**No painel** — `±7,0% até 18/dez` com spot 41,18 significa que o mercado precifica a ação entre ~38,3 e ~44,1 no vencimento, com ~68% de confiança (1 desvio).

**Expected move 30d do papel** — `exp_move_1s_30d` é o movimento de 1 desvio em **30 dias úteis**, não até o primeiro vencimento: o `1,25 × straddle/spot` de cada vencimento é elevado ao quadrado (variância total), interpolado em `t` entre os dois vencimentos em volta de 30 du e tirada a raiz. Sem vencimento dos dois lados é `null` + `no_30d_bracket` (ADR-053). O número por vencimento continua na estrutura a termo, com a **mesma regra de straddle**: call + put no strike mais perto do forward (spot se não houver forward), só strikes com as duas pernas negociadas, desempate pelo menor strike; vencimento do próprio dia não tem expected move (ADR-054).

## Delta

**O que é** — quanto o prêmio muda para cada R$ 1 de variação na ação. Também é a exposição equivalente: uma put com Δ −0,41 se move como 41% de uma ação vendida.

**Erro comum** — usar delta como probabilidade de exercício. **Delta não é probabilidade.** Numa put OTM, a probabilidade real de virar dinheiro é menor que o |delta|, e a diferença cresce quando o skew está carregado. Delta também não serve como substituto de probabilidade — o painel não exibe probabilidade de exercício na v1.

**No painel** — `Δ −0,41`: se a ação cair R$ 1,00, o prêmio sobe ~R$ 0,41 (na primeira ordem).

**Convenção** — o delta do painel é a sensibilidade ao **preço do papel**: `N(d1)` na call e `−N(−d1)` na put, com `d1` calculado sobre o forward da paridade (que já embute o provento esperado). Até o modelo 7 o painel mostrava o delta em relação ao forward, `DF·N(d1)`, ~1% menor em 20 pregões e ~10% menor em um ano (ADR-070). Veja **Convenções e comparação com outros sites**.

## Prêmio líquido de uma estrutura

**O que é** — a soma do que você paga (pernas compradas) e recebe (pernas vendidas) para montar a estrutura, **por ação × quantidade**. Positivo = **débito** (você pagou); negativo = **crédito** (você recebeu).

**Erro comum** — esquecer que a perna de ação também é caixa. Numa coberta, o "prêmio" da estrutura é o que você gastou comprando as 100 ações **menos** o que recebeu vendendo a call; ignorar a compra da ação faz o breakeven sair R$ 42,67 acima do real. Outro erro é tratar quantidade como contrato: a conta é em **ações** (1 contrato = 100 ações), e o preço é por ação.

**Na estrutura (F4)** — `net_premium_brl` soma as pernas com o sinal do lado; é o fluxo de caixa de entrada. Na coberta de PETR4 em 19/11: `100 × 42,67 − 100 × 1,58 = R$ 4.109,00` de débito.

## Payoff no vencimento

**O que é** — o resultado da estrutura se o papel fechar em cada preço possível no vencimento: valor terminal de cada perna (ação = `S`; call = `max(S−K,0)`; put = `max(K−S,0)`) menos o prêmio líquido.

**Erro comum** — ler payoff como previsão. É uma **função determinística do preço no vencimento**, não uma expectativa. E ele ignora o caminho: dois cenários com o mesmo `S` final podem ter P&L bem diferente antes do vencimento (é para isso que existem os cenários com tempo).

**Na estrutura (F4)** — `payoff` traz pontos `spot_brl × pnl_brl`; `pnl_brl` é o P&L da estrutura naquele preço. A curva é desenhada com 41 pontos base entre `0,6·S` e `1,4·S`, mais os strikes e os breakevens.

## Breakeven

**O que é** — o(s) preço(s) do papel no vencimento em que a estrutura empata (`P&L = 0`). Pode haver dois (straddle), um (coberta, travas) ou nenhum.

**Erro comum** — achar que breakeven é "o alvo". Ele é o ponto de indiferença; a estrutura pode empatar e continuar perdendo por custo de saída (spread). Estrutura com perda ilimitada **também tem breakeven** — o que não tem limite é a perda, não a raiz.

**Na estrutura (F4)** — `breakeven_brl` lista as raízes em ordem crescente. Straddle de PETR4 em 19/11 (K 43,16, prêmio 3,15): `40,01` e `46,31`.

---

# Nível 2 — o que dá contexto

## IV ATM 30d

**O que é** — a volatilidade implícita (IV) da opção no dinheiro, padronizada para **30 pregões** (≈ 6 semanas, ~42 dias corridos), **não** 30 dias corridos. É o "termômetro" do papel, comparável entre semanas e entre papéis diferentes.

**Erro comum** — comparar IV de vencimentos diferentes. A IV do vencimento mais próximo sobe e desce com o calendário, criando serra dente de serra. Por isso o painel **interpola** para 30 dias em vez de pegar o vencimento mais próximo.

**Convenção** — sites como o OBM publicam a IV no dinheiro a **30 dias corridos**. Com a estrutura a termo inclinada, o prazo mais longo do painel (~42 corridos) dá tipicamente ~1 ponto de diferença: não é erro de nenhum dos lados. Para ver o número no prazo dos sites, veja **IV ATM 30 dias corridos (comparação)** e **Convenções e comparação com outros sites**.

**No painel** — `IV ATM 30d 28,4` é comparável com a de ontem, com a de outro papel e com a sua própria média de 12 meses.

**Na estrutura a termo (F3)** — cada vencimento mostra o `iv_atm` calculado pela mesma regra desta IV (variância total interpolada em ln(K/F) até o dinheiro, `derive/atm.py`; ADR-114), não a IV de uma série escolhida por `|Δ|`. A IV ATM 30d é essa curva levada a 30/252 entre os dois vencimentos em volta e mora em `metrics_underlying`. Veja **Estrutura a termo**.

## IV ATM 30 dias corridos (comparação)

**O que é** — a IV no dinheiro levada a **30 dias corridos**, o prazo que o OBM usa ("VI no dinheiro, 30 dias"). É uma **referência de comparação**: a IV do painel segue sendo a **IV ATM 30d** (30 pregões, ~42 corridos); este número nunca é gravado nem entra em rank, VRP ou estrutura.

**Como é calculada** — na leitura, a partir da IV ATM por vencimento de `derive/atm.py` (os mesmos pontos da tabela do termo). Tempo em dias corridos ÷ 365: `τ = (vencimento − sessão)/365`. A variância total `IV²·τ` é interpolada em linha reta em `τ` entre o último vencimento com 30 corridos ou menos e o primeiro além deles; a IV é `√(variância / (30/365))`. O vencimento do próprio dia e os sem IV ficam de fora.

**Por que difere da 30d do painel** — a diferença para a 30d do painel é só o prazo (30 corridos × 30 pregões): como as duas leem a **mesma** ATM por vencimento, com a curva plana os dois números coincidem. Antes de 04/12/2026 o termo publicava a IV da série de |Δ|≈0,5 e a diferença podia chegar a 15 pontos (GGBR4 03/12/2026: 51,56 contra 36,72 agora); a explicação "~1 ponto de prazo" valia só para a mediana. Medido em 27/11/2026 contra o OBM (modelo 7), diferença da 30d do painel → da 30 corridos: PETR4 −1,46 → −0,24 ponto, VALE3 −1,31 → −0,40, ITUB4 −0,85 → −0,43, BOVA11 −0,77 → +0,20.

**Erro comum** — achar que as duas IV competem. Uma é a do painel (comparável com a própria história e com a RV, que também é em pregões); a outra só traduz o prazo para comparar com sites.

**Quando fica vazia** — `no_30cd_bracket`: não há vencimento com IV dos dois lados de 30 dias corridos. Nunca zero.

## IV rank e percentil

**O que é** — duas leituras diferentes de "onde a volatilidade implícita (IV) de hoje está" nos últimos 252 pregões. **IV rank** usa os extremos (mínimo e máximo do período): `(IV − mínimo) / (máximo − mínimo)`. **Percentil** conta os dias: "a IV de hoje é maior que X% dos dias". Podem divergir bastante quando há um pico isolado no período — o pico puxa o máximo e derruba o rank, mas mexe pouco no percentil.

**Erro comum** — tratar como sinal. **IV rank é contexto, não gatilho.** Se o papel mudou de regime (entrou num ciclo de resultados piores, mudou de controlador), o "p85" pode ser o novo normal. Por isso o gatilho do funil é o z-score do VRP, e o rank fica só como leitura. O outro erro é trocar as duas: rank não é percentil.

**No painel** — `28,4 · p82 · 12m`: prêmio historicamente caro para este papel. Não diz se vai continuar caro.

## Volatilidade realizada (RV)

**O que é** — quanto a ação **de fato** oscilou, anualizada. É o passado medido, em contraste com a IV, que é expectativa.

**Erro comum** — calcular de fechamento a fechamento ignorando o gap de abertura. No Brasil o gap noturno é grande, e ele carrega a maior parte da informação. O painel usa Yang-Zhang, que separa overnight de intraday.

**No painel** — `RV20 22,1 · RV60 24,7`: o papel está mais calmo nas últimas 4 semanas do que nos últimos 3 meses.

**Convenção** — o painel **exclui da RV os pregões de data ex de provento** (calendário do B2, por evento). Só bate com outro site se as datas ex excluídas forem as mesmas: o OBM publica só o provento **mais recente**. ITUB4 paga provento mensal: a RV60 de 27/11/2026 é **47,81** com as datas do B2 e **47,97** com a do OBM (0,16 ponto de diferença, só por isso). Veja **Convenções e comparação com outros sites**.

## Pregão dominante na RV

**O que é** — o pregão que mais pesa na oscilação dos últimos 30 pregões, e quanto da variância (de fechamento a fechamento) ele explica sozinho. Com 30 pregões "normais", o maior dia responde por uns 20%. A partir de metade, o painel avisa: a RV, o VRP e o z-score daquele papel estão contando a história de um dia.

**Erro comum** — achar que o aviso quer dizer que o número está errado. Não está: o dia aconteceu (em 26/10/2026 o Ibovespa caiu 14%). O que muda é a leitura: uma RV de 200% puxada por um único choque não descreve o regime do papel, e um VRP muito negativo nessa situação não diz que a opção está "barata". O aviso some sozinho quando o dia sai da janela de 30 pregões.

**No painel** — `26/10/2026 · 91% da variância`: nove décimos de tudo o que B3SA3 oscilou em 30 pregões vieram de um só pregão.

## VRP

**O que é** — o prêmio de risco de volatilidade: `IV − RV`. Quanto o mercado cobra acima do que o papel costuma entregar.

**Erro comum** — comparar IV de 30 dias com RV de 20 ou de 5 **e chamar o resultado de VRP**. Tenores diferentes produzem VRP fabricado. O `vrp` gravado é `iv_atm_30d − rv30` (30 pregões, tenor casado). A conta `iv_atm_30d − rv20` existe no produto, mas com **outro nome**: `vrp_rv20_pts` (verbete próprio), publicada como leitura descritiva da janela mais curta e como chave de ordenação do `screen` (ADR-098) — não é VRP, não substitui o `vrp` e não é sinal. Nenhuma das duas contas é sinal (ADR-023).

**No painel** — `VRP +6,3`: o mercado cobra 6,3 pontos de vol acima do realizado. Historicamente, prêmio positivo persistente é a norma — vender vol "funciona" na média e quebra nas caudas.

## z-score do VRP

**O que é** — quantos desvios-padrão o VRP de hoje está da sua própria média de 252 sessões. Normaliza por regime: +1,9 significa "caro **para este papel**, no seu próprio histórico".

**Erro comum** — usar valor absoluto de VRP como comparação entre papéis. Um papel estruturalmente mais volátil tem VRP maior sempre. O z-score resolve isso.

**No painel** — `z +1,9` é o que coloca a PETR4 no topo do funil hoje.

## Skew e risk reversal

**O que é** — o smile não é simétrico: puts OTM costumam ser mais caras que calls OTM. O **risk reversal** mede isso: `IV(call 25Δ) − IV(put 25Δ)`.

**Erro comum** — chamar de "skew" o nível de IV. Skew é **inclinação**. RR negativo = puts mais caras (proteção demandada); RR positivo = calls mais caras (corrida por upside).

**No painel** — `RR 25Δ −4,2`: puts 4,2 pontos de vol mais caras que calls. RR negativo é o normal em ação brasileira.

**Convenção** — o `rr25` do painel é `IV(call 25Δ) − IV(put 25Δ)`. O "skew 25Δ" do OBM é outra conta: `IV(put 25Δ) − IV(put 50Δ)` (inclinação só do lado das puts, em ~30 dias corridos) e **não** é o RR25; não compare os dois números. Veja **Convenções e comparação com outros sites**.

## Butterfly

**O que é** — a **curvatura** do smile: `½·(IV25c + IV25p) − IV ATM`. Mede o quanto as asas estão levantadas em relação ao centro.

**Erro comum** — confundir com skew. RR e butterfly são ortogonais: um mede inclinação, o outro convexidade. Smile pode estar muito inclinado e pouco curvo, ou o contrário.

**No painel** — `BFLY +2,1`: as asas estão 2,1 pontos acima do centro — formato normal. Butterfly negativo costuma ser cotação inconsistente, não oportunidade.

## Estrutura a termo

**O que é** — a IV por vencimento. Normalmente sobe com o prazo (contango). Quando o curto prazo fica mais caro que o longo, o mercado está com medo de algo próximo. A IV de cada vencimento é a **IV ATM por vencimento** (variância linear em ln(K/F)), a mesma que gera a IV ATM 30d; vencimentos de grade rala aparecem sem número e com a flag de causa.

**Erro comum** — olhar um vencimento só. Um evento (resultado, decisão de dividendos) aparece como "degrau" na estrutura a termo e desaparece depois.

**No painel** — `28,4 (nov) / 30,1 (dez) / 31,8 (jan)`: contango normal, sem evento concentrado no curto prazo.

**IV ATM por vencimento (`iv_atm` do termo)** — a IV no dinheiro de **um vencimento**: a mesma regra que gera a IV ATM 30d do papel. A variância total `w = (σ/100)²·t` de cada strike (média das IVs da call e da put do strike) é interpolada em linha reta em `x = ln(K/F)` até `x = 0`, com o forward gravado do vencimento; a IV é `100·√(w₀/t)`. Exige pelo menos 3 strikes com IV e `F` dentro da faixa de strikes (nunca extrapola). A IV ATM 30d é essa mesma curva levada a 30/252 entre os dois vencimentos em volta (diferença 0 nas sessões 02 e 03/12/2026, para todos os papéis com IV ATM 30d). `atm_ticker`/`atm_side` do termo só **identificam** a série de referência (a de |Δ| mais próximo de 0,5); o número da coluna não sai dela. Também é erro ler o `exp_move_1s` da mesma linha como "o straddle da IV ATM": ele vem de `metrics_term`, do strike do straddle mais perto do forward — outra regra de strike. PETR4, 03/12/2026: 18/12 **32,8518** (a série de referência dava 32,7740); 19/03/2027 **30,0907** (referência 33,0016). CSAN3 19/03/2027: **27,7496** (referência 54,8752).

**Flags da ATM por vencimento** — motivos de a IV ATM de um vencimento ser `null` no termo, as mesmas de `derive/atm.py`: `sparse_chain` (menos de 3 strikes com IV), `no_forward` (sem forward gravado), `smile_outside_range` (o forward cai fora da faixa de strikes), `invalid_tenor` (`t` ≤ 0, vencimento do próprio dia com grade) e `invalid_variance`. `null` não é zero nem "sem opção negociada": o vencimento pode ter muitas séries e ainda assim não ter ATM honesta (grade rala, sem forward); em PETR4 03/12/2026, 30/12 tem série com IV e sai `sparse_chain`. Vencimento sem valor nunca cai na série de |Δ| ≈ 0,5. A flag aparece junto das do `metrics_term` em `flags` do vencimento; em `fronts`, o primeiro vencimento sem IV entra em `skipped` com a primeira flag.

**No MCP (F3)** — cada vencimento traz `iv_atm` (a ATM de `derive/atm.py`), `atm_ticker`/`atm_side` (código e lado da série de referência de |Δ| ≈ 0,5, só identificação: a IV não sai dela), `forward_brl`/`forward_method`, `exp_move_1s` e as contagens `n_strikes` (strikes distintos com série no dia) e `n_liquid_strikes` (quantos têm ao menos uma série na regra §6.9). A contagem é do dia, não do histórico.

## Perda máxima, ganho máximo e capital comprometido

**O que é** — o pior e o melhor P&L possíveis no vencimento, e quanto de dinheiro a estrutura exige para existir. Perda/ganho máximo aparecem como **magnitude** (quanto se perde/ganha); `null` só quando o lado é **ilimitado** (call vendida nua perde sem limite; call comprada ganha sem limite). **Capital comprometido** é o débito pago numa estrutura de débito e a perda máxima numa de crédito.

**Erro comum** — chamar capital comprometido de "margem". Não é: margem é exigência de corretora, depende de conta e de regra de bolsa, e **não está no dado**. O número aqui é só o caixa em risco na estrutura, sem alavancagem. Também é erro achar que short put é risco ilimitado: a ação não vai abaixo de zero, então a perda é finita.

**Na estrutura (F4)** — coberta em PETR4: perda máxima `R$ 4.109,00`, ganho máximo `R$ 207,00`, capital `R$ 4.109,00`. Call vendida nua: `max_loss_brl: null` + `unbounded_loss`. Com `capital` abaixo do comprometido, a resposta diz `capital_over: true` (não é erro).

## Cenário (spot × IV × dias)

**O que é** — o P&L da estrutura sob uma grade fixa: 5 preços do papel (`0,8–1,2 × S`), 3 choques de IV (`−5/0/+5` pontos) e 3 horizontes (`0/7/15` dias úteis) = **45 pontos**. As opções são reaprecificadas com Black-76 e o forward acompanha o spot **e o tempo** (ADR-115): `F' = s'·e^{c·T'}`, com `c = ln(F/S)/T` o carregamento do próprio vencimento e `T'` o prazo que resta. Com o spot parado, o tempo só tira o decaimento do prêmio; o forward do prazo inteiro não é aplicado a um prazo menor (até 04/12/2026 era, e a coberta PETR4 de 19/11 a 15 dias saía R$ 78,14 em vez de R$ 95,85). Em 0 dia o forward é `F·s'/S`, como sempre; em `T' = 0` vale o intrínseco.

**Erro comum** — ler cenário como probabilidade. Não há peso, não há densidade neutra ao risco, não há "probabilidade de lucro" na v1 — a grade é **descritiva**. Outro erro é supor que o cenário de 0 dias com o spot de hoje tem P&L zero por construção: ele reproduz o preço da sessão (a IV gravada é a que inverteu aquele preço), então fica a centavos de zero — a diferença é o ruído de tick.

**Na estrutura (F4)** — `scenarios` traz `spot_brl`, `iv_shift_pts`, `days_forward` e `pnl_brl`. Sem forward, sem curva ou com perna sem IV, a lista sai `null` + `scenarios_unavailable`; o payoff no vencimento **continua**.

## Gregas agregadas da estrutura

**O que é** — a soma das gregas de cada perna com o sinal do lado e a quantidade (ação: Δ = 1, Γ = Θ = ν = 0). Delta agregado é a exposição equivalente em ações; theta agregado é o que a estrutura ganha/perde por dia útil; vega, por ponto de vol.

**Erro comum** — somar prêmios como se fossem gregas, ou esquecer o sinal da perna vendida. Numa coberta, o delta agregado é ~49 ações (100 da ação − 51 da call), não 100.

**Na estrutura (F4)** — `delta`, `gamma`, `theta_brl` e `vega_brl` agregados. Perna de opção sem alguma grega gravada (por exemplo, série sem IV) contribui 0 naquela grega e a estrutura sai com a flag **`gregas_parciais`** — inclusive com `scenarios=false` —, a mesma convenção da posição da carteira: o total subestima a exposição e não deve ser lido como completo. Sem a flag, todas as pernas têm grega.

## Volume e open interest

**O que é** — volume é o que foi negociado no dia; open interest (OI) é quantos contratos estão abertos. Volume mostra atividade, OI mostra posição acumulada.

**Erro comum** — concluir liquidez a partir de volume de um dia. Um dia de volume alto pode ser um único negócio grande num book vazio. O que importa é a combinação: negócios recorrentes + spread estreito + OI.

**No painel** — `OI 12.400 · vol 830`: série com posição acumulada relevante e giro diário saudável.

## Negócio suficiente (série líquida)

**O que é** — a classificação `is_liquid` de uma opção: ela teve atividade recorrente e um book dos dois lados suficientemente estreito para ser observada. A regra é fixa: **pelo menos 5 negócios somados nas últimas 5 sessões**, `bid > 0` e `ask > 0`, spread até **10%** do meio do book, pelo menos **1 negócio hoje** e strike maior que zero.

**Erro comum** — achar que volume alto basta. Um negócio grande pode movimentar muito dinheiro num book de um lado só ou com spread largo; por isso volume e `is_liquid` não são a mesma coisa.

**No painel** — a cadeia marca **put e call separadamente** com `● negócio suficiente` ou `○` e o motivo principal (`poucos negócios`, `oferta de um lado`, `spread largo`). Os strikes com mais pernas classificadas aparecem primeiro; dentro do grupo, a ordem é de strike. Isso é organização descritiva, não recomendação.

## Dias para liquidar

**O que é** — `OI / quantidade média negociada (ações) em 20 dias`. Quantos pregões seriam necessários para desmontar a posição média ao ritmo atual. O OI da B3 vem em ações do ativo-objeto (`Total de posições`), então o denominador tem que ser a mesma unidade — usar volume financeiro daria um número sem sentido (ADR-020).

**Erro comum** — achar que OI alto significa liquidez. Papel com OI enorme e volume quase zero demora semanas para sair — e você sai pelo preço que o mercado quiser.

**No painel** — `2,4` é confortável. Acima de ~10, a estrutura deixa de ser desmontável no prazo do vencimento.

## Perna de uma posição

**O que é** — cada operação individual que compõe a posição: uma ação ou uma opção, com ticker, lado (comprada/vendida) e quantidade em ações. Uma coberta tem duas pernas — a ação comprada e a call vendida —, mas uma posição pode ter mais.

**Erro comum** — achar que “perna” é um contrato de 100 ações. O registro usa quantidade em ações; 100 ações = 1 contrato padrão apenas como equivalência de rótulo, nunca como multiplicação escondida.

**Na carteira (F6)** — cada perna tem `id` próprio; marcações e snapshots de fechamento usam esse `leg_id`, não apenas o ticker.

## P&L da posição

**O que é** — o resultado financeiro das pernas registradas: `Σ sinal × quantidade × (marca − entrada)`. `pnl_brl` está em reais; `pnl_pct` divide esse resultado pelo capital comprometido e vem **em %** (5,0 = 5%); a mesma razão como fração (0,05) está em `pnl_frac` (ADR-116). Posição fechada usa a marcação gravada no evento de fechamento.

**Erro comum** — tratar P&L como realizado enquanto a posição está aberta. Na Carteira, posição aberta é marcação EOD; só o evento `close` fixa o resultado realizado. Sem capital comprometido, o percentual é `null`, nunca zero.

**Na carteira (F6)** — marca ausente, zero ou não finita vira `null` + `mark_missing`; o fechamento é bloqueado até todas as pernas terem marca positiva.

## P&L como fração (`pnl_frac`)

**O que é** — o mesmo `pnl_brl ÷ capital comprometido` do P&L da posição, **como fração**: 0,05 = 5%. É o valor que o campo `pnl_pct` tinha antes da ADR-116; o `pnl_pct` agora é `100 × pnl_frac`, em %.

**Erro comum** — somar ou comparar `pnl_frac` com um campo `_pct`: unidades diferentes (fração × %). Sem capital comprometido, os dois são `null`, nunca zero.

## Exposição delta em reais

**O que é** — `delta × quantidade × spot`: quanto o P&L da posição tende a variar, em reais, para uma variação de R$ 1,00 no ativo-objeto, mantendo o resto constante. É a tradução monetária do delta líquido.

**Erro comum** — comparar o delta em reais entre papéis com preços muito diferentes sem olhar também o delta em ações. Os dois campos descrevem a mesma exposição em unidades diferentes.

**Na carteira (F6)** — `delta_exposure_brl` é `null` quando alguma grega necessária está ausente; a flag `gregas_parciais` explica a falta.

## Sessões até o vencimento

**O que é** — quantidade de pregões entre a sessão de referência e o vencimento mais próximo das pernas. O vencimento expira no fechamento; na própria sessão do vencimento o valor é zero.

**Erro comum** — usar dias corridos ou relógio de parede. A contagem segue o calendário B3, com feriados e dias sem negócio; posição vencida não fica com número negativo.

**Na carteira (F6)** — `days_to_expiry` alimenta o alerta `near_expiry` quando há até 5 sessões.

## Limite de capital

**O que é** — teto opcional definido pelo dono para comparar com o capital comprometido calculado pelo backend. Não é margem da corretora e não altera o cálculo do P&L.

**Erro comum** — digitar um limite e supor que o sistema impediu a operação. O limite é um alerta: `capital_over` aparece quando o comprometido supera o teto. Risco ilimitado pode ter capital `null` e flag `unbounded_loss`.

**Na carteira (F6)** — `capital_limit_brl` é `null` quando não foi informado; nenhum percentual de perda é fabricado sem base de capital.

---

## Decisão registrada

**O que é** — um evento append-only que registra uma escolha do dono, inclusive uma escolha de não abrir posição. Ele guarda sessão, ativo-objeto, tipo, contexto e notas.

**Erro comum** — achar que toda decisão precisa virar uma posição. “Não entrei” é uma decisão válida e deve ficar no diário para que a decisão posterior possa ser comparada com o que você sabia na hora.

**No diário (F7)** — o tipo `no_entry` aparece como “Não entrei”; uma abertura de posição pela Carteira também espelha um evento de decisão vinculado.

## Previsão estruturada

**O que é** — uma afirmação avaliável com métrica, operador, valor, horizonte em sessões e data de avaliação. Texto livre nunca é convertido em previsão.

**Erro comum** — escrever “acho que vai subir” nas notas e tratar isso como previsão. Sem métrica e operador não existe desfecho determinístico; a nota continua contexto, não dado de calibração.

**No diário (F7)** — `spot >= 41,30 por 1 sessão` é avaliável; “espero alta” não é.

## Horizonte em sessões

**O que é** — quantidade de pregões entre a sessão da decisão e `evaluate_on`, usando o calendário B3, não dias corridos.

**Erro comum** — contar sábado, domingo ou feriado como sessão. O backend valida se a data informada corresponde exatamente ao horizonte antes de gravar.

**No diário (F7)** — horizonte `1` criado em 18/11/2026 tem `evaluate_on` em 19/11/2026.

## Observado

**O que é** — o valor da métrica no primeiro pregão posterior a `evaluate_on`, lido somente do dado EOD dessa sessão.

**Erro comum** — usar o preço de agora ou uma sessão posterior mais conveniente. O lote usa o primeiro pregão seguinte mesmo que rode vários dias depois.

**No diário (F7)** — `spot` vem do fechamento do ativo-objeto; IV/VRP/RR25 vêm de `metrics_underlying`.

## Desfecho da previsão

**O que é** — `pending`, `hit`, `miss` ou `void`, derivado do evento de avaliação mais recente. `hit`/`miss` comparam o observado com o limite usando `<`, `<=`, `>` ou `>=`.

**Erro comum** — editar a previsão para marcar o resultado. A avaliação é outro evento append-only; a linha original continua imutável.

**No diário (F7)** — fechar a posição não cancela a previsão; ela continua avaliável.

## Sem dados (void)

**O que é** — desfecho usado quando a métrica não existe ou está indisponível na sessão de avaliação. Fica separado de acerto e erro, sempre com motivo.

**Erro comum** — transformar ausência em zero ou em erro. Isso fabricaria calibração: o mercado simplesmente não entregou aquele número.

**No diário (F7)** — `metric_unavailable` indica métrica ausente; `observed` fica `null`.

## Amostra (n)

**O que é** — quantidade de previsões avaliadas no grupo, incluindo as que ficaram `void`.

**Erro comum** — ler uma taxa sem o `n`. Uma taxa de 100% com uma única previsão não descreve um histórico.

**No diário (F7)** — o relatório mostra `n` ao lado da taxa e separa `hit`, `miss` e `void`.

## Calibração pessoal

**O que é** — resumo das previsões estruturadas do dono por métrica e horizonte, com `n`, acertos, erros, `void` e taxa sobre `hit + miss`.

**Erro comum** — comparar esse resultado com a taxa do backtest de classes de sinal. O portão F1b não passou (ADR-023/024); a calibração pessoal é uma medida diferente e não é base preditiva.

**No diário (F7)** — nenhuma decisão é ranqueada e nenhuma entrada ou saída é recomendada.

## Taxa de acerto pessoal

**O que é** — `hit / (hit + miss) × 100` em um grupo de métrica + horizonte. Previsões `void` não entram no denominador.

**Erro comum** — chamar a taxa de “lucratividade” ou usá-la como sinal. Ela mede apenas se a afirmação estruturada se confirmou, não o retorno financeiro da operação.

**No diário (F7)** — sem `hit` e sem `miss`, a taxa é `null`; o painel mostra `—`, nunca 0%.

---

## Taxa histórica do sinal

> **Fora do produto (ADR-023/024).** O backtest das classes de sinal está registrado como **histórico do portão** (`docs/relatorios/2026-11-23-validacao-f1b.md`, `data/out/backtest.md`) e **não** é exposto no painel nem no MCP (`signal_backtest` fora do F3, ADR-027). O sinal de reversão do VRP **não passou** — as classes ficaram abaixo da base `none`; o texto abaixo é registro do que foi testado.

**O que é** — quantas vezes, nos últimos anos, a mesma classe de sinal (ex.: `premium_rich`) foi seguida de volatilidade realizada abaixo da implícita nas 20 sessões seguintes. É o backtest do próprio funil.

**Erro comum** — ler 70% de acerto como "70% de lucro". A taxa diz se a vol entregue confirmou o preço, não quanto a estrutura teria ganho — e a perda dos 30% restantes pode ser bem maior que o ganho médio dos 70%. Olhe o pior caso (P10) junto.

**No painel** — `premium_rich · 68% · n 41 · P10 −5,2`: em 41 ocorrências, 68% entregaram vol abaixo da IV; nos piores 10%, a vol veio 5,2 pontos acima.

---

# Nível 3 — para quem já opera

## Theta

**O que é** — quanto o prêmio perde por dia só pela passagem do tempo, mantendo o resto constante.

**Erro comum** — olhar theta em R$ sem escala. R$ 0,008/dia é muito para uma opção de R$ 0,10 e pouco para uma de R$ 3,00. O painel mostra **em % do prêmio**.

**No painel** — `Θ R$ 0,008 · −0,56%/dia`: em 10 dias úteis, ~5,5% do prêmio evapora se nada mais mudar. E o decaimento **acelera** na última semana.

**Convenção** — o theta do painel é **por dia útil** (Θ anual ÷ 252), com o **preço do papel parado** (inclui o custo de carregar a posição até o vencimento: `Θ = −DF·F·φ(d1)·σ/(2√T) − r·K·DF·N(d2)` na call). Até o modelo 7 o forward ficava parado, e o theta de call saía 20–70% menor que o de mercado (ADR-070). Calculadoras que usam **dia corrido** (a B3Lab divide por 365) mostram um número menor para a mesma opção: para comparar, multiplique o nosso por 252/365 (≈ 0,69). Veja **Convenções e comparação com outros sites**.

## Vega

**O que é** — quanto o prêmio muda para cada 1 ponto de volatilidade implícita.

**Erro comum** — achar que vega alto é bom. Vega é exposição: positivo se você comprou prêmio, negativo se vendeu. Quem vende coberta está vendendo vega, e sofre quando a IV sobe depois de entrar.

**No painel** — `ν R$ 0,05 por vol pt`: um ponto de IV move o prêmio em R$ 0,05. Na trava 40/38 o vega líquido é **negativo** (~−R$ 0,02), porque a ponta vendida fica mais perto do dinheiro.

## Gamma

**O que é** — a taxa de variação do delta para cada **R$1 de variação do papel**, por ação (`φ(d1)/(DF·F·σ√T)`, ADR-070; até o modelo 7 era por R$1 de forward). É o que faz a posição "acelerar" quando o papel se aproxima do strike.

**Erro comum** — ignorar gamma no vencimento. Perto do vencimento, ATM, o delta deixa de ser estável: ele vira 0 ou 1 em horas. Posição vendida ATM na semana do vencimento é a forma mais rápida de perder o controle. Confundir gamma por centavo com gamma por real também erra por 100×: o painel usa gamma **por R$1 do papel**, nunca por centavo.

**No painel** — gamma máximo no strike ATM; cresce à medida que o vencimento chega.

## Rho

**O que é** — quanto o prêmio muda, por ação, para cada **1 ponto percentual** a mais na taxa de juro (contínua), com o preço do papel e o provento esperado parados: `ρ = T·K·DF·N(d2)` na call e `−T·K·DF·N(−d2)` na put.

**Erro comum** — esperar rho negativo em call. Juro maior encarece o forward da ação, então a call **ganha** e a put **perde**. Até o modelo 7 o campo era o rho do Black-76 com forward fixo (`−T·V`), negativo nas calls (ADR-070).

**No MCP/API** — campo `rho` da série, em R$ por ação; é pequeno perto do vencimento e cresce com o prazo.

## Forward implícito

**O que é** — o preço a termo que o mercado está usando, extraído da paridade put-call. É o "spot do vencimento" segundo o mercado, já com juros e dividendos embutidos.

**Erro comum** — achar que forward e spot são a mesma coisa. A diferença é juro menos dividendo esperado no período — e é justamente ela que revela expectativa de provento.

**No painel** — usado internamente para calcular IV sem depender de um chute de dividendo.

**Forward 30d do papel** — `forward_30d` é levado a 30 dias úteis interpolando `ln(F/S)` em `t` entre os dois vencimentos em volta de 30 du; sem vencimento dos dois lados é `null` + `no_30d_bracket` (ADR-053). Não é o forward do primeiro vencimento.

**No MCP (F3)** — a estrutura a termo devolve `forward_brl` por vencimento e `forward_method`: `crossing` (strike onde call = put), `ols` (ajuste na banda OTM) ou `none` (nenhum par honesto → `null`). O forward é o que o pipeline grava em `metrics_term` (com as guardas de pares mínimos e de carry); a API só lê, sem reconstruir nada (ADR-054/055). Vencimento sem forward utilizável vem `null` com a flag do motivo.

## Sensibilidade da IV ao forward

**O que é** — `s = DF · |Δ| · 1% · F / vega`, em **pontos de IV por 1% de forward**: quanto a volatilidade implícita da série se moveria se o preço a termo `F` do vencimento estivesse 1% diferente. O numerador é a variação do preço da opção em R$ (`DF` × delta × 1% de `F`: o delta gravado é o de spot, `N(d1)`, e a derivada do preço em relação ao forward é `DF·N(d1)`; `DF` é o desconto do vencimento pela curva DI, e vale 1 no vencimento da própria sessão — sem curva, a medida fica `null` + `sensitivity_unavailable`, ADR-116); o vega é o gravado, em R$ por ponto de vol. Acima de **5** pontos a série leva a flag `iv_forward_sensitive` e a IV aparece com `*`.

**Erro comum** — achar que a IV da tela é "o mercado dizendo a volatilidade". A IV sai do **fechamento** da opção e de um forward; quando o valor da opção é quase todo intrínseco (série muito dentro do dinheiro, como uma put de strike 1,5× o spot), o vega é pequeno diante do delta e uma pequena diferença de forward — ou de convenção de juros e dividendos entre sites — vira dezenas de pontos de IV. Não é erro de conta: é a IV daquela série que mal está no preço. O mesmo acontece perto do vencimento: no dinheiro, `s ≈ 1,25/√T`, então com 14–20 pregões até o vencimento até uma opção ATM passa de 5.

**No painel** — medido em 27/11/2026 contra OBM e opcoes.net: com `s > 5` houve 9,1% de IV divergente além de 5 pontos no OBM (18 de 198) contra 0,4% nas demais (2 de 521); no opcoes.net, 33,1% (59/178) contra 2,1% (11/520). PETRM654 (put, venc. 15/01/2027, K/S 1,51): `s = 8,21` com IV 108,5%; PETR4 18/12 no dinheiro: `s ≈ 5` (T ≈ 20/252).

**Como é calculada** — na leitura, nunca gravada: `|Δ|` e `vega_brl` de `metrics_series` (o Δ de spot, `N(d1)`, desde o modelo 8) e `F` do `metrics_term` do vencimento. Sem forward gravado, usa o **fechamento do papel** com a flag `sensitivity_spot_fallback`; sem Δ ou vega positivo, fica `null` com `sensitivity_unavailable`. É uma medida descritiva de confiança na IV: não diz se a opção está cara ou barata.

## IV no padrão dos sites

**O que é** — a volatilidade implícita que **OBM e opcoes.net** calculariam para o mesmo fechamento: Black-76 com `F = S · e^(rT) = S / DF`, isto é, o preço do papel capitalizado pela curva DI e **sem o dividendo que o mercado espera**. É uma **referência de comparação**, não uma métrica do produto: a IV do painel segue sendo a de "IV ATM"/"IV da série", e a desta ficha nunca é gravada nem entra em rank, VRP ou estrutura.

**Como é calculada** — na leitura. Preço = o **fechamento** da opção (o mesmo da nossa IV; ADR-017), `S` = fechamento à vista da sessão, `DF` = fator de desconto da curva DI no `du = round(T × 252)` (a convenção do pipeline), `T = du/252`. A inversão é a mesma do pipeline (Brent, tolerância de 1e-6 no preço). Call americana segue a convenção atual do produto (tratada como europeia); só o forward muda.

**Por que difere da nossa** — o forward do produto sai da **paridade** call × put e, por isso, já embute o provento que o mercado espera até o vencimento; o dos sites é `S·e^(rT)`, com dividendo zero. Sem provento esperado, as duas IV coincidem. Com provento (PETR4 em 19/02/2027: R$ 0,41 ≈ 4,6% a.a.), o forward dos sites fica **acima** do nosso: a call parece mais barata e a put mais cara, e a IV de cada lado se afasta. A diferença cresce onde a IV é sensível ao forward (veja **Sensibilidade da IV ao forward**): série muito dentro do dinheiro, ou perto do vencimento.

**Erro comum** — achar que uma das duas IV está errada. Elas respondem a perguntas diferentes: a nossa preserva a paridade do mercado; a dos sites é a convenção "spot + juros". Compare as duas só para saber se a diferença com outro site vem da convenção.

**Quando fica vazia** — `no_spot` (sem fechamento do papel), `no_rates` (sem curva ou prazo além do último nó), `below_intrinsic_site` (sob `F = S/DF` o preço da opção fica **abaixo do valor intrínseco**: é a própria diferença de convenção, esperada em ITM profunda de papel que paga provento) e `iv_site_unavailable` (a inversão não convergiu). Nunca zero.

## Convenções e comparação com outros sites

**O que é** — o painel segue convenções próprias (Black-76, `DF` da curva DI, forward da paridade, dia útil). Outros sites seguem outras. Quando um número do painel não bate com o de OBM, opcoes.net ou B3Lab, na maioria dos casos **não é erro de nenhum dos lados**: é convenção. Esta ficha reúne onde as diferenças moram.

**Theta** — no painel, por **dia útil** (Θ anual ÷ 252); na B3Lab, por **dia corrido** (Θ ÷ 365). Para comparar: nosso × 252/365.

**Delta, theta, gamma e rho** — no painel, de **spot fixo** (como os sites): `Δ = N(d1)`. A diferença para o OBM é só o forward: o nosso vem da paridade (com provento), o dele é `spot·e^(rT)`. Até o modelo 7 o painel usava as gregas de forward fixo — delta `DF·N(d1)`, theta sem o custo de carregamento e **rho de call negativo** (ADR-070).

**Skew 25Δ** — no painel, `rr25 = IV(call 25Δ) − IV(put 25Δ)`. No OBM, `IV(put 25Δ) − IV(put 50Δ)`. Não são a mesma medida.

**Volatilidade realizada** — no painel, Yang-Zhang sem os pregões de data ex do B2. A VH do opcoes.net é fechamento a fechamento; o OBM só conhece o provento mais recente. Só bate com as mesmas datas ex.

**IV da série** — no painel, o forward da paridade (embute o provento esperado). OBM e opcoes.net usam `F = S·e^(rT)`: veja **IV no padrão dos sites**.

**IV ATM 30d** — no painel, **30 pregões** (~42 dias corridos); o OBM usa **30 dias corridos**. Com a estrutura a termo inclinada, a diferença típica é de ~1 ponto. O painel mostra a conta no prazo dos sites em **IV ATM 30 dias corridos (comparação)**.

**Erro comum** — concluir que o painel "errou" porque outro site mostra um número diferente. Antes, confira o que cada um calcula. Onde a convenção é a causa, o painel traz a ferramenta para ver: **Sensibilidade da IV ao forward** (a série é sensível a essa escolha?), **Dividendo implícito por vencimento** (quanto provento o forward embute) e **IV no padrão dos sites** (o número que o outro site mostraria).

**No painel** — ITUB4, RV60 em 27/11/2026: 47,8102 com as datas ex do B2 e 47,9735 com as do OBM; recalculada com o OHLC do próprio OBM e as datas do B2, dá 47,81023, igual ao painel (diferença 2e-7). A divergência era o calendário de proventos, não a fórmula.

**Fora desta tabela** — preço, strike, vencimento e `du` não têm convenção diferente; o `du` do OBM conta a partir do dia da captura (pode ter 1 a menos) e inclui 24/12 e 31/12 como dia útil, que o painel exclui. Estas fichas valem para os dois perfis (Expert e Leigo): o perfil muda o rótulo do campo na tela, não esta explicação nem os números.

## Fator de desconto (DF)

**O que é** — `DF = (1 + r)^(−T)`: quanto vale hoje R$ 1,00 a receber no vencimento, na taxa da curva DI. A taxa da B3 (DI x pré) é **efetiva** ao ano, base 252 dias úteis; por isso o desconto usa `1 + r`, não `exp(−r·T)` — trocar as duas formas superestima o juro em ~0,85 ponto com o DI a 13,65% (correção do modelo 6, ADR-065). É o que traz o payoff a valor presente no modelo.

**Erro comum** — usar `T` em dias corridos ou a Selic de 1 dia para qualquer prazo. O prazo é em **dias úteis/252** e a taxa é interpolada na curva, no nó de DU do vencimento — a curva não é plana entre 1 dia e 20 dias.

**Dias úteis da curva** — a curva da B3 conta 24/12 e 31/12 como dias úteis (o CDI rende nesses dias); o painel conta só pregões. O `DF` é lido na curva no `du` de pregão: depois de 31/12 a diferença é de 2 dias por virada de ano (~0,1% no `DF`). Medido e deixado como está (ADR-065).

**Na estrutura (F4)** — `df` e `t` aparecem no resultado para auditoria. O DF do vencimento sai da curva da sessão em `du = round(t × 252)`; sem curva, `null` + `no_rates` e os cenários ficam indisponíveis.

## Dividendo implícito

**O que é** — `r − ln(F/S)/T`: a expectativa de dividendo que o mercado está precificando no prazo do vencimento.

**Erro comum** — usar o dividendo anunciado como se fosse o esperado. O que move a opção é o que o mercado **acredita**, e isso inclui proventos ainda não anunciados.

**No painel** — comparado com o Δstrike (que dá o dividendo **realizado**), mostra quando o mercado espera mais provento do que já aconteceu.

**Prazo** — `implied_div_yield_30d` usa o forward a 30 dias úteis (verbete "Forward implícito") e a taxa da curva no nó de 30 du, com `T = 30/252` (ADR-053). Pode sair negativo: forward acima do carry da curva (custo de aluguel, fechamentos em horários diferentes) — é o número medido, não erro.

## Dividendo implícito por vencimento

**O que é** — quanto o mercado espera de proventos até cada vencimento, já embutido no preço das opções. Sai do forward do vencimento: `R$/ação = S − F·DF` (o provento esperado trazido a valor presente) e `% a.a. = −100·ln(DF·F/S)/T` (o mesmo valor como taxa contínua anual, a mesma conta do dividendo implícito de 30d).

**Erro comum** — ler a coluna como "o dividendo que a empresa vai pagar". É o que o preço das opções **acredita**, e inclui proventos ainda não anunciados. Também carrega ruído: o forward sai de fechamentos de opção com spread largo, e 1 ¢ de diferença entre call e put move o resultado; vencimentos curtos amplificam a taxa anual (R$ 0,14 em 10 pregões vira 8,6% a.a.). Pode sair **negativo**: forward acima do carry da curva (custo de aluguel, fechamento em horários diferentes) — é o número medido, não erro.

**No painel** — duas colunas na estrutura a termo do papel (R$/ação e % a.a.). PETR4 em 27/11/2026, spot R$ 42,14: vencimento 19/02/2027 (54 pregões) **R$ 0,49** e **5,47% a.a.**; 15/01/2027 (31 pregões) −R$ 0,04 e −0,86% a.a., coerente com o `implied_div_yield_30d` do papel (−0,87%, interpolado a 30 pregões).

**Como é calculada** — na leitura, nunca gravada: `F` do `metrics_term` do vencimento, `S` o fechamento do papel na sessão e `DF` da curva DI no nó `du = round(t × 252)` (interpolação linear do ln(DF), a convenção do pipeline). Sem forward utilizável (`no_forward` mais as flags do pipeline, como `forward_few_pairs` e `forward_outlier`), sem curva (`no_rates`), sem fechamento (`no_spot`) ou no vencimento do próprio dia (`expired`), os dois campos ficam `null` — nunca zero.

## Estilo: americana × europeia

**O que é** — a opção **americana** pode ser exercida a qualquer momento até o vencimento; a **europeia**, só no vencimento. Na B3 o estilo é definido por série: no nome do papel, `PETRE` indica europeia e `PETR`, americana.

**Erro comum** — supor que todas as opções de ação são do mesmo estilo. Na B3, **todas as puts de ação são europeias**, e as calls existem nos dois estilos — em 2026, cerca de dois terços das séries de call eram americanas. Numa call americana bem dentro do dinheiro, o exercício antecipado pode ter valor (antes de provento), e a IV calculada por modelo europeu sai contaminada.

**No painel** — call americana com Δ > 0,85 recebe a flag `american_call_itm` e fica fora do smile; call americana dentro do dinheiro também não entra no forward. A regra não olha provento futuro: o calendário de proventos só conhece o passado, e usar a data ex que ainda não aconteceu deixaria o histórico diferente da sessão do dia (ADR-070; até o modelo 7 a flag era `american_call_ex_div`).

---

# As 5 armadilhas que mais custam dinheiro

1. **Delta não é probabilidade.** Delta é exposição; a distância entre os dois cresce com o skew.
2. **Spread em % esconde.** Em prêmio pequeno, o % é grande e o custo é irrelevante; em prêmio grande, o % é pequeno e o custo é enorme.
3. **IV alta não é direção.** É expectativa de movimento, para os dois lados.
4. **IV rank não é sinal.** Compara com o passado do papel, que pode ter mudado de regime.
5. **Vender prêmio funciona na média e quebra na cauda.** O VRP positivo é a regra; o tamanho da posição é o que decide se você sobrevive a uma exceção.

---

# Nível 4 — o papel por dentro (F15)

Esta parte descreve o que o **contexto do papel** (`context`, §15 da spec) devolve: como o preço se comportou, o que está datado à frente e quanto custa entrar e sair. As seções do payload são `price`, `technical`, `distribution`, `market`, `vol`, `dividends`, `events_ahead`, `options_activity`, `lending`, `history_position` e `changes`, com o `meta` comum a todas (`total`, `returned`, `truncated`). `in_universe`, `stock_version` e `flags` ficam dentro de `data`, **não** no `meta`. Os mesmos campos de `metrics_stock` aparecem, em recorte, no bloco `stock` do `underlying` (seção `stock`) e, com `include_stock=true`, em cada linha do `screen`. Nada aqui é previsão: indicador gráfico entra como **descrição** do que já aconteceu, nunca como gatilho.

Os campos `_pct` são porcento (0–100, não fração), `_brl` são reais por ação, `_pp` pontos percentuais e `_pts` pontos de volatilidade.

## Preço ajustado e origem do ajuste

**O que é** — `close_brl` é o fechamento **como o arquivo traz**; `close_adj_brl` é o fechamento da série ajustada **como se via na sessão** (provento e escala aplicados para trás, só com os eventos conhecidos até aquela sessão). **Não é uma série encadeável:** cada linha foi ajustada com os eventos até a **sua** data, então `close_adj_brl` de datas diferentes não está na mesma escala (numa sessão sem evento posterior visível é igual a `close_brl`). Para encadear histórico (RSI, retornos) use a série de barras ajustada do cálculo (`adjust_bars`), não esta coluna — reencadear `close_adj_brl` dá RSI 34,196090 contra os 34,217978 gravados (PETR4, 30/11/2026). `adjust_source` diz de onde veio o ajuste: `declared` (proventos declarados pela B3), `strike_events` (o ajuste que o B2 deduziu do strike), `mixed` (os dois) ou `none`.

**Erro comum** — comparar `close_brl` de duas datas separadas por um provento e concluir que o papel caiu. O degrau é real, mas não é desempenho. Para comparar datas separadas por provento use os retornos da série de barras ajustada (`ret_*_pct`), não a subtração de `close_adj_brl` entre linhas; `close_brl` serve para conferir contra o arquivo.

**No painel** — PETR4 em 30/11/2026: `close_brl` 30,31 e `close_adj_brl` 30,31 (nenhum evento posterior visível). `adjust_source` é `mixed` quando o papel tem dividendo declarado **e** provento deduzido do strike na mesma série.

**Garantia** — a série é construída sem olhar o futuro: um provento só entra na sessão `d` se `ex_date <= d` **e** a publicação era conhecida em `d`. A prova é recalcular uma sessão antiga pelo caminho lento e comparar com o gravado (pior diferença medida: 3,8e-13).

## Retornos: 5, 20, 60 e 252 sessões (`ret_5d_pct` a `ret_252d_pct`)

**O que é** — variação percentual do fechamento ajustado contra o fechamento de N **sessões** atrás (`100 × (C_t/C_t−N − 1)`). Sessão é pregão: não é dia corrido.

**Erro comum** — ler "252 sessões" como "12 meses" exatos. É o ano de 252 pregões da convenção do projeto; feriado e fim de semana não existem no dado.

**No painel** — `ret_20d_pct` de PETR4 em 30/11/2026: −3,166%. Os quatro campos são `ret_5d_pct`, `ret_20d_pct`, `ret_60d_pct` e `ret_252d_pct`; sem as sessões de história o campo sai `null` (nunca zero).

## Distância da média (`dist_sma20_pct`, `dist_sma50_pct`, `dist_sma200_pct`)

**O que é** — quanto o fechamento está acima (+) ou abaixo (−) da média simples de 20, 50 ou 200 sessões.

**Erro comum** — tratar "6% abaixo da média de 200" como reversão provável. É descrição de distância, não de retorno esperado.

**No painel** — PETR4 em 30/11/2026: `dist_sma50_pct` = 6,585%.

## Inclinação da média (`sma50_slope_pct`, `sma200_slope_pct`)

**O que é** — variação percentual da própria média entre hoje e 5 sessões atrás.

**Erro comum** — comparar inclinações de papéis com volatilidades muito diferentes: a inclinação bruta não é normalizada por vol.

**No painel** — PETR4 em 30/11/2026: `sma200_slope_pct` = −0,2487%.

## Máxima e mínima de 52 semanas (`high_252_brl`, `low_252_brl`, `dist_high_252_pct`, `dist_low_252_pct`, `sessions_since_high_252`)

**O que é** — maior `high` e menor `low` das últimas 252 sessões **incluindo hoje**, a distância percentual do fechamento a eles e quantas sessões passaram desde a máxima (0 = a máxima é hoje).

**Erro comum** — usar a máxima da janela como "resistência". É o extremo **realizado**, e a série muda quando o extremo sai da janela.

**No painel** — PETR4 em 30/11/2026: `dist_high_252_pct` = −13,154%.

## Canal de Donchian (`donchian20_high_brl`, `donchian20_low_brl`, `donchian55_high_brl`, `donchian55_low_brl`)

**O que é** — máxima e mínima das 20 (ou 55) sessões **anteriores**, sem incluir hoje. É o canal que o preço de hoje pode romper.

**Erro comum** — confundir com a máxima de 52 semanas: o Donchian exclui hoje e tem janela curta.

**No painel** — PETR4 em 30/11/2026: os dois campos saem na escala da sessão (o `_brl` já vem dividido pelo fator acumulado).

## IFR — índice de força relativa (`rsi14`)

**O que é** — 0 a 100, média exponencial de Wilder (14 sessões) dos ganhos contra a das perdas. Acima de 70 é "muito ganho recente", abaixo de 30 "muita perda recente" — descrição, não regra.

**Erro comum** — ler IFR 80 como "vai cair". Em tendência, o IFR fica alto por meses; o número mede a proporção de ganhos na janela, não o esgotamento.

**No painel** — PETR4 em 30/11/2026: **34,217978255121366** (conferido por Wilder(14) independente, diferença 0).

## MACD (`macd_pct`, `macd_signal_pct`, `macd_hist_pct`)

**O que é** — diferença entre a média exponencial de 12 e a de 26 sessões, em **% do fechamento**; `macd_signal_pct` é a média exponencial de 9 dessa diferença e `macd_hist_pct` é a diferença entre as duas.

**Erro comum** — comparar o MACD em reais de papéis com preços diferentes: por isso o campo é percentual.

**No painel** — mínimo de 26 sessões para o nível e 34 para a média de 9 e o histograma; antes disso `null`.

## ATR — amplitude média (`atr14_pct`)

**O que é** — média de Wilder (14) do true range — `max(H−L, |H−C_anterior|, |L−C_anterior|)` — em **% do fechamento**. É a amplitude típica de um pregão.

**Erro comum** — usar ATR como "risco máximo": ele descreve a amplitude média, não o pior caso.

**No painel** — PETR4 em 30/11/2026: 4,293650270262283%.

## ADX, +DI e −DI (`adx14`, `plus_di14`, `minus_di14`)

**O que é** — os movimentos direcionais (+DM/−DM) suavizados por Wilder(14), transformados em +DI/−DI (0–100) e no ADX, que mede a **força** da tendência (não a direção). ADX alto = tendência definida; baixo = lateral.

**Erro comum** — ler ADX alto como "vai subir". Ele não indica direção: mede consistência dos movimentos.

**No painel** — PETR4 em 30/11/2026: `adx14` 41,676000475840546. **Empate de preço conta como empate**: quando `H_t−H_t−1` e `L_t−1−L_t` são iguais (comum porque o preço é centavo inteiro), os dois DM valem 0 — a comparação usa tolerância relativa de 1e-12 em vez do último bit da multiplicação pelo fator de ajuste.

## Bandas de Bollinger (`bb_pct_b`, `bb_width_pct`)

**O que é** — `%B` posiciona o fechamento entre as bandas de 20 sessões a 2 desvios populacionais (0 = banda inferior, 1 = superior); a largura é `4 × desvio / média`, em %.

**Erro comum** — "tocou a banda, volta". A banda é uma medida de dispersão, não um ímã. Janela sem variação (desvio 0) não tem %B: fica `null` com a flag `flat_window`.

**No painel** — PETR4 em 30/11/2026: `bb_pct_b` = 0,2745405674970411.

## Gaps de abertura ainda abertos (`open_gaps_60`)

**O que é** — quantos gaps de abertura das últimas 60 sessões seguem abertos. Gap de alta é `L_t > H_t−1`; fica aberto enquanto nenhum pregão posterior voltou ao nível do dia anterior. Conta os dois tipos num número só.

**Erro comum** — ler como "60 gaps": é o número de gaps **que não foram fechados**. Preço que apenas **toca** o extremo do dia anterior não é gap (tolerância relativa de 1e-12).

**No painel** — `0` é valor medido (nenhum gap aberto), não ausência: só falta de história dá `null`.

## Razão de volume e volume de alta (`vol_rel_20`, `up_volume_share_20_pct`)

**O que é** — `vol_rel_20` é o volume financeiro de hoje dividido pela média das 20 sessões **anteriores** (1 = volume normal); `up_volume_share_20_pct` é o percentual do volume das últimas 20 sessões que ocorreu em dias de alta.

**Erro comum** — usar o volume de hoje na própria média (a razão se auto-limita). É o volume das 20 anteriores que entra no divisor.

**No painel** — média zero (papel sem negócio) dá `null`, nunca `inf`.

## Fechamento sobre o preço médio do dia (`close_vs_avg_pct`)

**O que é** — `100 × (C/AVG − 1)`: quanto o fechamento está acima (+) ou abaixo (−) do preço médio negociado na sessão.

**Erro comum** — confundir `AVG` com fechamento anterior; é a média **do dia**.

**No painel** — o `AVG` é ajustado pelo mesmo fator do fechamento.

## Assimetria e curtose (`skew_252`, `exkurt_252`)

**O que é** — terceiro e quarto momentos centrais dos 252 últimos retornos diários (log). Assimetria negativa = cauda de queda mais longa; curtose em excesso > 0 = mais eventos extremos que a normal.

**Erro comum** — tratar curtose alta como aviso de queda brusca: é descrição do passado da janela.

**No painel** — PETR4 em 30/11/2026: `skew_252` = −0,3831 (8,9e-16 do recálculo independente).

## Frequência de 2 e 3 desvios (`freq_2sd_252_pct`, `freq_3sd_252_pct`)

**O que é** — percentual dos 252 retornos que ficaram a mais de 2 (ou 3) desvios-padrão (ddof=1) da média. Referência de uma normal: ~4,55% e ~0,27%.

**Erro comum** — comparar com a normal sem olhar o tamanho da amostra: em 252 pontos, 1 evento já muda 0,4 ponto percentual.

**No painel** — mínimo de 120 retornos.

## Queda máxima em 52 semanas (`max_drawdown_252_pct`)

**O que é** — a maior queda percentual do fechamento contra a máxima anterior dentro das últimas 253 barras. Sempre ≤ 0.

**Erro comum** — ler "queda máxima" como "quanto ainda pode cair". É o que já aconteceu na janela.

**No painel** — PETR4 em 30/11/2026: −32,05428954423593%.

## Pior e melhor dia (`worst_day_252_pct`, `best_day_252_pct`)

**O que é** — o menor e o maior retorno diário (log) dos últimos 252, convertidos para % (`100 × (e^r − 1)`).

**Erro comum** — supor que o pior dia da janela seja o pior possível; a janela desliza.

**No painel** — é o mesmo par que o `rv_cc_ex1_30` usa para tirar o maior dia da volatilidade.

## Participação da variação overnight (`overnight_var_share_60_pct`)

**O que é** — `100 × soma(g²)/soma(r²)` nas últimas 60 barras, com `g = ln(O_t/C_t−1)`: quanto da variação ao quadrado acontece **entre o fechamento e a abertura**, e não dentro do pregão.

**Erro comum** — achar que 100% significa "só abre com gap": a razão usa quadrados, então um único gap grande domina.

**No painel** — mínimo de 40 barras.

## Vol realizada de fechamento a fechamento (`rv_cc_30`, `rv_cc_ex1_30`)

**O que é** — `100 × raiz(252) × desvio-padrão` dos 30 últimos retornos log de fechamento (ddof=1), anualizada; `rv_cc_ex1_30` repete sem o retorno de maior módulo da janela.

**Erro comum** — confundir com o `rv20` da tela do papel: aquele é **Yang-Zhang** (usa abertura, máxima e mínima) e por isso é maior quando há gaps; `rv_cc_30` é só fechamento a fechamento. Papel com gap de 50% num dia tem `rv_cc_30` muito abaixo do `rv20`.

**No painel** — mínimo de 20 retornos; sem isso `null`.

## Beta, correlação e vol idiossincrática (`beta_252`, `corr_252`, `idio_vol_252`, `beta_60`)

**O que é** — regressão dos retornos do papel contra os do Ibovespa (`IBOV11`), nos últimos 252 pares (ou 60), **calculados a partir dos preços nas datas em que os dois existem**. `beta` é a sensibilidade, `corr` a correlação e `idio_vol_252` a volatilidade anualizada do resíduo.

**Erro comum** — ler beta como risco: beta 0,47 (PETR4 em 30/11/2026) não quer dizer "metade do risco", quer dizer "metade da sensibilidade ao Ibovespa na janela". O `IBOV11` do lake é esparso no histórico (12 barras em 2024, 65 em 2025), então beta antigo pode sair `null` com `benchmark_missing`.

**No painel** — PETR4 0,47134729677129483 · VALE3 0,3722727708275046 · ITUB4 1,0641812494165037 (30/11/2026).

## Força relativa contra o Ibovespa (`rs_20_pp`, `rs_60_pp`, `rs_252_pp`)

**O que é** — retorno do papel menos o retorno do Ibovespa **no mesmo intervalo de datas**, em pontos percentuais. Positivo = o papel andou mais que o índice.

**Erro comum** — comparar com o índice usando outra data de início; aqui o início é a mesma data do retorno do papel, e se o `IBOV11` não tem barra nela o campo sai `null`.

**No painel** — mínimo de N+1 barras.

## Beta e correlação com o dólar (`beta_fx_252`, `corr_fx_252`)

**O que é** — a mesma regressão, agora contra a variação do PTAX (`x = ln(PTAX_t/PTAX_t−1)`) nas datas com câmbio.

**Erro comum** — ler como "exposição cambial contábil"; é a sensibilidade **histórica** do preço da ação ao dólar, na janela.

**No painel** — sem a série de câmbio o campo sai `null` com `fx_missing`.

## Provento dos últimos 12 meses (`div_ttm_brl`, `div_yield_ttm_pct`)

**O que é** — soma dos proventos em dinheiro com data ex nas últimas 252 sessões, **na escala da sessão**, e o rendimento `100 × div_ttm / close_brl`.

**Erro comum** — ler como "o que vai pagar". É o que **já pagou** na janela, incluindo JCP declarado bruto (por isso pode ficar ~0,4% acima do que o B2 deduziu do strike). O JCP declarado é **bruto**: a diferença contra o B2 aparece na flag `dividend_source_mismatch`.

**No painel** — VALE3 em 30/11/2026: R$ 5,6124929550000004 e 9,743911380208333% (2 proventos: R$ 3,35 em 12/12/2025 e R$ 1,76 em 12/08/2026).

## Proventos declarados e projetados

**O que é** — `declared`: evento já anunciado com data ex nula ou futura (publicado até a sessão). `estimated`: repetição do calendário do ano anterior (mesmo dia da semana na mesma semana ISO), com o rótulo "repetição do calendário do ano anterior; não é anúncio". Os projetados só entram se caem nos próximos 120 dias e não há declarado a menos de 30 dias.

**Erro comum** — tratar o projetado como anúncio. Ele existe para o agente não confundir "a empresa não anunciou" com "não vai pagar".

**No painel** — até 12 itens por papel na seção `dividends`; cada item traz `kind`, `kind_status`, `label`/`label_raw`, `date` com `date_kind` (data ex, data-com ou `ex_estimated`), `basis_ex_date`/`basis_source` quando é repetição, e o valor em `amount_brl` (declarado) **ou** `amount_estimated_brl` (projetado) **ou** `price_factor` (evento de ação). O campo `projected` é a lista só dos estimados.

## Volume de opções e razão put/call (`call_volume_brl`, `put_volume_brl`, `opt_volume_brl`, `put_call_volume_ratio`)

**O que é** — volume financeiro do dia somado por lado (call/put), resolvendo a série **pelo ISIN do papel** e deduplicando por ticker (fica a linha de maior volume). A razão é `put/call`.

**Erro comum** — somar por prefixo do ticker de opção: opções de PETR3 e de PETR4 usam o mesmo prefixo (o ISIN é que separa). `trades` nunca é usado: o campo do COTAHIST trunca acima de 99.999.

**No painel** — PETR4 em 30/11/2026: call R$ 56.321.470 + put R$ 45.465.700 = R$ 101.787.170 (conferido por SQL direto), razão 0,807253. `call = 0` → `null` com `no_call_volume`.

## Volume de opções relativo (`opt_volume_rel_20`)

**O que é** — volume de opções do papel hoje dividido pela média das 20 sessões anteriores do lake (sessão sem negócio conta 0 no divisor).

**Erro comum** — usar 20 dias com negócio: a convenção é o calendário do lake, com zero nos dias parados.

**No painel** — média zero → `null`, nunca `inf`.

## Aluguel (`lent_qty`, `lent_days_to_cover`, `lent_chg_5d_pct`, `lent_chg_20d_pct`, `lend_rate_pct`)

**O que é** — ações alugadas em aberto na sessão, quantos dias de negociação médio elas representam (`lent_qty / média de qty das 20 sessões`), a variação em 5 e 20 datas **da fonte** e a taxa do tomador (média ponderada, em %).

**Erro comum** — somar as modalidades com a linha "Total" do arquivo do BDI: a quantidade dobra (PETR4 236.201.388 vira 472.402.776). Percentual do free float não existe aqui (a fonte não dá free float).

**No painel** — PETR4 em 30/11/2026: 236.201.388 ações, taxa tomador 0,39%. Fora da janela de 21 sessões do BDI o campo é `null` com `lending_unavailable` — ausência, não zero.

## IV passada contra RV realizada depois (`iv_vs_rv_fwd`)

**O que é** — para cada uma das últimas 252 sessões com IV ATM de 30 dias, compara a IV daquela sessão com a volatilidade realizada nos **30 primeiros retornos depois dela**, e resume em `n`, mediana, p25 e p75 dos pontos de diferença. Rótulo obrigatório: descritivo, janelas já fechadas.

**Erro comum** — ler a mediana positiva como "vender vol funciona". O mesmo teste como regra de decisão não passou o portão pré-registrado (ADR-023); o campo **não** devolve fração de positivos justamente para não virar medida de êxito por sessão (ADR-024).

**No painel** — VALE3 em 30/11/2026: n 213, `median_pts` −0,88371, `p25_pts` −5,86015, `p75_pts` 1,32944 (recalculado, diferença ≤ 1e-13). Sessão com menos de 30 barras até a data fica fora; `n < 60` sai só o `n` com `insufficient_history`.

## Movimento em volta do resultado (`earnings_moves`)

**O que é** — para cada resultado já divulgado, `100 × (C_depois/C_antes − 1)` usando a última barra antes da data e a primeira depois — cobre divulgação antes da abertura e depois do fechamento. Até 8 eventos + mediana do módulo.

**Erro comum** — usar a data do documento como se fosse o dia do movimento: o resultado pode sair depois do fechamento e o preço só reagir no pregão seguinte.

**No painel** — cada item tem `date` e `move_2s_pct`; a mediana do módulo é `median_abs_2s_pct`. Barra faltando (papel sem negócio) deixa aquele item `null`, sem inventar preço.

## Variância implícita do evento (`earnings_implied`)

**O que é** — o próximo resultado do papel visto pelos preços das opções, **o mesmo número do `event_moves`** para o mesmo evento (ADR-113): excesso de variância entre os dois vencimentos que cercam a sessão de efeito, contra a vol a termo do intervalo seguinte, em **1 desvio**. `implied_event_move_pct` é o `implied_move_pct` do evento; `event_variance` é o excesso (adimensional); `implied_2s_move_pct = 100·√(excesso + 2·σ_base²/252)` soma 2 pregões da vol de base. A IV de cada vencimento é a ATM de `derive/atm.py`.

**Erro comum** — ler como previsão, ou comparar com `earnings_moves` achando que é a mesma escala: o histórico usa a variação de 2 pregões e a mediana do módulo; o implícito é de 1 desvio. Também é erro esperar número sempre: sem par de vencimentos em volta (`no_event_bracket`), sem intervalo de base limpo (`no_base_interval`) ou com termo invertido (`no_excess_variance`) o campo é `null`, com as **mesmas** flags do `event_moves`; a flag antiga `no_event_variance` deixou de existir. Resultado à frente é sempre `estimated` (`earnings_estimated`).

**No painel** — PETR4 em 03/12/2026, resultado de 04/03/2027: **7,426154 %** nos dois campos (antes: 6,09 em `earnings_implied` e 10,24 em `event_moves`), ambos com `shared_bracket` (outro evento cai no mesmo par de vencimentos). Resultado futuro visto de uma sessão passada é sempre tratado como `estimated`, mesmo que o lake hoje o tenha como entregue.

## Custo de ida e volta em pontos de vol (`roundtrip_vol_pts`)

**O que é** — `spread / vega` na série: quantos pontos de volatilidade implícita o spread de compra e venda custa. Aparece na cadeia e no detalhe da série.

**Erro comum** — comparar com o spread em % do prêmio: em prêmio pequeno o % é grande e o custo em pontos de vol pode ser baixo. Sem book dos dois lados, `spread` nulo e o campo `null` com `roundtrip_unavailable`; `vega <= 0,0001` também.

**No painel** — PETRX419 em 30/11/2026: spread 0,02 / vega 0,0325870803 = 0,6137401637 pontos.

## Posição no próprio histórico (`history_position`)

**O que é** — para `rsi14`, `atr14_pct`, `vol_rel_20`, `rv_cc_30`, `rv30`, `vrp` e `rr25`: em que percentil o valor de hoje está entre os valores **do próprio papel** nas últimas 252 linhas do papel com dado (mínimo 60), usando só linhas do `model_version` da sessão pedida (o percentil não mistura modelos). Para `rv30`, `vrp` e `rr25`, hoje precisa ter valor: com valor e menos de 60 observações, o campo é `null` e a flag `warmup_short` aparece em `flags`; `n_obs_rv30`, `n_obs_vrp` e `n_obs_rr25` dizem quantas observações a janela tem. Os campos saem com o sufixo `_pct_252` (`rsi14_pct_252`, `atr14_pct_pct_252`, `vol_rel_20_pct_252`, `rv_cc_30_pct_252`, `rv30_pct_252`, `vrp_pct_252`, `rr25_pct_252`).

**Erro comum** — comparar esse percentil com o de outro papel (isso seria comparação entre papéis, fora do produto). É uma leitura contra o passado do próprio papel.

**No painel** — mínimo de 60 pontos; sem isso `null`.

## O que mudou desde a sessão anterior (`changes`)

**O que é** — a diferença entre a sessão (`previous_session` diz qual é a anterior **com linha do papel**) para `close_pct`, `iv_atm_30d_pts`, `rr25_pts`, `rv20_pts` e `vol_rel_20_x`, mais os eventos **novos**: `new_corporate_actions` (provento publicado entre as duas sessões) e `new_strike_events` (evento de strike na data). `vol_rel_20_x` é a **diferença** `vol_rel_20(d) − vol_rel_20(d−1)` (em vezes), não a razão entre as duas razões de volume.

**Erro comum** — ler como "o mercado mudou de ideia": é a diferença de dois fechamentos.

**No painel** — a sessão anterior é a do **calendário do lake** com linha do papel (feriado não entra).

## Eventos à frente (`events_ahead`)

**O que é** — o que está datado em `(d, d + horizonte]` (padrão 45 dias): resultado (com o tipo), provento declarado ou projetado, evento macro do calendário e vencimentos de opção do papel, ordenados por data e truncados em 60 itens.

**Erro comum** — tratar o vencimento de opção como evento de preço do papel (não é) ou o provento projetado como anúncio (não é).

**No painel** — é a lista que pode truncar; o `meta.truncated` diz se truncou (o `meta.total` conta antes do corte em 60), e `events_horizon_days` registra o horizonte usado. Resultado visto de uma sessão passada sai `estimated` (`earnings_estimated`), nunca `actual`. Calendário macro desatualizado aparece como `macro_calendar_stale`, e o `health` mostra `valid_until`.

## Flags de história e de janela

**O que é** — `insufficient_history` (faltam barras para o campo), `warmup_short` (RSI publicado com menos de 100 barras, indicador ainda aquecendo), `window_short` (menos de 252 barras: os campos de 52 semanas usam o que houver), `flat_window` (janela sem variação: %B e largura de Bollinger não existem), `unexplained_gap` (salto de abertura acima de ln 1,5 sem evento na data; a janela que contém a barra sai `null` — **exceto** quando ≥ 5 papéis saltam no mesmo dia, que é movimento do mercado: a flag fica e o campo não é anulado). **Atenção: o nome `unexplained_gap` existe com duas regras diferentes**, e não se renomeia (contrato): (a) a do `health` (`realized.DEFAULT_GAP_THRESHOLD`) — `|ln(abertura/fechamento anterior)| > 0,40` no mercado `010` **sem ajuste**, com piso de fechamento anterior ≥ R$ 1,00, exigindo negócio na sessão anterior do calendário do lake e descontando qualquer evento do B2 (`strike_events`) na data; (b) a da `metrics_stock` (`derive/adjust.py::GAP_LIMIT`) — `|ln(abertura/fechamento anterior)| > ln 1,5 ≈ 0,4055` na série **ajustada**, sem escala nem provento declarado, sem piso de preço, e com anulação de janela. Consequência: as duas listas não coincidem — no raw de 2026 há 1.224 overnights acima de 0,40 e 1.150 acima de ln 1,5, **74 entre os dois limiares** (17 com fechamento anterior ≥ R$ 1) — e um mesmo salto pode acender a flag num lugar e não no outro. Ao citar a flag, diga de qual das duas fala (`health` ou `metrics_stock`).

**Erro comum** — tratar `null` como zero. Ausência de dado nunca vira número.

**No painel** — `open_gaps_60 = 0` é valor medido; `max_drawdown_252_pct = 0` seria papel sem queda na janela.

## Flags de fonte e de versão

**O que é** — `benchmark_missing` (sem barra do `IBOV11` na sessão), `fx_missing` (sem série de câmbio), `lending_unavailable` (fora da janela de 21 sessões do BDI), `macro_calendar_stale` / `macro_calendar_missing` (YAML vencido ou ausente), `stock_version_mismatch` (tabela de outra versão), `stock_metrics_missing` (tabela vazia ou sem a sessão), `universe_is_current` (o universo é o retrato do último processamento).

**Erro comum** — ler `lending_unavailable` como "ninguém alugou". É "a fonte não publica mais esse dia".

**No painel** — o bloco `f15` do `health` mostra a última sessão de cada tabela e as falhas de coleta.

## Flags de ajuste e de leitura

**O que é** — `dividend_suspicious` (provento acima de 30% do preço: não ajustado), `dividend_source_mismatch` (declarado e B2 discordam em mais de R$ 0,01 na mesma data), `adjust_late_publication` (provento publicado depois da data ex: a sessão foi recalculada pelo caminho lento), `earnings_estimated` (resultado futuro visto de uma sessão passada), `no_call_volume` (sem volume de call para a razão), `no_event_variance` / `no_event_bracket` (variância implícita do evento não positiva / sem par de vencimentos), `roundtrip_unavailable` (sem spread ou sem vega utilizável).

**Erro comum** — "consertar" o dado: o mismatch é informação de auditoria, não erro de cálculo. O ajuste usa a soma declarada (§4.1 da spec) e a divergência fica registrada.

**No painel** — o backfill de 01/12/2026 tem 12.481 `dividend_source_mismatch`, 2 `dividend_suspicious`, 68 `unexplained_gap` e 168.331 `lending_unavailable` (janela), com zero `adjust_late_publication` — nenhum provento do lake foi publicado depois da data ex até hoje.

---

# Nível 5 — cobertura, custo, executabilidade e motor (F16)

Esta parte descreve o que a F16 acrescentou: **quanta métrica a sessão tem**, de onde veio o forward quando a paridade não fecha, **quanto custa** executar uma estrutura, **se as pernas existem para negociar** e **como o motor mede P&L de posição**. Nada aqui produz nota, ranking ou sinal: custo é custo, cobertura é contagem e executabilidade é o marcador de liquidez da §6.9 levado ao lado do financeiro pedido. Os campos `_brl` são reais, `_pct` são porcento (0–100, não fração) e `_pts` são pontos de volatilidade.

## Cobertura da sessão (`coverage`)

**O que é** — o retrato de quantas métricas a sessão realmente tem, no bloco `coverage` do `health` e no rodapé do `screen`: em `underlying`, quantas linhas de `metrics_underlying` existem e quantas têm `iv_atm_30d`, `vrp`, `forward_30d` e `days_to_liquidate`; em `series`, quantas linhas de `metrics_series` existem e quantas têm `is_liquid = true`; e `raw_series`, o número de séries de opção distintas (`070`/`080`) no COTAHIST da sessão. A fração de IV é `100 × iv_atm_30d / underlying.rows`.

**Erro comum** — ler a célula `—` como zero. Cobertura baixa quer dizer que a métrica **não existe** naquela sessão (com o motivo na linha, como `no_30d_bracket` ou `no_forward`), não que o valor seja 0. Também não se compara `underlying.rows` com `raw_series`: o primeiro é linha de papel com métrica, o segundo é série de opção no arquivo — são denominadores diferentes, e `metrics_series.rows` fica no meio dos dois.

**No painel** — em 01/12/2026, antes do modelo 9: `iv_atm_30d` **7/171 (4,09%)**, `is_liquid` **94/11.631 (0,81%)**, `raw_series` **11.633**. No mesmo lake depois do modelo 9: 01/12 **46/171**, 30/11 **111/169**; um ano antes, 02/12/2025 **7/164** com a flag de sessão ligada.

## Cobertura de IV baixa (`iv_atm_coverage_low`)

**O que é** — flag de **sessão** que liga quando `iv_atm_30d` cobre menos de **10%** das linhas de papel (`IV_ATM_COVERAGE_LOW_PCT = 10.0`). Vem junto de `iv_atm_coverage_pct`, o número que disparou a flag, para a sessão não parecer normal quando a métrica central desapareceu.

**Erro comum** — tratar a flag como julgamento de cada papel ou como aviso genérico. Ela não anula campo nenhum e não muda o valor de quem tem IV: só diz que, naquela sessão, a métrica central está escassa. O piso de 10% foi **declarado antes** do modelo 9 e não foi ajustado depois do resultado (P-L); uma sessão do mesmo degrau de calendário continua marcada mesmo com a cobertura tendo subido.

**No painel** — 02/12/2025: **4,3%** e `iv_atm_coverage_low = true`. 01/12/2026 antes do modelo 9: **4,1%** e flag ligada; depois do modelo 9, **26,9%** e flag desligada — mas a sessão de 2025 continua mostrando o penhasco.

## Forward do carry da curva (`forward_from_carry`)

**O que é** — o forward de último recurso da escada do modelo 9: quando o vencimento tem **0 ou 1 par** de paridade utilizável (ou o cruzamento de 2 pares foi rejeitado), o pipeline usa `F = S/DF = S·exp(−ln DF)`, isto é, o carry da curva com **dividendo esperado zero** (`q = 0`). O método gravado é `carry` e a flag é `forward_from_carry`; a IV daquele vencimento passa a estar ancorada em `q = 0`, não na paridade.

**Erro comum** — achar que é um forward "medido no mercado". Não é: não vem de preço de opção, vem da curva da sessão. Também não se troca o sinal do `ln DF`: ele é **negativo** (`ln DF = −ln(1+r)·T`), então o forward sem provento é `S·exp(−ln DF)`, acima do spot; usar `S·exp(ln DF)` daria o desconto e um dividendo implícito de ~2r. E ele **nunca** substitui um forward de paridade que existiu e foi rejeitado pela sanidade de carry: esse fica `null` + `forward_outlier`.

**No painel** — o `metrics_term` do lake tem **566.114** vencimentos com método `carry` de 707.428 (contra 76.716 `crossing`, 17.230 `ols`, 4.550 `two_pairs` e 42.818 `none`). Foi o que levantou a cobertura de 01/12/2026 de 7 para 46 papéis.

## Forward de dois pares (`forward_two_pairs`)

**O que é** — o cruzamento de paridade com **exatamente 2 pares**. Sem o terceiro ponto que denuncia um print velho, o cruzamento só é aceito se o carry que ele implica ficar a **±2,0 p.p. a.a.** do carry da curva (`TWO_PAIR_CARRY_TOL = 0.02`): `|ln(F/S)/T + ln(DF)/T| ≤ 0,02`. Aceito, o método é `two_pairs` e a flag é `forward_two_pairs`; fora disso, o vencimento cai no carry da curva.

**Erro comum** — ler os 2 p.p. como afrouxamento do mínimo de 3 pares do OLS. Não é: o OLS continua exigindo 3, e o 2 p.p. é a **âncora independente** que substitui a corroboração do terceiro par. Também não se aplica a 3+ pares: com 3 ou mais, o caminho é o de sempre (cruzamento/OLS + a trava de carry, ADR-020/066).

**No painel** — **4.550** vencimentos no `metrics_term` com `forward_method = "two_pairs"`. Quando uma das duas pontas do bracket de 30 dias vem desse método, a linha do papel leva `forward_two_pairs` — o consumidor sabe que a IV do papel tem uma âncora de carry, não três pontos de paridade.

## Emolumentos de negociação

**O que é** — a tarifa de negociação da B3, em **% do financeiro da perna** (prêmio da opção, ou valor financeiro da ação). Opções: **0,0370%**; ações/ETF/BDR à vista: **0,00500%**. É cobrada na abertura **e** no encerramento; no custo de ida e volta aparece duas vezes. A alíquota e a procedência ficam em `config.yaml → costs.option|stock` com `source` e `as_of` — sem os dois, a tarifa não é usada.

**Erro comum** — aplicar sobre o strike ou sobre o número de contratos em vez do financeiro da perna (`preço por ação × quantidade de ações`). Preço já é por ação (o `quote_factor` já saiu), então multiplicar de novo pelo fator erra por 100× nas séries de FATCOT 100.

**No painel** — PETRL44, 100 ações a R$ 0,88 (financeiro R$ 88,00): **R$ 0,06512** na ida e volta (`88 × 0,037% × 2`), decomposto como `emolumentos_negociacao_brl`.

## Emolumentos de liquidação

**O que é** — a tarifa de liquidação da B3, também em **% do financeiro**: opções **0,0275%**; à vista **0,02240%** (a B3 chama essa parcela de **CCP**). Entra duas vezes na ida e volta e é publicada separada de negociação e registro.

**Erro comum** — somar liquidação e registro num campo só ou chamar a parcela de "taxa de liquidação financeira" e comparar com a CCP de outro produto. O campo do payload é `emolumentos_liquidacao_brl`, e a tarifa da ação não é a da opção.

**No painel** — PETRL44, financeiro R$ 88,00: **R$ 0,04840** na ida e volta (`88 × 0,0275% × 2`).

## Registro

**O que é** — a tarifa de registro da B3, em **% do financeiro**: opções **0,0695%**; à vista **0,0026%** (a B3 chama essa parcela de **TTA**). É a **maior** das três tarifas de opção: sozinha responde por mais da metade do bloco de emolumentos.

**Erro comum** — omitir o registro por parecer "taxa pequena" ou rateá-lo só numa ponta. Em opção ele é maior que negociação e liquidação somadas: PETRL44 com R$ 88,00 paga **R$ 0,12232** de registro na ida e volta, contra R$ 0,06512 de negociação e R$ 0,04840 de liquidação — **51,9%** das três.

**No painel** — `registro_brl` no `CostBreakdown` e `registro_pct` em `costs.option`; a data de referência da tabela é `as_of` (2026-12-02 nesta versão).

## Corretagem

**O que é** — o valor por **contrato de 100 ações** (`quantity / 100 × valor`), cobrado na abertura e no encerramento. Nesta versão é **R$ 0,00**, uma **premissa declarada** do dono ("corretora sem corretagem por contrato"), não tarifa da B3 e não medição; a procedência fica em `costs.corretagem.source`.

**Erro comum** — tratar o zero como "não existe custo de corretagem no mercado" ou como se fosse tarifa de bolsa. É um parâmetro: trocar por `null` faz o custo inteiro sair `null` + `cost_not_configured`; trocar por um valor real muda o total sem mudar nenhuma fórmula. Também não é por ordem — duas pernas de 100 ações são dois contratos.

**No painel** — `corretagem_brl = R$ 0,00` nas contas de PETRL44 (100 ações) com a config de 02/12/2026; o campo é separado justamente para o dono ver quanto o zero está escondendo.

## Spread como custo

**O que é** — a distância entre `ask` e `bid` cobrada como custo: metade na entrada (comprar no ask), metade na saída (vender no bid), então a ida e volta paga o **spread cheio × quantidade**. Só existe com `bid > 0`, `ask > 0` e `ask > bid`; book de um lado ou cruzado vira `None` + `no_book`.

**Erro comum** — usar o spread em **% do prêmio** para comparar estruturas de tamanhos diferentes, ou tratar o `mid` gravado como se não houvesse spread. O `mid` do painel é o fechamento (ADR-017), não o meio do book; a faixa `mid ∓ spread/2` não coincide com bid/ask em book largo. Spread de um lado só não é spread: é ausência de oferta.

**No painel** — PETRL44, 100 ações em 01/12/2026: spread de **R$ 7,00** na ida e volta (R$ 3,50 por travessia). PETRA454, com `bid = 0`, sai `spread_brl = null` e `total_brl = null` com `no_book` — não um spread inventado.

## Slippage

**O que é** — um **proxy declarado** do custo de andar o book, em % do financeiro da perna: **0,05%** quando o financeiro pedido cabe no volume financeiro da série na sessão, **0,50%** quando não cabe. Não é medição de impacto; a razão entre as duas frações é o que diz quanto a falta de volume encarece. Entra nas duas travessias e é `null` + `volume_missing` sem volume.

**Erro comum** — ler o proxy como impacto estimado, ou como zero quando o pedido cabe. Ele **não é zero nem no caso líquido** — é uma fração pequena — e não modela profundidade de book, só a comparação com o volume do dia.

**No painel** — PETRL44, financeiro R$ 88,00 que cabe no volume: **R$ 0,088** na ida e volta (`88 × 0,05% × 2`); o mesmo pedido acima do volume pagaria `88 × 0,50% × 2 = R$ 0,88`.

## Custo de ida e volta

**O que é** — a soma dos componentes nomeados (`emolumentos_negociacao_brl`, `emolumentos_liquidacao_brl`, `registro_brl`, `corretagem_brl`, `spread_brl`, `slippage_brl`) em **duas travessias**, abertura e encerramento ao mesmo financeiro (premissa declarada, já que o EOD não tem preço de saída). `total_brl` é `2 × one_way_total_brl`; `one_way_total_brl` publica a travessia única. `total_pct_of_premium` usa o prêmio das pernas de **opção** como denominador.

**Erro comum** — cobrar `total_brl` na entrada **e** na saída (seriam quatro travessias), ou ler `null` como zero. O total é `null` sempre que qualquer componente é desconhecido (`cost_incomplete`), e o `total_pct_of_premium` não existe para estrutura só de ação (`no_premium`): o denominador é o prêmio de opção, não o financeiro da ação.

**No painel** — PETRL44, 100 ações, prêmio R$ 88,00: **R$ 7,32384** (spread R$ 7,00 + tarifas R$ 0,23584 + slippage R$ 0,088) = **8,3225%** do prêmio. Na coberta da mesma sessão o total é R$ 15,01024 (entra a perna de ação); no straddle, R$ 49,04144. Exercício e IR não entram.

## P&L líquido

**O que é** — o P&L **bruto menos o custo de ida e volta**, na borda: `net_premium_with_cost_brl = prêmio bruto + total`, `net_max_loss_brl = perda máxima + total`, `net_max_gain_brl = ganho máximo − total` e `net_payoff` = cada ponto do payoff deslocado por `−total`. O `payoff` bruto continua visível ao lado; a estrutura não é recalculada.

**Erro comum** — chamar o payoff bruto de líquido, ou deslocar a curva e também reduzir o prêmio (o custo seria contado duas vezes). Sem `total_brl`, todo `net_*` é `null` — nunca o bruto disfarçado de líquido. E o breakeven líquido se lê no `net_payoff`, não no `breakeven_brl` bruto.

**No painel** — coberta de PETR4 em 01/12/2026, no spot: bruto R$ 88,00, custo R$ 15,01024, líquido **R$ 72,98976**. Straddle: bruto −R$ 146,00, custo R$ 49,04144, líquido **−R$ 195,04144**.

## Flags de custo

**O que é** — `cost_not_configured` (bloco `costs:` ausente/inválido: componentes e total `null`), `no_book` (sem os dois lados do book: spread `null`), `volume_missing` (sem volume da sessão: slippage `null`), `cost_incomplete` (configurado, mas o total não fecha porque book ou volume faltou) e `no_premium` (estrutura só de ação: o total existe, o percentual não tem denominador).

**Erro comum** — tratar `cost_not_configured` como custo zero, `no_book` como spread zero ou `cost_incomplete` como total parcial confiável. As três são **ausência explícita**: o número que falta não é 0, e o total não é a soma do que sobrou.

**No painel** — PETRA454 (bid `0`) em 01/12/2026: `spread_brl = null`, `total_brl = null`, flags `["cost_incomplete", "no_book"]`. Papel só de ação: total calculado, `total_pct_of_premium = null` e `no_premium`.

## Executabilidade

**O que é** — o bloco `executability` que acompanha **todo** `structure_eval`: por perna, `is_liquid` (o marcador §6.9 gravado em `metrics_series`), o `reason` quando a opção está fora da regra, `requested_brl`, `volume_brl` e `size_fits_volume`; no agregado, `all_legs_liquid`, `executable`, `n_liquid_series` e `flags`. `liquid_only` (default `false`) transforma o marcador em **gate**: perna de opção ilíquida vira erro `no_executable_legs` (HTTP 409).

**Erro comum** — ler o bloco como estimativa de impacto ou como bloqueio automático. No default ele só informa; o pedido acima do volume continua executável ao longo de mais sessões. Papel sem série líquida também não bloqueia estrutura só de ação: o gate é da grade de opções.

**No painel** — PETR4 em 01/12/2026 tem **6 séries líquidas entre 603** (`PETRA45`, `PETRL436`, `PETRL44`, `PETRL464`, `PETRM427`, `PETRX653`); o gate aceita exatamente essas. ITUB4 tem 340 séries e **0** líquidas: estrutura com perna de opção responde `no_executable_legs` quando o gate está ligado.

## Tamanho vs volume

**O que é** — `requested_brl = price_brl × quantity` (preço por ação) contra `volume_brl`, o volume financeiro **da série na sessão** (`raw_cotahist.volume / 100`). `size_fits_volume` compara os dois; acima do volume, flag `size_above_volume`. É **proxy de capacidade da sessão**, não impacto estimado.

**Erro comum** — comparar contratos com volume em reais, ou dividir o volume pelo `FATCOT` outra vez. O `volume` do arquivo é financeiro em **centavos** e já tem o `FATCOT` aplicado: vira reais com `/100`, só isso. O preço da perna é por ação; a quantidade é em ações.

**No painel** — PETRX447 em 01/12/2026: financeiro pedido R$ 139,00, volume R$ 1.345.457,00 → **9.679,55×** cabe. `size_above_volume` não bloqueia: sinaliza que o pedido precisa de mais de uma sessão.

## `n_liquid_series`

**O que é** — quantas séries de opção do papel na sessão têm `is_liquid = true` gravado em `metrics_series`, pela mesma regra §6.9 (`trades ≥ 5` em 5 sessões, `spread_pct ≤ 10`, `bid > 0` e `ask > 0`). É a contagem que o gate usa para decidir se o papel tem alguma perna de opção executável.

**Erro comum** — confundir com `n_liquid_strikes` do termo (que conta strikes de um vencimento e usa a série ATM, não a regra §6.9) ou com o número de strikes distintos. A contagem é por **série**: um strike com call e put líquidas conta 2.

**No painel** — PETR4 em 01/12/2026: **6**. ITUB4: **0** em 340 séries. O campo não é recalculado no `structure_eval`: é a leitura da linha da sessão.

## `no_executable_legs`

**O que é** — código de erro (HTTP 409) devolvido quando `liquid_only = true` e a estrutura não passa no gate: alguma perna de **opção** está fora da §6.9, ou o papel tem `n_liquid_series = 0` e a estrutura usa opção. A mensagem diz qual perna e qual motivo; `executability.legs` continua disponível no caminho sem gate.

**Erro comum** — achar que é o mesmo que "papel sem opção". Pode ser uma única perna fora da regra num papel que tem outras líquidas. E o gate é opt-in: sem `liquid_only`, a estrutura é avaliada com a flag `illiquid_leg`, não recusada.

**No painel** — ITUB4, 01/12/2026: 340 séries, 0 líquidas; estrutura com opção e `liquid_only=true` → `no_executable_legs`. Estrutura só de ação do mesmo papel não é bloqueada.

## `size_above_volume`

**O que é** — flag, por perna e no agregado, quando o financeiro pedido passa do volume financeiro da série na sessão. É proxy de capacidade: não é impacto estimado, não é preço de saída e **não bloqueia** a estrutura.

**Erro comum** — ler como "ordem impossível" ou como estimativa de quanto o preço vai andar. Um pedido acima do volume do dia pode ser executado em mais de uma sessão; o que ele não tem é a garantia de caber num pregão.

**No painel** — aparece em `executability.flags` e em `executability.legs[].flags`, sempre com o financeiro pedido e o volume ao lado. É o mesmo conceito da capacidade do motor (volume ÷ financeiro), sem virar impacto.

## P&L de posição

**O que é** — o motor puro de `derive/strategy.py` (`strategy_version = 1`): recebe a posição já resolvida (pernas com ticker, vencimento, lado, quantidade em ações) e a trilha de marcas por sessão montada de `metrics_series`, e devolve marcação diária, P&L no vencimento, métricas e custo em pontos de vol. A posição abre no fechamento da primeira sessão (o dia de entrada vale P&L 0), a marca é o fechamento, e o custo entra como **uma travessia** na entrada e uma na saída (`one_way_total_brl`), nunca o `total_brl` nas duas pontas.

**Erro comum** — ler o histórico de 2024–2026 como confirmação de regra. Ele é **descritivo**: nenhuma regra foi escolhida olhando resultado, e as baselines são posições canônicas incondicionais, não sinais. O resultado medido por fechamento tem resolução de **1,0 ponto de vol** (ADR-018): diferença menor que isso é ruído do dado.

**No painel** — não há rota, tool nem CLI do motor nesta fase: ele é biblioteca pura, provada por script. 100 PETRL44 compradas em 30/11 e marcadas em 01/12: bruto R$ 9,00, custos R$ 1,64536 + R$ 3,66192, líquido **R$ 3,69272** — a conta à mão fecha no último centavo.

## Marcação e `mark_stale`

**O que é** — `metrics_series` só tem linha em sessão **com negócio**: ausência de linha é ausência de fechamento. O motor marca a perna pela **última marca** e levanta `mark_stale`, nunca zero; o spot faz o mesmo com `spot_stale`. Depois do vencimento, a sessão marca pelo **intrínseco** no spot da última sessão ≤ vencimento (`settled_at_expiry`).

**Erro comum** — tratar sessão sem negócio como preço zero (gera perda falsa) ou interpolar um preço que não existe. `mark_stale` também não quer dizer "o preço não mudou": quer dizer "não houve fechamento; esta é a última marca conhecida". No vencimento, carregar o último fechamento em vez do intrínseco manteria valor de tempo de um contrato que não existe mais.

**No painel** — PETRA543 (K 53,19, 15/01/2027) em 30/11/2026: marca **R$ 61,00** (61¢ × 100), P&L bruto **0** e `mark_stale`; em 01/12 volta ao fechamento de 55¢. PETRW439W4, vencida em 27/11: em 30/11 marca o intrínseco **R$ 177,00**, não o último fechamento de R$ 171,00.

## Baseline

**O que é** — a posição **canônica incondicional** de uma família, a mesma em toda sessão do papel: `short_straddle` (vender o straddle ATM), `long_straddle` (comprar o mesmo par) e `covered_call` (100 ações + call ATM vendida). O strike ATM é o de `|Δ|` mais próximo de 0,5, a mesma chave do `_atm_row`; no straddle, o strike onde as duas pernas ficam mais perto de ±0,5. A baseline é o denominador contra o qual uma heurística se compara depois.

**Erro comum** — ler a baseline como regra ou como recomendação, ou comparar uma heurística com a taxa-base errada. Ela não escolhe entrada, não ordena e não pontua; e a ausência de par ATM é `ValueError` (dado ausente), não motivo para escolher outro strike.

**No painel** — PETR4 em 01/12/2026, vencimento 18/12: ATM **K 42,41**, `PETRL447` (Δ 0,486073) + `PETRX447` (Δ −0,513106); as três famílias saem com esse strike. A capacidade do straddle vendido é **9.679,55×**, limitada por `PETRX447`.

## Break-even de custo em vol points

**O que é** — quantos **pontos de volatilidade implícita** o custo de ida e volta consome: `custo / |vega da posição|`, com o vega em R$ por ação por ponto e `qty` em ações. É a distância que a IV precisa andar para o custo ser pago; o sinal do vega não muda a magnitude.

**Erro comum** — comparar com o custo em % do prêmio (são unidades diferentes) ou ler o número como direção. Ele mede distância, não para onde a vol vai. Sem custo, sem vega ou com vega zero, o campo é `null` com `no_cost`, `no_vega` ou `vega_zero` — nunca divisão silenciosa.

**No painel** — PETR4 em 01/12/2026: put caixa custa R$ 12,26864 e o vega da posição é −R$ 3,450307 por ponto → **3,5558 pontos**. Straddle: R$ 49,04144 / R$ 7,368911 → **6,6552 pontos**. A conta à mão bate na última casa.

# Nível 6 — leitura da decisão (F17)

Esta parte descreve o que a F17 acrescentou para responder, numa leitura, **o que olhar amanhã**: filtros do `screen`, fluxo e posição em aberto por série, vencimentos reais, a leitura da vol realizada com o dia de choque ainda na janela, percentis de skew, o movimento que a estrutura a termo atribui a um evento, o que mudou desde a sessão anterior e o `brief`. Tudo é **descritivo** (ADR-023/024): nenhum campo é sinal, alvo, probabilidade ou nota, e a ordem do `screen` só aceita chave neutra. Os campos `_brl` são reais, `_pct` são porcento (0–100, não fração), `_pts` são pontos de volatilidade e `_qty` é contagem na unidade do ativo-objeto. Ausência é sempre `null` com flag nomeada, nunca zero.

## Filtro `has_options`

**O que é** — parâmetro do `screen` (HTTP e MCP). `true` devolve só as linhas com `n_expiries > 0` (papel com opção na sessão), `false` só as com `n_expiries = 0`, e vazio (`null`) devolve todas. O filtro roda **antes** da paginação: `meta.total` é o total filtrado, e `summary` continua sendo do universo inteiro (com `summary.filter` registrando o que foi aplicado).

**Erro comum** — ler "tem opções" como "tem opção líquida". O filtro conta vencimentos na grade, não liquidez; para liquidez use `min_liquid_series`. Também não é recorte do universo: o papel sem opção continua no universo, só some desta página.

**No painel** — em 02/12/2026, `has_options=true&min_liquid_series=1` devolve **29** papéis; `summary.filter = {has_options: true, min_liquid_series: 1, sort: "n_liquid_series", matched: 29}`.

## Filtro `min_liquid_series`

**O que é** — parâmetro do `screen`: só linhas com `n_liquid_series ≥` o valor (inteiro ≥ 0, default 0 = sem corte). `n_liquid_series` conta **séries** com `is_liquid` (regra da §6.9), não strikes distintos.

**Erro comum** — comparar a soma dos papéis filtrados com o `is_liquid` do `coverage` como se fossem a mesma conta. O `coverage` conta toda série líquida do arquivo da sessão; o `screen` só conta as de papéis que têm linha no `metrics_underlying` do dia. A diferença, quando existe, são séries líquidas de ativo-objeto fora desse conjunto.

**No painel** — 02/12/2026: **29** papéis, soma de `n_liquid_series` **93**, igual ao `is_liquid` do `coverage` (**93**). Em 01/12/2026: **23** papéis, soma **92**.

## Ordem `sort`

**O que é** — parâmetro do `screen`: `ticker` (default, alfabético) ou `n_liquid_series`. Com `n_liquid_series` a ordem é decrescente, com desempate por `n_expiries` decrescente, `n_series` decrescente e `underlying` crescente — a mesma do bloco de liquidez da tela Hoje. Só chave neutra: não existe ordem por IV, VRP ou percentil.

**Erro comum** — ler a posição na lista como nota. Estar primeiro quer dizer "tem mais séries com negócio e book utilizável hoje", não "é melhor". A ordem é por contagem de liquidez, e a mesma contagem pode mudar de um dia para o outro.

**No painel** — 02/12/2026: BOVA11 (19), VALE3 (14), MGLU3 (14), PETR4 (7), CSNA3 (4), BBDC4 (3). VALE3 e MGLU3 empatam em `n_liquid_series` e são separados por `n_expiries`.

## Recorte de colunas `fields`

**O que é** — parâmetro do `screen`: lista de nomes de coluna separados por vírgula que reduz o tamanho de cada linha. `underlying`, `status`, `exclusion` e `flags` vêm sempre. Nome desconhecido devolve `400 bad_request` com a lista válida.

**Erro comum** — usar `fields` para "esconder" flag: ela não some. O recorte não muda valor nenhum e não é filtro de linhas.

**No painel** — `fields=underlying,n_liquid_series` devolve por linha `underlying`, `status`, `exclusion`, `n_liquid_series` e `flags`.

## Blocos opcionais `include`

**O que é** — parâmetro do `screen`: lista de `fronts`, `vol_clean`, `skew_pct` e `changes`. Cada nome acrescenta o bloco correspondente a **cada linha da página**; sem `include` a linha sai exatamente como antes. O cálculo é feito em lote na leitura, nada é gravado.

**Erro comum** — pedir os quatro blocos para o universo inteiro de uma vez. A página tem teto de 60 linhas, e os blocos custam leitura de `metrics_series`/`metrics_term`; filtre com `has_options`/`min_liquid_series` antes.

**No painel** — `include=fronts,vol_clean,skew_pct` com 60 linhas leva cerca de 1 s; os mesmos blocos aparecem em `underlying.summary` do papel.

## Volume financeiro da série (`volume_brl`)

**O que é** — volume financeiro da série na sessão, em reais: `volume` do COTAHIST dividido por 100 (a fonte guarda centavos, com o `FATCOT` já aplicado). Vem em `chain` e `series`; a linha de maior volume do ticker no dia é a usada.

**Erro comum** — reconstituir por `quantidade × preço médio` ou dividir pelo fator de cotação de novo: o `volume` é a fonte da verdade e reaplicar o fator erra 100× nas séries de FATCOT 100. Série sem negócio na sessão traz `null` com `no_trade`, não zero.

**No painel** — PETRL436 em 01/12/2026: **R$ 1.366.880,00**; PETRL44: **R$ 2.975.064,00**.

## Negócios da sessão (`trades`)

**O que é** — número de negócios da série na sessão (campo `trades` do COTAHIST). Sem negócio: `null` + `no_trade`. Acima de 100 mil pode estar truncado: a referência sem truncamento é `trades_full` (F18.3).

**Erro comum** — comparar com outra fonte em série muito negociada: o campo da B3 tem 5 dígitos e, acima de 99.999, **perde o dígito dos cem mil** (B3SA3 em 27/11/2026: 113.724 negócios gravados como 13.698). Um número baixo pode ser um número truncado, e o valor não mostra isso.

**No painel** — PETRL436 em 01/12/2026: **423** negócios; PETRL44: **836**.

## Negócios sem truncamento (`trades_full`)

**O que é** — `Quantidade de negócios` da tabela `ConsolidatedTradesEquities` do BDI ("Resumo de ações"), por instrumento e sessão, na tabela `trades_bdi` (F18.3, `source = bdi_consolidated`). A fonte cobre **D-21** e é acumulada pelo `prepare`: o histórico anterior à primeira carga não existe e não é reconstruído. `trades_full = null` + `trades_full_unavailable` quando a sessão não tem linha; `trades` (COTAHIST) continua no campo dele e `trades_5d` continua somando `trades`, sem misturar fontes.

**Erro comum** — usar `trades_full` como se fosse a mesma contagem do COTAHIST em todos os casos. Em opção as duas batem; no papel à vista o BDI soma mercados (PETR4 em 27/11/2026: **93.549** × 93.525 do `010`). E ler `trades_full` de sessão sem linha como zero: é `null` com flag.

**No painel** — B3SA3 em 27/11/2026: **113.724** no BDI contra 13.698 no COTAHIST; BOVA11 **120.834** contra 20.793; PETRL44 **829** (igual nos dois).

## Negócios truncados (`trades_truncated`)

**O que é** — flag de `trades` que agora tem prova: liga quando **`trades_full` existe**, é **≥ 100.000** e **`trades ≠ trades_full`** (contrato F18 §3.2). Sem `trades_full` a flag **não é calculável** — aí a sessão leva `trades_full_unavailable` e um `trades` baixo pode estar truncado sem aviso.

**Erro comum** — tratar `trades` sem a flag como exato em série muito negociada, ou usá-lo para comparar liquidez entre séries muito ativas. Prefira `volume_brl`, que não trunca. A regra antiga (`trades = 99999`) nunca disparava: o campo não satura em 99.999, ele perde o dígito dos cem mil.

**No painel** — mesma limitação do papel à vista (B3SA3 em 27/11/2026 grava 13.698 negócios contra 113.724 do BDI).

## Negócios em 5 sessões (`trades_5d`)

**O que é** — soma de `trades` do ticker nas 5 sessões do lake que terminam na sessão (a mesma janela da regra de série líquida da §6.9). Sessão sem linha conta zero: é contagem real, por isso o campo nunca é `null`. Soma **só** `trades` do COTAHIST — `trades_full` não entra (fontes não se misturam).

**Erro comum** — ler zero como "dado ausente". Zero quer dizer que a série não negociou nas 5 sessões; o preço de fechamento que sobra pode ser antigo (`mark_stale` nas estruturas).

**No painel** — PETRL436 em 01/12/2026: **1.892**; PETRL44: **3.644**.

## Posição em aberto da série (`oi_qty`)

**O que é** — `total_qty` da série no arquivo de posições em aberto da própria sessão. A unidade é a do **ativo-objeto (ações)**, não contratos: 100 ações por contrato, mas a conversão é de quem consome. Série sem linha de OI na sessão: `null` + `oi_unavailable`; **OI de outra data nunca é usado no lugar**.

**Erro comum** — ler como contratos ou preencher com o dia anterior. O BDI costuma publicar o OI **depois** do `prepare` da noite, então a sessão mais recente pode ter o campo nulo e preenchê-lo depois.

**No painel** — PETRL436 em 01/12/2026: **827.300** ações; PETRL44: **2.266.000**. Em 02/12/2026 o OI ainda não estava publicado e o campo sai `null` com `oi_unavailable`.

## Data do OI (`oi_refdate`)

**O que é** — a data da posição em aberto usada em `oi_qty`; por regra é sempre a própria sessão. Vem `null` junto com `oi_qty`.

**Erro comum** — esperar uma data diferente da sessão. Ela existe para o consumidor conferir que o OI é do mesmo dia da cotação, não para indicar defasagem.

**No painel** — PETRL436 em 01/12/2026: `oi_refdate = 2026-12-01`.

## Variação de OI em 1 e 5 sessões (`oi_change_1d_qty`, `oi_change_5d_qty`)

**O que é** — `oi_qty` da sessão menos o da sessão anterior do lake (`oi_change_1d_qty`) ou o de 5 sessões antes (`oi_change_5d_qty`), em ações. Faltando qualquer dos dois lados: `null` + `oi_change_unavailable`.

**Erro comum** — ler o sinal como direção do mercado. Aumento de OI é posição aberta a mais, sem dizer quem comprou ou vendeu; queda pode ser encerramento ou exercício. É contagem, não leitura de intenção.

**No painel** — PETRL436 em 01/12/2026: **+75.600** em 1 sessão e **+247.500** em 5; PETRL44: **+656.900** e **−461.700**.

## Ausência de OI (`oi_unavailable`, `oi_change_unavailable`)

**O que é** — `oi_unavailable`: a série (ou o papel) não tem posição em aberto publicada na sessão. `oi_change_unavailable`: falta o OI de um dos dois dias da diferença. Os campos derivados saem `null`, nunca zero. Na `chain` e na `series` essas flags (e `no_trade`, `trades_truncated`, `trades_full_unavailable`, `corporate_actions_unavailable`) ficam em `flow_flags`; `flags` guarda só o que já existia.

**Erro comum** — concluir "sem posição em aberto". É falta de **publicação** ou de linha, não ausência de contratos; a sessão pode ser completada depois que o BDI publica — desde a F18.2 (ADR-105) o próprio `prepare-watch` sonda a página 1 da tabela do BDI a cada ciclo e, quando o dia aparece (`pageCount > 0`), importa o OI e roda `metrics --date` uma vez. O `health` mostra a sessão na fila em `oi_pending_session` e o status do capítulo do BDI em `oi_bdi_status` (informativo: o status é por capítulo e `Republished` com errata não quer dizer que falta dado; a prova é a página 1).

**No painel** — em 02/12/2026 o `brief` marca `oi_available = false` e a variação de OI do papel sai `null` com `oi_unavailable`; com `date=2026-12-01` o mesmo campo tem valor.

## Sem negócio (`no_trade`)

**O que é** — flag de campo de fluxo (`volume_brl`, `trades`) quando a série não tem linha de negócio na sessão. O campo sai `null`; é diferente de `trades_5d = 0`, que é contagem.

**Erro comum** — tratar como "volume zero". Não houve fechamento, então não há volume a mostrar.

**No painel** — a grade de `metrics_series` só tem linha em sessão com negócio, então a flag é rara na `chain`; ela existe para o caso em que a linha da métrica não casa com uma linha de negócio do COTAHIST.

## Data ex antes do vencimento (`ex_div_before_expiry`)

**O que é** — `true` quando há provento **em dinheiro declarado** do ativo-objeto com data ex entre a sessão (exclusive) e o vencimento da série (inclusive) e já publicado até a sessão — sem olhar o futuro. `false` quando não há; `null` + `corporate_actions_unavailable` quando a tabela de proventos não existe.

**Erro comum** — tratar como provento que ainda vai ser anunciado. Só entra o que já foi declarado; um provento ainda não anunciado não aparece. E a call americana ou a europeia sofre o efeito no strike de forma diferente: o campo avisa, não corrige preço.

**No painel** — em 01/12/2026, PETR4, VALE3, BBAS3 e ITUB4 não têm provento declarado antes de 18/12: todas as séries do vencimento saem `false`.

## Valor do provento antes do vencimento (`ex_div_amount_brl`)

**O que é** — soma de `amount_brl` dos proventos que acendem `ex_div_before_expiry`, em reais por ação. É o **bruto declarado** (JCP bruto): a soma fica cerca de 0,4% acima do que o ajuste do strike deduz. Só existe quando `ex_div_before_expiry = true`; senão é `null`.

**Erro comum** — subtrair do strike ou do forward como valor líquido. É informação de contexto para ler a série, não parâmetro de modelo.

**No painel** — quando o campo é `true`, o valor aparece ao lado da flag; hoje nenhuma série de PETR4 tem provento declarado no horizonte.

## Provento não disponível (`corporate_actions_unavailable`)

**O que é** — flag que acompanha `ex_div_before_expiry = null` quando a tabela `corporate_actions` não existe no lake.

**Erro comum** — ler `null` como "não há provento". É "não foi possível saber"; `false` é que diz "não há".

**No painel** — só aparece em lake incompleto; o lake atual tem a tabela.

## Vencimentos reais mais próximos (`fronts`)

**O que é** — bloco com o **primeiro vencimento semanal** e o **primeiro mensal** que têm IV ATM, lidos do mesmo termo do papel (nada é recalculado): `maturity`, `du` (dias úteis), `iv_atm_pct`, `atm_ticker`, `exp_move_1s`, `n_liquid_strikes` e `flags`. Um vencimento é semanal quando a maioria das séries tem ticker com marcador `W` + dígito depois de dígito; senão é mensal. Vem em `underlying.summary` e no `screen` com `include=fronts`.

**Erro comum** — comparar `iv_atm_30d` (interpolada a 30 dias) com a IV do vencimento mais próximo, que pode ter 2 ou 8 dias úteis. Também não indica liquidez: `n_liquid_strikes = 0` quer dizer que o ATM veio de série sem book utilizável.

**No painel** — PETR4 em 01/12/2026: semanal **11/12 (35,465998)**, mensal **18/12 (33,461781)**; o semanal de 04/12 está em `skipped`.

## Vencimentos pulados (`skipped`)

**O que é** — lista dentro de `fronts` com cada vencimento **anterior** ao escolhido, do mesmo tipo, que ficou sem IV: `maturity`, `kind` (`weekly` ou `monthly`) e `reason`, a primeira flag do termo (por exemplo `forward_outlier`) ou `no_iv`. O vencimento do próprio dia entra com `iv_expired`. Nenhum vencimento é pulado em silêncio.

**Erro comum** — ler "pulado" como "sem opção": o vencimento existe e tem série, só não tem IV confiável naquela sessão.

**No painel** — PETR4 em 01/12/2026: 04/12 semanal, motivo `forward_outlier` (o forward por paridade foi recusado pela trava de carry).

## Leitura limpa da vol realizada (`vol_clean`, `shock_date`)

**O que é** — bloco que acompanha a vol realizada quando um único pregão pesa muito na janela: `vrp_rv20_pts`, `shock_date`, `exits_on` e `flags`. Nunca exclui o dia do choque do cálculo (ADR-034): ele apenas anuncia **quando** o dia deixa de afetar cada janela.

**Erro comum** — ler como "vol realizada sem o choque". O número da rv continua com o dia dentro; o bloco diz em que sessão isso muda.

**No painel** — em 02/12/2026 o choque de 26/10/2026 já saiu da janela de 20 pregões, ainda está na de 30 (sai em 08/12/2026) e na de 60 (sai em 25/01/2027).

## Prêmio contra a rv de 20 pregões (`vrp_rv20_pts`)

**O que é** — `iv_atm_30d − rv20`, em pontos de volatilidade; `null` se faltar um dos dois. É o prêmio lido com uma janela mais curta que a de 30 pregões, que ainda carrega o choque de 26/10 na maior parte dos papéis.

**Erro comum** — usar como substituto do VRP: é outra janela, com outro prazo. Não é sinal (o sinal de VRP foi testado e não passou, ADR-023).

**No painel** — BOVA11 em 02/12/2026: **−1,416397** ponto, contra **−36,72** do VRP de 30 pregões.

## Saída do choque da janela (`exits_on`)

**O que é** — objeto `{rv20, rv30, rv60}` com a **sessão** em que o pregão de choque (`shock_date`) deixa de afetar a rv de cada janela `W`: a posição do dia do choque no calendário mais `W − 1`, mais 1 sessão por data ex dentro da janela (o código conta barras sem ex-dividendo). Sessões depois da última do lake usam o calendário estendido (dia útil menos feriado). `null` quando a data já passou.

**Erro comum** — tratar como a data em que a vol vai cair. É apenas contagem de calendário; a rv da sessão da saída pode ser alta por outras razões.

**No painel** — BOVA11 em 02/12/2026: `rv20` **null** (já saiu), `rv30` **2026-12-08**, `rv60` **2027-01-25**.

## Choque fora da janela (`shock_outside_window`)

**O que é** — flag de `vol_clean` quando o dia de choque já saiu da janela de pelo menos uma das rvs: o `exits_on` dessa janela é `null`.

**Erro comum** — ler como "papel sem choque". O choque existiu; só não afeta mais aquela janela.

**No painel** — BOVA11 em 02/12/2026: a flag aparece porque o choque de 26/10 já saiu da janela de 20 pregões.

## Janela com pregões faltando (`rv_window_gaps`)

**O que é** — flag de `vol_clean` quando o papel não negociou em alguma sessão entre `shock_date` e a sessão atual: a contagem por calendário vira **estimativa** da saída.

**Erro comum** — achar que o `exits_on` é exato nesse caso. A rv usa barras do papel; sessões sem barra deslocam o dia em que o choque sai.

**No painel** — aparece em papéis menos negociados; os papéis líquidos quase não têm lacunas.

## Calendário estendido (`calendar_extended`)

**O que é** — flag de `vol_clean` quando algum `exits_on` cai depois da última sessão do lake: a data vem de "dia útil menos feriado", não do arquivo da B3, e pode errar por feriado ainda não confirmado.

**Erro comum** — tratar como data certa. É a melhor contagem possível com o calendário conhecido.

**No painel** — BOVA11 em 02/12/2026: `rv30` e `rv60` saem depois de 02/12, por isso a flag.

## Percentil de skew (`skew_pct`)

**O que é** — bloco com o percentil de hoje do `rr25`, da borboleta (`bfly25`) e da inclinação a termo (`ts_slope_30_90`) contra o histórico do mesmo papel, mais `n_obs_*` e `flags`. Mesma definição do percentil da IV: valores não nulos do papel no modelo corrente dentro das últimas 252 sessões do lake, inclusive hoje. A partir do modelo 10 a amostra de `rr25`/`bfly25` pode misturar vencimentos (F18.5); `skew_maturity` diz qual vencimento produziu cada valor e permite filtrar.

**Erro comum** — comparar com o percentil da IV como se tivessem a mesma amostra, ou supor que todos os valores vieram do mesmo vencimento. A IV tem quase todas as 252 observações; `rr25` e `bfly25` têm dezenas, e o `n_obs` mostra quantas.

**No painel** — PETR4 em 01/12/2026: `rr25_pct_252` 39,47 (76 obs.), `bfly25_pct_252` 82,89 (76), `ts_slope_pct_252` 50,8 (250). Em 02/12/2026 o `rr25` de PETR4 é nulo e os dois primeiros saem `null` sem flag.

## Percentil de risk reversal (`rr25_pct_252`)

**O que é** — `100 × #(valores ≤ hoje) / n` sobre os `rr25` não nulos do papel nas últimas 252 sessões do lake. Exige **pelo menos 60** valores; com menos, `null` + `warmup_short`. Hoje nulo: `null`.

**Erro comum** — ler como probabilidade de a assimetria subir ou cair. É a posição de hoje na própria distribuição passada.

**No painel** — PETR4 em 01/12/2026: **39,47** com 76 observações; VALE3: **12,12** (66).

## Percentil de borboleta (`bfly25_pct_252`)

**O que é** — o mesmo percentil, para o `bfly25` (curvatura do sorriso a 25Δ). Mesmo piso de 60 valores.

**Erro comum** — ler como julgamento de preço do sorriso. É a posição histórica da curvatura, nada além.

**No painel** — PETR4 em 01/12/2026: **82,89** com 76 observações; VALE3: **81,82** (66).

## Percentil da inclinação a termo (`ts_slope_pct_252`)

**O que é** — o mesmo percentil, para `ts_slope_30_90` (IV a 90 dias menos a de 30). Costuma ter quase as 252 observações.

**Erro comum** — confundir inclinação positiva com "mercado calmo": é o formato do termo, não o nível.

**No painel** — PETR4 em 01/12/2026: **50,8** com 250 observações; em 02/12/2026, BOVA11 **33,73** com 252.

## Observações do percentil (`n_obs_rr25`, `n_obs_bfly25`, `n_obs_ts_slope`)

**O que é** — quantidade de valores não nulos usados em cada percentil de skew. O piso é 60; com menos, o percentil sai `null` com `warmup_short`.

**Erro comum** — ignorar o `n`. 76 observações (PETR4) já dão número, mas com amostra pequena perto do piso; e `n_obs` alto não garante valor, porque o `rr25` de hoje também precisa existir (BOVA11 tem 58 observações e `rr25` nulo hoje: percentil `null` sem flag).

**No painel** — ALOS3 em 02/12/2026: `n_obs_rr25 = 38`, `rr25_pct_252 = null` com `warmup_short`; RENT3: `n_obs_ts_slope = 53`, percentil `null`.

## Amostra curta de percentil (`warmup_short`)

**O que é** — flag do percentil quando há menos de 60 valores na janela de 252 sessões. O campo sai `null`.

**Erro comum** — preencher com percentil de janela menor. O piso existe para o número não parecer mais firme do que é. Hoje nulo não acende a flag: o campo de origem já é nulo.

**No painel** — ALOS3 em 02/12/2026 (38 observações de `rr25` e `bfly25`, 45 de `ts_slope`); RENT3 (53 de `ts_slope`).

## Movimento implícito até o evento (`event_moves`)

**O que é** — seção do `context` (e resumo no `brief`) com um item por evento de Copom, FOMC, IPCA e resultado dentro do horizonte. Para cada um: a sessão de efeito, o par de vencimentos que o cerca (`maturity_1`, `maturity_2`), o terceiro vencimento da vol de base (`maturity_3`), as IVs, a vol a termo do intervalo do evento (`fwd_vol_pct`), a vol de base (`base_vol_pct`), o `implied_move_pct` e o realizado nas últimas ocorrências (`past`). Tudo calculado na leitura, nada gravado. `iv1_pct`/`iv2_pct`/a vol de base usam a IV ATM por vencimento de `derive/atm.py` (ADR-114), a mesma do termo e da IV ATM 30d; a conta é um helper único (`derive/event_move.py`) compartilhado com `earnings_implied`. Vencimento sem ATM (grade rala, sem forward) não entra como `T1`/`T2`/`T3`, então `no_event_bracket` e `no_base_interval` ficam mais frequentes do que quando a IV era a da série de |Δ|≈0,5.

**Erro comum** — tratar como o movimento que vai acontecer. É o que a estrutura a termo **atribui** ao evento acima de um intervalo sem evento; o mercado pode andar mais, menos ou em outro dia. Eventos que caem no mesmo par de vencimentos repetem o mesmo número (`shared_bracket`, com `shared_with` listando os outros): o excesso é do par inteiro, não de cada evento.

**No painel** — Copom de 09/12/2026 em VALE3 e PETR4 (sessão de efeito 10/12): a estrutura a termo não atribui excesso (`no_excess_variance`).

## Sessão de efeito (`effect_session`)

**O que é** — a sessão em que o evento aparece no preço: IPCA e FOMC na própria data; Copom e resultado na sessão seguinte (a decisão sai depois do fechamento; a hora do balanço não vem da CVM, por isso `timing_assumed`). O calendário é o do lake e, à frente dele, dia útil menos feriado.

**Erro comum** — usar a data do evento. Para o Copom de 09/12/2026 a sessão de efeito é **10/12/2026**.

**No painel** — `events[].effect_session`.

## Vol a termo do intervalo do evento (`fwd_vol_pct`)

**O que é** — `100 × √(w / (t2 − t1))`, com `w = σ2²·t2 − σ1²·t1` (σ em fração, `t` em anos de 252): a volatilidade média a termo entre o último vencimento com IV **antes** da sessão de efeito e o primeiro **depois**. Em % a.a.

**Erro comum** — comparar com a IV ATM de 30 dias. É vol a termo de um intervalo curto, que pode ser menor que a de qualquer um dos dois vencimentos.

**No painel** — PETR4, Copom de 09/12/2026: **30,454370**; VALE3: **29,901534**.

## Vol de base (`base_vol_pct`)

**O que é** — vol a termo do intervalo **seguinte** `(T2, T3]`, `σ_base² = (σ3²·t3 − σ2²·t2) / (t3 − t2)`, em % a.a.: a referência de "intervalo sem evento" contra a qual se mede o excesso. Só vale se nenhum evento da lista cair nesse intervalo.

**Erro comum** — achar que é a vol esperada do papel. É a vol a termo do trecho seguinte do mesmo termo, com a mesma limitação de dado.

**No painel** — PETR4, Copom de 09/12/2026: **33,007816**; VALE3: **29,954198**.

## Vols dos vencimentos do par (`iv1_pct`, `iv2_pct`)

**O que é** — a IV ATM, em % a.a., do último vencimento com IV antes da sessão de efeito (`iv1_pct`, de `maturity_1`) e do primeiro depois (`iv2_pct`, de `maturity_2`); são as entradas de `fwd_vol_pct`. Ficam de fora do resumo do `brief`.

**Erro comum** — ler a diferença `iv2_pct − iv1_pct` como o prêmio do evento. A vol a termo do intervalo (`fwd_vol_pct`) pesa cada IV pelo prazo; só a diferença simples engana quando os prazos são distintos.

**No painel** — PETR4, Copom de 09/12/2026 (02/12/2026): `iv1_pct` **33,418497** (04/12) e `iv2_pct` **31,329893** (11/12) — termo invertido, e por isso sem excesso.

## Terceiro vencimento (`maturity_3`)

**O que é** — o vencimento `T3` usado para a vol de base: o próximo com IV depois de `T2`. Sem `T3`, `base_vol_pct` e `implied_move_pct` saem `null` com `no_base_interval`.

**Erro comum** — esperar que seja o mensal. É o próximo vencimento **com IV**, semanal ou mensal.

**No painel** — Copom de 09/12/2026: `maturity_1` 04/12, `maturity_2` 11/12, `maturity_3` 18/12 (VALE3 e PETR4).

## Movimento implícito do evento (`implied_move_pct`)

**O que é** — `100 × √x`, com `x = w − σ_base²·(t2 − t1)`, quando `x > 0`: o movimento de **1 desvio** que a estrutura a termo atribui ao evento acima da vol de um intervalo sem evento. Em pontos percentuais do preço. Não é previsão nem probabilidade.

**Erro comum** — ler como alvo, faixa garantida ou chance de movimento. E ler `null` como "sem risco": sem excesso positivo no termo (`no_excess_variance`), o campo é `null`, o que quer dizer "a estrutura a termo não separa o evento do resto".

**No painel** — BOVA11, Copom/FOMC/IPCA no horizonte de 02/12/2026: **1,117%**. VALE3 e PETR4 no Copom de 09/12 saem `null`, com termo invertido.

## Realizado nas ocorrências anteriores (`past`, `move_pct`, `past_median_pct`, `n_past`)

**O que é** — `past` é a lista das ocorrências (`date` e `move_pct`, o movimento realizado do dia); `past_median_pct` é a mediana de `|ln(C_e / C_{e−1})|` em pontos percentuais, com fechamento **ajustado**, nas até 8 ocorrências anteriores do mesmo tipo (resultado: datas da CVM; macro: datas passadas do calendário), e quantas foram usadas (`n_past`). Com `n_past < 3`, flag `few_occurrences`.

**Erro comum** — comparar a mediana com o `implied_move_pct` como se fosse uma verificação do implícito. São amostras distintas e a mediana de poucas ocorrências é frágil.

**No painel** — Copom de 09/12/2026 em VALE3 e PETR4: `n_past = 0`, `past_median_pct = null`, `few_occurrences` (o calendário só tem datas futuras).

## Sem par de vencimentos (`no_event_bracket`)

**O que é** — flag de `event_moves` quando não há vencimento com IV antes da sessão de efeito **e** outro depois. Os campos de vol a termo e o movimento saem `null`.

**Erro comum** — ler como erro do papel. Só quer dizer que o termo do papel não tem dois vencimentos com IV em volta da data.

**No painel** — no `brief` de 02/12/2026, 54 dos eventos (de 87 em 29 papéis) saem `no_event_bracket`.

## Sem intervalo de base e sem excesso (`no_base_interval`, `no_excess_variance`)

**O que é** — `no_base_interval`: não há `T3` com IV, ou outro evento da lista cai em `(T2, T3]`, ou a vol de base ao quadrado é ≤ 0. `no_excess_variance`: `x ≤ 0`, isto é, a vol a termo do evento não passa da vol de base. Nos dois, `implied_move_pct = null`.

**Erro comum** — forçar um número. Sem intervalo de base limpo, ou com termo invertido, o implícito não é separável.

**No painel** — Copom de 09/12/2026: `x` = −6,25e−6 (VALE3) e −3,2152e−4 (PETR4) → `no_excess_variance`.

## Poucas ocorrências e horário suposto (`few_occurrences`, `timing_assumed`)

**O que é** — `few_occurrences`: menos de 3 ocorrências passadas do mesmo tipo (`n_past < 3`). `timing_assumed`: o evento é resultado e a hora de divulgação não vem da CVM; a sessão de efeito é suposta como a seguinte.

**Erro comum** — tratar a mediana de 1 ou 2 ocorrências como padrão do papel, ou o horário suposto como fato.

**No painel** — resultados trazem `timing_assumed`; macro traz `few_occurrences` enquanto o calendário não acumula passado.

## Calendário macro por tipo (`by_kind`, `covered_until`)

**O que é** — no `health` (`f15.macro_calendar`), `by_kind = {copom, fomc, ipca}`, cada um com `covered_until`: a última data do tipo na agenda. `stale` continua com a regra de 60 dias para o fim da cobertura (`valid_until`), e `next_event` é lido pela **última sessão do lake**, não pelo relógio. Desde a F18.4 a agenda mora em `<data_dir>/macro_calendar.yaml` (volume do lake; a da imagem é semente) e o `prepare-watch` a atualiza **no máximo 1× por dia** só com IPCA (IBGE) e FOMC (Fed), acrescentando data e preservando a linha existente; Copom não tem leitor automático e payroll foi cortado.

**Erro comum** — achar que a agenda mensal vence junto: o Copom pode estar coberto até 2027-12-08 enquanto o IPCA acaba em 2027-01-12. E achar que o refresh diário cobre Copom/payroll: não cobre, por fonte não medida/403.

**No painel** — 02/12/2026: Copom até **2027-12-08**, FOMC até **2027-11-17**, IPCA até **2027-01-12**; `stale = true`.

## Calendário macro vencido (`macro_calendar_expired`)

**O que é** — erro (e flag em `events_ahead`) quando `valid_until` é anterior à sessão: a agenda acabou e nenhum evento futuro aparece.

**Erro comum** — ler agenda vazia como "sem eventos". Com a flag, o que falta é a data, não o evento.

**No painel** — não ocorre em 02/12/2026 (`valid_until` 2027-01-12).

## O que mudou desde ontem (`changes` do screen)

**O que é** — bloco do `screen` com `include=changes`: a diferença de cada medida contra a sessão **anterior do lake** (`previous_session`): `iv_atm_30d_pts`, `rr25_pts`, `n_liquid_series_delta` e `oi_total_change_qty`. Lado ausente → `null` (com `oi_unavailable` para o OI).

**Erro comum** — ler a variação como tendência ou como sinal. É diferença de dois pontos do mesmo papel, e feriados e sessões sem dado mudam a "sessão anterior".

**No painel** — BOVA11 em 02/12/2026: `previous_session` 2026-12-01, `iv_atm_30d_pts` **+0,014409**, `n_liquid_series_delta` **+5**, `oi_total_change_qty` `null` (OI não publicado).

## Variação de IV e risk reversal (`iv_atm_30d_pts`, `rr25_pts`)

**O que é** — `iv_atm_30d` (ou `rr25`) da sessão menos o da sessão anterior do lake, em pontos de volatilidade. Se um dos lados é `null`, o campo é `null`. No `context`, `changes` traz o mesmo `iv_atm_30d_pts` e também `rv20_pts` (a rv de 20 pregões, não a de 30).

**Erro comum** — comparar com a variação de IV de um vencimento: é a IV ATM de 30 dias, interpolada.

**No painel** — PETR4 em 02/12/2026 no `context`: `iv_atm_30d_pts` **−0,444803** e `rv20_pts` **−2,270151**.

## Variação de séries líquidas (`n_liquid_series_delta`)

**O que é** — `n_liquid_series` da sessão menos o da sessão anterior do lake (inteiro, pode ser negativo).

**Erro comum** — ler aumento como "mais liquidez no papel". É contagem de séries que passaram na regra da §6.9 naquele fechamento; o book de fechamento oscila.

**No painel** — BOVA11 em 02/12/2026: **+5** (19 contra 14).

## Variação do OI total do papel (`oi_total_change_qty`)

**O que é** — soma de `total_qty` das opções do papel (por ISIN de séries vivas, nunca por prefixo de ticker; o mesmo mapa nos dois dias), sessão menos sessão anterior, em ações. O OI de ticker sem papel mapeado fica em `summary.oi_unmapped`. `null` + `oi_unavailable` se um dos dois dias não tem OI.

**Erro comum** — ler como fluxo comprador ou vendedor. É posição aberta a mais ou a menos.

**No painel** — PETR4 em 01/12/2026: **+41.344.000** ações; em 02/12/2026, `null` (OI não publicado).

## Resumo do dia (`brief`)

**O que é** — tool MCP e rota `GET /api/brief`: uma leitura com as seções em **ordem fixa** — `health` (sessão, cobertura, calendário macro por tipo, OI disponível), `positions` (carteira aberta), `liquid` (papéis com `n_liquid_series ≥ 1`, na ordem do `screen` por `n_liquid_series`, com `fronts`, `vol_clean`, `changes` e `event_moves`), `agenda` (eventos do universo nos próximos `horizon_sessions` pregões) e `notes` (avisos de texto fixo por flag). Mesmos números das rotas individuais.

**Erro comum** — ler a ordem dos papéis como classificação. É contagem de séries líquidas. `liquid.rows[].next_earnings` traz a data do próximo resultado e `agenda.items[]` cada evento com `date`, `kind`, `label` e `tickers` (`null` = todos). E as `notes` não são opinião: cada uma é o texto fixo de uma flag.

**No painel** — 02/12/2026: **29** papéis na seção `liquid`, cerca de 3 s e 52 KB com `horizon_sessions = 10`.

## Horizonte do `brief` (`horizon_sessions`)

**O que é** — número de pregões à frente (1 a 30, default 10) para a `agenda` e para os `event_moves` do `brief`, contado no calendário do lake e, depois dele, no calendário estendido.

**Erro comum** — usar 30 esperando mais dados sem custo: o tamanho cresce e passa de 58 KiB.

**No painel** — `horizon_sessions = 10` em 02/12/2026 → `agenda.until` **2026-12-16**.

# Nível 5 — vencimento do skew e classes (F18.5/F18.6)

## Risk reversal a 25Δ (`rr25`)

**O que é** — `IV(call 25Δ) − IV(put 25Δ)` em pontos de vol, calculado no vencimento que `skew_maturity` diz (F18.5). Exige a regra da banda: `|Δ|` entre 0,20 e 0,80, pelo menos 5 pontos na banda, 25Δ interpolado nos dois lados e strikes marcados `inconsistent` fora. Sem isso, `rr25` é `null` + `sparse_chain`, nunca extrapolado.

**Erro comum** — chamar de previsão ou comparar com o "skew 25Δ" do OBM (que é `IV(put 25Δ) − IV(put 50Δ)`). É a inclinação realizada daquele vencimento naquela sessão.

**No painel** — a coluna repete o valor gravado; antes do modelo 10 só existia quando o vencimento de hoje tinha grade suficiente.

## Vencimento do skew (`skew_maturity`, `skew_t`)

**O que é** — o vencimento usado em `rr25`/`bfly25` e seu prazo `t` em dias úteis/252, gravados no modelo 10. A regra (ADR-104 revista, S8) escolhe o vencimento de hoje (`atm.front`, ou o mais próximo de 30/252) **quando ele tem `rr25` calculável**; senão escolhe, entre os vencimentos com `rr25` calculável, o de `|t − 30/252|` mínimo (empate → menor `t`). O `bfly25` usa o ATM desse mesmo vencimento.

**Erro comum** — confundir com `front_maturity`. O vencimento da frente continua sendo o do ATM e é ele que comanda `earnings_before_expiry` e os campos `front_*`; `skew_maturity` pode ser outro sem mudar esses campos.

**No painel** — quando os vencimentos diferem, a linha ganha `skew_fallback_maturity`. O campo permite filtrar os percentis de skew por vencimento.

## Vencimento alternativo do skew (`skew_fallback_maturity`)

**O que é** — flag da linha quando `skew_maturity` não é o vencimento de hoje: o de hoje não tinha `rr25` calculável e o skew veio do vencimento mais próximo de 30/252 que tinha. `rr25`/`bfly25` continuam sendo os mesmos números da regra antiga no vencimento de hoje.

**Erro comum** — ler a flag como "dado suspeito" ou como mudança de metodologia da métrica. Ela só diz qual vencimento entrou; a cobertura cresce sem trocar os valores já existentes.

**No painel** — flag de linha, ao lado de `skew_maturity`/`skew_t`.

## Classe de sinal (`signal_class`)

**O que é** — coluna que guardava a classe do portão F1b (`premium_rich`, `premium_cheap`, `skew_anomaly`, `event_pressure`, `none`). O portão não passou (ADR-023) e a F18.6 (modelo 10) parou de calcular a classe: **toda linha nova grava `null`**. A coluna fica no schema somente para ler o histórico do modelo ≤ 9.

**Erro comum** — usar a coluna para ordenar, filtrar ou classificar papel. Não há classe nova; `b3o backtest` conta as linhas sem classe como descarte explícito em vez de inventar `none`.

**No painel** — nenhum campo, tool ou tela lê `signal_class` (ADR-024).

# Nível 7 — probabilidade neutra ao risco (F18.14)

Esta parte descreve os dois números de modelo novos da F18.14 (ADR-099). **Medida neutra ao risco, não é previsão**: ambos vêm da mesma lognormal do Black-76 já usada para preço e gregas, com insumos gravados, e nenhum dos dois ordena, filtra, pontua ou recomenda série. O sufixo `_rn` diz que é sob a medida neutra ao risco; nenhum campo leva "sinal", "nota" ou "alvo".

## Probabilidade neutra ao risco da série (`p_itm_rn`)

**O que é** — `N(d2)` para call e `N(−d2)` para put, com `d2 = (ln(F/K) − σ²t/2)/(σ√t)`, `F` o **forward gravado** em `metrics_term` do mesmo vencimento (em R$), `K` o strike da série, `σ = iv_pct/100` e `t = du/252`, todos gravados. Adimensional em `[0, 1]`; vem em `chain` e está na descrição da tool. Medida neutra ao risco, não é previsão.

**Erro comum** — ler como probabilidade real de a opção terminar dentro do dinheiro. O número usa a IV de **uma** série e ignora o resto do smile; forward de paridade rejeitado pelo pipeline continua rejeitado (não se reconstrói paridade nem se usa `S/DF` na leitura). Sem IV ou sem forward gravado o campo é `null`, com `no_iv` ou `no_forward` em `p_itm_rn_flags` — nunca zero.

**No painel** — sessão 2026-12-02: PETRL419W1 (04/12, call, com book) `F = 41,864568`, `K = 41,91`, `σ = 0,33108012`, `t = 0,007937` → `p_itm_rn = 0,479455` contra **0,4794555686** calculado à mão (|Δ| 5,7e−7); VALEX553W2 (11/12, put, com book) **0,262498** e ITUBL433 (18/12, call, sem book) **0,721137**. Prova em `data/out/f18-14-2026-12-03/`.

## Probabilidade neutra ao risco do breakeven (`p_breakeven_rn`)

**O que é** — lista com um item por breakeven do `structure_eval`: `{breakeven_brl, side, p_rn}`. `side` é `above` quando o payoff sobe ao cruzar o breakeven (a região de ganho fica acima dele) e `below` quando desce; `p_rn` é `N(±d2)` com `K = breakeven_brl`, `F` o forward **gravado** do vencimento, `t` gravado e `σ = iv_atm/100`, em que `iv_atm` é a **IV ATM do vencimento** da seção `term` (`derive/atm.py`, ADR-114; calculada na leitura, não é coluna de `metrics_term`). Medida neutra ao risco, não é previsão.

**Erro comum** — usar a IV de cada perna no lugar da IV ATM do vencimento, ou trocar o lado: a inclinação do payoff em torno da raiz, não o sinal da perna, decide se a cauda é `above` ou `below`. Sem IV ATM, forward ou prazo utilizável a lista é `null` com `no_atm_iv`, `no_forward` ou `no_forward`/`no_atm_iv` em `p_breakeven_rn_flags` (`no_atm_iv` cobre também o vencimento em que `atm.py` não dá valor: grade rala, sem forward, forward fora da faixa); se o payoff não tem inclinação única no breakeven, `side` e `p_rn` são `null` com `breakeven_side_undefined`. Nada disso entra em `flags` (o subconjunto fixo do contrato da estrutura).

**No painel** — sessão 2026-12-02, PETR4 04/12, `iv_atm = 33,364564%` e `F = 41,864568` (insumos brutos do lake: `t = 2/252`): coberta (100 PETR4 + PETRL419W1 vendida) `be 41,34 / above / 0,658861` (API); straddle PETRL419W1+PETRX419W1 `40,92 / below / 0,225752` e `42,90 / above / 0,201342` (recálculo por fora e API iguais). Straddle longo PETRL451+PETRX451, 18/12, em 03/12/2026: `iv_atm = 32,851803%`, `F = 41,476327`, `t = 11/252`; `39,15 / below / 0,209929` e `43,67 / above / 0,216165`. O `side` bate com o payoff calculado a ±1 centavo do breakeven.

## Flags da probabilidade (`p_itm_rn_flags`, `p_breakeven_rn_flags`)

**O que é** — listas próprias das duas medidas, para que nenhuma resposta antiga mude de valor quando um insumo falta. `no_iv` (série sem IV utilizável ou vencimento no fechamento), `no_forward` (sem forward gravado no vencimento), `no_atm_iv` (estrutura sem IV ATM naquele vencimento) e `breakeven_side_undefined` (payoff sem inclinação única no breakeven).

**Erro comum** — procurar essas flags em `flags` ou `flow_flags`, ou tratar `null` como zero. `p_itm_rn` e `p_breakeven_rn` não entram na lista de `sort` do `screen` (contrato F18 §6.1).

**No painel** — na sessão 2026-12-02, PETRX444W1 sai `null` com `no_iv`; ITUBX384W1 (04/12) sai `null` com `no_forward`+`no_iv` na `chain` e `no_atm_iv`+`no_forward` na estrutura. Não existe série **com IV** em vencimento sem forward nessa sessão (0 no lake), então o caso `no_forward` não aparece isolado.

# Nível 8 — funil, filtros e histórico (F19)

Esta parte descreve a ficha de entrada (F19.1–F19.3), os filtros salvos (F19.4–F19.6), o
histórico condicional (F19.7–F19.9) e as faixas/IV relativa (F19.11–F19.13). Nenhum campo
escolhe série, dá nota ou prevê: a ficha mostra o que o preço e o modelo dizem de **cada**
série da sessão, e quem filtra e ordena é o dono. Toda ausência é `null` com flag — nunca zero.

## Preço de entrada da ficha

**O que é** — o preço da perna na ponta em que você entraria: `ask` quando a ficha é pedida
como comprada (`direction=bought`, o padrão) e `bid` quando é vendida (`direction=sold`). É
**R$ por ação**. Não existe book dos dois lados em quase toda a grade de fechamento da B3;
quando falta o lado, o preço cai para o `close` da sessão e a linha leva `entry_from_close`
(booleano) e a flag `entry_from_close`.

**Erro comum** — usar o `close` como se fosse preço executável: o fechamento não é oferta, e
`ask` de série ilíquida pode estar muito acima dele. Também erra quem soma o custo ao preço
"para ver o total": o custo tem campo próprio (`roundtrip_cost_pct`) e o preço é só a perna.

**No painel** — sessão 2026-12-03, `ABEVB159` (call, 19/02/2027): `ask` R$ 0,90, com book dos
dois lados (`entry_from_close = false`). A mesma ficha pedida como vendida usa o `bid` da
mesma série. `AZZAA140` (15/01/2027) não tem `ask` e sai com R$ 1,29 + `entry_from_close =
true`.

## Breakeven da série

**O que é** — o preço do papel no vencimento em que o P&L da perna isolada zera, com o preço
de entrada já pago. Depende do **lado da opção**, não da direção da operação: **call → `K +
preço de entrada`**; **put → `K − preço de entrada`**. Comprado e vendido no mesmo strike dão o
mesmo breakeven; o que muda é o sinal do P&L em torno dele.

**Erro comum** — trocar a fórmula do put (`K + P`) ou achar que "vendido" inverte o breakeven.
Não inverte: vender uma call de strike 15,92 por 0,90 também empata em 16,82. Outro erro é
comparar o breakeven com o **forward** em vez do spot — o número é preço de papel no
vencimento.

**No painel** — `ABEVB159`: `K = 15,92`, entrada 0,90 → **16,82**. `AZZAM142` (put,
`K = 14,28`, entrada 1,37) → **12,91** (`K − P`). Bate com o verbete "Breakeven" das
estruturas: PETR4 19/11, `K = 43,16` e prêmio 3,15 → raízes 40,01 e 46,31.

## Movimento até o breakeven

**O que é** — a distância entre o **spot** da sessão e o breakeven da série, em % do spot:
`100 × (breakeven / spot − 1)`. Positivo quando o breakeven está acima do preço atual (caso
típico de call), negativo quando está abaixo (caso típico de put).

**Erro comum** — ler o sinal como "vai subir/cair tanto": é distância, não previsão. E usar o
forward no denominador: o número é contra o preço do papel que a tela mostra.

**No painel** — `ABEVB159`: spot R$ 15,97 e breakeven R$ 16,82 → **+5,32%**. `AZZAM142` (put,
breakeven 12,91 contra spot 13,87) → **−6,92%**.

## Breakeven em sigmas

**O que é** — o movimento até o breakeven medido no **movimento esperado a 1σ do mesmo
vencimento** (`exp_move_1s` de `metrics_term`): `|movimento %| / 100 / exp_move_1s`. Diz
quantos desvios-padrão implícitos o preço precisa andar até o breakeven.

**Erro comum** — usar o 1σ de 30 dias ou de outro vencimento no lugar do 1σ **daquele**
vencimento; ou tratar σ como garantia (1σ é ~68% da lognormal, não um limite).

**No painel** — `ABEVB159`: 5,32248% ÷ 0,103319 = **0,515**. `PETRL414` (18/12): 1,618748% ÷
0,068253 = **0,237**. Sem `exp_move_1s` no vencimento o campo é `null` com `no_expected_move`.

## Theta sobre o prêmio

**O que é** — o theta da série (por **dia útil**) como % do preço de entrada:
`100 × theta_brl / preço de entrada`. Quanto do prêmio o tempo consome por dia útil, no ritmo
de hoje.

**Erro comum** — comparar com theta "por dia corrido" (o número aqui é por dia útil, 252/ano) e
usar o theta de outra série: ele muda com strike, vencimento e IV. Também erra quem acha que
um theta "grande" é bom ou ruim por si — é custo de carregar a posição.

**No painel** — `ABEVB159`: theta R$ −0,01027 e entrada R$ 0,90 → **−1,14% do prêmio por dia
útil**. `PETRL414`: −0,053997 / 2,90 → **−1,86%**.

## Elasticidade da entrada

**O que é** — quantas vezes o prêmio se move em relação ao papel, na aproximação de primeira
ordem: `delta × spot / preço de entrada`. Adimensional. Uma elasticidade de 11 significa que
1% de movimento do papel tende a mover o prêmio ~11% (para o delta de hoje).

**Erro comum** — ler como alavancagem garantida: é derivada local, muda quando o papel anda
(o delta muda) e ignora gamma/theta. E confundir com "delta em reais": delta em reais é
`delta × spot × quantidade`, outro campo.

**No painel** — `ABEVB159`: delta 0,639352 × 15,97 / 0,90 = **11,345**. `AZZAM142`: delta
−0,476? não — put ITM tem delta negativo e a elasticidade sai **−4,81** (`−0,476 × 13,87 /
1,37`), sinal que só diz o lado da perna.

## Custo de ida e volta da ficha

**O que é** — o custo de **abrir e fechar** a perna, em % do prêmio: `2 × travessia única /
(preço de entrada × 100) × 100`, com a travessia de `derive/cost.py` (spread metade, emolumentos de
negociação e liquidação, registro, corretagem declarada e slippage proxy). Sem `config.yaml` de
custos o campo é `null` com `cost_not_configured` — nunca zero.

**Erro comum** — cobrar o custo duas vezes (o campo já é **ida e volta**: `total_brl = 2 ×
one_way_total_brl`) e somar spread cheio (a travessia usa **metade** do spread de cada ponta).
Outro erro é achar que custo é taxa da B3: a corretagem e o slippage são premissas declaradas
no config, com `source` e `as_of`.

**No painel** — `ABEVB159` (entrada R$ 0,90): **12,59% do prêmio** — percentual alto porque o
prêmio é pequeno; `PETRL414` (R$ 2,90): **10,71%**. Não é juízo sobre a série: é quanto do prêmio
vai para a travessia.

## Probabilidade neutra ao risco

**O que é** — a probabilidade de a opção terminar dentro do dinheiro **sob a medida neutra ao
risco**, na mesma lognormal do Black-76 usada em preço e gregas: `N(d2)` para call, `N(−d2)`
para put, com o forward, a IV e o prazo **gravados**. Na ficha o número é `p_itm_rn` da série
(a IV da própria série); a estrutura usa a IV ATM do vencimento em `p_breakeven_rn`. As duas
fichas completas já existem neste glossário — "Probabilidade neutra ao risco da série" e
"Probabilidade neutra ao risco do breakeven"; este verbete é o atalho da ficha de entrada.

**Erro comum** — ler como probabilidade real de lucro: é neutra ao risco, usa uma única IV e
não olha o resto do smile. Sem IV ou sem forward gravado o campo é `null` com `no_iv` ou
`no_forward` em `p_itm_rn_flags`.

**No painel** — `ABEVB159` (03/12): **0,6044** (fração 0–1). `PETRL414`: **0,7744**. O valor
aparece com 4 casas e a unidade escrita ao lado para não ser confundido com percentual.

## Dias úteis até o vencimento da série

**O que é** — `round(t × 252)`, o prazo do vencimento em **dias úteis** de pregão. É a unidade
de `t` usada em IV, gregas, theta e nas interpolações do papel.

**Erro comum** — contar dias corridos (o `T` do modelo é du/252) ou usar `iv_atm_30cd` (30
dias **corridos**, comparação) como se fosse o mesmo campo. Vencimento no próprio dia tem `du
= 0` e IV `null` com `iv_expired` — a grade existe, o prazo acabou.

**No painel** — `ABEVB159` (19/02/2027): **50** du (`t = 0,198413`). `PETRL414` (18/12): **11**.

## Eventos antes do vencimento

**O que é** — a lista de eventos com data entre a sessão e o vencimento da série:
`resultado` (calendário da CVM), `copom`, `fomc`, `ipca` (agenda macro do lake) e `ex_div`
(provento declarado com data ex no intervalo). Cada item é `{date, kind, label}`. A lista é
informativa: não muda preço, IV nem breakeven.

**Erro comum** — achar que o evento "já está" na IV: a IV pode ou não conter prêmio de evento, e
o produto não decompõe isso. Outro erro é tratar a lista como escolha de vencimento — é
calendário, na ordem da data.

**No painel** — `ABEVB159` (vencimento 19/02/2027) em 03/12: **7 eventos** — Copom e Fomc em
09/12, IPCA em 11/12, IPCA em 12/01, Copom e Fomc em 27/01 e Resultado em 11/02. Fonte que
falha vira `events_unavailable`, não lista vazia.

## Posição em aberto da série

**O que é** — `oi_qty`: o total de posições em aberto da série na **unidade do ativo-objeto**
(ações), lido do arquivo de posições do BDI; `oi_change_5d_qty` é a diferença contra 5 sessões.
Não é número de contratos: quem opera sabe o tamanho do contrato.

**Erro comum** — ler como contratos (PETR tem totais múltiplos de 100 porque o contrato é de
100 ações) e tratar `null` como zero: o BDI publica depois do `prepare`, então a sessão mais
recente costuma vir `null` + `oi_unavailable`.

**No painel** — 03/12, `ABEVB159`: **1.015.500 ações** e **−26.700** em 5 sessões. Em 25/11,
`PETRL436` tinha 687.100 e `PETRX393` 1.382.000 (conferidos no CSV do BDI).

## Negócios da série

**O que é** — `trades_5d` é a soma dos negócios do COTAHIST nas 5 sessões que terminam na
sessão (0 é contagem real, não ausência); `trades_full` é o número **sem truncamento** do BDI
(`ConsolidatedTradesEquities`) para aquela sessão. O `trades` do COTAHIST tem 5 dígitos e
trunca por **módulo 100.000**, o que só importa para papel muito negociado.

**Erro comum** — usar `trades` do COTAHIST como medida de liquidez em papel muito ativo
(B3SA3 27/11: 13.698 no arquivo contra 113.724 no BDI) e tratar a ausência de `trades_full`
como zero — sem a tabela do BDI o campo é `null` com `trades_full_unavailable`.

**No painel** — 03/12, `ABEVB159`: `trades_5d = 37` e `trades_full = 7`. A série não tem
truncamento (7 < 100.000); a comparação só é usada quando `trades_full` existe.

## Filtro salvo

**O que é** — uma definição de condições guardada no PostgreSQL do journal, com `id`, `nome` e
`versao`. Salvar de novo o mesmo nome grava uma **versão nova**; a anterior não é apagada nem
editada (`archived_at` fica sempre `null`, e o registro de linhas é append-only). "Ativo" é a
última versão do nome, derivado na leitura.

**Erro comum** — esperar um botão de "editar" que sobrescreva a versão, ou tratar versão antiga
como inativa para fins de registro: ela continua avaliando e pode ter `filter_hit` na sessão.

**No painel** — 2026-12-04: `f19-b-exemplo` na **v2** (`ret_20d_pct < -15`, `rsi14 < 40`,
`n_liquid_series >= 3`), com a **v1** (`rsi14 < 35`) preservada e `active=false`; a lista ativa
tem 5 filtros e 7 versões no total.

## Definição de filtro

**O que é** — lista de condições `{field, op, value}` ligadas por **E**. `op` é `<`, `<=`, `>`,
`>=`, `=`, `between` (`[min, max]`) ou `in` (lista de 1 a 50 itens). Campo fora da lista branca
de 46 campos (grupos `screen`, `stock`, `vol_clean`, `skew_pct`, `entry_sheet`) devolve **400**
com a lista completa no `hint`. `null` nunca casa, qualquer que seja o operador.

**Erro comum** — achar que existe OU ou expressão livre (não existe na v1) e esperar que
`bad_definition` seja erro de sintaxe: é definição inválida, com o motivo no `message`. Texto
(`ticker`, `liquidity_tier`) só aceita `=` e `in`.

**No painel** — `f19-b-exemplo` v2 = `ret_20d_pct < -15` **e** `rsi14 < 40` **e**
`n_liquid_series >= 3`; `n_liquid_series` vem do `screen` e `delta`/`entry_price_brl` da ficha.
o campo de classe do portão F1b fica fora da lista de propósito.

## Nível do filtro

**O que é** — `underlying` quando todos os campos da definição são de papel; `series` quando
qualquer um é da ficha. Um filtro misto é nível `series` e só casa quando o papel **e** a série
satisfazem tudo. O nível é derivado da definição, nunca escolhido à mão.

**Erro comum** — achar que um filtro de papel devolve séries: no nível `underlying` a resposta é
uma linha por papel do `screen`; no nível `series`, uma linha por série da ficha.

**No painel** — `f19-b-liquido` (`n_liquid_series >= 2`) é `underlying` e devolveu **9 papéis**
em 03/12; `f19-b-serie` (`delta` entre 0,4 e 0,6 e `entry_price_brl > 0`) é `series` e devolveu
**391 séries** de 5.911 avaliadas.

## Acertos do filtro

**O que é** — as linhas da sessão que satisfazem **todas** as condições, calculadas na hora por
`GET /api/filters/{id}/matches`: uma linha do `screen` (nível `underlying`) ou da ficha (nível
`series`), com `filter_values` devolvendo o valor publicado de cada campo da definição. O
universo é o do `screen` da sessão, e só linhas `status="ok"` participam.

**Erro comum** — somar as linhas como se fossem um histórico (é a sessão pedida, não o
passado) e tratar a lista vazia como erro: vazia é `[]` com `no_match`, e `counts` publica o
denominador (`papers_evaluated`/`series_evaluated`).

**No painel** — 03/12, `f19-b-serie` v1: **391** séries de **5.911** avaliadas e **24** papéis
de **149**; `f19-b-liquido` v2: **9** papéis; `f19-b-tecnico`: **43**; `f19-f-ui`
(`n_liquid_series >= 2`): **140**. Nenhum desses números mede resultado.

## Acerto de filtro

**O que é** — a linha gravada pelo `prepare-watch` em `filter_hit` para cada
`(filtro, versão, sessão, papel ou série)` que satisfez o filtro na sessão avaliada. É
append-only e idempotente (`UNIQUE` + `ON CONFLICT DO NOTHING`): rodar o ciclo duas vezes não
duplica. O `brief` publica essas linhas em `filters`, com `matched` e o que é novo contra a
sessão anterior.

**Erro comum** — confundir com "acertos do filtro" (a leitura ao vivo de `matches`): o
`filter_hit` é o **registro** da sessão, e uma versão superada pode ter linha nela. Também
erra quem procurar no `filter_hit` uma taxa ou uma nota — não existe.

**No painel** — sessão 2026-12-03: **443** linhas em `filter_hit` para 4 filtros ativos
(`health.filters.hits_last_session = 443`), repetição do ciclo imprimiu **0**. O mesmo dia, o
`brief` mostrou `f19-b-serie` com `matched = 391`, igual ao `matches` ao vivo.

## Avaliação de filtros

**O que é** — a sessão em que o `prepare-watch` avaliou os filtros: `filters_evaluated_session`
no `health` e `evaluated_session` no bloco `filters` do `brief`. É a data do **registro**, não
do relógio; se o ciclo ainda não rodou, é `null` com `filters_not_evaluated`.

**Erro comum** — achar que "sessão do brief" e "sessão da avaliação" são sempre iguais: quando
o watch não roda, o brief mostra a última avaliação com a flag. E tratar `null` como "nenhum
filtro": `saved` e `hits_last_session` continuam publicados.

**No painel** — 04/12/2026: `health.filters = {evaluated_session: 2026-12-03, saved: 4,
hits_last_session: 443, flags: []}`; o `brief` do mesmo dia trouxe `filters.evaluated_session =
2026-12-03`.

## Pré-registro do filtro

**O que é** — o documento `docs/preregistro/f19-<filtro>.md` **commitado antes** da primeira
execução do histórico condicional: fixa estruturas, entrada, saída, deduplicação, amostra e o
`n` mínimo. O sha256 do arquivo viaja no JSON do histórico (`prereg.sha256`) e a ferramenta só
aceita o arquivo cujo hash bate com o pré-registro.

**Erro comum** — escrever o pré-registro depois de ver o resultado (escolher dado) ou mudar
limiar "porque quase passou". O histórico é descritivo; o pré-registro existe para que a regra
não mude depois do número.

**No painel** — `f19-exemplo`: sha256 `faf98c90…`, commit `2d7c83f` em 2026-12-04T14:42:04-03:00,
**anterior** ao primeiro run (18:10:38Z). O hash confere nas três pontas (disco, blob do git e
JSON).

## Distribuição de PNL do filtro

**O que é** — a distribuição do P&L **líquido de custo** das trilhas do filtro, por estrutura
(call ATM ~30 du, put ATM ~30 du, ação) e por amostra: `n`, mediana, p25, p75, mínimo, máximo,
em R$ por 100 ações e em % do financeiro bruto de entrada. `void` conta as trilhas que não
fecharam, por motivo.

**Erro comum** — ler a mediana como retorno esperado (é distribuição **passada**, não
previsão), ignorar o `n` (12 entradas não são 1.000) e transformar em taxa de êxito — não há
contagem de positivos. `n_below_min` é aviso de amostra curta, não corte.

**No painel** — `f19-exemplo` v1: 2026 call **n 12 · mediana −47,12** (p25 −79,37, p75
−16,52); put n 16 · −32,31; ação n 32 · −2,65. 2024-2025 call **n 14 · −21,95**; ação n 25 ·
**+12,97**. Valores em `data/out/filter-history-…json`.

## Base incondicional

**O que é** — as **mesmas estruturas**, em **todas** as sessões dos **mesmos papéis**, sem
aplicar o filtro. É o contraste que mostra se a condição muda a distribuição ou só reduz a
amostra. Sai ao lado da condicional, no mesmo JSON.

**Erro comum** — comparar a condicional com a base de **outro** conjunto de papéis, ou achar
que base maior é "melhor": a base é o que aconteceria sem o filtro, não um alvo.

**No painel** — 2026: call base **n 3.887 · mediana −38,05** contra condicional 12 · −47,12;
ação base **n 15.601 · −7,11** contra condicional 32 · **−2,65**. 2024-2025: call base
**10.049 · −32,70** contra 14 · −21,95.

## Amostra fora da amostra

**O que é** — o histórico é partido em **2024–2025** (desenvolvimento) e **2026** (fora da
amostra), fixado no pré-registro. Cada bloco publica sessões, papéis elegíveis, papéis com
registro e entradas condicionais/base.

**Erro comum** — escolher o período depois de ver o resultado, ou somar as duas amostras numa
distribuição única: o teste é justamente ver se o padrão sobrevive fora do período em que
algo foi escolhido.

**No painel** — 2024–2025: 501 sessões, 161 papéis elegíveis, 15 com registro, 138 entradas
condicionais. 2026: 221 sessões, 173 papéis, 38 com registro, 207 entradas. 16 entradas de 2026
saíram `void` porque a saída cairia depois do fim do lake (`exit_beyond_lake`).

## Faixa de liquidez

**O que é** — classificação **de leitura** da série: **A** = `is_liquid` (a regra §6.9: book
dos dois lados, spread ≤ 10% e ≥ 5 negócios em 5 sessões); **B** = ≥ 1 negócio em 5 sessões,
book dos dois lados e spread ≤ 20%; **C** = o resto. `is_liquid` não muda; a faixa é calculada
na leitura, sem `model_version`, e viaja em `chain`, `series`, `liquid` e na ficha.

**Erro comum** — tratar a faixa como aval ou como "pode negociar": B e C podem ter
negócio, só não passam a regra estrita. E confundir `tier_wide_spread` (20%) com `wide_spread`
(10%) — são dois limiares com nomes diferentes de propósito.

**No painel** — 02/12/2026: **A 93 · B 174 · C 10.886** nas 11.153 séries; A é exatamente o
`is_liquid` (0 divergências). Spread de 20,000000% ainda é **B** (`ALOSL320`).

## IV relativa ao BOVA11

**O que é** — `iv_atm_30d` do papel menos a do **BOVA11** na mesma sessão, em **pontos de
volatilidade**. Descreve a posição da volatilidade do papel contra o mercado; não é juízo de
valor.

**Erro comum** — usar `iv_atm_30cd` (30 dias corridos) ou o `IBOV11` (índice em pontos) como
benchmark: o único benchmark é o BOVA11, com `iv_atm_30d` (du/252). Sem IV de um dos dois lados
o campo é `null` com `no_paper_iv`/`no_bova_iv`.

**No painel** — sessão 02/12/2026, PETR4: **30,169578 − 21,81259 = 8,356988 pontos**
(`iv_rel_bova_pct_252 = 33,6`, `n_obs_iv_rel_bova = 250`).

## Percentil da IV relativa ao BOVA11

**O que é** — o percentil **inclusivo** do próprio diferencial (papel − BOVA11) na janela de
252 sessões, com piso de 60 observações. Diz onde a IV relativa de hoje está dentro do que o
papel costuma fazer contra o mercado.

**Erro comum** — percentil da IV do papel (outro campo: `iv_pct_252`) ou percentil contra
amostra curta: com menos de 60 observações o campo é `null` + `warmup_short`.

**No painel** — PETR4 em 02/12: **33,6** com 250 observações — ou seja, o diferencial contra o
BOVA11 está no terço de baixo da própria história de um ano.

## Observações da IV relativa ao BOVA11

**O que é** — `n_obs_iv_rel_bova`: quantas sessões da janela de 252 têm o diferencial
calculável (os dois lados com IV ATM). É contagem observada, não ausência: `0` significa que
nenhum par foi válido.

**Erro comum** — ler `0` como "não há métrica" e esconder o campo; e comparar com
`n_obs_rr25` como se fossem a mesma janela de cálculo — o número de observações muda com o
insumo.

**No painel** — PETR4 em 02/12: **250** observações válidas em 252 sessões (duas sem par
válido). O percentil usa exatamente esse `n`.

## IV relativa ao setor

**O que é** — `iv_atm_30d` do papel menos a **mediana das IVs ATM do mesmo setor** na sessão,
considerando setores com **≥ 3 papéis mapeados e com IV**. Setor vem do mapa oficial da B3
(raiz de 4 letras do ticker), com refresh **semanal**; a data da coleta sai em
`sector_snapshot_on` ao lado do número. Papel sem setor (ETF/índice, ex.: BOVA11, IBOV11,
SMAL11) é `null` + `sector_unmapped`; setor pequeno é `null` + `sector_too_small`.

**Erro comum** — derivar setor do nome ou do ticker, tratar ETF como setor, e ler o número como
juízo contra os pares. A mediana inclui o próprio papel, e com `n = 3` o valor pode ser
0,0 exato.

**No painel** — 02/12/2026: PETR4 **−8,505529** (n 5), ITUB4 **−6,595246** (n 12), B3SA3
**+8,615119** (n 12), EMBJ3 **0,0** (n 3); `sector_snapshot_on = 2026-12-04` (353 códigos, 11
setores).
