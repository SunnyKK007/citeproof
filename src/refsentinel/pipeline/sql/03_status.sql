-- Current editorial status per identifier (a DOI or a PMID), which is what the checker
-- looks up. A work stays retracted unless a Reinstatement is dated after its last
-- dated Retraction.
CREATE OR REPLACE TABLE status AS
WITH keyed AS (
    SELECT 'doi' AS key_type, doi AS key, nature, notice_date, source FROM notices WHERE doi IS NOT NULL
    UNION ALL
    SELECT 'pmid', pmid, nature, notice_date, source FROM notices WHERE pmid IS NOT NULL
),
agg AS (
    SELECT key_type, key,
           max(notice_date) FILTER (WHERE nature = 'Retraction') AS retracted_on,
           bool_or(nature = 'Retraction') AS any_retraction,
           max(notice_date) FILTER (WHERE nature = 'Reinstatement') AS reinstated_on,
           bool_or(nature = 'Expression of concern') AS expression_of_concern,
           bool_or(nature = 'Correction') AS correction,
           list(DISTINCT source ORDER BY source) AS sources,
           max(notice_date) AS last_notice
    FROM keyed
    GROUP BY key_type, key
)
SELECT key_type, key,
       any_retraction AND NOT coalesce(reinstated_on > retracted_on, false) AS retracted,
       reinstated_on IS NOT NULL AND coalesce(reinstated_on > retracted_on, false) AS reinstated,
       expression_of_concern, correction, retracted_on, last_notice, sources
FROM agg;
