/** Marcador discreto de "IV sensível ao forward" (F11.1, ADR-061).
 *
 * Asterisco depois do número, sem cor nem pill (docs/direcao.md). Não é
 * interativo: o alvo de toque é a linha que o contém; o texto de ajuda mora na
 * linha "Sensibilidade da IV ao forward" e na flag. `sr-only` diz o mesmo à
 * leitura de tela, nos dois perfis.
 */
import { useCopy } from '../lib/presentation'

export const IV_FORWARD_SENSITIVE = 'iv_forward_sensitive'

export function isIvForwardSensitive(flags: readonly string[] | undefined): boolean {
  return flags?.includes(IV_FORWARD_SENSITIVE) ?? false
}

export function IvForwardMark({ flags }: { flags: readonly string[] | undefined }) {
  const copy = useCopy('iv_forward_sens', 'mark')
  if (!isIvForwardSensitive(flags)) return null
  return (
    <>
      <span aria-hidden="true" className="ml-[1px]">*</span>
      <span className="sr-only"> ({copy.label})</span>
    </>
  )
}
