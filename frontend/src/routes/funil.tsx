import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import {
  fetchEntrySheets,
  type EntrySheetParams,
  type EntrySheetRow,
} from '../lib/api'
import { brl, dateBr, fmt } from '../lib/format'
import { ErrorState, Loading } from '../components/State'
import { GlossaryMetric, Metric, MetricGrid } from '../components/Metric'
import { MetricModal } from '../components/MetricModal'
import type { ModalTarget, OpenMetric } from '../components/metricKeys'
import { ScreenTable } from '../components/ScreenTable'
import { Button } from '../components/ui/button'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import {
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '../components/ui/table'
import {
  blockTitle,
  field,
  fieldLabel,
  noteBase,
  num,
  quiet,
  tickerLink,
} from '../lib/classes'

export const Route = createFileRoute('/funil')({
  component: Funil,
})

const headClass =
  'px-[8px] py-[10px] font-normal whitespace-normal text-[color:var(--text-2)] lg:text-table-head'
const cellClass = 'px-[8px] py-[10px]'

/** Chaves de ordem documentadas na §3.1 (o servidor valida; aqui só se apresenta). */
const NEUTRAL_SORTS = [
  { value: 'ticker', label: 'Série (neutra)' },
  { value: 'maturity', label: 'Vencimento (neutra)' },
]
const METRIC_SORTS = [
  { value: 'breakeven_move_pct', label: 'Movimento até o breakeven' },
  { value: 'breakeven_move_sigma', label: 'Breakeven em sigmas' },
  { value: 'theta_pct_premium', label: 'Theta sobre o prêmio' },
  { value: 'elasticity', label: 'Elasticidade' },
  { value: 'roundtrip_cost_pct', label: 'Custo de ida e volta' },
  { value: 'du', label: 'Dias úteis' },
  { value: 'delta', label: 'Delta' },
  { value: 'iv_pct', label: 'Volatilidade implícita' },
]

const EMPTY: EntrySheetParams = {
  tickers: '',
  side: '',
  direction: 'bought',
  du_min: '',
  du_max: '',
  delta_min: '',
  delta_max: '',
  max_breakeven_sigma: '',
  max_theta_pct: '',
  tier: 'B',
  sort: 'ticker',
  order: '',
}

function Field({
  label,
  children,
}: {
  label: string
  children: React.ReactNode
}) {
  return (
    <label className={field}>
      <span className={fieldLabel}>{label}</span>
      {children}
    </label>
  )
}

function flagsText(flags: string[] | null | undefined): string {
  return flags && flags.length > 0 ? flags.join(', ') : '—'
}

function Ficha({
  row,
  onClose,
  openMetric,
}: {
  row: EntrySheetRow
  onClose: () => void
  openMetric: OpenMetric
}) {
  return (
    <section className="mt-[24px] min-w-0 max-w-full" aria-label={`Ficha da série ${row.ticker}`}>
      <div className="mb-[8px] flex flex-wrap items-center justify-between gap-[8px]">
        <h2 className={`${blockTitle} mt-0`}>
          Ficha da série {row.ticker}{' '}
          <span className="font-mono text-[calc(11px*var(--font-scale))] font-normal text-muted-foreground">
            {row.side === 'C' ? 'call' : 'put'} · {row.underlying} · {dateBr(row.maturity)}
          </span>
        </h2>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-[44px] min-w-[44px] rounded-[4px] border border-input px-[12px] font-normal text-[color:var(--text-2)]"
          onClick={onClose}
        >
          Fechar ficha
        </Button>
      </div>

      <MetricGrid columns={3}>
        <GlossaryMetric field="entry_price_brl" label="Preço de entrada" value={brl(row.entry_price_brl)} onOpen={openMetric} />
        <GlossaryMetric field="entry_sheet_breakeven_brl" label="Breakeven" value={brl(row.breakeven_brl)} onOpen={openMetric} />
        <GlossaryMetric
          field="breakeven_move_pct"
          label="Movimento até o breakeven"
          value={row.breakeven_move_pct == null ? '—' : `${fmt(row.breakeven_move_pct)}%`}
          onOpen={openMetric}
        />
        <GlossaryMetric field="breakeven_move_sigma" label="Breakeven em sigmas" value={fmt(row.breakeven_move_sigma, 3)} onOpen={openMetric} />
        <GlossaryMetric
          field="theta_pct_premium"
          label="Theta sobre o prêmio"
          value={row.theta_pct_premium == null ? '—' : `${fmt(row.theta_pct_premium)}% / dia útil`}
          onOpen={openMetric}
        />
        <GlossaryMetric field="elasticity" label="Elasticidade" value={fmt(row.elasticity, 3)} onOpen={openMetric} />
        <GlossaryMetric
          field="roundtrip_cost_pct"
          label="Custo de ida e volta"
          value={row.roundtrip_cost_pct == null ? '—' : `${fmt(row.roundtrip_cost_pct)}% do prêmio`}
          onOpen={openMetric}
        />
        <GlossaryMetric
          field="p_itm_rn"
          label="Probabilidade neutra ao risco"
          value={row.p_itm_rn == null ? '—' : `${fmt(row.p_itm_rn, 4)} (fração 0–1)`}
          onOpen={openMetric}
        />
        <GlossaryMetric
          field="du"
          label="Dias úteis até o vencimento"
          value={row.du == null ? '—' : String(row.du)}
          onOpen={openMetric}
        />
        <GlossaryMetric field="oi_qty" label="Posição em aberto (ações)" value={fmt(row.oi_qty, 0)} onOpen={openMetric} />
        <GlossaryMetric
          field="oi_qty"
          label="Variação da posição em 5 sessões"
          value={fmt(row.oi_change_5d_qty, 0)}
          onOpen={openMetric}
        />
        <GlossaryMetric field="trades_5d" label="Negócios em 5 sessões" value={fmt(row.trades_5d, 0)} onOpen={openMetric} />
        <GlossaryMetric field="trades_5d" label="Negócios sem truncamento (BDI)" value={fmt(row.trades_full, 0)} onOpen={openMetric} />
        <GlossaryMetric
          field="iv_pct"
          label="Volatilidade implícita"
          value={row.iv_pct == null ? '—' : `${fmt(row.iv_pct)}%`}
          onOpen={openMetric}
        />
        <GlossaryMetric field="delta" label="Delta" value={fmt(row.delta, 4)} onOpen={openMetric} />
        <GlossaryMetric field="liquidity_tier" label="Faixa de liquidez" value={row.liquidity_tier ?? '—'} onOpen={openMetric} />
        <GlossaryMetric field="spot_brl" label="Spot do papel" value={brl(row.spot_brl)} onOpen={openMetric} />
        <GlossaryMetric field="strike_brl" label="Strike" value={brl(row.strike_brl)} onOpen={openMetric} />
        <Metric
          label="Preço veio do fechamento?"
          value={row.entry_from_close ? 'sim' : 'não'}
          hint="Sem book dos dois lados, o preço de entrada cai para o fechamento da sessão (flag entry_from_close)."
        />
      </MetricGrid>

      <h3 className="mb-[4px] mt-[16px] text-[calc(12px*var(--font-scale))] font-medium lg:text-block-title">
        Eventos antes do vencimento{' '}
        <span className="font-mono text-[calc(11px*var(--font-scale))] font-normal text-muted-foreground">
          {row.events_before_expiry.length}
        </span>
      </h3>
      {row.events_before_expiry.length === 0 ? (
        <p className={`${noteBase} m-0`}>Nenhum evento na agenda entre a sessão e o vencimento.</p>
      ) : (
        <ul className="m-0 list-none p-0">
          {row.events_before_expiry.map((event) => (
            <li
              key={`${event.date}-${event.kind}`}
              className="flex flex-wrap gap-x-[8px] border-b border-border py-[6px] text-[calc(12px*var(--font-scale))] lg:text-table"
            >
              <span className={num}>{dateBr(event.date)}</span>
              <span>{event.label}</span>
            </li>
          ))}
        </ul>
      )}

      <p className={`${noteBase} mt-[12px]`}>
        Flags da série: <span className={num}>{flagsText(row.flags)}</span>
        {row.flow_flags.length > 0 && (
          <>
            {' '}· flags de fluxo: <span className={num}>{flagsText(row.flow_flags)}</span>
          </>
        )}
        {row.p_itm_rn_flags.length > 0 && (
          <>
            {' '}· probabilidade: <span className={num}>{flagsText(row.p_itm_rn_flags)}</span>
          </>
        )}
      </p>
      <p className={`${noteBase} mb-0`}>
        “Probabilidade neutra ao risco” é medida neutra ao risco com o forward, a IV e o prazo
        gravados — não é previsão nem chance de lucro.
      </p>
    </section>
  )
}

function Funil() {
  const [draft, setDraft] = useState<EntrySheetParams>(EMPTY)
  const [applied, setApplied] = useState<EntrySheetParams>(EMPTY)
  const [offset, setOffset] = useState(0)
  const [offsetStack, setOffsetStack] = useState<number[]>([])
  const [selected, setSelected] = useState<EntrySheetRow | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [modal, setModal] = useState<ModalTarget | null>(null)
  const openMetric: OpenMetric = (field, label, value, term, variant, params) =>
    setModal({ field, label, value, term, variant, params })

  const sheet = useQuery({
    queryKey: ['entry-sheets', applied, offset],
    queryFn: ({ signal }) => fetchEntrySheets(applied, offset, signal),
  })

  const set = (key: keyof EntrySheetParams) => (event: { target: { value: string } }) =>
    setDraft((current) => ({ ...current, [key]: event.target.value }))

  const apply = (event: React.FormEvent) => {
    event.preventDefault()
    const low = (draft.delta_min ?? '').trim()
    const high = (draft.delta_max ?? '').trim()
    if ((low === '') !== (high === '')) {
      // Regra do servidor (§3.1): a banda é o par completo ou nenhuma.
      setFormError(
        'Informe as duas pontas da banda de |delta| ou nenhuma: o servidor recusa uma só.',
      )
      return
    }
    setFormError(null)
    setOffset(0)
    setOffsetStack([])
    setSelected(null)
    setApplied({ ...draft })
  }

  const reset = () => {
    setFormError(null)
    setDraft(EMPTY)
    setApplied(EMPTY)
    setOffset(0)
    setOffsetStack([])
    setSelected(null)
  }

  const meta = sheet.data?.meta
  const total = meta?.total ?? 0
  const next = meta?.next_offset ?? null
  const firstShown = (meta?.offset ?? 0) + 1
  const lastShown = (meta?.offset ?? 0) + (meta?.returned ?? 0)

  return (
    <>
      <h1 className="mb-[8px] mt-[4px] text-[calc(28px*var(--font-scale))] font-medium leading-normal tracking-[-0.02em] lg:text-screen-title lg:leading-title">
        Funil
      </h1>
      <p className="mb-[16px] text-[calc(12.5px*var(--font-scale))] text-[color:var(--text-2)] lg:text-lede lg:leading-body">
        Ficha de entrada de cada série da sessão: preço, breakeven, custo, fluxo e eventos. Os
        filtros e a ordem são seus; a tela não classifica, não pontua e não sugere operação.
      </p>

      <form onSubmit={apply} className="mb-[16px]">
        <div className="grid grid-cols-[repeat(2,minmax(0,1fr))] gap-[8px] lg:grid-cols-[repeat(4,minmax(0,1fr))]">
          <Field label="Papéis (vírgula)">
            <Input
              variant="builder"
              value={draft.tickers}
              onChange={set('tickers')}
              placeholder="PETR4, VALE3"
              inputMode="text"
            />
          </Field>
          <Field label="Lado">
            <NativeSelect value={draft.side} onChange={set('side')} className="dark:bg-card">
              <option value="">Todos</option>
              <option value="C">Call</option>
              <option value="P">Put</option>
            </NativeSelect>
          </Field>
          <Field label="Preço de entrada">
            <NativeSelect value={draft.direction} onChange={set('direction')} className="dark:bg-card">
              <option value="bought">Comprado (ask)</option>
              <option value="sold">Vendido (bid)</option>
            </NativeSelect>
          </Field>
          <Field label="Faixa de liquidez (máxima)">
            <NativeSelect value={draft.tier} onChange={set('tier')} className="dark:bg-card">
              <option value="A">A</option>
              <option value="B">A e B</option>
              <option value="C">A, B e C</option>
            </NativeSelect>
          </Field>
          <Field label="Dias úteis (mín.)">
            <Input variant="builder" type="number" min="0" value={draft.du_min} onChange={set('du_min')} />
          </Field>
          <Field label="Dias úteis (máx.)">
            <Input variant="builder" type="number" min="0" value={draft.du_max} onChange={set('du_max')} />
          </Field>
          <Field label="|Delta| mín.">
            <Input variant="builder" type="number" step="0.01" min="0" max="1" value={draft.delta_min} onChange={set('delta_min')} />
          </Field>
          <Field label="|Delta| máx.">
            <Input variant="builder" type="number" step="0.01" min="0" max="1" value={draft.delta_max} onChange={set('delta_max')} />
          </Field>
          <Field label="Breakeven (máx. σ)">
            <Input variant="builder" type="number" step="0.1" min="0" value={draft.max_breakeven_sigma} onChange={set('max_breakeven_sigma')} />
          </Field>
          <Field label="Theta % do prêmio ≤ teto (valor com sinal)">
            <Input variant="builder" type="number" step="0.1" value={draft.max_theta_pct} onChange={set('max_theta_pct')} />
          </Field>
          <Field label="Ordem">
            <NativeSelect value={draft.sort} onChange={set('sort')} className="dark:bg-card">
              <optgroup label="Neutra">
                {NEUTRAL_SORTS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </optgroup>
              <optgroup label="Por métrica (apresentação)">
                {METRIC_SORTS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </optgroup>
            </NativeSelect>
          </Field>
          <Field label="Sentido">
            <NativeSelect value={draft.order} onChange={set('order')} className="dark:bg-card">
              <option value="">Padrão da ordem</option>
              <option value="asc">Crescente</option>
              <option value="desc">Decrescente</option>
            </NativeSelect>
          </Field>
        </div>
        <div className="mt-[8px] flex flex-wrap gap-[8px]">
          <Button type="submit" className="h-[44px] px-[16px]">
            Aplicar filtros
          </Button>
          <Button
            type="button"
            variant="ghost"
            className="h-[44px] rounded-[4px] border border-input px-[12px] font-normal text-[color:var(--text-2)]"
            onClick={reset}
          >
            Limpar
          </Button>
        </div>
        {formError && (
          <p className="m-0 mt-[8px] text-[calc(11.5px*var(--font-scale))] text-[color:var(--text-2)]" role="alert">
            {formError}
          </p>
        )}
        <p className={`${noteBase} m-0 mt-[6px]`}>
          O teto de theta compara o valor com sinal: em opção comprada o theta é negativo, então um
          teto positivo quase não corta. Filtro por parâmetro não grava nada.
        </p>
      </form>

      {meta?.sort_note && (
        <p className={`${noteBase} mb-[8px]`} role="note">
          {meta.sort_note}
        </p>
      )}

      {sheet.isError && <ErrorState error={sheet.error} />}
      {sheet.isLoading && <Loading />}

      {sheet.data && (
        <section className="min-w-0 max-w-full">
          <p className={`${noteBase} mb-[8px]`} aria-live="polite">
            {total === 0
              ? 'Nenhuma série com esses filtros.'
              : `${firstShown}–${lastShown} de ${total} série(s).`}
            {meta?.note && ` ${meta.note}`}
          </p>

          <ScreenTable
            wrapperClassName="table-wrap table-wrap--scroll min-w-0 max-w-full"
            wrapperProps={{
              role: 'region',
              'aria-label': 'Séries da ficha de entrada',
              tabIndex: 0,
            }}
          >
            <TableHeader>
              <TableRow>
                <TableHead scope="col" className={headClass}>Série</TableHead>
                <TableHead scope="col" className={headClass}>Papel</TableHead>
                <TableHead scope="col" className={headClass}>Vencimento</TableHead>
                <TableHead scope="col" className={`text-right ${headClass}`}>DU</TableHead>
                <TableHead scope="col" className={`text-right ${headClass}`}>Entrada</TableHead>
                <TableHead scope="col" className={`text-right ${headClass}`}>Breakeven</TableHead>
                <TableHead scope="col" className={`text-right ${headClass}`}>Mov. %</TableHead>
                <TableHead scope="col" className={`text-right ${headClass}`}>σ</TableHead>
                <TableHead scope="col" className={`text-right ${headClass}`}>Theta %</TableHead>
                <TableHead scope="col" className={`text-right ${headClass}`}>Custo %</TableHead>
                <TableHead scope="col" className={headClass}>Faixa</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {sheet.data.data.rows.map((row) => (
                <TableRow
                  key={`${row.ticker}-${row.maturity}`}
                  aria-selected={selected?.ticker === row.ticker && selected?.maturity === row.maturity}
                >
                  <TableCell className={cellClass}>
                    <button
                      type="button"
                      className={`${tickerLink} font-mono`}
                      onClick={() => setSelected(row)}
                      aria-label={`Abrir ficha da série ${row.ticker}`}
                    >
                      {row.ticker}
                    </button>
                    <span className={`ml-[4px] ${quiet}`}>{row.side === 'C' ? 'C' : 'P'}</span>
                  </TableCell>
                  <TableCell className={cellClass}>{row.underlying}</TableCell>
                  <TableCell className={cellClass}>{dateBr(row.maturity)}</TableCell>
                  <TableCell className={`text-right ${num} ${cellClass}`}>{row.du ?? '—'}</TableCell>
                  <TableCell className={`text-right ${num} ${cellClass}`}>{brl(row.entry_price_brl)}</TableCell>
                  <TableCell className={`text-right ${num} ${cellClass}`}>{brl(row.breakeven_brl)}</TableCell>
                  <TableCell className={`text-right ${num} ${cellClass}`}>
                    {row.breakeven_move_pct == null ? '—' : `${fmt(row.breakeven_move_pct)}%`}
                  </TableCell>
                  <TableCell className={`text-right ${num} ${cellClass}`}>{fmt(row.breakeven_move_sigma, 3)}</TableCell>
                  <TableCell className={`text-right ${num} ${cellClass}`}>
                    {row.theta_pct_premium == null ? '—' : fmt(row.theta_pct_premium)}
                  </TableCell>
                  <TableCell className={`text-right ${num} ${cellClass}`}>
                    {row.roundtrip_cost_pct == null ? '—' : fmt(row.roundtrip_cost_pct)}
                  </TableCell>
                  <TableCell className={cellClass}>{row.liquidity_tier ?? '—'}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </ScreenTable>

          <div className="mt-[8px] flex flex-wrap items-center gap-[8px]">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-[44px] min-w-[44px] rounded-[4px] border border-input px-[12px] font-normal text-[color:var(--text-2)]"
              disabled={offsetStack.length === 0}
              onClick={() => {
                // A página física é 45–59 linhas: voltar não é `offset - 60`.
                const previous = offsetStack[offsetStack.length - 1] ?? 0
                setOffsetStack((stack) => stack.slice(0, -1))
                setOffset(previous)
                setSelected(null)
              }}
            >
              ‹ Anterior
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-[44px] min-w-[44px] rounded-[4px] border border-input px-[12px] font-normal text-[color:var(--text-2)]"
              disabled={next == null}
              onClick={() => {
                if (next != null) {
                  setOffsetStack((stack) => [...stack, offset])
                  setOffset(next)
                  setSelected(null)
                }
              }}
            >
              Próxima ›
            </Button>
          </div>
        </section>
      )}

      {selected && (
        <Ficha row={selected} onClose={() => setSelected(null)} openMetric={openMetric} />
      )}

      <MetricModal target={modal} onClose={() => setModal(null)} />
    </>
  )
}
