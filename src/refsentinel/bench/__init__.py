"""Benchmarks for RefSentinel.

G1 (resolver): real PubMed records rendered in several citation styles, plus controlled
corruptions in three classes (exact, minor metadata error, major fabrication) and a set of
retracted papers. Built from E-utilities, so it is free and reproducible from a seed.

    python -m refsentinel.bench build --out data/gold/g1.jsonl
    python -m refsentinel.bench run data/gold/g1.jsonl --report bench/results/g1.md
"""
