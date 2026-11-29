import { useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, createFileRoute } from '@tanstack/react-router'
import { apiGet, type ChainData, type ChainRow, type Term, type Underlying } from '../lib/api'
import { brl, dateBr, fmt, sharePct } from '../lib/format'
import { back, tickerLink } from '../lib/classes'
import { ErrorState, Loading } from '../components/State'
import { GlossaryMetric, MetricGrid } from '../components/Metric'
import { Ruler } from '../components/Ruler'
import { LineChart } from '../components/LineChart'
import { PriceChart } from '../components/PriceChart'
import { Chain } from '../components/Chain'
import { MetricModal } from '../components/MetricModal'
import { InfoTip } from '../components/InfoTip'
import { StructureBuilder, type BuilderLeg } from '../components/StructureBuilder'
import { ScreenTable } from '../components/ScreenTable'
import type { ModalTarget, OpenMetric } from '../components/metricKeys'
import { usePresentation } from '../lib/presentation'
import { Button } from '../components/ui/button'
import { ToggleGroup, ToggleGroupItem } from '../components/ui/toggle-group'
import { NativeSelect } from '../components/ui/native-select'
import {
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '../components/ui/table'

export const Route = createFileRoute('/t/$ticker')({
  component: TickerPage,
})

function TickerPage() {
  const p = usePresentation()
  const { ticker } = Route.useParams()
  const [pickedMaturity, setPickedMaturity] = useState<string | null>(null)
  const [filter, setFilter] = useState<'strict' | 'all'>('strict')
  const [modal, setModal] = useState<ModalTarget | null>(null)
  const [legs, setLegs] = useState<BuilderLeg[]>([])
  const chainHeadingRef = useRef<HTMLHeadingElement>(null)
  const legId = useRef(0)
  const nextId = () => {
    legId.current += 1
    return legId.current
  }
  const openMetric: OpenMetric = (field, label, value, term, variant, params) =>
    setModal({ field, label, value, term, variant, params })
  const addLeg = (row: ChainRow, side: 'long' | 'short', quantity: number) => {
    setLegs((prev) =>
      prev.length >= 60
        ? prev
        : [...prev, { id: nextId(), kind: 'option', ticker: row.ticker, side, quantity }],
    )
  }

  const overview = useQuery({
    queryKey: ['underlying', ticker],
    queryFn: ({ signal }) => apiGet<Underlying>(`/api/t/${ticker}`, signal),
  })

  const term = overview.data?.data.term ?? []
  // O primeiro vencimento da curva é o da própria sessão (iv_expired, sem
  // cadeia líquida). O smile_maturity já vem no mesmo payload e é o recorte
  // que o backend considera legível — nenhum endpoint novo.
  const activeMaturity = pickedMaturity
    ?? overview.data?.data.smile_maturity
    ?? term[0]?.maturity
    ?? null
  const maturityIndex = activeMaturity ? term.findIndex((point) => point.maturity === activeMaturity) : -1
  const withIv = term.filter((point) => point.iv_atm != null)
  const withoutIv = term.filter((point) => point.iv_atm == null)

  function stepMaturity(delta: number) {
    const next = term[maturityIndex + delta]
    if (next) setPickedMaturity(next.maturity)
  }

  function openMaturity(maturity: string) {
    setPickedMaturity(maturity)
    chainHeadingRef.current?.focus({ preventScroll: true })
    chainHeadingRef.current?.scrollIntoView({ block: 'start' })
  }

  const chain = useQuery({
    queryKey: ['chain', ticker, activeMaturity, filter],
    queryFn: ({ signal }) => {
      const params = new URLSearchParams({
        liquidity: filter,
        delta_min: filter === 'all' ? '0' : '0.25',
        delta_max: filter === 'all' ? '1' : '0.75',
        max_rows: '60',
      })
      if (activeMaturity) params.set('expiry', activeMaturity)
      return apiGet<ChainData>(`/api/t/${ticker}/chain?${params.toString()}`, signal)
    },
    enabled: Boolean(ticker),
  })

  if (overview.isError) return <ErrorState error={overview.error} />
  if (overview.isLoading || !overview.data) return <Loading />

  const data = overview.data.data
  const summary = data.summary
  const history = data.history
  const firstWithIv = term.findIndex((point) => point.iv_atm != null)
  const lastWithIv = term.reduce((acc, point, index) => (point.iv_atm != null ? index : acc), -1)
  const termWindow = firstWithIv >= 0 ? term.slice(firstWithIv, lastWithIv + 1) : []
  const illiquidAtm = withIv.filter((point) => point.n_liquid_strikes === 0).length
  const termIlliquidNote = illiquidAtm > 0
    ? p.copy('screen', 'term_caption_illiquid', { count: illiquidAtm }).label
    : ''

  return (
    <>
      <Link className={`${back} lg:text-label`} to="/">
        <span aria-hidden="true">‹</span> {p.copy('screen', 'hoje').label}
      </Link>
      <h1 className="mt-[4px] mb-[16px] text-[calc(28px*var(--font-scale))] font-medium tracking-[-0.02em] lg:text-screen-title lg:leading-title">{ticker}</h1>
      <p className="mb-[16px] font-mono text-[calc(11px*var(--font-scale))] text-muted-foreground lg:text-label">
        {data.counts.term} {p.copy('maturity', 'plural').label} · {data.counts.smile}{' '}
        <InfoTip term="strike" variant="expanded"><abbr className="underline decoration-dotted" aria-label={`${p.copy('strike').label}: ${p.copy('strike', 'expanded').label}`}>{p.copy('strike', 'plural').label}</abbr></InfoTip> · {data.counts.history} {p.copy('screen', 'history_days').label}
      </p>

      <MetricGrid>
        <GlossaryMetric
          field="spot_brl"
          term="spot"
          variant="close"
          value={brl(summary?.spot_brl)}
          onOpen={openMetric}
        />
        <GlossaryMetric
          field="iv_atm_30d"
          term="iv_atm_30d"
          value={fmt(summary?.iv_atm_30d)}
          onOpen={openMetric}
          emphasis
        />
        <GlossaryMetric
          field="iv_atm_30cd"
          term="iv_atm_30cd"
          value={fmt(data.iv_atm_30cd)}
          onOpen={openMetric}
        />
        <GlossaryMetric
          field="vrp"
          term="vrp"
          value={fmt(summary?.vrp)}
          onOpen={openMetric}
        />
        <GlossaryMetric
          field="iv_rank_252"
          term="iv_rank"
          variant="ruler"
          value={fmt(summary?.iv_rank_252, 0)}
          onOpen={openMetric}
          note={
            <Ruler
              value={summary?.iv_rank_252 ?? null}
              min={0}
              max={100}
              ticks={[0, 50, 100]}
              format={(v) => fmt(v, 0)}
              describe={p.copy('iv_rank', 'ruler').label}
            />
          }
        />
        <GlossaryMetric
          field="vrp_z_252"
          term="vrp_z"
          variant="ruler"
          value={fmt(summary?.vrp_z_252)}
          onOpen={openMetric}
          note={
            <Ruler
              value={summary?.vrp_z_252 ?? null}
              min={-3}
              max={3}
              ticks={[-3, 0, 3]}
              format={(v) => fmt(v, 1)}
              describe={p.copy('vrp_z', 'ruler').label}
            />
          }
        />
        <GlossaryMetric
          field="days_to_liquidate"
          term="days_to_liquidate"
          value={fmt(summary?.days_to_liquidate)}
          onOpen={openMetric}
          note={
            <Ruler
              value={summary?.days_to_liquidate ?? null}
              min={0}
              max={10}
              ticks={[0, 5, 10]}
              format={(v) => fmt(v, 0)}
              describe={p.copy('days_to_liquidate').label}
            />
          }
        />
        <GlossaryMetric
          field="rv_shock_share_pct"
          term="rv"
          variant="shock"
          value={
            summary?.rv_shock_date
              ? `${dateBr(summary.rv_shock_date)} · ${sharePct(summary.rv_shock_share_pct)}`
              : '—'
          }
          onOpen={openMetric}
        />
      </MetricGrid>

      {summary?.flags.includes('rv_shock_day') && (
        <p className="mb-[16px] border-l-2 border-input pl-[10px] text-[calc(11.5px*var(--font-scale))] text-[color:var(--text-2)] lg:text-label" role="status">
          {p.copy('rv_shock', 'help', {
            share: sharePct(summary.rv_shock_share_pct),
            date: dateBr(summary.rv_shock_date),
          }).label}
        </p>
      )}

      {data.notes.map((note) => (
        <p className="my-[8px] text-[calc(11px*var(--font-scale))] text-muted-foreground lg:text-label" key={note}>{note}</p>
      ))}

      <h2 className="mt-[24px] mb-[8px] text-[calc(13px*var(--font-scale))] font-medium lg:text-block-title lg:leading-title">{p.copy('chart', 'price_title').label}</h2>
      <PriceChart
        ticker={ticker}
        shockDate={summary?.rv_shock_date}
        shockSharePct={summary?.rv_shock_share_pct}
      />

      <h2 className="mt-[24px] mb-[8px] text-[calc(13px*var(--font-scale))] font-medium lg:text-block-title lg:leading-title">{p.copy('screen', 'iv_term_title').label}</h2>
      {withIv.length >= 2 ? (
        <LineChart
          labels={termWindow.map((point) => point.maturity.slice(5))}
          xValues={termWindow.map((point) => point.t)}
          xTickValues={term.map((point) => point.t)}
          dashedGap={0.12}
          gapStyle="band"
          tipLabels={termWindow.map((point) => dateBr(point.maturity))}
          details={termWindow.map((point) =>
            p.copy('screen', 'term_detail', {
              count: point.n_liquid_strikes,
              forward: point.forward_brl != null
                ? p.copy('screen', 'term_detail_forward', {
                    forward: p.copy('forward').label,
                    value: brl(point.forward_brl),
                  }).label
                : '',
            }).label,
          )}
          series={[{
            label: p.copy('iv_pct').label,
            values: termWindow.map((point) => point.iv_atm),
            hollow: termWindow.map((point) => point.n_liquid_strikes === 0),
          }]}
          formatValue={(v) => fmt(v, 1)}
          ariaLabel={p.copy('screen', 'iv_term_aria', { iv: p.copy('iv_pct').label, ticker }).label}
          caption={p.copy('screen', 'term_caption', {
            iv: p.copy('iv_pct').label,
            with_iv: withIv.length,
            total: term.length,
            illiquid: termIlliquidNote,
            axis: p.copy('chart', 'axis_hint').label,
          }).label}
        />
      ) : (
        <p className="my-[8px] text-[calc(11.5px*var(--font-scale))] text-muted-foreground lg:text-detail">{p.copy('chart', 'no_iv').label}</p>
      )}
      {withIv.length > 0 && (
        <div className="mt-[8px]">
          <p className="mt-[12px] mb-[4px] text-[calc(11px*var(--font-scale))] text-[color:var(--text-2)] lg:text-label">
            {p.copy('screen', 'term_with_iv', { iv: p.copy('iv_pct', 'column').label }).label} <span className="ml-[8px] font-mono text-[calc(11px*var(--font-scale))] font-normal text-muted-foreground lg:text-label">{withIv.length}</span>
          </p>
          <TermTable rows={withIv} onSelectMaturity={openMaturity} />
          <p className="my-[8px] text-[calc(11px*var(--font-scale))] text-muted-foreground lg:text-label">
            {p.copy('screen', 'term_note', {
              iv: p.copy('iv_pct', 'column').label,
              strike: p.copy('strike').label,
              delta: p.copy('delta').label,
              liquid: p.copy('liquid_series').label,
            }).label}
          </p>
          <p className="my-[8px] text-[calc(11px*var(--font-scale))] text-muted-foreground lg:text-label">
            {p.copy('implied_div', 'note', {
              brl: p.copy('implied_div', 'brl_column').label,
              pct: p.copy('implied_div', 'pct_column').label,
            }).label}
          </p>
        </div>
      )}
      {withoutIv.length > 0 && (
        <details className="mt-[6px]">
          <summary className="flex min-h-[44px] cursor-pointer items-center text-[calc(11.5px*var(--font-scale))] text-[color:var(--text-2)] marker:text-muted-foreground lg:text-label">{p.copy('screen', 'term_without_iv', { count: withoutIv.length, iv: p.copy('iv_pct', 'column').label }).label}</summary>
          <TermTable rows={withoutIv} onSelectMaturity={openMaturity} className="mt-[4px] mb-[8px]" />
        </details>
      )}

      <h2 className="mt-[24px] mb-[8px] text-[calc(13px*var(--font-scale))] font-medium lg:text-block-title lg:leading-title">{p.copy('screen', 'iv_rv_title', { iv: p.copy('iv_pct').label, rv: p.copy('rv', 'd30').label }).label}</h2>
      <LineChart
        compact
        labels={history.map((point) => point.date.slice(5))}
        tipLabels={history.map((point) => dateBr(point.date))}
        details={history.map((point) => (point.vrp != null ? `${p.copy('vrp').label} ${fmt(point.vrp)}` : null))}
        series={[
          { label: p.copy('iv_pct').label, values: history.map((point) => point.iv_atm_30d) },
          { label: p.copy('rv', 'd30').label, values: history.map((point) => point.rv30), dashed: true },
        ]}
        formatValue={(v) => fmt(v, 1)}
        ariaLabel={p.copy('screen', 'iv_rv_aria', { iv: p.copy('iv_pct').label, rv: p.copy('rv', 'd30').label, ticker }).label}
        showPoints={false}
      />

      <h2 className="mt-[24px] mb-[8px] text-[calc(13px*var(--font-scale))] font-medium lg:text-block-title lg:leading-title">{p.copy('maturity').label}</h2>
      {term.length > 0 && (
        <div className="mb-[8px] flex items-stretch gap-[6px]" role="group" aria-label={p.copy('maturity').label}>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="h-[44px] w-[44px] flex-none cursor-pointer rounded-[4px] border border-border bg-card font-mono text-[calc(18px*var(--font-scale))] font-normal leading-none text-[color:var(--text-2)] focus-visible:ring-0 focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-[-2px] focus-visible:outline-primary lg:text-metric"
            aria-label={p.copy('maturity', 'previous').label}
            disabled={maturityIndex <= 0}
            onClick={() => stepMaturity(-1)}
          >
            ‹
          </Button>
          <NativeSelect
            className="min-w-0 flex-1 border-border bg-card px-[10px] py-[8px] font-mono text-[calc(12px*var(--font-scale))] tabular-nums text-foreground dark:bg-card focus-visible:ring-0 focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-[-2px] focus-visible:outline-primary lg:text-control"
            aria-label={p.copy('maturity', 'choose').label}
            value={activeMaturity ?? ''}
            onChange={(event) => setPickedMaturity(event.target.value)}
          >
            {term.map((point) => (
              <option key={point.maturity} value={point.maturity}>
                {dateBr(point.maturity)}
                {point.atm_ticker ? ` · ${p.copy('screen', 'term_atm_code', { ticker: point.atm_ticker }).label}` : ''}
                {point.iv_atm == null ? ` · ${p.copy('chart', 'no_iv').label}` : ` · ${p.copy('iv_pct', 'column').label} ${fmt(point.iv_atm, 1)}`}
              </option>
            ))}
          </NativeSelect>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="h-[44px] w-[44px] flex-none cursor-pointer rounded-[4px] border border-border bg-card font-mono text-[calc(18px*var(--font-scale))] font-normal leading-none text-[color:var(--text-2)] focus-visible:ring-0 focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-[-2px] focus-visible:outline-primary lg:text-metric"
            aria-label={p.copy('maturity', 'next').label}
            disabled={maturityIndex >= term.length - 1}
            onClick={() => stepMaturity(1)}
          >
            ›
          </Button>
        </div>
      )}

      <div className="mt-[24px] flex flex-wrap items-center justify-between gap-[8px]">
        <h2
          ref={chainHeadingRef}
          id="chain-options"
          tabIndex={-1}
          className="mt-0 mb-[8px] scroll-mt-[96px] text-[calc(13px*var(--font-scale))] font-medium focus:outline-none lg:text-block-title lg:leading-title"
        >
          {p.copy('screen', 'chain_title').label}
        </h2>
        <ToggleGroup
          type="multiple"
          value={[filter]}
          onValueChange={(values) => { if (values.length) setFilter(values[values.length - 1] as 'strict' | 'all') }}
          className="flex flex-wrap gap-[4px]"
          aria-label={p.copy('screen', 'chain_filter').label}
        >
          <ToggleGroupItem
            value="strict"
            className="h-[44px] rounded-[4px] border border-border bg-card px-[12px] py-[8px] font-mono text-[calc(11.5px*var(--font-scale))] font-normal whitespace-normal tabular-nums text-[color:var(--text-2)] lg:text-control data-[state=on]:border-input data-[state=on]:bg-muted data-[state=on]:text-foreground focus-visible:ring-0 focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-[-2px] focus-visible:outline-primary"
          >
            {p.copy('action', 'liquid').label}
          </ToggleGroupItem>
          <ToggleGroupItem
            value="all"
            className="h-[44px] rounded-[4px] border border-border bg-card px-[12px] py-[8px] font-mono text-[calc(11.5px*var(--font-scale))] font-normal whitespace-normal tabular-nums text-[color:var(--text-2)] lg:text-control data-[state=on]:border-input data-[state=on]:bg-muted data-[state=on]:text-foreground focus-visible:ring-0 focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-[-2px] focus-visible:outline-primary"
          >
            {p.copy('action', 'all').label}
          </ToggleGroupItem>
        </ToggleGroup>
      </div>
      <p className="mb-[8px] text-[calc(11px*var(--font-scale))] leading-[1.45] text-muted-foreground lg:text-label lg:leading-body">
        {p.copy('put').label} = opção de venda · {p.copy('call').label} = opção de compra ·{' '}
        {p.copy('strike').label} = {p.copy('strike', 'expanded').label} · números em{' '}
        {p.copy('iv_pct').label} ao ano.
      </p>
      <p className="mb-[8px] text-[calc(11px*var(--font-scale))] leading-[1.45] text-muted-foreground lg:text-label lg:leading-body">
        {p.copy('screen', 'chain_code_hint').label}
      </p>
      {chain.isLoading && <Loading label={p.copy('loading', 'chain').label} />}
      {chain.isError && <ErrorState error={chain.error} />}
      {chain.data && (
        <>
          {chain.data.meta?.truncated && (
            <p className="mb-[16px] border-l-2 border-input pl-[10px] text-[calc(11.5px*var(--font-scale))] text-[color:var(--text-2)] lg:text-label" role="status">
              {p.copy('notice', 'truncated_chain', { returned: chain.data.meta.returned, total: chain.data.meta.total }).label}
            </p>
          )}
          <Chain data={chain.data.data} maturity={activeMaturity} onMetric={openMetric} onAddLeg={addLeg} />
        </>
      )}

      <StructureBuilder
        underlying={ticker}
        date={overview.data.as_of_session}
        legs={legs}
        setLegs={setLegs}
        nextId={nextId}
      />

      <MetricModal target={modal} onClose={() => setModal(null)} />
    </>
  )
}

/** Tabela dos vencimentos: IV do ATM, séries líquidas e dividendo implícito (F11.2). */
function TermTable({
  rows,
  className,
  onSelectMaturity,
}: {
  rows: Term[]
  className?: string
  onSelectMaturity: (maturity: string) => void
}) {
  const p = usePresentation()
  // `null` mostra o porquê (flag herdada de `metrics_term` + as do cálculo), nunca zero.
  const divCell = (value: number | null, flags: string[]) =>
    value != null
      ? fmt(value)
      : (
          <span title={flags.map((code) => p.flag(code).label).join(' · ')}>
            —
            <span className="sr-only">{flags.map((code) => p.flag(code).label).join(' · ')}</span>
          </span>
        )
  return (
    <ScreenTable
      wrapperClassName={`overflow-x-auto rounded-[6px] border border-border${className ? ` ${className}` : ''}`}
      stickyFirst={false}
      className="max-w-[720px]"
    >
      <TableHeader>
          <TableRow>
            <TableHead className="px-[8px] py-[10px] font-normal text-[color:var(--text-2)] lg:text-table-head">{p.copy('maturity').label}</TableHead>
            <InfoTip term="iv_pct" variant="column">
              <TableHead className="px-[8px] py-[10px] text-right font-normal text-[color:var(--text-2)] lg:text-table-head" aria-label={`${p.copy('iv_pct', 'column').label}. ${p.copy('iv_pct', 'column').help ?? ''}`}>{p.copy('iv_pct', 'column').label}</TableHead>
            </InfoTip>
            <InfoTip term="liquid_series">
              <TableHead className="px-[8px] py-[10px] text-right font-normal text-[color:var(--text-2)] lg:text-table-head" aria-label={`${p.copy('liquid_series').label}. ${p.copy('liquid_series').help ?? ''}`}>{p.copy('liquid_series').label}</TableHead>
            </InfoTip>
            <InfoTip term="implied_div" variant="brl_column">
              <TableHead className="px-[8px] py-[10px] text-right font-normal text-[color:var(--text-2)] lg:text-table-head" aria-label={`${p.copy('implied_div', 'brl_column').label}. ${p.copy('implied_div', 'brl_column').help ?? ''}`}>{p.copy('implied_div', 'brl_column').label}</TableHead>
            </InfoTip>
            <InfoTip term="implied_div" variant="pct_column">
              <TableHead className="px-[8px] py-[10px] text-right font-normal text-[color:var(--text-2)] lg:text-table-head" aria-label={`${p.copy('implied_div', 'pct_column').label}. ${p.copy('implied_div', 'pct_column').help ?? ''}`}>{p.copy('implied_div', 'pct_column').label}</TableHead>
            </InfoTip>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((point) => (
            <TableRow key={point.maturity}>
              <TableCell className="px-[8px] py-[10px] font-mono tabular-nums">
                <button
                  type="button"
                  className={`${tickerLink} underline-offset-[4px] hover:underline`}
                  onClick={() => onSelectMaturity(point.maturity)}
                  aria-label={p.copy('screen', 'term_open_chain', { maturity: dateBr(point.maturity) }).label}
                >
                  {dateBr(point.maturity)}
                </button>
              </TableCell>
              <TableCell className="px-[8px] py-[10px]">{fmt(point.iv_atm)}</TableCell>
              <TableCell className="px-[8px] py-[10px]">{point.n_liquid_strikes}</TableCell>
              <TableCell className="px-[8px] py-[10px]">{divCell(point.implied_div_pv_brl, point.flags)}</TableCell>
              <TableCell className="px-[8px] py-[10px]">{divCell(point.implied_div_yield_pct, point.flags)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
    </ScreenTable>
  )
}
