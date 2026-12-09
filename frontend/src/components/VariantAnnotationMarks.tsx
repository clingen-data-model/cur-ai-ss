/* The marks that grade a looked-up annotation, shared by the Variant panel's
 * Annotations tab and the Occurrences table's variant hover card: an
 * in-silico score with its seqr colour range, a ClinVar call with NCBI's
 * colour, and ClinVar's review stars. Each legend is the mark's tooltip. */
import type { ReactNode } from 'react'
import { Star } from 'lucide-react'
import { Hint } from '@/components/Hint'
import { CLINVAR_CLASSES, CLINVAR_COLOUR_SOURCE, clinVarClass } from '@/lib/clinvarSignificance'
import { type BandTone, type PredictorName, predictorBand, predictorBands } from '@/lib/predictorBands'

/** A legend as tooltip content: every colour with what it stands for, the
 * current one in bold, and where the colours come from underneath. */
function Legend({
  items,
  current,
  note,
}: {
  items: readonly { key: string; dot: string; text: string }[]
  current: string
  note: ReactNode
}) {
  return (
    <span className="flex max-w-64 flex-col gap-1 py-0.5 text-left">
      {items.map((item) => (
        <span
          key={item.key}
          className={`flex items-center gap-2 tabular-nums ${item.key === current ? 'font-semibold' : ''}`}
        >
          {/* The outline keeps a dark dot readable on the dark tooltip. */}
          <span aria-hidden className={`size-2 shrink-0 rounded-full ring-1 ring-white/50 ${item.dot}`} />
          <span className={item.key === current ? '' : 'opacity-75'}>{item.text}</span>
        </span>
      ))}
      <span className="mt-0.5 opacity-75">{note}</span>
    </span>
  )
}

// seqr's six colours, lowest band to highest.
const BAND_DOT: Record<BandTone, string> = {
  'benign-strong': 'bg-green-600',
  benign: 'bg-lime-500',
  neutral: 'bg-slate-400',
  'pathogenic-low': 'bg-amber-400',
  pathogenic: 'bg-red-500',
  'pathogenic-strong': 'bg-red-800',
}

/** An in-silico score with the seqr range it falls in: the range in words,
 * so the grade does not rest on the dot's colour alone. */
export function PredictorScore({
  name,
  score,
  text,
  compact,
}: {
  name: PredictorName
  score?: number | null
  text: string | null
  /** Only the range beside the dot, for a narrow card. */
  compact?: boolean
}) {
  const band = predictorBand(name, score)
  if (text == null) return 'N/A'
  if (!band) return <span className="tabular-nums">{text}</span>
  return (
    <span className="inline-flex flex-wrap items-center justify-end gap-x-2">
      <Hint
        label={
          <Legend
            items={predictorBands(name).map((each) => ({
              key: each.tone,
              dot: BAND_DOT[each.tone],
              text: each.range.charAt(0).toUpperCase() + each.range.slice(1),
            }))}
            current={band.tone}
            note={band.source}
          />
        }
      >
        <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground" tabIndex={0}>
          {compact || band.label.startsWith('Below')
            ? compact
              ? band.range
              : band.label
            : `${band.label} (${band.range})`}
          <span aria-hidden className={`size-2 rounded-full ${BAND_DOT[band.tone]}`} />
        </span>
      </Hint>
      <span className="tabular-nums">{text}</span>
    </span>
  )
}

/** A ClinVar call with NCBI's colour for it; the legend is the tooltip. */
export function ClinVarSignificance({ significance }: { significance?: string | null }) {
  const current = clinVarClass(significance)
  if (!significance || !current) return 'N/A'
  return (
    <Hint
      label={
        <Legend
          items={CLINVAR_CLASSES.map((each) => ({ key: each.key, dot: each.dot, text: each.label }))}
          current={current.key}
          note={CLINVAR_COLOUR_SOURCE}
        />
      }
    >
      <span className="inline-flex items-center justify-end gap-1.5" tabIndex={0}>
        <span aria-hidden className={`size-2 shrink-0 rounded-full ${current.dot}`} />
        {significance}
      </span>
    </Hint>
  )
}

/** ClinVar's review status, out of its four stars. */
export function ReviewStars({ stars }: { stars: number }) {
  return (
    <span role="img" aria-label={`${stars} of 4 stars`} className="inline-flex items-center gap-0.5 align-middle">
      {[0, 1, 2, 3].map((i) => (
        <Star
          key={i}
          className={`size-3.5 ${i < stars ? 'fill-amber-400 text-amber-500' : 'text-muted-foreground/40'}`}
        />
      ))}
    </span>
  )
}

// AlphaMissense's own three classes and the score cutoffs its authors set
// for them (Cheng et al., Science 2023): not the ClinGen ranges the score's
// dot is graded against, which ask more of a score before it counts as
// evidence. A score of 0.75 is "likely pathogenic" here and indeterminate
// there, and both are right.
// The cutoffs of the class column in AlphaMissense's released predictions
// (below 0.34, above 0.564, ambiguous between), chosen for 90% precision on
// ClinVar; checked 2026-12-08 against the predictions' README on Zenodo
// (record 10813168) and EMBL-EBI's AlphaMissense course.
const ALPHAMISSENSE_CLASSES = [
  { key: 'likely_benign', label: 'Likely benign', range: 'below 0.34', dot: 'bg-green-600' },
  { key: 'ambiguous', label: 'Ambiguous', range: '0.34 to 0.564', dot: 'bg-slate-400' },
  { key: 'likely_pathogenic', label: 'Likely pathogenic', range: 'above 0.564', dot: 'bg-red-500' },
] as const

/** AlphaMissense's class with its colour; the tooltip gives the model's
 * own cutoffs and says why they differ from the score's ClinGen range. */
export function AlphaMissenseClass({ value }: { value?: string | null }) {
  if (!value) return 'N/A'
  const current = ALPHAMISSENSE_CLASSES.find((each) => each.key === value.toLowerCase())
  if (!current) return value
  return (
    <Hint
      label={
        <Legend
          items={ALPHAMISSENSE_CLASSES.map((each) => ({
            key: each.key,
            dot: each.dot,
            text: `${each.label}: ${each.range}`,
          }))}
          current={current.key}
          note="AlphaMissense’s own cutoffs (Cheng et al. 2023). The score’s range uses ClinGen’s stricter cutoffs, so the two can differ."
        />
      }
    >
      <span className="inline-flex items-center justify-end gap-1.5" tabIndex={0}>
        <span aria-hidden className={`size-2 shrink-0 rounded-full ${current.dot}`} />
        {current.label}
      </span>
    </Hint>
  )
}
