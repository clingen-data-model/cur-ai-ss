/** A protein change as shown inside a label's own parentheses.
 *
 * HGVS writes a change predicted from the DNA, not seen in the protein, as
 * "p.(His63Tyr)". Nearly every variant here is DNA-only, so the paper's own
 * parentheses carry little, and wrapping that in the label's "(...)" gave
 * "c.187C>T (p.(His63Tyr))". Drop the inner pair: "p.His63Tyr".
 *
 * A harmonized change also names its protein ("NP_000042.3:p.(His63Tyr)");
 * the accession goes too, since the description beside it already names the
 * transcript. Display only -- the stored value and the detail panel keep the
 * full wording. */
export function displayProteinChange(hgvsP: string): string {
  return hgvsP.replace(/^[^:\s]+:(?=p\.)/, '').replace(/p\.\(([^()]*)\)/g, 'p.$1')
}
