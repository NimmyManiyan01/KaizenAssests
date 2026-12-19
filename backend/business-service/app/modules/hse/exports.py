"""Bounded HSE exports using the same authorized rows as the register report."""

from io import BytesIO
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle


def pdf_report(title, headings, rows, filters=""):
    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=landscape(A4), leftMargin=25, rightMargin=25,
                            topMargin=30, bottomMargin=30)
    styles = getSampleStyleSheet()
    cell = styles["Normal"]
    cell.fontSize, cell.leading = 8, 10
    table = LongTable(
        [[Paragraph(escape(str(value)), cell) for value in row] for row in (headings, *rows)],
        colWidths=[doc.width / len(headings)] * len(headings), repeatRows=1, splitInRow=1,
    )
    table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dce9fb")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("LINEBELOW", (0, 0), (-1, -1), .25, colors.lightgrey)]))
    doc.build([Paragraph(escape(title), styles["Heading1"]), Paragraph(escape(filters), cell), Spacer(1, 12), table])
    return output.getvalue()


def excel_report(headings, rows):
    """Write a single Open XML sheet with inert inline text cells."""
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ET.register_namespace("", ns)
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    package = "http://schemas.openxmlformats.org/package/2006/relationships"
    types = "http://schemas.openxmlformats.org/package/2006/content-types"
    q = lambda tag: f"{{{ns}}}{tag}"
    sheet = ET.Element(q("worksheet"))
    data = ET.SubElement(sheet, q("sheetData"))
    for row in (headings, *rows):
        line = ET.SubElement(data, q("row"))
        for value in row:
            cell = ET.SubElement(line, q("c"), t="inlineStr")
            string = ET.SubElement(cell, q("is"))
            ET.SubElement(string, q("t"), {"{http://www.w3.org/XML/1998/namespace}space": "preserve"}).text = "".join(
                char for char in str(value) if ord(char) >= 32 or char in "\t\n\r"
            )
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", f'<Types xmlns="{types}">'
                         '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                         '<Default Extension="xml" ContentType="application/xml"/>'
                         '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                         '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                         '</Types>')
        archive.writestr("_rels/.rels", f'<Relationships xmlns="{package}">'
                         f'<Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        archive.writestr("xl/workbook.xml", f'<workbook xmlns="{ns}" xmlns:r="{rel}">'
                         '<sheets><sheet name="HSE Records" sheetId="1" r:id="rId1"/></sheets></workbook>')
        archive.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{package}">'
                         f'<Relationship Id="rId1" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        archive.writestr("xl/worksheets/sheet1.xml", ET.tostring(sheet, encoding="utf-8", xml_declaration=True))
    return output.getvalue()
