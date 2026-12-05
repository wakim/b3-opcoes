/** Contrato tipado da API do b3o — ÚNICO lugar com `fetch` no frontend.
 *
 * Escrito à mão a partir de /api/openapi.json + docs/contratos/onda-i.md e
 * onda-j.md: as rotas devolvem `dict` genérico, então a geração automática não
 * traria schema útil (ADR F5-stack). Se uma resposta mudar, muda aqui primeiro.
 *
 * Regra do projeto: o Python calcula, o frontend só formata o que vem daqui.
 */

export const API_BASE: string =
  (import.meta.env.VITE_API_BASE as string | undefined) ?? ''

export interface ApiErrorBody {
  code: string
  message: string
  hint: string
}

export interface Meta {
  total: number
  returned: number
  truncated: boolean
  /** Página atual (0-based) e próximo deslocamento; `null` na última página. */
  offset?: number
  next_offset?: number | null
  lists?: Record<string, { total: number; returned: number; truncated: boolean }>
  note?: string
  /** F18.13/F19.3 — ordem por métrica é apresentação, nunca nota de mérito. */
  sort_note?: string
}

export interface Envelope<T> {
  as_of_session: string | null
  model_version: number | null
  data: T
  meta?: Meta
}

export class ApiError extends Error {
  readonly code: string
  readonly hint: string
  readonly status: number

  constructor(status: number, body: ApiErrorBody) {
    super(body.message)
    this.name = 'ApiError'
    this.code = body.code
    this.hint = body.hint
    this.status = status
  }

  get isNotFound(): boolean {
    return this.status === 404 || this.code === 'not_found'
  }
}

/** Item de cobertura que não pôde ser lido: o erro mora **no item**, nunca vira 0. */
export interface CoverageError {
  error: ApiErrorBody
}

export interface CoverageUnderlying {
  rows: number
  iv_atm_30d: number
  vrp: number
  forward_30d: number
  days_to_liquidate: number
}

export interface CoverageSeries {
  rows: number
  is_liquid: number
}

/** Cobertura de métrica da sessão (F16, Fase 0) — `health.coverage` e `screen.summary.coverage`. */
export interface Coverage {
  session: string
  underlying: CoverageUnderlying | CoverageError
  series: CoverageSeries | CoverageError
  raw_series: number | CoverageError
  iv_atm_coverage_pct: number | null
  iv_atm_coverage_low: boolean | null
}

async function request<T>(path: string, init: RequestInit): Promise<Envelope<T>> {
  let response: Response
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: { Accept: 'application/json', ...(init.headers ?? {}) },
    })
  } catch (cause) {
    throw new ApiError(0, {
      code: 'network_error',
      message: cause instanceof Error ? cause.message : 'falha de rede',
      hint: 'confira se o servidor b3o está no ar e se a origem da API está correta (VITE_API_BASE)',
    })
  }

  let body: unknown
  try {
    body = await response.json()
  } catch {
    throw new ApiError(response.status, {
      code: 'bad_response',
      message: `resposta inválida de ${path}`,
      hint: 'a rota devolveu um corpo que não é JSON; confira o log do container',
    })
  }

  if (typeof body !== 'object' || body === null) {
    throw new ApiError(response.status, {
      code: 'bad_response',
      message: `corpo inesperado de ${path}`,
      hint: 'esperado um objeto JSON (envelope ou erro)',
    })
  }
  const obj = body as Record<string, unknown>
  const error = obj.error as ApiErrorBody | undefined
  if (!response.ok || error) {
    throw new ApiError(response.status, error ?? {
      code: 'http_error',
      message: `HTTP ${response.status} em ${path}`,
      hint: 'confira a rota e os parâmetros em /api/openapi.json',
    })
  }
  const meta = obj.meta as Meta | undefined
  // `offset`/`next_offset` identificam uma lista paginada: `truncated` indica
  // que ainda há linhas no universo, não que esta resposta foi cortada por
  // acidente. Só avisa quando o endpoint não oferece paginação.
  const paginated = meta?.offset !== undefined || meta?.next_offset !== undefined
  if (meta?.truncated && !paginated) {
    console.warn(`[b3o] resposta truncada em ${path}:`, meta.total)
  }
  return body as Envelope<T>
}

export function apiGet<T>(path: string, signal?: AbortSignal): Promise<Envelope<T>> {
  return request<T>(path, { method: 'GET', signal })
}

/** Cálculo de estrutura (POST /api/structure) — não grava nada e não exige token. */
export function apiPost<T>(path: string, body: unknown): Promise<Envelope<T>> {
  return request<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export const APP_TOKEN_STORAGE_KEY = 'b3o:app-token'

/**
 * Escrita do journal (F6): envia o token salvo neste navegador, se houver, sem expô-lo.
 * Sem token salvo a escrita vai sem cabeçalho: o servidor decide (ADR-044 — com
 * `APP_TOKEN` vazio as escritas são abertas; com token, responde 401).
 */
export function apiWrite<T>(path: string, body: unknown): Promise<Envelope<T>> {
  let token: string
  try {
    token = (typeof localStorage === 'undefined' ? '' : localStorage.getItem(APP_TOKEN_STORAGE_KEY))?.trim() ?? ''
  } catch {
    token = ''
  }
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (token) headers['X-App-Token'] = token
  return request<T>(path, {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
  })
}

// ---------------------------------------------------------------------------
// Tipos de domínio (espelham os dataclasses/serializações do backend)
// ---------------------------------------------------------------------------

export interface Health {
  last_session: string | null
  expected_last_session: string | null
  /** Pregões de atraso contra `expected_last_session`; item de erro quando a fonte falha. */
  age_sessions: number | { code?: string; message?: string } | null
  lake_sessions: unknown
  model_version: number
  ingest_model_version: number
  model_version_mismatch: boolean
  model_version_source: string
  model_version_note: string | null
  universe: unknown
  rate_source: unknown
  oi_unavailable: unknown
  earnings_coverage: unknown
  last_error: unknown
  as_of: string | null
  /** Cobertura de métrica da última sessão (F16, Fase 0); item com erro não é zero. */
  coverage?: Coverage
  /** Só no HTTP (ADR-044): `false` = escritas abertas, sem token. */
  writes_require_token?: boolean
  /** Sessões com OI publicado (BDI); a sessão mais recente pode faltar até a publicação. */
  oi_available_dates?: string[]
  f15?: F15Health
}

export interface MacroCalendarKind {
  /** Última data do tipo na agenda macro (YAML). */
  covered_until: string | null
}

/** F17.7 — calendário macro pela última sessão do lake, com cobertura por tipo. */
export interface MacroCalendarHealth {
  valid_until: string | null
  next_event: string | null
  stale: boolean | null
  by_kind?: Record<'copom' | 'fomc' | 'ipca', MacroCalendarKind>
  /** Presente quando `valid_until < sessão`. */
  error?: ApiErrorBody
}

export interface F15Health {
  macro_calendar?: MacroCalendarHealth
  f15_failures?: unknown[]
  [key: string]: unknown
}

export interface ScreenSummary {
  total: number
  ok: number
  excluded: number
  by_reason: Record<string, number>
  iv_median: number | null
  iv_count: number
  vrp_median: number | null
  vrp_count: number
  rate_sources: string[]
  outside_universe: string[]
  earnings_coverage_start: string | null
  /** Papéis `ok` com a flag `rv_shock_day` (ADR-035). */
  rv_shock_count: number
  rv_shock_dates: { date: string; count: number }[]
  /** Cobertura da sessão (F16, Fase 0); `null` quando o serviço não passou o bloco. */
  coverage: Coverage | null
  /** F17.1 — só quando algum filtro foi usado; `summary` continua do universo inteiro. */
  filter?: ScreenFilter
  /** F17.8 — só com `include=changes`: OI da sessão (tickers/ações) sem série viva mapeada a papel pelo ISIN. */
  oi_unmapped?: { tickers: number; qty: number; session: string }
}

export interface ScreenRow {
  underlying: string
  status: 'ok' | 'excluded'
  exclusion: string | null
  as_of_session: string
  model_version: number
  spot_brl: number | null
  iv_atm_30d: number | null
  iv_rank_252: number | null
  iv_pct_252: number | null
  rv20: number | null
  rv30: number | null
  rv60: number | null
  vrp: number | null
  vrp_z_252: number | null
  rr25: number | null
  bfly25: number | null
  ts_slope_30_90: number | null
  exp_move_1s_30d: number | null
  implied_div_yield_30d: number | null
  forward_30d: number | null
  days_to_liquidate: number | null
  rate_source: string | null
  n_series: number
  n_liquid_series: number
  n_expiries: number
  earnings_next_date: string | null
  earnings_next_kind: string | null
  earnings_before_expiry: boolean
  flags: string[]
  /** Pregão que mais pesa na variância de 30 pregões; flag `rv_shock_day` a partir de 50%. */
  rv_shock_date: string | null
  rv_shock_share_pct: number | null
  /** F17: blocos opcionais (`include=` no screen; sempre presentes em `underlying.summary`). */
  fronts?: Fronts
  vol_clean?: VolClean
  skew_pct?: SkewPct
  changes?: ScreenChanges
}

export interface ScreenData {
  session: string
  summary: ScreenSummary
  rows: ScreenRow[]
}

/** Busca todas as páginas de `/api/screen` (60 por vez) e devolve o universo inteiro.
 *
 * A API mantém o teto de 60 linhas por resposta; `meta.total` diz o tamanho do
 * universo e cada página traz `meta.next_offset`. A primeira chamada é
 * sequencial (para conhecer o total); as demais vão em paralelo.
 */
export async function fetchScreenAll(signal?: AbortSignal): Promise<Envelope<ScreenData>> {
  const limit = 60
  const first = await apiGet<ScreenData>(`/api/screen?max_rows=${limit}&offset=0`, signal)
  const total = first.meta?.total ?? first.data.rows.length
  const offsets: number[] = []
  for (let offset = limit; offset < total; offset += limit) offsets.push(offset)
  const pages = await Promise.all(
    offsets.map((offset) =>
      apiGet<ScreenData>(`/api/screen?max_rows=${limit}&offset=${offset}`, signal),
    ),
  )
  const rows = [...first.data.rows, ...pages.flatMap((page) => page.data.rows)]
  return {
    ...first,
    data: { ...first.data, rows },
    meta: {
      ...(first.meta ?? { total, returned: rows.length, truncated: false }),
      total,
      returned: rows.length,
      truncated: rows.length < total,
      offset: 0,
      next_offset: null,
    },
  }
}

export interface Term {
  maturity: string
  t: number
  iv_atm: number | null
  atm_strike_brl: number | null
  /** Série exata selecionada para a IV ATM do vencimento. */
  atm_ticker: string | null
  atm_side: string | null
  forward_brl: number | null
  /** `two_pairs`/`carry` são a escada da F16 (modelo 9); a origem vem com flag. */
  forward_method: 'crossing' | 'ols' | 'two_pairs' | 'carry' | 'none'
  exp_move_1s: number | null
  n_strikes: number
  n_liquid_strikes: number
  /** F11.2: R$/ação em valor presente (`S − F·DF`); `null` + flag sem forward/curva/prazo. */
  implied_div_pv_brl: number | null
  /** F11.2: dividendo implícito contínuo, % a.a. (`−100·ln(DF·F/S)/T`). */
  implied_div_yield_pct: number | null
  flags: string[]
}

export interface Smile {
  strike_brl: number
  iv_pct: number | null
  delta: number | null
  side: string
  is_liquid: boolean
}

export interface History {
  date: string
  iv_atm_30d: number | null
  rv30: number | null
  vrp: number | null
  vrp_z_252: number | null
  rr25: number | null
}

export interface Underlying {
  ticker: string
  in_universe: boolean
  summary: ScreenRow | null
  term: Term[]
  smile: Smile[]
  smile_maturity: string | null
  history: History[]
  iv_atm_30cd: number | null
  iv_atm_30cd_flags: string[]
  notes: string[]
  counts: { term: number; smile: number; history: number }
}

export interface ChainRow {
  ticker: string
  side: string
  style: string | null
  maturity: string
  strike_brl: number
  t: number
  bid_brl: number | null
  ask_brl: number | null
  mid_brl: number | null
  close_brl: number | null
  iv_pct: number | null
  delta: number | null
  gamma: number | null
  theta_brl: number | null
  vega_brl: number | null
  spread_brl: number | null
  spread_pct: number | null
  is_liquid: boolean
  flags: string[]
  /** Pontos de IV movidos por 1% de forward (F11.1, ADR-061); `null` + flag se indisponível. */
  iv_fwd_sensitivity_pts: number | null
  /** IV no padrão dos sites (F11.3, ADR-063), % a.a.; `null` + flag; só referência. */
  iv_site_pct: number | null
  /** Custo de ida e volta em pontos de vol (F16); `null` + flag sem custo/vega. */
  roundtrip_vol_pts?: number | null
  /** F17.2 — volume financeiro da sessão em R$ (`raw.volume / 100`); `null` + `no_trade`. */
  volume_brl?: number | null
  /** F17.2 — negócios da sessão (COTAHIST); acima de 100 mil pode estar truncado. */
  trades?: number | null
  /** F18.3 — negócios sem truncamento (`trades_bdi`, BDI); `null` + `trades_full_unavailable`. */
  trades_full?: number | null
  /** F17.2 — soma de negócios nas 5 sessões que terminam na sessão (0 é contagem real). */
  trades_5d?: number
  /** F17.2 — posição em aberto na unidade do ativo-objeto (ações); `null` + `oi_unavailable`. */
  oi_qty?: number | null
  oi_refdate?: string | null
  oi_change_1d_qty?: number | null
  oi_change_5d_qty?: number | null
  /** F17.2 — provento em dinheiro declarado entre a sessão e o vencimento (sem olhar o futuro). */
  ex_div_before_expiry?: boolean | null
  ex_div_amount_brl?: number | null
  /** F17.2/F18.3 — flags dos campos de fluxo/provento (`no_trade`, `oi_unavailable`, `oi_change_unavailable`, `trades_truncated`, `trades_full_unavailable`, `corporate_actions_unavailable`); `flags` guarda só o que já existia. */
  flow_flags?: string[]
  /** F18.14 — N(±d2) com F, K, σ e t gravados; medida neutra ao risco, não é previsão. */
  p_itm_rn?: number | null
  /** F18.14 — `no_iv` e/ou `no_forward` quando `p_itm_rn` não é calculável. */
  p_itm_rn_flags?: string[]
}

export interface ChainData {
  ticker: string
  rows: ChainRow[]
  notes: string[]
}

/** Página da cadeia unificada: grade inteira, incluindo séries sem delta. */
export const CHAIN_PAGE_SIZE = 60

/** Cadeia por strike: paginar por liquidez esconderia o começo da grade longe do dinheiro. */
export function chainPath(
  ticker: string,
  maturity: string | null | undefined,
  offset: number,
): string {
  const params = new URLSearchParams({
    liquidity: 'all',
    delta_min: '0',
    delta_max: '1',
    include_without_delta: 'true',
    sort: 'strike',
    max_rows: String(CHAIN_PAGE_SIZE),
    offset: String(offset),
  })
  if (maturity) params.set('expiry', maturity)
  return `/api/t/${encodeURIComponent(ticker)}/chain?${params.toString()}`
}

/** Busca o vencimento inteiro em paralelo, com teto de segurança de 10 páginas. */
export async function fetchChainAll(
  ticker: string,
  maturity: string | null | undefined,
  signal?: AbortSignal,
): Promise<Envelope<ChainData>> {
  const first = await apiGet<ChainData>(chainPath(ticker, maturity, 0), signal)
  const total = first.meta?.total ?? first.data.rows.length
  const pageCount = Math.min(10, Math.ceil(total / CHAIN_PAGE_SIZE))
  const offsets: number[] = []
  for (let page = 1; page < pageCount; page += 1) offsets.push(page * CHAIN_PAGE_SIZE)
  const pages = await Promise.all(
    offsets.map((offset) => apiGet<ChainData>(chainPath(ticker, maturity, offset), signal)),
  )
  const rows = [...first.data.rows, ...pages.flatMap((page) => page.data.rows)]
  return {
    ...first,
    data: { ...first.data, rows },
    meta: {
      ...(first.meta ?? { total, returned: rows.length, truncated: false }),
      total,
      returned: rows.length,
      truncated: rows.length < total,
      offset: 0,
      next_offset: null,
    },
  }
}

export interface LiquidRow {
  underlying: string
  ticker: string
  side: string
  style: string | null
  strike_brl: number
  maturity: string
  /** Volume financeiro do lake, já em reais — nunca reconstituído no frontend. */
  volume_brl: number
  trades: number
  /** F18.3 — negócios sem truncamento (`trades_bdi`); `null` + `trades_full_unavailable`. */
  trades_full?: number | null
  /** F18.3 — flags de fluxo (`trades_full_unavailable`, `trades_truncated`). */
  flow_flags?: string[]
  flags?: string[]
  spread_brl: number | null
  spread_pct: number | null
  iv_pct: number | null
  delta: number | null
  is_liquid: boolean
}

export interface LiquidData {
  session: string
  rows: LiquidRow[]
  notes: string[]
}

/** Ficha de entrada (F19.1–F19.3): um registro por série da sessão. */
export interface EntrySheetRow {
  ticker: string
  underlying: string
  side: string
  style: string | null
  maturity: string
  strike_brl: number | null
  t: number | null
  du: number | null
  iv_pct: number | null
  delta: number | null
  theta_brl: number | null
  spot_brl: number | null
  bid_brl: number | null
  ask_brl: number | null
  close_brl: number | null
  /** Movimento esperado a 1 sigma do mesmo vencimento, em fração. */
  exp_move_1s: number | null
  forward_brl: number | null
  entry_price_brl: number | null
  entry_from_close: boolean
  breakeven_brl: number | null
  breakeven_move_pct: number | null
  breakeven_move_sigma: number | null
  /** Theta por dia útil como % do prêmio — não é por dia corrido. */
  theta_pct_premium: number | null
  elasticity: number | null
  roundtrip_cost_pct: number | null
  /** Medida neutra ao risco; rótulo obrigatório, não é previsão. */
  p_itm_rn: number | null
  p_itm_rn_flags: string[]
  is_liquid: boolean
  /** Faixa calculada na leitura (ADR-110); `is_liquid` não muda. */
  liquidity_tier: string | null
  oi_qty: number | null
  oi_change_5d_qty: number | null
  trades_5d: number | null
  trades_full: number | null
  events_before_expiry: { date: string; kind: string; label: string }[]
  flags: string[]
  flow_flags: string[]
}

export interface EntrySheetData {
  session: string
  rows: EntrySheetRow[]
  notes: string[]
}

/** Parâmetros da ficha (§3.1 do contrato f19): filtram **antes** da paginação. */
export interface EntrySheetParams {
  tickers?: string
  side?: 'C' | 'P' | ''
  direction?: 'bought' | 'sold'
  du_min?: string
  du_max?: string
  delta_min?: string
  delta_max?: string
  max_breakeven_sigma?: string
  max_theta_pct?: string
  tier?: 'A' | 'B' | 'C'
  sort?: string
  order?: 'asc' | 'desc' | ''
}

/** Uma página da ficha (o teto de 60 KB pode devolver menos que `max_rows`). */
export function fetchEntrySheets(
  params: EntrySheetParams,
  offset = 0,
  signal?: AbortSignal,
): Promise<Envelope<EntrySheetData>> {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') query.set(key, String(value))
  }
  query.set('max_rows', String(60))
  query.set('offset', String(offset))
  return apiGet<EntrySheetData>(`/api/entry-sheets?${query.toString()}`, signal)
}

// ---------------------------------------------------------------------------
// F19 — filtros salvos, acertos e histórico condicional (contrato f19 §3.2–§3.3)
// ---------------------------------------------------------------------------

export type FilterOperator = '<' | '<=' | '>' | '>=' | '=' | 'between' | 'in'
export type FilterValue = number | string | Array<number | string>

export interface FilterCondition {
  field: string
  op: FilterOperator
  value: FilterValue
}

/** Versão salva (append-only): editar é gravar versão nova, nunca `UPDATE`. */
export interface FilterView {
  id: string
  name: string
  version: number
  definition: FilterCondition[]
  level: 'underlying' | 'series' | string
  created_at: string
  /** Sempre `null` hoje: não existe arquivamento (ADR-107). */
  archived_at: string | null
  /** `true` na última versão do nome; versões antigas continuam avaliando. */
  active: boolean
}

export interface FiltersData {
  filters: FilterView[]
}

export function fetchFilters(
  options: { history?: boolean; signal?: AbortSignal } = {},
): Promise<Envelope<FiltersData>> {
  const query = new URLSearchParams({ max_rows: '60', offset: '0' })
  if (options.history) query.set('history', 'true')
  return apiGet<FiltersData>(`/api/filters?${query.toString()}`, options.signal)
}

/** Linha de acerto: `screen` (papel) ou ficha (série) + valores das condições. */
export interface FilterMatchRow {
  underlying: string
  ticker?: string
  maturity?: string
  side?: string
  status?: string
  spot_brl?: number | null
  iv_atm_30d?: number | null
  n_liquid_series?: number
  n_expiries?: number
  entry_price_brl?: number | null
  delta?: number | null
  filter_values?: Record<string, number | string | null>
  [key: string]: unknown
}

export interface FilterMatchesData {
  filter: FilterView
  level: string
  rows: FilterMatchRow[]
  /** Denominador da sessão (`papers_evaluated`/`series_evaluated`) e acertos. */
  counts: Record<string, number>
  notes: string[]
  flags: string[]
}

export function fetchFilterMatches(
  filterId: string,
  options: { offset?: number; maxRows?: number; signal?: AbortSignal } = {},
): Promise<Envelope<FilterMatchesData>> {
  const query = new URLSearchParams({
    max_rows: String(options.maxRows ?? 60),
    offset: String(options.offset ?? 0),
  })
  return apiGet<FilterMatchesData>(
    `/api/filters/${encodeURIComponent(filterId)}/matches?${query.toString()}`,
    options.signal,
  )
}

export interface FilterPnlDistribution {
  median: number | null
  p25: number | null
  p75: number | null
  min: number | null
  max: number | null
}

export interface FilterHistoryStructureStats {
  n: number
  n_candidates: number
  n_pct: number
  n_void: number
  n_below_min: boolean
  n_mark_stale: number
  n_shock_window: number
  pnl_brl: FilterPnlDistribution | null
  pnl_pct_gross: FilterPnlDistribution | null
  /** Trilhas sem saída válida, por motivo. */
  void: Record<string, number> | null
}

export interface FilterHistoryBlock {
  call_atm_30du: FilterHistoryStructureStats
  put_atm_30du: FilterHistoryStructureStats
  stock: FilterHistoryStructureStats
}

export interface FilterHistorySample {
  label: string
  role: 'desenvolvimento' | 'fora_da_amostra' | string
  start: string
  end: string
  sessions: number
  papers_eligible: number
  papers_hit: number
  entries_base: number
  entries_conditional: number
}

export interface FilterHistoryStructure {
  id: string
  kind: string
  side: string
  option_side: string | null
  qty: number
  basis: string
}

/** `GET /api/filters/{id}/history`: só o arquivo gravado por `b3o filter-history`. */
export interface FilterHistoryData {
  as_of_session: string
  data_through_session: string
  model_version: number
  stock_version: number
  strategy_version: number
  schema_version: number
  kind: string
  filter: {
    id: string
    nome: string
    versao: number
    level: string
    definition: FilterCondition[]
    definition_sha256: string
  }
  prereg: {
    path: string
    sha256: string
    commit: string
    committed_at: string
  }
  samples: FilterHistorySample[]
  results: Record<
    string,
    {
      conditional: FilterHistoryBlock
      base_incondicional: FilterHistoryBlock
      base_mesmos_papeis: FilterHistoryBlock
    }
  >
  counts: Record<string, Record<string, number>>
  structures: FilterHistoryStructure[]
  checks: Record<string, unknown>
  audit: { trails_path: string; trails_rows: number; trails_sha256: string }
  notes: string[]
}

export function fetchFilterHistory(
  filterId: string,
  signal?: AbortSignal,
): Promise<Envelope<FilterHistoryData>> {
  return apiGet<FilterHistoryData>(
    `/api/filters/${encodeURIComponent(filterId)}/history`,
    signal,
  )
}

/** Grava versão nova de um filtro (POST /api/filters); nunca edita a anterior. */
export function saveFilter(
  body: { name: string; definition: FilterCondition[] },
): Promise<Envelope<{ filter: FilterView }>> {
  return apiWrite<{ filter: FilterView }>('/api/filters', body)
}

export interface SeriesPoint {
  date: string
  close_brl: number | null
  mid_brl: number | null
  iv_pct: number | null
  delta: number | null
  /** Posição no calendário do lake desde o 1º ponto: salto = pregões sem negócio. */
  session_index: number | null
  /** Perna e strike da data (o strike muda no meio da vida; armadilha 2). */
  leg_id: string | null
  strike_brl: number | null
}

export interface SeriesDetail {
  /** Ativo-objeto resolvido pelo ISIN; null quando o vínculo não está disponível. */
  underlying: string | null
  ticker: string
  maturity: string
  side: string
  style: string | null
  strike_brl: number
  leg_id: string
  t: number
  is_liquid: boolean
  flags: string[]
  gamma: number | null
  theta_brl: number | null
  vega_brl: number | null
  /** Sensibilidade da IV ao forward na última linha da série (F11.1). */
  iv_fwd_sensitivity_pts: number | null
  /** IV no padrão dos sites na última linha da série (F11.3). */
  iv_site_pct: number | null
  /** Custo de ida e volta em pontos de vol (F16); `null` + flag sem custo/vega. */
  roundtrip_vol_pts?: number | null
  /** F17.2 — volume financeiro da sessão em R$ (`raw.volume / 100`); `null` + `no_trade`. */
  volume_brl?: number | null
  /** F17.2 — negócios da sessão (COTAHIST); acima de 100 mil pode estar truncado. */
  trades?: number | null
  /** F18.3 — negócios sem truncamento (`trades_bdi`, BDI); `null` + `trades_full_unavailable`. */
  trades_full?: number | null
  /** F17.2 — soma de negócios nas 5 sessões que terminam na sessão (0 é contagem real). */
  trades_5d?: number
  /** F17.2 — posição em aberto na unidade do ativo-objeto (ações); `null` + `oi_unavailable`. */
  oi_qty?: number | null
  oi_refdate?: string | null
  oi_change_1d_qty?: number | null
  oi_change_5d_qty?: number | null
  /** F17.2 — provento em dinheiro declarado entre a sessão e o vencimento (sem olhar o futuro). */
  ex_div_before_expiry?: boolean | null
  ex_div_amount_brl?: number | null
  /** F17.2/F18.3 — flags dos campos de fluxo/provento (`no_trade`, `oi_unavailable`, `oi_change_unavailable`, `trades_truncated`, `trades_full_unavailable`, `corporate_actions_unavailable`); `flags` guarda só o que já existia. */
  flow_flags?: string[]
  last: SeriesPoint
  history: SeriesPoint[]
  counts: { history: number }
}

export interface StrikeEvent {
  date: string
  kind: string
  delta_strike: number | null
  factor: number | null
  n_series: number
  ambiguous: boolean
}

export interface EarningsEvent {
  date: string
  ref_period: string
  kind: 'actual' | 'estimated' | string
}

export interface Events {
  ticker: string
  maturities: string[]
  strike_events: StrikeEvent[]
  earnings: EarningsEvent[]
  next_earnings: EarningsEvent | null
  notes: string[]
  counts: { maturities: number; strike_events: number; earnings: number }
}

/** Uma sessão do lake no gráfico do papel; `null` = o papel não negociou. */
export interface PricePoint {
  date: string
  close_brl: number | null
  open_brl: number | null
  adj_factor: number
  traded: boolean
}

export interface PriceMark {
  date: string
  kind: 'dividend' | 'scale' | 'indeterminate' | 'earnings' | 'gap' | string
  value: number | null
  detail: string | null
}

export interface PricesData {
  ticker: string
  points: PricePoint[]
  marks: PriceMark[]
  flags: string[]
  notes: string[]
}

/** Todas as páginas de `/api/t/{ticker}/prices` (60 pontos por resposta). */
export async function fetchPricesAll(
  ticker: string,
  days: number,
  signal?: AbortSignal,
): Promise<Envelope<PricesData>> {
  const base = `/api/t/${encodeURIComponent(ticker)}/prices?days=${days}`
  const first = await apiGet<PricesData>(`${base}&offset=0`, signal)
  const total = first.meta?.total ?? first.data.points.length
  const step = first.meta?.returned || 60
  const offsets: number[] = []
  for (let offset = step; offset < total; offset += step) offsets.push(offset)
  const pages = await Promise.all(
    offsets.map((offset) => apiGet<PricesData>(`${base}&offset=${offset}`, signal)),
  )
  const points = [...first.data.points, ...pages.flatMap((page) => page.data.points)]
  return {
    ...first,
    data: { ...first.data, points },
    meta: {
      ...(first.meta ?? { total, returned: points.length, truncated: false }),
      total,
      returned: points.length,
      truncated: points.length < total,
      offset: 0,
      next_offset: null,
    },
  }
}

/** Perna resolvida do `POST /api/structure`; só o que a tela lê está tipado. */
export interface StructureLegResult {
  kind: string
  ticker: string
  iv_pct: number | null
  /** F11.1: pontos de IV por 1% de forward; `flags` só traz as flags dessa medida. */
  iv_fwd_sensitivity_pts: number | null
  flags: string[]
  [key: string]: unknown
}

/** Tarifas de uma classe, em % do financeiro da perna (F16, Fase C). */
export interface CostFeeRates {
  negociacao_pct: number | null
  liquidacao_pct: number | null
  registro_pct: number | null
  source: string | null
  as_of: string | null
}

/** Tabela `config.yaml → costs:` que produziu o custo (procedência declarada). */
export interface CostConfig {
  option: CostFeeRates
  stock: CostFeeRates
  corretagem_brl_por_contrato: number | null
  corretagem_source: string | null
  corretagem_as_of: string | null
  slippage_fit_pct: number | null
  slippage_excess_pct: number | null
  slippage_source: string | null
  slippage_as_of: string | null
}

/** Custo de UMA travessia de uma perna; `null` = componente desconhecido (com flag). */
export interface CostLeg {
  ticker: string
  kind: 'option' | 'stock' | string
  side: string
  quantity: number
  price_brl: number
  quote_factor: number
  notional_brl: number
  volume_brl: number | null
  spread_half_brl: number | null
  emolumentos_negociacao_brl: number | null
  emolumentos_liquidacao_brl: number | null
  registro_brl: number | null
  corretagem_brl: number | null
  slippage_brl: number | null
  crossing_total_brl: number | null
  flags: string[]
}

/** Custo de IDA E VOLTA da estrutura (2 travessias), por componente nomeado. */
export interface CostBreakdown {
  crossings: number
  configured: boolean
  config: CostConfig
  premium_brl: number | null
  one_way_total_brl: number | null
  emolumentos_negociacao_brl: number | null
  emolumentos_liquidacao_brl: number | null
  registro_brl: number | null
  corretagem_brl: number | null
  spread_brl: number | null
  slippage_brl: number | null
  total_brl: number | null
  total_pct_of_premium: number | null
  legs: CostLeg[]
  flags: string[]
}

/** Executabilidade de uma perna (F16, Fase D) — informativo, não impacto. */
export interface LegExecutability {
  ticker: string
  kind: 'option' | 'stock' | string
  is_liquid: boolean
  reason: string | null
  quantity_requested: number
  requested_brl: number
  volume_brl: number | null
  size_fits_volume: boolean | null
  flags: string[]
}

/** Bloco da Fase D: sempre presente no `structure_eval`. */
export interface Executability {
  all_legs_liquid: boolean
  executable: boolean
  n_liquid_series: number
  legs: LegExecutability[]
  flags: string[]
}

export interface Structure {
  underlying: string
  structure_version: number
  spot_brl: number
  forward_brl: number | null
  df: number | null
  t: number | null
  maturity: string | null
  legs: StructureLegResult[]
  net_premium_brl: number
  net_premium_low_brl: number | null
  net_premium_high_brl: number | null
  breakeven_brl: number[]
  /** F18.14 — probabilidade neutra ao risco além de cada breakeven; medida neutra ao risco, não é previsão. */
  p_breakeven_rn?: Array<{
    breakeven_brl: number
    side: 'above' | 'below' | null
    p_rn: number | null
  }> | null
  /** F18.14 — `no_atm_iv`, `no_forward`, `breakeven_side_undefined`. */
  p_breakeven_rn_flags?: string[]
  max_loss_brl: number | null
  max_gain_brl: number | null
  capital_committed_brl: number | null
  capital_input_brl: number | null
  capital_over: boolean
  delta: number
  gamma: number
  theta_brl: number
  vega_brl: number
  payoff: Array<{ spot_brl: number; pnl_brl: number }>
  /** F16, Fase C: custo de ida e volta decomposto (nunca zero silencioso). */
  cost: CostBreakdown
  /** F16, Fase D: liquidez por perna + proxy de volume da sessão. */
  executability: Executability
  /** Bruto ± custo; `null` quando não há `cost.total_brl`. */
  net_premium_with_cost_brl: number | null
  net_max_loss_brl: number | null
  net_max_gain_brl: number | null
  net_payoff: Array<{ spot_brl: number; pnl_brl: number }> | null
  scenarios: Array<{
    spot_brl: number
    iv_shift_pts: number
    days_forward: number
    pnl_brl: number
  }> | null
  flags: string[]
  notes: string[]
}

/** Perna de entrada do builder (o backend resolve ticker → papel e vencimento pelo ISIN). */
export type LegKind = 'option' | 'stock'
export type LegSide = 'long' | 'short'

export interface StructureLegInput {
  kind: LegKind
  ticker: string
  side: LegSide
  /** Número de ações; 1 contrato padrão = 100. Nunca multiplicado por 100 aqui. */
  quantity: number
}

export interface StructureRequest {
  underlying?: string
  date?: string | null
  legs: StructureLegInput[]
  capital?: number
  scenarios?: boolean
  /** F16, Fase D: `true` transforma o marcador de liquidez em gate (409). */
  liquid_only?: boolean
}

// ---------------------------------------------------------------------------
// F6 — posições e carteira (docs/contratos/f6.md)
// ---------------------------------------------------------------------------

export interface PositionSummary {
  id: string
  underlying: string
  kind: string
  status: 'open' | 'closed' | string
  opened_session: string
  closed_session: string | null
  capital_committed_brl: number | null
  capital_limit_brl: number | null
  pnl_brl: number | null
  /** Em % (5,0 = 5%) — ADR-116. A fração está em `pnl_frac`. */
  pnl_pct: number | null
  pnl_frac: number | null
  delta: number | null
  delta_exposure_brl: number | null
  gamma: number | null
  theta_brl: number | null
  vega_brl: number | null
  days_to_expiry: number | null
  maturity: string | null
  breakeven_brl: number[]
  flags: string[]
  notes: string | null
}

export interface PositionTotals {
  open_positions: number
  capital_committed_brl: number | null
  pnl_brl: number | null
  /** Em % (5,0 = 5%) — ADR-116. A fração está em `pnl_frac`. */
  pnl_pct: number | null
  pnl_frac: number | null
  delta: number | null
  delta_exposure_brl: number | null
  gamma: number | null
  theta_brl: number | null
  vega_brl: number | null
  flags: string[]
}

export interface PositionsData {
  session: string
  positions: PositionSummary[]
  totals: PositionTotals
}

/** Lê todas as páginas da Carteira (60 por vez); totais continuam vindo do backend. */
export async function fetchPositionsAll(signal?: AbortSignal): Promise<Envelope<PositionsData>> {
  const limit = 60
  const byId = new Map<string, PositionSummary>()
  let duplicate = false
  let offset = 0
  let first: Envelope<PositionsData> | null = null
  for (let page = 0; page < 1000; page += 1) {
    const current = await apiGet<PositionsData>(
      `/api/positions?max_rows=${limit}&offset=${offset}`,
      signal,
    )
    first ??= current
    for (const position of current.data.positions) {
      if (byId.has(position.id)) duplicate = true
      byId.set(position.id, position)
    }
    const next = current.meta?.next_offset
    if (next == null || next <= offset) break
    offset = next
  }
  if (!first) throw new Error('Carteira vazia sem envelope')
  const positions = [...byId.values()]
  const total = first.meta?.total ?? positions.length
  const inconsistent = duplicate || positions.length !== total
  return {
    ...first,
    data: { ...first.data, positions },
    meta: {
      ...(first.meta ?? { total, returned: positions.length, truncated: false }),
      total,
      returned: positions.length,
      truncated: positions.length < total || inconsistent,
      note: inconsistent
        ? 'A carteira mudou durante a paginação; a lista pode estar incompleta. Recarregue para tentar novamente.'
        : first.meta?.note,
      offset: 0,
      next_offset: null,
    },
  }
}

export interface PositionLeg {
  id: string
  ticker: string
  side: LegSide | string
  /** O journal consolida `stock`, `call` ou `put`; contratos antigos dizem `option`. */
  type: string
  option_side?: 'C' | 'P' | string | null
  maturity: string | null
  qty: number
  entry_price_brl: number
  entry_strike_brl: number | null
  current_strike_brl: number | null
  entry_iv_pct: number | null
  entry_delta: number | null
}

export interface PositionMark {
  leg_id: string
  ticker: string
  mark_brl: number | null
  strike_brl: number | null
  iv_pct: number | null
  delta: number | null
  gamma: number | null
  theta_brl: number | null
  vega_brl: number | null
  spread_brl: number | null
  spread_pct: number | null
  one_sided: boolean
  flags: string[]
}

export interface PositionPrediction {
  id?: string
  metric: string
  operator: '<' | '<=' | '>' | '>=' | string
  value: number
  unit?: string
  horizon_sessions: number
  evaluate_on: string
  status: 'pending' | 'hit' | 'miss' | 'void' | string
  observed: number | null
  evaluated_on?: string | null
  void_reason?: string | null
  source?: string | null
  model_version?: string | null
}

export interface PositionDetail extends PositionSummary {
  legs: PositionLeg[]
  marks: PositionMark[]
  breakeven_brl: number[]
  entry_iv_atm_30d: number | null
  current_iv_atm_30d: number | null
  prediction: PositionPrediction | null
  thesis_line: string | null
  payoff: Array<{ spot_brl: number; pnl_brl: number }>
}

export type PositionLegInput = StructureLegInput

export interface PositionPredictionInput {
  metric: string
  operator: '<' | '<=' | '>' | '>='
  value: number
  horizon_sessions: number
  evaluate_on: string
}

export interface PositionCreateRequest {
  /** UUID4 estável no rascunho: repetir o POST não duplica a posição. */
  client_position_id?: string
  underlying: string
  date?: string | null
  notes?: string | null
  capital_limit_brl?: number | null
  legs: PositionLegInput[]
  prediction?: PositionPredictionInput | null
}

export interface PositionCloseRequest {
  date?: string | null
}

// ---------------------------------------------------------------------------
// F7 — Diário e calibração pessoal (docs/contratos/f7.md)
// ---------------------------------------------------------------------------

export type DecisionType = 'no_entry' | 'entry' | 'exit' | 'hold' | 'watch' | 'other'
export type PredictionMetric = 'iv_atm_30d' | 'vrp' | 'rr25' | 'spot'

export interface JournalPrediction extends PositionPrediction {
  unit: string
  evaluated_on: string | null
  void_reason: string | null
  source: string | null
  model_version: string | null
}

export interface JournalDecision {
  id: string
  underlying: string
  session: string
  decision_type: DecisionType | string
  context: string
  notes: string
  position_id: string | null
  created_at: string
  prediction: JournalPrediction | null
}

export interface JournalData {
  decisions: JournalDecision[]
}

export interface JournalDetailData {
  decision: JournalDecision
}

export interface JournalPredictionInput {
  metric: PredictionMetric
  operator: '<' | '<=' | '>' | '>='
  value: number
  horizon_sessions: number
  evaluate_on: string
}

export interface JournalCreateRequest {
  /** UUID4 estável no rascunho; token nunca entra aqui. */
  client_decision_id?: string
  underlying: string
  date?: string | null
  decision_type: DecisionType
  context?: string
  notes?: string | null
  prediction?: JournalPredictionInput | null
}

export interface CalibrationCounts {
  n: number
  hit: number
  miss: number
  void: number
  hit_rate_pct: number | null
  void_reasons: Array<{ reason: string; count: number }>
}

export interface CalibrationGroup extends CalibrationCounts {
  metric: string
  unit: string
  horizon_sessions: number
}

export interface CalibrationData {
  groups: CalibrationGroup[]
  totals: CalibrationCounts
}

/** Lê todas as páginas do Diário; um GET cacheado nunca vem depois da escrita. */
export async function fetchJournalAll(signal?: AbortSignal): Promise<Envelope<JournalData>> {
  const limit = 60
  const byId = new Map<string, JournalDecision>()
  let duplicate = false
  let offset = 0
  let first: Envelope<JournalData> | null = null
  for (let page = 0; page < 1000; page += 1) {
    const current = await apiGet<JournalData>(
      `/api/journal?max_rows=${limit}&offset=${offset}`,
      signal,
    )
    first ??= current
    for (const decision of current.data.decisions) {
      if (byId.has(decision.id)) duplicate = true
      byId.set(decision.id, decision)
    }
    const next = current.meta?.next_offset
    if (next == null || next <= offset) break
    offset = next
  }
  if (!first) throw new Error('Diário vazio sem envelope')
  const decisions = [...byId.values()]
  const total = first.meta?.total ?? decisions.length
  const inconsistent = duplicate || decisions.length !== total
  return {
    ...first,
    data: { ...first.data, decisions },
    meta: {
      ...(first.meta ?? { total, returned: decisions.length, truncated: false }),
      total,
      returned: decisions.length,
      truncated: decisions.length < total || inconsistent,
      note: inconsistent
        ? 'O diário mudou durante a paginação; a lista pode estar incompleta. Recarregue para tentar novamente.'
        : first.meta?.note,
      offset: 0,
      next_offset: null,
    },
  }
}

export async function fetchJournalDecision(
  decisionId: string,
  signal?: AbortSignal,
): Promise<Envelope<JournalDetailData>> {
  return apiGet<JournalDetailData>(
    `/api/journal/${encodeURIComponent(decisionId)}`,
    signal,
  )
}

export async function fetchJournalCalibrationAll(
  signal?: AbortSignal,
): Promise<Envelope<CalibrationData>> {
  const limit = 60
  const groups: CalibrationGroup[] = []
  const seen = new Set<string>()
  let duplicate = false
  let offset = 0
  let first: Envelope<CalibrationData> | null = null
  for (let page = 0; page < 1000; page += 1) {
    const current = await apiGet<CalibrationData>(
      `/api/journal/calibration?max_rows=${limit}&offset=${offset}`,
      signal,
    )
    first ??= current
    for (const group of current.data.groups) {
      const key = `${group.metric}:${group.horizon_sessions}`
      if (seen.has(key)) duplicate = true
      seen.add(key)
      groups.push(group)
    }
    const next = current.meta?.next_offset
    if (next == null || next <= offset) break
    offset = next
  }
  if (!first) throw new Error('Calibração vazia sem envelope')
  const total = first.meta?.total ?? groups.length
  const inconsistent = duplicate || groups.length !== total
  return {
    ...first,
    data: { ...first.data, groups },
    meta: {
      ...(first.meta ?? { total, returned: groups.length, truncated: false }),
      total,
      returned: groups.length,
      truncated: groups.length < total || inconsistent,
      note: inconsistent
        ? 'A calibração mudou durante a paginação; o relatório pode estar incompleto. Recarregue para tentar novamente.'
        : first.meta?.note,
      offset: 0,
      next_offset: null,
    },
  }
}

export interface TickerRow {
  ticker: string
  corp_name: string
  in_universe: boolean
  has_options: boolean
}
export interface TickerData {
  q: string
  rows: TickerRow[]
}

export interface GlossaryEntry {
  key: string
  title: string
  level: number
}

export interface GlossaryDetail extends GlossaryEntry {
  body_md: string
}

export interface GlossaryData {
  entries: GlossaryEntry[]
}

// ---------------------------------------------------------------------------
// F17 — leitura da decisão (contrato docs/contratos/f17.md; tipos aditivos)
// ---------------------------------------------------------------------------

/** F17.1 — `summary.filter` do screen. */
export interface ScreenFilter {
  has_options: boolean | null
  min_liquid_series: number
  sort: 'ticker' | 'n_liquid_series'
  matched: number
}

/** F17.3 — vencimento real mais próximo de um tipo, lido do mesmo termo do papel. */
export interface FrontMaturity {
  maturity: string
  /** Dias úteis: `round(t × 252)`. */
  du: number
  iv_atm_pct: number
  atm_ticker: string | null
  exp_move_1s: number | null
  n_liquid_strikes: number
  flags: string[]
}

export interface FrontSkipped {
  maturity: string
  kind: 'weekly' | 'monthly'
  /** Primeira flag do termo (ex.: `forward_outlier`), `no_iv` ou `iv_expired`. */
  reason: string
}

export interface Fronts {
  weekly: FrontMaturity | null
  monthly: FrontMaturity | null
  /** Ausente no `brief` (a lista fica no `screen`). */
  skipped?: FrontSkipped[]
}

/** F17.4 — sessão em que o dia de choque deixa de afetar cada janela de rv. */
export interface VolClean {
  vrp_rv20_pts: number | null
  shock_date: string | null
  exits_on: { rv20: string | null; rv30: string | null; rv60: string | null }
  /** `shock_outside_window`, `rv_window_gaps`, `calendar_extended`. */
  flags: string[]
}

/** F17.5 — percentil na janela de 252 sessões, piso de 60 observações. */
export interface SkewPct {
  n_obs_rr25: number
  rr25_pct_252: number | null
  n_obs_bfly25: number
  bfly25_pct_252: number | null
  n_obs_ts_slope: number
  ts_slope_pct_252: number | null
  flags: string[]
}

/** F17.8 — diferença contra a sessão anterior do lake (screen `include=changes`). */
export interface ScreenChanges {
  previous_session: string | null
  iv_atm_30d_pts: number | null
  rr25_pts: number | null
  n_liquid_series_delta: number | null
  /** Em ações, por ISIN; `null` + `oi_unavailable` se faltar um dos dias. */
  oi_total_change_qty: number | null
  flags: string[]
}

/** F17.6 — movimento de 1 desvio atribuído ao evento pela estrutura a termo (não é previsão). */
export interface EventMove {
  date: string
  kind: 'earnings' | 'copom' | 'fomc' | 'ipca' | string
  /** Ausente no resumo do `brief`. */
  status?: string
  effect_session: string
  t1?: number | null
  t2?: number | null
  maturity_1?: string | null
  maturity_2: string | null
  maturity_3: string | null
  iv1_pct?: number | null
  iv2_pct?: number | null
  fwd_vol_pct: number | null
  base_vol_pct: number | null
  implied_move_pct: number | null
  /** Ausente no resumo do `brief`. */
  past?: { date: string; move_pct: number }[]
  past_median_pct: number | null
  n_past: number
  /** Outros eventos cuja sessão de efeito cai no mesmo par `(T1, T2]` (o número é do par inteiro, não repartido); com `shared_bracket`. */
  shared_with?: { date: string; kind: string }[]
  /** `no_event_bracket`, `no_base_interval`, `no_excess_variance`, `few_occurrences`, `timing_assumed`, `shared_bracket`. */
  flags: string[]
}

export interface ContextEventMoves {
  events: EventMove[]
}

export interface ContextChanges {
  previous_session: string | null
  close_pct: number | null
  iv_atm_30d_pts: number | null
  rr25_pts: number | null
  /** F17.8: lê `rv20` (antes lia `rv30`). */
  rv20_pts: number | null
  vol_rel_20_x: number | null
  new_corporate_actions: unknown[]
  new_strike_events: unknown[]
}

export interface ContextEventAhead {
  date: string
  kind: string
  label: string
  status: string
  amount_brl: number | null
  source: string | null
  flags?: string[]
}

export interface ContextData {
  ticker: string
  stock_version: number | null
  in_universe: boolean
  flags: string[]
  notes: string[]
  changes?: ContextChanges
  /** Só com `sections=event_moves` (opt-in). */
  event_moves?: ContextEventMoves
  events_ahead?: ContextEventAhead[]
  events_horizon_days?: number
  [key: string]: unknown
}

/** F17.9 — resumo do dia numa leitura; seções em ordem fixa, sem classificação por mérito. */
export interface BriefHealth {
  /** Última sessão do lake (não a pedida). */
  last_session: string | null
  /** Sessão do brief (`date` pedido, ou a última); `coverage` é desta sessão. */
  as_of_session?: string
  age_sessions: number | { code?: string; message?: string } | null
  model_version: number
  coverage: Coverage | null
  last_error: unknown
  macro_calendar: MacroCalendarHealth | null
  /** OI publicado para a sessão? `null` quando o `health` não traz a lista. */
  oi_available: boolean | null
}

export interface BriefPositionItem {
  underlying: string | null
  kind: string
  pnl_brl: number | null
  /** Em % (ADR-116). */
  pnl_pct: number | null
  pnl_frac: number | null
  days_to_expiry: number | null
  maturity: string | null
  flags: string[]
}

export interface BriefPositions {
  totals: PositionTotals | null
  open: BriefPositionItem[] | null
  total?: number
  /** `journal_unavailable` quando o journal não respondeu. */
  flags: string[]
}

export interface BriefLiquidRow {
  underlying: string
  n_liquid_series: number
  spot_brl: number | null
  iv_atm_30d: number | null
  iv_pct_252: number | null
  rv20: number | null
  vol_clean: VolClean | null
  rr25: number | null
  rr25_pct_252: number | null
  fronts: Fronts | null
  changes: ScreenChanges | null
  next_earnings: { date: string; kind: string | null } | null
  flags: string[]
  event_moves: EventMove[]
}

export interface BriefAgendaItem {
  date: string
  kind: string
  label: string
  /** `null` = todos os papéis (vencimento e macro). */
  tickers: string[] | null
}

/** F19.6 — acerto de filtro gravado na sessão pelo `prepare-watch` (append-only). */
export interface BriefFilterRow {
  filter_id: string
  name: string | null
  version: number
  level: string | null
  /** `false` = versão superada do nome (continua avaliando e pode ter acerto). */
  active: boolean
  matched: number
  subjects: string[]
  new_since_previous: number
  new_subjects: string[]
  truncated: boolean
}

export interface BriefFilters {
  session: string
  previous_session: string | null
  evaluated_session: string | null
  rows: BriefFilterRow[]
  /** `filters_not_evaluated` / `filters_unavailable`. */
  flags: string[]
}

export interface Brief {
  health: BriefHealth
  positions: BriefPositions
  filters?: BriefFilters
  liquid: { order: string; rows: BriefLiquidRow[] }
  agenda: { horizon_sessions: number; until: string; items: BriefAgendaItem[] }
  /** Texto fixo por flag; nunca opinião. */
  notes: string[]
}

/** `GET /api/brief` — `horizon_sessions` de 1 a 30 (default 10). */
export function fetchBrief(
  horizonSessions = 10,
  signal?: AbortSignal,
): Promise<Envelope<Brief>> {
  return apiGet<Brief>(`/api/brief?horizon_sessions=${horizonSessions}`, signal)
}
