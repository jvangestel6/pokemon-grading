# Corpus Sources

| File | Source | Retrieved | Notes |
|------|--------|-----------|-------|
| psa_grading_standards.md | STUB — placeholder content | — | Replace with official PSA standards from psacard.com. Download the grading standards page and any Pokémon-specific addenda. |
| ace_grading_standards.md | STUB — placeholder content | — | Replace with official ACE standards from acegrading.com. |

## Instructions for replacing stub content

1. Download the official rubric text from each grading company's website.
2. Restructure into H2 sections matching the heading format: `## <Title> (rubric_ref: <ID>)`
3. Keep `rubric_ref` IDs stable — the appraisals table stores them by ID for debugging.
4. Re-run `python scripts/ingest_rubric.py` to rebuild the index after any corpus change.
5. Re-run the eval harness to confirm no regression.
