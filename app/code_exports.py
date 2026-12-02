"""Downloads für die Verteilung und lokale Zuordnung von Schülercodes."""

from io import BytesIO
from urllib.parse import quote

from fastapi import Response


def codes_xlsx(rows):
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Namenszuordnung"
    sheet.append(["Code", "Pseudonym", "Echter Nutzer"])
    for code, pseudonym in rows:
        sheet.append([code, pseudonym, ""])
    for column, width in (("A", 22), ("B", 25), ("C", 32)):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A2"
    buffer = BytesIO()
    workbook.save(buffer)
    return Response(
        buffer.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="miniworlds-namenszuordnung.xlsx"'},
    )


def code_cards_docx(rows, base_url):
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.shared import Cm
    from qrcode import make
    from qrcode.image.pure import PyPNGImage

    document = Document()
    document.add_heading("miniworlds-Zugangskarten", level=1)
    document.add_paragraph("QR-Code scannen, den Zugangscode kopieren und im Editor eingeben.")
    table = document.add_table(rows=0, cols=2)
    table.style = "Table Grid"
    for index, (code, pseudonym) in enumerate(rows):
        if index % 2 == 0:
            row = table.add_row()
            row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        cell = row.cells[index % 2]
        cell.paragraphs[0].add_run(pseudonym).bold = True
        url = f"{base_url.rstrip('/')}/play/card#{quote(code, safe='')}"
        png = BytesIO()
        make(url, box_size=5, image_factory=PyPNGImage).save(png)
        png.seek(0)
        cell.add_paragraph().add_run().add_picture(png, width=Cm(3))
        cell.add_paragraph(code)
        cell.add_paragraph("Name __________________________")
    buffer = BytesIO()
    document.save(buffer)
    return Response(
        buffer.getvalue(), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": 'attachment; filename="miniworlds-zugangskarten.docx"'},
    )
