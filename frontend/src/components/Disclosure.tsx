/** Bloco recolhível de um item só (substitui <details>/<summary>): Accordion
 * Radix com `collapsible`, alvo de 44 px e foco igual ao resto da tela. */
import type { ReactNode } from 'react'
import { ChevronRight } from 'lucide-react'
import { focusInset } from '../lib/classes'
import {
  Accordion,
  AccordionContent,
  AccordionHeader,
  AccordionItem,
  AccordionTrigger,
} from './ui/accordion'

export function Disclosure({
  label,
  className,
  children,
}: {
  label: ReactNode
  className?: string
  children: ReactNode
}) {
  return (
    <Accordion type="single" collapsible className={className}>
      <AccordionItem value="open">
        <AccordionHeader asChild>
          <div>
            <AccordionTrigger
              className={`group flex min-h-[44px] w-full cursor-pointer items-center gap-[6px] border-none bg-transparent p-0 text-left text-[calc(11.5px*var(--font-scale))] text-[color:var(--text-2)] lg:text-label ${focusInset}`}
            >
              <ChevronRight
                aria-hidden="true"
                className="size-[14px] shrink-0 text-muted-foreground transition-transform group-data-[state=open]:rotate-90"
              />
              {label}
            </AccordionTrigger>
          </div>
        </AccordionHeader>
        <AccordionContent>{children}</AccordionContent>
      </AccordionItem>
    </Accordion>
  )
}
