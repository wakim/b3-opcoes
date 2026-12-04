import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import {
  ApiError,
  fetchFilterHistory,
  fetchFilterMatches,
  fetchFilters,
  saveFilter,
  type FilterCondition,
  type FilterHistoryBlock,
  type FilterOperator,
  type FilterValue,
  type FilterView,
} from '../lib/api'
import { dateBr, fmt } from '../lib/format'
import { ErrorState, Loading } from '../components/State'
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
  quietLine,
} from '../lib/classes'

export const Route = createFileRoute('/filtros')({
  component: Filtros,
})

const headClass =
  'px-[8px] py-[10px] font-normal whitespace-normal text-[color:var(--text-2)] lg:text-table-head'
const cellClass = 'px-[8px] py-[10px]'

const OPS: FilterOperator[] = ['<', '<=', '>', '>=', '=', 'between', 'in']

const STRUCTURES: Array<{ key: keyof FilterHistoryBlock; label: string }> = [
  { key: 'call_atm_30du', label: 'Call ATM ~30 du' },
  { key: 'put_atm_30du', label: 'Put ATM ~30 du' },
  { key: 'stock', label: 'Ação' },
]

/** Texto digitado → valor da condição: número quando for número, senão texto. */
function parseScalar(text: string): number | string {
  const trimmed = text.trim()
  if (trimmed === '') return ''
  if (/^-?\d+(?:\.\d+)?$/.test(trimmed)) return Number(trimmed)
  return trimmed
}

function parseValue(op: FilterOperator, text: string): FilterValue {
  if (op === 'between' || op === 'in') {
    const parts = text
      .split(',')
      .map((part) => part.trim())
      .filter((part) => part !== '')
    return parts.map(parseScalar)
  }
  return parseScalar(text)
}

function definitionText(definition: FilterCondition[]): string {
  return definition
    .map((condition) => {
      const value = Array.isArray(condition.value)
        ? `[${condition.value.join(', ')}]`
        : String(condition.value)
      return `${condition.field} ${condition.op} ${value}`
    })
    .join(' e ')
}

type DraftCondition = { field: string; op: FilterOperator; value: string }
const EMPTY_CONDITION: DraftCondition = { field: '', op: '<', value: '' }

function Filtros() {
  const queryClient = useQueryClient()
  const [history, setHistory] = useState(false)
  const [selected, setSelected] = useState<FilterView | null>(null)
  const [view, setView] = useState<'matches' | 'history' | null>(null)
  const [offset, setOffset] = useState(0)

  const [name, setName] = useState('')
  const [conditions, setConditions] = useState<DraftCondition[]>([EMPTY_CONDITION])
  const [saveMessage, setSaveMessage] = useState<string | null>(null)

  const filters = useQuery({
    queryKey: ['filters', history],
    queryFn: ({ signal }) => fetchFilters({ history, signal }),
  })

  const matches = useQuery({
    queryKey: ['filter-matches', selected?.id, offset],
    enabled: Boolean(selected) && view === 'matches',
    queryFn: ({ signal }) =>
      fetchFilterMatches(selected!.id, { offset, signal }),
  })

  const stored = useQuery({
    queryKey: ['filter-history', selected?.id],
    enabled: Boolean(selected) && view === 'history',
    retry: false,
    queryFn: ({ signal }) => fetchFilterHistory(selected!.id, signal),
  })

  const save = useMutation({
    mutationFn: () => {
      const definition: FilterCondition[] = conditions
        .filter((condition) => condition.field.trim() !== '' && condition.value.trim() !== '')
        .map((condition) => ({
          field: condition.field.trim(),
          op: condition.op,
          value: parseValue(condition.op, condition.value),
        }))
      return saveFilter({ name: name.trim(), definition })
    },
    onSuccess: (response) => {
      const saved = response.data.filter
      setSaveMessage(`Filtro ${saved.name} gravado na versão ${saved.version}.`)
      setName('')
      setConditions([EMPTY_CONDITION])
      void queryClient.invalidateQueries({ queryKey: ['filters'] })
    },
    onError: () => setSaveMessage(null),
  })

  const open = (filter: FilterView, which: 'matches' | 'history') => {
    setSelected(filter)
    setView(which)
    setOffset(0)
  }

  const saveError = save.error instanceof ApiError ? save.error : null
  const storedMissing =
    stored.error instanceof ApiError && stored.error.code === 'filter_history_missing'

  const matchCounts = matches.data?.data.counts ?? {}
  const matchMeta = matches.data?.meta
  const matchNext = matchMeta?.next_offset ?? null

  return (
    <>
      <h1 className="mb-[8px] mt-[4px] text-[calc(28px*var(--font-scale))] font-medium leading-normal tracking-[-0.02em] lg:text-screen-title lg:leading-title">
        Filtros
      </h1>
      <p className="mb-[16px] text-[calc(12.5px*var(--font-scale))] text-[color:var(--text-2)] lg:text-lede lg:leading-body">
        Filtros salvos são listas de condições ligadas por E. Editar um filtro grava uma versão
        nova: a anterior não é apagada e continua com os acertos do passado. Nível do papel ou da
        série vem da própria definição; o universo é o da sessão do lake.
      </p>

      {/* ---- lista ---- */}
      <div className="mb-[8px] flex flex-wrap items-center gap-[8px]">
        <Button
          type="button"
          variant={history ? 'ghost' : 'default'}
          className={`h-[44px] rounded-[4px] px-[12px] ${history ? 'border border-input font-normal text-[color:var(--text-2)]' : ''}`}
          onClick={() => setHistory(false)}
          aria-pressed={!history}
        >
          Só a versão ativa
        </Button>
        <Button
          type="button"
          variant={history ? 'default' : 'ghost'}
          className={`h-[44px] rounded-[4px] px-[12px] ${history ? '' : 'border border-input font-normal text-[color:var(--text-2)]'}`}
          onClick={() => setHistory(true)}
          aria-pressed={history}
        >
          Todas as versões
        </Button>
      </div>

      {filters.isError && <ErrorState error={filters.error} />}
      {filters.isLoading && <Loading />}
      {filters.data && (
        <section className="min-w-0 max-w-full" aria-label="Filtros salvos">
          <p className={`${noteBase} mb-[8px]`}>
            {filters.data.meta?.total ?? filters.data.data.filters.length} filtro(s) listado(s).
            {filters.data.meta?.next_offset != null &&
              ' A lista é paginada; use `history=true` na API para ver todas as versões.'}
          </p>
          <ScreenTable
            wrapperClassName="table-wrap table-wrap--scroll min-w-0 max-w-full"
            wrapperProps={{ role: 'region', 'aria-label': 'Filtros salvos', tabIndex: 0 }}
          >
            <TableHeader>
              <TableRow>
                <TableHead scope="col" className={headClass}>Nome</TableHead>
                <TableHead scope="col" className={`text-right ${headClass}`}>Versão</TableHead>
                <TableHead scope="col" className={`text-right ${headClass}`}>Nível</TableHead>
                <TableHead scope="col" className={headClass}>Definição</TableHead>
                <TableHead scope="col" className={headClass}>Ações</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {filters.data.data.filters.map((filter) => (
                <TableRow key={filter.id}>
                  <TableCell className={cellClass}>
                    {filter.name}
                    {!filter.active && (
                      <span className={`ml-[6px] text-[calc(11px*var(--font-scale))] ${quiet}`}>
                        (superada)
                      </span>
                    )}
                    <span className="block text-[calc(10.5px*var(--font-scale))] text-muted-foreground">
                      criado em {filter.created_at.slice(0, 10).split('-').reverse().join('/')}
                    </span>
                  </TableCell>
                  <TableCell className={`text-right ${num} ${cellClass}`}>{filter.version}</TableCell>
                  <TableCell className={`text-right ${cellClass}`}>{filter.level}</TableCell>
                  <TableCell className={`${cellClass} whitespace-normal`}>
                    <span className="font-mono text-[calc(11px*var(--font-scale))]">
                      {definitionText(filter.definition)}
                    </span>
                  </TableCell>
                  <TableCell className={cellClass}>
                    <span className="flex flex-wrap gap-[4px]">
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-[44px] rounded-[4px] border border-input px-[10px] font-normal text-[color:var(--text-2)]"
                        onClick={() => open(filter, 'matches')}
                      >
                        Acertos
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-[44px] rounded-[4px] border border-input px-[10px] font-normal text-[color:var(--text-2)]"
                        onClick={() => open(filter, 'history')}
                      >
                        Histórico
                      </Button>
                    </span>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </ScreenTable>
        </section>
      )}

      {/* ---- acertos da sessão ---- */}
      {selected && view === 'matches' && (
        <section className="mt-[24px] min-w-0 max-w-full" aria-label={`Acertos de ${selected.name}`}>
          <div className="mb-[8px] flex flex-wrap items-center justify-between gap-[8px]">
            <h2 className={`${blockTitle} mt-0`}>
              Acertos de {selected.name} v{selected.version}{' '}
              <span className="font-mono text-[calc(11px*var(--font-scale))] font-normal text-muted-foreground">
                {selected.level}
              </span>
            </h2>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-[44px] min-w-[44px] rounded-[4px] border border-input px-[12px] font-normal text-[color:var(--text-2)]"
              onClick={() => setView(null)}
            >
              Fechar
            </Button>
          </div>

          {matches.isError && <ErrorState error={matches.error} />}
          {matches.isLoading && <Loading />}
          {matches.data && (
            <>
              <p className={`${noteBase} mb-[8px]`}>
                Acertos na sessão {dateBr(matches.data.as_of_session ?? undefined)}:{' '}
                <span className={num}>{matchMeta?.total ?? 0}</span> linha(s) ·{' '}
                {Object.entries(matchCounts)
                  .map(([key, value]) => `${key} ${value}`)
                  .join(' · ')}
              </p>
              <ScreenTable
                wrapperClassName="table-wrap table-wrap--scroll min-w-0 max-w-full"
                wrapperProps={{ role: 'region', 'aria-label': 'Linhas que satisfazem o filtro', tabIndex: 0 }}
              >
                <TableHeader>
                  <TableRow>
                    <TableHead scope="col" className={headClass}>Papel</TableHead>
                    <TableHead scope="col" className={headClass}>Série</TableHead>
                    <TableHead scope="col" className={headClass}>Vencimento</TableHead>
                    <TableHead scope="col" className={headClass}>Valores das condições</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {matches.data.data.rows.map((row, index) => (
                    <TableRow key={`${row.underlying}-${row.ticker ?? index}-${row.maturity ?? ''}`}>
                      <TableCell className={cellClass}>{row.underlying}</TableCell>
                      <TableCell className={`font-mono ${cellClass}`}>{row.ticker ?? '—'}</TableCell>
                      <TableCell className={cellClass}>
                        {row.maturity ? dateBr(row.maturity) : '—'}
                      </TableCell>
                      <TableCell className={`${cellClass} max-w-[420px]`}>
                        <span className="font-mono text-[calc(11px*var(--font-scale))]">
                          {row.filter_values
                            ? Object.entries(row.filter_values)
                                .map(([key, value]) => `${key} = ${value}`)
                                .join(' · ')
                            : '—'}
                        </span>
                      </TableCell>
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
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - 60))}
                >
                  ‹ Anterior
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-[44px] min-w-[44px] rounded-[4px] border border-input px-[12px] font-normal text-[color:var(--text-2)]"
                  disabled={matchNext == null}
                  onClick={() => {
                    if (matchNext != null) setOffset(matchNext)
                  }}
                >
                  Próxima ›
                </Button>
              </div>
            </>
          )}
        </section>
      )}

      {/* ---- histórico gravado ---- */}
      {selected && view === 'history' && (
        <section className="mt-[24px] min-w-0 max-w-full" aria-label={`Histórico de ${selected.name}`}>
          <div className="mb-[8px] flex flex-wrap items-center justify-between gap-[8px]">
            <h2 className={`${blockTitle} mt-0`}>
              Histórico gravado de {selected.name} v{selected.version}
            </h2>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-[44px] min-w-[44px] rounded-[4px] border border-input px-[12px] font-normal text-[color:var(--text-2)]"
              onClick={() => setView(null)}
            >
              Fechar
            </Button>
          </div>

          {stored.isLoading && <Loading />}
          {storedMissing && (
            <p className={`${noteBase} m-0`} role="status">
              Não há histórico condicional gravado para este filtro. O arquivo nasce de um
              pré-registro commitado antes da execução (`b3o filter-history`); a tela não roda o
              comando nem calcula distribuição.
            </p>
          )}
          {stored.isError && !storedMissing && <ErrorState error={stored.error} />}
          {stored.data && (
            <>
              <p className={`${noteBase} mb-[4px]`}>
                Pré-registro <span className={num}>{stored.data.data.prereg.sha256.slice(0, 12)}…</span>{' '}
                · commit <span className={num}>{stored.data.data.prereg.commit.slice(0, 7)}</span> ·
                sessão <span className={num}>{dateBr(stored.data.data.as_of_session)}</span> · dados
                até <span className={num}>{dateBr(stored.data.data.data_through_session)}</span> ·
                modelo <span className={num}>{stored.data.data.model_version}</span>
              </p>
              <p className={`${noteBase} mb-[8px]`}>
                Distribuição passada, não previsão. P&L líquido de custo, em R$ por 100 ações (1
                contrato é rótulo). A base incondicional está ao lado, com as mesmas estruturas em
                todas as sessões dos mesmos papéis.
              </p>
              {stored.data.data.samples.map((sample) => {
                const block = stored.data.data.results[sample.label]
                return (
                  <div key={sample.label} className="mb-[16px]">
                    <h3 className="mb-[4px] mt-[8px] text-[calc(12.5px*var(--font-scale))] font-medium lg:text-block-title">
                      Amostra {sample.label}{' '}
                      <span className="font-mono text-[calc(11px*var(--font-scale))] font-normal text-muted-foreground">
                        {sample.role === 'desenvolvimento' ? 'desenvolvimento' : 'fora da amostra'} ·{' '}
                        {sample.sessions} sessões · {sample.papers_hit} papéis com acerto
                      </span>
                    </h3>
                    {!block && (
                      <p className={`${noteBase} m-0`}>Amostra sem bloco de distribuição.</p>
                    )}
                    {block && (
                      <ScreenTable
                        wrapperClassName="table-wrap table-wrap--scroll min-w-0 max-w-full"
                        wrapperProps={{
                          role: 'region',
                          'aria-label': `Distribuição de ${sample.label}`,
                          tabIndex: 0,
                        }}
                      >
                        <TableHeader>
                          <TableRow>
                            <TableHead scope="col" className={headClass}>Estrutura</TableHead>
                            <TableHead scope="col" className={`text-right ${headClass}`}>Condicional n</TableHead>
                            <TableHead scope="col" className={`text-right ${headClass}`}>Condicional mediana</TableHead>
                            <TableHead scope="col" className={`text-right ${headClass}`}>Base n</TableHead>
                            <TableHead scope="col" className={`text-right ${headClass}`}>Base mediana</TableHead>
                            <TableHead scope="col" className={`text-right ${headClass}`}>Sem saída</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {STRUCTURES.map((structure) => {
                            const conditional = block.conditional[structure.key]
                            const base = block.base_incondicional[structure.key]
                            return (
                              <TableRow key={structure.key}>
                                <TableCell className={cellClass}>{structure.label}</TableCell>
                                <TableCell className={`text-right ${num} ${cellClass}`}>
                                  {conditional?.n ?? '—'}
                                </TableCell>
                                <TableCell className={`text-right ${num} ${cellClass}`}>
                                  {conditional?.pnl_brl?.median == null
                                    ? '—'
                                    : `R$ ${fmt(conditional.pnl_brl.median)}`}
                                </TableCell>
                                <TableCell className={`text-right ${num} ${cellClass}`}>
                                  {base?.n ?? '—'}
                                </TableCell>
                                <TableCell className={`text-right ${num} ${cellClass}`}>
                                  {base?.pnl_brl?.median == null
                                    ? '—'
                                    : `R$ ${fmt(base.pnl_brl.median)}`}
                                </TableCell>
                                <TableCell className={`text-right ${num} ${cellClass}`}>
                                  {conditional?.n_void ?? '—'}
                                </TableCell>
                              </TableRow>
                            )
                          })}
                        </TableBody>
                      </ScreenTable>
                    )}
                    {block && (
                      <div className="mt-[4px]">
                        <p className={`${noteBase} m-0`}>
                          Sem saída é a contagem de trilhas que não fecharam (custo ausente, evento
                          na janela, saída depois do lake). “Amostra curta” é aviso, não corte.
                        </p>
                        {STRUCTURES.some((structure) => block.conditional[structure.key]?.n_below_min) && (
                          <p className={`${noteBase} m-0`}>
                            Amostra curta em{' '}
                            {STRUCTURES.filter((structure) => block.conditional[structure.key]?.n_below_min)
                              .map((structure) => structure.label)
                              .join(', ')}
                            .
                          </p>
                        )}
                      </div>
                    )}
                  </div>
                )
              })}
              {stored.data.data.notes.length > 0 && (
                <ul className="m-0 list-none p-0">
                  {stored.data.data.notes.map((line) => (
                    <li key={line} className={`${noteBase} m-0 py-[2px]`}>
                      {line}
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </section>
      )}

      {/* ---- criar versão nova ---- */}
      <section className="mt-[32px] min-w-0 max-w-full" aria-label="Criar filtro">
        <h2 className={blockTitle}>Criar filtro (grava versão nova)</h2>
        <p className={`${noteBase} mt-0`}>
          As condições são ligadas por E. Campo fora da lista branca é recusado pelo servidor com
          a lista de campos válidos; nenhum número nasce aqui. O nível (papel ou série) é decidido
          pelos campos usados.
        </p>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            setSaveMessage(null)
            save.mutate()
          }}
        >
          <label className={`${field} mb-[8px] max-w-[420px]`}>
            <span className={fieldLabel}>Nome do filtro</span>
            <Input
              variant="builder"
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="ex.: meu-filtro"
              required
            />
          </label>

          {conditions.map((condition, index) => (
            <div
              key={index}
              className="mb-[8px] grid grid-cols-[minmax(0,2fr)_minmax(0,1fr)_minmax(0,2fr)] items-end gap-[8px] lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_minmax(0,2fr)_auto]"
            >
              <label className={field}>
                <span className={fieldLabel}>Campo {index + 1}</span>
                <Input
                  variant="builder"
                  value={condition.field}
                  onChange={(event) =>
                    setConditions((current) =>
                      current.map((item, position) =>
                        position === index ? { ...item, field: event.target.value } : item,
                      ),
                    )
                  }
                  placeholder="ex.: ret_20d_pct"
                />
              </label>
              <label className={field}>
                <span className={fieldLabel}>Operador</span>
                <NativeSelect
                  value={condition.op}
                  className="dark:bg-card"
                  onChange={(event) =>
                    setConditions((current) =>
                      current.map((item, position) =>
                        position === index
                          ? { ...item, op: event.target.value as FilterOperator }
                          : item,
                      ),
                    )
                  }
                >
                  {OPS.map((op) => (
                    <option key={op} value={op}>
                      {op}
                    </option>
                  ))}
                </NativeSelect>
              </label>
              <label className={field}>
                <span className={fieldLabel}>
                  Valor {condition.op === 'between' ? '(mín., máx.)' : condition.op === 'in' ? '(lista por vírgula)' : ''}
                </span>
                <Input
                  variant="builder"
                  value={condition.value}
                  onChange={(event) =>
                    setConditions((current) =>
                      current.map((item, position) =>
                        position === index ? { ...item, value: event.target.value } : item,
                      ),
                    )
                  }
                  placeholder={condition.op === 'between' ? '-15, 0' : condition.op === 'in' ? 'PETR4, VALE3' : '-15'}
                />
              </label>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-[44px] min-w-[44px] rounded-[4px] border border-input px-[10px] font-normal text-[color:var(--text-2)]"
                aria-label={`Remover condição ${index + 1}`}
                onClick={() =>
                  setConditions((current) =>
                    current.length === 1
                      ? [EMPTY_CONDITION]
                      : current.filter((_, position) => position !== index),
                  )
                }
              >
                Remover
              </Button>
            </div>
          ))}

          <div className="flex flex-wrap gap-[8px]">
            <Button
              type="button"
              variant="ghost"
              className="h-[44px] rounded-[4px] border border-input px-[12px] font-normal text-[color:var(--text-2)]"
              onClick={() => setConditions((current) => [...current, EMPTY_CONDITION])}
            >
              Adicionar condição
            </Button>
            <Button type="submit" className="h-[44px] px-[16px]" disabled={save.isPending}>
              {save.isPending ? 'Gravando…' : 'Gravar versão nova'}
            </Button>
          </div>
        </form>

        {saveMessage && (
          <p className={`${noteBase} mt-[8px]`} role="status">
            {saveMessage}
          </p>
        )}
        {saveError && (
          <div className="mt-[8px]">
            <p className={quietLine} role="alert">
              {saveError.message}
            </p>
            <p className={`${noteBase} m-0`}>{saveError.hint}</p>
          </div>
        )}
      </section>
    </>
  )
}
