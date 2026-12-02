"""Tiny writers for the test documents.

The fixtures are built in code rather than checked in as binaries: a reader of
a test can see exactly which trick the document uses, and nothing in the
repository has to be trusted as "a PDF someone made once".
"""

from __future__ import annotations

import io
import zipfile

PAGE_WIDTH, PAGE_HEIGHT = 612, 792

# Enough ordinary text that a hidden line is the exception on the page.
BODY = [
    "Snails are slow. This paper measures how slow, using a ruler and a stopwatch.",
    "We find that the median garden snail covers one metre in about twenty minutes.",
    "The result holds across lettuce, cabbage and control conditions.",
]


def pdf_string(text: str) -> str:
    return "(" + text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ")"


def show(text: str, x: float, y: float, size: float = 11, extra: str = "") -> str:
    """Content-stream operators that draw `text` at (x, y)."""
    return f"BT {extra} /F1 {size} Tf {x} {y} Td {pdf_string(text)} Tj ET\n"


def body_stream() -> str:
    return "".join(show(line, 72, 700 - 16 * i) for i, line in enumerate(BODY))


def build_pdf(
    content: str,
    *,
    info: dict[str, str] | None = None,
    extra_objects: list[str] | None = None,
    page_extra: str = "",
    resources_extra: str = "",
    catalog_extra: str = "",
) -> bytes:
    """A one-page PDF whose content stream is `content`.

    `extra_objects` are appended as objects 6, 7, ... and can be referenced
    from `page_extra`, `resources_extra` and `catalog_extra`.
    """
    stream = content.encode("latin-1")
    objects = [
        f"<< /Type /Catalog /Pages 2 0 R {catalog_extra} >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] "
        f"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> {resources_extra} >> {page_extra} >>",
        f"<< /Length {len(stream)} >>\nstream\n" + content + "\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        *(extra_objects or []),
    ]
    if info:
        fields = " ".join(f"/{key} {pdf_string(value)}" for key, value in info.items())
        objects.append(f"<< {fields} >>")

    out = io.BytesIO()
    out.write(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1"))
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    trailer = f"/Size {len(objects) + 1} /Root 1 0 R"
    if info:
        trailer += f" /Info {len(objects)} 0 R"
    out.write(f"trailer\n<< {trailer} >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def build_docx(
    body_xml: str,
    *,
    styles_xml: str = "",
    comments_xml: str = "",
    core_xml: str = "",
    theme_xml: str = "",
) -> bytes:
    """A .docx with `body_xml` as the children of <w:body>."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
            'content-types"><Default Extension="xml" ContentType="application/xml"/></Types>',
        )
        archive.writestr(
            "word/document.xml",
            f'<?xml version="1.0"?><w:document xmlns:w="{_W_NS}"><w:body>{body_xml}</w:body>'
            "</w:document>",
        )
        if styles_xml:
            archive.writestr(
                "word/styles.xml",
                f'<?xml version="1.0"?><w:styles xmlns:w="{_W_NS}">{styles_xml}</w:styles>',
            )
        if comments_xml:
            archive.writestr(
                "word/comments.xml",
                f'<?xml version="1.0"?><w:comments xmlns:w="{_W_NS}">{comments_xml}</w:comments>',
            )
        if core_xml:
            archive.writestr("docProps/core.xml", core_xml)
        if theme_xml:
            archive.writestr("word/theme/theme1.xml", theme_xml)
    return out.getvalue()


_DRAWING_NS = (
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
    'xmlns:v="urn:schemas-microsoft-com:vml"'
)

NO_FILL = "<a:noFill/>"
PICTURE = f"<w:p><w:r><w:drawing><pic:pic {_DRAWING_NS}/></w:drawing></w:r></w:p>"


def solid_fill(colour: str) -> str:
    return f'<a:solidFill><a:srgbClr val="{colour}"/></a:solidFill>'


def text_box(content: str, fill: str = NO_FILL, *, style: str = "", fallback: str = "") -> str:
    """A text box the way Word writes it: a drawing, and VML for versions that cannot read it.

    `content` is the paragraphs in the box, `fill` what goes in the shape's
    properties, `style` its reference to the theme. The VML copy says the same
    unless `fallback` gives it something else to say.
    """
    return (
        f"<w:p><w:r><mc:AlternateContent {_DRAWING_NS}>"
        '<mc:Choice Requires="wps"><w:drawing><wps:wsp>'
        f'<wps:spPr>{fill}<a:ln><a:solidFill><a:srgbClr val="000000"/></a:solidFill></a:ln>'
        f"</wps:spPr>{style}<wps:txbx><w:txbxContent>{content}</w:txbxContent></wps:txbx>"
        "</wps:wsp></w:drawing></mc:Choice>"
        '<mc:Fallback><w:pict><v:rect filled="f"><v:textbox>'
        f"<w:txbxContent>{fallback or content}</w:txbxContent>"
        "</v:textbox></v:rect></w:pict></mc:Fallback>"
        "</mc:AlternateContent></w:r></w:p>"
    )


# The colour scheme Word gives a new document, as far as the tests need it.
OFFICE_THEME = (
    '<?xml version="1.0"?><a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/'
    'main"><a:themeElements><a:clrScheme name="Office">'
    '<a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1>'
    '<a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>'
    '<a:accent1><a:srgbClr val="4472C4"/></a:accent1>'
    "</a:clrScheme></a:themeElements></a:theme>"
)


def paragraph(text: str, run_properties: str = "", paragraph_properties: str = "") -> str:
    ppr = f"<w:pPr>{paragraph_properties}</w:pPr>" if paragraph_properties else ""
    rpr = f"<w:rPr>{run_properties}</w:rPr>" if run_properties else ""
    return f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r></w:p>'
