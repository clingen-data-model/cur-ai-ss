/* A text link out of the app, to a record on someone else's site (gnomAD,
 * ClinVar, the HPO browser): opens in a new tab, in the link blue, underlined
 * on hover. One definition, since these had drifted into two blues.
 *
 * Not for a link within the app (TanStack's <Link>), nor for the icon at the
 * end of a detail row (TRIGGER_CLASSNAME in EvidencePopover).
 */
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

export function OutLink({ href, className, children }: { href: string; className?: string; children: ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noreferrer" className={cn('text-link hover:underline', className)}>
      {children}
    </a>
  )
}
