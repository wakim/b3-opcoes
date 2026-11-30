# Glossário — as métricas do painel

Este arquivo é o **conteúdo** que a aba "Aprender" e as fichas de cada métrica exibem no site. É escrito para quem entende o mercado mas está começando nas métricas de opções.

Cada entrada tem três partes:

- **O que é** — a definição, sem jargão desnecessário.
- **Erro comum** — o que quase todo mundo interpreta errado. É a parte mais importante.
- **No painel** — o número real de um caso, para ancorar a abstração.

## Como usar

As métricas estão em **três níveis**. Não tente aprender os três de uma vez: no nível 1 você já consegue ler a tela inteira e decidir se vale olhar. O nível 2 é o que transforma número em contexto. O nível 3 é para quando você já estiver operando e quiser entender por que a estrutura se move.

No primeiro acesso, o site mostra só o nível 1. Os outros dois aparecem quando você pedir.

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

**O que é** — quanto o mercado espera que a ação ande até o vencimento, em %. Sai direto do preço da trava ATM (call + put no mesmo strike), sem modelo.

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

**Na estrutura a termo (F3)** — cada vencimento mostra um `iv_atm` **selecionado** na série com `|Δ|` mais próximo de 0,5 do que está gravado (as puts têm Δ negativo; o `side` diz o sinal). É leitura para olhar o formato da curva, não substitui o ATM 30d oficial, que é interpolado em variância total e mora em `metrics_underlying`.

## IV ATM 30 dias corridos (comparação)

**O que é** — a IV no dinheiro levada a **30 dias corridos**, o prazo que o OBM usa ("VI no dinheiro, 30 dias"). É uma **referência de comparação**: a IV do painel segue sendo a **IV ATM 30d** (30 pregões, ~42 corridos); este número nunca é gravado nem entra em rank, VRP ou estrutura.

**Como é calculada** — na leitura, a partir do `iv_atm` de cada vencimento da estrutura a termo (os mesmos pontos da tabela). Tempo em dias corridos ÷ 365: `τ = (vencimento − sessão)/365`. A variância total `IV²·τ` é interpolada em linha reta em `τ` entre o último vencimento com 30 corridos ou menos e o primeiro além deles; a IV é `√(variância / (30/365))`. O vencimento do próprio dia e os sem IV ficam de fora.

**Por que difere da 30d do painel** — a do painel é interpolada em **pregões** (30/252, ~42 corridos). Com a curva inclinada (prazo mais longo com IV maior ou menor), prazos diferentes dão números diferentes; a diferença some quando a curva é plana. Medido em 27/11/2026 contra o OBM (modelo 7), diferença da 30d do painel → da 30 corridos: PETR4 −1,46 → −0,24 ponto, VALE3 −1,31 → −0,40, ITUB4 −0,85 → −0,43, BOVA11 −0,77 → +0,20.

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

**Erro comum** — comparar IV de 30 dias com RV de 20 ou de 5. Tenores diferentes produzem VRP fabricado. **O tenor tem que ser casado.**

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

**O que é** — a IV por vencimento. Normalmente sobe com o prazo (contango). Quando o curto prazo fica mais caro que o longo, o mercado está com medo de algo próximo.

**Erro comum** — olhar um vencimento só. Um evento (resultado, decisão de dividendos) aparece como "degrau" na estrutura a termo e desaparece depois.

**No painel** — `28,4 (nov) / 30,1 (dez) / 31,8 (jan)`: contango normal, sem evento concentrado no curto prazo.

## Perda máxima, ganho máximo e capital comprometido

**O que é** — o pior e o melhor P&L possíveis no vencimento, e quanto de dinheiro a estrutura exige para existir. Perda/ganho máximo aparecem como **magnitude** (quanto se perde/ganha); `null` só quando o lado é **ilimitado** (call vendida nua perde sem limite; call comprada ganha sem limite). **Capital comprometido** é o débito pago numa estrutura de débito e a perda máxima numa de crédito.

**Erro comum** — chamar capital comprometido de "margem". Não é: margem é exigência de corretora, depende de conta e de regra de bolsa, e **não está no dado**. O número aqui é só o caixa em risco na estrutura, sem alavancagem. Também é erro achar que short put é risco ilimitado: a ação não vai abaixo de zero, então a perda é finita.

**Na estrutura (F4)** — coberta em PETR4: perda máxima `R$ 4.109,00`, ganho máximo `R$ 207,00`, capital `R$ 4.109,00`. Call vendida nua: `max_loss_brl: null` + `unbounded_loss`. Com `capital` abaixo do comprometido, a resposta diz `capital_over: true` (não é erro).

## Cenário (spot × IV × dias)

**O que é** — o P&L da estrutura sob uma grade fixa: 5 preços do papel (`0,8–1,2 × S`), 3 choques de IV (`−5/0/+5` pontos) e 3 horizontes (`0/7/15` dias úteis) = **45 pontos**. As opções são reaprecificadas com Black-76, com o forward deslocado junto com o spot e o tempo reduzido; em `T' = 0` vale o intrínseco.

**Erro comum** — ler cenário como probabilidade. Não há peso, não há densidade neutra ao risco, não há "probabilidade de lucro" na v1 — a grade é **descritiva**. Outro erro é supor que o cenário de 0 dias com o spot de hoje tem P&L zero por construção: ele reproduz o preço da sessão (a IV gravada é a que inverteu aquele preço), então fica a centavos de zero — a diferença é o ruído de tick.

**Na estrutura (F4)** — `scenarios` traz `spot_brl`, `iv_shift_pts`, `days_forward` e `pnl_brl`. Sem forward, sem curva ou com perna sem IV, a lista sai `null` + `scenarios_unavailable`; o payoff no vencimento **continua**.

## Gregas agregadas da estrutura

**O que é** — a soma das gregas de cada perna com o sinal do lado e a quantidade (ação: Δ = 1, Γ = Θ = ν = 0). Delta agregado é a exposição equivalente em ações; theta agregado é o que a estrutura ganha/perde por dia útil; vega, por ponto de vol.

**Erro comum** — somar prêmios como se fossem gregas, ou esquecer o sinal da perna vendida. Numa coberta, o delta agregado é ~49 ações (100 da ação − 51 da call), não 100.

**Na estrutura (F4)** — `delta`, `gamma`, `theta_brl` e `vega_brl` agregados. Perna sem grega gravada contribui 0 (o campo da perna mostra `null`); a soma não inventa número.

**No MCP (F3)** — cada vencimento traz `iv_atm`, `atm_ticker`/`atm_side` (código e lado da série usada nessa IV), `forward_brl`/`forward_method`, `exp_move_1s` e as contagens `n_strikes` (strikes distintos com série no dia) e `n_liquid_strikes` (quantos têm ao menos uma série na regra §6.9). A contagem é do dia, não do histórico.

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

**O que é** — o resultado financeiro das pernas registradas: `Σ sinal × quantidade × (marca − entrada)`. `pnl_brl` está em reais; `pnl_pct` divide esse resultado pelo capital comprometido. Posição fechada usa a marcação gravada no evento de fechamento.

**Erro comum** — tratar P&L como realizado enquanto a posição está aberta. Na Carteira, posição aberta é marcação EOD; só o evento `close` fixa o resultado realizado. Sem capital comprometido, o percentual é `null`, nunca zero.

**Na carteira (F6)** — marca ausente, zero ou não finita vira `null` + `mark_missing`; o fechamento é bloqueado até todas as pernas terem marca positiva.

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

**O que é** — `s = |Δ| · 1% · F / vega`, em **pontos de IV por 1% de forward**: quanto a volatilidade implícita da série se moveria se o preço a termo `F` do vencimento estivesse 1% diferente. O numerador é a variação do preço da opção em R$ (delta × 1% de `F`); o vega é o gravado, em R$ por ponto de vol. Acima de **5** pontos a série leva a flag `iv_forward_sensitive` e a IV aparece com `*`.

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
