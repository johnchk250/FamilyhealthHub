# Family Health Hub external backfill package

This package contains archived documents that still need stronger visual/cloud parsing.

The database document ID in `MANIFEST.csv` is the key used to attach each result to the correct record. Preserve it exactly.

Use `BACKFILL_WEB_AI_PROMPT.txt` with a web-based AI. Upload the documents in manageable batches if the service cannot accept the whole ZIP. Ask it to return one JSON block per document, with no prose outside the JSON blocks.

Already handled locally before this package was created:

- readable COVID certificate;
- Momotaz medical summaries and medication list;
- Rajia patient-friendly summary, clinical brief, and fertility report;
- Rajia fertility-test DOCX receipt.

The app database already contains native text sources for those readable files and one proposed COVID vaccination timeline event. Existing records and original files were not replaced.

After receiving results, provide the returned JSON blocks and, when possible, the original document ID/filename. The agent will attach each result as an `external_ai` text source and create review proposals. Ambiguous medication names, doses, dates, and test values will be left for user confirmation.

This package is for record organization only. It is not a diagnostic or treatment workflow.
