import type { VariantResp } from '@/api/generated/types.gen'
import { displayProteinChange } from '@/lib/hgvs'

/** "c.123A>G (p.Arg41Gly)" -- the protein change alongside the genomic/cDNA
 * description, when known; how a variant is named in the Occurrences and
 * Unassociated Variants tables. Both halves prefer the harmonized variant:
 * variant_description already does (get_variant_description in
 * lib/models/variant.py), and pairing a harmonized c. with the paper's own
 * p. named two transcripts in one label ("NM_...:c.2152C>T (p.Arg648Ter)"
 * for a change harmonized to p.Arg718Ter). The paper's p. is the fallback
 * until harmonization gives one.
 *
 * Omitted when the two are the same string: variant_description falls back
 * to hgvs_p itself when no genomic/cDNA notation exists, which would
 * otherwise show "p.Arg41Gly (p.Arg41Gly)". displayProteinChange trims the
 * protein change to what fits inside the label's parentheses. */
export function VariantLabel({ variant }: { variant: VariantResp }) {
  const description = variant.variant_description
  const hgvsP = variant.harmonized_variant.value?.hgvs_p || variant.hgvs_p
  return (
    <>
      {description}
      {hgvsP && hgvsP !== description && (
        <span className="text-muted-foreground"> ({displayProteinChange(hgvsP)})</span>
      )}
    </>
  )
}
