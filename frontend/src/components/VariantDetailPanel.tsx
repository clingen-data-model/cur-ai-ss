/* Every field of one variant, in three tabs:
 * - Identity: each identifier as the paper printed it (read-only, with its
 *   evidence) beside its harmonized form (editable, each edit with a forced
 *   note), and a mark where the two differ. The six harmonized fields share
 *   one reasoning block (harmonization gives one basis for the variant), and
 *   each row adds its own field's edit to it: who, when and the note. The
 *   paper's accessions and build, which harmonization has no form of, follow,
 *   the empty ones folded into one line
 * - Properties: editable, each with its own evidence + human-edit-note
 * - Annotations: read-only ClinVar/gnomAD/in-silico display, looked up
 *   rather than extracted, so no evidence icons. In-silico scores are graded
 *   against seqr's colour ranges (lib/predictorBands.ts)
 */
import { SECTION_LABEL_CLASSNAME, SectionLabel } from '@/components/SectionLabel'
import { OutLink } from '@/components/OutLink'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { ChevronRight, ExternalLink as ExternalLinkIcon, TriangleAlert } from 'lucide-react'
import { updateVariantPapersPaperIdVariantsVariantIdPatch } from '@/api/generated'
import type { HarmonizedVariantUpdate, VariantResp, VariantUpdateRequest } from '@/api/generated/types.gen'
import {
  EditableSelectRow,
  EditableSwitchRow,
  ReadOnlyRow,
  EditableTextControl,
  FIELD_ROW_CLASSNAME,
} from '@/components/EditableField'
import {
  EvidencePopover,
  TRIGGER_CLASSNAME,
  ViewEvidenceButton,
  type EvidenceLike,
} from '@/components/EvidencePopover'
import { Hint } from '@/components/Hint'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { VariantLabel } from '@/components/VariantLabel'
import { ScopedRerunButton } from '@/components/ScopedRerunButton'
import { VARIANT_TYPE_OPTIONS, typeDiffersFromConsequence } from '@/lib/variantType'
import {
  type ExternalLink,
  clinGenUrl,
  clinVarLinks,
  dbSnpUrl,
  gnomadUrl,
  inSilicoLinks,
  isCaid,
  isRsid,
  populationLinks,
} from '@/lib/variantLinks'
import { formatGnomadPopulation } from '@/lib/gnomadPopulations'
import { formatAf, formatOneIn } from '@/lib/alleleFrequency'
import { differsFromPaper } from '@/lib/variantCompare'
import { formatSpliceAI } from '@/lib/spliceai'
import { harmonizationWarning } from '@/lib/harmonization'
import { apiErrorMessage } from '@/lib/apiError'
import { isLowCoverage } from '@/lib/predictorBands'
import { AlphaMissenseClass, ClinVarSignificance, PredictorScore, ReviewStars } from '@/components/VariantAnnotationMarks'

// Wide enough for a full HGVS g. ("NC_000002.12:g.108929288C>T"), in a
// monospaced face: identifiers are compared character by character.
const IDENTIFIER_INPUT = 'w-full font-mono'

function formatAlleleCounts(ac?: number | null, an?: number | null): string {
  if (ac == null || an == null) return 'N/A'
  return `${ac.toLocaleString()} / ${an.toLocaleString()}`
}

/** An Annotations section heading, with links to the sources its values came
 * from on the right. */
function AnnotationSection({ title, links, first }: { title: string; links: ExternalLink[]; first?: boolean }) {
  return (
    <div className={`flex items-baseline justify-between gap-2 mb-1 ${first ? 'mt-1' : 'mt-3'}`}>
      <SectionLabel>{title}</SectionLabel>
      {links.length > 0 && (
        <div className="flex flex-wrap justify-end gap-x-3 gap-y-0.5">
          {links.map((link) => (
            <OutLink key={link.label} href={link.href} className="text-xs">
              {link.label}
            </OutLink>
          ))}
        </div>
      )}
    </div>
  )
}

/** "likely_pathogenic" as "Likely pathogenic": the looked-up vocabularies
 * arrive in snake case, several terms joined by "&". */
function humanize(term: string | null | undefined): string | null {
  if (!term) return null
  const words = term.replace(/term.replaceAll('&', ', ').replaceAll('_', ' ')/g, ', ').replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

/** A harmonized identifier's record on its own database, as a row-end icon.
 * Without a record it holds the icon's place, so the inputs stay in line. */
function RecordLink({ href, label }: { href?: string | null; label: string }) {
  if (!href) return <span aria-hidden className="size-6 shrink-0" />
  return (
    <Hint label={label}>
      <a href={href} target="_blank" rel="noreferrer" aria-label={label} className={`${TRIGGER_CLASSNAME} shrink-0`}>
        <ExternalLinkIcon className="size-3.5" />
      </a>
    </Hint>
  )
}

// The Identity tab's columns: label, the paper's value, the harmonized one.
// Side by side where the panel has the width; stacked, each under a small
// caption, in a narrow pane (the occurrence review).
const IDENTITY_GRID = 'grid gap-x-6 gap-y-1 @3xl:grid-cols-[9rem_minmax(0,1fr)_minmax(0,1.25fr)] @3xl:items-center'

/** One identifier as the paper printed it beside what harmonization made of
 * it, with a mark where the two do not say the same thing. One stop for the
 * occurrence review's j/k; the paper's View in PDF comes first in the row,
 * so that is what the review highlights. */
function IdentityRow({
  label,
  paper,
  harmonized,
  differs,
}: {
  label: string
  paper: EvidenceLike & { value?: string | null }
  /** The harmonized cell, or nothing for a field harmonization has no form of. */
  harmonized?: ReactNode
  differs?: boolean
}) {
  return (
    <div data-review-field className={`${IDENTITY_GRID} ${FIELD_ROW_CLASSNAME}`}>
      <span className="text-sm text-muted-foreground">{label}</span>
      <div className="flex min-w-0 items-center gap-1">
        <span className="w-20 shrink-0 text-xs text-muted-foreground @3xl:hidden">Paper</span>
        <span
          className={`min-w-0 flex-1 text-sm wrap-anywhere ${paper.value ? 'font-mono text-xs' : 'text-muted-foreground'}`}
        >
          {paper.value || 'Not given'}
        </span>
        <EvidencePopover block={paper} />
        <ViewEvidenceButton block={paper} />
      </div>
      <div className="flex min-w-0 items-center gap-1">
        {harmonized !== undefined && (
          <>
            <span className="w-20 shrink-0 text-xs text-muted-foreground @3xl:hidden">Harmonized</span>
            {harmonized}
          </>
        )}
      </div>
      {differs && (
        <p className="flex items-center gap-1 text-xs text-amber-700 @3xl:col-span-2 @3xl:col-start-2 dark:text-amber-400">
          <TriangleAlert className="size-3.5 shrink-0" />
          The harmonized value differs from the paper&apos;s. Check which the paper means.
        </p>
      )}
    </div>
  )
}

/** An allele frequency as its decimal, with "1 in N" beside it. */
function AlleleFrequency({ af }: { af?: number | null }) {
  const oneIn = formatOneIn(af)
  return (
    <span className="inline-flex flex-wrap items-baseline justify-end gap-x-2 tabular-nums">
      {oneIn && <span className="text-xs text-muted-foreground">about {oneIn}</span>}
      {formatAf(af) ?? 'N/A'}
    </span>
  )
}

interface RawField {
  label: string
  block: EvidenceLike & { value?: string | null }
}

/** The paper's fields that harmonization has no counterpart for (its
 * accessions and genome build): the ones the paper gave, then one line that
 * unfolds the ones it did not. Folded rows are not rendered, so the occurrence review's
 * j/k do not stop on a run of empty fields. */
function RawFields({ fields }: { fields: RawField[] }) {
  const [showEmpty, setShowEmpty] = useState(false)
  const given = fields.filter((field) => field.block.value)
  const empty = fields.filter((field) => !field.block.value)
  const row = (field: RawField): ReactNode => (
    <ReadOnlyRow key={field.label} label={field.label} value={field.block.value || 'N/A'} evidence={field.block} wrap />
  )
  return (
    <>
      {given.map(row)}
      {empty.length > 0 && (
        <>
          <button
            type="button"
            aria-expanded={showEmpty}
            onClick={() => setShowEmpty((open) => !open)}
            className="mt-2 flex w-full min-w-0 items-start gap-1 whitespace-normal rounded py-1 text-left text-xs text-muted-foreground hover:text-foreground cursor-pointer"
          >
            <ChevronRight className={`mt-0.5 size-3.5 shrink-0 transition-transform ${showEmpty ? 'rotate-90' : ''}`} />
            <span>
              <span className="font-medium">Not given in the paper ({empty.length})</span>
              {!showEmpty && <span>: {empty.map((field) => field.label).join(', ')}</span>}
            </span>
          </button>
          {showEmpty && empty.map(row)}
        </>
      )}
    </>
  )
}

export function VariantDetailPanel({ paperId, variant }: { paperId: number; variant: VariantResp }) {
  const queryClient = useQueryClient()
  const [activeTab, setActiveTab] = useState('identity')
  const harmonized = variant.harmonized_variant.value
  const annotated = variant.annotated_variant
  const warning = harmonizationWarning(harmonized)
  const paperDescription = variant.variant_evidence.value

  const mutation = useMutation({
    mutationKey: ['paper-edit', paperId],
    mutationFn: (body: VariantUpdateRequest) =>
      updateVariantPapersPaperIdVariantsVariantIdPatch({
        path: { paper_id: paperId, variant_id: variant.id },
        body,
        throwOnError: true,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['variants', paperId] })
      // A changed harmonized value queues Variant Annotation on the server.
      queryClient.invalidateQueries({ queryKey: ['paper-tasks', paperId] })
      // Editing a variant sets updated_by_user_id, which backs the papers
      // table's touched_by filter -- without this, "worked on by" stays
      // stale until the 5-minute staleTime lapses on its own.
      queryClient.invalidateQueries({ queryKey: ['papers'] })
    },
    onError: (error) => toast.error(apiErrorMessage(error, 'Failed to save variant')),
  })

  const save = (body: VariantUpdateRequest) => mutation.mutate(body)
  const saveHarmonized = (patch: HarmonizedVariantUpdate) => save({ harmonized_variant: patch })
  // The six harmonized fields share one reasoning block, but an edit belongs
  // to one of them: each row gets the block with that field's own edit (or
  // none), so one edit does not mark all six rows as edited.
  const harmonizedEvidence = (field: string) => {
    const edit = harmonized?.field_edits?.[field]
    return {
      ...variant.harmonized_variant,
      edited_by_name: edit?.edited_by_name ?? null,
      edited_by_is_active: edit?.edited_by_is_active ?? null,
      edited_at: edit?.edited_at ?? null,
      human_edit_note: edit?.human_edit_note ?? null,
    }
  }

  // The paper's coordinates with its build, as one value against the
  // harmonized coordinates; the evidence is the coordinates' own.
  const paperCoordinates = {
    ...variant.genomic_coordinates_evidence,
    value:
      [variant.genomic_coordinates_evidence.value, variant.genome_build_evidence.value].filter(Boolean).join(', ') ||
      null,
  }
  type HarmonizedField = 'gnomad_style_coordinates' | 'rsid' | 'caid' | 'hgvs_c' | 'hgvs_p' | 'hgvs_g'
  const identityRow = (
    label: string,
    field: HarmonizedField,
    paper: EvidenceLike & { value?: string | null },
    link?: { href?: string | null; label: string },
  ) => {
    const evidence = harmonizedEvidence(field)
    return (
      <IdentityRow
        label={label}
        paper={paper}
        // Coordinates are not compared: the paper's are free text, often on
        // another build. Nor is HGVS g. unless the paper is known to be on
        // GRCh38, the build harmonization writes: every position of a GRCh37
        // paper differs, which says nothing about the harmonization.
        differs={
          field !== 'gnomad_style_coordinates' &&
          (field !== 'hgvs_g' || /^(GRCh38|hg38)$/i.test(String(variant.genome_build_evidence.value ?? ''))) &&
          differsFromPaper(paper.value, harmonized?.[field])
        }
        harmonized={
          harmonized ? (
            <>
              <EditableTextControl
                label={`Harmonized ${label}`}
                value={harmonized[field] ?? ''}
                evidence={evidence}
                isSaving={mutation.isPending}
                onSave={(value, note) => saveHarmonized({ [field]: value || null, human_edit_note: note })}
                inputClassName={IDENTIFIER_INPUT}
                grow
                trailing={<RecordLink href={link?.href} label={link?.label ?? ''} />}
              />
              <EvidencePopover block={evidence} />
              <ViewEvidenceButton block={evidence} />
            </>
          ) : (
            <span className="text-sm text-muted-foreground">Not yet harmonized</span>
          )
        }
      />
    )
  }

  return (
    <div className="@container p-4 bg-muted/30">
      <div className="mb-3 max-w-2xl">
        <h4 className="text-sm font-semibold">Variant</h4>
        <p className="mt-1 font-mono text-sm wrap-anywhere">
          <VariantLabel variant={variant} />
        </p>
        {paperDescription && paperDescription !== variant.variant_description && (
          <p className="mt-0.5 text-xs text-muted-foreground wrap-anywhere">In the paper: {paperDescription}</p>
        )}
      </div>
      {warning && (
        <Alert variant="destructive" className="mb-3 max-w-2xl">
          <TriangleAlert />
          <AlertDescription>
            {warning}
          </AlertDescription>
        </Alert>
      )}
      <Tabs value={activeTab} onValueChange={(value) => setActiveTab(value as string)}>
        <div className={`flex items-center justify-between ${activeTab === 'identity' ? 'max-w-4xl' : 'max-w-2xl'}`}>
          <TabsList>
            <TabsTrigger value="identity">Identity</TabsTrigger>
            <TabsTrigger value="properties">Properties</TabsTrigger>
            <TabsTrigger value="annotations">Annotations</TabsTrigger>
          </TabsList>
          {activeTab === 'identity' && (
            <ScopedRerunButton
              paperId={paperId}
              taskType="Variant Harmonization"
              scope={{ variant_id: variant.id }}
              label="Re-harmonize"
              description="Re-runs variant harmonization for this variant, overwriting the fields below."
            />
          )}
          {activeTab === 'annotations' && (
            <ScopedRerunButton
              paperId={paperId}
              taskType="Variant Annotation"
              scope={{ variant_id: variant.id }}
              label="Re-annotate"
              description="Re-runs variant annotation for this variant, overwriting the fields below."
            />
          )}
        </div>

        <TabsContent value="identity" className="max-w-4xl pt-3">
          <div className={`${IDENTITY_GRID} ${SECTION_LABEL_CLASSNAME} hidden border-b pb-1 @3xl:grid`}>
            <span />
            <span>In the paper</span>
            <span>Harmonized</span>
          </div>
          <IdentityRow label="Description" paper={variant.variant_evidence} />
          {identityRow('Coordinates', 'gnomad_style_coordinates', paperCoordinates, {
            href: harmonized?.gnomad_style_coordinates ? gnomadUrl(harmonized.gnomad_style_coordinates) : null,
            label: 'View in gnomAD',
          })}
          {identityRow('HGVS c.', 'hgvs_c', variant.hgvs_c_evidence)}
          {identityRow('HGVS p.', 'hgvs_p', variant.hgvs_p_evidence)}
          {identityRow('HGVS g.', 'hgvs_g', variant.hgvs_g_evidence)}
          {identityRow('rsID', 'rsid', variant.rsid_evidence, {
            href: isRsid(harmonized?.rsid) ? dbSnpUrl(harmonized.rsid) : null,
            label: 'View in dbSNP',
          })}
          {identityRow('CAID', 'caid', variant.caid_evidence, {
            href: isCaid(harmonized?.caid) ? clinGenUrl(harmonized.caid) : null,
            label: 'View in ClinGen Allele Registry',
          })}
          <div className="max-w-2xl pt-2">
            <RawFields
              fields={[
                { label: 'Transcript', block: variant.transcript_evidence },
                { label: 'Protein Accession', block: variant.protein_accession_evidence },
                { label: 'Genomic Accession', block: variant.genomic_accession_evidence },
                { label: 'LRG Accession', block: variant.lrg_accession_evidence },
                { label: 'Gene Accession', block: variant.gene_accession_evidence },
                { label: 'Genome Build', block: variant.genome_build_evidence },
              ]}
            />
          </div>
        </TabsContent>

        <TabsContent value="properties" className="max-w-2xl pt-3">
          <EditableSelectRow
            label="Variant Type"
            value={variant.variant_type}
            options={VARIANT_TYPE_OPTIONS}
            evidence={variant.variant_type_evidence}
            isSaving={mutation.isPending}
            onSave={(value, note) =>
              save({ variant_type: value, variant_type_human_edit_note: note })
            }
          />
          {typeDiffersFromConsequence(variant.variant_type, annotated?.vep_consequence) && (
            <p className="flex items-start gap-1 pb-2 text-xs text-amber-700 dark:text-amber-400">
              <TriangleAlert className="mt-0.5 size-3.5 shrink-0" />
              <span>
                VEP gives the harmonized variant a different consequence: {humanize(annotated?.vep_consequence)}. Check
                the type, and that the harmonized variant is the paper&apos;s.
              </span>
            </p>
          )}
          <EditableSwitchRow
            label="Functional Evidence Present"
            value={variant.functional_evidence}
            evidence={variant.functional_evidence_evidence}
            isSaving={mutation.isPending}
            onSave={(value, note) =>
              save({ functional_evidence: value, functional_evidence_human_edit_note: note })
            }
          />
          <EditableSwitchRow
            label="Main Focus of Study"
            value={variant.main_focus}
            evidence={variant.main_focus_evidence}
            isSaving={mutation.isPending}
            onSave={(value, note) => save({ main_focus: value, main_focus_human_edit_note: note })}
          />
        </TabsContent>

        <TabsContent value="annotations" className="pt-3">
          {!annotated ? (
            <p className="max-w-2xl text-sm text-muted-foreground">
              {Object.keys(harmonized?.field_edits ?? {}).length > 0
                ? 'Editing a harmonized value cleared this variant\u2019s annotations, since they were looked up from the old value. They are being looked up again from the new one.'
                : 'This variant has not been annotated yet.'}
            </p>
          ) : (
            // One column in a narrow pane (the occurrence review), two where the
            // table gives the panel its full width: ClinVar and gnomAD, the
            // database records, beside the predictions.
            <div className="grid max-w-2xl gap-x-12 @5xl:max-w-6xl @5xl:grid-cols-2">
              <div>
              <AnnotationSection title="ClinVar" links={clinVarLinks(annotated)} first />
              <ReadOnlyRow
                  noEvidence
                  wrap
                  label="Pathogenicity"
                  value={<ClinVarSignificance significance={annotated.pathogenicity} />}
                />
              <ReadOnlyRow label="Submissions" value={annotated.submissions ?? 'N/A'} noEvidence />
              <ReadOnlyRow
                noEvidence
                label="Review Status"
                value={annotated.stars != null ? <ReviewStars stars={annotated.stars} /> : 'N/A'}
              />

              <AnnotationSection title="gnomAD" links={populationLinks(annotated)} />
              <ReadOnlyRow
                  noEvidence
                  wrap
                  label="Top-level AF"
                  value={<AlleleFrequency af={annotated.gnomad_top_level_af} />}
                />
              <ReadOnlyRow
                noEvidence
                wrap
                label="Top-level Alleles (AC / AN)"
                value={
                  <span className="inline-flex flex-wrap items-center justify-end gap-x-2 tabular-nums">
                    {isLowCoverage(annotated.gnomad_ac, annotated.gnomad_an) && (
                      <Hint label="Fewer than half of gnomAD's samples were called at this site, so the frequency rests on a smaller sample (seqr's low-coverage rule).">
                        <span tabIndex={0} className="rounded bg-amber-100 px-1.5 py-0.5 text-xs font-medium text-amber-900 dark:bg-amber-950 dark:text-amber-200">
                          Low coverage
                        </span>
                      </Hint>
                    )}
                    {formatAlleleCounts(annotated.gnomad_ac, annotated.gnomad_an)}
                  </span>
                }
              />
              <ReadOnlyRow
                  noEvidence
                  wrap
                  label="Popmax AF"
                  value={<AlleleFrequency af={annotated.gnomad_popmax_af} />}
                />
              <ReadOnlyRow label="Popmax Population" value={formatGnomadPopulation(annotated.gnomad_popmax_population)} noEvidence />
              <ReadOnlyRow
                noEvidence
                label="Popmax Alleles (AC / AN)"
                value={formatAlleleCounts(annotated.gnomad_popmax_ac, annotated.gnomad_popmax_an)}
              />
              </div>
              <div className="max-@5xl:mt-2">
              <AnnotationSection title="In Silico" links={inSilicoLinks(annotated)} first />
              <ReadOnlyRow
                noEvidence
                wrap
                label="REVEL"
                value={
                  <PredictorScore
                    name="revel"
                    score={annotated.revel}
                    text={annotated.revel != null ? annotated.revel.toFixed(3) : null}
                  />
                }
              />
              <ReadOnlyRow
                noEvidence
                wrap
                label="AlphaMissense Score"
                value={
                  <PredictorScore
                    name="alphamissense"
                    score={annotated.alphamissense_score}
                    text={annotated.alphamissense_score != null ? annotated.alphamissense_score.toFixed(3) : null}
                  />
                }
              />
              <ReadOnlyRow
                  noEvidence
                  wrap
                  label="AlphaMissense Class"
                  value={<AlphaMissenseClass value={annotated.alphamissense_class} />}
                />
              <ReadOnlyRow
                noEvidence
                wrap
                label="SpliceAI"
                value={
                  <PredictorScore
                    name="spliceai"
                    score={annotated.spliceai?.max_score}
                    text={formatSpliceAI(annotated.spliceai)}
                  />
                }
              />
              <ReadOnlyRow label="Exon" value={annotated.exon ?? 'N/A'} noEvidence />
              <ReadOnlyRow label="Intron" value={annotated.intron ?? 'N/A'} noEvidence />
              <ReadOnlyRow label="VEP Consequence" value={humanize(annotated.vep_consequence) ?? 'N/A'} noEvidence wrap />

              </div>
            </div>
          )}
        </TabsContent>
      </Tabs>
    </div>
  )
}
