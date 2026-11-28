"""F10 — aplica as tolerâncias pré-registradas (`docs/f10-tolerancias.md`, ADR-056).

Uso (container ``test``, pela raiz)::

    podman compose run --rm test python scripts/bench_gates.py \\
        --date AAAA-MM-DD --input-dir /data/bench/AAAA-MM-DD \\
        --compare /data/out/benchmark-AAAA-MM-DD-....json \\
        --output /data/out/benchmark-AAAA-MM-DD-gates.json

Lê três coisas, nenhuma escrita além do ``--output`` (recusa sobrescrever):

* o JSON do ``bench_compare.py`` (diferenças já casadas e normalizadas);
* os brutos da captura, pelos parsers do próprio ``bench_compare.py``
  (``du``, estilo, volume/negócios, OI, prêmio com data do negócio);
* o lake, por DuckDB direto nos Parquet (COTAHIST, ``metrics_term``,
  ``open_interest``) — o lado interno dos campos diretos e o recálculo
  independente de ``days_to_liquidate``.

Os limiares são os do documento e **não** são parâmetros: mudar um limiar é
novo pré-registro. Cada linha do documento vira uma linha de saída com
``kind`` (``gate`` | ``alarm`` | ``descriptive`` | ``excluded``), ``n``,
``n_pass``/``n_fail`` (gate) ou ``n_outliers`` (alarme), exemplos e
``verdict``: ``pass`` | ``fail`` | ``unavailable`` | ``descriptive`` | ``excluded``.
Um gate só passa com ``n > 0`` e zero falhas; sem dado é ``unavailable``.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb

from b3o.derive.calendar import trading_sessions

SCRIPTS = Path(__file__).resolve().parent
DATA = Path("/data")
TOLERANCE_DOC = "docs/f10-tolerancias.md"

# Limiares do pré-registro (ADR-056). Não alterar sem novo registro.
SPOT_TOL = 0.005
PREMIUM_TOL = 0.005
VOLUME_TOL = 0.005
B3LAB_TOL = 0.00005
B3LAB_THETA_TOL = 0.0000725
THEO_CLOSE_TOL = 0.005
IV_ALARM = 5.0
DELTA_ALARM = 0.05
IV_ATM_ALARM = 2.0
RV_TOL = 5e-7
VRP_IDENTITY_TOL = 1e-6
SKEW_ALARM = 5.0
CARRY_MAX = 0.05
CARRY_MIN = -0.25
DTL_REL_TOL = 1e-6
STRUCT_PREMIUM_TOL = 0.50
STRUCT_BREAKEVEN_TOL = 0.25

# Pré-registro v2 (ADR-058, 28/11/2026): substitui A3, A6 e D5 a partir da
# primeira sessão capturada depois do registro. Sessões anteriores (25/11, 27/11)
# continuam julgadas pela v1 — nada é reavaliado (P-L).
V2_FROM = date(2026, 11, 30)
VRP_IDENTITY_TOL_V2 = 1.5e-6  # 3 insumos × meia unidade da 6ª casa (5e-7)
VRP_FLOAT_EPS = 1e-12
VOLUME_REL_ALARM_V2 = 0.01  # |d|/volume_OBM; o OBM soma algo fora do COTAHIST


def load_bench_compare() -> Any:
    spec = importlib.util.spec_from_file_location("bench_compare", SCRIPTS / "bench_compare.py")
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    sys.modules["bench_compare"] = module
    sys.path.insert(0, str(SCRIPTS))
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def quantile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = p * (len(ordered) - 1)
    low = math.floor(position)
    high = math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def stats(values: list[float]) -> dict[str, Any]:
    absolute = [abs(v) for v in values]
    return {
        "n": len(values),
        "median_abs": statistics.median(absolute) if absolute else None,
        "p90_abs": quantile(absolute, 0.9),
        "max_abs": max(absolute) if absolute else None,
        "median_signed": statistics.median(values) if values else None,
    }


def gate(
    rid: str,
    metric: str,
    reference: str,
    rule: str,
    checks: list[dict[str, Any]],
    *,
    note: str | None = None,
    excluded: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Gate: cada check tem ``pass`` (bool); passa com n>0 e zero falhas."""
    fails = [c for c in checks if not c["pass"]]
    verdict = "unavailable" if not checks else ("pass" if not fails else "fail")
    return {
        "id": rid,
        "kind": "gate",
        "metric": metric,
        "reference": reference,
        "rule": rule,
        "n": len(checks),
        "n_pass": len(checks) - len(fails),
        "n_fail": len(fails),
        "verdict": verdict,
        "failures": fails[:25],
        "note": note,
        "outside_gate": (excluded or [])[:25],
        "n_outside_gate": len(excluded or []),
    }


def alarm(
    rid: str,
    metric: str,
    reference: str,
    rule: str,
    diffs: list[dict[str, Any]],
    threshold: float,
    *,
    key: str = "difference",
    note: str | None = None,
) -> dict[str, Any]:
    values = [d[key] for d in diffs if d.get(key) is not None]
    outliers = sorted(
        (d for d in diffs if d.get(key) is not None and abs(d[key]) > threshold),
        key=lambda d: -abs(d[key]),
    )
    return {
        "id": rid,
        "kind": "alarm",
        "metric": metric,
        "reference": reference,
        "rule": rule,
        **stats(values),
        "threshold": threshold,
        "n_outliers": len(outliers),
        "outliers": outliers[:40],
        "verdict": "descriptive" if values else "unavailable",
        "note": note,
    }


def descriptive(
    rid: str,
    metric: str,
    reference: str,
    reason: str,
    diffs: list[dict[str, Any]] | None = None,
    key: str = "difference",
) -> dict[str, Any]:
    values = [d[key] for d in (diffs or []) if d.get(key) is not None]
    return {
        "id": rid,
        "kind": "descriptive",
        "metric": metric,
        "reference": reference,
        "reason": reason,
        **stats(values),
        "verdict": "descriptive",
        "examples": (diffs or [])[:10],
    }


def excluded(rid: str, metric: str, reason: str) -> dict[str, Any]:
    return {
        "id": rid,
        "kind": "excluded",
        "metric": metric,
        "reason": reason,
        "verdict": "excluded",
    }


# --------------------------------------------------------------------------- #
# Lake (lado interno dos campos diretos)
# --------------------------------------------------------------------------- #


class Lake:
    def __init__(self, session: date) -> None:
        self.session = session
        self.con = duckdb.connect()
        year = session.year
        self.raw = f"/data/raw_cotahist/year={year}/*.parquet"
        self.raw_all = "/data/raw_cotahist/year=*/*.parquet"

    def options(self) -> dict[str, dict[str, Any]]:
        rows = self.con.execute(
            f"SELECT ticker, close, quote_factor, trades, style, strike, maturity, side"
            f" FROM read_parquet('{self.raw}') WHERE refdate = ? AND tpmerc IN ('070','080')",
            [self.session],
        ).fetchall()
        return {
            r[0]: {
                "close_brl": r[1] / r[2] / 100.0,
                "trades": r[3],
                "style": r[4],
                "strike_cents": r[5],
                "maturity": r[6].isoformat(),
                "side": r[7],
            }
            for r in rows
        }

    def spot(self, paper: str) -> dict[str, Any] | None:
        row = self.con.execute(
            f"SELECT close, trades, volume, qty, tpmerc FROM read_parquet('{self.raw}')"
            " WHERE refdate = ? AND ticker = ? AND tpmerc IN ('010','020')"
            " ORDER BY CASE WHEN tpmerc = '010' THEN 0 ELSE 1 END LIMIT 1",
            [self.session, paper],
        ).fetchone()
        if row is None:
            return None
        return {
            "close_brl": row[0] / 100.0,
            "trades": row[1],
            "volume_brl": row[2] / 100.0,
            "qty": row[3],
            "market": row[4],
        }

    def underlying_flags(self, paper: str) -> set[str]:
        row = self.con.execute(
            "SELECT flags FROM read_parquet('/data/metrics_underlying/year=*/part-0.parquet')"
            " WHERE refdate = ? AND underlying = ?",
            [self.session, paper],
        ).fetchone()
        return set(row[0] or []) if row else set()

    def dividend_dates(self, paper: str) -> set[date]:
        """Datas ex de provento do papel no lake (B2, `strike_events.kind = dividend`)."""
        rows = self.con.execute(
            "SELECT DISTINCT date FROM read_parquet('/data/strike_events/**/*.parquet')"
            " WHERE underlying = ? AND kind = 'dividend' AND date <= ?",
            [paper, self.session],
        ).fetchall()
        return {r[0] for r in rows}

    def window_start(self, window: int, ex_dates: set[date]) -> date | None:
        """1ª barra da janela Yang-Zhang de ``window`` barras que termina na sessão,
        pulando as datas ex (mesma regra do ``bench_recalc.yang_zhang_vol``)."""
        sessions = [
            r[0]
            for r in self.con.execute(
                f"SELECT DISTINCT refdate FROM read_parquet('{self.raw_all}')"
                " WHERE refdate <= ? ORDER BY refdate",
                [self.session],
            ).fetchall()
        ]
        returns, index = 0, len(sessions) - 1
        while index >= 1 and returns < window - 1:
            if sessions[index] not in ex_dates:
                returns += 1
            index -= 1
        return sessions[index] if returns == window - 1 else None

    def du_by_maturity(self, paper: str) -> dict[str, int]:
        rows = self.con.execute(
            "SELECT maturity, t FROM read_parquet('/data/metrics_term/year=*/part-0.parquet')"
            " WHERE refdate = ? AND underlying = ?",
            [self.session, paper],
        ).fetchall()
        return {r[0].isoformat(): int(round(r[1] * 252)) for r in rows}

    def days_to_liquidate(self, paper: str) -> float | None:
        """OI (Total de posições, ações) das séries do papel vistas nas 20 sessões
        da janela ÷ quantidade média 20d do papel (sessão sem negócio conta 0)."""
        sessions = [
            r[0]
            for r in self.con.execute(
                f"SELECT DISTINCT refdate FROM read_parquet('{self.raw_all}')"
                " WHERE refdate <= ? ORDER BY refdate DESC LIMIT 20",
                [self.session],
            ).fetchall()
        ]
        if len(sessions) < 1:
            return None
        start = min(sessions)
        isin = self.con.execute(
            f"SELECT isin_underlying FROM read_parquet('{self.raw}') WHERE refdate = ?"
            " AND ticker = ? AND tpmerc IN ('010','020') LIMIT 1",
            [self.session, paper],
        ).fetchone()
        if isin is None:
            return None
        tickers = [
            r[0]
            for r in self.con.execute(
                f"SELECT DISTINCT ticker FROM read_parquet('{self.raw_all}')"
                " WHERE refdate BETWEEN ? AND ?"
                " AND tpmerc IN ('070','080') AND isin_underlying = ?",
                [start, self.session, isin[0]],
            ).fetchall()
        ]
        oi = self.con.execute(
            "SELECT sum(total_qty), count(*)"
            " FROM read_parquet('/data/open_interest/year=*/*.parquet')"
            " WHERE refdate = ? AND ticker IN (SELECT unnest(?::VARCHAR[]))",
            [self.session, tickers],
        ).fetchone()
        if not oi or not oi[1]:
            return None
        qty = self.con.execute(
            "SELECT refdate, qty, tpmerc FROM read_parquet(?) WHERE ticker = ?"
            " AND tpmerc IN ('010','020') AND refdate BETWEEN ? AND ?",
            [self.raw_all, paper, start, self.session],
        ).fetchall()
        by_day: dict[date, tuple[int, str]] = {}
        for day, q, market in qty:
            if day not in by_day or market == "010":
                by_day[day] = (q, market)
        total = sum(by_day[d][0] if d in by_day else 0 for d in sessions)
        avg = total / len(sessions)
        return float(oi[0]) / avg if avg > 0 else None


# --------------------------------------------------------------------------- #
# Avaliação
# --------------------------------------------------------------------------- #


def series_rows(compare: dict[str, Any], source: str, metric: str) -> list[dict[str, Any]]:
    out = []
    for row in compare["series_comparisons"].get(source, []):
        if row.get("metric") != metric or row.get("difference") is None:
            continue
        out.append(
            {
                "ticker": row.get("ticker"),
                "underlying": row.get("underlying"),
                "maturity": row.get("maturity"),
                "side": row.get("side"),
                "external": row["external"].get("normalized"),
                "internal": row["internal"].get("normalized"),
                "difference": row["difference"],
                "flags": row.get("flags"),
            }
        )
    return out


def by_metric(rows: list[dict[str, Any]], metric: str) -> list[dict[str, Any]]:
    return [r for r in rows if r.get("metric") == metric]


def obm_extra_days(session: date, captured: date, maturity: date) -> int:
    """24/12 e 31/12 úteis de anos posteriores ao da sessão em (captura, vencimento]:
    a B3 não tem pregão neles (o calendário interno os exclui) e o OBM os conta
    (medido em 25/11 e 27/11: +2 nos vencimentos de 2028)."""
    return sum(
        1
        for year in range(session.year + 1, maturity.year + 1)
        for day in (date(year, 12, 24), date(year, 12, 31))
        if captured < day <= maturity and day.weekday() < 5
    )


def black76(side: str, f: float, k: float, t: float, df: float, sigma: float) -> float:
    st = sigma * math.sqrt(t)
    d1 = (math.log(f / k) + 0.5 * st * st) / st
    d2 = d1 - st
    n = lambda x: 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))  # noqa: E731
    if side == "C":
        return df * (f * n(d1) - k * n(d2))
    return df * (k * n(-d2) - f * n(-d1))


def evaluate(args: argparse.Namespace) -> dict[str, Any]:
    bc = load_bench_compare()
    compare = json.loads(Path(args.compare).read_text(encoding="utf-8"))
    if compare.get("reference_date") != args.date:
        raise SystemExit(f"compare é de {compare.get('reference_date')}, pedido {args.date}")
    session = date.fromisoformat(args.date)
    notes: list[str] = []
    manifests = bc.discover_manifests(Path(args.input_dir), notes, session=args.date)
    capture = bc.verify_capture(manifests["capture"], args.date)
    obm = bc.parse_obm(bc.split_capture(capture, "obm", "obm"), args.date, notes)
    opc = bc.parse_opcoes(bc.split_capture(capture, "opcoes_net", "opcoes_net"), notes)
    lake = Lake(session)
    options = lake.options()
    v2 = session >= V2_FROM
    capture_manifest = json.loads(Path(manifests["capture"]).read_text(encoding="utf-8"))
    accessed = {
        e.get("artifact"): e.get("accessed_at") for e in capture_manifest.get("artifacts") or []
    }
    lake_sessions = [
        r[0]
        for r in lake.con.execute(
            "SELECT DISTINCT refdate FROM read_parquet('/data/raw_cotahist/year=*/*.parquet')"
        ).fetchall()
    ]

    def capture_date(name: str) -> date:
        """Data (BRT) em que o OBM serviu o artefato; sem registro, a da captura."""
        stamp = accessed.get(name) or capture_manifest["captured_at"]
        return datetime.fromisoformat(stamp).date()
    papers = sorted({row.get("underlying") for row in compare["underlying_comparisons"]})
    lines: list[dict[str, Any]] = []

    # ---------------- A. campos diretos ----------------
    spot_checks = []
    for row in by_metric(compare["underlying_comparisons"], "spot_brl"):
        d = row.get("difference")
        spot_checks.append(
            {
                "underlying": row.get("underlying"),
                "difference": d,
                "pass": d is not None and abs(d) <= SPOT_TOL,
            }
        )
    lines.append(gate("A1", "spot", "OBM OHLC", f"|d| <= {SPOT_TOL}", spot_checks))

    matched = {"obm": 0, "opcoes_net": 0}
    for source in matched:
        matched[source] = sum(
            1
            for r in compare["series_comparisons"].get(source, [])
            if r.get("metric") == "price" and r.get("match_method") == "exact"
        )
    lines.append(
        {
            "id": "A2",
            "kind": "gate",
            "metric": "strike + vencimento",
            "reference": "OBM, opcoes.net",
            "rule": "chave exata (ticker, vencimento, strike ¢, lado)",
            "n": sum(matched.values()),
            "n_pass": sum(matched.values()),
            "n_fail": 0,
            "verdict": "pass" if sum(matched.values()) else "unavailable",
            "note": "o casamento é exato por construção; série sem casamento fica fora "
            f"(`unmatched_*` no comparador: {matched})",
        }
    )

    du_checks = []
    seen_du: set[tuple[str, str]] = set()
    for paper in papers:
        internal = lake.du_by_maturity(paper)
        for path in sorted(
            Path(args.input_dir).glob(f"obm_underlying_{paper.lower()}_{paper.lower()}_*.json")
        ):
            payload = json.loads(path.read_text(encoding="utf-8"))
            for venc in payload.get("vencimentos") or []:
                key = (paper, venc["code"])
                if key in seen_du or venc["code"] not in internal:
                    continue
                seen_du.add(key)
                du_int = internal[venc["code"]]
                if du_int <= 0:
                    continue
                if v2:
                    captured = capture_date(path.name)
                    maturity = date.fromisoformat(venc["code"])
                    lag = len(
                        trading_sessions(
                            session + timedelta(days=1), captured, known=lake_sessions
                        )
                    )
                    extra = obm_extra_days(session, captured, maturity)
                    expected = du_int - lag + extra
                    du_checks.append(
                        {
                            "underlying": paper,
                            "maturity": venc["code"],
                            "du_obm": venc["du"],
                            "du_internal": du_int,
                            "capture_date": captured.isoformat(),
                            "capture_lag_sessions": lag,
                            "obm_extra_days": extra,
                            "du_expected": expected,
                            "pass": venc["du"] == expected,
                        }
                    )
                    continue
                du_checks.append(
                    {
                        "underlying": paper,
                        "maturity": venc["code"],
                        "du_obm": venc["du"],
                        "du_internal": du_int,
                        "pass": venc["du"] == du_int - 1,
                    }
                )
    lines.append(
        gate(
            "A3",
            "du",
            "OBM `vencimentos[].du`",
            (
                "v2 (ADR-058): du_OBM == du_interno − sessões B3 em (sessão, data da "
                "captura] + dias 24/12 e 31/12 úteis de anos posteriores ao da sessão "
                "em (captura, vencimento]"
                if v2
                else "du_OBM == du_interno - 1"
            ),
            du_checks,
            note="vencimento da própria sessão (du interno 0) fica fora",
        )
    )

    style_checks = []
    for item in opc["series"]:
        ticker = item["match"]["ticker"]
        lake_row = options.get(ticker)
        if lake_row is None or not item.get("style") or not lake_row["style"]:
            continue
        style_checks.append(
            {
                "ticker": ticker,
                "external": item["style"],
                "internal": lake_row["style"],
                "pass": item["style"] == lake_row["style"],
            }
        )
    lines.append(
        gate(
            "A4",
            "estilo A/E",
            "opcoes.net `Mod.`",
            "igualdade",
            style_checks,
            note="só séries com negócio na sessão (o lake só lista série negociada)",
        )
    )

    premium_checks, premium_out = [], []
    for item in obm["series"]:
        ticker = item["match"].get("ticker") if item.get("match") else item.get("ticker")
        lake_row = options.get(ticker)
        price = item.get("price")
        if price is None:
            continue
        if lake_row is None or not lake_row["trades"]:
            premium_out.append(
                {"ticker": ticker, "external": price, "reason": "sem negócio na sessão"}
            )
            continue
        diff = price - lake_row["close_brl"]
        premium_checks.append(
            {
                "source": "obm",
                "ticker": ticker,
                "external": price,
                "internal": lake_row["close_brl"],
                "difference": diff,
                "pass": abs(diff) <= PREMIUM_TOL,
            }
        )
    for item in opc["series"]:
        ticker = item["match"]["ticker"]
        raw = item.get("raw") or []
        price = item.get("price_normalized")
        traded_on = raw[11] if len(raw) > 11 else None
        lake_row = options.get(ticker)
        if price is None:
            continue
        if traded_on != args.date or lake_row is None:
            premium_out.append(
                {"ticker": ticker, "external": price, "reason": f"último negócio em {traded_on}"}
            )
            continue
        diff = price - lake_row["close_brl"]
        premium_checks.append(
            {
                "source": "opcoes_net",
                "ticker": ticker,
                "external": price,
                "internal": lake_row["close_brl"],
                "difference": diff,
                "pass": abs(diff) <= PREMIUM_TOL,
            }
        )
    lines.append(
        gate(
            "A5",
            "prêmio (fechamento)",
            "OBM `premio`, opcoes.net `Último`",
            f"|d| <= {PREMIUM_TOL} nas séries com negócio na sessão",
            premium_checks,
            excluded=premium_out,
        )
    )

    volume_checks = []
    for paper in papers:
        lake_spot = lake.spot(paper)
        bars = [
            b for b in obm["ohlc_qty_by_underlying"].get(paper, []) if b.get("date") == args.date
        ]
        if lake_spot is None or not bars:
            continue
        bar = bars[0]
        vf = bar.get("volume_financial_raw")
        tc = bar.get("trades_count_raw")
        if vf is not None:
            d = float(vf) - lake_spot["volume_brl"]
            volume_checks.append(
                {
                    "underlying": paper,
                    "field": "volume_financial",
                    "external": vf,
                    "internal": lake_spot["volume_brl"],
                    "difference": d,
                    "pass": abs(d) <= VOLUME_TOL,
                }
            )
        if tc is not None:
            volume_checks.append(
                {
                    "underlying": paper,
                    "field": "trades_count",
                    "external": tc,
                    "internal": lake_spot["trades"],
                    "difference": tc - lake_spot["trades"],
                    "pass": int(tc) == int(lake_spot["trades"]),
                }
            )
    if v2:
        vol_rows = [
            {
                **{k: v for k, v in c.items() if k != "pass"},
                "relative": c["difference"] / float(c["external"]) if c["external"] else None,
            }
            for c in volume_checks
            if c["field"] == "volume_financial"
        ]
        lines.append(
            alarm(
                "A6",
                "volume financeiro (papel)",
                "OBM OHLC",
                f"v2 (ADR-058): alarme |d|/volume_OBM > {VOLUME_REL_ALARM_V2}",
                vol_rows,
                VOLUME_REL_ALARM_V2,
                key="relative",
                note="o OBM soma negócios que não estão no COTAHIST (nem 010+020 nem 021 "
                "fecham, medido em 27/11): dado_externo, sem gate de igualdade",
            )
        )
        trade_rows = [
            {
                **{k: v for k, v in c.items() if k != "pass"},
                "cotahist_trades_truncated": int(c["external"]) > 99_999,
            }
            for c in volume_checks
            if c["field"] == "trades_count"
        ]
        lines.append(
            descriptive(
                "A6b",
                "negócios (papel)",
                "OBM OHLC",
                "v2 (ADR-058): o campo de negócios do COTAHIST tem 5 dígitos e trunca "
                "acima de 99.999, e o OBM conta além do COTAHIST — descritivo",
                trade_rows,
            )
        )
    else:
        lines.append(
            gate(
                "A6",
                "volume, negócios (papel)",
                "OBM OHLC",
                "volume |d| <= 0,005; negócios exatos",
                volume_checks,
            )
        )

    oi_rows = []
    oi_lake = dict(
        lake.con.execute(
            "SELECT ticker, total_qty FROM read_parquet('/data/open_interest/year=*/*.parquet')"
            " WHERE refdate = ?",
            [session],
        ).fetchall()
    )
    for item in obm["series"]:
        ticker = item["match"].get("ticker") if item.get("match") else item.get("ticker")
        if item.get("oi") is None or ticker not in oi_lake or not oi_lake[ticker]:
            continue
        oi_rows.append(
            {
                "ticker": ticker,
                "external": item["oi"],
                "internal": oi_lake[ticker],
                "ratio": item["oi"] / oi_lake[ticker],
            }
        )
    ratios = [r["ratio"] for r in oi_rows]
    lines.append(
        {
            "id": "A7",
            "kind": "descriptive",
            "metric": "OI por série",
            "reference": "OBM `oi`",
            "reason": (
                "unit_unknown: o OBM não publica a unidade; o pré-registro só dá gate "
                "com unidade confirmada"
            ),
            "n": len(oi_rows),
            "ratio_median": statistics.median(ratios) if ratios else None,
            "ratio_eq_1_share": (sum(1 for r in ratios if r == 1) / len(ratios))
            if ratios
            else None,
            "verdict": "descriptive",
            "examples": oi_rows[:10],
        }
    )

    # ---------------- B. B3Lab ----------------
    b3 = {m: series_rows(compare, "b3lab", m) for m in ("price", "delta", "gamma", "theta", "vega")}
    theo_checks, theo_close = [], []
    for row in compare["series_comparisons"].get("b3lab", []):
        if row.get("metric") != "price":
            continue
        inputs = (row.get("external_inputs") or {}).get("contract_inputs") or {}
        b3in = (row.get("external_inputs") or {}).get("b3lab_inputs") or {}
        try:
            f = float(inputs["F"])
            t = float(inputs["du"]) / 252.0
            df = math.exp(-float(b3in["rate_pct"]) / 100.0 * t)
            k = float(b3in["strike"])
            sigma = float(b3in["sigma_pct"]) / 100.0
        except KeyError, TypeError, ValueError:
            continue
        theo = black76(row["side"], f, k, t, df, sigma)
        ext = row["external"].get("normalized")
        close = row["internal"].get("normalized")
        if ext is not None:
            theo_checks.append(
                {
                    "ticker": row["ticker"],
                    "external": ext,
                    "internal_theoretical": theo,
                    "difference": ext - theo,
                    "pass": abs(ext - theo) <= B3LAB_TOL,
                }
            )
        if close is not None:
            theo_close.append(
                {
                    "ticker": row["ticker"],
                    "internal_theoretical": theo,
                    "close": close,
                    "difference": theo - close,
                    "pass": abs(theo - close) <= THEO_CLOSE_TOL,
                }
            )
    lines.append(
        gate(
            "B1",
            "preço teórico",
            "B3Lab × teórico interno (mesmos inputs)",
            f"|d| <= {B3LAB_TOL}",
            theo_checks,
        )
    )
    lines.append(
        gate(
            "B2",
            "teórico interno × fechamento",
            "inversão da IV gravada",
            f"|d| <= {THEO_CLOSE_TOL}",
            theo_close,
        )
    )
    for rid, metric, tol in (
        ("B3", "delta", B3LAB_TOL),
        ("B4", "gamma", B3LAB_TOL),
        ("B5", "vega", B3LAB_TOL),
        ("B6", "theta", B3LAB_THETA_TOL),
    ):
        checks = [dict(r, **{"pass": abs(r["difference"]) <= tol}) for r in b3[metric]]
        lines.append(
            gate(
                rid,
                metric,
                "B3Lab",
                f"|d| <= {tol}",
                checks,
                note="Θ já convertido dia corrido → dia útil pelo comparador"
                if metric == "theta"
                else None,
            )
        )
    lines.append(descriptive("B7", "rho", "B3Lab", "API não expõe ρ; B3Lab deriva com q fixo"))

    # ---------------- C. mercado (não equivalente) ----------------
    for rid, source in (("C1", "obm"), ("C2", "opcoes_net")):
        lines.append(
            alarm(
                rid,
                "iv por série",
                source,
                f"alarme |d| > {IV_ALARM} p.p.",
                series_rows(compare, source, "iv"),
                IV_ALARM,
            )
        )
    for rid, source in (("C3", "obm"), ("C4", "opcoes_net")):
        lines.append(
            alarm(
                rid,
                "delta por série",
                source,
                f"alarme |d| > {DELTA_ALARM}",
                series_rows(compare, source, "delta"),
                DELTA_ALARM,
            )
        )
    lines.append(descriptive("C5", "gamma/theta/vega dos sites", "OBM, opcoes.net", "unit_unknown"))
    atm = [
        {
            "underlying": r["underlying"],
            "difference": r.get("difference"),
            "external": (r.get("external") or {}).get("normalized"),
            "internal": (r.get("internal") or {}).get("normalized"),
        }
        for r in by_metric(compare["underlying_comparisons"], "iv_atm_30d")
    ]
    lines.append(
        alarm(
            "C6",
            "iv_atm_30d",
            "OBM `iv_atm_30d_ratio`",
            f"alarme |d| > {IV_ATM_ALARM}",
            atm,
            IV_ATM_ALARM,
        )
    )

    # ---------------- D. recalculados ----------------
    rec = defaultdict(list)
    for r in compare["recalculated"]:
        rec[r["metric"]].append(r)
    external_ex: dict[str, set[date]] = defaultdict(set)
    for item in obm.get("dividends") or []:
        try:
            external_ex[str(item.get("ticker") or "").strip().upper()].add(
                date.fromisoformat(str(item.get("date"))[:10])
            )
        except (TypeError, ValueError):
            continue
    windows = {"rv20": 20, "rv30": 30, "rv60": 60, "rv_shock_day": 30}
    for rid, metric in (("D1", "rv20"), ("D2", "rv30"), ("D3", "rv60"), ("D4", "rv_shock_day")):
        checks, outside = [], []
        for r in rec[metric]:
            d = r.get("difference")
            if d is None:
                continue
            ext_flags = set(r.get("flags") or []) | set(
                (r.get("external") or {}).get("flags") or []
            )
            ext_excl = "ex_div_excluded" in ext_flags
            int_excl = "ex_div_excluded" in lake.underlying_flags(r["underlying"])
            # Pré-registro: exclusão "só de um lado" é por EVENTO, com o evento
            # nomeado. Duas flags `ex_div_excluded` não bastam: o calendário do OBM
            # pode ter só o provento mais recente (ITUB4 27/11: OBM só 03/11; o B2
            # tem 01/09, 01/10 e 03/11 na janela de 60).
            ext_dates = external_ex.get(r["underlying"], set())
            int_dates = lake.dividend_dates(r["underlying"])
            start = lake.window_start(windows[metric], ext_dates | int_dates)
            window_dates = {
                x for x in ext_dates | int_dates if start is not None and start < x <= session
            }
            only_internal = sorted(
                x.isoformat() for x in window_dates if x in int_dates and x not in ext_dates
            )
            only_external = sorted(
                x.isoformat() for x in window_dates if x in ext_dates and x not in int_dates
            )
            entry = {
                "underlying": r["underlying"],
                "difference": d,
                "ex_div_excluded_external": ext_excl,
                "ex_div_excluded_internal": int_excl,
                "ex_dates_only_internal": only_internal,
                "ex_dates_only_external": only_external,
            }
            one_sided = ext_excl != int_excl or bool(only_internal or only_external)
            if abs(d) > RV_TOL and metric != "rv_shock_day" and one_sided:
                outside.append(
                    dict(
                        entry,
                        reason="metodologia: ex-dividendo excluído só de um lado "
                        f"(só interno: {only_internal or '—'}; só externo: {only_external or '—'})",
                    )
                )
                continue
            checks.append(dict(entry, **{"pass": abs(d) <= RV_TOL}))
        lines.append(
            gate(
                rid,
                metric,
                "OHLC OBM + Yang-Zhang local",
                f"|d| <= {RV_TOL}",
                checks,
                excluded=outside,
            )
        )
    und = {
        (r["underlying"], r["metric"]): r.get("difference")
        for r in compare["underlying_comparisons"]
    }
    rvd = {r["underlying"]: r.get("difference") for r in rec["rv30"]}
    vrp_checks = []
    for r in rec["vrp"]:
        d_vrp = r.get("difference")
        d_iv = und.get((r["underlying"], "iv_atm_30d"))
        d_rv = rvd.get(r["underlying"])
        if None in (d_vrp, d_iv, d_rv):
            continue
        resid = d_vrp - (d_iv - d_rv)
        vrp_checks.append(
            {
                "underlying": r["underlying"],
                "residual": resid,
                "pass": abs(resid)
                <= ((VRP_IDENTITY_TOL_V2 + VRP_FLOAT_EPS) if v2 else VRP_IDENTITY_TOL),
            }
        )
    lines.append(
        gate(
            "D5",
            "vrp",
            "identidade dos insumos",
            (
                f"v2 (ADR-058): |d_vrp − (d_iv − d_rv30)| <= {VRP_IDENTITY_TOL_V2} "
                f"(+{VRP_FLOAT_EPS} de float)"
                if v2
                else f"|d_vrp − (d_iv − d_rv30)| <= {VRP_IDENTITY_TOL}"
            ),
            vrp_checks,
        )
    )

    def rec_diffs(metric: str) -> list[dict[str, Any]]:
        return [
            {
                "underlying": r["underlying"],
                "difference": r.get("difference"),
                "external": (r.get("external") or {}).get("normalized"),
                "internal": (r.get("internal") or {}).get("normalized"),
            }
            for r in rec[metric]
        ]

    lines.append(
        descriptive(
            "D6",
            "iv_rank_252 / iv_pct_252",
            "OBM vi-histórico",
            "construção não equivalente",
            rec_diffs("iv_rank_252") + rec_diffs("iv_pct_252"),
        )
    )
    lines.append(
        descriptive("D7", "vrp_z_252", "—", "sem histórico externo", rec_diffs("vrp_z_252"))
    )
    for rid, metric in (("D8", "rr25"), ("D9", "bfly25"), ("D10", "ts_slope_30_90")):
        lines.append(
            alarm(
                rid,
                metric,
                "smile/termo OBM + fórmula local",
                f"alarme |d| > {SKEW_ALARM}",
                rec_diffs(metric),
                SKEW_ALARM,
            )
        )
    carry = []
    for r in rec["forward_30d"]:
        ext = (r.get("external") or {}).get("normalized")
        internal = (r.get("internal") or {}).get("normalized")
        if not ext or not internal:
            continue
        value = math.log(internal / ext) / (30 / 252)
        carry.append(
            {
                "underlying": r["underlying"],
                "external": ext,
                "internal": internal,
                "carry_pa": value,
                "outside_band": not (CARRY_MIN <= value <= CARRY_MAX),
            }
        )
    lines.append(
        {
            "id": "D11",
            "kind": "alarm",
            "metric": "forward_30d",
            "reference": "carry ETTJ + proventos anunciados",
            "rule": f"alarme se ln(F_int/F_ext)/T fora de [{CARRY_MIN}, {CARRY_MAX}]",
            "n": len(carry),
            "n_outliers": sum(1 for c in carry if c["outside_band"]),
            "rows": carry,
            "verdict": "descriptive" if carry else "unavailable",
        }
    )
    lines.append(
        excluded(
            "D12",
            "implied_div_yield_30d",
            "externo ≈ 0 por construção (external_announced_dividends_only)",
        )
    )
    lines.append(
        descriptive(
            "D13", "DF / curva", "ETTJ ANBIMA", "API não expõe DF; ETTJ ≠ DI", rec_diffs("df_30d")
        )
    )
    em_rows = []
    atm_by = {a["underlying"]: a for a in atm}
    for r in rec["exp_move_1s_30d"]:
        ext = (r.get("external") or {}).get("normalized")
        internal = (r.get("internal") or {}).get("normalized")
        a = atm_by.get(r["underlying"])
        if not ext or not internal or not a or not a.get("internal") or a.get("difference") is None:
            continue
        rel = abs(ext - internal) / internal
        limit = 2 * abs(a["difference"]) / a["internal"] + 0.01
        em_rows.append(
            {"underlying": r["underlying"], "relative": rel, "limit": limit, "alarm": rel > limit}
        )
    lines.append(
        {
            "id": "D14",
            "kind": "alarm",
            "metric": "exp_move_1s_30d",
            "reference": "IV ATM 30d OBM → construto",
            "rule": "alarme se |d|/em > 2·|d_iv_atm|/iv_atm + 0,01",
            "n": len(em_rows),
            "n_outliers": sum(1 for e in em_rows if e["alarm"]),
            "rows": em_rows,
            "verdict": "descriptive" if em_rows else "unavailable",
        }
    )
    dtl_checks = []
    for r in rec["days_to_liquidate"]:
        internal = (r.get("internal") or {}).get("normalized")
        independent = lake.days_to_liquidate(r["underlying"])
        if internal is None or independent is None:
            continue
        rel = abs(internal - independent) / independent
        # a API arredonda em 6 casas: o relativo inclui esse arredondamento
        dtl_checks.append(
            {
                "underlying": r["underlying"],
                "api": internal,
                "independent": independent,
                "relative": rel,
                "pass": rel <= max(DTL_REL_TOL, 5e-7 / independent),
            }
        )
    lines.append(
        gate(
            "D15",
            "days_to_liquidate",
            "recálculo independente no lake (DuckDB)",
            f"relativo <= {DTL_REL_TOL} (ou meia unidade da 6ª casa da API)",
            dtl_checks,
        )
    )
    lines.append(excluded("D16", "P&L / exposição Δ", "nenhuma posição avaliada no benchmark"))

    # ---------------- E. estruturas ----------------
    struct = defaultdict(list)
    for r in compare["structure_comparisons"]:
        struct[r["metric"]].append(r)
    prem = [
        {
            "structure": r.get("structure"),
            "difference": r.get("difference"),
            "pass": abs(r["difference"]) <= STRUCT_PREMIUM_TOL,
        }
        for r in struct["net_premium_brl"]
        if r.get("difference") is not None
    ]
    lines.append(gate("E1", "prêmio líquido", "montador OBM", f"|d| <= {STRUCT_PREMIUM_TOL}", prem))
    be = []
    for r in struct["breakeven_brl"]:
        ext = (r.get("external") or {}).get("normalized")
        internal = (r.get("internal") or {}).get("normalized")
        if (
            not isinstance(ext, list)
            or not isinstance(internal, list)
            or len(ext) != len(internal)
            or not ext
        ):
            continue
        diffs = [abs(a - b) for a, b in zip(sorted(ext), sorted(internal), strict=True)]
        be.append(
            {
                "structure": r.get("structure"),
                "external": ext,
                "internal": internal,
                "max_abs": max(diffs),
                "pass": max(diffs) <= STRUCT_BREAKEVEN_TOL,
            }
        )
    lines.append(
        gate("E2", "breakeven", "montador OBM (grade 0,50)", f"|d| <= {STRUCT_BREAKEVEN_TOL}", be)
    )
    lines.append(
        descriptive(
            "E3",
            "perda/ganho máximo",
            "montador OBM",
            "grade do montador (ADR-051)",
            [
                {"structure": r.get("structure"), "difference": r.get("difference")}
                for r in struct["max_loss_brl"] + struct["max_gain_brl"]
            ],
        )
    )
    lines.append(descriptive("E4", "gregas agregadas", "montador OBM", "o montador não as publica"))
    lines.append(
        excluded(
            "E5",
            "venda coberta, put caixa",
            "ADR-051 (unsupported_external / no_public_single_leg_control)",
        )
    )

    gates = [line for line in lines if line["kind"] == "gate"]
    summary = {
        "gates": len(gates),
        "gates_pass": sum(1 for g in gates if g["verdict"] == "pass"),
        "gates_fail": [g["id"] for g in gates if g["verdict"] == "fail"],
        "gates_unavailable": [g["id"] for g in gates if g["verdict"] == "unavailable"],
        "alarms_with_outliers": [
            item["id"] for item in lines if item["kind"] == "alarm" and item.get("n_outliers")
        ],
    }
    return {
        "schema": "b3o-f10-gates/1",
        "generated_at": datetime.now().astimezone().isoformat(),
        "reference_date": args.date,
        "tolerances": TOLERANCE_DOC,
        "compare": args.compare,
        "compare_model_version": compare.get("model_version"),
        "summary": summary,
        "lines": lines,
        "notes": notes[:50],
    }


def render_md(result: dict[str, Any]) -> str:
    out = [
        f"# F10 — gates de aderência · sessão {result['reference_date']}",
        "",
        f"Tolerâncias: `{result['tolerances']}` (ADR-056) · comparador: `{result['compare']}` "
        f"(modelo {result['compare_model_version']}) · gerado {result['generated_at']}",
        "",
        f"**Gates:** {result['summary']['gates_pass']}/{result['summary']['gates']} pass · "
        f"falha: {result['summary']['gates_fail'] or '—'} · "
        f"sem dado: {result['summary']['gates_unavailable'] or '—'} · "
        f"alarmes com outlier: {result['summary']['alarms_with_outliers'] or '—'}",
        "",
        "| ID | Tipo | Métrica | Referência | Regra / motivo | n | Resultado |",
        "|---|---|---|---|---|---:|---|",
    ]
    for line in result["lines"]:
        kind = line["kind"]
        if kind == "gate":
            res = f"**{line['verdict']}** ({line['n_pass']}/{line['n']})"
        elif kind == "alarm":
            res = f"{line.get('n_outliers', 0)} outlier(s)"
            if line.get("median_abs") is not None:
                res += (
                    f" · med {line['median_abs']:.4g} · P90 {line['p90_abs']:.4g}"
                    f" · máx {line['max_abs']:.4g}"
                )
        else:
            res = line["verdict"]
        rule = (line.get("rule") or line.get("reason") or "").replace("|", "\\|")
        out.append(
            f"| {line['id']} | {kind} | {line['metric']} | {line.get('reference', '')} | {rule} | "
            f"{line.get('n', '')} | {res} |"
        )
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--date", required=True)
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--compare", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    output = Path(args.output)
    md = output.with_suffix(".md")
    for path in (output, md):
        if path.exists():
            raise SystemExit(f"{path} já existe; não sobrescrevo")
    result = evaluate(args)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8"
    )
    md.write_text(render_md(result), encoding="utf-8")
    print(json.dumps(result["summary"], ensure_ascii=False))
    print(output, md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
