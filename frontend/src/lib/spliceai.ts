/* Display form of the SpliceAI block the annotation agent stores: the
 * largest of the four delta scores, which site it is, and where that site
 * sits relative to the variant (lib/models/variant.py's SpliceAI.from_raw). */
import type { SpliceAi } from '@/api/generated/types.gen'

const EFFECTS: Record<string, string> = {
  DS_AG: 'acceptor gain',
  DS_AL: 'acceptor loss',
  DS_DG: 'donor gain',
  DS_DL: 'donor loss',
}

/** The SpliceAI Lookup's distance, which is also what its page opens with. */
const FULL_DISTANCE = 500

/** "0.870 donor loss @ +3", or just the score when there is no site. A score
 * from a narrower window than the Lookup's says so ("within 50 bp"): it is
 * the precomputed fallback, which cannot see a site further out, so a
 * curator comparing it with the Lookup's page knows why they differ. A row
 * stored before the distance was recorded was at 50 bp too. */
export function formatSpliceAI(spliceai: SpliceAi | null | undefined): string | null {
  if (!spliceai) return null
  const parts = [(spliceai.max_score ?? 0).toFixed(3)]
  if (spliceai.effect_type) parts.push(EFFECTS[spliceai.effect_type] ?? spliceai.effect_type)
  if (spliceai.position != null) {
    parts.push(`@ ${spliceai.position > 0 ? '+' : ''}${spliceai.position}`)
  }
  const distance = spliceai.distance ?? 50
  if (distance < FULL_DISTANCE) parts.push(`(within ${distance} bp)`)
  return parts.join(' ')
}
