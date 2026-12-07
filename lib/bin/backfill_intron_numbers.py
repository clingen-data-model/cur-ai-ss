#!/usr/bin/env python3
"""Backfill VEP's intron number on existing annotated variants (one-off).

``annotated_variants.intron`` was added after variant annotation had already
run, so a splice-site or intronic variant annotated before then shows no
position: VEP gives it an intron number and no exon, and only the exon was
kept. This repeats the annotation's VEP query (the harmonized rsID and HGVS,
without SpliceAI) and stores the intron number, but only when VEP still gives
the exon and consequence stored on the row: those say the answer is for the
same transcript the row's other annotations came from. Rows where they differ
are reported and left for a Variant Annotation re-run.

Only rows that have a VEP consequence and no intron are asked about. A variant
that lies wholly in an exon has no intron to store, so it is asked about again
on a re-run; nothing is written for it either time. ``updated_at`` is left
alone: this is a backfill, not a re-annotation.

Usage:
    uv run python -m lib.bin.backfill_intron_numbers [--dry-run]
"""

import argparse
import sys
import time

from lib.agents import variant_annotation_agent
from lib.api.db import session_scope
from lib.models import AnnotatedVariantDB

# Ensembl's REST service allows 15 requests a second; one a quarter second
# leaves room for the workers' own annotation queries.
REQUEST_INTERVAL_S = 0.25


def backfill(dry_run: bool = False) -> None:
    with session_scope() as session:
        rows = (
            session.query(AnnotatedVariantDB)
            .filter(
                AnnotatedVariantDB.intron.is_(None),
                AnnotatedVariantDB.vep_consequence.isnot(None),
            )
            .order_by(AnnotatedVariantDB.id)
            .all()
        )
        if not rows:
            print('Nothing to backfill.')
            return

        print(f'Asking VEP about {len(rows)} annotated variants.')

        updated = 0
        mismatched = 0
        failed = 0
        for index, row in enumerate(rows):
            harmonized = row.variant.harmonized_variant
            if not harmonized or not (
                harmonized.rsid or harmonized.hgvs_g or harmonized.hgvs_c
            ):
                continue
            if index:
                time.sleep(REQUEST_INTERVAL_S)

            label = f'variant {row.variant_id} ({harmonized.hgvs_c or harmonized.hgvs_g or harmonized.rsid})'
            result = variant_annotation_agent._vep_annotations(
                harmonized.rsid,
                harmonized.hgvs_g,
                harmonized.hgvs_c,
                row.variant.paper.gene.symbol,
                False,
            )
            if result is None:
                failed += 1
                print(f'  {label}: VEP did not answer')
                continue
            if (result.exon, result.vep_consequence) != (
                row.exon,
                row.vep_consequence,
            ):
                mismatched += 1
                print(
                    f'  {label}: VEP now says exon {result.exon!r}, '
                    f'{result.vep_consequence!r}; stored exon {row.exon!r}, '
                    f'{row.vep_consequence!r}; skipped'
                )
                continue
            if result.intron is None:
                continue

            print(f'  {label}: intron {result.intron}')
            if not dry_run:
                row.intron = result.intron
            updated += 1

        summary = f'{mismatched} disagree and need a re-annotation, {failed} got no answer from VEP'
        if dry_run:
            session.rollback()
            print(f'Dry run: {updated} would be filled; {summary}.')
        else:
            print(f'Filled {updated}; {summary}.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Query VEP and report what would change without writing.',
    )
    args = parser.parse_args()
    try:
        backfill(dry_run=args.dry_run)
    except KeyboardInterrupt:
        print('Interrupted.', file=sys.stderr)
        sys.exit(1)
