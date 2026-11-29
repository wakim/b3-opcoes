/** Ficha de métrica em modal: verbete do glossário + o número do dia.
 *
 * Fonte única `/api/glossary/{key}` (staleTime 1 h). Diálogo centralizado com
 * foco no fechar, Escape, clique no backdrop e trap de Tab. Não importa
 * `lib/ui.tsx` (dono paralelo).
 */
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { apiGet, type GlossaryDetail } from '../lib/api'
import {
  glossaryModalBody,
  glossaryModalDetail,
  glossaryModalLabel,
  glossaryModalMetric,
  inlineLink,
  num,
} from '../lib/classes'
import { useCopy } from '../lib/presentation'
import { glossaryKey, presentationKeyForField, type ModalTarget } from './metricKeys'
import { ErrorState } from './State'
import { InlineMd } from './InlineMd'
import { Dialog } from './Dialog'

/** `**O que é** — texto` → `texto`, parando no próximo rótulo em negrito. */
function section(md: string, name: string): string {
  const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const match = md.match(new RegExp(`\\*\\*${escaped}\\*\\*\\s*—\\s*([\\s\\S]*?)(?=\\n\\s*\\*\\*|\\s*$)`))
  return match?.[1].trim() ?? ''
}

/** Todos os parágrafos `**Rótulo** — texto` do verbete, na ordem (ficha de convenções). */
function allSections(md: string): { title: string; text: string }[] {
  return [...md.matchAll(/^\*\*([^*]+)\*\*\s*—\s*([\s\S]*?)(?=\n\s*\n\*\*|\s*$)/gm)].map((m) => ({
    title: m[1].trim(),
    text: m[2].trim(),
  }))
}

function Block({ title, text }: { title: string; text: string }) {
  if (!text) return null
  return (
    <div className={`${glossaryModalBody} grid gap-1`}>
      <div className={`${glossaryModalLabel} text-muted-foreground`}>{title}</div>
      <p className={glossaryModalBody}>
        <InlineMd text={text} codeClassName={glossaryModalDetail} />
      </p>
    </div>
  )
}

/** Ficha de convenções: destino do atalho "Comparar com outros sites". */
const CONVENTIONS_KEY = 'convencoes-e-comparacao-com-outros-sites'

export function MetricModal({
  target,
  onClose,
}: {
  target: ModalTarget | null
  onClose: () => void
}) {
  // Atalho para a ficha de convenções no mesmo modal; volta ao trocar de métrica.
  const [conventionsFor, setConventionsFor] = useState<ModalTarget | null>(null)
  const showConventions = target !== null && conventionsFor === target
  const ownKey = target ? glossaryKey(target.field) : null
  const key = showConventions ? CONVENTIONS_KEY : ownKey
  // O slug é sempre de `metricKeys.ts`; a chave semântica só decide texto.
  const semantic = target ? (target.term ?? presentationKeyForField(target.field)) : null
  const copy = useCopy(semantic ?? 'metric.generic', target?.variant ?? undefined, target?.params)
  // Com chave semântica, o rótulo resolvido vence o texto legado da superfície.
  const title = semantic ? copy.label : (target?.label ?? copy.label)
  const help = semantic ? copy.help : undefined
  const eyebrow = useCopy('glossary', 'eyebrow').label
  const loadingLabel = useCopy('glossary', 'loading').label
  const errorLabel = useCopy('glossary', 'error').label
  const missingLabel = useCopy('glossary', 'missing').label
  const panelLabel = useCopy('glossary', 'panel_label').label
  const whatLabel = useCopy('glossary', 'what').label
  const mistakeLabel = useCopy('glossary', 'mistake').label
  const conventionLabel = useCopy('glossary', 'convention').label
  const compareLabel = useCopy('glossary', 'compare').label
  const backLabel = useCopy('glossary', 'back').label
  const entry = useQuery({
    queryKey: ['glossary', key],
    queryFn: ({ signal }) => apiGet<GlossaryDetail>(`/api/glossary/${key}`, signal),
    enabled: Boolean(key),
    staleTime: 3_600_000,
    retry: 1,
  })
  const body = entry.data?.data.body_md ?? ''
  const definition = section(body, 'O que é')
  const mistake = section(body, 'Erro comum')
  const convention = showConventions ? '' : section(body, 'Convenção')
  const hasConventionLink = Boolean(convention) && ownKey !== CONVENTIONS_KEY
  const source = entry.data?.data.title
  const sourceCopy = useCopy('glossary', 'source', { title: source ?? '' })

  return (
    <Dialog
      open={Boolean(target)}
      title={title}
      eyebrow={eyebrow}
      description={source && (source !== title || showConventions) ? sourceCopy.label : undefined}
      onClose={onClose}
      initialFocus="close"
      size="wide"
      typography="glossary"
    >
      {target && (
        <div className="grid gap-4">
          <div className="grid gap-1 rounded-[6px] border border-border bg-muted/30 p-4">
            <span className={`${glossaryModalLabel} text-muted-foreground`}>{panelLabel}</span>
            <span className={`${num} ${glossaryModalMetric}`}>{target.value}</span>
            {help && <span className={`${glossaryModalLabel} text-muted-foreground`}>{help}</span>}
          </div>
          {entry.isError && <ErrorState error={entry.error} title={errorLabel} />}
          {entry.isLoading && <p className={`${glossaryModalLabel} text-muted-foreground`}>{loadingLabel}</p>}
          {showConventions ? (
            allSections(body).map((item) => <Block key={item.title} title={item.title} text={item.text} />)
          ) : (
            <>
              <Block title={whatLabel} text={definition} />
              <Block title={mistakeLabel} text={mistake} />
            </>
          )}
          <Block title={conventionLabel} text={convention} />
          {hasConventionLink && (
            <button type="button" className={inlineLink} onClick={() => setConventionsFor(target)}>
              {compareLabel}
            </button>
          )}
          {showConventions && (
            <button type="button" className={inlineLink} onClick={() => setConventionsFor(null)}>
              {backLabel}
            </button>
          )}
          {!key && (
            <p className={`${glossaryModalLabel} text-muted-foreground`}>
              {missingLabel}
            </p>
          )}
        </div>
      )}
    </Dialog>
  )
}
