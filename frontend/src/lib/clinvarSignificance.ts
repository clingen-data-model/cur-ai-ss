/* The colour NCBI gives a ClinVar clinical significance, so the Variant
 * panel marks a ClinVar call the way NCBI's own browsers draw it.
 *
 * Source: NCBI Sequence Viewer, Graphical View Legend, "Rendering for
 * ClinVar tracks" (https://www.ncbi.nlm.nih.gov/tools/sviewer/legends/,
 * read 2026-12-08). The legend names six classes; it does not say how a
 * combined call is drawn, so "Pathogenic/Likely pathogenic" and
 * "Benign/Likely benign" take the colour of their first, stronger term, and
 * conflicting classifications fall under "other".
 */
export const CLINVAR_CLASSES = [
  { key: 'pathogenic', label: 'Pathogenic / Established risk allele', dot: 'bg-fuchsia-800' },
  { key: 'likely-pathogenic', label: 'Likely pathogenic / Likely risk allele', dot: 'bg-pink-400' },
  { key: 'benign', label: 'Benign', dot: 'bg-green-800' },
  { key: 'likely-benign', label: 'Likely benign', dot: 'bg-green-500' },
  { key: 'drug-response', label: 'Drug response', dot: 'bg-blue-500' },
  { key: 'other', label: 'Uncertain significance / Not provided / Other', dot: 'bg-gray-500' },
] as const

export type ClinVarClass = (typeof CLINVAR_CLASSES)[number]

export const CLINVAR_COLOUR_SOURCE = 'Colours: NCBI Sequence Viewer legend, ClinVar tracks'

/** The NCBI class of a ClinVar significance string, or null without one. */
export function clinVarClass(significance: string | null | undefined): ClinVarClass | null {
  if (!significance) return null
  const text = significance.toLowerCase()
  const pick = (key: ClinVarClass['key']) => CLINVAR_CLASSES.find((each) => each.key === key) ?? null
  if (text.includes('conflicting')) return pick('other')
  // The first term of the call decides: "pathogenic/likely pathogenic"
  // starts with "pathogenic", "likely pathogenic" does not.
  if (text.startsWith('pathogenic') || text.startsWith('established risk')) return pick('pathogenic')
  if (text.startsWith('likely pathogenic') || text.startsWith('likely risk')) return pick('likely-pathogenic')
  if (text.startsWith('benign')) return pick('benign')
  if (text.startsWith('likely benign')) return pick('likely-benign')
  if (text.startsWith('drug response')) return pick('drug-response')
  return pick('other')
}
