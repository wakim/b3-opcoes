"""Recálculo independente da F17 (não é suíte, ADR-019) — NÃO importa `b3o`.

Lê o Parquet com DuckDB (parâmetros **nomeados**, nunca dois `?` posicionais) e a API só
para comparar. Cada bloco refaz a conta por outro caminho:

 (a) percentis de skew (`rr25_pct_252`, `bfly25_pct_252`, `ts_slope_pct_252`) de PETR4,
     VALE3 e BBAS3 em duas sessões;
 (b) `volume_brl`, `trades`, `trades_5d`, `oi_qty`, `oi_refdate` e variações de OI de 3
     séries da chain de PETR4 (vencimento 18/12, sessão 2026-12-01) contra o raw e o OI do
     lake; as mesmas 3 séries na sessão 2026-11-25 contra o CSV do BDI guardado em
     `data/bench`; série sem OI → `null` + `oi_unavailable` (a sessão sem OI é procurada no
     lake, porque a F18.2 repara o OI tardio);
 (c) `fronts` de PETR4 em 01/12 (mensal 18/12 = 33,461781; semanal 11/12 = 35,465998; 04/12
     em `skipped`);
 (d) `exits_on` de BOVA11: posição do dia de choque no calendário do lake + W − 1, mais 1 por
     data ex dentro da janela, com o calendário estendido (dia útil − feriado) depois da
     última sessão;
 (e) Copom de 09/12/2026 em VALE3 e PETR4 (sessão 02/12): T1/T2/T3, w, vol a termo, vol de
     base, x e `implied_move_pct` (ou a flag).

    podman compose run --rm test python scripts/f17_recalc.py

`B3_HTTP_URL` (default `http://app:8083`) e `B3_DATA_DIR` (default `/data`).
"""

from __future__ import annotations

import csv
import datetime as dtm
import json
import math
import os
import re
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any

import duckdb

BASE = os.environ.get("B3_HTTP_URL", "http://app:8083")
DATA = Path(os.environ.get("B3_DATA_DIR", "/data"))
CURRENT_MODEL = 10


def tbl(name: str) -> str:
    return str(DATA / name / "**" / "*.parquet")


RAW, MS, MU, MT, OI, SE = (
    tbl(name)
    for name in (
        "raw_cotahist",
        "metrics_series",
        "metrics_underlying",
        "metrics_term",
        "open_interest",
        "strike_events",
    )
)
con = duckdb.connect()
RESULTS: list[tuple[bool, str]] = []


def q(sql: str, **params: Any) -> list[tuple[Any, ...]]:
    return con.execute(sql, params).fetchall()


def api(path: str, **params: Any) -> dict[str, Any]:
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    url = f"{BASE}{path}" + (f"?{query}" if query else "")
    with urllib.request.urlopen(url, timeout=180) as response:  # noqa: S310 — URL do compose
        return json.load(response)  # type: ignore[no-any-return]


def check(ok: bool, label: str, detail: str = "") -> bool:
    RESULTS.append((ok, label))
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    return ok


def near(a: float | None, b: float | None, tol: float) -> bool:
    if a is None or b is None:
        return a is b
    return abs(a - b) <= tol


LAKE = [r[0] for r in q("SELECT DISTINCT refdate FROM read_parquet($f) WHERE tpmerc = '010' ORDER BY 1", f=RAW)]
LAST = LAKE[-1]


def isin_of(paper: str, day: dtm.date) -> str:
    return str(
        q(
            "SELECT isin_underlying FROM read_parquet($f) WHERE refdate = $d AND ticker = $t"
            " AND tpmerc IN ('010', '020') ORDER BY tpmerc LIMIT 1",
            f=RAW,
            d=day,
            t=paper,
        )[0][0]
    )


def option_tickers(paper: str, day: dtm.date) -> list[str]:
    # O ISIN do ativo-objeto identifica o papel; prefixo de ticker de opção NÃO (AGENTS, armadilha 1).
    return [
        r[0]
        for r in q(
            "SELECT DISTINCT ticker FROM read_parquet($f) WHERE refdate = $d"
            " AND tpmerc IN ('070', '080') AND isin_underlying = $i",
            f=RAW,
            d=day,
            i=isin_of(paper, day),
        )
    ]


# --------------------------------------------------------------------------------------
print("=== (a) percentis de skew (janela de 252 sessões do lake, ≥ 60 valores, inclusivo)")
FIELDS = (("rr25", "rr25_pct_252", "n_obs_rr25"), ("bfly25", "bfly25_pct_252", "n_obs_bfly25"),
          ("ts_slope_30_90", "ts_slope_pct_252", "n_obs_ts_slope"))
for session in (LAST, dtm.date(2026, 12, 1)):
    window = [d for d in LAKE if d <= session][-252:]
    for paper in ("PETR4", "VALE3", "BBAS3"):
        summary = api(f"/api/t/{paper}", date=session.isoformat())["data"]["summary"]["skew_pct"]
        for column, key, count_key in FIELDS:
            rows = q(
                f"SELECT refdate, {column} FROM read_parquet($f) WHERE underlying = $u"
                f" AND model_version = $m AND {column} IS NOT NULL AND refdate >= $a AND refdate <= $b"
                " ORDER BY refdate",
                f=MU, u=paper, m=CURRENT_MODEL, a=window[0], b=window[-1],
            )
            values = [r[1] for r in rows]
            today_ok = bool(rows) and rows[-1][0] == session
            if not values or not today_ok:
                mine: float | None = None
            elif len(values) < 60:
                mine = None
            else:
                mine = 100.0 * sum(1 for v in values if v <= values[-1]) / len(values)
            got = summary[key]
            ok = summary[count_key] == len(values) and (
                (mine is None and got is None)
                or (mine is not None and got is not None
                    and near(round(mine, 6), got, 1e-9) and near(mine, got, 1e-6))
            )
            check(ok, f"{paper} {session} {key}",
                  f"script {None if mine is None else round(mine, 9)} (n={len(values)}) × api {got} (n={summary[count_key]})")

# --------------------------------------------------------------------------------------
print("\n=== (b) volume_brl, trades, trades_5d, oi_qty de 3 séries da chain de PETR4 (18/12)")
S1 = dtm.date(2026, 12, 1)


def series_flow(ticker: str, day: dtm.date) -> dict[str, Any]:
    pos = LAKE.index(day)
    last5 = LAKE[max(pos - 4, 0): pos + 1]
    top = q(
        "SELECT volume, trades FROM read_parquet($f) WHERE refdate = $d AND ticker = $t"
        " AND tpmerc IN ('070', '080') ORDER BY volume DESC LIMIT 1",
        f=RAW, d=day, t=ticker,
    )
    trades_5d = q(
        "SELECT COALESCE(SUM(trades), 0) FROM read_parquet($f) WHERE ticker = $t"
        " AND tpmerc IN ('070', '080') AND refdate IN (SELECT unnest($ds::DATE[]))",
        f=RAW, t=ticker, ds=last5,
    )[0][0]

    def oi_on(target: dtm.date) -> int | None:
        found = q("SELECT total_qty FROM read_parquet($f) WHERE refdate = $d AND ticker = $t",
                  f=OI, d=target, t=ticker)
        return None if not found else int(found[0][0])

    oi = oi_on(day)
    prev1 = oi_on(LAKE[pos - 1]) if pos >= 1 else None
    prev5 = oi_on(LAKE[pos - 5]) if pos >= 5 else None
    return {
        "volume_brl": top[0][0] / 100 if top else None,
        "trades": int(top[0][1]) if top else None,
        "trades_5d": int(trades_5d),
        "oi_qty": oi,
        "oi_refdate": day.isoformat() if oi is not None else None,
        "oi_change_1d_qty": None if oi is None or prev1 is None else oi - prev1,
        "oi_change_5d_qty": None if oi is None or prev5 is None else oi - prev5,
    }


dups = q("SELECT count(*) FROM (SELECT ticker FROM read_parquet($f) WHERE refdate = $d"
         " GROUP BY ticker HAVING count(*) > 1)", f=OI, d=S1)[0][0]
check(dups == 0, "OI de 01/12: nenhum ticker duplicado", f"{dups} duplicados")

chain = api("/api/t/PETR4/chain", expiry="2026-12-18", date=S1.isoformat(),
            liquidity="all", delta_min=0, delta_max=1, max_rows=60,
            include_without_delta="true", sort="liquidity")["data"]["rows"]
by_ticker = {row["ticker"]: row for row in chain}
picked = [t for t in ("PETRL436", "PETRX447", "PETRL447", "PETRX420", "PETRL44") if t in by_ticker][:3]
if len(picked) < 3:
    picked = [row["ticker"] for row in chain if row["oi_qty"] is not None][:3]
for ticker in picked:
    mine = series_flow(ticker, S1)
    api_row = by_ticker[ticker]
    bad = [k for k, v in mine.items() if not (near(v, api_row[k], 1e-9) if isinstance(v, float) else v == api_row[k])]
    check(not bad, f"chain 18/12 {ticker} 01/12 = raw/OI do lake",
          f"vol R$ {mine['volume_brl']} · {mine['trades']} neg · 5d {mine['trades_5d']} · OI {mine['oi_qty']}"
          f" · Δ1d {mine['oi_change_1d_qty']} · Δ5d {mine['oi_change_5d_qty']}" + (f" · DIVERGE {bad}" if bad else ""))
    # e a rota `series` da mesma série traz os mesmos números
    detail = api(f"/api/s/{ticker}/2026-12-18", date=S1.isoformat())["data"]
    bad2 = [k for k, v in mine.items() if not (near(v, detail[k], 1e-9) if isinstance(v, float) else v == detail[k])]
    check(not bad2, f"series {ticker} 01/12 = chain", "" if not bad2 else f"DIVERGE {bad2}")

# OI contra o CSV do BDI de 25/11 (guardado pela investigação de 26/11)
csv_path = DATA / "bench" / "bdi-investigation-2026-11-26-probes-01" / "01-producao-2026-11-25-filters-null-sem-lang-attempt-01.csv"
if csv_path.exists():
    text = csv_path.read_bytes().decode("utf-8-sig")
    lines = text.splitlines()
    head = next(i for i, line in enumerate(lines) if line.startswith("Instrumento financeiro"))
    reader = list(csv.DictReader(lines[head:], delimiter=";"))
    csv_total = {r["Instrumento financeiro"]: int(r["Total de posições"].replace(".", ""))
                 for r in reader if r.get("Total de posições", "").strip() not in ("", "-")}
    d25 = dtm.date(2026, 11, 25)
    chain25 = api("/api/t/PETR4/chain", expiry="2026-12-18", date=d25.isoformat(),
                  liquidity="all", delta_min=0, delta_max=1, max_rows=60,
            include_without_delta="true", sort="liquidity")["data"]["rows"]
    row25 = {r["ticker"]: r for r in chain25}
    csv_pick = [t for t in ("PETRX447", "PETRL44", "PETRL436") if t in row25 and t in csv_total]
    csv_pick += [r["ticker"] for r in chain25 if r["ticker"] in csv_total and r["ticker"] not in csv_pick]
    csv_pick = csv_pick[:3]
    check(len(csv_pick) == 3, "3 séries de PETR4 18/12 achadas na chain de 25/11 e no CSV do BDI", str(csv_pick))
    for ticker in csv_pick:
        check(row25[ticker]["oi_qty"] == csv_total[ticker],
              f"oi_qty {ticker} 25/11 = linha do CSV do BDI",
              f"api {row25[ticker]['oi_qty']} × csv {csv_total[ticker]}")
else:
    check(False, "CSV do BDI de 25/11 existe", str(csv_path))

# série sem OI → null + oi_unavailable (nas `flow_flags`; `flags` mantém só o que já existia)
# e série COM OI → valor, sem a flag. Desde a F18.2 o OI tardio é reparado pelo watch
# (02/12 foi completado), então a sessão "sem OI" NÃO é cravada: ela é procurada no lake.
has_oi_last = q("SELECT count(*) FROM read_parquet($f) WHERE refdate = $d", f=OI, d=LAST)[0][0]
chain_last = api("/api/t/PETR4/chain", expiry="2026-12-18", liquidity="all", delta_min=0, delta_max=1,
                 max_rows=60, include_without_delta="true", sort="liquidity")["data"]["rows"]
oi_tickers = {r[0] for r in q("SELECT ticker FROM read_parquet($f) WHERE refdate = $d", f=OI, d=LAST)}
with_oi = [r for r in chain_last if r["ticker"] in oi_tickers]
without_oi = [r for r in chain_last if r["ticker"] not in oi_tickers]
if has_oi_last == 0:
    without_oi = list(chain_last)
check((bool(with_oi) or bool(without_oi))
      and all(r["oi_qty"] is not None and "oi_unavailable" not in r["flow_flags"] for r in with_oi)
      and all("oi_unavailable" in r["flow_flags"] and "oi_unavailable" not in r["flags"]
              and r["oi_qty"] is None and r["oi_refdate"] is None and r["oi_change_1d_qty"] is None
              for r in without_oi),
      f"{LAST}: série com OI tem valor; sem OI → null + oi_unavailable em flow_flags (nunca 0)",
      f"{len(with_oi)} com OI, {len(without_oi)} sem, {has_oi_last} linhas de OI no lake")

# a ausência de OI continua exercitada numa sessão que o lake de fato não tem OI
absent = q(
    "SELECT max(r.refdate) FROM read_parquet($raw) r WHERE r.tpmerc = '010'"
    " AND NOT EXISTS (SELECT 1 FROM read_parquet($oi) o WHERE o.refdate = r.refdate)",
    raw=RAW,
    oi=OI,
)[0][0]
if absent is None:
    check(False, "sessão sem OI no lake para exercitar a ausência", "nenhuma")
else:
    chain_absent = api("/api/t/PETR4/chain", date=absent.isoformat(), expiry="2026-12-18",
                       liquidity="all", delta_min=0, delta_max=1, max_rows=60,
                       include_without_delta="true", sort="liquidity")["data"]["rows"]
    check(bool(chain_absent)
          and all(r["oi_qty"] is None and "oi_unavailable" in r["flow_flags"]
                  and "oi_unavailable" not in r["flags"] and r["oi_change_1d_qty"] is None
                  for r in chain_absent),
          f"{absent}: sessão sem OI → oi_qty null + oi_unavailable em flow_flags (nunca 0)",
          f"{len(chain_absent)} linha(s) na chain")

# --------------------------------------------------------------------------------------
print("\n=== (c) fronts de PETR4 em 01/12/2026")
isin = isin_of("PETR4", S1)
series = q(
    "SELECT s.maturity, s.ticker, s.strike, s.t, s.iv, s.delta FROM read_parquet($ms) s"
    " JOIN (SELECT DISTINCT ticker, maturity FROM read_parquet($raw) WHERE refdate = $d"
    " AND tpmerc IN ('070', '080') AND isin_underlying = $i) r"
    " ON r.ticker = s.ticker AND r.maturity = s.maturity WHERE s.refdate = $d",
    ms=MS, raw=RAW, d=S1, i=isin,
)
forward = {r[0]: r[1] for r in q("SELECT maturity, forward FROM read_parquet($f) WHERE refdate = $d AND underlying = 'PETR4'", f=MT, d=S1)}
t_term = {r[0]: r[1] for r in q("SELECT maturity, t FROM read_parquet($f) WHERE refdate = $d AND underlying = 'PETR4'", f=MT, d=S1)}
by_mat: dict[dtm.date, list[tuple[Any, ...]]] = defaultdict(list)
for row in series:
    by_mat[row[0]].append(row)
WEEKLY = re.compile(r"\dW\d+$")
weekly_kind = {m: sum(1 for r in rows if WEEKLY.search(r[1])) * 2 > len(rows) for m, rows in by_mat.items()}
atm: dict[dtm.date, float | None] = {}
for mat, rows in by_mat.items():
    cands = [r for r in rows if r[4] is not None and r[5] is not None]
    if not cands:
        atm[mat] = None
        continue
    fwd = forward.get(mat)
    best = min(cands, key=lambda r: (abs(abs(r[5]) - 0.5), abs(r[2] / 100 - fwd / 100) if fwd is not None else 0.0))
    atm[mat] = best[4]
fronts_api = api("/api/t/PETR4", date=S1.isoformat())["data"]["summary"]["fronts"]
mine_fronts: dict[str, Any] = {"weekly": None, "monthly": None, "skipped": []}
for mat in sorted(by_mat):
    kind = "weekly" if weekly_kind[mat] else "monthly"
    t = t_term.get(mat, by_mat[mat][0][3])
    if t is None or t <= 0:
        continue
    if mine_fronts[kind] is None:
        if atm[mat] is not None and forward.get(mat) is not None:
            mine_fronts[kind] = (mat, atm[mat], round(t * 252))
        else:
            mine_fronts["skipped"].append((mat, kind))
print("   script:", {k: v for k, v in mine_fronts.items()})
print("   api   :", {k: (v if k == "skipped" else (v and (v["maturity"], v["iv_atm_pct"], v["du"]))) for k, v in fronts_api.items()})
for kind, expected in (("monthly", ("2026-12-18", 33.461781)), ("weekly", ("2026-12-11", 35.465998))):
    got = fronts_api[kind]
    mine = mine_fronts[kind]
    check(
        mine is not None and got is not None and mine[0].isoformat() == got["maturity"] == expected[0]
        and near(mine[1], got["iv_atm_pct"], 1e-6) and near(got["iv_atm_pct"], expected[1], 1e-6)
        and mine[2] == got["du"],
        f"fronts.{kind} = {expected[0]} ({expected[1]})",
        f"script iv {None if mine is None else round(mine[1], 6)} du {None if mine is None else mine[2]} × api {got and got['iv_atm_pct']}",
    )
skipped_api = [(s["maturity"], s["kind"]) for s in fronts_api["skipped"]]
skipped_mine = [(m.isoformat(), k) for m, k in mine_fronts["skipped"]]
check(skipped_api == skipped_mine and ("2026-12-04", "weekly") in skipped_api,
      "fronts.skipped = vencimentos anteriores sem IV (04/12 semanal) com motivo",
      f"api {fronts_api['skipped']} × script {skipped_mine}")
check(all(s["reason"] for s in fronts_api["skipped"]), "todo skipped traz reason")

# --------------------------------------------------------------------------------------
print("\n=== (d) exits_on de BOVA11 contra o calendário do lake")
HOLIDAYS = {
    dtm.date(2026, 11, 20), dtm.date(2026, 12, 24), dtm.date(2026, 12, 25), dtm.date(2026, 12, 31),
    dtm.date(2027, 1, 1), dtm.date(2027, 2, 8), dtm.date(2027, 2, 9), dtm.date(2027, 3, 26),
    dtm.date(2027, 4, 21), dtm.date(2027, 5, 27),
}


def extended_calendar(until: dtm.date) -> list[dtm.date]:
    days = list(LAKE)
    cursor = LAKE[-1]
    while cursor < until:
        cursor += dtm.timedelta(days=1)
        if cursor.weekday() < 5 and cursor not in HOLIDAYS:
            days.append(cursor)
    return days


ex_events = q(
    "SELECT DISTINCT date FROM read_parquet($f) WHERE underlying = $i AND kind = 'dividend'",
    f=SE, i=isin_of("BOVA11", LAST),
)
ex_dates = {r[0] for r in ex_events}
CAL = extended_calendar(dtm.date(2027, 6, 30))
for session in (dtm.date(2026, 11, 12), dtm.date(2026, 11, 30), LAST):
    block = api("/api/t/BOVA11", date=session.isoformat())["data"]["summary"]["vol_clean"]
    shock = dtm.date.fromisoformat(block["shock_date"])
    p = CAL.index(shock)
    in_window_ex = sum(1 for d in ex_dates if shock < d <= session)
    for window in (20, 30, 60):
        exit_idx = p + window - 1 + in_window_ex
        expected = CAL[exit_idx]
        got = block["exits_on"][f"rv{window}"]
        outside = expected <= session
        want = None if outside else expected.isoformat()
        flag_ext = (not outside) and expected > LAST
        check(
            got == want and (not flag_ext or "calendar_extended" in block["flags"])
            and (not outside or "shock_outside_window" in block["flags"]),
            f"BOVA11 {session} exits_on.rv{window}",
            f"choque {shock} (pos {p}) + {window - 1} + {in_window_ex} ex = {expected} → "
            f"{want} × api {got}; flags {block['flags']}",
        )

# --------------------------------------------------------------------------------------
print("\n=== (e) Copom 2026-12-09 (efeito 2026-12-10), sessão 2026-12-02")
effect = dtm.date(2026, 12, 10)
for paper in ("VALE3", "PETR4"):
    rows = q(
        "SELECT s.maturity, s.strike, s.t, s.iv, s.delta FROM read_parquet($ms) s JOIN"
        " (SELECT DISTINCT ticker, maturity FROM read_parquet($raw) WHERE refdate = $d AND tpmerc IN ('070','080')"
        " AND isin_underlying = $i) r ON r.ticker = s.ticker AND r.maturity = s.maturity"
        " WHERE s.refdate = $d AND s.iv IS NOT NULL AND s.delta IS NOT NULL",
        ms=MS, raw=RAW, d=LAST, i=isin_of(paper, LAST),
    )
    fwd = {r[0]: r[1] for r in q("SELECT maturity, forward FROM read_parquet($f) WHERE refdate = $d AND underlying = $u", f=MT, d=LAST, u=paper)}
    grouped: dict[dtm.date, list[tuple[float, float, float, float]]] = defaultdict(list)
    for mat, strike, t, iv, delta in rows:
        grouped[mat].append((abs(abs(delta) - 0.5), abs(strike / 100 - fwd[mat] / 100) if fwd.get(mat) is not None else 0.0, iv, t))
    term = []
    for mat in sorted(grouped):
        best = min(grouped[mat], key=lambda x: (x[0], x[1]))
        term.append((mat, best[3], best[2] / 100.0))  # (vencimento, t, σ em fração)
    cands = [x for x in term if x[2] > 0 and x[1] > 0]
    t1_row = [x for x in cands if x[0] < effect][-1]
    t2_row = [x for x in cands if x[0] >= effect][0]
    t3_row = next(x for x in cands if x[0] > t2_row[0])
    (_, t1, s1), (_, t2, s2), (_, t3, s3) = t1_row[0:3], t2_row[0:3], t3_row[0:3]
    w = s2 * s2 * t2 - s1 * s1 * t1
    fwd_vol = 100 * math.sqrt(w / (t2 - t1))
    base2 = (s3 * s3 * t3 - s2 * s2 * t2) / (t3 - t2)
    x = w - base2 * (t2 - t1)
    move = 100 * math.sqrt(x) if x > 0 else None
    ev = next(e for e in api(f"/api/t/{paper}/context", sections="event_moves")["data"]["event_moves"]["events"]
              if e["date"] == "2026-12-09" and e["kind"] == "copom")
    print(f"   {paper}: T1 {t1_row[0]} T2 {t2_row[0]} T3 {t3_row[0]} · t {t1:.6f}/{t2:.6f}/{t3:.6f} · σ {s1*100:.6f}/{s2*100:.6f}/{s3*100:.6f}")
    print(f"   {paper}: w={w:.9f} fwd_vol={fwd_vol:.6f} base_vol={100*math.sqrt(base2):.6f} x={x:.9f} move={move}")
    ok = (
        ev["effect_session"] == effect.isoformat()
        and (ev["maturity_1"], ev["maturity_2"], ev["maturity_3"]) == (t1_row[0].isoformat(), t2_row[0].isoformat(), t3_row[0].isoformat())
        and near(round(fwd_vol, 6), ev["fwd_vol_pct"], 1e-6)
        and near(round(100 * math.sqrt(base2), 6), ev["base_vol_pct"], 1e-6)
        and ((move is None and ev["implied_move_pct"] is None and "no_excess_variance" in ev["flags"])
             or (move is not None and near(round(move, 6), ev["implied_move_pct"], 1e-6)))
    )
    check(ok, f"{paper} Copom 09/12: vencimentos, w, vol a termo, vol de base e excesso = API",
          f"x={x:.3e} → {'null (no_excess_variance)' if move is None else round(move, 6)} × api {ev['implied_move_pct']} {ev['flags']}")

# evento sem par de vencimentos → null + no_event_bracket (qualquer papel com o caso real)
bracket = None
for paper in ("BOVA11", "VALE3", "PETR4", "BBAS3", "MGLU3", "BBDC4", "ITUB4", "CSNA3"):
    for item in api(f"/api/t/{paper}/context", sections="event_moves")["data"]["event_moves"]["events"]:
        if "no_event_bracket" in item["flags"]:
            bracket = (paper, item)
            break
    if bracket:
        break
check(bracket is not None and bracket[1]["implied_move_pct"] is None
      and bracket[1]["fwd_vol_pct"] is None,
      "evento sem par de vencimentos → null + no_event_bracket",
      "nenhum caso real na amostra" if bracket is None else f"{bracket[0]} {bracket[1]['date']} {bracket[1]['kind']}")

print("=== (f) ΔOI por papel (screen.changes.oi_total_change_qty) — OI mapeado por ISIN de séries vivas")
# Independente do código: ticker de OI -> ISIN do ativo-objeto pela linha MAIS RECENTE do raw (janela
# 2025-06 .. sessão) com vencimento >= sessão; o mesmo mapa nos dois dias; nunca prefixo de ticker.
SESSION_OI = dtm.date(2026, 12, 1)
PREV_OI = max(d for d in LAKE if d < SESSION_OI)
changes_api = api(
    "/api/screen", include="changes", has_options="true", min_liquid_series=1,
    date=SESSION_OI.isoformat(), max_rows=60,
)["data"]
by_paper = {r["underlying"]: r["changes"] for r in changes_api["rows"]}
for paper in ("PETR4", "VALE3", "BBAS3"):
    isin = isin_of(paper, SESSION_OI)
    sums = dict(
        q(
            "WITH m AS (SELECT ticker, arg_max(isin_underlying, refdate) AS isin FROM read_parquet($raw)"
            " WHERE tpmerc IN ('070','080') AND isin_underlying <> '' AND refdate >= DATE '2025-06-01'"
            "   AND refdate <= $s AND maturity >= $s GROUP BY ticker)"
            " SELECT o.refdate, sum(o.total_qty) FROM read_parquet($oi) o JOIN m ON m.ticker = o.ticker"
            " WHERE m.isin = $i AND o.refdate IN ($s, $p) AND o.total_qty IS NOT NULL GROUP BY o.refdate",
            raw=RAW, oi=OI, s=SESSION_OI, p=PREV_OI, i=isin,
        )
    )
    mine = int(sums[SESSION_OI]) - int(sums[PREV_OI])
    got = by_paper[paper]["oi_total_change_qty"]
    print(f"   {paper}: OI {int(sums[PREV_OI]):,} -> {int(sums[SESSION_OI]):,}  Δ {mine:+,}  api {got:+,}")
    check(mine == got, f"{paper} ΔOI {PREV_OI} -> {SESSION_OI} = API", f"{mine} × {got}")
unm = changes_api["summary"].get("oi_unmapped")
check(isinstance(unm, dict) and unm.get("tickers", -1) >= 0 and unm.get("qty", -1) >= 0,
      "summary.oi_unmapped presente (OI da sessão sem papel)", str(unm))

failed = [label for ok, label in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} critérios PASS")
if failed:
    print("FALHAS: " + "; ".join(failed))
    raise SystemExit(1)
print("RECALC OK")
