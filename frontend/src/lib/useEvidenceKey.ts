/* `m` over a field opens its evidence: the same popover its ⓘ button opens
 * (EvidencePopover), without aiming for the button. Pressing it again over the
 * same field closes the popover, and Esc closes it as usual.
 *
 * Which field is the nearest one around the pointer: from the element under
 * it, the first ancestor holding an evidence button decides. Exactly one
 * button there (a detail row, a table cell) is the field's own; several (the
 * pointer is on a row's padding, between fields) is no field, and nothing
 * opens. Keyed on the buttons' `data-evidence-popover` attribute, so every
 * field with an evidence popover gets the key without wiring of its own.
 */
import { useEffect } from 'react'
import { isTyping } from '@/components/ReviewParts'

export const EVIDENCE_KEY = 'm'

/** The evidence button of the field at (x, y), if the pointer is on one. */
export function evidenceButtonAt(x: number, y: number): HTMLElement | null {
  for (let node = document.elementFromPoint(x, y); node && node !== document.body; node = node.parentElement) {
    const buttons = node.querySelectorAll<HTMLElement>('[data-evidence-popover]')
    if (buttons.length === 1) return buttons[0]
    if (buttons.length > 1) return null
  }
  return null
}

/** Listens for EVIDENCE_KEY on the window for the life of the component. */
export function useEvidenceKey() {
  useEffect(() => {
    // Where the pointer last was; a key event carries no position of its own.
    let pointer: { x: number; y: number } | null = null
    const onMove = (event: PointerEvent) => {
      pointer = { x: event.clientX, y: event.clientY }
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== EVIDENCE_KEY || event.repeat) return
      if (event.metaKey || event.ctrlKey || event.altKey || isTyping(event.target) || !pointer) return
      const button = evidenceButtonAt(pointer.x, pointer.y)
      if (!button) return
      event.preventDefault()
      button.click()
    }
    window.addEventListener('pointermove', onMove, { passive: true })
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('keydown', onKey)
    }
  }, [])
}
