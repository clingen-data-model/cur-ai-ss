/* Small "at a glance" annotation snippet for the Occurrences table's
 * Variant column hover card -- ClinVar/gnomAD/gnomAD-style id, in the spirit
 * of the pptx curation export's variant summary (lib/misc/curation/summary.py). */
import type { VariantResp } from '@/api/generated/types.gen'
import { gnomadUrl, clinGenUrl, clinVarRecordUrl, isCaid } from '@/lib/variantLinks'
import { formatGnomadPopulation } from '@/lib/gnomadPopulations'
import { formatSpliceAI } from '@/lib/spliceai'
import { formatAf } from '@/lib/alleleFrequency'
import { ClinVarSignificance, PredictorScore, ReviewStars } from '@/components/VariantAnnotationMarks'

export function VariantHoverCardContent({ variant }: { variant: VariantResp }) {
  const harmonized = variant.harmonized_variant.value
  const annotated = variant.annotated_variant
  const gnomadCoords = harmonized?.gnomad_style_coordinates
  const caid = [harmonized?.caid, variant.caid].find(isCaid)

  const popmaxAf = formatAf(annotated?.gnomad_popmax_af)
  const topLevelAf = formatAf(annotated?.gnomad_top_level_af)
  const spliceAi = formatSpliceAI(annotated?.spliceai)
  const clinVarSummary = annotated?.pathogenicity && (
    <span className="inline-flex items-center justify-end gap-1.5">
      <ClinVarSignificance significance={annotated.pathogenicity} />
      {annotated.stars != null && <ReviewStars stars={annotated.stars} />}
    </span>
  )

  return (
    <div className="space-y-1.5">
      <p className="font-semibold truncate">{variant.variant_description}</p>

      {(gnomadCoords || caid) && (
        <div className="flex items-center justify-between gap-2">
          {gnomadCoords && (
            <a
              href={gnomadUrl(gnomadCoords)}
              target="_blank"
              rel="noreferrer"
              className="truncate font-mono text-xs text-primary hover:underline"
            >
              {gnomadCoords}
            </a>
          )}
          {caid && (
            <a
              href={clinGenUrl(caid)}
              target="_blank"
              rel="noreferrer"
              className="shrink-0 font-mono text-xs text-primary hover:underline"
            >
              {caid}
            </a>
          )}
        </div>
      )}

      <dl className="grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 text-xs">
        <dt className="text-muted-foreground">ClinVar</dt>
        <dd className="text-right truncate">
          {annotated?.pathogenicity && annotated.clinvar_variation_id ? (
            <a
              href={clinVarRecordUrl(annotated.clinvar_variation_id)}
              target="_blank"
              rel="noreferrer"
              className="text-primary hover:underline"
            >
              {clinVarSummary}
            </a>
          ) : annotated?.pathogenicity
            ? clinVarSummary
            : caid
              ? 'Not in ClinVar'
              : 'N/A'}
        </dd>

        <dt className="text-muted-foreground">gnomAD</dt>
        <dd className="text-right truncate">
          {popmaxAf
            ? `${popmaxAf}${
                annotated?.gnomad_popmax_population
                  ? ` — ${formatGnomadPopulation(annotated.gnomad_popmax_population)}`
                  : ''
              }`
            : (topLevelAf ?? 'Not found')}
        </dd>

        {annotated?.revel != null && (
          <>
            <dt className="text-muted-foreground">REVEL</dt>
            <dd className="text-right">
              <PredictorScore name="revel" score={annotated.revel} text={annotated.revel.toFixed(3)} compact />
            </dd>
          </>
        )}

        {spliceAi && (
          <>
            <dt className="text-muted-foreground">SpliceAI</dt>
            <dd className="text-right">
              <PredictorScore name="spliceai" score={annotated?.spliceai?.max_score} text={spliceAi} compact />
            </dd>
          </>
        )}
      </dl>
    </div>
  )
}
