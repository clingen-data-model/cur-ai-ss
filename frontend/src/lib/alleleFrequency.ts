/* gnomAD allele frequencies come back from the annotation agent as raw
 * doubles (0.0000018588304982037502), which read as noise in a detail row.
 * Eight decimal places as a plain decimal (0.00000186), never scientific
 * notation: curators compare these against each other down a column, and
 * 1.85883e-6 next to 0.000254237 asks for a conversion while two decimals
 * of the same width line up by eye. Eight keeps two digits of the rarest
 * frequency gnomAD can report (one allele in about 1.6 million, 6e-7).
 * Zero is a real value (seen, counted, absent) and stays "0".
 */
const DECIMAL_PLACES = 8

export function formatAf(af: number | null | undefined): string | null {
  if (af == null) return null
  if (af === 0) return '0'
  return af.toFixed(DECIMAL_PLACES)
}

/** "1 in 25,000" for 0.00004003: the frequency as a count of people's
 * alleles, to two significant figures, which reads as rare or common without
 * counting zeros. Null for no value, zero, or a frequency above one in ten,
 * where the decimal already reads plainly. */
export function formatOneIn(af: number | null | undefined): string | null {
  if (af == null || af <= 0 || af > 0.1) return null
  const n = 1 / af
  const magnitude = 10 ** (Math.floor(Math.log10(n)) - 1)
  return `1 in ${(Math.round(n / magnitude) * magnitude).toLocaleString()}`
}
