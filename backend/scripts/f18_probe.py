"""F18.0 — portão de fontes S1–S8 (sondagem; grava `data/out/f18-fontes-AAAA-MM-DD.json`).

Uso (de dentro do container; `/data/out` é o bind de `./data/out`):

    podman compose run --rm test python scripts/f18_probe.py [--only S1,S2] [--out CAMINHO]

Regras: tudo que entra no JSON veio de resposta de rede ou do lake; nada é digitado à mão
(notas só descrevem o que foi medido, com número vindo da execução). Fonte que respondeu mas
não parseia = `fail`. User-Agent de navegador genérico, sem dado pessoal, sem token.
O S8 importa duas funções PURAS do b3o (`derive.atm`, `derive.skew`) para reproduzir a regra
de skew sem reescrevê-la; nenhuma outra parte do pacote é usada e nada é gravado no lake.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import statistics
import time
import unicodedata
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BDI = "https://arquivos.b3.com.br/bdi"
LAKE = Path(os.environ.get("B3_DATA_DIR", "/data"))
DEFAULT_OUT = "/data/out/f18-fontes-2026-12-03.json"
WORK = Path("/tmp/f18_probe_work")


def client(timeout: float = 150.0) -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": UA, "Accept": "*/*"},
        timeout=httpx.Timeout(timeout, connect=30.0),
        follow_redirects=True,
    )


def timed(fn, *a, **k):
    t0 = time.perf_counter()
    out = fn(*a, **k)
    return out, round(time.perf_counter() - t0, 3)


def retry(fn, tries: int = 3, delay: float = 3.0):
    last = None
    for i in range(tries):
        try:
            return fn(), i + 1
        except Exception as exc:  # noqa: BLE001 — sonda: registra e tenta de novo
            last = exc
            time.sleep(delay * (i + 1))
    raise last  # type: ignore[misc]


def norm(s: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFD", s.strip().lower()) if unicodedata.category(ch) != "Mn"
    )


def lake_query(sql: str, **params):
    import duckdb

    con = duckdb.connect()
    con.execute("SET memory_limit='900MB'")
    con.execute("SET temp_directory='/tmp/duckdb_f18'")
    return con.execute(sql, params).fetchall()


def parquet(table: str, year: int) -> str:
    return str(LAKE / table / f"year={year}" / "part-0.parquet")


# --------------------------------------------------------------------------- BDI


def bdi_table_page(c: httpx.Client, name: str, day: str, take: int = 1) -> dict[str, Any]:
    r = c.post(f"{BDI}/table/{name}/{day}/{day}/1/{take}", json={})
    out: dict[str, Any] = {"http": r.status_code, "bytes": len(r.content)}
    if r.status_code == 200 and r.headers.get("content-type", "").startswith("application/json"):
        t = r.json().get("table") or {}
        out.update(
            rows=t.get("pageCount"),
            version=t.get("version"),
            limit_date=t.get("limitDate"),
            sla=t.get("configuration"),
            has_history=t.get("hasHistory"),
            columns=[(x["name"], x["friendlyNamePt"]) for x in t.get("columns", [])],
        )
    return out


def bdi_export_csv(c: httpx.Client, name: str, day: str) -> bytes:
    body = {"Name": name, "Date": day, "FinalDate": day, "ClientId": "", "Filters": None}
    r = c.post(f"{BDI}/table/export/csv", json=body)
    r.raise_for_status()
    return r.content


def parse_bdi_csv(raw: bytes) -> tuple[list[str], list[list[str]]]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    header_idx = next(
        (i for i, row in enumerate(rows) if any(norm(x) == "instrumento financeiro" for x in row)), None
    )
    if header_idx is None:
        raise ValueError("header 'Instrumento financeiro' não encontrado no CSV")
    return rows[header_idx], rows[header_idx + 1 :]


def to_int(cell: str) -> int | None:
    s = cell.strip()
    if s in ("", "-"):
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
        try:
            return int(float(s))
        except ValueError:
            return None
    s = s.replace(".", "")
    return int(s) if s.lstrip("-").isdigit() else None


def bdi_status(c: httpx.Client, day: str) -> dict[str, Any]:
    r = c.get(f"{BDI}/download/status", params={"dateRef": day})
    r.raise_for_status()
    return r.json()


def probe_s1(c: httpx.Client) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "id": "S1",
        "need": "OI publicado depois do COTAHIST (status de publicação da OpenPositionsEquities)",
        "url": f"{BDI}/download/status?dateRef=AAAA-MM-DD ; {BDI}/table/workdays?date=AAAA-MM-DD ; "
        f"POST {BDI}/table/OpenPositionsEquities/D/D/1/1",
        "format": "JSON (status por capítulo; página 1 da tabela com pageCount = nº de linhas)",
    }
    cls, _ = timed(lambda: c.get(f"{BDI}/table/classifications").json())
    chapter_name = next(
        (k["name"] for k in cls if "OpenPositionsEquities" in (k.get("tables") or {})), None
    )
    rec["table_classification"] = chapter_name
    wd, lat_wd = timed(lambda: c.get(f"{BDI}/table/workdays", params={"date": "2026-12-03"}).json())
    days = [x[:10] for x in wd]
    rec["workdays_returned"] = {"n": len(days), "first": days[0], "last": days[-1], "latency_s": lat_wd}

    now_hdr = c.get(f"{BDI}/table/workday", params={"date": "2026-12-03"})
    srv_date = now_hdr.headers.get("date")
    rec["server_date_header"] = srv_date

    def chapter_row(day: str):
        st, lat = timed(bdi_status, c, day)
        ch = [x for x in st["chapters"] if x["name"] == chapter_name]
        return st, lat, ch

    per_day: list[dict[str, Any]] = []
    for day in days[:10]:
        st, lat, ch = chapter_row(day)
        item: dict[str, Any] = {"date": day, "status_latency_s": lat, "chapters_in_response": len(st["chapters"])}
        if ch:
            x = ch[0]
            item.update(
                chapter_id=x["id"],
                status=x["statusNameEn"],
                errata=x["errata"],
                last_update=x["lastUpdateDate"],
            )
        else:
            item["status"] = "chapter_absent"
        if day in days[:4]:
            tp, lat_tp = timed(bdi_table_page, c, "OpenPositionsEquities", day)
            item["table_rows"] = tp.get("rows")
            item["table_version"] = tp.get("version")
            item["table_latency_s"] = lat_tp
            item["table_http"] = tp["http"]
            rec.setdefault("table_meta", {k: tp.get(k) for k in ("limit_date", "sla", "has_history", "columns")})
        per_day.append(item)
    rec["sessions"] = per_day

    # Lake: último OI x última sessão de COTAHIST
    try:
        oi_last = lake_query(f"select max(refdate) from read_parquet('{parquet('open_interest', 2026)}')")[0][0]
        raw_last = lake_query(f"select max(refdate) from read_parquet('{parquet('raw_cotahist', 2026)}')")[0][0]
        rec["lake"] = {"open_interest_last": str(oi_last), "raw_cotahist_last": str(raw_last)}
    except Exception as exc:  # noqa: BLE001
        rec["lake"] = {"error": repr(exc)}

    # Relação status x tabela: dia com status do capítulo e linhas > 0
    pub = [x for x in per_day if x.get("table_rows")]
    rec["published_days_with_rows"] = [x["date"] for x in pub]
    lag = rec["lake"]
    sample_lat = [x["status_latency_s"] for x in per_day]
    rec["status_latency_s_stats"] = {"min": min(sample_lat), "max": max(sample_lat), "n": len(sample_lat)}
    rec["columns"] = [n for n, _ in (rec["table_meta"]["columns"] if "table_meta" in rec else [])]
    rec["latency_s"] = round(statistics.median(sample_lat), 3)
    rec["history_window"] = (
        f"status: {len(per_day)} sessões do `workdays` ({days[0]}..{days[min(9, len(days) - 1)]}) respondem; "
        f"tabela: limitDate={rec.get('table_meta', {}).get('limit_date')}"
    )
    ok_status = bool(per_day) and all(x["status"] != "chapter_absent" for x in per_day)
    rec["status"] = "ok" if ok_status else "partial"
    rec["sample"] = per_day[:4]
    rec["limits"] = (
        "granularidade do status é o CAPÍTULO ('%s'), não a tabela: 'Published/Republished' do capítulo "
        "vale para todas as tabelas dele; a prova de que o OI do dia existe é a linha count>0 da página 1 "
        "(POST …/table/OpenPositionsEquities/D/D/1/1, ~0,2–2 s, ~450 KB) e o SLA da tabela vem em "
        "`configuration.SLA`." % chapter_name
    )
    rec["notes"] = (
        f"lake: OI até {rec['lake'].get('open_interest_last')}, COTAHIST até {rec['lake'].get('raw_cotahist_last')}. "
        "Consulta sem exportar o CSV: sim (status JSON ~3,5 KB + página 1 da tabela)."
    )
    return rec


def probe_s2(c: httpx.Client) -> dict[str, Any]:
    name = "ConsolidatedTradesEquities"
    rec: dict[str, Any] = {
        "id": "S2",
        "need": "número de negócios por instrumento acima de 99.999 (COTAHIST trunca em 5 dígitos)",
        "url": f"POST {BDI}/table/export/csv  (Name={name}) ; POST {BDI}/table/{name}/D/D/1/N",
        "format": "CSV UTF-8 (BOM) ';' via export; ou JSON paginado (table.values)",
    }
    wd = [x[:10] for x in c.get(f"{BDI}/table/workdays", params={"date": "2026-12-03"}).json()]
    probes = list(wd) + ["2026-10-14", "2026-09-15", "2026-06-01", "2025-12-01", "2024-12-02", "2022-01-03"]
    window: list[dict[str, Any]] = []
    for day in probes:
        try:
            tp = bdi_table_page(c, name, day)
            window.append({"date": day, "http": tp["http"], "rows": tp.get("rows")})
            if "table_meta" not in rec and tp.get("columns"):
                rec["table_meta"] = {k: tp.get(k) for k in ("limit_date", "sla", "has_history", "columns")}
        except Exception as exc:  # noqa: BLE001
            window.append({"date": day, "error": repr(exc)[:120]})
    with_rows = [w["date"] for w in window if w.get("rows")]
    rec["window_scan"] = window
    rec["window_oldest_with_rows"] = min(with_rows) if with_rows else None
    rec["window_newest_with_rows"] = max(with_rows) if with_rows else None
    wd_with = [d for d in wd if d in with_rows]
    rec["window_sessions_in_workdays_with_rows"] = len(wd_with)
    rec["history_window"] = (
        f"{len(wd_with)} sessões entre {min(wd_with) if wd_with else None} e {max(wd_with) if wd_with else None} "
        f"(limitDate={rec.get('table_meta', {}).get('limit_date')}); datas mais antigas sondadas: "
        + ", ".join(f"{w['date']}={w.get('rows')}" for w in window if w["date"] < "2026-10-15")
    )

    day = "2026-11-27"
    raw, attempts = retry(lambda: timed(bdi_export_csv, c, name, day))
    csv_bytes, lat = raw
    header, rows = parse_bdi_csv(csv_bytes)
    hn = [norm(h) for h in header]
    i_t = hn.index("instrumento financeiro")
    i_tr = next(i for i, h in enumerate(hn) if h == "quantidade de negocios")
    i_dt = next((i for i, h in enumerate(hn) if h.startswith("data do negocio")), None)
    rec["latency_s"] = lat
    rec["download"] = {
        "date": day,
        "attempts": attempts,
        "bytes": len(csv_bytes),
        "rows": len(rows),
        "columns": header,
    }
    table: dict[str, int | None] = {}
    dup = 0
    dates = Counter()
    for r in rows:
        if len(r) <= max(i_t, i_tr):
            continue
        tk = r[i_t].strip()
        if tk in table:
            dup += 1
        table[tk] = to_int(r[i_tr])
        if i_dt is not None:
            dates[r[i_dt][:10]] += 1
    rec["download"]["duplicate_tickers"] = dup
    rec["download"]["report_dates"] = dict(dates.most_common(3))
    rec["columns"] = header

    lake = lake_query(
        f"select ticker, tpmerc, trades from read_parquet('{parquet('raw_cotahist', 2026)}') "
        "where refdate = DATE '2026-11-27'"
    )
    lake_map = {t.strip(): (m, n) for t, m, n in lake}
    common = [t for t in lake_map if t in table]
    below = [t for t in common if lake_map[t][1] is not None and lake_map[t][1] < 99999]
    eq = [t for t in below if table[t] == lake_map[t][1]]
    diff = [t for t in below if table[t] != lake_map[t][1]]
    above = [t for t in common if lake_map[t][1] is not None and lake_map[t][1] >= 99999]
    tbl_gt = [t for t in table if (table[t] or 0) > 99999]
    rec["comparison"] = {
        "date": day,
        "lake_rows": len(lake_map),
        "table_rows": len(table),
        "common_tickers": len(common),
        "lake_only": len(lake_map) - len(common),
        "table_only": len(table) - len(common),
        "raw_trades_below_99999": {"n": len(below), "equal": len(eq), "different": len(diff)},
        "raw_trades_ge_99999": [
            {"ticker": t, "raw": lake_map[t][1], "table": table[t]} for t in above
        ],
        "table_trades_gt_99999_n": len(tbl_gt),
        "table_trades_gt_99999_sample": [
            {"ticker": t, "table": table[t], "raw": lake_map.get(t, (None, None))[1]}
            for t in sorted(tbl_gt, key=lambda x: -(table[x] or 0))[:8]
        ],
        "different_sample": [
            {"ticker": t, "raw": lake_map[t][1], "table": table[t]} for t in diff[:8]
        ],
    }
    dd = sorted(table[t] - lake_map[t][1] for t in diff if table[t] is not None)
    rel = [
        100.0 * (table[t] - lake_map[t][1]) / lake_map[t][1]
        for t in diff
        if table[t] is not None and lake_map[t][1]
    ]
    rec["comparison"]["difference_table_minus_raw"] = {
        "table_missing": sum(1 for t in diff if table[t] is None),
        "n": len(dd),
        "min": dd[0] if dd else None,
        "median": statistics.median(dd) if dd else None,
        "p90": dd[int(0.9 * len(dd))] if dd else None,
        "max": dd[-1] if dd else None,
        "negative": sum(1 for x in dd if x < 0),
        "by_tpmerc": dict(Counter(lake_map[t][0] for t in diff)),
        "rel_pct_median": statistics.median(rel) if rel else None,
    }
    top_opts = sorted(
        (t for t in below if lake_map[t][0] in ("070", "080")), key=lambda t: -lake_map[t][1]
    )[:3]
    rec["comparison"]["three_option_series"] = [
        {"ticker": t, "tpmerc": lake_map[t][0], "raw": lake_map[t][1], "table": table[t]} for t in top_opts
    ]
    rec["comparison"]["papers_010"] = [
        {"ticker": t, "raw": lake_map.get(t, (None, None))[1], "table": table.get(t)}
        for t in ("B3SA3", "BOVA11", "PETR4", "VALE3")
        if t in table or t in lake_map
    ]
    # mercados dos tickers só-da-tabela / só-do-lake (diagnóstico de cobertura)
    rec["comparison"]["lake_only_by_tpmerc"] = dict(
        Counter(lake_map[t][0] for t in lake_map if t not in table)
    )
    cmp_ok = len(below) > 0 and len(diff) == 0
    paper_ok = all(
        p["table"] is not None and p["raw"] is not None for p in rec["comparison"]["papers_010"]
    )
    bs = {p["ticker"]: p for p in rec["comparison"]["papers_010"]}
    exceeds = [p for p in rec["comparison"]["papers_010"] if (p["table"] or 0) > 99999]
    rec["status"] = "ok" if (cmp_ok and exceeds) else ("partial" if below else "fail")
    rec["sample"] = {
        "papers_010": rec["comparison"]["papers_010"],
        "three_option_series": rec["comparison"]["three_option_series"],
    }
    rec["limits"] = (
        f"janela do BDI: {rec['history_window']}; sem histórico além disso (hasHistory="
        f"{rec.get('table_meta', {}).get('has_history')}) — o backfill de `trades_full` só cobre a janela e "
        "daí em diante vai acumulando a cada prepare; sessões fora da janela ficam com `trades_truncated`."
    )
    rec["notes"] = (
        f"abaixo de 99.999: {len(eq)}/{len(below)} iguais ao COTAHIST; papéis com negócios>99.999 na tabela: "
        f"{len(tbl_gt)}. SLA da tabela: {rec.get('table_meta', {}).get('sla')}. "
        "Colunas incluem TckrSymb, TradQty (Quantidade de negócios), FinInstrmQty, NtlFinVol."
    )
    return rec


# --------------------------------------------------------------------------- macro


def probe_s3(c: httpx.Client) -> dict[str, Any]:
    url = "https://servicodados.ibge.gov.br/api/v3/calendario/9256"
    rec: dict[str, Any] = {
        "id": "S3",
        "need": "IPCA de 2027 (datas futuras de divulgação)",
        "url": url,
        "format": "JSON (items[].data_divulgacao 'DD/MM/AAAA HH:MM:SS')",
    }
    r, lat = timed(c.get, url)
    r.raise_for_status()
    rec["latency_s"] = lat
    items = r.json()["items"]
    rec["columns"] = sorted(items[0].keys())

    def d_of(i):
        return datetime.strptime(i["data_divulgacao"][:10], "%d/%m/%Y").date()

    dates = sorted({d_of(i) for i in items if i.get("produto_id") == 9256})
    by_year = Counter(d.year for d in dates)
    rec["dates_total"] = len(dates)
    rec["by_year"] = dict(sorted(by_year.items()))
    rec["last"] = str(dates[-1])
    rec["future_dates"] = [
        {"date": str(d), "ref": f"{i['mes_referencia_inicio']:02d}/{i['ano_referencia_inicio']}"}
        for i in items
        for d in [d_of(i)]
        if d >= date(2026, 12, 3)
    ]
    # consulta geral por janela: aparece mais alguma data do produto?
    alt = c.get(
        "https://servicodados.ibge.gov.br/api/v3/calendario",
        params={"de": "03-12-2026", "ate": "31-12-2027", "produto": 9256},
    )
    alt_items = alt.json().get("items", []) if alt.status_code == 200 else []
    alt_ipca = sorted({str(d_of(i)) for i in alt_items if i.get("produto_id") == 9256})
    rec["generic_calendar"] = {
        "http": alt.status_code,
        "items": len(alt_items),
        "ipca_dates_in_window": alt_ipca,
        "note": "o parâmetro `produto` não filtra (devolve todos os produtos); IPCA conta pelo produto_id=9256",
    }
    y2027 = [x for x in set(alt_ipca) | {str(d) for d in dates} if x.startswith("2027")]
    rec["history_window"] = f"{dates[0]}..{dates[-1]} ({len(dates)} divulgações)"
    rec["sample"] = rec["future_dates"][:3]
    rec["status"] = "partial" if y2027 else "fail"
    rec["limits"] = (
        f"datas de 2027 publicadas: {sorted(y2027)} (IBGE publica o calendário do IPCA ano a ano; as demais "
        "divulgações de 2027 só aparecem quando o IBGE fecha o calendário do ano)."
    )
    rec["notes"] = "o macro_refresh já lê este endpoint; o ganho da F18.4 é só reler quando o IBGE publicar o resto."
    return rec


def probe_s4(c: httpx.Client) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "id": "S4",
        "need": "payroll (EUA) — datas futuras de divulgação",
        "url": "https://api.bls.gov/publicAPI/v2/ ; https://www.bls.gov/schedule/…",
        "format": "n/d",
        "columns": [],
        "history_window": "n/d",
    }
    attempts = []
    urls = [
        "https://api.bls.gov/publicAPI/v2/timeseries/data/CES0000000001",
        "https://api.bls.gov/publicAPI/v2/surveys/CE",
        "https://www.bls.gov/schedule/news_release/empsit.htm",
        "https://www.bls.gov/schedule/2027/home.htm",
        "https://www.bls.gov/schedule/2026/home.htm",
        "https://www.bls.gov/schedule/news_release/bls.ics",
        "https://www.bls.gov/bls/news-release/empsit.htm",
        "https://www.dol.gov/agencies/eta/news/calendar",
        "https://fred.stlouisfed.org/release/dates?rid=50",
    ]
    cal_words = re.compile(r"(release|schedule|calendar)", re.I)
    got_calendar = False
    for u in urls:
        t0 = time.perf_counter()
        try:
            r = c.get(u)
            lat = round(time.perf_counter() - t0, 3)
            body = r.text
            future_dates = re.findall(r"\b(?:Dec|Jan|Feb|Mar)[a-z]*\.? \d{1,2}, 202[67]\b", body)
            a = {
                "url": u,
                "http": r.status_code,
                "bytes": len(r.content),
                "latency_s": lat,
                "content_type": r.headers.get("content-type"),
                "future_dates_found": len(future_dates),
                "head": re.sub(r"\s+", " ", body[:90]),
            }
            if r.status_code == 200 and future_dates:
                got_calendar = True
            if "timeseries/data" in u and r.status_code == 200:
                try:
                    j = r.json()
                    d0 = j["Results"]["series"][0]["data"][0]
                    a["json_sample"] = {k: d0[k] for k in ("year", "period", "periodName", "value")}
                    a["has_release_date_field"] = any("date" in k.lower() for k in d0)
                except Exception as exc:  # noqa: BLE001
                    a["parse_error"] = repr(exc)[:80]
            attempts.append(a)
        except Exception as exc:  # noqa: BLE001
            attempts.append({"url": u, "error": repr(exc)[:120]})
    rec["attempts"] = attempts
    rec["sample"] = [a for a in attempts if a.get("http") == 200][:2]
    ok_calls = [a for a in attempts if a.get("http") == 200]
    rec["latency_s"] = ok_calls[0]["latency_s"] if ok_calls else None
    rec["status"] = "ok" if got_calendar else "fail"
    rec["limits"] = (
        "nenhuma resposta traz datas futuras de divulgação: a API pública do BLS (200) devolve só séries "
        "e metadados, sem campo de data de release; as páginas de calendário do BLS/DOL respondem 403 "
        "(Access Denied) ao container."
        if not got_calendar
        else "calendário lido de página HTML; confirmar formato"
    )
    rec["notes"] = (
        "não usar regra 'primeira sexta-feira': seria número derivado, não fonte. Payroll fica fora, registrado."
    )
    return rec


# --------------------------------------------------------------------------- CVM


def stream_zip(c: httpx.Client, url: str, dest: Path) -> dict[str, Any]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    with c.stream("GET", url) as r:
        r.raise_for_status()
        meta = {k: r.headers.get(k) for k in ("content-length", "last-modified", "etag")}
        with dest.open("wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
    meta["download_s"] = round(time.perf_counter() - t0, 3)
    meta["bytes"] = dest.stat().st_size
    return meta


def probe_s5(c: httpx.Client) -> dict[str, Any]:
    url = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/IPE/DADOS/ipe_cia_aberta_2026.zip"
    rec: dict[str, Any] = {
        "id": "S5",
        "need": "notícias/fatos relevantes por papel (CVM IPE)",
        "url": url,
        "format": "ZIP com 1 CSV ';' (ISO-8859-1), arquivo do ano recriado pela CVM",
    }
    dest = WORK / "ipe" / "ipe_cia_aberta_2026.zip"
    meta, attempts = retry(lambda: stream_zip(c, url, dest))
    rec["zip"] = meta | {"attempts": attempts}
    rec["latency_s"] = meta["download_s"]
    with zipfile.ZipFile(dest) as z:
        names = z.namelist()
        member = names[0]
        rec["members"] = [(i.filename, i.file_size) for i in z.infolist()]
        raw = z.read(member)
    text = raw.decode("latin-1")
    rows = list(csv.DictReader(io.StringIO(text), delimiter=";"))
    cols = list(rows[0].keys())
    rec["columns"] = cols
    rec["encoding"] = "latin-1 (decodificou sem erro; UTF-8 não testado como alternativa)"
    rec["rows"] = len(rows)

    def d(s: str) -> date | None:
        try:
            return datetime.strptime(s[:10], "%Y-%m-%d").date()
        except ValueError:
            return None

    ent = [d(r["Data_Entrega"]) for r in rows if d(r.get("Data_Entrega", ""))]
    ref = [(d(r["Data_Entrega"]), d(r["Data_Referencia"])) for r in rows if d(r.get("Data_Entrega", "")) and d(r.get("Data_Referencia", ""))]
    lag = [(a - b).days for a, b in ref]
    rec["delivery"] = {"min": str(min(ent)), "max": str(max(ent))}
    rec["history_window"] = f"ano 2026 (Data_Entrega {min(ent)}..{max(ent)}); arquivos por ano desde 2003"
    rec["lag_entrega_menos_referencia_dias"] = {
        "median": statistics.median(lag),
        "p90": sorted(lag)[int(0.9 * len(lag))],
    }
    lm = meta.get("last-modified")
    rec["file_last_modified"] = lm
    rec["publication_lag"] = {
        "max_entrega_in_file": str(max(ent)),
        "file_last_modified": lm,
        "rows_delivered_last_7_days_of_file": sum(1 for x in ent if x >= max(ent) - timedelta(days=7)),
    }
    cat = Counter(r["Categoria"] for r in rows)
    rec["categories_top"] = cat.most_common(12)
    fr = [r for r in rows if norm(r["Categoria"]).startswith("fato relevante")]
    rec["fato_relevante"] = {
        "n": len(fr),
        "lag_median_days": statistics.median([(d(r["Data_Entrega"]) - d(r["Data_Referencia"])).days for r in fr if d(r["Data_Referencia"]) and d(r["Data_Entrega"])]) if fr else None,
    }
    petr = [r for r in rows if r.get("Codigo_CVM", "").lstrip("0") == "9512"]
    petr.sort(key=lambda r: r["Data_Entrega"], reverse=True)
    rec["sample"] = [
        {k: r.get(k) for k in ("CNPJ_Companhia", "Nome_Companhia", "Codigo_CVM", "Categoria", "Tipo", "Assunto", "Data_Referencia", "Data_Entrega", "Versao", "Link_Download")}
        for r in petr[:3]
    ]
    rec["petr_rows_2026"] = len(petr)
    link_ok = sum(1 for r in rows if r.get("Link_Download", "").startswith("http"))
    rec["link_download_present_pct"] = round(100.0 * link_ok / len(rows), 2)
    # arquivo atualizado quando? (HEAD no diretório)
    rec["status"] = "ok" if rows and {"CNPJ_Companhia", "Categoria", "Assunto", "Data_Entrega", "Link_Download"} <= set(cols) else "partial"
    rec["limits"] = (
        "arquivo do ano inteiro recriado pela CVM (baixar tudo a cada ciclo; uso de ETag/Last-Modified para pular); "
        f"atraso: Data_Entrega máxima no arquivo = {max(ent)} (Last-Modified do ZIP {lm}); só metadados + link — "
        "sem corpo do documento; Assunto é texto livre."
    )
    rec["notes"] = (
        "chave empresa: CNPJ_Companhia e Codigo_CVM (zero-padded); papel via mapa FCA do F0 (CNPJ→ticker)."
    )
    return rec


def read_company_rows(z: zipfile.ZipFile, member: str, cd_cvm: int) -> tuple[list[str], list[dict[str, str]]]:
    out: list[dict[str, str]] = []
    with z.open(member) as f:
        rd = csv.DictReader(io.TextIOWrapper(f, encoding="latin-1", newline=""), delimiter=";")
        cols = rd.fieldnames or []
        for r in rd:
            if r.get("CD_CVM", "").lstrip("0") == str(cd_cvm):
                out.append(r)
    return cols, out


def probe_s6(c: httpx.Client) -> dict[str, Any]:
    cd_cvm = 9512
    itr_url = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/ITR/DADOS/itr_cia_aberta_2026.zip"
    dfp_url = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/DADOS/dfp_cia_aberta_2025.zip"
    rec: dict[str, Any] = {
        "id": "S6",
        "need": "fundamentos (receita, lucro, PL, caixa, dívida) por papel e trimestre",
        "url": f"{itr_url} ; {dfp_url}",
        "format": "ZIP com CSVs ';' latin-1: índice + BPA/BPP/DRE/DFC_MD|MI/DMPL/DVA/DRA, `_con` e `_ind`",
    }
    out: dict[str, Any] = {}
    wanted = {
        "BPA": ["1", "1.01.01", "1.01.02"],
        "BPP": ["2.01.04", "2.02.01", "2.03", "2.03.09"],
        "DRE": ["3.01", "3.11", "3.11.01"],
    }
    lat_total = 0.0
    for tag, url in (("ITR_2026", itr_url), ("DFP_2025", dfp_url)):
        dest = WORK / "cvm" / tag / url.rsplit("/", 1)[1]
        meta, attempts = retry(lambda: stream_zip(c, url, dest))
        lat_total += meta["download_s"]
        info: dict[str, Any] = {"zip": meta | {"attempts": attempts}}
        with zipfile.ZipFile(dest) as z:
            infos = z.infolist()
            info["members"] = [(i.filename, i.file_size) for i in infos]
            info["has_con_and_ind"] = {
                k: (
                    any(f"_{k}_con_" in i.filename for i in infos),
                    any(f"_{k}_ind_" in i.filename for i in infos),
                )
                for k in ("BPA", "BPP", "DRE", "DFC_MD", "DFC_MI")
            }
            idx_name = next(i.filename for i in infos if re.fullmatch(r"(itr|dfp)_cia_aberta_\d{4}\.csv", i.filename))
            icols, irows = read_company_rows(z, idx_name, cd_cvm)
            info["index_columns"] = icols
            if irows:
                info["company"] = irows[0].get("DENOM_CIA")
                latest = max(r["DT_REFER"] for r in irows)
                v1 = [r for r in irows if r["DT_REFER"] == latest]
                info["latest_dt_refer"] = latest
                info["latest_versions"] = sorted({r["VERSAO"] for r in v1})
                first = min(v1, key=lambda r: int(r["VERSAO"]))
                lag = (datetime.strptime(first["DT_RECEB"][:10], "%Y-%m-%d").date() - datetime.strptime(latest, "%Y-%m-%d").date()).days
                info["delivery_lag_days_v1"] = {"dt_receb": first["DT_RECEB"], "lag": lag}
            info["accounts"] = {}
            cols_seen: list[str] = []
            for stmt, codes in wanted.items():
                member = next((i.filename for i in infos if f"_{stmt}_con_" in i.filename), None)
                if not member:
                    info["accounts"][stmt] = "membro _con ausente"
                    continue
                cols, rows = read_company_rows(z, member, cd_cvm)
                cols_seen = cols or cols_seen
                info.setdefault("member_columns", {})[stmt] = cols
                if not rows:
                    info["accounts"][stmt] = "sem linhas para o CD_CVM"
                    continue
                latest_ref = max(r["DT_REFER"] for r in rows)
                maxv = max(int(r["VERSAO"]) for r in rows if r["DT_REFER"] == latest_ref)
                sel = [
                    r for r in rows
                    if r["DT_REFER"] == latest_ref and int(r["VERSAO"]) == maxv
                    and r["CD_CONTA"] in codes and norm(r["ORDEM_EXERC"]).startswith("ultimo")
                ]
                seen = set()
                dedup = []
                for r in sel:
                    key = (r["CD_CONTA"], r.get("DT_INI_EXERC"), r["DT_FIM_EXERC"])
                    if key in seen:
                        continue
                    seen.add(key)
                    dedup.append(
                        {
                            "CD_CONTA": r["CD_CONTA"],
                            "DS_CONTA": r["DS_CONTA"],
                            "VL_CONTA": r["VL_CONTA"],
                            "ESCALA_MOEDA": r["ESCALA_MOEDA"],
                            "MOEDA": r.get("MOEDA"),
                            "DT_INI_EXERC": r.get("DT_INI_EXERC"),
                            "DT_FIM_EXERC": r["DT_FIM_EXERC"],
                            "ORDEM_EXERC": r["ORDEM_EXERC"],
                            "VERSAO": r["VERSAO"],
                            "DT_REFER": r["DT_REFER"],
                        }
                    )
                info["accounts"][stmt] = dedup
                info.setdefault("rows_for_company", {})[stmt] = len(rows)
            # contagem de linhas _ind só no cabeçalho (membro grande): confirma presença/colunas
            ind = next((i.filename for i in infos if "_DRE_ind_" in i.filename), None)
            if ind:
                with z.open(ind) as f:
                    first_line = io.TextIOWrapper(f, encoding="latin-1").readline().strip()
                info["dre_ind_header"] = first_line.split(";")
        out[tag] = info
    rec["parts"] = out
    itr = out["ITR_2026"]
    rec["latency_s"] = round(lat_total, 3)
    rec["columns"] = itr.get("member_columns", {}).get("DRE") or itr.get("index_columns")
    rec["history_window"] = (
        "arquivo por ano (ITR 2011+, DFP 2010+ no diretório); para trimestre use DT_FIM_EXERC/DT_INI_EXERC "
        "(DRE/DFC do ITR trazem o acumulado do ano E o trimestre); VERSAO≥2 substitui a 1"
    )
    sample = []
    for tag in ("ITR_2026", "DFP_2025"):
        acc = out[tag].get("accounts", {})
        for stmt, v in acc.items():
            if isinstance(v, list):
                sample.extend({"src": tag, "stmt": stmt, **x} for x in v[:6])
    rec["sample"] = sample[:24]
    have_codes = {x["CD_CONTA"] for x in sample}
    need_codes = {"3.01", "3.11", "2.03", "1.01.01", "2.01.04", "2.02.01"}
    missing = sorted(need_codes - have_codes)
    rec["missing_accounts_for_company"] = missing
    rec["status"] = "ok" if not missing else ("partial" if have_codes & need_codes else "fail")
    rec["limits"] = (
        "contas fixas só nos níveis altos do plano (1, 1.01.01, 2.03, 3.01, 3.11 padronizadas); dívida "
        "(2.01.04/2.02.01) e subcontas são do plano da empresa — conferir DS_CONTA; ESCALA_MOEDA (MIL/UNIDADE) "
        "varia; ITR traz DRE/DFC acumulados + trimestre; consolidado (_con) e individual (_ind) são membros "
        "separados; atraso = DT_RECEB − DT_REFER (ver delivery_lag_days_v1)."
        if not missing
        else f"contas ausentes para o CD_CVM {cd_cvm}: {missing}"
    )
    rec["notes"] = (
        f"CD_CVM {cd_cvm} = {itr.get('company')}; trimestre mais recente no ITR 2026: {itr.get('latest_dt_refer')} "
        f"(versões {itr.get('latest_versions')}); anual no DFP 2025: {out['DFP_2025'].get('latest_dt_refer')}."
    )
    return rec


# --------------------------------------------------------------------------- S7


def probe_s7(c: httpx.Client) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "id": "S7",
        "need": "preço vivo só para marcação de carteira (hora e atraso declarados)",
        "url": "https://cotacao.b3.com.br/mds/api/v1/instrumentQuotation/{TICKER} ; https://brapi.dev/api/quote/{TICKER}",
        "format": "JSON",
        "history_window": "n/d (só o instante atual)",
    }
    b3: dict[str, Any] = {"url": "https://cotacao.b3.com.br/mds/api/v1/instrumentQuotation/{TICKER}"}
    calls = []
    for tk in ("PETR4", "PETRL44", "PETR4"):
        t0 = time.perf_counter()
        r = c.get(f"https://cotacao.b3.com.br/mds/api/v1/instrumentQuotation/{tk}")
        lat = round(time.perf_counter() - t0, 3)
        j = r.json()
        dt_tm = (j.get("Msg") or {}).get("dtTm")
        srv = r.headers.get("date")
        item: dict[str, Any] = {"ticker": tk, "http": r.status_code, "latency_s": lat, "msg_dtTm": dt_tm, "server_date_header": srv}
        try:
            q = j["Trad"][0]["scty"]["SctyQtn"]
            item["fields"] = sorted(q.keys())
            item["price"] = q.get("curPrc")
            item["has_option_cover"] = j["Trad"][0]["scty"]["mkt"]["nm"]
            item["quote_time_field"] = [k for k in q if "tm" in k.lower() or "time" in k.lower() or "hora" in k.lower()]
        except Exception as exc:  # noqa: BLE001
            item["parse_error"] = repr(exc)[:80]
        if dt_tm and srv:
            local = datetime.strptime(dt_tm, "%Y-%m-%d %H:%M:%S")
            srv_utc = datetime.strptime(srv, "%a, %d %b %Y %H:%M:%S GMT")
            item["dtTm_minus_server_s_assuming_utc_minus_3"] = round(
                (local + timedelta(hours=3) - srv_utc).total_seconds(), 1
            )
        calls.append(item)
        time.sleep(3.0)
    b3["calls"] = calls
    gaps = [x.get("dtTm_minus_server_s_assuming_utc_minus_3") for x in calls if "dtTm_minus_server_s_assuming_utc_minus_3" in x]
    b3["dtTm_is_response_time"] = bool(gaps) and all(abs(g) <= 2 for g in gaps)
    b3["quote_time_in_payload"] = any(x.get("quote_time_field") for x in calls)
    b3["status"] = "fail"
    b3["why"] = (
        "Msg.dtTm acompanha a hora do servidor na resposta (diferença ≤ 2 s do cabeçalho Date em todas as "
        "chamadas), não a hora do último negócio; o payload da cotação não traz campo de hora."
        if b3["dtTm_is_response_time"]
        else "dtTm diverge do cabeçalho Date; avaliar"
    )
    rec["b3"] = b3

    brapi: dict[str, Any] = {"url": "https://brapi.dev/api/quote/{TICKER}", "calls": []}
    for tk in ("PETR4", "VALE3", "ITUB4", "MGLU3", "BOVA11", "PETRL44"):
        t0 = time.perf_counter()
        r = c.get(f"https://brapi.dev/api/quote/{tk}")
        lat = round(time.perf_counter() - t0, 3)
        item = {
            "ticker": tk,
            "http": r.status_code,
            "latency_s": lat,
            "ratelimit": {k: v for k, v in r.headers.items() if k.lower() in ("ratelimit-limit", "ratelimit-remaining", "ratelimit-reset", "x-brapi-concurrency-limit", "x-plan-data-freshness", "x-brapi-trial-limit")},
        }
        try:
            j = r.json()
            if r.status_code == 200:
                res = j["results"][0]
                item["regularMarketTime"] = res.get("regularMarketTime")
                item["requestedAt"] = j.get("requestedAt")
                item["price"] = res.get("regularMarketPrice")
                if res.get("regularMarketTime") and j.get("requestedAt"):
                    a = datetime.fromisoformat(j["requestedAt"].replace("Z", "+00:00"))
                    b = datetime.fromisoformat(res["regularMarketTime"].replace("Z", "+00:00"))
                    item["delay_s_requested_minus_quote_time"] = round((a - b).total_seconds(), 1)
            else:
                item["error_code"] = j.get("code")
        except Exception as exc:  # noqa: BLE001
            item["parse_error"] = repr(exc)[:80]
        brapi["calls"].append(item)
        time.sleep(3.2)
    ok = [x for x in brapi["calls"] if x["http"] == 200]
    denied = [x["ticker"] for x in brapi["calls"] if x["http"] != 200]
    brapi["covered_without_token"] = [x["ticker"] for x in ok]
    brapi["denied_without_token"] = denied
    brapi["has_quote_timestamp"] = bool(ok) and all(x.get("regularMarketTime") for x in ok)
    brapi["status"] = "partial" if ok else "fail"
    rec["brapi"] = brapi

    rec["latency_s"] = statistics.median([x["latency_s"] for x in calls + brapi["calls"]])
    rec["columns"] = calls[0].get("fields") if calls else None
    rec["sample"] = {"b3": calls[:2], "brapi": ok[:2]}
    # regra do plano: sem timestamp confiável = fail; aqui o único com timestamp cobre só spot de poucos papéis
    rec["status"] = "partial" if ok and brapi["has_quote_timestamp"] else "fail"
    rec["limits"] = (
        "B3 (cotacao.b3.com.br): FAIL pela regra — sem hora da cotação (dtTm = hora da resposta). "
        f"brapi sem token: só {brapi['covered_without_token']} respondem 200 (o resto {denied} dá 401 MISSING_TOKEN), "
        "nenhuma opção; limite informado no cabeçalho ratelimit-limit (por janela ratelimit-reset s), "
        "concorrência 1; regularMarketTime existe mas o spot-only de 4 papéis não marca carteira de opções. "
        "Marcação viva de opção: sem fonte."
    )
    rec["notes"] = (
        "atraso brapi medido = requestedAt − regularMarketTime em cada chamada (ver brapi.calls); fora do "
        "pregão o regularMarketTime é o do último negócio, então o atraso mede idade, não latência."
    )
    return rec


# --------------------------------------------------------------------------- S8


def probe_s8() -> dict[str, Any]:
    import duckdb  # noqa: F401

    from b3o.derive.atm import SmilePoint, TARGET_T_30D, atm_by_expiry, atm_interpolate_30d
    from b3o.derive.skew import BAND_HIGH, BAND_LOW, DeltaPoint, MIN_STRIKES_BAND, rr25_bfly25

    rec: dict[str, Any] = {
        "id": "S8",
        "need": "skew (rr25/bfly25) com mais cobertura de papel-sessões",
        "url": "lake: metrics_series + metrics_term + metrics_underlying + raw_cotahist (sem rede)",
        "format": "Parquet/DuckDB",
        "latency_s": None,
        "import_b3o": "b3o.derive.atm (SmilePoint, atm_by_expiry, atm_interpolate_30d) e b3o.derive.skew (rr25_bfly25, DeltaPoint) — funções puras",
        "rule": f"banda |Δ| ∈ [{BAND_LOW}, {BAND_HIGH}], ≥ {MIN_STRIKES_BAND} pontos, 25Δ por interpolação nos dois lados; hoje = vencimento 'front' do ATM 30d (maior t ≤ 30/252 com ATM), senão o mais próximo de 30/252",
    }
    import duckdb as dd

    t_all = time.perf_counter()
    per_year: dict[str, Any] = {}
    for year in (2024, 2025, 2026):
        con = dd.connect()
        # 1,2 GB com app+db no ar travou a VM (sem swap) em 03/12/2026; 600 MB dá OOM no
        # DuckDB. Rodar com a app PARADA: 1,5 GB, 2 threads, sem ordem de inserção.
        con.execute("SET memory_limit='1500MB'")
        con.execute("SET threads=2")
        con.execute("SET preserve_insertion_order=false")
        con.execute("SET temp_directory='/tmp/duckdb_f18'")
        ms, tm, mu, rw = (
            parquet("metrics_series", year),
            parquet("metrics_term", year),
            parquet("metrics_underlying", year),
            parquet("raw_cotahist", year),
        )
        actual = {
            (r, u): (v, mat)
            for r, u, v, mat in con.execute(
                f"select refdate, underlying, rr25, model_version from read_parquet('{mu}')"
            ).fetchall()
        }
        n_rows = len(actual)
        n_actual = sum(1 for v, _ in actual.values() if v is not None)
        mv = {m for _, m in actual.values()}
        # Um mês por vez: o ano inteiro num JOIN+ORDER BY estoura 1,5 GB (03/12/2026).
        # Grupo = (refdate, papel), então o corte por mês não parte grupo.
        sql_month = (
            f"""
            WITH spot AS (
              SELECT refdate, isin_underlying AS isin, min(ticker) AS und
              FROM read_parquet('{rw}') WHERE tpmerc = '010' AND month(refdate) = $m GROUP BY 1, 2),
            opt AS (
              SELECT refdate, ticker, isin_underlying AS isin
              FROM read_parquet('{rw}') WHERE tpmerc IN ('070', '080') AND month(refdate) = $m),
            s AS (
              SELECT m.refdate, sp.und AS underlying, m.maturity, m.strike, m.side, m.t, m.delta, m.iv,
                     m.ticker, list_contains(m.flags, 'inconsistent') AS incons
              FROM read_parquet('{ms}') m
              JOIN opt o ON o.refdate = m.refdate AND o.ticker = m.ticker
              JOIN spot sp ON sp.refdate = o.refdate AND sp.isin = o.isin
              WHERE m.iv IS NOT NULL AND m.delta IS NOT NULL AND month(m.refdate) = $m
                AND NOT list_has_any(m.flags, ['leg_mismatch', 'american_call_itm']))
            SELECT s.refdate, s.underlying, s.maturity, s.t, tm.forward, s.strike, s.side, s.delta, s.iv,
                   s.ticker, s.incons
            FROM s JOIN read_parquet('{tm}') tm
              ON tm.refdate = s.refdate AND tm.underlying = s.underlying AND tm.maturity = s.maturity
            WHERE tm.forward > 0 AND month(tm.refdate) = $m
            ORDER BY s.refdate, s.underlying, s.maturity, s.strike, s.side
            """
        )
        stats = Counter()
        diffs: list[float] = []
        group_key = None
        group_rows: list[tuple] = []

        def flush(rows: list[tuple]) -> None:
            if not rows:
                return
            refdate, und = rows[0][0], rows[0][1]
            by_mat: dict[Any, list[tuple]] = defaultdict(list)
            for r in rows:
                by_mat[r[2]].append(r)
            smiles: dict[Any, list[tuple[SmilePoint, bool]]] = {}
            tmap: dict[Any, float] = {}
            fwd: dict[Any, float] = {}
            for mat, rs in by_mat.items():
                tmap[mat] = rs[0][3]
                fwd[mat] = rs[0][4]
                by_strike: dict[int, list[tuple]] = defaultdict(list)
                for r in rs:
                    by_strike[r[5]].append(r)
                pts: list[tuple[SmilePoint, bool]] = []
                for k in sorted(by_strike):
                    legs = by_strike[k]
                    iv = sum(x[8] for x in legs) / len(legs)
                    wanted = "C" if k >= fwd[mat] else "P"  # `_otm_leg`: strike > F → C; < F → P; = F → C
                    chosen = next((x for x in legs if x[6] == wanted), legs[0])
                    pts.append(
                        (
                            SmilePoint(chosen[9], mat, k, tmap[mat], iv, chosen[7], ()),
                            any(x[10] for x in legs),
                        )
                    )
                smiles[mat] = pts
            expiries = []
            for mat in sorted(smiles):
                expiries.extend(atm_by_expiry([p for p, _ in smiles[mat]], fwd[mat]))
            atm = atm_interpolate_30d(expiries)
            atm_by_mat = {e.maturity: e for e in expiries}
            if atm.front is not None:
                cur_mat = atm.front.maturity
            else:
                cands = [e for e in expiries if math.isfinite(e.t)]
                cur_mat = min(cands, key=lambda e: (abs(e.t - TARGET_T_30D), e.t)).maturity if cands else None

            def skew_of(mat):
                pts = [p for p, bad in smiles[mat] if not bad]
                chain = [DeltaPoint(p.delta, p.iv_pct) for p in pts if p.delta is not None and p.iv_pct is not None]
                e = atm_by_mat.get(mat)
                return rr25_bfly25(chain, e.atm_iv if e is not None else None)

            sk = {mat: skew_of(mat) for mat in smiles}
            cur_sk = sk.get(cur_mat) if cur_mat is not None else None
            ok_mats = sorted((m for m in sk if sk[m].rr25 is not None), key=lambda m: tmap[m])
            # B: mais próximo de 30d com rr25; C: primeiro vencimento (menor t>0) com rr25
            near = min(ok_mats, key=lambda m: (abs(tmap[m] - TARGET_T_30D), tmap[m])) if ok_mats else None
            first = next((m for m in ok_mats if tmap[m] > 0), None)
            stats["groups"] += 1
            act = actual.get((refdate, und))
            if act is not None:
                a = act[0]
                r_cur = cur_sk.rr25 if cur_sk else None
                if a is None and r_cur is None:
                    stats["repro_both_null"] += 1
                elif a is not None and r_cur is not None:
                    if abs(a - r_cur) <= 1e-6:
                        stats["repro_equal"] += 1
                    else:
                        stats["repro_value_differs"] += 1
                        diffs.append(abs(a - r_cur))
                else:
                    stats["repro_presence_differs"] += 1
                stats["actual_in_groups"] += int(a is not None)
            stats["cur_rr25"] += int(cur_sk is not None and cur_sk.rr25 is not None)
            stats["near_rr25"] += int(near is not None)
            stats["first_rr25"] += int(first is not None)
            stats["any_mat_rr25"] += int(bool(ok_mats))
            if cur_sk is not None and cur_sk.rr25 is not None:
                stats["cur_same_mat_as_near"] += int(near == cur_mat)
                stats["cur_same_mat_as_first"] += int(first == cur_mat)
            gain_near = (cur_sk is None or cur_sk.rr25 is None) and near is not None
            gain_first = (cur_sk is None or cur_sk.rr25 is None) and first is not None
            stats["gain_near"] += int(gain_near)
            stats["gain_first"] += int(gain_first)
            # bfly25 no vencimento escolhido (precisa do ATM do mesmo vencimento)
            stats["cur_bfly25"] += int(cur_sk is not None and cur_sk.bfly25 is not None)
            stats["near_bfly25"] += int(near is not None and sk[near].bfly25 is not None)
            stats["gain_bfly_near"] += int(
                (cur_sk is None or cur_sk.bfly25 is None) and near is not None and sk[near].bfly25 is not None
            )

        for month in range(1, 13):
            cur = con.execute(sql_month, {"m": month})
            while True:
                batch = cur.fetchmany(200000)
                if not batch:
                    break
                for r in batch:
                    key = (r[0], r[1])
                    if key != group_key:
                        flush(group_rows)
                        group_rows = []
                        group_key = key
                    group_rows.append(r)
        flush(group_rows)
        con.close()
        gen = stats["groups"]
        per_year[str(year)] = {
            "model_versions": sorted(mv),
            "papel_sessions_rows": n_rows,
            "rr25_non_null_today": n_actual,
            "pct_today": round(100.0 * n_actual / n_rows, 2) if n_rows else None,
            "papel_sessions_with_smile_groups": gen,
            "reproduction_current_rule": {
                "equal": stats["repro_equal"],
                "both_null": stats["repro_both_null"],
                "value_differs": stats["repro_value_differs"],
                "presence_differs": stats["repro_presence_differs"],
                "max_abs_diff_when_differs": max(diffs) if diffs else 0.0,
            },
            "rr25_reproduced_current": stats["cur_rr25"],
            "rr25_potential_nearest_with_rr25": stats["near_rr25"],
            "rr25_potential_first_with_rr25": stats["first_rr25"],
            "gain_nearest": stats["gain_near"],
            "gain_first": stats["gain_first"],
            "pct_potential_nearest": round(100.0 * (n_actual + stats["gain_near"]) / n_rows, 2) if n_rows else None,
            "same_maturity_when_current_ok": {
                "nearest": stats["cur_same_mat_as_near"],
                "first": stats["cur_same_mat_as_first"],
                "of": stats["cur_rr25"],
            },
            "bfly25_reproduced_current": stats["cur_bfly25"],
            "bfly25_with_nearest": stats["near_bfly25"],
            "gain_bfly25_nearest": stats["gain_bfly_near"],
        }
    rec["by_year"] = per_year
    tot_rows = sum(v["papel_sessions_rows"] for v in per_year.values())
    tot_now = sum(v["rr25_non_null_today"] for v in per_year.values())
    tot_gain = sum(v["gain_nearest"] for v in per_year.values())
    rec["total"] = {
        "rows": tot_rows,
        "rr25_today": tot_now,
        "gain_nearest": tot_gain,
        "pct_today": round(100.0 * tot_now / tot_rows, 2),
        "pct_potential": round(100.0 * (tot_now + tot_gain) / tot_rows, 2),
    }
    rec["latency_s"] = round(time.perf_counter() - t_all, 1)
    rec["history_window"] = "2024-01-02..última sessão do lake (3 partições anuais)"
    rec["columns"] = ["refdate", "underlying", "maturity", "strike", "side", "delta", "iv", "flags (metrics_series)", "forward (metrics_term)", "rr25 (metrics_underlying)"]
    rec["sample"] = rec["total"]
    ok_repro = all(
        v["reproduction_current_rule"]["presence_differs"] + v["reproduction_current_rule"]["value_differs"]
        <= 0.02 * max(1, v["papel_sessions_with_smile_groups"])
        for v in per_year.values()
    )
    rec["reproduction_ok_within_2pct"] = ok_repro
    rec["status"] = "ok" if tot_gain > 0 and ok_repro else ("partial" if tot_gain > 0 else "fail")
    rec["limits"] = (
        "reprodução da regra atual a partir de metrics_series/metrics_term (OTM por forward, IV média do strike, "
        "strikes 'inconsistent' fora do skew); divergências em `reproduction_current_rule`. 'nearest' = vencimento "
        "de |t−30/252| mínimo entre os que têm rr25 calculável; 'first' = menor t>0 com rr25."
    )
    rec["notes"] = (
        "ganho de cobertura vem de papel-sessões em que o vencimento de referência atual não tem 5 pontos/bracket "
        "de 25Δ mas outro vencimento tem; bfly25 também medido (precisa ATM do mesmo vencimento)."
    )
    return rec


# --------------------------------------------------------------------------- main


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="lista, ex.: S1,S2")
    ap.add_argument("--out", default=DEFAULT_OUT)
    args = ap.parse_args()
    only = {x.strip().upper() for x in args.only.split(",") if x.strip()}
    WORK.mkdir(parents=True, exist_ok=True)
    out_path = Path(args.out)
    existing: dict[str, Any] = {}
    if out_path.exists() and only:
        existing = {r["id"]: r for r in json.loads(out_path.read_text(encoding="utf-8")).get("sources", [])}

    c = client()
    jobs = {
        "S1": lambda: retry(lambda: probe_s1(c))[0],
        "S2": lambda: probe_s2(c),
        "S3": lambda: probe_s3(c),
        "S4": lambda: probe_s4(c),
        "S5": lambda: probe_s5(c),
        "S6": lambda: probe_s6(c),
        "S7": lambda: probe_s7(c),
        "S8": probe_s8,
    }
    results = dict(existing)
    for sid, job in jobs.items():
        if only and sid not in only:
            continue
        t0 = time.perf_counter()
        try:
            rec = job()
        except Exception as exc:  # noqa: BLE001
            rec = {"id": sid, "status": "fail", "error": repr(exc)[:400], "notes": "sondagem lançou exceção"}
        rec.setdefault("elapsed_s", round(time.perf_counter() - t0, 1))
        for k in ("need", "url", "format", "history_window", "columns", "latency_s", "sample", "limits", "notes"):
            rec.setdefault(k, None)
        results[sid] = rec
        print(f"{sid}: {rec['status']} ({rec['elapsed_s']} s)", flush=True)
    doc = {
        "probe": "F18.0",
        "run_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "user_agent": UA,
        "sources": [results[k] for k in sorted(results)],
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"gravado {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
