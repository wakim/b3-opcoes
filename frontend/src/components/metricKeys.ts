/** Campo da API → slug do verbete em `docs/glossario.md`.
 *
 * O slug é o que `b3o.api.glossary.slugify` produz (minúsculas, sem acento,
 * pontuação → `-`). Se a resposta de `/api/glossary/{key}` der 404, a chave
 * está errada: corrija aqui, não no componente. Nenhum número nasce aqui.
 *
 * F9: `term`/`variant`/`params` são opcionais e retrocompatíveis. O slug
 * continua saindo de `KEYS`, nunca do rótulo visível.
 */
import type { CopyParams, PresentationKey } from '../lib/presentation'

export type OpenMetric = (
  field: string,
  label: string,
  value: string,
  term?: PresentationKey,
  variant?: string,
  params?: CopyParams,
) => void

export interface ModalTarget {
  field: string
  label: string
  value: string
  term?: PresentationKey
  variant?: string
  params?: CopyParams
}

const KEYS: Record<string, string> = {
  // Nível 1 — preço e prêmio
  spot_brl: 'preco-spot-fechamento',
  spot: 'preco-spot-fechamento',
  close_brl: 'premio-bid-e-ask',
  mid_brl: 'premio-bid-e-ask',
  bid_brl: 'premio-bid-e-ask',
  ask_brl: 'premio-bid-e-ask',
  spread_brl: 'spread',
  spread_pct: 'spread',
  strike_brl: 'strike-e-vencimento',
  entry_strike_brl: 'strike-e-vencimento',
  current_strike_brl: 'strike-e-vencimento',
  maturity: 'strike-e-vencimento',
  iv_pct: 'volatilidade-implicita-iv',
  entry_iv_pct: 'volatilidade-implicita-iv',
  entry_iv_atm_30d: 'iv-atm-30d',
  current_iv_atm_30d: 'iv-atm-30d',
  exp_move_1s: 'expected-move',
  exp_move_1s_30d: 'expected-move',
  delta: 'delta',
  net_premium_brl: 'premio-liquido-de-uma-estrutura',
  payoff: 'payoff-no-vencimento',
  breakeven_brl: 'breakeven',
  legs: 'perna-de-uma-posicao',

  // Nível 2 — contexto
  iv_atm_30d: 'iv-atm-30d',
  iv_atm: 'iv-atm-30d',
  iv_atm_30cd: 'iv-atm-30-dias-corridos-comparacao',
  iv_rank_252: 'iv-rank-e-percentil',
  iv_pct_252: 'iv-rank-e-percentil',
  rv20: 'volatilidade-realizada-rv',
  rv30: 'volatilidade-realizada-rv',
  rv60: 'volatilidade-realizada-rv',
  rv_shock_share_pct: 'pregao-dominante-na-rv',
  rv_shock_date: 'pregao-dominante-na-rv',
  vrp: 'vrp',
  vrp_z_252: 'z-score-do-vrp',
  rr25: 'skew-e-risk-reversal',
  bfly25: 'butterfly',
  ts_slope_30_90: 'estrutura-a-termo',
  max_loss_brl: 'perda-maxima-ganho-maximo-e-capital-comprometido',
  max_gain_brl: 'perda-maxima-ganho-maximo-e-capital-comprometido',
  capital_committed_brl: 'perda-maxima-ganho-maximo-e-capital-comprometido',
  capital_limit_brl: 'limite-de-capital',
  pnl_brl: 'p-l-da-posicao',
  pnl_pct: 'p-l-da-posicao',
  pnl_frac: 'p-l-como-fracao-pnl-frac',
  delta_exposure_brl: 'exposicao-delta-em-reais',
  days_to_expiry: 'sessoes-ate-o-vencimento',
  scenarios: 'cenario-spot-iv-dias',
  volume: 'volume-e-open-interest',
  days_to_liquidate: 'dias-para-liquidar',

  // Diário e calibração pessoal
  decision_type: 'decisao-registrada',
  horizon_sessions: 'horizonte-em-sessoes',
  observed: 'observado',
  prediction_status: 'desfecho-da-previsao',
  sample_n: 'amostra-n',
  void_count: 'sem-dados-void',
  personal_hit_rate: 'taxa-de-acerto-pessoal',

  // Ficha de entrada (F19.14): campos da ficha e da faixa de liquidez.
  entry_price_brl: 'preco-de-entrada-da-ficha',
  entry_sheet_breakeven_brl: 'breakeven-da-serie',
  breakeven_move_pct: 'movimento-ate-o-breakeven',
  breakeven_move_sigma: 'breakeven-em-sigmas',
  theta_pct_premium: 'theta-sobre-o-premio',
  elasticity: 'elasticidade-da-entrada',
  roundtrip_cost_pct: 'custo-de-ida-e-volta-da-ficha',
  p_itm_rn: 'probabilidade-neutra-ao-risco',
  du: 'dias-uteis-ate-o-vencimento-da-serie',
  oi_qty: 'posicao-em-aberto-da-serie',
  trades_5d: 'negocios-da-serie',
  liquidity_tier: 'faixa-de-liquidez',

  // Nível 3 — gregas e modelo
  theta_brl: 'theta',
  vega_brl: 'vega',
  iv_fwd_sensitivity_pts: 'sensibilidade-da-iv-ao-forward',
  iv_site_pct: 'iv-no-padrao-dos-sites',
  gamma: 'gamma',
  forward_brl: 'forward-implicito',
  forward_30d: 'forward-implicito',
  df: 'fator-de-desconto-df',
  implied_div_yield_30d: 'dividendo-implicito',
  implied_div_pv_brl: 'dividendo-implicito-por-vencimento',
  implied_div_yield_pct: 'dividendo-implicito-por-vencimento',
  style: 'estilo-americana-europeia',
}

export function glossaryKey(field: string): string | null {
  return KEYS[field] ?? null
}

/** Campo da API → chave semântica do dicionário de apresentação (F9).
 *
 * Não altera `KEYS`: o slug do glossário e a chave de rótulo são eixos
 * independentes. Código desconhecido devolve `null` e o chamador cai no
 * fallback explícito.
 */
const FIELD_PRESENTATION: Record<string, PresentationKey> = {
  spot_brl: 'spot',
  spot: 'spot',
  close_brl: 'spot',
  mid_brl: 'spot',
  bid_brl: 'bid_ask',
  ask_brl: 'bid_ask',
  spread_brl: 'spread',
  spread_pct: 'spread',
  strike_brl: 'strike',
  entry_strike_brl: 'strike',
  current_strike_brl: 'strike',
  maturity: 'maturity',
  iv_pct: 'iv_pct',
  entry_iv_pct: 'iv_pct',
  exp_move_1s: 'atm',
  exp_move_1s_30d: 'atm',
  delta: 'delta',
  net_premium_brl: 'net_premium',
  payoff: 'payoff',
  breakeven_brl: 'breakeven',
  legs: 'leg',
  iv_atm_30d: 'iv_atm_30d',
  iv_atm: 'iv_atm_30d',
  entry_iv_atm_30d: 'iv_atm_30d',
  current_iv_atm_30d: 'iv_atm_30d',
  iv_rank_252: 'iv_rank',
  iv_pct_252: 'iv_rank',
  rv20: 'rv',
  rv30: 'rv',
  rv60: 'rv',
  rv_shock_share_pct: 'rv_shock',
  rv_shock_date: 'rv_shock',
  vrp: 'vrp',
  vrp_z_252: 'vrp_z',
  rr25: 'rr25',
  bfly25: 'bfly25',
  ts_slope_30_90: 'structure',
  max_loss_brl: 'max_loss',
  max_gain_brl: 'max_gain',
  capital_committed_brl: 'capital',
  capital_limit_brl: 'capital_limit',
  pnl_brl: 'pnl',
  pnl_pct: 'pnl',
  pnl_frac: 'pnl',
  delta_exposure_brl: 'delta',
  days_to_expiry: 'sessions_to_expiry',
  scenarios: 'scenarios',
  volume: 'volume',
  days_to_liquidate: 'days_to_liquidate',
  decision_type: 'decision',
  horizon_sessions: 'horizon',
  observed: 'observed',
  prediction_status: 'prediction_status_journal',
  sample_n: 'sample_n',
  void_count: 'void',
  personal_hit_rate: 'personal_hit_rate',
  theta_brl: 'theta',
  vega_brl: 'vega',
  iv_fwd_sensitivity_pts: 'iv_forward_sens',
  iv_site_pct: 'iv_site',
  iv_atm_30cd: 'iv_atm_30cd',
  gamma: 'gamma',
  forward_brl: 'forward',
  forward_30d: 'forward',
  df: 'df',
  implied_div_yield_30d: 'forward',
  implied_div_pv_brl: 'implied_div',
  implied_div_yield_pct: 'implied_div',
  style: 'option_style',
}

export function presentationKeyForField(field: string): PresentationKey | null {
  return FIELD_PRESENTATION[field] ?? null
}
