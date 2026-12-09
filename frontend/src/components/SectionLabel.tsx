/* The small uppercase heading over a group inside a panel or a list: "ClinVar"
 * over its rows, a family over its review steps. */
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

/** For a heading that is not a plain paragraph (a grid's header row). */
export const SECTION_LABEL_CLASSNAME = 'text-xs font-semibold uppercase tracking-wide text-muted-foreground'

export function SectionLabel({ className, children }: { className?: string; children: ReactNode }) {
  return <p className={cn(SECTION_LABEL_CLASSNAME, className)}>{children}</p>
}
