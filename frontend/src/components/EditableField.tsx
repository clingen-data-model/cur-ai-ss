/* Generic "label: editable value [evidence]" rows shared by the Patient,
 * Variant and Occurrence detail panels. Every edit goes through
 * usePendingEdit + HumanEditNoteDialog: a changed value doesn't save until
 * the curator explains why in the forced note dialog.
 */
import { useState } from 'react'
import type { ReactNode } from 'react'
import { Check, ExternalLink } from 'lucide-react'
import {
  EvidencePopover,
  TRIGGER_CLASSNAME,
  ViewEvidenceButton,
  type EvidenceLike,
} from '@/components/EvidencePopover'
import { Hint } from '@/components/Hint'
import { HumanEditNoteDialog } from '@/components/HumanEditNoteDialog'
import { usePendingEdit } from '@/hooks/usePendingEdit'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Input } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Command, CommandGroup, CommandItem, CommandList } from '@/components/ui/command'
import { pillColorFor } from '@/lib/pillColors'

const NONE_VALUE = '__none__'

/** The classes of a detail row, with the occurrence review's highlight of
 * the field in focus. */
export const FIELD_ROW_CLASSNAME =
  'py-1.5 border-b last:border-0 data-[review-active=true]:rounded data-[review-active=true]:-mx-2 data-[review-active=true]:px-2 data-[review-active=true]:bg-amber-50 data-[review-active=true]:ring-2 data-[review-active=true]:ring-amber-400 dark:data-[review-active=true]:bg-amber-950/30'

function FieldRow({
  label,
  evidence,
  noEvidence,
  children,
}: {
  label: string
  evidence?: EvidenceLike | null
  noEvidence?: boolean
  children: ReactNode
}) {
  // The two icons at the end of the row are the way to a field's evidence:
  // the popover, and the viewer. On the review page the viewer is beside
  // the row and the second icon narrows its highlight to this field. A row
  // whose value never has evidence (a looked-up annotation) leaves them out
  // rather than showing two disabled icons.
  return (
    // data-review-field: a stop for the occurrence review's j/k.
    <div
      data-review-field
      className={`flex items-center justify-between gap-3 ${FIELD_ROW_CLASSNAME}`}
    >
      <span className="text-sm text-muted-foreground shrink-0 w-44">{label}</span>
      <div className="flex items-center gap-1 flex-1 justify-end min-w-0">
        {children}
        {!noEvidence && (
          <>
            <EvidencePopover block={evidence} />
            <ViewEvidenceButton block={evidence} />
          </>
        )}
      </div>
    </div>
  )
}

/** A text input's draft of `value`. It follows `value` whenever the saved
 * value changes under the row: the same row showing another record (the
 * occurrence review reuses its Individual rows from one step to the next,
 * which left one individual's identifier and ages on the next) or a refetch
 * after an agent re-run. Typing changes only the draft. */
function useDraft<T>(value: T, show: (value: T) => string) {
  const [draft, setDraft] = useState(() => show(value))
  const [shown, setShown] = useState(value)
  if (!Object.is(value, shown)) {
    setShown(value)
    setDraft(show(value))
  }
  return [draft, setDraft] as const
}

export function EditableSelectRow({
  label,
  value,
  options,
  allowNone,
  evidence,
  onSave,
  isSaving,
}: {
  label: string
  value: string | null
  options: string[]
  allowNone?: boolean
  evidence?: EvidenceLike | null
  onSave: (value: string | null, note: string) => void
  isSaving?: boolean
}) {
  const pending = usePendingEdit<string | null>(onSave)
  return (
    <FieldRow label={label} evidence={evidence}>
      <Select value={value ?? NONE_VALUE} onValueChange={(v) => pending.propose(v === NONE_VALUE ? null : v)}>
        {/* Fixed width -- w-fit (the SelectTrigger default) sizes to
         * whichever option is currently selected, so every row in this panel
         * would resize independently as values change. A shared fixed width
         * keeps the whole column visually aligned instead. */}
        <SelectTrigger size="sm" className="h-7 text-xs w-60">
          {value === null ? '—' : <SelectValue />}
        </SelectTrigger>
        <SelectContent>
          {allowNone && <SelectItem value={NONE_VALUE}>—</SelectItem>}
          {options.map((o) => (
            <SelectItem key={o} value={o}>
              {o}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <HumanEditNoteDialog
        open={pending.isOpen}
        onOpenChange={(open) => {
          if (!open) pending.cancel()
        }}
        fieldLabel={label}
        defaultNote={evidence?.human_edit_note}
        isPending={isSaving}
        onConfirm={(note) => pending.confirm(note)}
        beforeValue={value ?? '—'}
        afterValue={pending.pendingValue ?? '—'}
      />
    </FieldRow>
  )
}

export function EditableSwitchRow({
  label,
  value,
  evidence,
  onSave,
  isSaving,
}: {
  label: string
  value: boolean
  evidence?: EvidenceLike | null
  onSave: (value: boolean, note: string) => void
  isSaving?: boolean
}) {
  const pending = usePendingEdit<boolean>(onSave)
  return (
    <FieldRow label={label} evidence={evidence}>
      <Switch checked={value} onCheckedChange={(v) => pending.propose(v)} />
      <HumanEditNoteDialog
        open={pending.isOpen}
        onOpenChange={(open) => {
          if (!open) pending.cancel()
        }}
        fieldLabel={label}
        defaultNote={evidence?.human_edit_note}
        isPending={isSaving}
        onConfirm={(note) => pending.confirm(note)}
        beforeValue={value ? 'Yes' : 'No'}
        afterValue={pending.pendingValue ? 'Yes' : 'No'}
      />
    </FieldRow>
  )
}

/** The input of an EditableTextRow with its note dialog, without the row:
 * for a layout that places the label and the evidence icons itself. */
export function EditableTextControl({
  label,
  value,
  evidence,
  onSave,
  isSaving,
  disabled,
  link,
  trailing,
  caption,
  inputClassName = '',
  grow,
}: {
  label: string
  value: string
  evidence?: EvidenceLike | null
  onSave: (value: string, note: string) => void
  isSaving?: boolean
  disabled?: boolean
  /** Where the value points outside the app, as an icon after the input: a
   * PMID to its PubMed page. Shown only while the saved value is non-empty. */
  link?: { href: string; label: string }
  /** A row-end control of the value's own, drawn between the input and the
   * evidence icons, for a row that draws its own link. */
  trailing?: ReactNode
  /** A line under the input: what the value is to be checked against. */
  caption?: ReactNode
  inputClassName?: string
  /** Take the row's spare width instead of the input's default. */
  grow?: boolean
}) {
  const [draft, setDraft] = useDraft(value, String)
  const pending = usePendingEdit<string>(onSave)

  const commit = () => {
    if (draft !== value) pending.propose(draft)
    else setDraft(value)
  }

  return (
    <>
      <div className={`flex min-w-0 flex-col items-end gap-0.5 ${grow ? 'flex-1' : ''}`}>
        <Input
          aria-label={label}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === 'Enter') e.currentTarget.blur()
          }}
          disabled={disabled}
          className={`h-7 text-xs ${inputClassName}`}
        />
        {caption}
      </div>
      {trailing}
      {link && value && (
        <Hint label={link.label}>
          <a href={link.href} target="_blank" rel="noreferrer" className={TRIGGER_CLASSNAME}>
            <ExternalLink className="size-3.5" />
          </a>
        </Hint>
      )}
      <HumanEditNoteDialog
        open={pending.isOpen}
        onOpenChange={(open) => {
          if (!open) {
            pending.cancel()
            setDraft(value)
          }
        }}
        fieldLabel={label}
        defaultNote={evidence?.human_edit_note}
        isPending={isSaving}
        onConfirm={(note) => pending.confirm(note)}
        beforeValue={value}
        afterValue={pending.pendingValue ?? ''}
      />
    </>
  )
}

/** A text value with a forced human-edit note, as a detail row. */
export function EditableTextRow(props: Parameters<typeof EditableTextControl>[0]) {
  return (
    <FieldRow label={props.label} evidence={props.evidence}>
      <EditableTextControl {...props} />
    </FieldRow>
  )
}

/** A decimal value (a LOD score) with a forced human-edit note, and null
 * allowed: clearing the box saves "no value". */
export function EditableNumberRow({
  label,
  value,
  evidence,
  onSave,
  isSaving,
}: {
  label: string
  value: number | null
  evidence?: EvidenceLike | null
  onSave: (value: number | null, note: string) => void
  isSaving?: boolean
}) {
  const show = (v: number | null) => (v == null ? '' : String(v))
  const [draft, setDraft] = useDraft(value, show)
  const pending = usePendingEdit<number | null>(onSave)

  const commit = () => {
    const trimmed = draft.trim()
    const parsed = trimmed === '' ? null : Number(trimmed)
    if (parsed !== null && Number.isNaN(parsed)) {
      setDraft(show(value))
      return
    }
    if (parsed !== value) pending.propose(parsed)
    else setDraft(show(value))
  }

  return (
    <FieldRow label={label} evidence={evidence}>
      <Input
        type="number"
        step="any"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') e.currentTarget.blur()
        }}
        placeholder="—"
        className="h-7 text-xs w-28"
      />
      <HumanEditNoteDialog
        open={pending.isOpen}
        onOpenChange={(open) => {
          if (!open) {
            pending.cancel()
            setDraft(show(value))
          }
        }}
        fieldLabel={label}
        defaultNote={evidence?.human_edit_note}
        isPending={isSaving}
        onConfirm={(note) => pending.confirm(note)}
        beforeValue={value == null ? '—' : String(value)}
        afterValue={pending.pendingValue == null ? '—' : String(pending.pendingValue)}
      />
    </FieldRow>
  )
}

/** A numeric value with a separate unit selector. Only the value requires a
 * curator note (matches lib/ui/paper/patients.py: changing the unit alone
 * saves immediately, since there's no `<field>_unit_human_edit_note`). */
export function EditableAgeRow({
  label,
  value,
  unit,
  unitOptions,
  evidence,
  onSaveValue,
  onSaveUnit,
  isSaving,
}: {
  label: string
  value: number | null
  unit: string | null
  unitOptions: string[]
  evidence?: EvidenceLike | null
  onSaveValue: (value: number | null, note: string) => void
  onSaveUnit: (unit: string | null) => void
  isSaving?: boolean
}) {
  const [draft, setDraft] = useDraft(value, (v) => (v != null ? String(v) : ''))
  const pending = usePendingEdit<number | null>(onSaveValue)

  const commit = () => {
    const trimmed = draft.trim()
    const parsed = trimmed === '' ? null : Number(trimmed)
    if (parsed !== null && Number.isNaN(parsed)) {
      setDraft(value != null ? String(value) : '')
      return
    }
    if (parsed !== value) pending.propose(parsed)
    else setDraft(value != null ? String(value) : '')
  }

  return (
    <FieldRow label={label} evidence={evidence}>
      <Input
        type="number"
        min={0}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') e.currentTarget.blur()
        }}
        className="h-7 text-xs w-16"
      />
      <Select value={unit ?? NONE_VALUE} onValueChange={(v) => onSaveUnit(v === NONE_VALUE ? null : v)}>
        <SelectTrigger size="sm" className="h-7 text-xs w-24">
          {unit === null ? '—' : <SelectValue />}
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={NONE_VALUE}>—</SelectItem>
          {unitOptions.map((o) => (
            <SelectItem key={o} value={o}>
              {o}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <HumanEditNoteDialog
        open={pending.isOpen}
        onOpenChange={(open) => {
          if (!open) {
            pending.cancel()
            setDraft(value != null ? String(value) : '')
          }
        }}
        fieldLabel={label}
        defaultNote={evidence?.human_edit_note}
        isPending={isSaving}
        onConfirm={(note) => pending.confirm(note)}
        beforeValue={value != null ? String(value) : '—'}
        afterValue={pending.pendingValue != null ? String(pending.pendingValue) : '—'}
      />
    </FieldRow>
  )
}

/** Text field that saves directly on blur, with no human-edit-note dialog --
 * for fields with no note capability on the backend (e.g. harmonized variant
 * fields, which carry one shared reasoning block and no per-field note). */
/** A capped multi-select with no note dialog -- for fields with no note
 * capability on the backend (e.g. Paper Types, which has no evidence column
 * or `*_human_edit_note` field, matching Streamlit's plain `st.pills`). Saves
 * on close if the selection changed. */
export function SimpleMultiSelectRow({
  label,
  value,
  options,
  max,
  onSave,
}: {
  label: string
  value: string[]
  options: string[]
  max: number
  onSave: (value: string[]) => void
}) {
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState<string[]>(value)

  const handleOpenChange = (next: boolean) => {
    if (next) {
      setDraft(value)
    } else {
      const changed = draft.length !== value.length || draft.some((v) => !value.includes(v))
      if (changed) onSave(draft)
    }
    setOpen(next)
  }

  const toggle = (option: string) => {
    setDraft((prev) => {
      if (prev.includes(option)) return prev.filter((o) => o !== option)
      if (prev.length >= max) return prev
      return [...prev, option]
    })
  }

  const atLimit = draft.length >= max

  return (
    <FieldRow label={label}>
      <Popover open={open} onOpenChange={handleOpenChange}>
        <PopoverTrigger className="flex flex-wrap justify-end gap-1 max-w-56 rounded p-0.5 hover:bg-muted cursor-pointer">
          {value.length === 0 ? (
            <span className="text-xs text-muted-foreground">Select...</span>
          ) : (
            value.map((v) => (
              <Badge key={v} className={pillColorFor(v)} variant="outline">
                {v}
              </Badge>
            ))
          )}
        </PopoverTrigger>
        <PopoverContent className="w-72 p-0" align="end">
          <Command>
            <p className="px-2 pt-2 text-xs text-muted-foreground">
              {atLimit ? `Maximum of ${max} selected` : `Select up to ${max}`}
            </p>
            <CommandList>
              <CommandGroup>
                {options.map((option) => {
                  const selected = draft.includes(option)
                  return (
                    <CommandItem
                      key={option}
                      value={option}
                      disabled={atLimit && !selected}
                      onSelect={() => toggle(option)}
                    >
                      {option}
                      {selected && <Check className="ml-auto size-4" />}
                    </CommandItem>
                  )
                })}
              </CommandGroup>
            </CommandList>
          </Command>
        </PopoverContent>
      </Popover>
    </FieldRow>
  )
}

export function ReadOnlyRow({
  label,
  value,
  evidence,
  noEvidence,
  wrap,
}: {
  label: string
  value: ReactNode
  evidence?: EvidenceLike | null
  /** The value is looked up, not extracted: no evidence icons at all. */
  noEvidence?: boolean
  /** Show the whole value on as many lines as it takes, instead of cutting
   * it to one short line: for identifiers, which are read to the last
   * character. */
  wrap?: boolean
}) {
  return (
    <FieldRow label={label} evidence={evidence} noEvidence={noEvidence}>
      <span className={wrap ? 'text-sm text-right min-w-0 wrap-anywhere' : 'text-sm text-right truncate max-w-64'}>
        {value}
      </span>
    </FieldRow>
  )
}
