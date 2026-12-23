"""Tests for layout mode extraction."""
from io import BytesIO

import pytest

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    IndirectObject,
    NameObject,
    NumberObject,
)
from tests import RESOURCE_ROOT
from tests.test_text_extraction import _page_with_helvetica


@pytest.mark.timeout(5)  # Before: 2 minutes
def test_add_tm__matrix_multiplications() -> None:
    n = 16_000
    content = b"BT /F1 12 Tf " + b"1 1 Td (x) Tj " * n + b"ET"
    data = _page_with_helvetica(content)

    reader = PdfReader(data)
    page = reader.pages[0]

    assert page.extract_text(extraction_mode="layout") == "x" * n


@pytest.mark.timeout(5)
def test_extra_operands_before_tm_are_tolerated() -> None:
    """Extra operands left on the stack before `Tm` must not overflow the transform (#4283).

    A matrix operator consumes the 6 operands nearest to it, so the layout output must
    match the equivalent stream carrying only those 6 operands.
    """
    extra = _page_with_helvetica(b"BT /F1 12 Tf 72 720 1 0 0 1 100 600 Tm (TmText) Tj ET")
    clean = _page_with_helvetica(b"BT /F1 12 Tf 1 0 0 1 100 600 Tm (TmText) Tj ET")

    assert PdfReader(extra).pages[0].extract_text(extraction_mode="layout") == PdfReader(
        clean
    ).pages[0].extract_text(extraction_mode="layout")


@pytest.mark.timeout(5)
def test_extra_operands_before_cm_are_tolerated() -> None:
    """Extra operands left on the stack before `cm` must not overflow the transform."""
    extra = _page_with_helvetica(
        b"BT /F1 12 Tf 5 5 1 0 0 1 100 600 cm 1 0 0 1 0 0 Tm (CmText) Tj ET"
    )
    clean = _page_with_helvetica(b"BT /F1 12 Tf 1 0 0 1 100 600 cm 1 0 0 1 0 0 Tm (CmText) Tj ET")

    assert PdfReader(extra).pages[0].extract_text(extraction_mode="layout") == PdfReader(
        clean
    ).pages[0].extract_text(extraction_mode="layout")



@pytest.mark.timeout(5)
@pytest.mark.parametrize("parameter", [b"30 Tz", b"30 Tc", b"30 Tw", b"30 TL"])
def test_q_and_q_restore_the_text_state_parameters(parameter: bytes) -> None:
    """Q restores the text state parameters of q (ISO 32000-2:2020, 8.4.2)."""
    after = b"BT /F1 12 Tf 72 100 Td (A B) Tj T* (C) Tj 50 0 Td (D) Tj ET\n"
    with_q = PdfReader(_page_with_helvetica(b"q " + parameter + b" Q\n" + after)).pages[0]
    without = PdfReader(_page_with_helvetica(after)).pages[0]

    assert with_q.extract_text(extraction_mode="layout") == without.extract_text(extraction_mode="layout")


@pytest.mark.timeout(5)
def test_text_shown_before_any_tf_keeps_the_text_after_it(caplog: pytest.LogCaptureFixture) -> None:
    page = PdfReader(
        _page_with_helvetica(b"BT 72 700 Td (No font) Tj ET\nBT /F1 12 Tf 72 600 Td (Later) Tj ET\n")
    ).pages[0]

    assert page.extract_text(extraction_mode="layout").strip() == "Later"
    assert caplog.messages == ["PDF contains an uninterpretable font. Output will be incomplete."]


def _page_with_form(
    page_content: bytes,
    form_content: bytes,
    *,
    matrix: list[float] | None = None,
    form_font: bytes = b"/F1",
    subtype: str = "/Form",
    indirect: bool = False,
    has_resources: bool = True,
    inner_form: bytes | None = None,
    page_font_reads_i_as_z: bool = False,
    form_filter: str | None = None,
) -> BytesIO:
    """
    Build a page that draws a form XObject /Fm0 holding `form_content`.

    The page has /F1 (Helvetica-Bold), and the form has its own `form_font`
    (Helvetica), as a stamped page often has. With `indirect`, the /XObject
    dictionary of the page and the /Matrix of the form are indirect objects.
    With `inner_form`, the page also has a form /Fm1 that holds it, with its
    own /F1. With `page_font_reads_i_as_z`, the /F1 of the page reads the
    code of "I" as "Z", so a text that used it in place of the form font
    shows that. `form_filter` sets the /Filter of the form.
    """
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)

    def font(base: str) -> IndirectObject:
        f = DictionaryObject()
        f[NameObject("/Type")] = NameObject("/Font")
        f[NameObject("/Subtype")] = NameObject("/Type1")
        f[NameObject("/BaseFont")] = NameObject(base)
        return writer._add_object(f)

    form = DecodedStreamObject()
    form.set_data(form_content)
    form[NameObject("/Type")] = NameObject("/XObject")
    form[NameObject("/Subtype")] = NameObject(subtype)
    if form_filter is not None:
        form[NameObject("/Filter")] = NameObject(form_filter)
    form[NameObject("/BBox")] = ArrayObject([NumberObject(0), NumberObject(0), NumberObject(612), NumberObject(792)])
    if matrix is not None:
        array = ArrayObject([FloatObject(v) for v in matrix])
        form[NameObject("/Matrix")] = writer._add_object(array) if indirect else array
    form_resources = DictionaryObject()
    form_fonts = DictionaryObject()
    form_fonts[NameObject(form_font.decode())] = font("/Helvetica")
    form_resources[NameObject("/Font")] = form_fonts
    if has_resources:
        form[NameObject("/Resources")] = form_resources
    form_ref = writer._add_object(form)

    page_fonts = DictionaryObject()
    page_fonts[NameObject("/F1")] = font("/Helvetica-Bold")
    if page_font_reads_i_as_z:
        encoding = DictionaryObject()
        encoding[NameObject("/Type")] = NameObject("/Encoding")
        encoding[NameObject("/Differences")] = ArrayObject([NumberObject(73), NameObject("/Z")])
        page_fonts["/F1"].get_object()[NameObject("/Encoding")] = encoding
    xobjects = DictionaryObject()
    xobjects[NameObject("/Fm0")] = form_ref
    if inner_form is not None:
        inner = DecodedStreamObject()
        inner.set_data(inner_form)
        inner[NameObject("/Type")] = NameObject("/XObject")
        inner[NameObject("/Subtype")] = NameObject("/Form")
        inner[NameObject("/BBox")] = form["/BBox"]
        inner_fonts = DictionaryObject()
        inner_fonts[NameObject("/F1")] = font("/Helvetica")
        inner_resources = DictionaryObject()
        inner_resources[NameObject("/Font")] = inner_fonts
        inner[NameObject("/Resources")] = inner_resources
        xobjects[NameObject("/Fm1")] = writer._add_object(inner)
    resources = DictionaryObject()
    resources[NameObject("/Font")] = page_fonts
    resources[NameObject("/XObject")] = writer._add_object(xobjects) if indirect else xobjects
    page[NameObject("/Resources")] = resources

    content = DecodedStreamObject()
    content.set_data(page_content)
    page[NameObject("/Contents")] = writer._add_object(content)

    buffer = BytesIO()
    writer.write(buffer)
    buffer.seek(0)
    return buffer


STAMP = b"BT /F1 9 Tf 500 25 Td (Page 1 of 4) Tj ET\n"
BILL = b"BT /F1 12 Tf 72 720 Td (Invoice Number 123) Tj ET\nBT /F1 12 Tf 72 700 Td (Amount Due 45) Tj ET\n"


def _layout(data: BytesIO) -> str:
    return PdfReader(data).pages[0].extract_text(extraction_mode="layout")


@pytest.mark.timeout(5)
def test_text_inside_a_form_xobject_is_extracted() -> None:
    """A page that draws its text through a form XObject (a stamped page) keeps that text."""
    text = _layout(_page_with_form(STAMP + b"q /Fm0 Do Q\n", BILL))

    assert "Invoice Number 123" in text
    assert "Amount Due 45" in text
    assert text.index("Invoice Number 123") < text.index("Amount Due 45") < text.index("Page 1 of 4")


@pytest.mark.timeout(5)
def test_a_form_xobject_drawn_outside_q_and_cm_is_extracted() -> None:
    text = _layout(_page_with_form(b"/Fm0 Do\n" + STAMP, BILL))

    assert "Invoice Number 123" in text
    assert "Page 1 of 4" in text


@pytest.mark.timeout(5)
def test_the_form_matrix_and_the_ctm_place_the_form_text() -> None:
    """The /Matrix of the form and the cm before Do move its text below the stamp."""
    moved = _page_with_form(STAMP + b"q /Fm0 Do Q\n", BILL, matrix=[1, 0, 0, 1, 0, -600])
    text = _layout(moved)
    assert text.index("Page 1 of 4") > text.index("Amount Due 45")

    moved = _page_with_form(STAMP + b"q /Fm0 Do Q\n", BILL, matrix=[1, 0, 0, 1, 0, -710])
    text = _layout(moved)
    assert text.index("Page 1 of 4") < text.index("Amount Due 45")

    moved = _page_with_form(STAMP + b"q 1 0 0 1 0 -710 cm /Fm0 Do Q\n", BILL)
    text = _layout(moved)
    assert text.index("Page 1 of 4") < text.index("Amount Due 45")


@pytest.mark.timeout(5)
def test_a_form_xobject_uses_its_own_fonts(caplog: pytest.LogCaptureFixture) -> None:
    """A font that only the form declares is the form's font, not an uninterpretable one."""
    text = _layout(_page_with_form(STAMP + b"q /Fm0 Do Q\n", BILL.replace(b"/F1", b"/F9"), form_font=b"/F9"))

    assert "Invoice Number 123" in text
    assert "uninterpretable font" not in caplog.text


@pytest.mark.timeout(5)
def test_the_graphics_state_after_a_form_xobject_is_restored() -> None:
    """A cm inside the form does not move the text that the page draws after it.

    The form draws the bill at y -80 and below. The stamp after it stays at y 25,
    above the bill, and not at y -775.
    """
    text = _layout(_page_with_form(b"/Fm0 Do\n" + STAMP, b"1 0 0 1 0 -800 cm\n" + BILL))

    assert text.index("Page 1 of 4") < text.index("Invoice Number 123")


@pytest.mark.timeout(5)
@pytest.mark.parametrize(
    ("page_content", "subtype"),
    [
        (STAMP + b"q /Missing Do Q\n", "/Form"),
        (STAMP + b"q Do Q\n", "/Form"),
        (STAMP + b"q 7 Do Q\n", "/Form"),
        (STAMP + b"q /Fm0 Do Q\n", "/Image"),
    ],
)
def test_a_do_that_names_no_form_is_passed_over(page_content: bytes, subtype: str) -> None:
    assert _layout(_page_with_form(page_content, BILL, subtype=subtype)).strip() == "Page 1 of 4"


@pytest.mark.timeout(5)
def test_an_indirect_xobject_dictionary_and_matrix_are_read() -> None:
    text = _layout(_page_with_form(STAMP + b"q /Fm0 Do Q\n", BILL, matrix=[1, 0, 0, 1, 0, -710], indirect=True))

    assert "Invoice Number 123" in text
    assert text.index("Page 1 of 4") < text.index("Amount Due 45")


@pytest.mark.timeout(5)
def test_a_form_font_does_not_take_the_place_of_a_page_font_with_its_name() -> None:
    """The page /F1 reads "I" as "Z". The form text uses the form /F1, and the page text the page /F1."""
    page = b"q /Fm0 Do Q\n" + STAMP.replace(b"(Page 1 of 4)", b"(I)")
    text = _layout(_page_with_form(page, BILL, page_font_reads_i_as_z=True))

    assert "Invoice Number 123" in text
    assert text.split()[-1] == "Z"


@pytest.mark.timeout(5)
def test_a_form_with_no_resources_uses_those_of_the_stream_that_draws_it() -> None:
    """A form with no /Resources draws /Fm1 of the page, which has its own fonts."""
    text = _layout(_page_with_form(STAMP + b"q /Fm0 Do Q\n", b"/Fm1 Do\n", has_resources=False, inner_form=BILL))

    assert "Invoice Number 123" in text


@pytest.mark.timeout(5)
@pytest.mark.parametrize(
    ("form_content", "matrix"),
    [
        # A q with no Q: the /Matrix of the form must not move the stamp after it.
        (b"q\n" + BILL, [1, 0, 0, 1, 0, -800]),
        # A BT with no ET: the stamp after it must not take the matrix of the form.
        (b"BT /F1 12 Tf 72 720 Td (Invoice Number 123) Tj\n", [1, 0, 0, 1, 0, -800]),
        # A Q inside a text object: the Q must not end the q of the form.
        (b"q BT /F1 12 Tf 72 720 Td (Invoice Number 123) Tj Q ET\n", [1, 0, 0, 1, 0, -800]),
    ],
)
def test_a_form_that_leaves_a_q_or_bt_open_does_not_move_the_page_text_after_it(
    form_content: bytes, matrix: list[float] | None
) -> None:
    text = _layout(_page_with_form(b"/Fm0 Do\n" + STAMP, form_content, matrix=matrix))

    assert text.index("Page 1 of 4") < text.index("Invoice Number 123")


@pytest.mark.timeout(5)
def test_a_q_in_a_form_with_no_q_does_not_end_the_state_of_the_page() -> None:
    """The cm of the page puts the stamp at y 25, below the bill at y 720 and 700."""
    page = b"q 1 0 0 1 0 -700 cm /Fm0 Do BT /F1 9 Tf 500 725 Td (Page 1 of 4) Tj ET Q\n"
    text = _layout(_page_with_form(page, BILL + b"Q\n", matrix=[1, 0, 0, 1, 0, 700]))

    assert text.index("Amount Due 45") < text.index("Page 1 of 4")


@pytest.mark.timeout(5)
def test_a_form_that_cannot_be_read_is_passed_over(caplog: pytest.LogCaptureFixture) -> None:
    text = _layout(_page_with_form(STAMP + b"q /Fm0 Do Q\n", b"1 2 BI /W 1 /H 1 ID x EI\n" + BILL))

    assert text.strip() == "Page 1 of 4"
    assert any(m.startswith("Impossible to decode XFormObject /Fm0") for m in caplog.messages)


@pytest.mark.timeout(5)
def test_a_form_without_text_operators_is_not_parsed(caplog: pytest.LogCaptureFixture) -> None:
    """As in plain mode, a form that cannot show text (a figure) is not parsed."""
    text = _layout(_page_with_form(STAMP + b"q /Fm0 Do Q\n", b"1 2 BI /W 1 /H 1 ID x EI\n0 0 m 9 9 l S\n"))

    assert text.strip() == "Page 1 of 4"
    assert caplog.messages == []


def test_the_text_of_the_form_xobjects_of_a_file_is_extracted() -> None:
    """Page 10 of this file draws all of its diagram in the form XObject /Meta84."""
    page = PdfReader(RESOURCE_ROOT / "GeoBase_NHNC1_Data_Model_UML_EN.pdf").pages[9]

    layout = page.extract_text(extraction_mode="layout")

    assert "cd Hydro Network" in layout
    assert len("".join(layout.split())) == len("".join(page.extract_text().split()))


@pytest.mark.timeout(5)
def test_a_form_with_a_filter_that_cannot_be_read_is_passed_over(caplog: pytest.LogCaptureFixture) -> None:
    text = _layout(_page_with_form(STAMP + b"q /Fm0 Do Q\n", BILL, form_filter="/Unknown"))

    assert text.strip() == "Page 1 of 4"
    assert any(m.startswith("Impossible to decode XFormObject /Fm0") for m in caplog.messages)


@pytest.mark.timeout(5)
def test_form_text_with_no_font_set_keeps_the_page_text() -> None:
    """A form that shows text before any Tf, with no font set by the page, does not stop the page."""
    text = _layout(_page_with_form(b"/Fm0 Do\n" + STAMP, b"BT 72 700 Td (No font) Tj ET\n"))

    assert text.strip() == "Page 1 of 4"


@pytest.mark.timeout(5)
@pytest.mark.parametrize("parameter", [b"10 Tz", b"30 Tc", b"30 Tw", b"30 TL"])
def test_the_text_state_of_a_form_does_not_change_the_page_text_after_it(parameter: bytes) -> None:
    """The text state that a form sets ends with the form (ISO 32000-2:2020, 8.10.1)."""
    after = b"BT /F1 12 Tf 72 100 Td (A B) Tj T* (C) Tj 50 0 Td (D) Tj ET\n"
    with_form = _layout(_page_with_form(b"/Fm0 Do\n" + after, b"BT /F1 12 Tf " + parameter + b" 72 700 Td (F) Tj ET\n"))

    assert with_form.split("F", 1)[1].strip() == _layout(_page_with_form(after, b"")).strip()


@pytest.mark.timeout(5)
def test_a_missing_form_font_is_named_without_its_prefix(caplog: pytest.LogCaptureFixture) -> None:
    _layout(_page_with_form(b"/Fm0 Do\n", b"BT /F9 12 Tf 72 700 Td (X) Tj ET\n"))

    assert "Font /F9 is not in the page resources." in caplog.messages


@pytest.mark.timeout(5)
def test_a_tf_with_a_number_for_its_name_keeps_the_page_text(caplog: pytest.LogCaptureFixture) -> None:
    text = _layout(_page_with_form(b"BT 12 Tf 72 700 Td (X) Tj ET\n" + STAMP, b""))

    assert text.strip() == "Page 1 of 4"
    assert "Font 12 is not in the page resources." in caplog.messages
