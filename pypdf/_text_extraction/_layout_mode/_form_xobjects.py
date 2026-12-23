"""Read the form XObjects of a content stream for layout mode."""

from collections.abc import Iterator
from typing import Any

from ..._utils import logger_warning
from ...generic import ArrayObject, ContentStream, DictionaryObject, StreamObject
from ...generic._font import Font
from .. import _create_fonts, _get_font_resources, _has_text_operator
from .._interpreter import TextExtractionContext, count_form_xobject


def read_operations(
    contents: Any,
    resources: Any,
    fonts: dict[str, Font],
    context: TextExtractionContext,
    font_prefix: str = "",
) -> Iterator[tuple[list[Any], bytes]]:
    """
    Yield the operations of a content stream, with its form XObjects in place.

    A form XObject that the stream draws with Do is read in place of the Do,
    inside q/Q and after a cm with the /Matrix of the form, as a PDF reader
    draws it (ISO 32000-2:2020, 8.10.1). The fonts of the form are added to
    `fonts` under a name that only this form uses, since a form can give a
    font name of the page to another font. As in plain mode, a form without
    text operators is not parsed, and a cyclic form and the forms past
    xform_maximum_invocations_per_extraction are skipped.

    Args:
        contents: the content stream, or an array of them
        resources: the resource dictionary that the stream uses
        fonts: the fonts for layout mode, which this adds the fonts of forms to
        context: the document, the forms that are drawn now and the count of
            forms read so far
        font_prefix: what the Tf operations of this stream add to a font name

    """
    for operands, operator in ContentStream(contents, context.pdf, "bytes").operations:
        if operator == b"Tf" and font_prefix and operands:
            operands = [f"{font_prefix}{operands[0]}", *operands[1:]]
        if operator == b"Do":
            yield from _read_form_xobject(operands, resources, fonts, context, font_prefix)
        else:
            yield operands, operator


def _read_form_xobject(
    operands: list[Any],
    resources: Any,
    fonts: dict[str, Font],
    context: TextExtractionContext,
    font_prefix: str,
) -> Iterator[tuple[list[Any], bytes]]:
    """Yield the operations of the form XObject that a Do draws, or none."""
    xobjects = resources.get("/XObject") if isinstance(resources, DictionaryObject) else None
    xobjects = None if xobjects is None else xobjects.get_object()
    name = operands[0] if operands else None
    if not isinstance(xobjects, DictionaryObject) or not isinstance(name, str):
        return
    xform = xobjects.get(name)
    xform = None if xform is None else xform.get_object()
    if not isinstance(xform, StreamObject) or xform.get("/Subtype") != "/Form":
        return
    if not count_form_xobject(name, id(xform), context):
        return

    # The whole form is read before any of it is given, so a form that
    # cannot be read is skipped with a warning, as in plain mode, and the
    # text of the page around it is kept.
    context.known_ids.add(id(xform))
    try:
        if not _has_text_operator(xform.get_data()):
            return
        # A form with no resources of its own uses those of the stream that
        # draws it (ISO 32000-2:2020, 7.8.3).
        form_resources = xform.get("/Resources")
        form_resources = None if form_resources is None else form_resources.get_object()
        prefix = font_prefix
        form_fonts: dict[str, Font] = {}
        if isinstance(form_resources, DictionaryObject):
            prefix = f"{context.traversal_state.entry_count}:"
            for font_name, font in _create_fonts(_get_font_resources(form_resources)).items():
                form_fonts[f"{prefix}{font_name}"] = font
        else:
            form_resources = resources
        form_operations = list(read_operations(xform, form_resources, fonts, context, prefix))
    except MemoryError:  # pragma: no cover
        raise
    except Exception as exception:
        logger_warning(
            "Impossible to decode XFormObject %(operand)s: %(exception)s",
            source=__name__,
            operand=name,
            exception=exception,
        )
        return
    finally:
        context.known_ids.discard(id(xform))
    fonts.update(form_fonts)

    yield [], b"q"
    matrix = xform.get("/Matrix")
    matrix = None if matrix is None else matrix.get_object()
    if isinstance(matrix, ArrayObject) and len(matrix) == 6:
        yield [m.get_object() for m in matrix], b"cm"
    yield from balance_form_operations(form_operations)
    yield [], b"Q"


def balance_form_operations(
    operations: list[tuple[list[Any], bytes]],
) -> Iterator[tuple[list[Any], bytes]]:
    """
    Yield the operations of a form XObject with its q/Q and BT/ET made balanced.

    A PDF reader restores the graphics state after a form. Layout mode reads
    the operations of a form inside the operations of the page, and it nests
    q/Q and BT/ET as one stack (_fixed_width_page.recurse_to_target_op). Thus
    a Q with no q in the form would remove the state of the page, and a q or
    BT with no end would change the text of the page after the form. A Q or
    ET with no start is dropped. A Q or ET closes what was opened after its
    start, and a missing ET or Q is added at the end. A BT inside a text
    object only resets the text matrix, as in the layout engine.
    """
    opened: list[bytes] = []
    ends = {b"q": b"Q", b"BT": b"ET"}
    for operands, operator in operations:
        if operator == b"q" or (operator == b"BT" and b"BT" not in opened):
            opened.append(operator)
        elif operator in (b"Q", b"ET"):
            start = b"q" if operator == b"Q" else b"BT"
            if start not in opened:
                continue
            while opened[-1] != start:
                yield [], ends[opened.pop()]
            opened.pop()
        yield operands, operator
    for start in reversed(opened):
        yield [], ends[start]
