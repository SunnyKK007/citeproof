"""Turn BibTeX entries (a .bib file, or entries pasted from Overleaf or a reference manager)
into plain Vancouver-style reference lines that the parser already handles."""

from __future__ import annotations

import re

ENTRY_RE = re.compile(r"^[ \t]*@([A-Za-z]+)[ \t]*[{(]", re.M)
SKIP_TYPES = {"comment", "string", "preamble"}
# LaTeX accent commands such as \"{o}, \'e, {\v c}: keep the base letter
ACCENT_RE = re.compile(r"\\[`'^\"~=.uvHcdbtkr][ ]?\{?([A-Za-z])\}?")
COMMAND_RE = re.compile(r"\\[A-Za-z]+\s*")
MAX_AUTHORS = 6
FIELD_RE = re.compile(r"\s*,?\s*([A-Za-z][\w-]*)\s*=\s*")
BARE_RE = re.compile(r"[^,}\s]+")


def looks_like_bibtex(text: str) -> bool:
    return any(m.group(1).lower() not in SKIP_TYPES for m in ENTRY_RE.finditer(text))


def bibtex_references(text: str) -> list[str]:
    """One reference line per BibTeX entry, in file order. @string, @comment and @preamble
    blocks are skipped; an entry with no title and no identifier is dropped."""
    macros: dict[str, str] = {}  # @string{nejm = "N Engl J Med"}
    refs = []
    for m in ENTRY_RE.finditer(text):
        kind = m.group(1).lower()
        body = _balanced(text, m.end() - 1)
        if body is None or kind in {"comment", "preamble"}:
            continue
        if kind == "string":
            macros.update(_fields("," + body))
            continue
        fields = _fields(body, macros)
        line = _reference_line(fields)
        if line:
            refs.append(line)
    return refs


def _balanced(text: str, start: int) -> str | None:
    """The text inside the brace or parenthesis opening at `start`, or None if unclosed.
    A backslash escapes the next character, so \\{ does not count."""
    open_ch = text[start]
    close_ch = "}" if open_ch == "{" else ")"
    depth, i = 0, start
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[start + 1 : i]
        i += 1
    return None


def _fields(body: str, macros: dict[str, str] | None = None) -> dict[str, str]:
    """name -> value for `name = {value}`, `name = "value"` and `name = 123` pairs."""
    out: dict[str, str] = {}
    i = body.find(",")  # skip the citation key
    if i < 0:
        return out
    n = len(body)
    while i < n:
        m = FIELD_RE.match(body, i)
        if not m:
            break
        name, i = m.group(1).lower(), m.end()
        if i >= n:
            break
        if body[i] == "{":
            value = _balanced(body, i)
            if value is None:
                break
            i += len(value) + 2
        elif body[i] == '"':
            j = body.find('"', i + 1)
            if j < 0:
                break
            value, i = body[i + 1 : j], j + 1
        else:
            vm = BARE_RE.match(body, i)
            if not vm:
                break
            value, i = vm.group(0), vm.end()
            value = (macros or {}).get(value.lower(), value)
        out[name] = _clean(value)
    return out


def _clean(value: str) -> str:
    value = ACCENT_RE.sub(r"\1", value)
    value = value.replace("\\&", "&").replace("--", "-").replace("~", " ")
    value = COMMAND_RE.sub("", value)
    return " ".join(value.replace("{", "").replace("}", "").split())


def _author(name: str) -> str:
    """'Knowler, William C.' or 'William C. Knowler' -> 'Knowler WC'."""
    name = name.strip()
    if "," in name:
        last, first = (p.strip() for p in name.split(",", 1))
    else:
        parts = name.split()
        if len(parts) == 1:
            return parts[0]
        last, first = parts[-1], " ".join(parts[:-1])
    initials = "".join(p[0] for p in re.split(r"[\s.\-]+", first) if p)
    return f"{last} {initials}".strip()


def _reference_line(f: dict[str, str]) -> str:
    title = f.get("title", "").rstrip(".")
    doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", f.get("doi", ""), flags=re.I)
    pmid = f.get("pmid", "")
    if not (title or doi or pmid):
        return ""
    names = [a for a in re.split(r"\s+and\s+", f.get("author", "")) if a.strip()]
    authors = ", ".join(_author(a) for a in names[:MAX_AUTHORS] if a.lower() != "others")
    if len(names) > MAX_AUTHORS or any(a.strip().lower() == "others" for a in names):
        authors += ", et al"
    # "Proc. ISMB" -> "Proc ISMB": a full stop inside the venue would split the reference
    venue = re.sub(
        r"\.(?=\s)", "", f.get("journal") or f.get("booktitle") or f.get("publisher", "")
    )
    where = f.get("year", "")
    if f.get("volume"):
        where += f";{f['volume']}"
        if f.get("number"):
            where += f"({f['number']})"
    if f.get("pages"):
        where += f":{f['pages']}"
    parts = [authors, title, venue, where]
    line = ". ".join(p.rstrip(".") for p in parts if p) + "."
    if doi:
        line += f" doi:{doi}."
    if pmid:
        line += f" PMID: {pmid}."
    return line
