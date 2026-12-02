"""Sanidade extra do motor (fora da prova): ação pura, sessão única, hedge sem Δ."""

from datetime import date

from b3o.derive.strategy import (
    LegPath,
    LegPoint,
    LegSpec,
    PositionPath,
    PositionSpec,
    daily_pnl,
    metrics,
    pnl_at_expiry,
)

day = date(2026, 12, 1)
paper = PositionSpec(
    legs=(LegSpec(ticker="PETR4", kind="stock", side="long", qty=100),),
    underlying="PETR4",
    session=day,
    label="stock-only",
)
path = PositionPath(sessions=(day,), spot_brl=(41.79,), legs=())
pnl = daily_pnl(paper, path, 1.0, 2.0)
print("stock-only bruto:", pnl.gross_total_brl, "líquido:", pnl.net_total_brl,
      "custo:", [row.cost_brl for row in pnl.rows], "mark:", pnl.rows[0].mark_brl)
assert pnl.gross_total_brl == 0.0
assert pnl.rows[0].cost_brl == 3.0
assert pnl.net_total_brl == -3.0
expiry = pnl_at_expiry(paper, path)
print("stock-only no vencimento:", expiry.pnl_brl, expiry.flags)
assert expiry.pnl_brl == 0.0

# hedge sem delta em nenhuma sessão: não rebalanceia, não quebra
spec = PositionSpec(
    legs=(LegSpec(ticker="PETRL44", kind="option", side="long", qty=100, quote_factor=1,
                  maturity=date(2026, 12, 18), style="E", option_side="C",
                  strike_brl=43.16),),
    underlying="PETR4", session=day,
)
path2 = PositionPath(
    sessions=(day, date(2026, 12, 2)),
    spot_brl=(41.79, 41.90),
    legs=(LegPath("PETRL44", (LegPoint(day, 0.88, None, None, None),
                              LegPoint(date(2026, 12, 2), 0.95, None, None, None))),),
)
hedged = daily_pnl(spec, path2, 1.0, 1.0, hedge_delta=True)
print("hedge sem Δ:", [row.hedge_shares for row in hedged.rows], hedged.flags,
      "bruto:", hedged.gross_total_brl)
assert hedged.flags == ("hedge_delta_missing",)
assert hedged.rows[0].hedge_shares == 0.0

# painel de um trade com capital: drawdown % e P5 ausente
panel = metrics([hedged.as_trade_series()], capital_brl=1000.0)
print("painel:", panel.net_total_brl, panel.sharpe_annualized, panel.max_drawdown_pct,
      panel.p5_trade_brl, panel.flags)
assert panel.p5_trade_brl is None and "p5_unavailable" in panel.flags
assert panel.max_drawdown_pct is not None

empty = PositionPath(sessions=(day,), spot_brl=(41.79,), legs=())
print("ok — ação pura, sessão única, hedge sem Δ e painel de 1 trade")
