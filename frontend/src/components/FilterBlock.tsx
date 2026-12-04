/** F19.14 — bloco de filtros salvos na tela Hoje.
 *
 * Lê `/api/filters` (versões ativas) e, para cada filtro, o primeiro item de
 * `/api/filters/{id}/matches` só para conhecer `meta.total` (o acerto da
 * sessão vem do servidor; a tela não recalcula nem ranqueia nada). O bloco da
 * "Manhã" (F18.9) fica para um pacote futuro — decisão registrada em
 * `docs/decisoes.md`.
 */
import { Link } from '@tanstack/react-router'
import { useQueries, useQuery } from '@tanstack/react-query'
import { fetchFilterMatches, fetchFilters, type FilterView } from '../lib/api'
import { blockCount, blockTitle, focusInset, noteBase, num } from '../lib/classes'

function FilterLine({
  filter,
  matched,
  loading,
}: {
  filter: FilterView
  matched: number | null
  loading: boolean
}) {
  return (
    <li className="flex min-h-[44px] flex-wrap items-center gap-x-[8px] gap-y-[2px] border-b border-border py-[6px]">
      <span className="text-[calc(12.5px*var(--font-scale))]">{filter.name}</span>
      <span className={`${num} text-[calc(11px*var(--font-scale))]`}>v{filter.version}</span>
      <span className="text-[calc(11px*var(--font-scale))] text-muted-foreground">
        {filter.level === 'series' ? 'série' : 'papel'}
      </span>
      <span className={`${num} ml-auto text-[calc(12px*var(--font-scale))]`}>
        {loading ? '…' : matched == null ? '—' : `${matched} acerto(s)`}
      </span>
    </li>
  )
}

export function FilterBlock() {
  const filters = useQuery({
    queryKey: ['filters', false],
    queryFn: ({ signal }) => fetchFilters({ signal }),
  })

  const active = filters.data?.data.filters ?? []

  const matches = useQueries({
    queries: active.map((filter) => ({
      queryKey: ['filter-matches', filter.id, 0, 1],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        fetchFilterMatches(filter.id, { maxRows: 1, signal }),
    })),
  })

  if (filters.isLoading) return null

  const session = matches.find((item) => item.data)?.data?.as_of_session ?? null
  const unavailable = filters.isError

  return (
    <section className="mb-[16px] min-w-0 max-w-full" aria-label="Filtros salvos">
      <div className="flex flex-wrap items-center justify-between gap-[8px]">
        <h2 className={`${blockTitle} mt-[24px]`}>
          Filtros salvos
          <span className={blockCount}>{active.length} ativo(s)</span>
          {session && (
            <span className="ml-[8px] font-mono text-[calc(11px*var(--font-scale))] font-normal text-muted-foreground">
              acertos da sessão {session.split('-').reverse().join('/')}
            </span>
          )}
        </h2>
        <Link
          to="/filtros"
          className={`inline-flex min-h-[44px] min-w-[44px] items-center text-[calc(12px*var(--font-scale))] text-primary underline underline-offset-2 ${focusInset}`}
        >
          Gerenciar filtros
        </Link>
      </div>

      {unavailable && (
        <p className={`${noteBase} m-0`} role="status">
          Filtros salvos indisponíveis agora; a tela Hoje segue com o restante.
        </p>
      )}

      {!unavailable && active.length === 0 && (
        <p className={`${noteBase} m-0`}>
          Nenhum filtro salvo. Crie um na tela Filtros — a condição é sua, o número vem da API.
        </p>
      )}

      {active.length > 0 && (
        <ul className="m-0 list-none p-0">
          {active.map((filter, index) => (
            <FilterLine
              key={filter.id}
              filter={filter}
              matched={matches[index]?.data?.meta?.total ?? null}
              loading={matches[index]?.isLoading ?? false}
            />
          ))}
        </ul>
      )}

      <p className={`${noteBase} mb-0 mt-[6px]`}>
        Contagem de linhas que satisfazem a definição na sessão; não é taxa de acerto, nota ou
        recomendação.
      </p>
    </section>
  )
}
