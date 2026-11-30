import { useMemo, useState, type KeyboardEvent } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { Alert } from './ui/alert'
import { useQuery } from '@tanstack/react-query'
import { apiGet, type LiquidData, type ScreenRow } from '../lib/api'
import { brl, brlCompact, dateBr, fmt, sharePct } from '../lib/format'
import { ErrorState, Loading } from './State'
import { InfoTip } from './InfoTip'
import { ScreenTable } from './ScreenTable'
import { Button } from './ui/button'
import { ToggleGroup, ToggleGroupItem } from './ui/toggle-group'
import { usePresentation } from '../lib/presentation'
import { focusInset } from '../lib/classes'
import {
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from './ui/table'

function spreadLabel(spreadPct: number | null, spreadBrl: number | null): string {
  return spreadPct != null ? `${fmt(spreadPct, 1)}%` : brl(spreadBrl)
}

/** Linha clicável: fundo nas células (a primeira é sticky e opaca) e foco interno. */
const linkRowClass = `cursor-pointer hover:[&>td]:bg-accent ${focusInset}`
const headClass = 'px-[8px] py-[10px] font-normal text-[color:var(--text-2)] lg:text-table-head'
const tabButtonClass =
  'h-[44px] rounded-[4px] border border-border bg-card px-[12px] py-[8px] font-mono text-[calc(11.5px*var(--font-scale))] font-normal tabular-nums whitespace-normal text-[color:var(--text-2)] shadow-none transition-colors dark:border-border dark:bg-card focus-visible:ring-0 focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-[-2px] focus-visible:outline-primary lg:text-control data-[state=on]:border-input data-[state=on]:bg-muted data-[state=on]:text-foreground dark:data-[state=on]:border-input dark:data-[state=on]:bg-muted'

/** Descoberta descritiva: liquidez do papel e séries mais negociadas da sessão. */
export function LiquidityPanel({ rows }: { rows: ScreenRow[] }) {
  const p = usePresentation()
  const [tab, setTab] = useState<'papers' | 'series'>('papers')
  const [showAll, setShowAll] = useState(false)
  const navigate = useNavigate()

  const ranked = useMemo(
    () =>
      rows
        .filter((row) => row.status === 'ok' && row.n_liquid_series > 0)
        .sort(
          (a, b) =>
            b.n_liquid_series - a.n_liquid_series ||
            b.n_expiries - a.n_expiries ||
            b.n_series - a.n_series ||
            a.underlying.localeCompare(b.underlying),
        ),
    [rows],
  )
  const visiblePapers = showAll ? ranked : ranked.slice(0, 10)

  const liquid = useQuery({
    queryKey: ['liquid', 'top-volume'],
    queryFn: ({ signal }) => apiGet<LiquidData>('/api/liquid?limit=20', signal),
    enabled: tab === 'series',
    staleTime: 60_000,
  })

  const openTicker = (ticker: string) => {
    void navigate({ to: '/t/$ticker', params: { ticker } })
  }
  const openSeries = (ticker: string, maturity: string) => {
    void navigate({ to: '/s/$ticker/$maturity', params: { ticker, maturity } })
  }
  const rowKeyDown = (action: () => void) => (event: KeyboardEvent<HTMLTableRowElement>) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      action()
    }
  }

  return (
    <section className="mt-[24px] min-w-0 max-w-full" aria-labelledby="liquidity-title">
      <div className="mt-0 flex min-w-0 max-w-full flex-wrap items-center justify-between gap-[8px]">
        <h2 className="mb-[8px] text-[calc(13px*var(--font-scale))] font-medium lg:text-block-title lg:leading-title" id="liquidity-title">
          {p.copy('liquidity').label} <span className="ml-[8px] font-mono text-[calc(11px*var(--font-scale))] font-normal text-muted-foreground lg:text-label">{p.copy('liquidity', 'papers_count', { count: ranked.length, n: ranked.length, total: ranked.length }).label}</span>
        </h2>
        <ToggleGroup
          type="multiple"
          value={[tab]}
          onValueChange={(values) => { if (values.length) setTab(values[values.length - 1] as 'papers' | 'series') }}
          className="flex max-w-full flex-wrap gap-[4px]"
          aria-label={p.copy('liquidity', 'type_header').label}
        >
          <ToggleGroupItem value="papers" variant="outline" className={tabButtonClass}>
            {p.copy('liquidity', 'papers_title').label}
          </ToggleGroupItem>
          <ToggleGroupItem value="series" variant="outline" className={tabButtonClass}>
            {p.copy('liquidity', 'series_title').label}
          </ToggleGroupItem>
        </ToggleGroup>
      </div>
      <p className="mb-[8px] text-[calc(11px*var(--font-scale))] leading-[1.45] text-muted-foreground lg:text-label lg:leading-body">{p.copy('liquidity', 'order_note').label}</p>

      {tab === 'papers' ? (
        ranked.length === 0 ? (
          <p className="my-[8px] text-[calc(11.5px*var(--font-scale))] text-muted-foreground lg:text-detail">{p.copy('liquidity', 'empty_papers').label}</p>
        ) : (
          <>
            <ScreenTable
              wrapperClassName="table-wrap table-wrap--scroll min-w-0 max-w-full"
              wrapperProps={{
                id: 'liquidity-papers',
                role: 'region',
                'aria-label': p.copy('liquidity', 'region_papers').label,
                tabIndex: 0,
              }}
                          >
              <TableHeader>
                  <TableRow>
                    <TableHead scope="col" className={headClass}>{p.copy('liquidity', 'paper_column').label}</TableHead>
                    <TableHead scope="col" className={`text-right ${headClass}`}>{p.copy('liquidity', 'close_column').label}</TableHead>
                    <TableHead scope="col" className={`text-right ${headClass}`}>{p.copy('liquidity', 'liquid_series_column').label}</TableHead>
                    <TableHead scope="col" className={`text-right ${headClass}`}>{p.copy('liquidity', 'expiries_column').label}</TableHead>
                    <TableHead scope="col" className={`text-right ${headClass}`}>{p.copy('liquidity', 'iv_column').label}</TableHead>
                    <InfoTip term="vrp">
                      <TableHead scope="col" className={`text-right ${headClass}`} aria-label={`${p.copy('vrp').label}. ${p.copy('vrp').help ?? ''}`}>{p.copy('liquidity', 'vrp_column').label}</TableHead>
                    </InfoTip>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {visiblePapers.map((row) => (
                    <TableRow
                      key={row.underlying}
                      className={linkRowClass}
                      role="link"
                      tabIndex={0}
                      aria-label={p.copy('liquidity', 'open_ticker', { ticker: row.underlying }).label}
                      onClick={() => openTicker(row.underlying)}
                      onKeyDown={rowKeyDown(() => openTicker(row.underlying))}
                    >
                      <TableCell className="font-mono tabular-nums px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{row.underlying}</TableCell>
                      <TableCell className="px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{brl(row.spot_brl)}</TableCell>
                      <TableCell className="px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{row.n_liquid_series}</TableCell>
                      <TableCell className="px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{row.n_expiries}</TableCell>
                      <TableCell className="px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{fmt(row.iv_atm_30d)}</TableCell>
                      {row.vrp != null && row.flags.includes('rv_shock_day') ? (
                        <InfoTip
                          term="rv_shock"
                          variant="help"
                          params={{ share: sharePct(row.rv_shock_share_pct), date: dateBr(row.rv_shock_date) }}
                        >
                          <TableCell className="px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">
                            {fmt(row.vrp)}
                            <span
                              className="ml-[3px] cursor-help text-muted-foreground"
                              aria-label={p.copy('rv_shock', 'marker', { date: dateBr(row.rv_shock_date) }).label}
                            >
                              †
                            </span>
                          </TableCell>
                        </InfoTip>
                      ) : (
                        <TableCell className="px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{fmt(row.vrp)}</TableCell>
                      )}
                    </TableRow>
                  ))}
                </TableBody>
            </ScreenTable>
            {ranked.length > 10 && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="mt-[8px] h-[44px] max-sm:w-full rounded-[4px] border-border bg-card px-[12px] py-[8px] font-normal whitespace-normal text-[calc(11.5px*var(--font-scale))] text-[color:var(--text-2)] shadow-none transition-colors hover:bg-muted hover:text-foreground dark:border-border dark:bg-card dark:hover:bg-muted focus-visible:ring-0 focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-[-2px] focus-visible:outline-primary lg:text-control"
                aria-expanded={showAll}
                aria-controls="liquidity-papers"
                onClick={() => setShowAll((value) => !value)}
              >
                {showAll
                  ? p.copy('liquidity', 'show_top').label
                  : p.copy('liquidity', 'show_all', { count: ranked.length, n: ranked.length }).label}
              </Button>
            )}
          </>
        )
      ) : liquid.isLoading ? (
        <Loading label={p.copy('loading', 'series').label} />
      ) : liquid.isError ? (
        <ErrorState error={liquid.error} />
      ) : !liquid.data ? (
        <Loading label={p.copy('loading', 'series').label} />
      ) : liquid.data.data.rows.length === 0 ? (
        <p className="my-[8px] text-[calc(11.5px*var(--font-scale))] text-muted-foreground lg:text-detail">{p.copy('liquidity', 'empty_series').label}</p>
      ) : (
        <>
          {liquid.data.meta?.truncated && (
            <Alert variant="notice" role="status">
              {p.copy('liquidity', 'showing', { returned: liquid.data.meta.returned, total: liquid.data.meta.total }).label}
            </Alert>
          )}
          <ScreenTable
            wrapperClassName="table-wrap table-wrap--scroll min-w-0 max-w-full"
            wrapperProps={{
              role: 'region',
              'aria-label': p.copy('liquidity', 'region_series').label,
              tabIndex: 0,
            }}
                      >
            <TableHeader>
                <TableRow>
                  <TableHead scope="col" className={headClass}>{p.copy('liquidity', 'series_column').label}</TableHead>
                  <TableHead scope="col" className={`text-right ${headClass}`}>{p.copy('liquidity', 'paper_column').label}</TableHead>
                  <TableHead scope="col" className={`text-right ${headClass}`}>{p.copy('liquidity', 'side_style_column').label}</TableHead>
                  <TableHead scope="col" className={`text-right ${headClass}`}>{p.copy('strike').label}</TableHead>
                  <TableHead scope="col" className={`text-right ${headClass}`}>{p.copy('maturity').label}</TableHead>
                  <InfoTip term="volume">
                    <TableHead scope="col" className={`text-right ${headClass}`} aria-label={p.copy('liquidity', 'volume_header', { label: p.copy('volume').label, help: p.copy('volume').help ?? '' }).label}>{p.copy('volume').label}</TableHead>
                  </InfoTip>
                  <TableHead scope="col" className={`text-right ${headClass}`}>{p.copy('trades').label}</TableHead>
                  <InfoTip term="spread">
                    <TableHead scope="col" className={`text-right ${headClass}`} aria-label={p.copy('liquidity', 'spread_header', { label: p.copy('spread').label, help: p.copy('spread').help ?? '' }).label}>{p.copy('spread').label}</TableHead>
                  </InfoTip>
                  <TableHead scope="col" className={`text-right ${headClass}`}>{p.copy('iv_pct').label}</TableHead>
                  <TableHead scope="col" className={`text-right ${headClass}`}>{p.copy('delta').label}</TableHead>
                  <TableHead scope="col" className={`text-right ${headClass}`}>{p.copy('liquidity').label}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {liquid.data.data.rows.map((row) => (
                  <TableRow
                    key={`${row.ticker}:${row.maturity}`}
                    className={linkRowClass}
                    role="link"
                    tabIndex={0}
                    aria-label={p.copy('liquidity', 'open_series', { ticker: row.ticker, maturity: row.maturity }).label}
                    onClick={() => openSeries(row.ticker, row.maturity)}
                    onKeyDown={rowKeyDown(() => openSeries(row.ticker, row.maturity))}
                  >
                    <TableCell className="font-mono tabular-nums px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{row.ticker}</TableCell>
                    <TableCell className="font-mono tabular-nums px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{row.underlying}</TableCell>
                    <TableCell className="px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{p.side(row.side)} / {row.style ? p.style(row.style) : p.copy('option_style', 'unknown').label}</TableCell>
                    <TableCell className="px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{brl(row.strike_brl)}</TableCell>
                    <TableCell className="font-mono tabular-nums px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{dateBr(row.maturity)}</TableCell>
                    <InfoTip text={p.copy('liquidity', 'volume_cell', { value: brl(row.volume_brl) }).label}>
                      <TableCell className="px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table" aria-label={p.copy('liquidity', 'volume_cell', { value: brl(row.volume_brl) }).label}>{brlCompact(row.volume_brl)}</TableCell>
                    </InfoTip>
                    <TableCell className="px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{row.trades}</TableCell>
                    <TableCell className="px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{spreadLabel(row.spread_pct, row.spread_brl)}</TableCell>
                    <TableCell className="px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{fmt(row.iv_pct)}</TableCell>
                    <TableCell className="px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{fmt(row.delta, 3)}</TableCell>
                    <TableCell className="text-[color:var(--text-3)] px-[8px] py-[12px] leading-[calc(20px*var(--font-scale))] lg:leading-table">{row.is_liquid ? p.copy('liquidity', 'liquid').label : '—'}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
          </ScreenTable>
        </>
      )}
    </section>
  )
}
