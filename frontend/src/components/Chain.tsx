/** Cadeia `put · strike · call`, agrupada por vencimento.
 *
 * O toque numa linha abre IV, spread (R$ e %), delta, preço e flags dos dois
 * lados. `bid_brl`/`ask_brl` nulos significam "sem oferta" — nunca `0,00`.
 * Open interest não está no payload da chain: não é exibido.
 */
import { Fragment, useMemo, useState, type ReactNode } from 'react'
import { Link } from '@tanstack/react-router'
import { brl, dateBr, fmt } from '../lib/format'
import { focusInset, tickerLink, visuallyHidden } from '../lib/classes'
import type { ChainData, ChainRow } from '../lib/api'
import type { OpenMetric } from './metricKeys'
import { usePresentation, type CopyParams, type PresentationKey } from '../lib/presentation'
import { Button } from './ui/button'
import { Input } from './ui/input'
import { InfoTip } from './InfoTip'
import { IvForwardMark } from './IvForwardMark'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui/table'

type Side = { put?: ChainRow; call?: ChainRow }
type StrikePair = Side & { strike: number; liquidSides: number }
type MaturityGroup = { maturity: string; strikes: StrikePair[]; totalStrikes: number }

const LIQUIDITY_FLAGS = ['no_trade_5d', 'one_sided', 'wide_spread'] as const
const CHAIN_HEAD_CLASS = 'h-auto py-[10px] text-[calc(11px*var(--font-scale))] font-normal leading-[1.2] whitespace-normal text-[color:var(--text-2)] lg:text-label lg:leading-[1.2]'

function liquidityReasonCodes(row: ChainRow): string[] {
  return LIQUIDITY_FLAGS.filter((code) => row.flags.includes(code))
}

function LiquidityMarker({ row, align }: { row: ChainRow; align: 'start' | 'end' }) {
  const p = usePresentation()
  const reasons = liquidityReasonCodes(row)
  const variant = row.is_liquid
    ? 'marker_liquid'
    : reasons.length > 0
      ? `marker_${reasons[0]}`
      : 'marker_fallback'
  const label = p.copy('liquidity', variant).label
  return (
    <span
      className={`inline-flex min-w-[12px] items-center text-[calc(10px*var(--font-scale))] leading-[1.25] text-[color:var(--text-2)] lg:text-label ${align === 'end' ? 'justify-end text-right' : 'justify-start text-left'}`}
      title={label}
    >
      <span aria-hidden="true">{row.is_liquid ? '●' : '○'}</span>
      <span className={visuallyHidden}>{label}</span>
    </span>
  )
}

function group(
  rows: ChainRow[],
  spot: number | null | undefined,
  nearOnly: boolean,
  liquidOnly: boolean,
): MaturityGroup[] {
  const byMaturity = new Map<string, Map<string, Side>>()
  for (const row of rows) {
    let byStrike = byMaturity.get(row.maturity)
    if (!byStrike) {
      byStrike = new Map()
      byMaturity.set(row.maturity, byStrike)
    }
    const key = row.strike_brl.toFixed(2)
    let pair = byStrike.get(key)
    if (!pair) {
      pair = {}
      byStrike.set(key, pair)
    }
    if (row.side.toUpperCase().startsWith('P')) pair.put = row
    else pair.call = row
  }
  return [...byMaturity].map(([maturity, byStrike]) => {
    const all = [...byStrike]
      .map(([key, pair]) => ({
        strike: Number(key),
        liquidSides: Number(pair.put?.is_liquid ?? false) + Number(pair.call?.is_liquid ?? false),
        ...pair,
      }))
      .sort((a, b) => a.strike - b.strike)
    const nearMin = spot != null ? spot * 0.9 : null
    const nearMax = spot != null ? spot * 1.1 : null
    const strikes = all.filter((pair) => {
      if (nearOnly && nearMin != null && nearMax != null && (pair.strike < nearMin || pair.strike > nearMax)) return false
      if (liquidOnly && !pair.put?.is_liquid && !pair.call?.is_liquid) return false
      return true
    })
    return { maturity, strikes, totalStrikes: all.length }
  })
}

function DetailRow({
  label,
  value,
  field,
  onMetric,
  term,
  variant,
  params,
  tip,
  valueText,
}: {
  label: string
  value: ReactNode
  /** Texto puro do valor para a ficha quando `value` traz marcador. */
  valueText?: string
  tip?: boolean
  field?: string
  onMetric?: OpenMetric
  term?: PresentationKey
  variant?: string
  params?: CopyParams
}) {
  const content = (
    <>
      <span className={field && onMetric ? 'border-b border-dotted border-input text-[color:var(--text-2)]' : 'text-[color:var(--text-2)]'}>{label}</span>
      <span className="font-mono tabular-nums">{value}</span>
    </>
  )
  if (field && onMetric) {
    const button = (
      <button
        type="button"
        className={`flex min-h-[44px] w-full cursor-pointer items-center justify-between gap-[8px] border-b border-border bg-transparent py-[3px] text-left text-[calc(11px*var(--font-scale))] text-foreground ${focusInset} lg:text-detail`}
        onClick={() => onMetric(field, label, valueText ?? (typeof value === 'string' ? value : ''), term, variant, params)}
      >
        {content}
      </button>
    )
    return tip && term ? <InfoTip term={term} variant={variant} side="top">{button}</InfoTip> : button
  }
  return <div className="flex min-h-[28px] w-full items-center justify-between gap-[8px] border-b border-border py-[3px] text-left text-[calc(11px*var(--font-scale))] text-foreground lg:text-detail">{content}</div>
}

function SeriesCodeLink({ row, side }: { row: ChainRow; side: 'put' | 'call' }) {
  const p = usePresentation()
  return (
    <Link
      to="/s/$ticker/$maturity"
      params={{ ticker: row.ticker, maturity: row.maturity }}
      className={`inline-flex min-h-[44px] min-w-[44px] items-center whitespace-nowrap font-mono text-[calc(11.5px*var(--font-scale))] leading-[1.2] text-foreground no-underline hover:underline hover:underline-offset-[3px] lg:text-detail lg:leading-table ${side === 'call' ? 'ml-auto justify-end text-right' : ''} ${focusInset}`}
      aria-label={p.copy('liquidity', 'open_series', { ticker: row.ticker, maturity: row.maturity }).label}
    >
      {row.ticker}
    </Link>
  )
}

function SpotLine({ spot }: { spot: number }) {
  const p = usePresentation()
  return (
    <div
      data-chain-spot
      role="separator"
      aria-label={p.copy('screen', 'chain_spot_line', { value: brl(spot) }).label}
      className="relative flex h-[32px] items-center justify-center bg-card"
    >
      <span
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 top-1/2 border-t border-dashed border-primary"
      />
      <span className="relative z-[1] whitespace-nowrap rounded-[3px] bg-primary px-[6px] font-mono text-[calc(10px*var(--font-scale))] tabular-nums text-primary-foreground lg:text-label">
        {p.copy('screen', 'chain_spot_line', { value: brl(spot) }).label}
      </span>
    </div>
  )
}

function SideDetail({
  title,
  row,
  onMetric,
  onAddLeg,
}: {
  title: string
  row: ChainRow | undefined
  onMetric: OpenMetric
  onAddLeg?: (row: ChainRow, side: 'long' | 'short', quantity: number) => void
}) {
  const p = usePresentation()
  const [quantity, setQuantity] = useState('100')
  if (!row) {
    return (
      <div>
        <div className="mb-[4px] text-[calc(11px*var(--font-scale))] text-[color:var(--text-2)] lg:text-label">{title}</div>
        <div className="mt-[8px] text-[calc(10.5px*var(--font-scale))] text-muted-foreground [overflow-wrap:anywhere] lg:text-detail">{p.copy('empty', 'series').label}</div>
      </div>
    )
  }
  const book = row.bid_brl != null && row.ask_brl != null
    ? `${brl(row.bid_brl)} / ${brl(row.ask_brl)}`
    : p.copy('bid_ask', 'none').label
  const liquidityReasons = liquidityReasonCodes(row).map((code) =>
    code === 'no_trade_5d'
      ? p.copy('liquidity', 'reason_no_trade_5d').label
      : p.flag(code).label,
  )
  const liquidityDetail = row.is_liquid
    ? p.copy('liquidity', 'sufficient_yes').label
    : [
        p.copy('liquidity', 'sufficient_no').label,
        ...(liquidityReasons.length > 0
          ? liquidityReasons
          : [p.copy('liquidity', 'marker_fallback').label]),
      ].join(' · ')
  const parsed = Number.parseInt(quantity, 10)
  const canAdd = Number.isInteger(parsed) && parsed > 0
  return (
    <div>
      <div className="mb-[4px] flex flex-wrap items-baseline gap-x-[8px] text-[calc(11px*var(--font-scale))] text-[color:var(--text-2)] lg:text-label">
        <span>{title}</span>
        <Link
          className={`${tickerLink} font-mono text-[calc(11.5px*var(--font-scale))] lg:text-detail`}
          to="/s/$ticker/$maturity"
          params={{ ticker: row.ticker, maturity: row.maturity }}
          aria-label={p.copy('liquidity', 'open_series', { ticker: row.ticker, maturity: row.maturity }).label}
        >
          {row.ticker}
        </Link>
      </div>
      <DetailRow
        label={p.copy('liquidity', 'sufficient_detail').label}
        value={<span className="text-right font-sans text-[color:var(--text-2)]">{liquidityDetail}</span>}
      />
      <DetailRow
        label={p.copy('iv_pct').label}
        value={<>{fmt(row.iv_pct)}<IvForwardMark flags={row.flags} /></>}
        valueText={fmt(row.iv_pct)}
        field="iv_pct"
        onMetric={onMetric}
        term="iv_pct"
      />
      <DetailRow
        label={p.copy('iv_forward_sens').label}
        value={fmt(row.iv_fwd_sensitivity_pts, 1)}
        field="iv_fwd_sensitivity_pts"
        onMetric={onMetric}
        term="iv_forward_sens"
        tip
      />
      <DetailRow
        label={p.copy('iv_site').label}
        value={fmt(row.iv_site_pct)}
        field="iv_site_pct"
        onMetric={onMetric}
        term="iv_site"
        tip
      />
      <DetailRow
        label={p.copy('spread', 'bid_ask').label}
        value={`${brl(row.spread_brl)} · ${fmt(row.spread_pct, 1)}%`}
        field="spread_brl"
        onMetric={onMetric}
        term="spread"
        variant="bid_ask"
      />
      <DetailRow label={p.copy('delta', 'per_real').label} value={fmt(row.delta, 3)} field="delta" onMetric={onMetric} term="delta" variant="per_real" />
      <DetailRow
        label={p.copy('spot', 'form').label}
        value={brl(row.mid_brl ?? row.close_brl)}
        field="mid_brl"
        onMetric={onMetric}
        term="spot"
        variant="form"
      />
      <DetailRow label={p.copy('bid_ask').label} value={book} field="bid_brl" onMetric={onMetric} term="bid_ask" />
      <div className="mt-[8px] text-[calc(10.5px*var(--font-scale))] text-muted-foreground [overflow-wrap:anywhere] lg:text-detail">
        {row.flags.length > 0
          ? p.copy('flag', 'list', { items: row.flags.map((code) => p.flag(code).label).join(' · ') }).label
          : p.copy('flag', 'none').label}
      </div>
      {onAddLeg && (
        <div className="mt-[10px] flex flex-wrap items-center gap-[8px] border-t border-border pt-[10px]">
          <label className="inline-flex items-center gap-[6px] text-[calc(11px*var(--font-scale))] text-muted-foreground lg:text-label">
            <span className="text-muted-foreground">{p.copy('form', 'actions').label}</span>
            <Input
              type="number"
              inputMode="numeric"
              min={1}
              step={1}
              variant="builder"
              className="w-[96px] min-w-[96px] max-w-[96px]"
              value={quantity}
              aria-label={p.copy('structure', 'quantity_aria', { ticker: row.ticker }).label}
              onChange={(event) => setQuantity(event.target.value)}
            />
          </label>
          <Button
            type="button"
            variant="outline"
            size="sm"
            builder="button"
            disabled={!canAdd}
            onClick={() => onAddLeg(row, 'long', parsed)}
          >
            {p.copy('action', 'buy').label}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            builder="button"
            disabled={!canAdd}
            onClick={() => onAddLeg(row, 'short', parsed)}
          >
            {p.copy('action', 'sell').label}
          </Button>
        </div>
      )}
    </div>
  )
}

export function Chain({
  data,
  maturity,
  spot,
  nearOnly = false,
  liquidOnly = false,
  onMetric,
  onAddLeg,
}: {
  data: ChainData
  maturity?: string | null
  spot?: number | null
  nearOnly?: boolean
  liquidOnly?: boolean
  onMetric: OpenMetric
  onAddLeg?: (row: ChainRow, side: 'long' | 'short', quantity: number) => void
}) {
  const p = usePresentation()
  const [open, setOpen] = useState<string | null>(null)
  const rows = useMemo(
    () => maturity ? data.rows.filter((row) => row.maturity === maturity) : data.rows,
    [data.rows, maturity],
  )
  const groups = useMemo(
    () => group(rows, spot, nearOnly, liquidOnly),
    [rows, spot, nearOnly, liquidOnly],
  )

  if (groups.length === 0) {
    return <p className="my-[8px] text-[calc(11.5px*var(--font-scale))] text-muted-foreground lg:text-detail">{p.copy('empty', 'chain').label}</p>
  }

  return (
    <div className="min-w-0">
      {groups.map((groupRow) => {
        const spotIndex = spot != null ? groupRow.strikes.findIndex((pair) => pair.strike > spot) : -1
        return (
          <Table
            key={groupRow.maturity}
            contained={false}
            className="border-separate border-spacing-0 font-mono tabular-nums text-[calc(12px*var(--font-scale))] lg:text-chain lg:leading-table"
          >
            <TableHeader className="sticky top-0 z-[2] bg-muted">
              <TableRow className="border-none">
                <TableHead
                  colSpan={11}
                  scope="colgroup"
                  className="h-auto px-[12px] py-[8px] text-left font-mono text-[calc(11px*var(--font-scale))] font-normal leading-[1.2] whitespace-normal text-[color:var(--text-2)] lg:text-label"
                >
                  <span className="flex justify-between gap-[8px]">
                    <span>{dateBr(groupRow.maturity)}</span>
                    <span className="tabular-nums">
                      {p.copy('screen', 'chain_strikes_shown', { shown: groupRow.strikes.length, total: groupRow.totalStrikes }).label}
                    </span>
                  </span>
                </TableHead>
              </TableRow>
              <TableRow className="border-none">
                <TableHead scope="col" className={`${CHAIN_HEAD_CLASS} px-[8px] text-left`}>
                  {p.copy('put').label}
                </TableHead>
                <TableHead scope="col" className={`${CHAIN_HEAD_CLASS} px-[8px] text-right`}>
                  {p.copy('table', 'price').label}
                </TableHead>
                <TableHead scope="col" className={`${CHAIN_HEAD_CLASS} px-[8px] text-right`}>
                  {p.copy('iv_pct', 'column').label}
                </TableHead>
                <TableHead scope="col" aria-label={p.copy('liquidity').label} className={`${CHAIN_HEAD_CLASS} px-0`} />
                <TableHead scope="col" className={`${CHAIN_HEAD_CLASS} px-[8px] text-right`}>
                  {p.copy('delta', 'column').label}
                </TableHead>
                <TableHead scope="col" className={`${CHAIN_HEAD_CLASS} px-[8px] text-center`}>
                  {p.copy('strike', 'expanded').label}
                </TableHead>
                <TableHead scope="col" className={`${CHAIN_HEAD_CLASS} px-[8px] text-right`}>
                  {p.copy('delta', 'column').label}
                </TableHead>
                <TableHead scope="col" aria-label={p.copy('liquidity').label} className={`${CHAIN_HEAD_CLASS} px-0`} />
                <TableHead scope="col" className={`${CHAIN_HEAD_CLASS} px-[8px] text-right`}>
                  {p.copy('iv_pct', 'column').label}
                </TableHead>
                <TableHead scope="col" className={`${CHAIN_HEAD_CLASS} px-[8px] text-right`}>
                  {p.copy('table', 'price').label}
                </TableHead>
                <TableHead scope="col" className={`${CHAIN_HEAD_CLASS} px-[8px] text-right`}>
                  {p.copy('call').label}
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {groupRow.strikes.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={11} className="px-[12px] py-[12px] text-left whitespace-normal text-muted-foreground lg:text-detail">
                    {p.copy('screen', 'chain_filter_empty').label}
                  </TableCell>
                </TableRow>
              ) : (
                <>
                  {groupRow.strikes.map((pair, index) => {
                    const id = `${groupRow.maturity}:${pair.strike.toFixed(2)}`
                    const detailsId = `chain-details-${groupRow.maturity}-${pair.strike.toFixed(2).replace('.', '-')}`
                    const expanded = open === id
                    const seriesLabel = [pair.put?.ticker, pair.call?.ticker].filter(Boolean).join(' / ')
                    const putItm = spot != null && pair.strike > spot
                    const callItm = spot != null && pair.strike < spot
                    return (
                      <Fragment key={id}>
                        {spot != null && index === spotIndex && (
                          <TableRow className="border-none">
                            <TableCell colSpan={11} className="border-none p-0 text-left whitespace-normal">
                              <SpotLine spot={spot} />
                            </TableCell>
                          </TableRow>
                        )}
                        <TableRow
                          data-chain-row
                          data-strike={pair.strike}
                          tabIndex={0}
                          aria-expanded={expanded}
                          aria-controls={detailsId}
                          aria-label={p.copy('screen', expanded ? 'chain_collapse' : 'chain_expand', {
                            series: seriesLabel,
                            strike: fmt(pair.strike),
                            maturity: groupRow.maturity,
                          }).label}
                          className={`cursor-pointer outline-none transition-colors aria-expanded:bg-muted/50 ${focusInset}`}
                          onClick={(event) => {
                            const target = event.target
                            if (target instanceof Element && target.closest('a, button, input, select, textarea, [role="button"]')) return
                            setOpen(expanded ? null : id)
                          }}
                          onKeyDown={(event) => {
                            if (event.target !== event.currentTarget) return
                            if (event.key !== 'Enter' && event.key !== ' ') return
                            event.preventDefault()
                            setOpen(expanded ? null : id)
                          }}
                        >
                          <TableCell className="px-[8px] py-0 text-left align-middle whitespace-nowrap">
                            {pair.put && <SeriesCodeLink row={pair.put} side="put" />}
                          </TableCell>
                          <TableCell className={`px-[8px] py-[6px] text-right align-middle whitespace-nowrap ${putItm ? 'bg-muted/40' : ''}`}>
                            {pair.put ? fmt(pair.put.close_brl) : <span className="text-muted-foreground">—</span>}
                          </TableCell>
                          <TableCell className={`px-[8px] py-[6px] text-right align-middle whitespace-nowrap ${putItm ? 'bg-muted/40' : ''}`}>
                            {pair.put ? <>{fmt(pair.put.iv_pct, 1)}<IvForwardMark flags={pair.put.flags} /></> : <span className="text-muted-foreground">—</span>}
                          </TableCell>
                          <TableCell className={`px-[4px] py-[6px] text-center align-middle whitespace-nowrap ${putItm ? 'bg-muted/40' : ''}`}>
                            {pair.put && <LiquidityMarker row={pair.put} align="start" />}
                          </TableCell>
                          <TableCell className={`px-[8px] py-[6px] text-right align-middle whitespace-nowrap ${putItm ? 'bg-muted/40' : ''}`}>
                            {pair.put ? fmt(pair.put.delta) : <span className="text-muted-foreground">—</span>}
                          </TableCell>
                          <TableCell className="px-[8px] py-[6px] text-center align-middle whitespace-nowrap font-medium">
                            {fmt(pair.strike)}
                          </TableCell>
                          <TableCell className={`px-[8px] py-[6px] text-right align-middle whitespace-nowrap ${callItm ? 'bg-muted/40' : ''}`}>
                            {pair.call ? fmt(pair.call.delta) : <span className="text-muted-foreground">—</span>}
                          </TableCell>
                          <TableCell className={`px-[4px] py-[6px] text-center align-middle whitespace-nowrap ${callItm ? 'bg-muted/40' : ''}`}>
                            {pair.call && <LiquidityMarker row={pair.call} align="end" />}
                          </TableCell>
                          <TableCell className={`px-[8px] py-[6px] text-right align-middle whitespace-nowrap ${callItm ? 'bg-muted/40' : ''}`}>
                            {pair.call ? <>{fmt(pair.call.iv_pct, 1)}<IvForwardMark flags={pair.call.flags} /></> : <span className="text-muted-foreground">—</span>}
                          </TableCell>
                          <TableCell className={`px-[8px] py-[6px] text-right align-middle whitespace-nowrap ${callItm ? 'bg-muted/40' : ''}`}>
                            {pair.call ? fmt(pair.call.close_brl) : <span className="text-muted-foreground">—</span>}
                          </TableCell>
                          <TableCell className="px-[8px] py-0 text-right align-middle whitespace-nowrap">
                            {pair.call && <SeriesCodeLink row={pair.call} side="call" />}
                          </TableCell>
                        </TableRow>
                        <TableRow id={detailsId} hidden={!expanded} className="border-none">
                          <TableCell colSpan={11} className="border-none p-0 text-left whitespace-normal">
                            {expanded && (
                              <div className="grid grid-cols-2 gap-[12px] border-b border-border bg-card p-[12px]">
                                <SideDetail title={p.copy('put').label} row={pair.put} onMetric={onMetric} onAddLeg={onAddLeg} />
                                <SideDetail title={p.copy('call').label} row={pair.call} onMetric={onMetric} onAddLeg={onAddLeg} />
                              </div>
                            )}
                          </TableCell>
                        </TableRow>
                      </Fragment>
                    )
                  })}
                  {spot != null && spotIndex === -1 && (
                    <TableRow className="border-none">
                      <TableCell colSpan={11} className="border-none p-0 text-left whitespace-normal">
                        <SpotLine spot={spot} />
                      </TableCell>
                    </TableRow>
                  )}
                </>
              )}
            </TableBody>
          </Table>
        )
      })}
    </div>
  )
}
