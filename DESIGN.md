---
name: Gene Curation with AI Assistance
description: A curator's working surface for checking what was extracted from a genetics paper against the paper itself.
colors:
  clingen-navy: "#163760"
  clingen-blue: "#1E5183"
  clingen-teal: "#0FADB0"
  teal-fill: "#0B7D80"
  link-blue: "#166894"
  paper-white: "#FFFFFF"
  bench-mist: "#F0F5FA"
  slate-note: "#626E7C"
  hairline: "#E5E5E5"
  focus-ring: "#A1A1A1"
  alert-red: "#E7000B"
typography:
  headline:
    fontFamily: "Geist Variable, sans-serif"
    fontSize: "1.5rem"
    fontWeight: 600
    lineHeight: 1.33
  title:
    fontFamily: "Geist Variable, sans-serif"
    fontSize: "1rem"
    fontWeight: 600
    lineHeight: 1.5
  body:
    fontFamily: "Geist Variable, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.43
  label:
    fontFamily: "Geist Variable, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 500
    lineHeight: 1.33
  identifier:
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace"
    fontSize: "0.75rem"
    fontWeight: 400
    lineHeight: 1.33
rounded:
  sm: "6px"
  md: "8px"
  lg: "10px"
  xl: "14px"
  pill: "26px"
spacing:
  row: "6px"
  control: "10px"
  group: "12px"
  panel: "16px"
  page: "24px"
components:
  button-primary:
    backgroundColor: "{colors.clingen-blue}"
    textColor: "{colors.paper-white}"
    rounded: "{rounded.lg}"
    padding: "0 10px"
    height: "32px"
  button-outline:
    backgroundColor: "{colors.paper-white}"
    textColor: "{colors.clingen-navy}"
    rounded: "{rounded.lg}"
    padding: "0 10px"
    height: "32px"
  button-outline-hover:
    backgroundColor: "{colors.bench-mist}"
  button-ghost-hover:
    backgroundColor: "{colors.bench-mist}"
    textColor: "{colors.clingen-navy}"
  icon-button:
    textColor: "{colors.slate-note}"
    rounded: "{rounded.sm}"
    size: "24px"
  icon-button-hover:
    backgroundColor: "{colors.bench-mist}"
    textColor: "{colors.clingen-navy}"
  input:
    backgroundColor: "{colors.paper-white}"
    textColor: "{colors.clingen-navy}"
    rounded: "{rounded.lg}"
    padding: "0 10px"
    height: "28px"
  badge:
    backgroundColor: "{colors.clingen-blue}"
    textColor: "{colors.paper-white}"
    rounded: "{rounded.pill}"
    padding: "2px 8px"
    height: "20px"
  tooltip:
    backgroundColor: "{colors.clingen-navy}"
    textColor: "{colors.paper-white}"
    rounded: "{rounded.md}"
    padding: "6px 12px"
  detail-panel:
    backgroundColor: "{colors.bench-mist}"
    textColor: "{colors.clingen-navy}"
    padding: "16px"
---

# Design System: Gene Curation with AI Assistance

## Overview

**Creative North Star: "The Curator's Bench"**

This is a working surface, not a presentation. A curator sits with a paper on one side and the record extracted from it on the other, and checks one against the other for hours. Everything on screen serves that check: a value, where it came from, and a way to see the passage it rests on. Science comes first. The interface is simple, elegant and refined, and it gets out of the way.

The look is ClinGen's own navy and blue on white, with teal as a rare second voice. Controls are compact and quiet: thin borders, small type, and colour only where it carries meaning (a status, a grade, a warning, the field in focus). Density is a feature, because the curator needs many fields in view at once, but every row stays one glance wide: a label, a value, and the two icons that lead to its evidence.

It is not a consumer app, a marketing page or a dashboard. No mascots, emoji or celebratory animation; no gradients beyond the header, glass effects or oversized type; no big-number tiles or charts for their own sake.

**Key Characteristics:**
- Every extracted value sits beside the way to its evidence.
- Compact rows and small type, read down a column.
- Colour means something, or it is absent.
- One typeface; a monospaced face only for identifiers.
- Flat surfaces separated by hairlines and a faint tint, not by shadows.

## Colors

A navy-and-blue ink on white paper, with one teal accent and a set of meaning-bearing colours that appear only on data.

### Primary
- **ClinGen Blue** (`clingen-blue`): the fill of the primary button, the default badge, and links inside the app. One primary action per view.
- **ClinGen Navy** (`clingen-navy`): all body text and headings, and the tooltip's background. The app has no black; navy is its ink.

### Secondary
- **ClinGen Teal** (`clingen-teal`): the far end of the header gradient. The brand's second voice, not a status colour, and never a background for text: white on it is 2.75:1.
- **Teal Fill** (`teal-fill`): the same teal, darkened until white text on it reaches 4.9:1. The secondary button and badge, and highlighted menu items. Used sparingly.

### Neutral
- **Paper White** (`paper-white`): the page, tables, inputs, popovers.
- **Bench Mist** (`bench-mist`): the faint blue-grey behind an opened detail panel and under a hovered row or ghost control. At 30% it tints a panel without boxing it.
- **Slate Note** (`slate-note`): labels, captions, empty values ("N/A", "Not given") and resting icons. 5.2:1 on Paper White and 4.7:1 on Bench Mist.
- **Hairline** (`hairline`): every border and row divider.
- **Focus Ring** (`focus-ring`): the keyboard focus ring, drawn at half strength, 3px.
- **Link Blue** (`link-blue`): links out to external records; the blue clinicalgenome.org uses for its own links and buttons.
- **Alert Red** (`alert-red`): errors and failed steps; as a 10% tint behind destructive buttons.

### Meaning-bearing colour (data only)
These never decorate. Each has a legend where it appears.
- **Review focus:** amber (a pale amber fill with an amber ring) marks the field in focus during a review.
- **Row state:** a faint orange or violet tint on a table row marks an occurrence with a failed harmonization or an open flag.
- **Pills:** a multi-select value takes one of fourteen pale tints, chosen by hashing its text, so the same value is always the same colour.
- **Pipeline stages:** each stage of the progress list has its own hue (the five chart colours), used for its check marks and its running shimmer.
- **Annotation grades:** in-silico scores use seqr's six-step range (green, olive, grey, yellow, red, dark red); ClinVar calls use NCBI's colours. Each sits as a small dot beside the value, with the range or class in words and the full legend in the tooltip.

### Named Rules
**The Meaning Rule.** A colour outside navy, blue, white and grey must say something about the data, and must be accompanied by words that say the same thing. A dot never stands alone.

**The Navy Ink Rule.** Text is ClinGen Navy, never black and never mid-grey for content. Slate Note is for labels and absences only.

**The 4.5 Rule.** Any colour that carries small text, as the text or behind it, reaches 4.5:1 against its pair, on Bench Mist as well as on white. A brand colour that cannot (ClinGen Teal under white text) gets a darkened fill of its own and keeps its true value for decoration.

## Typography

**Body Font:** Geist Variable (with sans-serif)
**Identifier Font:** the system monospace

**Character:** One plain, precise sans carries everything. A monospaced face appears only where a value is compared character by character: variant coordinates, HGVS descriptions, accessions, registry ids.

### Hierarchy
- **Headline** (600, 1.5rem, 1.33): the page's one title; rare.
- **Title** (600, 1rem or 0.875rem, 1.5): a panel or dialog heading ("Variant", "Rerun Agent").
- **Body** (400, 0.875rem, 1.43): values, table cells, prose. The default size of the app.
- **Label** (500, 0.75rem, 1.33): captions, timings, tooltips, badges, and the small uppercase section headings inside a panel (wide tracking).
- **Identifier** (400, 0.75rem, monospace): identifiers in inputs and beside them.

### Named Rules
**The Two Sizes Rule.** Nearly everything is 0.875rem or 0.75rem. A larger size marks a page or dialog title and nothing else.

**The Tabular Rule.** Numbers that are compared down a column (frequencies, counts, scores, timings) use tabular figures.

## Layout

The paper page is two panes: the extracted record and, beside it, the PDF. Review dialogs keep the same split, so the evidence is always next to the claim.

Inside the record, the unit is the **detail row**: a fixed-width label on the left (11rem), the value on the right, then the evidence icons. Rows are 6px apart vertically and divided by a hairline; a panel has 16px of padding. Detail panels cap their width (42rem for a single column of rows) so a label and its value stay within one glance; a panel that has room may set two groups of rows side by side, and falls back to one column in a narrow pane. This is decided by the panel's own width (container queries), not the window's.

Tables are the other unit: dense, full width, with an expandable row that opens a detail panel beneath it.

## Elevation & Depth

Flat by default. Surfaces are separated by hairlines and by the faint Bench Mist tint, not by shadow. Shadow appears only on what floats above the page: popovers, hover cards, dialogs and the chat button, each with a soft, offset, blurred shadow.

### Named Rules
**The Flat Bench Rule.** Nothing that sits in the page's flow casts a shadow. If something needs to stand out in place, tint it or border it.

## Shapes

Softly rounded rectangles: 10px on buttons, inputs and cards, 6 to 8px on small icon buttons and tooltips, and fully rounded pills for badges and multi-select values. Borders are 1px hairlines on all sides or none; a coloured bar down one side of a box is not part of this system.

## Components

### Buttons
Refined and restrained: small, quiet, and clear about which one is primary.
- **Shape:** softly rounded (10px), 32px tall by default, 28px and 24px for dense rows.
- **Primary:** ClinGen Blue fill, white text; fades to 80% on hover.
- **Outline:** white with a hairline border; Bench Mist on hover. The default for secondary actions such as a re-run.
- **Ghost:** no border or fill until hovered.
- **Destructive:** a 10% red tint with red text, never a solid red block.
- **Focus:** a 3px ring at half strength. **Pressed:** moves down 1px.

### Icon buttons (row-end)
The 24px square icons at the end of a detail row (basis, View in PDF, a link out). Slate Note at rest, navy on a Bench Mist square when hovered, 30% opacity when there is nothing to show.

### Badges and pills
- **Badge:** 20px tall, fully rounded, 0.75rem medium. Status badges use the primary, outline or destructive tint.
- **Pill:** the same shape in one of the fourteen pale tints, for multi-select values.

### Inputs / Fields
- **Style:** white, hairline border, 10px radius; 28px tall with 0.75rem text inside a detail row.
- **Focus:** the border darkens and a 3px ring appears.
- **Editing:** a changed value does not save until the curator gives a note in the "Explain this change" dialog. An edited field's basis icon turns orange.

### Detail panel
The signature component: the panel that opens under a table row or inside a review. A Bench Mist tint at 30%, 16px padding, a small semibold title, then tabs or detail rows. No border, no shadow, no card.

### Detail row
Label (Slate Note, 0.875rem) on the left, value on the right, then the basis popover and View in PDF icons. A looked-up value (an annotation) has no evidence icons. Empty fields may fold into one line ("Not given in the paper (6): ...") that expands on click.

### Section label
The small uppercase heading over a group of rows or steps ("ClinVar", a family in a review): 0.75rem, semibold, wide tracking, Slate Note. One definition (`SectionLabel`).

### Out-link
A text link to a record on another site (gnomAD, ClinVar, the HPO browser): Link Blue, underlined on hover, opens in a new tab. One definition (`OutLink`); links within the app are not out-links.

### Legend
The tooltip of a graded value: every colour with what it stands for, the current one in bold, and the source of the colours on the last line. Dots carry a faint light outline so a dark one reads on the navy tooltip.

### Tabs
A compact segmented control: a Bench Mist track with the selected tab as a white, softly rounded chip.

### Tooltip
Navy with white 0.75rem text, 8px radius. Used for a control's name and for legends (every colour with its range or class, the current one in bold, and the source).

### Progress list
A paper's pipeline as expandable stages. A finished step has a check in its stage's hue; a running step's label shimmers; a failed step has a red cross. Motion here carries information ("working", not "stuck") and stops for users who ask for reduced motion.

### Header
The one place the brand speaks loudly: a left-to-right gradient from ClinGen Navy through ClinGen Blue to ClinGen Teal, with white text.

## Do's and Don'ts

### Do:
- **Do** put the way to a value's evidence beside the value, in the same row.
- **Do** pair every meaning-bearing colour with words, and give it a legend in a tooltip.
- **Do** keep text at 0.875rem or 0.75rem and in ClinGen Navy.
- **Do** set identifiers in the monospaced face and show them whole; wrap rather than truncate.
- **Do** use the detail row and the note-forcing editable rows for any new field.
- **Do** keep surfaces flat; separate with a hairline or the Bench Mist tint.
- **Do** say plainly why something is empty ("Not given", "Not yet harmonized") instead of leaving a blank.

### Don't:
- **Don't** add consumer-app playfulness: mascots, emoji, celebratory animation or chatty copy.
- **Don't** add marketing gloss: gradients beyond the header, glass or blur effects, oversized type, decorative imagery.
- **Don't** build dashboard clutter: big-number tiles, charts for their own sake, colour on everything.
- **Don't** use emoji or Unicode glyphs as icons; icons come from the one icon set.
- **Don't** use colour alone to carry a grade or a state.
- **Don't** put a shadow, a card or a one-sided coloured bar on something that sits in the page's flow.
- **Don't** animate anything that is not reporting a change of state.
