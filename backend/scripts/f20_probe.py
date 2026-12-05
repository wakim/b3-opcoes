"""F20.0 — sondagens S11–S15 (contrato `docs/contratos/f20.md` §6).

Uso (na raiz do projeto, dentro do container `test`; no Git Bash prefixe
`MSYS_NO_PATHCONV=1`):

    podman compose stop app prepare-watch   # a S11 com o app no ar matou o app (OOM)
    podman compose run --rm test python scripts/f20_probe.py --only S13,S14,S15
    podman compose run --rm test python scripts/f20_probe.py --only S12
    podman compose run --rm test python scripts/f20_probe.py --only S11
    podman compose up -d app prepare-watch

Cada execução lê o JSON de saída existente e substitui só as chaves das sondagens
rodadas, então dá para rodar uma de cada vez. Saída: `/data/out/f20-fontes-<data>.json`.

O que este script faz e não faz:
- **Não grava no lake.** Downloads vão para `/tmp/f20` (disco do container) e são
  apagados ao fim de cada ano; só o JSON vai para `/data/out`.
- **Importa `b3o` de propósito** em S11/S12: a pergunta é se o código ATUAL
  (validador, parser, regra de estilo, inversão de IV) aguenta o ano antigo.
  O recálculo independente das métricas fica para os pacotes F20.1+.
- Os critérios estão no contrato §6 e foram escritos ANTES da execução.

S11  COTAHIST 2015–2023: download, validador atual, parse linha a linha (contando o
     que derrubaria o `prepare`), estilo, semanais, FATCOT, universo ≥ R$ 5 M.
S12  Erro de usar `selic_flat` em vez da curva `b3_reference`, nas sessões em que o
     lake tem a curva: reinverte a IV de cada série com os dois DFs.
S13  CVM ITR/DFP/FCA 2015–2023: layout do índice e cobertura dos 15 papéis líquidos.
S14  Proventos declarados (`corporate_actions` já no lake): profundidade por tipo.
S15  Datas históricas: Copom (BCB, atas), FOMC (Fed, páginas históricas), IPCA (IBGE).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import time
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime
from html import unescape
from pathlib import Path
from typing import Any

import duckdb
import httpx

from b3o.derive.conventions import discount_factor, log_df_interp_or_none
from b3o.derive.iv import implied_vol
from b3o.ingest import earnings as cvm
from b3o.ingest.macro import MONTHS, parse_ibge
from b3o.ingest.parse import (
    KEPT_MARKETS,
    LINE_WIDTH,
    OPTION_MARKETS,
    CotahistParseError,
    parse_line,
)
from b3o.ingest.validate import validate_cotahist

LAKE = Path(os.environ.get("B3_DATA_DIR", "/data"))
OUT_DIR = LAKE / "out"
WORK = Path("/tmp/f20")
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
COTAHIST_URL = "https://bvmf.bmfbovespa.com.br/InstDados/SerHist/COTAHIST_A{year}.ZIP"
YEARS = tuple(range(2015, 2024))
UNIVERSE_MIN_VOLUME_CENTS = 500_000_000  # R$ 5 M (AGENTS: volume em centavos)
UNIVERSE_WINDOW = 20
LIQUID_15 = (
    "PETR4", "VALE3", "ITUB4", "BBAS3", "BBDC4", "BOVA11", "B3SA3", "AXIA3",
    "SMAL11", "PRIO3", "ITSA4", "MGLU3", "GGBR4", "LREN3", "USIM5",
)
SGS11 = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.11/dados"
COPOM_ATAS = "https://www.bcb.gov.br/api/servico/sitebcb/copom/atas?quantidade=400"
FED_HIST = "https://www.federalreserve.gov/monetarypolicy/fomchistorical{year}.htm"
FED_CURRENT = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
IBGE_IPCA = "https://servicodados.ibge.gov.br/api/v3/calendario/9256"


def client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": UA},
        timeout=httpx.Timeout(180.0, connect=20.0),
        follow_redirects=True,
    )


def download(c: httpx.Client, url: str, target: Path) -> dict[str, Any]:
    """Download em streaming com sha256; devolve metadados (nunca levanta)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    digest = hashlib.sha256()
    size = 0
    try:
        with c.stream("GET", url) as resp:
            meta: dict[str, Any] = {
                "url": url,
                "http": resp.status_code,
                "last_modified": resp.headers.get("last-modified"),
                "etag": resp.headers.get("etag"),
                "content_length": resp.headers.get("content-length"),
            }
            if resp.status_code != 200:
                return meta | {"ok": False, "seconds": round(time.monotonic() - started, 1)}
            with target.open("wb") as fh:
                for chunk in resp.iter_bytes(1 << 20):
                    fh.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
    except httpx.HTTPError as exc:
        return {"url": url, "ok": False, "error": repr(exc)}
    return meta | {
        "ok": True,
        "bytes": size,
        "sha256": digest.hexdigest(),
        "seconds": round(time.monotonic() - started, 1),
    }


def pct(part: int, whole: int) -> float | None:
    return round(100.0 * part / whole, 4) if whole else None


def quantiles(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    s = sorted(values)

    def q(p: float) -> float:
        k = (len(s) - 1) * p
        lo, hi = math.floor(k), math.ceil(k)
        return s[lo] + (s[hi] - s[lo]) * (k - lo)

    return {
        "n": len(s),
        "min": round(s[0], 6),
        "p10": round(q(0.10), 6),
        "median": round(q(0.5), 6),
        "p90": round(q(0.90), 6),
        "max": round(s[-1], 6),
        "mean": round(statistics.fmean(s), 6),
    }


# --------------------------------------------------------------------------- S11


def s11_year(c: httpx.Client, year: int) -> dict[str, Any]:
    zip_path = WORK / f"COTAHIST_A{year}.ZIP"
    meta = download(c, COTAHIST_URL.format(year=year), zip_path)
    result: dict[str, Any] = {"year": year, "download": meta}
    if not meta.get("ok"):
        return result

    t0 = time.monotonic()
    report = validate_cotahist(zip_path)
    result["validate"] = {
        "ok": report.ok,
        "line_count": report.line_count,
        "header_ok": report.header_ok,
        "trailer_total": report.trailer_total,
        "count_match": report.count_match,
        "trailer_includes_header": report.trailer_includes_header,
        "bad_width_count": report.bad_width_count,
        "bad_numeric_count": report.bad_numeric_count,
        "bad_width_sample": [
            {"line": b.line_no, "kind": b.kind, "excerpt": b.excerpt} for b in report.bad_width[:5]
        ],
        "bad_numeric_sample": [
            {"line": b.line_no, "kind": b.kind, "excerpt": b.excerpt}
            for b in report.bad_numeric[:5]
        ],
        "errors": [e.message for e in report.errors],
        "counts_by_market": dict(sorted(report.counts_by_market.items())),
        "seconds": round(time.monotonic() - t0, 1),
    }

    # Passada própria: o `iter_cotahist` LEVANTA na 1ª linha torta de mercado
    # guardado; aqui contamos todas, que é a pergunta ("o prepare aguenta?").
    t0 = time.monotonic()
    width = Counter()
    parse_fail_kept: list[dict[str, Any]] = []
    parse_fail_kept_count = 0
    sessions: set[date] = set()
    out_of_order = 0
    last_date: date | None = None
    style_by_side: dict[str, Counter] = {"C": Counter(), "P": Counter()}
    series: set[tuple[str, date | None]] = set()
    series_style: dict[tuple[str, date | None], set] = defaultdict(set)
    weekly_rows = 0
    quote_factor = Counter()
    strike_zero = 0
    option_isins: Counter = Counter()
    spot_isins: set[str] = set()
    ohlc_violations = 0
    vol_by_ticker_day: dict[str, dict[date, int]] = defaultdict(dict)
    ticker_isin: dict[str, str] = {}
    trades_cap = 0
    max_trades = 0
    rows_kept = 0

    with zipfile.ZipFile(zip_path) as archive:
        member = archive.namelist()[0]
        with archive.open(member) as binary:
            for line_no, raw in enumerate(binary, start=1):
                line_b = raw.rstrip(b"\r\n")
                width[len(line_b)] += 1
                line = line_b.decode("latin-1")
                market = line[24:27]
                if line[:2] == "01" and market not in KEPT_MARKETS:
                    continue
                try:
                    row = parse_line(line)
                except CotahistParseError as exc:
                    if line[:2] == "01":
                        parse_fail_kept_count += 1
                        if len(parse_fail_kept) < 5:
                            parse_fail_kept.append(
                                {"line": line_no, "market": market, "message": exc.message[:160]}
                            )
                    continue
                if row is None:
                    continue
                rows_kept += 1
                sessions.add(row.refdate)
                if last_date is not None and row.refdate < last_date:
                    out_of_order += 1
                last_date = row.refdate
                if row.tpmerc in ("010", "020") or row.tpmerc in OPTION_MARKETS:
                    if not (row.low <= row.open <= row.high and row.low <= row.close <= row.high):
                        ohlc_violations += 1
                if row.trades > max_trades:
                    max_trades = row.trades
                if row.trades == 99_999:
                    trades_cap += 1
                if row.tpmerc in ("010", "020"):
                    spot_isins.add(row.isin_underlying)
                if row.tpmerc == "010":
                    day_map = vol_by_ticker_day[row.ticker]
                    day_map[row.refdate] = day_map.get(row.refdate, 0) + row.volume
                    ticker_isin[row.ticker] = row.isin_underlying
                if row.tpmerc in OPTION_MARKETS:
                    key = (row.ticker, row.maturity)
                    series.add(key)
                    series_style[key].add(row.style)
                    style_by_side[row.side or "?"][row.style or "null"] += 1
                    if re.search(r"(?<=\d)W\d+$", row.ticker):
                        weekly_rows += 1
                    quote_factor[row.quote_factor] += 1
                    if row.strike == 0:
                        strike_zero += 1
                    option_isins[row.isin_underlying] += 1

    os.remove(zip_path)

    ordered = sorted(sessions)
    last20 = ordered[-UNIVERSE_WINDOW:]
    universe = []
    for ticker, by_day in vol_by_ticker_day.items():
        total = sum(by_day.get(d, 0) for d in last20)
        if last20 and total / len(last20) >= UNIVERSE_MIN_VOLUME_CENTS:
            universe.append(ticker)
    universe_with_options = [t for t in universe if option_isins.get(ticker_isin.get(t, ""), 0)]
    conflicting = sum(1 for s in series_style.values() if len(s - {None}) > 1)
    option_rows = sum(option_isins.values())
    unmatched_isin_rows = sum(n for isin, n in option_isins.items() if isin not in spot_isins)

    result["scan"] = {
        "rows_kept_markets": rows_kept,
        "line_width_counts": {str(k): v for k, v in sorted(width.items())},
        "parse_fail_kept_markets": parse_fail_kept_count,
        "parse_fail_sample": parse_fail_kept,
        "sessions": len(ordered),
        "first_session": ordered[0].isoformat() if ordered else None,
        "last_session": ordered[-1].isoformat() if ordered else None,
        "date_drops_in_file_order": out_of_order,
        "option_rows": option_rows,
        "option_series": len(series),
        "option_underlying_isins": len(option_isins),
        "option_rows_isin_without_spot": unmatched_isin_rows,
        "style_rows_by_side": {k: dict(v) for k, v in style_by_side.items()},
        "style_null_pct_of_option_rows": pct(
            sum(v.get("null", 0) for v in style_by_side.values()), option_rows
        ),
        "series_with_conflicting_style": conflicting,
        "put_american_rows": style_by_side["P"].get("A", 0),
        "weekly_rows": weekly_rows,
        "quote_factor_option_rows": {str(k): v for k, v in sorted(quote_factor.items())},
        "option_strike_zero_rows": strike_zero,
        "ohlc_violations": ohlc_violations,
        "trades_max": max_trades,
        "trades_eq_99999": trades_cap,
        "universe_last_session": len(universe),
        "universe_with_options": len(universe_with_options),
        "liquid15_in_universe": sorted(t for t in LIQUID_15 if t in universe),
        "seconds": round(time.monotonic() - t0, 1),
    }
    return result


def s11(c: httpx.Client) -> dict[str, Any]:
    years = {}
    for year in YEARS:
        print(f"S11 {year} …", flush=True)
        years[str(year)] = s11_year(c, year)
        scan = years[str(year)].get("scan", {})
        val = years[str(year)].get("validate", {})
        print(
            f"  ok={val.get('ok')} linhas={val.get('line_count')} "
            f"torta_guardada={scan.get('parse_fail_kept_markets')} "
            f"séries={scan.get('option_series')} sessões={scan.get('sessions')} "
            f"universo={scan.get('universe_last_session')}",
            flush=True,
        )
    passed = all(
        y.get("validate", {}).get("ok") and y.get("scan", {}).get("parse_fail_kept_markets") == 0
        for y in years.values()
    )
    return {
        "criterion": "todo ano baixa e valida com as regras atuais ou com regra nova medida",
        "years": years,
        "verdict": "passa" if passed else "precisa de regra nova (ver anos com falha)",
    }


# --------------------------------------------------------------------------- S12


def _sgs11(c: httpx.Client, start: date, end: date) -> dict[date, float]:
    resp = c.get(
        SGS11,
        params={
            "formato": "json",
            "dataInicial": start.strftime("%d/%m/%Y"),
            "dataFinal": end.strftime("%d/%m/%Y"),
        },
    )
    resp.raise_for_status()
    out = {}
    for item in resp.json():
        d = datetime.strptime(item["data"], "%d/%m/%Y").date()
        out[d] = float(item["valor"])
    return out


def s12(c: httpx.Client) -> dict[str, Any]:
    con = duckdb.connect()
    rates = con.execute(
        "select refdate, du, rate_annual from read_parquet($p) where source = 'b3_reference' "
        "order by refdate, du",
        {"p": str(LAKE / "rates_di" / "*" / "*.parquet")},
    ).fetchall()
    curves: dict[date, list[tuple[int, float]]] = defaultdict(list)
    for refdate, du, rate in rates:
        curves[refdate].append((int(du), float(rate)))
    sessions = sorted(curves)
    if not sessions:
        return {"verdict": "sem sessão com b3_reference no lake"}
    selic_daily = _sgs11(c, sessions[0], sessions[-1])

    year = sessions[-1].year
    raw = str(LAKE / "raw_cotahist" / f"year={year}" / "part-0.parquet")
    ms = str(LAKE / "metrics_series" / f"year={year}" / "part-0.parquet")
    mt = str(LAKE / "metrics_term" / f"year={year}" / "part-0.parquet")
    con.execute(
        "create table und as "
        "with spot as (select refdate, isin_underlying, "
        "  arg_max(ticker, case tpmerc when '010' then 2 else 1 end) as underlying "
        "  from read_parquet($raw) where tpmerc in ('010','020') group by 1, 2) "
        "select distinct o.refdate, o.ticker, s.underlying from read_parquet($raw) o "
        "join spot s using (refdate, isin_underlying) where o.tpmerc in ('070','080')",
        {"raw": raw},
    )
    per_series: list[dict[str, Any]] = []
    sanity_diffs: list[float] = []
    per_session = {}
    for day in sessions:
        rows = con.execute(
            "select s.ticker, s.side, s.strike, s.t, s.mid, s.quote_factor, s.iv, s.delta, "
            "  t.forward, t.forward_method "
            "from read_parquet($ms) s join und u on u.refdate = s.refdate and u.ticker = s.ticker "
            "join read_parquet($mt) t on t.refdate = s.refdate and t.underlying = u.underlying "
            "  and t.maturity = s.maturity "
            "where s.refdate = $d and s.iv is not null and s.t > 0 and t.forward is not null",
            {"ms": ms, "mt": mt, "d": day},
        ).fetchall()
        prior = [d for d in selic_daily if d <= day]
        if not prior:
            continue
        daily = selic_daily[max(prior)]
        selic_annual = ((1 + daily / 100.0) ** 252 - 1) * 100.0
        diffs_all, diffs_atm = [], []
        for ticker, side, strike, t, mid, qf, iv, delta, fwd, method in rows:
            du = round(t * 252)
            log_df = log_df_interp_or_none(du, curves[day]) if du > 0 else 0.0
            if log_df is None:
                continue
            df_curve = math.exp(log_df)
            df_selic = discount_factor(selic_annual, t)
            iv_curve = implied_vol(float(mid), float(fwd), float(strike), t, df_curve,
                                   is_call=side == "C")
            iv_selic = implied_vol(float(mid), float(fwd), float(strike), t, df_selic,
                                   is_call=side == "C")
            if iv_curve is None or iv_selic is None:
                continue
            sanity_diffs.append(abs(iv_curve * 100 - iv))
            d = (iv_selic - iv_curve) * 100.0
            diffs_all.append(d)
            atm = delta is not None and 0.4 <= abs(delta) <= 0.6 and 15 <= du <= 45
            if atm:
                diffs_atm.append(d)
            per_series.append(
                {"du": du, "d_iv_pts": d, "atm30": atm, "method": method,
                 "df_curve": df_curve, "df_selic": df_selic}
            )
        per_session[day.isoformat()] = {
            "selic_annual_pct": round(selic_annual, 6),
            "curve_rate_du20_pct": next((r for du, r in curves[day] if du >= 20), None),
            "series": len(diffs_all),
            "d_iv_pts_all": quantiles(diffs_all),
            "d_iv_pts_atm30": quantiles(diffs_atm),
        }
    by_bucket = defaultdict(list)
    for r in per_series:
        b = "0-20" if r["du"] <= 20 else "21-60" if r["du"] <= 60 else "61-126" if r["du"] <= 126 else ">126"
        by_bucket[b].append(abs(r["d_iv_pts"]))
    atm_abs = [abs(r["d_iv_pts"]) for r in per_series if r["atm30"]]
    median_atm = statistics.median(atm_abs) if atm_abs else None
    methods = Counter(r["method"] for r in per_series)
    return {
        "criterion": "mediana |ΔIV ATM ~30du| ≤ 0,3 vol point (proposta do contrato §6)",
        "sessions": [d.isoformat() for d in sessions],
        "sanity_recompute_vs_stored_abs_pts": quantiles(sanity_diffs),
        "per_session": per_session,
        "abs_d_iv_pts_by_du_bucket": {k: quantiles(v) for k, v in sorted(by_bucket.items())},
        "abs_d_iv_pts_atm30": quantiles(atm_abs),
        "forward_methods_in_sample": dict(methods),
        "note": (
            "O forward é mantido (o de metrics_term). Forward por cruzamento não usa DF; "
            "forward 'carry' usa, então nele o erro real é maior que o medido aqui."
        ),
        "lake_rate_source_history": "selic_flat em 2024-01-02..2026-11-18 (721 sessões)",
        "verdict": (
            None if median_atm is None
            else ("passa" if median_atm <= 0.3 else "não passa: registrar como limitação")
        ),
    }


# --------------------------------------------------------------------------- S12b

TAXASWAP_URL = "https://www.b3.com.br/pesquisapregao/download?filelist=TS{yymmdd}.ex_,"


def taxaswap_pre(c: httpx.Client, day: date) -> tuple[int, list[tuple[int, int, float]]]:
    """Curva DI x pré (`DIxPRE`, código `PRE`) do arquivo TaxaSwap da B3 numa data.

    O download é um ZIP que contém `TSAAMMDD.ex_` — um **executável autoextraível**
    (começa com `MZ`). NUNCA executar: o ZIP vem anexado ao fim do executável e o
    `zipfile` do Python o lê direto (procura o diretório central no fim do arquivo).
    Layout medido em 05/12/2026 (`TaxaSwap.txt`, latin-1, largura fixa):
    `[11:19]` data AAAAMMDD, `[21:26]` código (`PRE  `), `[26:41]` descrição
    (`DIxPRE`), `[41:46]` dias corridos, `[46:51]` dias úteis, `[51]` sinal,
    `[52:66]` taxa % a.a. com 7 decimais implícitos, `[66]` F (vértice de
    vencimento) / M (interpolado). Devolve (http, [(du, dc, taxa_pct)]).
    """
    resp = c.get(TAXASWAP_URL.format(yymmdd=day.strftime("%y%m%d")))
    if resp.status_code != 200 or not resp.content.startswith(b"PK"):
        return resp.status_code, []
    import io

    outer = zipfile.ZipFile(io.BytesIO(resp.content))
    inner = outer.read(outer.namelist()[0])
    text = zipfile.ZipFile(io.BytesIO(inner)).read("TaxaSwap.txt").decode("latin-1")
    nodes = []
    for line in text.splitlines():
        if line[26:41].strip() != "DIxPRE":
            continue
        sign = -1.0 if line[51] == "-" else 1.0
        nodes.append((int(line[46:51]), int(line[41:46]), sign * int(line[52:66]) / 1e7))
    return 200, nodes


def s12b(c: httpx.Client) -> dict[str, Any]:
    """Curva PRE histórica (TaxaSwap) × Selic plana, 2015–2026, 1º pregão de cada mês."""
    selic: dict[date, float] = {}
    for start, end in ((date(2015, 1, 1), date(2020, 12, 31)), (date(2021, 1, 1), date(2026, 12, 4))):
        selic.update(_sgs11(c, start, end))
    selic_days = sorted(selic)
    # Conferência do layout: a curva do lake (b3_reference) em 04/12/2026.
    con = duckdb.connect()
    lake = dict(con.execute(
        "select du, rate_annual from read_parquet($p) where refdate = DATE '2026-12-04' "
        "and source = 'b3_reference'", {"p": str(LAKE / "rates_di" / "*" / "*.parquet")}
    ).fetchall())
    status, check_nodes = taxaswap_pre(c, date(2026, 12, 4))
    matched = [abs(r - lake[du]) for du, _, r in check_nodes if du in lake]
    months = []
    by_year: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    missing = []
    for year in range(2015, 2027):
        for month in range(1, 13):
            if date(year, month, 1) > date(2026, 12, 4):
                break
            got = None
            for dd in range(1, 9):
                day = date(year, month, dd)
                if day.weekday() >= 5 or day not in selic:
                    continue
                st, nodes = taxaswap_pre(c, day)
                if nodes:
                    got = (day, nodes)
                    break
            if got is None:
                missing.append(f"{year}-{month:02d}")
                continue
            day, nodes = got
            daily = selic[max(d for d in selic_days if d <= day)]
            flat = ((1 + daily / 100.0) ** 252 - 1) * 100.0
            row = {"date": day.isoformat(), "selic_flat_pct": round(flat, 4), "nodes": len(nodes)}
            for target in (21, 63, 126, 252, 504):
                cand = [r for du, _, r in nodes if du >= target]
                if not cand:
                    continue
                rate = min(((du, r) for du, _, r in nodes if du >= target))[1]
                spread = rate - flat
                t = target / 252
                d_df_pct = (discount_factor(flat, t) / discount_factor(rate, t) - 1) * 100
                row[f"pre_du{target}_pct"] = round(rate, 4)
                row[f"spread_du{target}_pp"] = round(spread, 4)
                row[f"fwd_carry_error_du{target}_pct"] = round(d_df_pct, 4)
                by_year[str(year)][f"du{target}"].append(spread)
            months.append(row)
            print(f"  {day} selic {flat:.2f} pre252 {row.get('pre_du252_pct')}", flush=True)
    summary = {
        y: {k: {"median_pp": round(statistics.median(v), 3), "max_abs_pp": round(max(map(abs, v)), 3)}
            for k, v in sorted(d.items())}
        for y, d in sorted(by_year.items())
    }
    return {
        "layout_check_2026_12_04": {"http": status, "nodes": len(check_nodes),
                                    "lake_nodes": len(lake), "matched": len(matched),
                                    "max_abs_diff_pp": max(matched) if matched else None},
        "months": months,
        "missing_months": missing,
        "spread_pre_minus_selic_by_year": summary,
        "note": (
            "fwd_carry_error = quanto o forward 'carry' (S/DF) muda trocando a Selic plana "
            "pela curva: (DF_selic⁻¹... ) em % do forward; spread positivo = curva acima da Selic."
        ),
    }


# --------------------------------------------------------------------------- S13


def s13(c: httpx.Client) -> dict[str, Any]:
    years: dict[str, Any] = {}
    indexes: dict[int, dict] = {}
    merged_fca: dict[str, str] = {}
    merged_ids: dict[str, str] = {}
    for year in YEARS:
        print(f"S13 {year} …", flush=True)
        info: dict[str, Any] = {}
        paths = {}
        for ds in ("itr", "dfp", "fca"):
            target = WORK / f"{ds}_cia_aberta_{year}.zip"
            meta = download(c, cvm._URL_TEMPLATE[ds].format(year=year), target)
            info[f"{ds}_download"] = {k: meta.get(k) for k in ("http", "bytes", "last_modified", "seconds", "ok")}
            if meta.get("ok"):
                paths[ds] = target
        for ds in ("itr", "dfp"):
            if ds not in paths:
                continue
            first = next(cvm._iter_csv(paths[ds]), {})
            info[f"{ds}_index_columns"] = sorted(first)
        index = cvm._parse_doc_index([p for k, p in paths.items() if k in ("itr", "dfp")])
        info["v1_pairs"] = len(index)
        info["companies"] = len({cd for cd, _ in index})
        refs = Counter(ref.isoformat() for _, ref in index)
        info["refs"] = dict(sorted(refs.items()))
        lags = [(recv - ref).days for (cd, ref), recv in index.items()]
        info["days_ref_to_receipt"] = quantiles([float(x) for x in lags])
        fca_map: dict[str, str] = {}
        if "fca" in paths:
            try:
                member = cvm._fca_member(paths["fca"])
                first = next(cvm._iter_csv(paths["fca"], member=member), {})
                info["fca_member"] = member
                info["fca_columns"] = sorted(first)
                info["fca_rows_sample"] = {k: first.get(k) for k in
                    ("Codigo_Negociacao", "Mercado", "Data_Fim_Negociacao", "CNPJ_Companhia")}
                fca_map = cvm._parse_fca([paths["fca"]])
            except Exception as exc:  # noqa: BLE001 - sondagem registra o motivo
                info["fca_error"] = repr(exc)
        info["fca_tickers"] = len(fca_map)
        merged_fca.update(fca_map)
        indexes[year] = index
        ids = cvm._parse_company_ids([p for k, p in paths.items() if k in ("itr", "dfp")])
        merged_ids.update(ids)
        coverage = {}
        for ticker in LIQUID_15:
            cnpj = fca_map.get(ticker) or fca_map.get(ticker[:-1])
            cd = ids.get(cvm._digits(cnpj)) if cnpj else None
            year_refs = sorted(ref.isoformat() for (k, ref) in index if k == cd and ref.year == year)
            coverage[ticker] = {"cd_cvm": cd, "via_fca_do_ano": bool(cnpj), "refs": year_refs}
        info["liquid15"] = coverage
        info["liquid15_with_4_refs"] = sum(1 for v in coverage.values() if len(v["refs"]) >= 4)
        for p in paths.values():
            os.remove(p)
        years[str(year)] = info
        print(f"  pares v1={info['v1_pairs']} cias={info['companies']} "
              f"15 líquidos com 4 refs={info['liquid15_with_4_refs']}", flush=True)
    merged = {}
    for year, index in indexes.items():
        cover = {}
        for ticker in LIQUID_15:
            cnpj = merged_fca.get(ticker) or merged_fca.get(ticker[:-1])
            cd = merged_ids.get(cvm._digits(cnpj)) if cnpj else None
            cover[ticker] = sum(1 for (k, ref) in index if k == cd and ref.year == year)
        merged[str(year)] = {"with_4_refs": sum(1 for v in cover.values() if v >= 4),
                             "refs_per_ticker": cover}
    return {
        "criterion": "layout reconhecido; cobertura medida por ano",
        "liquid15_with_fca_merged_2015_2023": merged,
        "years": years,
        "note": "DFP do ano A traz o 31/12 de A (entregue em A+1); ITR traz 31/03, 30/06, 30/09.",
    }


# --------------------------------------------------------------------------- S14


def s14(_: httpx.Client) -> dict[str, Any]:
    con = duckdb.connect()
    p = {"p": str(LAKE / "corporate_actions" / "part-0.parquet")}
    by_kind = con.execute(
        "select kind, count(*), min(last_date_prior), max(last_date_prior), "
        "  count(*) filter (where year(last_date_prior) between 2015 and 2023), "
        "  count(*) filter (where price_factor is not null) "
        "from read_parquet($p) group by 1 order by 1", p
    ).fetchall()
    first_seen = con.execute(
        "select min(first_seen_at), max(first_seen_at) from read_parquet($p)", p
    ).fetchone()
    return {
        "criterion": "fonte com histórico, ou registrar 'só B2' para os anos antigos",
        "by_kind": {
            k: {"rows": n, "first": str(a), "last": str(b), "rows_2015_2023": old,
                "with_price_factor": pf}
            for k, n, a, b, old, pf in by_kind
        },
        "first_seen_at_range": [str(x) for x in first_seen],
        "verdict": (
            "dinheiro (dividend/jcp/income) só cobre ~12 meses para trás: anos antigos "
            "ficam só com o B2 (strike); escala (split/bonus/reverse_split) tem história"
        ),
    }


# --------------------------------------------------------------------------- S15


_MONTH_RE = (
    "January|February|March|April|May|June|July|August|September|October|November|December"
)
_FED_MEETING = re.compile(
    rf"({_MONTH_RE})\s+(\d{{1,2}})(?:\s*[-–]\s*(?:({_MONTH_RE})\s+)?(\d{{1,2}}))?"
    r"\s*(\(unscheduled\))?\s*Meeting"
)


def _fed_year(c: httpx.Client, year: int) -> tuple[int, list[dict[str, Any]]]:
    """Reuniões do ano na página histórica do Fed; a decisão é o ÚLTIMO dia."""
    resp = c.get(FED_HIST.format(year=year))
    if resp.status_code != 200:
        return resp.status_code, []
    text = re.sub(r"<[^>]+>", " ", unescape(resp.text))
    found: dict[str, bool] = {}
    for m1, d1, m2, d2, unscheduled in _FED_MEETING.findall(text):
        month = MONTHS[m2 or m1]
        day = int(d2 or d1)
        try:
            iso = date(year, month, day).isoformat()
        except ValueError:
            continue
        found[iso] = found.get(iso, False) or bool(unscheduled)
    # Reunião que atravessa o mês vem abreviada: "Jan/Feb 31-1 Meeting" → decisão no 2º mês.
    abbr = {name[:3]: idx for name, idx in MONTHS.items()}
    for _, m2, d2 in re.findall(
        r"([A-Z][a-z]{2})/([A-Z][a-z]{2})\s+\d{1,2}\s*[-–]\s*(\d{1,2})\s*Meeting", text
    ):
        if m2 in abbr:
            found.setdefault(date(year, abbr[m2], int(d2)).isoformat(), False)
    return 200, [{"date": k, "unscheduled": v} for k, v in sorted(found.items())]


def s15(c: httpx.Client) -> dict[str, Any]:
    out: dict[str, Any] = {}
    # Copom — atas do BCB (dataReferencia = 2º dia = decisão)
    resp = c.get(COPOM_ATAS)
    copom = []
    if resp.status_code == 200:
        for item in resp.json().get("conteudo", []):
            copom.append({"n": item.get("nroReuniao"), "decision": item.get("dataReferencia"),
                          "title": item.get("titulo")})
    copom_since = sorted(x["decision"] for x in copom if x["decision"] and x["decision"] >= "2015-01-01")
    by_year = Counter(d[:4] for d in copom_since)
    out["copom"] = {
        "url": COPOM_ATAS, "http": resp.status_code, "total": len(copom),
        "since_2015": len(copom_since), "by_year": dict(sorted(by_year.items())),
        "first": copom_since[:3], "last": copom_since[-3:],
        "numbers_contiguous": sorted(x["n"] for x in copom if x["decision"] and x["decision"] >= "2015-01-01"),
    }
    nums = out["copom"]["numbers_contiguous"]
    out["copom"]["missing_numbers"] = sorted(set(range(nums[0], nums[-1] + 1)) - set(nums)) if nums else None
    out["copom"].pop("numbers_contiguous")

    fomc: dict[str, Any] = {}
    for year in range(2015, 2021):
        status, days = _fed_year(c, year)
        fomc[str(year)] = {"http": status, "n": len(days), "n_scheduled": sum(1 for d in days if not d["unscheduled"]), "dates": days}
    out["fomc_historical"] = fomc

    resp = c.get(IBGE_IPCA, params={"qtd": 500})
    ipca = parse_ibge(resp.json()) if resp.status_code == 200 else []
    out["ipca_ibge_calendar"] = {
        "http": resp.status_code, "n": len(ipca),
        "first": ipca[0].isoformat() if ipca else None,
        "last": ipca[-1].isoformat() if ipca else None,
        "by_year": dict(sorted(Counter(str(d.year) for d in ipca).items())),
        "note": "o endpoint ignora de/ate; antes de 2017 não há data nesta fonte",
    }
    out["verdict"] = None
    return out


# --------------------------------------------------------------------------- main

PROBES = {"S11": s11, "S12": s12, "S12b": s12b, "S13": s13, "S14": s14, "S15": s15}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="S11,S12,S13,S14,S15")
    ap.add_argument("--out", default=str(OUT_DIR / "f20-fontes-2026-12-05.json"))
    args = ap.parse_args()
    out_path = Path(args.out)
    doc: dict[str, Any] = json.loads(out_path.read_text("utf-8")) if out_path.exists() else {}
    doc.setdefault("script", "backend/scripts/f20_probe.py")
    WORK.mkdir(parents=True, exist_ok=True)
    with client() as c:
        for name in [x.strip() for x in args.only.split(",") if x.strip()]:
            started = time.monotonic()
            print(f"== {name}", flush=True)
            result = PROBES[name](c)
            result["ran_at"] = datetime.now().isoformat(timespec="seconds")
            result["seconds"] = round(time.monotonic() - started, 1)
            doc[name] = result
            out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=1, default=str), "utf-8")
    shutil.rmtree(WORK, ignore_errors=True)
    print(f"gravado {out_path}")


if __name__ == "__main__":
    main()
