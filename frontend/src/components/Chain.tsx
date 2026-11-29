/** Cadeia `put · strike · call`, agrupada por vencimento.
 *
 * O toque numa linha abre IV, spread (R$ e %), delta, preço e flags dos dois
 * lados. `bid_brl`/`ask_brl` nulos significam "sem oferta" — nunca `0,00`.
 * Open interest não está no payload da chain: não é exibido.
 */
import { useMemo, useState, type ReactNode } from 'react'
import { Link } from '@tanstack/react-router'
import { brl, fmt } from '../lib/format'
import { focusInset, tickerLink } from '../lib/classes'
import type { ChainData, ChainRow } from '../lib/api'
import type { OpenMetric } from './metricKeys'
import { usePresentation, type CopyParams, type PresentationKey } from '../lib/presentation'
import { Button } from './ui/button'
import { Input } from './ui/input'
import { InfoTip } from './InfoTip'
import { IvForwardMark } from './IvForwardMark'

type Side = { put?: ChainRow; call?: ChainRow }
type StrikePair = Side & { strike: number; liquidSides: number }
type MaturityGroup = { maturity: string; strikes: StrikePair[] }

const LIQUIDITY_FLAGS = ['no_trade_5d', 'one_sided', 'wide_spread'] as const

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
  return (
    <span
      className={`flex min-w-0 gap-[2px] text-[calc(10px*var(--font-scale))] leading-[1.25] text-[color:var(--text-2)] lg:text-label ${align === 'end' ? 'justify-end text-right' : 'justify-start text-left'}`}
    >
      <span aria-hidden="true">{row.is_liquid ? '●' : '○'}</span>
      <span>{p.copy('liquidity', variant).label}</span>
    </span>
  )
}

function group(rows: ChainRow[]): MaturityGroup[] {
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
  return [...byMaturity].map(([maturity, byStrike]) => ({
    maturity,
    strikes: [...byStrike]
      .map(([key, pair]) => ({
        strike: Number(key),
        liquidSides: Number(pair.put?.is_liquid ?? false) + Number(pair.call?.is_liquid ?? false),
        ...pair,
      }))
      .sort((a, b) => b.liquidSides - a.liquidSides || a.strike - b.strike),
  }))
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
        className="flex min-h-[44px] w-full cursor-pointer items-center justify-between gap-[8px] border-b border-border bg-transparent py-[3px] text-left text-[calc(11px*var(--font-scale))] text-foreground focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-primary lg:text-detail"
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
      className={`absolute bottom-[8px] z-10 inline-flex min-h-[44px] min-w-[44px] cursor-pointer items-end whitespace-nowrap font-mono text-[calc(11.5px*var(--font-scale))] leading-[1.2] text-foreground no-underline hover:underline hover:underline-offset-[3px] lg:text-detail lg:leading-table ${side === 'put' ? 'left-[12px]' : 'right-[12px] text-right'} ${focusInset}`}
      aria-label={p.copy('liquidity', 'open_series', { ticker: row.ticker, maturity: row.maturity }).label}
    >
      {row.ticker}
    </Link>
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
            <span className="text-muted-foreground">ações</span>
            <Input
              type="number"
              inputMode="numeric"
              min={1}
              step={1}
              variant="builder"
              className="w-[96px] min-w-[96px] max-w-[96px]"
              value={quantity}
              aria-label={`Quantidade de ações para ${row.ticker}`}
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
  onMetric,
  onAddLeg,
}: {
  data: ChainData
  maturity?: string | null
  onMetric: OpenMetric
  onAddLeg?: (row: ChainRow, side: 'long' | 'short', quantity: number) => void
}) {
  const p = usePresentation()
  const [open, setOpen] = useState<string | null>(null)
  const rows = maturity ? data.rows.filter((row) => row.maturity === maturity) : data.rows
  const groups = useMemo(() => group(rows), [rows])

  if (groups.length === 0) {
    return <p className="my-[8px] text-[calc(11.5px*var(--font-scale))] text-muted-foreground lg:text-detail">{p.copy('empty', 'chain').label}</p>
  }

  return (
    <div>
      {groups.map((groupRow) => (
        <section className="mb-[20px]" key={groupRow.maturity}>
          <header className="flex justify-between gap-[8px] rounded-t-[4px] border border-b-0 border-border bg-muted px-[12px] py-[8px] font-mono text-[calc(11px*var(--font-scale))] text-[color:var(--text-2)] lg:text-label">
            <span>{groupRow.maturity}</span>
            <span className="font-mono tabular-nums">{groupRow.strikes.length} {p.copy('strike', 'plural').label}</span>
          </header>
          <div
            className="grid grid-cols-[1fr_1fr_1fr] gap-[8px] border border-b-0 border-border px-[12px] py-[8px] text-[calc(11px*var(--font-scale))] text-muted-foreground [&>span:last-child]:text-right [&>span:nth-child(2)]:text-center lg:text-label"
            aria-hidden="true"
          >
            <span>{p.copy('put').label}</span>
            <span>{p.copy('strike', 'expanded').label}</span>
            <span>{p.copy('call').label}</span>
          </div>
          {groupRow.strikes.map((pair, index) => {
            const id = `${groupRow.maturity}:${pair.strike.toFixed(2)}`
            const detailsId = `chain-details-${groupRow.maturity}-${pair.strike.toFixed(2).replace('.', '-')}`
            const expanded = open === id
            const seriesLabel = [pair.put?.ticker, pair.call?.ticker].filter(Boolean).join(' / ')
            return (
              <div key={id}>
                <div className="relative">
                  <button
                    type="button"
                    className={`grid min-h-[44px] w-full cursor-pointer grid-cols-[1fr_1fr_1fr] gap-[8px] border border-border bg-card px-[12px] py-[8px] text-left text-[calc(12px*var(--font-scale))] tabular-nums text-foreground transition-[background-color] duration-[120ms] ease-[ease] focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-primary aria-expanded:bg-muted lg:text-chain lg:leading-table${index > 0 ? ' border-t-0' : ''}`}
                    aria-expanded={expanded}
                    aria-controls={detailsId}
                    aria-label={p.copy('screen', expanded ? 'chain_collapse' : 'chain_expand', {
                      series: seriesLabel,
                      strike: fmt(pair.strike),
                      maturity: groupRow.maturity,
                    }).label}
                    onClick={() => setOpen(expanded ? null : id)}
                  >
                    <span className="flex min-w-0 flex-col items-start gap-[2px]">
                      {pair.put ? (
                        <>
                          <span className="font-mono tabular-nums">{fmt(pair.put.iv_pct, 1)}<IvForwardMark flags={pair.put.flags} /></span>
                          <LiquidityMarker row={pair.put} align="start" />
                          <span className="invisible font-mono text-[calc(11.5px*var(--font-scale))] leading-[1.2] text-foreground lg:text-detail lg:leading-table">{pair.put.ticker}</span>
                        </>
                      ) : (
                        <span className="font-mono tabular-nums">—</span>
                      )}
                    </span>
                    <span className="flex items-center justify-center font-mono font-medium tabular-nums">{fmt(pair.strike)}</span>
                    <span className="flex min-w-0 flex-col items-end gap-[2px]">
                      {pair.call ? (
                        <>
                          <span className="font-mono tabular-nums">{fmt(pair.call.iv_pct, 1)}<IvForwardMark flags={pair.call.flags} /></span>
                          <LiquidityMarker row={pair.call} align="end" />
                          <span className="invisible font-mono text-[calc(11.5px*var(--font-scale))] leading-[1.2] text-foreground lg:text-detail lg:leading-table">{pair.call.ticker}</span>
                        </>
                      ) : (
                        <span className="font-mono tabular-nums">—</span>
                      )}
                    </span>
                  </button>
                  {pair.put && <SeriesCodeLink row={pair.put} side="put" />}
                  {pair.call && <SeriesCodeLink row={pair.call} side="call" />}
                </div>
                <div id={detailsId} hidden={!expanded} className="grid grid-cols-2 gap-[12px] rounded-b-[6px] border border-t-0 border-border bg-card p-[12px]">
                  {expanded && (
                    <>
                      <SideDetail title={p.copy('put').label} row={pair.put} onMetric={onMetric} onAddLeg={onAddLeg} />
                      <SideDetail title={p.copy('call').label} row={pair.call} onMetric={onMetric} onAddLeg={onAddLeg} />
                    </>
                  )}
                </div>
              </div>
            )
          })}
        </section>
      ))}
    </div>
  )
}
