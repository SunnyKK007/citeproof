"""RefSentinel: check biomedical citations against PubMed, Crossref and Europe PMC."""

from .models import CitationResult, PaperRecord, ParsedReference, Verdict
from .parse import parse_reference, split_references
from .resolve import check_reference, check_text

__all__ = [
    "CitationResult",
    "PaperRecord",
    "ParsedReference",
    "Verdict",
    "check_reference",
    "check_text",
    "parse_reference",
    "split_references",
]
__version__ = "0.2.0"
