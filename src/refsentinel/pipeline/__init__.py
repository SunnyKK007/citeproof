"""Daily data pipeline: PubMed update files and Retraction Watch into a bronze/silver/gold lake.

bronze  raw files exactly as published, each verified (NCBI MD5, or our own SHA-256)
silver  one typed Parquet table per source file
gold    SQL models in DuckDB: latest PubMed record per PMID and a retraction/notice index,
        exported to a small SQLite file that the checker reads at runtime

Every layer is followed by data-quality checks; a failed check stops the run.
Run with `python -m refsentinel.pipeline run` (needs the `pipeline` extra).
"""
