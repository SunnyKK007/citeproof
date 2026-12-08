"""Stage 1 of the cascade: does the cited paper support the claim?

Labels (shared by every dataset and by the API):
    SUPPORTS       the evidence backs the claim
    MISREPRESENTS  the evidence contradicts, overstates or does not substantiate the claim
    UNRELATED      the retrieved text does not address the claim

Pipeline: split the cited paper's text into sentences, rank them against the claim with
BM25, then classify (claim, top-k sentences) with a fine-tuned biomedical encoder. The
top-ranked sentences are returned as evidence so a person can check the call.
"""

LABELS = ["SUPPORTS", "MISREPRESENTS", "UNRELATED"]
