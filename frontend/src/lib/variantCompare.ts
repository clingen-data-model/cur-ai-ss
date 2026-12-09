/* Whether the harmonized form of an identifier says the same thing as the
 * paper's. Harmonization adds an accession ("NM_022336.4:c.266G>A" for the
 * paper's "c.266G>A"), spells amino acids in three letters and may drop the
 * parentheses of a predicted protein change; none of those is a difference.
 * Anything left is one a curator should look at: often the paper's legacy
 * numbering, sometimes a wrong harmonization. */

const AMINO_ACIDS: Record<string, string> = {
  A: 'ala', R: 'arg', N: 'asn', D: 'asp', C: 'cys', Q: 'gln', E: 'glu', G: 'gly', H: 'his', I: 'ile',
  L: 'leu', K: 'lys', M: 'met', F: 'phe', P: 'pro', S: 'ser', T: 'thr', W: 'trp', Y: 'tyr', V: 'val',
  X: 'ter', '*': 'ter',
}

function normalize(value: string): string {
  let text = value.trim().replace(/\s+/g, '')
  // "NM_022336.4:c.266G>A" and "NM_022336.4(MASP2):c.266G>A" -> "c.266G>A"
  text = text.replace(/^[^:]+:(?=[cgmnpr]\.)/, '')
  if (/^p\./i.test(text)) {
    text = text.replace(/[()]/g, '')
    // One-letter amino acids, "p.R89H" or "p.R89*" -> three-letter.
    const short = /^p\.([A-Z*])(\d+)([A-Z*]|fs.*)?$/.exec(text)
    if (short) {
      const to = short[3] && short[3].length === 1 ? AMINO_ACIDS[short[3]] : (short[3] ?? '')
      text = `p.${AMINO_ACIDS[short[1]]}${short[2]}${to}`
    }
    text = text.replace(/\*/g, 'ter').replace(/stop/gi, 'ter')
  }
  return text.toLowerCase()
}

/** True when both are given and do not say the same thing. */
export function differsFromPaper(paper: string | null | undefined, harmonized: string | null | undefined): boolean {
  if (!paper || !harmonized) return false
  return normalize(paper) !== normalize(harmonized)
}
