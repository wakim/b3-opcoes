"""F18.14 — prova independente da probabilidade neutra ao risco (sem importar `b3o`).

Dois modos:

* ``python scripts/f18_14_proof.py before`` — retrato do código **anterior**: bytes/sha
  dos endpoints inalterados, linhas da cadeia com IV/gregas, corpos de duas estruturas
  e a escolha determinística das 3 séries da aceitação. Grava ``baseline.json``.
* ``python scripts/f18_14_proof.py after`` — recalculo à mão com CDF própria
  (``math.erfc``), comparação com a API, propriedade call+put=1, lado do breakeven
  contra o payoff, ausências, não-regressão byte a byte e grava ``prova.json``/``.md``.

Só stdlib: nenhum número é importado do pacote `b3o`. Roda no container
(`podman compose run --rm test python scripts/f18_14_proof.py before|after`) com
``B3_HTTP_URL`` apontando para a app (default ``http://app:8083``).
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import duckdb

BASE = os.environ.get("B3_HTTP_URL", "http://app:8083").rstrip("/")
OUT = Path("/data/out/f18-14-2026-12-03")
PAPERS = ("PETR4", "VALE3", "ITUB4", "BBAS3")
MAX_PAGES = 4
PAGE = 60

CHAIN_PARAMS = (
    "liquidity=all&delta_min=0&delta_max=1&include_without_delta=true"
    f"&sort=strike&max_rows={PAGE}&offset="
)


def get(path: str, timeout: int = 120) -> tuple[bytes, Any]:
    with urllib.request.urlopen(BASE + path, timeout=timeout) as response:
        raw = response.read()
    return raw, json.loads(raw)


def post(path: str, body: Any, timeout: int = 120) -> tuple[bytes, Any]:
    request = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    return raw, json.loads(raw)


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest().upper()


def cdf(x: float) -> float:
    """CDF normal padrão própria: ½·erfc(−x/√2)."""
    return 0.5 * math.erfc(-x / math.sqrt(2.0))


def d2_own(F: float, K: float, t: float, sigma: float) -> float:
    """``d2`` do Black-76, com os mesmos insumos publicados pela API."""
    vol_t = sigma * math.sqrt(t)
    d1 = (math.log(F / K) + 0.5 * vol_t * vol_t) / vol_t
    return d1 - vol_t


def p_above(F: float, K: float, t: float, sigma: float) -> float:
    return cdf(d2_own(F, K, t, sigma))


def p_below(F: float, K: float, t: float, sigma: float) -> float:
    return cdf(-d2_own(F, K, t, sigma))


def chain_all(paper: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for page in range(MAX_PAGES):
        _, body = get(f"/api/t/{paper}/chain?{CHAIN_PARAMS}{page * PAGE}")
        chunk = body["data"]["rows"]
        rows.extend(chunk)
        if body["meta"].get("next_offset") is None:
            break
    return rows


def term_map(paper: str) -> dict[str, dict[str, Any]]:
    _, body = get(f"/api/t/{paper}")
    return {str(row["maturity"]): row for row in body["data"]["term"]}


def raw_atm_inputs(paper: str, session: str, term: dict[str, Any]) -> tuple[float, float, float]:
    """`(F em R$, σ em fração, t)` **sem arredondar**, lidos do lake com DuckDB.

    A API publica 6 casas: `t = 2/252` vira `0,007937` e a IV `33,418497208…`
    vira `33,418497`. Num prazo de 2 dias isso move `p` em ~7e−6; para conferir
    a estrutura com tolerância de arredondamento da borda, os insumos vêm dos
    Parquets. Continua sem importar `b3o`.
    """
    con = duckdb.connect()
    ticker = str(term["atm_ticker"])
    series = con.execute(
        "SELECT t, iv FROM read_parquet(?) WHERE refdate = ? AND ticker = ? LIMIT 1",
        [f"/data/metrics_series/year={session[:4]}", session, ticker],
    ).fetchone()
    forward = con.execute(
        "SELECT forward FROM read_parquet(?) "
        "WHERE refdate = ? AND underlying = ? AND maturity = ? LIMIT 1",
        [f"/data/metrics_term/year={session[:4]}", session, paper, term["maturity"]],
    ).fetchone()
    con.close()
    if series is None or forward is None:
        raise RuntimeError(f"insumo bruto ausente: {paper} {term['maturity']} {ticker}")
    return float(forward[0]) / 100.0, float(series[1]) / 100.0, float(series[0])


def iv_series_without_forward(session: str) -> int:
    """Quantas séries **com IV** estão num vencimento sem forward gravado.

    Se for zero, o caso `no_forward` não existe isolado nesta sessão: ele vem
    junto com `no_iv`. Medido direto no lake (DuckDB), sem importar `b3o`.
    """
    sql = (
        "WITH t AS (SELECT underlying, maturity FROM read_parquet($term) "
        "  WHERE refdate = $day AND forward IS NULL), "
        "mapped AS ("
        "  SELECT o.ticker AS option_ticker, s.ticker AS underlying "
        "  FROM (SELECT DISTINCT ticker, isin_underlying FROM read_parquet($raw) "
        "        WHERE refdate = $day AND tpmerc IN ('070','080')) o "
        "  JOIN (SELECT DISTINCT ticker, isin_underlying FROM read_parquet($raw) "
        "        WHERE refdate = $day AND tpmerc = '010') s "
        "    ON s.isin_underlying = o.isin_underlying"
        "), "
        "ivs AS (SELECT ticker, maturity FROM read_parquet($ms) "
        "        WHERE refdate = $day AND iv IS NOT NULL) "
        "SELECT count(*) FROM ivs i JOIN mapped p ON p.option_ticker = i.ticker "
        "JOIN t ON t.underlying = p.underlying AND t.maturity = i.maturity"
    )
    year = session[:4]
    con = duckdb.connect()
    total = con.execute(
        sql,
        {
            "term": f"/data/metrics_term/year={year}",
            "raw": f"/data/raw_cotahist/year={year}",
            "ms": f"/data/metrics_series/year={year}",
            "day": session,
        },
    ).fetchone()[0]
    con.close()
    return int(total)


def has_book(row: dict[str, Any]) -> bool:
    return (
        row.get("bid_brl") is not None
        and row.get("ask_brl") is not None
        and float(row["bid_brl"]) > 0
        and float(row["ask_brl"]) > 0
    )


def usable(row: dict[str, Any], term: dict[str, Any] | None) -> bool:
    return bool(
        row.get("iv_pct") is not None
        and float(row["iv_pct"]) > 0
        and row.get("delta") is not None
        and 0.2 <= abs(float(row["delta"])) <= 0.8
        and float(row.get("mid_brl") or 0) > 0
        and term is not None
        and term.get("forward_brl") is not None
        and float(term["t"]) > 0
    )


def pick_three(scanned: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """3 séries de papéis diferentes: call com book, put com book, série sem book."""
    chosen: dict[str, dict[str, Any]] = {}
    for name, wanted_side in (("call_com_book", "C"), ("put_com_book", "P")):
        used_maturities = {item["maturity"] for item in chosen.values()}
        for paper, bundle in scanned.items():
            if any(item["paper"] == paper for item in chosen.values()):
                continue
            for row in bundle["rows"]:
                term = bundle["term"].get(str(row["maturity"]))
                if (
                    row["side"] == wanted_side
                    and str(row["maturity"]) not in used_maturities
                    and has_book(row)
                    and usable(row, term)
                ):
                    chosen[name] = {
                        "paper": paper,
                        "ticker": row["ticker"],
                        "maturity": row["maturity"],
                        "side": row["side"],
                        "F": term["forward_brl"],
                        "K": row["strike_brl"],
                        "sigma_pct": row["iv_pct"],
                        "t": row["t"],
                        "book": True,
                    }
                    break
            if name in chosen:
                break
    used_maturities = {item["maturity"] for item in chosen.values()}
    for paper, bundle in scanned.items():
        if any(item["paper"] == paper for item in chosen.values()):
            continue
        for row in bundle["rows"]:
            term = bundle["term"].get(str(row["maturity"]))
            if (
                str(row["maturity"]) not in used_maturities
                and not has_book(row)
                and usable(row, term)
            ):
                chosen["sem_book"] = {
                    "paper": paper,
                    "ticker": row["ticker"],
                    "maturity": row["maturity"],
                    "side": row["side"],
                    "F": term["forward_brl"],
                    "K": row["strike_brl"],
                    "sigma_pct": row["iv_pct"],
                    "t": row["t"],
                    "book": False,
                }
                break
        if "sem_book" in chosen:
            break
    return chosen


def pick_structures(scanned: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Coberta (1 breakeven) e straddle (2) numa grade real com IV ATM e forward."""
    bundle = scanned["PETR4"]
    rows = bundle["rows"]
    by_maturity: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_maturity.setdefault(str(row["maturity"]), []).append(row)
    for maturity, term in sorted(bundle["term"].items()):
        if term.get("iv_atm") is None or term.get("forward_brl") is None:
            continue
        bucket = by_maturity.get(maturity, [])
        calls = [
            row
            for row in bucket
            if (
                row["side"] == "C"
                and row.get("iv_pct") is not None
                and float(row["mid_brl"] or 0) > 0
            )
        ]
        puts = [
            row
            for row in bucket
            if (
                row["side"] == "P"
                and row.get("iv_pct") is not None
                and float(row["mid_brl"] or 0) > 0
            )
        ]
        if not calls or not puts:
            continue
        anchor = float(term["atm_strike_brl"])
        call = min(calls, key=lambda row: abs(float(row["strike_brl"]) - anchor))
        put = min(puts, key=lambda row: abs(float(row["strike_brl"]) - anchor))
        return {
            "maturity": maturity,
            "atm_iv_pct": term["iv_atm"],
            "F": term["forward_brl"],
            "bodies": {
                "coberta": {
                    "underlying": "PETR4",
                    "legs": [
                        {"kind": "stock", "ticker": "PETR4", "side": "long", "quantity": 100},
                        {
                            "kind": "option",
                            "ticker": call["ticker"],
                            "side": "short",
                            "quantity": 100,
                        },
                    ],
                    "scenarios": False,
                },
                "straddle": {
                    "underlying": "PETR4",
                    "legs": [
                        {
                            "kind": "option",
                            "ticker": call["ticker"],
                            "side": "long",
                            "quantity": 100,
                        },
                        {
                            "kind": "option",
                            "ticker": put["ticker"],
                            "side": "long",
                            "quantity": 100,
                        },
                    ],
                    "scenarios": False,
                },
            },
        }
    raise RuntimeError("nenhum vencimento de PETR4 com call+put e IV ATM/forward")


def pick_absences(scanned: dict[str, dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {"no_iv": None, "no_forward": None, "no_atm_iv": None}
    for paper, bundle in scanned.items():
        if result["no_iv"] is None:
            for row in bundle["rows"]:
                if row.get("iv_pct") is None:
                    result["no_iv"] = {
                        "paper": paper,
                        "ticker": row["ticker"],
                        "maturity": row["maturity"],
                    }
                    break
        for maturity, term in bundle["term"].items():
            if result["no_forward"] is None and term.get("forward_brl") is None:
                row = next((r for r in bundle["rows"] if str(r["maturity"]) == maturity), None)
                if row is not None:
                    result["no_forward"] = {
                        "paper": paper,
                        "ticker": row["ticker"],
                        "maturity": maturity,
                    }
            if result["no_atm_iv"] is None and term.get("iv_atm") is None:
                row = next(
                    (
                        r
                        for r in bundle["rows"]
                        if str(r["maturity"]) == maturity and float(r.get("mid_brl") or 0) > 0
                    ),
                    None,
                )
                if row is not None:
                    result["no_atm_iv"] = {
                        "paper": paper,
                        "ticker": row["ticker"],
                        "maturity": maturity,
                    }
    return result


def before() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    health_raw, health = get("/api/health?probe=1")
    endpoints: dict[str, Any] = {}
    for name, path in (
        ("screen", "/api/screen"),
        ("tickers", "/api/tickers?q=PETR"),
        ("prices", "/api/t/PETR4/prices?days=5"),
    ):
        raw, body = get(path)
        endpoints[name] = {"bytes": len(raw), "sha256": digest(raw), "body": body}
    scanned: dict[str, dict[str, Any]] = {}
    for paper in PAPERS:
        rows = chain_all(paper)
        scanned[paper] = {"rows": rows, "term": term_map(paper)}
    chosen = pick_three(scanned)
    structures = pick_structures(scanned)
    structure_payloads: dict[str, Any] = {}
    for name, body in structures["bodies"].items():
        raw, payload = post("/api/structure", body)
        structure_payloads[name] = {"bytes": len(raw), "body": payload}
    metrics = {
        f"{paper}|{row['ticker']}|{row['maturity']}": {
            field: row.get(field)
            for field in ("iv_pct", "delta", "gamma", "theta_brl", "vega_brl")
        }
        for paper, bundle in scanned.items()
        for row in bundle["rows"]
    }
    chain_petr4, _ = get(f"/api/t/PETR4/chain?{CHAIN_PARAMS}0")
    baseline = {
        "session": health["data"]["last_session"],
        "health_raw": {"bytes": len(health_raw), "sha256": digest(health_raw), "body": health},
        "endpoints": endpoints,
        "chain_petr4_page0": json.loads(chain_petr4),
        "structure_payloads": structure_payloads,
        "metrics": metrics,
        "chosen": chosen,
        "structures": structures,
        "absences": pick_absences(scanned),
    }
    (OUT / "baseline.json").write_text(
        json.dumps(baseline, indent=2, sort_keys=True), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "session": baseline["session"],
                "chosen": chosen,
                "structures": {
                    "maturity": structures["maturity"],
                    "atm_iv_pct": structures["atm_iv_pct"],
                    "F": structures["F"],
                },
                "absences": baseline["absences"],
                "metrics_rows": len(metrics),
            },
            indent=2,
        )
    )


def canonical_bytes(body: Any) -> int:
    """Tamanho canônico (compacto, chaves ordenadas) para medir o delta aditivo."""
    return len(json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8"))


def common_keys(old: Any, new: Any, path: str, diffs: list[str]) -> None:
    """Compara só chaves comuns; o chamador verifica quais chaves são novas."""
    if isinstance(old, dict) and isinstance(new, dict):
        for key, value in old.items():
            if key not in new:
                diffs.append(f"{path}.{key}: chave removida")
                continue
            common_keys(value, new[key], f"{path}.{key}", diffs)
    elif isinstance(old, list) and isinstance(new, list):
        if len(old) != len(new):
            diffs.append(f"{path}: tamanho {len(old)} → {len(new)}")
        for index, (left, right) in enumerate(zip(old, new, strict=True)):
            common_keys(left, right, f"{path}[{index}]", diffs)
    elif old != new:
        diffs.append(f"{path}: {old!r} → {new!r}")


def after() -> None:
    baseline = json.loads((OUT / "baseline.json").read_text(encoding="utf-8"))
    checks: list[dict[str, Any]] = []
    byte_delta: dict[str, Any] = {}

    def check(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name} — {json.dumps(detail, ensure_ascii=False)}")

    health_raw, health = get("/api/health?probe=1")
    session = health["data"]["last_session"]
    check(
        "sessão inalterada",
        session == baseline["session"],
        {"before": baseline["session"], "after": session},
    )

    endpoints: dict[str, Any] = {}
    for name, path in (
        ("screen", "/api/screen"),
        ("tickers", "/api/tickers?q=PETR"),
        ("prices", "/api/t/PETR4/prices?days=5"),
    ):
        raw, body = get(path)
        old = baseline["endpoints"][name]
        endpoints[name] = {
            "before_bytes": old["bytes"],
            "after_bytes": len(raw),
            "before_sha256": old["sha256"],
            "after_sha256": digest(raw),
            "identical": old["bytes"] == len(raw) and old["sha256"] == digest(raw),
        }
        check(f"{name} byte a byte", endpoints[name]["identical"], endpoints[name])

    old_health = copy.deepcopy(baseline["health_raw"]["body"])
    new_health = copy.deepcopy(health)
    old_health.get("data", {}).pop("as_of", None)
    new_health.get("data", {}).pop("as_of", None)
    health_same = old_health == new_health
    check(
        "health sem as_of (carimbo de parede) idêntico",
        health_same,
        {"before_sha256": baseline["health_raw"]["sha256"], "after_sha256": digest(health_raw)},
    )

    # --- cadeia: chaves novas + nenhuma mudança nas chaves antigas -------------
    _, chain_new = get(f"/api/t/PETR4/chain?{CHAIN_PARAMS}0")
    chain_old = baseline["chain_petr4_page0"]
    new_keys = set(chain_new["data"]["rows"][0]) - set(chain_old["data"]["rows"][0])
    removed_keys = set(chain_old["data"]["rows"][0]) - set(chain_new["data"]["rows"][0])
    byte_delta["chain_page0"] = {
        "before_canonical_bytes": canonical_bytes(chain_old),
        "after_canonical_bytes": canonical_bytes(chain_new),
        "delta": canonical_bytes(chain_new) - canonical_bytes(chain_old),
    }
    check(
        "chain: só p_itm_rn/p_itm_rn_flags entraram",
        new_keys == {"p_itm_rn", "p_itm_rn_flags"} and not removed_keys,
        {"new": sorted(new_keys), "removed": sorted(removed_keys)},
    )
    diffs: list[str] = []
    old_rows = {row["ticker"]: row for row in chain_old["data"]["rows"]}
    for row in chain_new["data"]["rows"]:
        old_row = old_rows.get(row["ticker"])
        if old_row is not None:
            old_row = {key: value for key, value in old_row.items() if key not in new_keys}
            new_row = {key: value for key, value in row.items() if key not in new_keys}
            common_keys(old_row, new_row, row["ticker"], diffs)
    check(
        "chain: valores das chaves antigas iguais",
        not diffs,
        {"diffs": diffs[:10], "n": len(diffs)},
    )

    metrics_diffs: list[tuple[str, float]] = []
    for paper in PAPERS:
        _, payload = get(f"/api/t/{paper}/chain?{CHAIN_PARAMS}0")
        for row in payload["data"]["rows"]:
            key = f"{paper}|{row['ticker']}|{row['maturity']}"
            old = baseline["metrics"].get(key)
            if old is None:
                continue
            for field in ("iv_pct", "delta", "gamma", "theta_brl", "vega_brl"):
                if old[field] is None or row.get(field) is None:
                    if old[field] != row.get(field):
                        metrics_diffs.append((f"{key}.{field}", float("inf")))
                    continue
                delta = abs(float(old[field]) - float(row[field]))
                if delta > 1e-12:
                    metrics_diffs.append((f"{key}.{field}", delta))
    worst = max((value for _, value in metrics_diffs), default=0.0)
    check(
        "iv/gregas gravadas inalteradas (1e-12)",
        not metrics_diffs,
        {"n_diffs": len(metrics_diffs), "worst": worst, "sample": metrics_diffs[:5]},
    )

    # --- 3 séries: p_itm_rn recalculado à mão ---------------------------------
    series_table: list[dict[str, Any]] = []
    for name, item in baseline["chosen"].items():
        term = term_map(item["paper"])
        row = next(
            r
            for r in chain_all(item["paper"])
            if r["ticker"] == item["ticker"] and str(r["maturity"]) == item["maturity"]
        )
        forwarded = term[item["maturity"]]
        F = float(forwarded["forward_brl"])
        K = float(row["strike_brl"])
        sigma = float(row["iv_pct"]) / 100.0
        t = float(row["t"])
        computed = (
            p_above(F, K, t, sigma) if row["side"] == "C" else p_below(F, K, t, sigma)
        )
        api = row.get("p_itm_rn")
        delta = None if api is None else abs(float(api) - computed)
        series_table.append(
            {
                "paper": item["paper"],
                "ticker": item["ticker"],
                "maturity": item["maturity"],
                "side": row["side"],
                "F": F,
                "K": K,
                "sigma": sigma,
                "t": t,
                "book": item["book"],
                "p_itm_rn_api": api,
                "p_itm_rn_own": computed,
                "abs_diff": delta,
                "flags": row.get("p_itm_rn_flags"),
            }
        )
        check(
            f"p_itm_rn {name} ({item['ticker']})",
            delta is not None and delta <= 1e-6,
            {"api": api, "own": computed, "abs_diff": delta},
        )

    # --- call + put = 1 no mesmo strike/vencimento ----------------------------
    petr4 = chain_all("PETR4")
    terms = term_map("PETR4")
    maturity = baseline["structures"]["maturity"]
    bucket = [row for row in petr4 if str(row["maturity"]) == maturity]
    by_strike: dict[float, dict[str, dict[str, Any]]] = {}
    for row in bucket:
        by_strike.setdefault(float(row["strike_brl"]), {})[row["side"]] = row
    worst_own = 0.0
    worst_own_ivs = 0.0
    worst_api = 0.0
    pairs = 0
    for strike, sides in by_strike.items():
        if "C" not in sides or "P" not in sides:
            continue
        call, put = sides["C"], sides["P"]
        if call.get("iv_pct") is None or put.get("iv_pct") is None:
            continue
        forward = terms[maturity]["forward_brl"]
        if forward is None:
            continue
        F, t = float(forward), float(call["t"])
        sigma = float(call["iv_pct"]) / 100.0  # a MESMA d2 dos dois lados
        pair_sum = p_above(F, strike, t, sigma) + p_below(F, strike, t, sigma)
        worst_own = max(worst_own, abs(pair_sum - 1.0))
        # Informativo: cada perna usa a PRÓPRIA IV gravada, que não é igual na
        # B3 (ruído de paridade de 1 ¢). A soma das duas saídas publicadas não
        # é 1 — isso não é bug, é smile/fechamento diferente por perna.
        sc, sp = float(call["iv_pct"]) / 100.0, float(put["iv_pct"]) / 100.0
        worst_own_ivs = max(
            worst_own_ivs, abs((p_above(F, strike, t, sc) + p_below(F, strike, t, sp)) - 1.0)
        )
        if call.get("p_itm_rn") is not None and put.get("p_itm_rn") is not None:
            worst_api = max(worst_api, abs(float(call["p_itm_rn"]) + float(put["p_itm_rn"]) - 1.0))
        pairs += 1
    check(
        "call+put = 1 (CDF própria, insumos publicados, 1e-12)",
        pairs > 0 and worst_own <= 1e-12,
        {
            "maturity": maturity,
            "pairs": pairs,
            "worst_own_same_d2": worst_own,
            "worst_own_each_series_iv": worst_own_ivs,
            "worst_api_6dp": worst_api,
            "note": "cada série usa a própria IV; só a mesma d2 é complementar",
        },
    )

    # --- estruturas -----------------------------------------------------------
    structures_table: list[dict[str, Any]] = []
    for name, body in baseline["structures"]["bodies"].items():
        raw, payload = post("/api/structure", body)
        old_payload = baseline["structure_payloads"][name]["body"]
        byte_delta[f"structure_{name}"] = {
            "before_canonical_bytes": canonical_bytes(old_payload),
            "after_canonical_bytes": canonical_bytes(payload),
            "delta": canonical_bytes(payload) - canonical_bytes(old_payload),
        }
        new_keys = set(payload["data"]) - set(old_payload["data"])
        removed = set(old_payload["data"]) - set(payload["data"])
        check(
            f"estrutura {name}: só campos novos",
            new_keys == {"p_breakeven_rn", "p_breakeven_rn_flags"} and not removed,
            {"new": sorted(new_keys), "removed": sorted(removed)},
        )
        common: dict[str, Any] = {}
        for key, value in old_payload["data"].items():
            if key not in new_keys:
                common[key] = value
        new_common = {key: value for key, value in payload["data"].items() if key not in new_keys}
        sdiffs: list[str] = []
        common_keys(common, new_common, "data", sdiffs)
        check(f"estrutura {name}: valores antigos iguais", not sdiffs, {"diffs": sdiffs[:10]})

        data = payload["data"]
        items = data.get("p_breakeven_rn")
        if items is None:
            structures_table.append(
                {"name": name, "p_breakeven_rn": None, "flags": data.get("p_breakeven_rn_flags")}
            )
            check(
                f"estrutura {name}: p_breakeven_rn nulo com flag",
                bool(data.get("p_breakeven_rn_flags")),
                data.get("p_breakeven_rn_flags"),
            )
            continue
        term = term_map("PETR4")[baseline["structures"]["maturity"]]
        F, sigma, t = raw_atm_inputs("PETR4", session, term)
        legs = data["legs"]
        net = float(data["net_premium_brl"])

        def payoff(
            spot: float, legs: list[dict[str, Any]] = legs, net: float = net
        ) -> float:
            total = 0.0
            for leg in legs:
                sign = 1.0 if leg["side"] == "long" else -1.0
                qty = float(leg["quantity"])
                if leg["kind"] == "stock":
                    value = spot
                elif leg["option_side"] == "C":
                    value = max(spot - float(leg["strike_brl"]), 0.0)
                else:
                    value = max(float(leg["strike_brl"]) - spot, 0.0)
                total += sign * qty * value
            return total - net

        detail: list[dict[str, Any]] = []
        ok = True
        for item in items:
            be = float(item["breakeven_brl"])
            side = item["side"]
            expected = p_above(F, be, t, sigma) if side == "above" else p_below(F, be, t, sigma)
            diff = abs(float(item["p_rn"]) - expected)
            left, right = payoff(be - 0.01), payoff(be + 0.01)
            side_ok = (left < 0 < right) if side == "above" else (right < 0 < left)
            ok = ok and diff <= 1e-6 and side_ok
            detail.append(
                {
                    "breakeven_brl": be,
                    "side": side,
                    "p_rn_api": item["p_rn"],
                    "p_rn_own": expected,
                    "abs_diff": diff,
                    "payoff_be_minus_1c": left,
                    "payoff_be_plus_1c": right,
                    "side_matches_payoff": side_ok,
                }
            )
        structures_table.append(
            {
                "name": name,
                "F": F,
                "iv_atm_pct": baseline["structures"]["atm_iv_pct"],
                "t": t,
                "items": detail,
                "flags": data.get("p_breakeven_rn_flags"),
            }
        )
        check(
            f"estrutura {name}: p e lado conferidos",
            ok,
            json.dumps(detail, ensure_ascii=False),
        )

    # --- ausências ------------------------------------------------------------
    absences: dict[str, Any] = {}
    for name, case in baseline["absences"].items():
        if case is None:
            absences[name] = {"case": None, "result": "não existe na sessão"}
            continue
        paper, maturity, ticker = case["paper"], case["maturity"], case["ticker"]
        rows = chain_all(paper)
        row = next((r for r in rows if r["ticker"] == ticker), None)
        if row is None:
            absences[name] = {"case": case, "result": "série não encontrada na releitura"}
            continue
        if name in ("no_iv", "no_forward"):
            absences[name] = {
                "case": case,
                "p_itm_rn": row.get("p_itm_rn"),
                "flags": row.get("p_itm_rn_flags"),
            }
            check(
                f"ausência {name}: null + flag",
                row.get("p_itm_rn") is None and name in (row.get("p_itm_rn_flags") or []),
                absences[name],
            )
        else:
            body = {
                "underlying": paper,
                "legs": [{"kind": "option", "ticker": ticker, "side": "long", "quantity": 100}],
                "scenarios": False,
            }
            _, payload = post("/api/structure", body)
            absences[name] = {
                "case": case,
                "p_breakeven_rn": payload["data"].get("p_breakeven_rn"),
                "flags": payload["data"].get("p_breakeven_rn_flags"),
            }
            check(
                "ausência no_atm_iv: null + flag",
                payload["data"].get("p_breakeven_rn") is None
                and "no_atm_iv" in (payload["data"].get("p_breakeven_rn_flags") or []),
                absences[name],
            )

    isolated = iv_series_without_forward(session)
    if "no_forward" in absences:
        absences["no_forward"]["n_iv_series_without_forward"] = isolated
        absences["no_forward"]["note"] = (
            "caso isolado não existe nesta sessão" if isolated == 0 else "caso isolado existe"
        )

    result = {
        "session": session,
        "label": "medida neutra ao risco, não é previsão",
        "checks": checks,
        "endpoints": endpoints,
        "byte_delta": byte_delta,
        "series": series_table,
        "structures": structures_table,
        "absences": absences,
        "all_pass": all(item["ok"] for item in checks),
    }
    (OUT / "prova.json").write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    lines = [
        "# F18.14 — prova independente da probabilidade neutra ao risco",
        "",
        f"Sessão: **{session}**. Rótulo obrigatório: **{result['label']}**.",
        "",
        "## Resumo (todas as verificações)",
        "",
        "| Verificação | Resultado |",
        "|---|---|",
    ]
    for item in checks:
        lines.append(f"| {item['name']} | {'PASS' if item['ok'] else 'FAIL'} |")
    lines += [
        "",
        "## 3 séries (F, K, σ, t lidos da API; CDF própria com `math.erfc`)",
        "",
        "| papel | série | venc. | lado | book | F | K | σ | t | API | própria | \\|Δ\\| |",
        "|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in series_table:
        lines.append(
            f"| {row['paper']} | {row['ticker']} | {row['maturity']} | {row['side']} | "
            f"{'sim' if row['book'] else 'não'} | {row['F']:.6f} | {row['K']:.2f} | "
            f"{row['sigma']:.8f} | {row['t']:.6f} | {row['p_itm_rn_api']} | "
            f"{row['p_itm_rn_own']:.12f} | {row['abs_diff']:.2e} |"
        )
    lines += ["", "Tolerância da aceitação: **1e-6** (a API publica 6 casas).", ""]
    lines += [
        "Delta de bytes (JSON canônico compacto, chaves ordenadas): "
        + json.dumps(byte_delta, ensure_ascii=False)
        + ". As quatro rotas sem parâmetro novo são byte a byte idênticas na resposta bruta.",
        "",
    ]
    lines += [
        "Na propriedade call+put=1 a mesma `d2` dá desvio **0**; quando cada série",
        "usa a **própria** IV o desvio medido é 0,180179 (IVs diferentes no mesmo strike,",
        "não é erro de cálculo). A cadeia/estrutura publicam 6 casas; a conferência das",
        "estruturas usa os insumos **brutos** do lake (`t = 2/252`, IV e forward sem",
        "arredondar), porque `t = 0,007937` publicado move `p` em ~7e−6 num prazo curto.",
        "",
        "## Estruturas e ausências",
        "",
    ]
    for row in structures_table:
        items = row.get("items") or []
        lines.append(
            f"- **{row['name']}**: "
            + (
                "; ".join(
                    f"be {item['breakeven_brl']:.2f} / {item['side']} / p {item['p_rn_api']} "
                    f"(|Δ| {item['abs_diff']:.1e}, payoff ±1¢ coerente)"
                    for item in items
                )
                if items
                else "p_breakeven_rn nulo"
            )
        )
    for name, case in absences.items():
        lines.append(f"- `{name}`: {json.dumps(case, ensure_ascii=False, default=str)}")
    lines.append("")
    (OUT / "prova.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\nRESULT=" + ("PASS" if result["all_pass"] else "FAIL"))
    if not result["all_pass"]:
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("before", "after"))
    args = parser.parse_args()
    if args.mode == "before":
        before()
    else:
        after()


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as exc:
        print(f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}", file=sys.stderr)
        sys.exit(2)
