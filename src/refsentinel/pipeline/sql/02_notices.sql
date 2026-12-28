-- One row per (work, editorial notice), from both sources, keyed by the ORIGINAL work's
-- DOI and/or PMID. nature is one of: Retraction, Expression of concern, Correction, Reinstatement.
CREATE OR REPLACE TABLE notices AS
WITH rw AS (
    SELECT original_doi AS doi, original_pmid AS pmid, nature,
           retraction_date AS notice_date, 'retraction_watch' AS source,
           CAST(record_id AS VARCHAR) AS ref
    FROM read_parquet('{silver_rw}/*.parquet')
    WHERE nature IN ('Retraction', 'Expression of concern', 'Correction', 'Reinstatement')
      AND (original_doi IS NOT NULL OR original_pmid IS NOT NULL)
),
-- Links stored on the original record ("RetractionIn" etc.)
on_original AS (
    SELECT doi, pmid, 'Retraction' AS nature, unnest(retraction_in) AS ref FROM records
    UNION ALL
    SELECT doi, pmid, 'Expression of concern', unnest(eoc_in) FROM records
    UNION ALL
    SELECT doi, pmid, 'Correction', unnest(erratum_in) FROM records
),
-- Links stored on the notice ("RetractionOf" etc.); the original may be in another file
on_notice AS (
    SELECT unnest(retraction_of) AS pmid, 'Retraction' AS nature, pmid AS ref FROM records
    UNION ALL
    SELECT unnest(eoc_for), 'Expression of concern', pmid FROM records
    UNION ALL
    SELECT unnest(erratum_for), 'Correction', pmid FROM records
),
pubmed AS (
    SELECT doi, pmid, nature, CAST(NULL AS DATE) AS notice_date, 'pubmed' AS source, ref
    FROM on_original
    UNION ALL
    SELECT r.doi, n.pmid, n.nature, CAST(NULL AS DATE), 'pubmed', n.ref
    FROM on_notice n LEFT JOIN records r USING (pmid)
)
SELECT DISTINCT * FROM rw
UNION
SELECT DISTINCT * FROM pubmed;
