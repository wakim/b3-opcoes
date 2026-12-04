"""Aceitação do F1 no dado real — critérios 3, 4, 5 e 6 do PLAN.

Roda dentro do container (lê `/data`):

    podman compose run --rm test python /app/scripts/f1_acceptance.py

Não há suíte de testes (ADR-019): este script **é** a medição, e o resultado vai
para o relatório da sessão. Critérios:
3. forward OTM-only vs ITM-only ≤ 0,5% do spot
4. r ± 100 bp → max|ΔIV| < 0,25
5. ATM 30d sem salto > 2 vol points em dia de rolagem
6. RR25 da PETR4 negativo em ≥ 80% dos dias
"""

import datetime as dt
import math
from pathlib import Path

import duckdb

from b3o.derive.forward import ParityQuote, forward_by_parity
from b3o.derive.iv import implied_vol_detail
from b3o.query.service import QueryService

REF = dt.date(2026, 11, 19)
service = QueryService(Path("/data"))
con = duckdb.connect()

# ---------------------------------------------------------------- 6. RR25 PETR4
rows = con.execute(
    """
    SELECT count(*) FILTER (WHERE rr25 IS NOT NULL) com_rr,
           count(*) FILTER (WHERE rr25 < 0) negativos,
           count(*) total
    FROM read_parquet('/data/metrics_underlying/year=2026/part-0.parquet')
    WHERE underlying='PETR4'
    """
).fetchone()
print(f"6) PETR4 RR25: {rows[1]}/{rows[0]} negativos = {100 * rows[1] / max(rows[0], 1):.1f}% "
      f"(dias com rr25 = {rows[0]} de {rows[2]})")

# ------------------------------------------------------- 5. salto do ATM 30d
series = con.execute(
    """
    SELECT refdate, iv_atm_30d
    FROM read_parquet('/data/metrics_underlying/year=2026/part-0.parquet')
    WHERE underlying='PETR4' AND iv_atm_30d IS NOT NULL ORDER BY refdate
    """
).fetchall()
jumps = []
for (_d0, v0), (d1, v1) in zip(series, series[1:], strict=False):
    jumps.append((abs(v1 - v0), d1))
jumps.sort(reverse=True)
over = [j for j in jumps if j[0] > 2.0]
print(f"5) PETR4 ATM 30d: {len(series)} dias, {len(over)} saltos > 2 vol points (TODOS os dias; "
      f"o PLAN pede só dias de rolagem); "
      f"maiores: {[(round(j[0], 2), str(j[1])) for j in jumps[:4]]}")

# O critério do PLAN é "em dia de rolagem". Identifica a frente como o vencimento
# com t (du/252) mais próximo de 30/252, via ISIN da PETR4 (prefixo de ticker não
# distingue PETR3 de PETR4 — ver AGENTS.md). Nenhum limiar é alterado aqui.
_roll_rows = con.execute(
    """
    WITH raw AS (SELECT refdate, tpmerc, maturity, isin_underlying FROM
                 read_parquet('/data/raw_cotahist/year=2026/part-0.parquet')),
    sess AS (SELECT DISTINCT refdate FROM raw WHERE tpmerc='010' ORDER BY 1),
    ix AS (SELECT refdate, row_number() OVER (ORDER BY refdate) i FROM sess),
    cand AS (
      SELECT DISTINCT o.refdate, o.maturity, abs((b.i - a.i) - 30) AS gap
      FROM raw o JOIN ix a ON a.refdate=o.refdate JOIN ix b ON b.refdate=o.maturity
      WHERE o.tpmerc IN ('070','080') AND o.isin_underlying='BRPETRACNPR6'
    ),
    front AS (SELECT refdate, maturity,
                     row_number() OVER (PARTITION BY refdate ORDER BY gap, maturity) rn
              FROM cand)
    SELECT refdate, maturity FROM front WHERE rn=1 ORDER BY refdate
    """
).fetchall()
_rolls: set[dt.date] = set()
_prev = None
for day, maturity in _roll_rows:
    if _prev is not None and maturity != _prev:
        _rolls.add(day)
    _prev = maturity
_over_roll = [j for j in jumps if j[0] > 2.0 and j[1] in _rolls]
print(f"   em dias de rolagem ({len(_rolls)} datas): {len(_over_roll)} saltos > 2 vol points "
      f"(critério literal do PLAN): {[(round(j[0], 2), str(j[1])) for j in _over_roll[:8]]}")

# ------------------------------------------- 3. forward OTM-only vs ITM-only
options = service.options_on(REF)
curve = [(node.du, node.rate_annual) for node in service.rates_curve(REF)]
spot = next(
    (o.spot_close for o in options if o.underlying == "PETR4"), None
)
pairs: dict[dt.date, dict[int, dict]] = {}
for o in options:
    if o.underlying != "PETR4" or o.strike <= 0:
        continue
    pairs.setdefault(o.maturity, {}).setdefault(o.strike, {})[o.side] = o

print(f"3) forward PETR4 19/11 (spot {spot} ¢), por vencimento:")
for maturity, by_strike in sorted(pairs.items())[:4]:
    chain = [
        ParityQuote(
            strike=s,
            call_mid=v["C"].close / v["C"].quote_factor,
            put_mid=v["P"].close / v["P"].quote_factor,
            call_style=v["C"].style,
            put_style=v["P"].style,
        )
        for s, v in sorted(by_strike.items())
        if "C" in v and "P" in v
    ]
    full = forward_by_parity(chain, spot=float(spot))
    otm = forward_by_parity(
        [q for q in chain if q.strike >= spot], spot=float(spot)
    )
    itm = forward_by_parity(
        [q for q in chain if q.strike <= spot], spot=float(spot)
    )
    if full.forward and otm.forward and itm.forward:
        diff = abs(otm.forward - itm.forward) / spot * 100
        print(
            f"   {maturity}: full {full.forward:.2f} ({full.method}) | "
            f"OTM {otm.forward:.2f} | ITM {itm.forward:.2f} | Δ {diff:.3f}% do spot"
        )
    else:
        print(f"   {maturity}: full {full.forward} OTM {otm.forward} ITM {itm.forward}")

# ------------------------------------------- 4. sensibilidade a r ± 100 bp
def df_at(du: int, shift: float) -> float:
    """DF na convenção da ADR-065: taxa DI **efetiva** base 252, `(1+r)^(−du/252)`.

    Interpola no log-DF entre nós (como `derive/conventions.py`); abaixo do 1º nó usa o
    DF do nó e acima do último nó o DF do último nó (script de aceitação, sem extrapolar).
    """
    nodes = sorted((d, r_ + shift) for d, r_ in curve)

    def node_log_df(d: int, r_pct: float) -> float:
        return -math.log1p(r_pct / 100.0) * (d / 252.0)

    if du <= nodes[0][0]:
        log_df = -math.log1p(nodes[0][1] / 100.0) * (du / 252.0)
    else:
        position = 0
        for i, (d, _r) in enumerate(nodes):
            if d <= du:
                position = i
        if position == len(nodes) - 1:
            log_df = -math.log1p(nodes[position][1] / 100.0) * (du / 252.0)
        else:
            d0, r0 = nodes[position]
            d1, r1 = nodes[position + 1]
            w = (du - d0) / (d1 - d0)
            log_df = node_log_df(d0, r0) * (1 - w) + node_log_df(d1, r1) * w
    return math.exp(log_df)


du = 20
ivs: list[tuple[float, float]] = []  # (|ΔIV| em vol points, |ln(K/F)|)
for o in options:
    if o.underlying != "PETR4" or o.strike <= 0 or o.maturity != dt.date(2026, 12, 18):
        continue
    price = o.close / o.quote_factor
    if price <= 0:
        continue
    t = du / 252.0
    is_call = o.side == "C"
    base, _ = implied_vol_detail(price, 4316.93, o.strike, t, df_at(du, 0.0), is_call=is_call)
    plus, _ = implied_vol_detail(price, 4316.93, o.strike, t, df_at(du, 1.0), is_call=is_call)
    minus, _ = implied_vol_detail(price, 4316.93, o.strike, t, df_at(du, -1.0), is_call=is_call)
    if None not in (base, plus, minus):
        ivs.append((
            max(abs(plus - base), abs(minus - base)) * 100,
            abs(math.log(o.strike / 4316.93)),
        ))
if ivs:
    print(f"4) r ±100 bp: n={len(ivs)}, max|ΔIV| = {max(v for v, _ in ivs):.3f} vol points "
          "(TODAS as séries; o max vem de opções a 67–82% de moneyness, fora do smile)")
    # A banda validada pelo pipeline é |ln(K/F)| <= 0,10 (pipeline.py:SMILE_MONEYNESS_BAND).
    # Reportar também o max nela — o domínio em que a IV realmente é usada. Limiar inalterado.
    band = [v for v, m in ivs if m <= 0.10]
    if band:
        print(
            f"   na banda validada |ln(K/F)|≤0,10: n={len(band)}, "
            f"max|ΔIV| = {max(band):.3f} vol points"
        )
else:
    print("4) sem amostra")
