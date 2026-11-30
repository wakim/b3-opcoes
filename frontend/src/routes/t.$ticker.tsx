import { useLayoutEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, createFileRoute } from '@tanstack/react-router'
import { apiGet, fetchChainAll, type ChainRow, type Term, type Underlying } from '../lib/api'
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
import { ChevronDown, ChevronLeft, ChevronRight } from 'lucide-react'
import { Button } from '../components/ui/button'
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectSeparator,
  SelectTrigger,
  SelectValue,
} from '../components/ui/select'
import { ToggleGroup, ToggleGroupItem } from '../components/ui/toggle-group'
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

type ChartView = 'price' | 'ivrv' | 'term'

const CHART_TOGGLE_CLASS = 'h-[44px] rounded-[4px] border border-border bg-card px-[12px] py-[8px] font-mono text-[calc(11.5px*var(--font-scale))] font-normal whitespace-normal tabular-nums text-[color:var(--text-2)] lg:text-control data-[state=on]:border-input data-[state=on]:bg-muted data-[state=on]:text-foreground focus-visible:ring-0 focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-[-2px] focus-visible:outline-primary'

function TickerPage() {
  const p = usePresentation()
  const { ticker } = Route.useParams()
  const [pickedMaturity, setPickedMaturity] = useState<string | null>(null)
  const [chartView, setChartView] = useState<ChartView>('price')
  const [nearOnly, setNearOnly] = useState(true)
  const [liquidOnly, setLiquidOnly] = useState(false)
  const [builderOpen, setBuilderOpen] = useState(false)
  const [modal, setModal] = useState<ModalTarget | null>(null)
  const [legs, setLegs] = useState<BuilderLeg[]>([])
  const chainHeadingRef = useRef<HTMLHeadingElement>(null)
  const chainBoxRef = useRef<HTMLDivElement>(null)
  const legId = useRef(0)
  const nextId = () => {
    legId.current += 1
    return legId.current
  }
  const openMetric: OpenMetric = (field, label, value, term, variant, params) =>
    setModal({ field, label, value, term, variant, params })
  const addLeg = (row: ChainRow, side: 'long' | 'short', quantity: number) => {
    setLegs((prev) => prev.length >= 60
      ? prev
      : [...prev, { id: nextId(), kind: 'option', ticker: row.ticker, side, quantity }])
    setBuilderOpen(true)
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
  const withIv = term.filter((point) => point.iv_atm != null)

  const chain = useQuery({
    queryKey: ['chain-all', ticker, activeMaturity],
    queryFn: ({ signal }) => fetchChainAll(ticker, activeMaturity, signal),
    enabled: Boolean(activeMaturity),
    staleTime: 10 * 60 * 1000,
  })

  useLayoutEffect(() => {
    const box = chainBoxRef.current
    if (!box || !chain.data || !activeMaturity) return
    const separator = box.querySelector<HTMLElement>('[data-chain-spot]')
    if (!separator) return
    box.scrollTop = separator.offsetTop + separator.offsetHeight / 2 - box.clientHeight / 2
    box.scrollLeft = separator.offsetLeft + separator.offsetWidth / 2 - box.clientWidth / 2
  }, [activeMaturity, nearOnly, liquidOnly, chain.data])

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
  const selectedChart: ChartView = chartView === 'term' && withIv.length < 2 ? 'price' : chartView

  function openMaturity(maturity: string) {
    setPickedMaturity(maturity)
    chainHeadingRef.current?.focus({ preventScroll: true })
    chainHeadingRef.current?.scrollIntoView({ block: 'start' })
  }

  return (
    <>
      <Link className={`${back} lg:text-label`} to="/">
        <span aria-hidden="true">‹</span> {p.copy('screen', 'hoje').label}
      </Link>
      <div className="mt-[4px] mb-[16px] flex flex-wrap items-baseline gap-x-[14px]">
        <h1 className="m-0 text-[calc(28px*var(--font-scale))] font-medium tracking-[-0.02em] lg:text-screen-title lg:leading-title">{ticker}</h1>
        <span className="font-mono text-[calc(18px*var(--font-scale))] tabular-nums text-foreground lg:text-metric">
          {brl(summary?.spot_brl)}
        </span>
      </div>
      <p className="mb-[16px] font-mono text-[calc(11px*var(--font-scale))] text-muted-foreground lg:text-label">
        {p.copy('screen', 'ticker_meta', {
          session: dateBr(overview.data.as_of_session),
          series: summary?.n_series ?? '—',
          liquid: summary?.n_liquid_series ?? '—',
          expiries: data.counts.term,
        }).label}
      </p>

      <MetricGrid columns={4}>
        <GlossaryMetric
          field="iv_atm_30d"
          term="iv_atm_30d"
          value={fmt(summary?.iv_atm_30d)}
          onOpen={openMetric}
          emphasis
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
          field="vrp"
          term="vrp"
          value={fmt(summary?.vrp)}
          onOpen={openMetric}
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

      <div className="mt-[24px] flex flex-wrap items-center justify-between gap-[8px]">
        <h2 className="m-0 text-[calc(13px*var(--font-scale))] font-medium lg:text-block-title lg:leading-title">
          {p.copy('screen', 'chart_block_title').label}
        </h2>
        <ToggleGroup
          type="multiple"
          value={[selectedChart]}
          onValueChange={(values) => { if (values.length) setChartView(values[values.length - 1] as ChartView) }}
          className="flex flex-wrap gap-[4px]"
          aria-label={p.copy('screen', 'chart_block_title').label}
        >
          <ToggleGroupItem value="price" className={CHART_TOGGLE_CLASS}>
            {p.copy('screen', 'chart_view_price').label}
          </ToggleGroupItem>
          <ToggleGroupItem value="ivrv" className={CHART_TOGGLE_CLASS}>
            {p.copy('screen', 'chart_view_ivrv').label}
          </ToggleGroupItem>
          {withIv.length >= 2 && (
            <ToggleGroupItem value="term" className={CHART_TOGGLE_CLASS}>
              {p.copy('screen', 'chart_view_term').label}
            </ToggleGroupItem>
          )}
        </ToggleGroup>
      </div>
      {selectedChart === 'price' && (
        <PriceChart
          ticker={ticker}
          shockDate={summary?.rv_shock_date}
          shockSharePct={summary?.rv_shock_share_pct}
          fitHeight={220}
        />
      )}
      {selectedChart === 'ivrv' && (
        <LineChart
          fitHeight={220}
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
      )}
      {selectedChart === 'term' && withIv.length >= 2 && (
        <LineChart
          fitHeight={200}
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
      )}

      <h2
        ref={chainHeadingRef}
        id="chain-options"
        tabIndex={-1}
        className="mt-[24px] mb-[8px] scroll-mt-[96px] text-[calc(13px*var(--font-scale))] font-medium focus:outline-none lg:text-block-title lg:leading-title"
      >
        {p.copy('screen', 'options_block_title').label}
      </h2>
      <MaturitySelect term={term} active={activeMaturity} onPick={setPickedMaturity} />
      <div className="my-[10px] flex flex-wrap items-center gap-[16px]">
        <label className="flex min-h-[44px] cursor-pointer items-center gap-[8px] text-[calc(12.5px*var(--font-scale))] text-[color:var(--text-2)] lg:text-label">
          <input
            type="checkbox"
            className="size-[20px] shrink-0 accent-primary focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-[2px] focus-visible:outline-primary"
            checked={nearOnly}
            onChange={(event) => setNearOnly(event.target.checked)}
          />
          <span>{p.copy('screen', 'chain_filter_near').label}</span>
        </label>
        <label className="flex min-h-[44px] cursor-pointer items-center gap-[8px] text-[calc(12.5px*var(--font-scale))] text-[color:var(--text-2)] lg:text-label">
          <input
            type="checkbox"
            className="size-[20px] shrink-0 accent-primary focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-[2px] focus-visible:outline-primary"
            checked={liquidOnly}
            onChange={(event) => setLiquidOnly(event.target.checked)}
          />
          <span>{p.copy('screen', 'chain_filter_liquid').label}</span>
        </label>
      </div>
      {chain.isLoading && <Loading label={p.copy('loading', 'chain').label} />}
      {chain.isError && <ErrorState error={chain.error} />}
      {chain.data?.meta?.truncated && (
        <p className="my-[8px] text-[calc(11px*var(--font-scale))] text-muted-foreground lg:text-label" role="status">
          {p.copy('screen', 'chain_truncated').label}
        </p>
      )}
      {chain.data && (
        <div
          ref={chainBoxRef}
          role="region"
          tabIndex={0}
          aria-label={p.copy('screen', 'options_block_title').label}
          className="relative max-h-[560px] overflow-auto rounded-[6px] border border-border"
        >
          <Chain
            data={chain.data.data}
            maturity={activeMaturity}
            spot={summary?.spot_brl ?? null}
            nearOnly={nearOnly}
            liquidOnly={liquidOnly}
            onMetric={openMetric}
            onAddLeg={addLeg}
          />
        </div>
      )}
      <p className="my-[8px] font-mono text-[calc(10.5px*var(--font-scale))] leading-[1.45] text-muted-foreground lg:text-label">
        {p.copy('screen', 'chain_legend_short').label}
      </p>
      <details className="mt-[6px]">
        <summary className="flex min-h-[44px] cursor-pointer items-center text-[calc(11.5px*var(--font-scale))] text-[color:var(--text-2)] marker:text-muted-foreground lg:text-label">
          {p.copy('screen', 'chain_legend_more').label}
        </summary>
        <div className="pb-[8px]">
          <p className="my-[8px] text-[calc(11px*var(--font-scale))] leading-[1.45] text-muted-foreground lg:text-label lg:leading-body">
            {p.copy('screen', 'chain_legend_terms', {
              put: p.copy('put').label,
              call: p.copy('call').label,
              strike: p.copy('strike').label,
              expanded: p.copy('strike', 'expanded').label,
              iv: p.copy('iv_pct').label,
            }).label}
          </p>
          <p className="my-[8px] text-[calc(11px*var(--font-scale))] leading-[1.45] text-muted-foreground lg:text-label lg:leading-body">
            {p.copy('screen', 'chain_code_hint').label}
          </p>
          <p className="my-[8px] text-[calc(11px*var(--font-scale))] leading-[1.45] text-muted-foreground lg:text-label lg:leading-body">
            {p.copy('screen', 'chain_liquidity_rule').label}
          </p>
        </div>
      </details>

      <details className="mt-[24px] border-t border-border pt-[8px]">
        <summary className="flex min-h-[44px] cursor-pointer items-center text-[calc(11.5px*var(--font-scale))] text-[color:var(--text-2)] marker:text-muted-foreground lg:text-label">
          {p.copy('screen', 'more_metrics').label}
        </summary>
        <MetricGrid>
          <GlossaryMetric
            field="iv_atm_30cd"
            term="iv_atm_30cd"
            value={fmt(data.iv_atm_30cd)}
            onOpen={openMetric}
          />
          <GlossaryMetric
            field="days_to_liquidate"
            term="days_to_liquidate"
            value={fmt(summary?.days_to_liquidate)}
            onOpen={openMetric}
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
          <GlossaryMetric
            field="rr25"
            term="rr25"
            value={fmt(summary?.rr25)}
            onOpen={openMetric}
          />
        </MetricGrid>
        <TermTable rows={term} onSelectMaturity={openMaturity} />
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
      </details>

      <Button
        type="button"
        variant="outline"
        builder="button"
        className="mt-[16px] min-h-[44px]"
        aria-expanded={builderOpen}
        onClick={() => setBuilderOpen((value) => !value)}
      >
        {p.copy('screen', 'builder_toggle', { count: legs.length }).label}
      </Button>
      {builderOpen && (
        <StructureBuilder
          underlying={ticker}
          date={overview.data.as_of_session}
          legs={legs}
          setLegs={setLegs}
          nextId={nextId}
        />
      )}

      <MetricModal target={modal} onClose={() => setModal(null)} />
    </>
  )
}

function MaturitySelect({
  term,
  active,
  onPick,
}: {
  term: Term[]
  active: string | null
  onPick: (maturity: string) => void
}) {
  const p = usePresentation()
  const selectedPoint = term.find((point) => point.maturity === active) ?? term[0]
  if (!selectedPoint) return null

  const selected = selectedPoint.maturity
  const selectedIndex = term.findIndex((point) => point.maturity === selected)
  const withIv = term.filter((point) => point.iv_atm != null)
  const withoutIv = term.filter((point) => point.iv_atm == null)
  const optionLabel = (point: Term) => point.iv_atm != null
    ? p.copy('screen', 'maturity_option_iv', {
        maturity: dateBr(point.maturity),
        iv: fmt(point.iv_atm, 1),
        liquid: point.n_liquid_strikes,
      }).label
    : p.copy('screen', 'maturity_option_no_iv', {
        maturity: dateBr(point.maturity),
        liquid: point.n_liquid_strikes,
      }).label
  const move = (offset: -1 | 1) => {
    const point = term[selectedIndex + offset]
    if (point) onPick(point.maturity)
  }
  const summary = [
    dateBr(selectedPoint.maturity),
    selectedPoint.iv_atm != null
      ? p.copy('screen', 'term_atm_iv', { value: fmt(selectedPoint.iv_atm, 1) }).label
      : p.copy('chart', 'no_iv').label,
    p.copy('screen', 'maturity_liquid_count', { count: selectedPoint.n_liquid_strikes }).label,
    ...(selectedPoint.atm_ticker
      ? [p.copy('screen', 'term_atm_code', { ticker: selectedPoint.atm_ticker }).label]
      : []),
  ].join(' · ')

  return (
    <div className="max-w-[560px]">
      <div className="grid grid-cols-[44px_minmax(0,1fr)_44px] gap-[4px]">
        <Button
          type="button"
          variant="ghost"
          builder="button"
          size="icon"
          className="px-0"
          aria-label={p.copy('maturity', 'previous').label}
          disabled={selectedIndex <= 0}
          onClick={() => move(-1)}
        >
          <ChevronLeft aria-hidden="true" />
        </Button>
        <div className="relative min-w-0">
          <Select value={selected} onValueChange={onPick}>
            <SelectTrigger
              aria-label={p.copy('maturity', 'choose').label}
              className="w-full min-w-0 bg-card px-[12px] pr-[40px] font-mono text-[calc(11.5px*var(--font-scale))] tabular-nums text-foreground shadow-none hover:bg-card focus-visible:ring-0 focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-[-2px] focus-visible:outline-primary dark:bg-card dark:hover:bg-card lg:text-control [&>svg]:hidden"
            >
              <SelectValue />
            </SelectTrigger>
            <ChevronDown
              aria-hidden="true"
              className="pointer-events-none absolute right-[12px] top-1/2 size-[16px] -translate-y-1/2 text-[color:var(--text-2)]"
            />
            <SelectContent
              position="popper"
              align="start"
              className="max-h-[320px] min-w-[var(--radix-select-trigger-width)] rounded-[6px] border-border bg-card p-[4px] shadow-none"
            >
              {withIv.length > 0 && (
                <SelectGroup>
                  <SelectLabel className="px-[8px] py-[6px] text-[calc(10.5px*var(--font-scale))] text-[color:var(--text-2)] lg:text-label">
                    {p.copy('screen', 'maturity_group_iv').label}
                  </SelectLabel>
                  {withIv.map((point) => (
                    <SelectItem
                      key={point.maturity}
                      value={point.maturity}
                      className="min-h-[44px] rounded-[4px] px-[8px] py-[10px] text-[calc(11.5px*var(--font-scale))] focus:bg-muted lg:text-control"
                    >
                      {optionLabel(point)}
                    </SelectItem>
                  ))}
                </SelectGroup>
              )}
              {withoutIv.length > 0 && (
                <>
                  <SelectSeparator />
                  <SelectGroup>
                    <SelectLabel className="px-[8px] py-[6px] text-[calc(10.5px*var(--font-scale))] text-[color:var(--text-2)] lg:text-label">
                      {p.copy('screen', 'maturity_group_no_iv').label}
                    </SelectLabel>
                    {withoutIv.map((point) => (
                      <SelectItem
                        key={point.maturity}
                        value={point.maturity}
                        className="min-h-[44px] rounded-[4px] px-[8px] py-[10px] text-[calc(11.5px*var(--font-scale))] focus:bg-muted lg:text-control"
                      >
                        {optionLabel(point)}
                      </SelectItem>
                    ))}
                  </SelectGroup>
                </>
              )}
            </SelectContent>
          </Select>
        </div>
        <Button
          type="button"
          variant="ghost"
          builder="button"
          size="icon"
          className="px-0"
          aria-label={p.copy('maturity', 'next').label}
          disabled={selectedIndex >= term.length - 1}
          onClick={() => move(1)}
        >
          <ChevronRight aria-hidden="true" />
        </Button>
      </div>
      <p
        className="mt-[8px] min-h-[28px] font-mono text-[calc(11px*var(--font-scale))] tabular-nums text-[color:var(--text-2)] lg:text-label"
        aria-live="polite"
      >
        {summary}
      </p>
      {withIv.length >= 2 && (
        <p className="mt-[8px] text-[calc(10.5px*var(--font-scale))] leading-[1.45] text-muted-foreground lg:text-detail lg:leading-body">
          {p.copy('screen', 'maturity_dropdown_note', { chart: p.copy('screen', 'chart_view_term').label }).label}
        </p>
      )}
    </div>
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
