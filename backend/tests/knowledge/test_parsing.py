import io
import itertools

import docx
import pytest

from meridian.knowledge.chunking import chunk_pages
from meridian.knowledge.parsing import DOCX, MARKDOWN, PDF, Page, ParseError, clean, media_type_for, parse
from meridian.knowledge.sandbox import parse_in_sandbox

from .pdfs import make_pdf

NBSP = chr(0xA0)


def test_media_types_come_from_the_suffix() -> None:
    assert media_type_for("Lease.PDF") == PDF
    assert media_type_for("notes.md") == MARKDOWN
    assert media_type_for("x.docx") == DOCX
    assert media_type_for("script.exe") is None


def test_clean_keeps_paragraphs_and_collapses_spaces() -> None:
    assert clean(f"a \t b{NBSP}c\r\n\r\n\r\n\r\nd  \n e\x00") == "a b c\n\nd\ne"


def test_pdf_text_is_extracted_per_page() -> None:
    pages = parse(
        make_pdf([["Tenancy agreement", "Rent is due monthly."], ["Notice period: two months."]]), PDF
    )
    assert [p.number for p in pages] == [1, 2]
    assert "Rent is due monthly." in pages[0].text
    assert "Notice period: two months." in pages[1].text


def test_docx_paragraphs_and_tables_are_extracted() -> None:
    document = docx.Document()
    document.add_paragraph("Statement of work")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Fee", "£4,000"
    buffer = io.BytesIO()
    document.save(buffer)
    [page] = parse(buffer.getvalue(), DOCX)
    assert "Statement of work" in page.text
    assert "Fee | £4,000" in page.text


@pytest.mark.parametrize(
    ("content", "media_type", "message"),
    [
        (b"not a pdf", PDF, "not a PDF"),
        (b"%PDF-1.4 garbage", PDF, "could not open"),
        (b"PK\x03\x04 broken", DOCX, "could not open"),
        (b"   \n\n ", MARKDOWN, "no text"),
    ],
)
def test_bad_files_fail_with_a_reason(content: bytes, media_type: str, message: str) -> None:
    with pytest.raises(ParseError, match=message):
        parse(content, media_type)


def test_passages_end_at_boundaries_overlap_and_point_back_into_the_page() -> None:
    sentences = [f"Clause {i} says the tenant must do thing number {i}." for i in range(60)]
    page = Page(3, " ".join(sentences))
    passages = chunk_pages([page], target=300, overlap=60)
    assert len(passages) > 5
    for p in passages:
        assert p.page == 3
        assert len(p.text) <= 300
        assert page.text[p.start : p.end].strip() == p.text
        assert p.text.endswith(".")  # cut after a sentence, not mid-word
    for a, b in itertools.pairwise(passages):
        assert b.start < a.end  # overlap
        assert page.text[b.start - 1] == " "  # starts at a word


def test_short_pages_are_one_passage_each() -> None:
    passages = chunk_pages([Page(1, "One."), Page(2, ""), Page(3, "Three.")])
    assert [(p.page, p.text) for p in passages] == [(1, "One."), (3, "Three.")]


async def test_the_sandbox_parses_and_reports_errors() -> None:
    pages = await parse_in_sandbox(make_pdf([["Hello from the sandbox"]]), PDF)
    assert pages[0].text == "Hello from the sandbox"
    with pytest.raises(ParseError, match="not a PDF"):
        await parse_in_sandbox(b"nope", PDF)


def test_paragraphs_are_kept_whole_and_headings_stay_with_their_text() -> None:
    clause = "5.1 The Tenant may end the tenancy by giving one month's written notice. " * 3
    text = "\n\n".join(
        [
            "# Agreement",
            "Intro paragraph. " * 20,
            "## 5. Ending the tenancy",
            clause.strip(),
            "## 6. Break",
            "Short.",
        ]
    )
    passages = chunk_pages([Page(1, text)], target=420, overlap=60)
    clause_passage = next(p for p in passages if "5.1" in p.text)
    assert clause_passage.text.startswith("## 5. Ending the tenancy")
    assert clause_passage.text.count("5.1 The Tenant") == 3  # not split
    assert not any(p.text.rstrip().endswith(("# Agreement", "## 6. Break")) for p in passages[:-1])
    assert [p.text.split("\n")[0] for p in passages if p.text.startswith("#")] == [
        "# Agreement",
        "## 5. Ending the tenancy",
        "## 6. Break",
    ]
    for p in passages:
        assert text[p.start : p.end].strip() == p.text
