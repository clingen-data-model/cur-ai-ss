/* lib/models/variant.py's VariantType isn't exposed as an enum in the OpenAPI
 * schema (VariantResp.variant_type is a plain string), so its options are
 * mirrored here by hand. */
export const VARIANT_TYPE_OPTIONS = [
  'Missense',
  'Frameshift',
  'Stop Gained',
  'Stop Lost',
  'Splice Donor',
  'Splice Acceptor',
  'Splice Region',
  'Start Lost',
  'Inframe Deletion',
  'Frameshift Deletion',
  'Inframe Insertion',
  'Frameshift Insertion',
  'Structural',
  'Synonymous',
  'Intron',
  "5' UTR",
  "3' UTR",
  'Non-Coding',
  'Unknown',
]

/* The Sequence Ontology terms VEP may give a variant of each type. The type
 * is the extraction agent's reading of the paper; VEP's consequence is
 * computed from the harmonized allele on its transcript. Where none of VEP's
 * terms is one the type allows, one of the two is wrong, or the harmonized
 * allele is not the paper's variant: the validation set's IFT140
 * c.2767_2768+2del was typed a frameshift deletion, and VEP calls it a splice
 * donor variant, since the deletion removes the donor site.
 *
 * The match is on any term, so a missense at an exon's last base that the
 * paper calls a splice variant ("missense_variant, splice_region_variant")
 * agrees with either type. Structural and Unknown are not compared. Run over
 * a local database of 412 annotated variants, 17 differed (4%), each worth a
 * curator's look. */
const CONSEQUENCES_OF_TYPE: Record<string, string[]> = {
  Missense: ['missense_variant'],
  Frameshift: ['frameshift_variant'],
  'Frameshift Deletion': ['frameshift_variant'],
  'Frameshift Insertion': ['frameshift_variant'],
  'Stop Gained': ['stop_gained'],
  'Stop Lost': ['stop_lost'],
  'Start Lost': ['start_lost'],
  'Splice Donor': ['splice_donor_variant'],
  'Splice Acceptor': ['splice_acceptor_variant'],
  'Splice Region': [
    'splice_region_variant',
    'splice_donor_5th_base_variant',
    'splice_donor_region_variant',
    'splice_polypyrimidine_tract_variant',
  ],
  'Inframe Deletion': ['inframe_deletion'],
  'Inframe Insertion': ['inframe_insertion'],
  Synonymous: ['synonymous_variant', 'stop_retained_variant', 'start_retained_variant'],
  Intron: ['intron_variant'],
  "5' UTR": ['5_prime_UTR_variant'],
  "3' UTR": ['3_prime_UTR_variant'],
  'Non-Coding': [
    'non_coding_transcript_exon_variant',
    'non_coding_transcript_variant',
    'upstream_gene_variant',
    'downstream_gene_variant',
    'intergenic_variant',
    'regulatory_region_variant',
  ],
}

/** Whether VEP's consequence for the harmonized allele is one the extracted
 * variant type does not allow. False when there is nothing to compare: no
 * consequence yet, or a type VEP has no term for. */
export function typeDiffersFromConsequence(
  variantType: string | null | undefined,
  vepConsequence: string | null | undefined,
): boolean {
  const allowed = variantType ? CONSEQUENCES_OF_TYPE[variantType] : undefined
  if (!allowed || !vepConsequence) return false
  const terms = vepConsequence.split(/[,&]/).map((term) => term.trim()).filter(Boolean)
  return terms.length > 0 && !terms.some((term) => allowed.includes(term))
}
