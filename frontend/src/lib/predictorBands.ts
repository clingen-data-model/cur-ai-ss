/* Where an in-silico score falls among seqr's colour ranges, so the Variant
 * panel grades a score the way curators already read it in seqr.
 *
 * The cut points are seqr's (ORDERED_PREDICTOR_FIELDS in
 * ui/shared/utils/constants.js, broadinstitute/seqr master, read 2026-12-08).
 * Five cut points make six bands, lowest to highest: seqr colours them
 * green, olive, grey, yellow, red, dark red. An undefined cut point leaves
 * that end open, and a band with no cut point on either side does not exist
 * (SpliceAI has only grey, yellow and red). The rule is seqr's
 * thresholdPredictionFieldValue: a score is in band i when it is at least
 * cut point i-1 and below cut point i.
 *
 * seqr has no such ranges for population frequencies. Its one flag there is
 * "low cov.", for a variant seen in gnomAD whose allele number is under half
 * of the callset's maximum; see isLowCoverage.
 */

type Cuts = [number | undefined, number | undefined, number | undefined, number | undefined, number | undefined]

export type PredictorName = 'revel' | 'alphamissense' | 'spliceai'

interface Predictor {
  cuts: Cuts
  /** What seqr cites for the cut points. */
  source: string
}

const PREDICTORS: Record<PredictorName, Predictor> = {
  revel: {
    cuts: [0.0161, 0.291, 0.644, 0.773, 0.932],
    source: '2022 ClinGen recommendations (PMID 36413997)',
  },
  alphamissense: {
    cuts: [0.071, 0.17, 0.792, 0.906, 0.99],
    source: '2025 ClinGen SVI recommendations (PMID 40084623)',
  },
  spliceai: {
    cuts: [undefined, undefined, 0.5, 0.8, undefined],
    source: "seqr's SpliceAI ranges",
  },
}

/** Lowest band to highest, in seqr's colour order. */
export const BAND_TONES = ['benign-strong', 'benign', 'neutral', 'pathogenic-low', 'pathogenic', 'pathogenic-strong'] as const
export type BandTone = (typeof BAND_TONES)[number]

export interface PredictorBand {
  tone: BandTone
  /** "Pathogenic range", "Benign range", "Indeterminate" or "Below 0.5". */
  label: string
  /** The band's bounds as text: "0.773 to 0.932", "0.932 and above". */
  range: string
  source: string
}

function rangeText(low: number | undefined, high: number | undefined): string {
  if (low === undefined) return `below ${high}`
  if (high === undefined) return `${low} and above`
  return `${low} to ${high}`
}

function bandAt(name: PredictorName, index: number): PredictorBand | null {
  const { cuts, source } = PREDICTORS[name]
  const low = cuts[index - 1]
  const high = cuts[index]
  if (low === undefined && high === undefined) return null
  let label = 'Indeterminate'
  if (index < 2) label = 'Benign range'
  else if (index > 2) label = 'Pathogenic range'
  // A predictor with no benign bands calls nothing benign: its lowest band
  // is only "not above the first cut point".
  else if (low === undefined) label = `Below ${high}`
  return { tone: BAND_TONES[index], label, range: rangeText(low, high), source }
}

/** Every band the predictor has, lowest to highest: the legend. */
export function predictorBands(name: PredictorName): PredictorBand[] {
  return BAND_TONES.map((_, index) => bandAt(name, index)).filter((band) => band !== null)
}

/** The band `score` falls in, or null when there is no score. */
export function predictorBand(name: PredictorName, score: number | null | undefined): PredictorBand | null {
  if (score == null || Number.isNaN(score)) return null
  const { cuts } = PREDICTORS[name]
  const index = BAND_TONES.findIndex((_, i) => {
    const low = cuts[i - 1]
    const high = cuts[i]
    if (low === undefined && high === undefined) return false
    return (low === undefined || score >= low) && (high === undefined || score < high)
  })
  return index < 0 ? null : bandAt(name, index)
}

// gnomAD v4.1: 730,947 exomes and 76,215 genomes (seqr's maxAN for each),
// two alleles a sample. The panel's allele counts are the joint ones.
const GNOMAD_JOINT_MAX_AN = (730947 + 76215) * 2

/** seqr's "low cov." rule on the joint callset: the variant was seen, and
 * fewer than half of gnomAD's samples were called at its site. */
export function isLowCoverage(ac: number | null | undefined, an: number | null | undefined): boolean {
  return Boolean(ac) && an != null && an < GNOMAD_JOINT_MAX_AN / 2
}
