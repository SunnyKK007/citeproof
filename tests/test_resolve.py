def test_particle_only_surnames_and_part_volumes_match():
    from refsentinel.resolve import _vol, author_eq

    assert author_eq("Di", "Di") and author_eq("Le", "Le")
    assert not author_eq("Di", "Wang")
    assert _vol("11 Suppl 2") == _vol("11") == "11"
    assert _vol("52 Pt 1") == "52" and _vol("52") != _vol("53")


def test_merge_takes_pages_from_an_identifier_linked_twin():
    from refsentinel.models import PaperRecord
    from refsentinel.resolve import _merge

    t = "Asthma: a major pediatric health issue"
    cr = PaperRecord(source="crossref", title=t, year=2002, volume="3", doi="10.1186/rr175")
    pm = PaperRecord(
        source="pubmed",
        title=t,
        year=2002,
        volume="3 Suppl 1",
        first_page="S3",
        doi="10.1186/rr175",
        pmid="12119017",
    )
    other = PaperRecord(source="europepmc", title=t, year=2002, first_page="99")
    merged = _merge(cr, [cr, pm, other])
    assert (merged.volume, merged.first_page, merged.pmid) == ("3", "S3", "12119017")
