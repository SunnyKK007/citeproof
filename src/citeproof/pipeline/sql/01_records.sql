-- Latest version of every PubMed record seen in the processed update files.
-- A later DeleteCitation removes a PMID; a later file or higher version supersedes earlier rows.
CREATE OR REPLACE TABLE records AS
WITH ranked AS (
    SELECT *,
           row_number() OVER (PARTITION BY pmid ORDER BY file_seq DESC, version DESC) AS rn
    FROM read_parquet('{silver_pubmed}/*.parquet')
),
deleted AS (
    SELECT pmid, max(file_seq) AS file_seq
    FROM read_parquet('{silver_deleted}/*.parquet')
    GROUP BY pmid
)
SELECT r.* EXCLUDE (rn)
FROM ranked r
LEFT JOIN deleted d ON d.pmid = r.pmid AND d.file_seq >= r.file_seq
WHERE r.rn = 1 AND d.pmid IS NULL;
