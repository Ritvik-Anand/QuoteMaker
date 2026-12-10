import io
import os
import re
from datetime import datetime
from xml.sax.saxutils import escape as _xml_escape
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, HRFlowable
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_RIGHT, TA_LEFT
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side


# ReportLab's built-in Helvetica/Vera fonts have no glyph for ₹ (U+20B9) — it
# renders as a solid black box. DejaVu Sans covers it, so we embed it instead.
_FONTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
pdfmetrics.registerFont(TTFont("DejaVuSans", os.path.join(_FONTS_DIR, "DejaVuSans.ttf")))
pdfmetrics.registerFont(TTFont("DejaVuSans-Bold", os.path.join(_FONTS_DIR, "DejaVuSans-Bold.ttf")))
FONT = "DejaVuSans"
FONT_BOLD = "DejaVuSans-Bold"

BRAND_COLOR = colors.HexColor("#2c5f8a")
ACCENT_COLOR = colors.HexColor("#eef4fa")
LIGHT_GRAY = colors.HexColor("#f7f7f7")
MID_GRAY = colors.HexColor("#dddddd")


_BULLET_RE = re.compile(r"^\s*[-*•–]\s+(.*)$")
_NUMBERED_RE = re.compile(r"^\s*(\d+[.)])\s+(.*)$")


def _parse_notes(notes: str):
    """Split free-text notes into (kind, bullet, text) rows.

    A line starting with - * • or – is a bullet; "1." / "2)" keeps its own
    number as the marker; anything else is plain text; blank lines become
    spacers. Typed once in the notes box, rendered the same in PDF and Excel.
    """
    rows = []
    for raw in (notes or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.rstrip()
        if not line.strip():
            rows.append(("blank", "", ""))
            continue
        m = _BULLET_RE.match(line)
        if m:
            rows.append(("item", "•", m.group(1).strip()))
            continue
        m = _NUMBERED_RE.match(line)
        if m:
            rows.append(("item", m.group(1), m.group(2).strip()))
            continue
        rows.append(("text", "", line.strip()))
    # Trim leading/trailing blanks and collapse runs of them.
    out = []
    for r in rows:
        if r[0] == "blank" and (not out or out[-1][0] == "blank"):
            continue
        out.append(r)
    while out and out[-1][0] == "blank":
        out.pop()
    return out


def _notes_flowables(notes: str):
    base = dict(fontName=FONT, fontSize=8, leading=11, textColor=colors.HexColor("#555555"))
    flow = [Paragraph("Notes:", ParagraphStyle("notes-h", spaceAfter=2, **{**base, "fontName": FONT_BOLD}))]
    text_style = ParagraphStyle("notes-t", spaceAfter=1, **base)
    item_style = ParagraphStyle("notes-i", leftIndent=14, bulletIndent=2, spaceAfter=1.5,
                                bulletFontName=FONT, bulletFontSize=8, **base)
    for kind, bullet, text in _parse_notes(notes):
        if kind == "blank":
            flow.append(Spacer(1, 2 * mm))
        elif kind == "item":
            flow.append(Paragraph(_xml_escape(text), item_style, bulletText=bullet))
        else:
            flow.append(Paragraph(_xml_escape(text), text_style))
    return flow


def _compute_totals(quote_items, gst_rate, cash_discount=False):
    subtotal = sum(item["quantity"] * item["final_price"] for item in quote_items)
    # Cash discount comes off the subtotal before GST is applied, not off
    # the final total — GST is owed on what the client actually pays.
    discount = round(subtotal * 0.01, 2) if cash_discount else 0
    taxable = subtotal - discount
    gst_amount = round(taxable * gst_rate / 100, 2)
    total = round(taxable + gst_amount, 2)
    return round(subtotal, 2), discount, gst_amount, total


def _fmt_inr(val: float) -> str:
    if val is None:
        return "0.00"
    is_neg = val < 0
    val = abs(val)
    s = f"{val:.2f}"
    int_part, dec_part = s.split(".")
    if len(int_part) <= 3:
        res = int_part
    else:
        last_three = int_part[-3:]
        rest = int_part[:-3]
        groups = []
        while len(rest) > 2:
            groups.append(rest[-2:])
            rest = rest[:-2]
        groups.append(rest)
        groups.reverse()
        res = ",".join(groups) + "," + last_three
    formatted = f"{res}.{dec_part}"
    return f"−{formatted}" if is_neg else formatted


def generate_pdf(quotation: dict, quote_items: list[dict]) -> bytes:
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
    )

    styles = getSampleStyleSheet()
    story = []

    # Header
    header_data = [[
        Paragraph(
            f'<font color="#2c5f8a" size="20"><b>BAGULA MUKHI</b></font><br/>'
            f'<font color="#777777" size="9">Electrical Goods Supplier</font>',
            ParagraphStyle("h", fontName=FONT, alignment=TA_LEFT)
        ),
        Paragraph(
            f'<font color="#2c5f8a" size="14"><b>QUOTATION</b></font><br/>'
            f'<font color="#555555" size="9">No: <b>{quotation["quote_number"]}</b></font><br/>'
            f'<font color="#555555" size="9">Date: {quotation["date"]}</font>',
            ParagraphStyle("h2", fontName=FONT, alignment=TA_RIGHT)
        ),
    ]]
    header_table = Table(header_data, colWidths=[95 * mm, 85 * mm])
    header_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(header_table)
    story.append(HRFlowable(width="100%", thickness=1, color=MID_GRAY, spaceAfter=6))

    # Client block
    client_info = f"<b>To:</b> {quotation['client_name']}"
    if quotation.get("client_address"):
        client_info += f"<br/>{quotation['client_address'].replace(chr(10), '<br/>')}"
    story.append(Paragraph(client_info, ParagraphStyle(
        "client", fontName=FONT, fontSize=10, leading=14, spaceAfter=8, textColor=colors.HexColor("#333333")
    )))

    # Items table
    col_widths = [12 * mm, 20 * mm, 68 * mm, 15 * mm, 15 * mm, 22 * mm, 25 * mm]
    table_data = [[
        Paragraph("<b>#</b>", ParagraphStyle("th", fontName=FONT_BOLD, fontSize=8, alignment=TA_CENTER)),
        Paragraph("<b>Code</b>", ParagraphStyle("th", fontName=FONT_BOLD, fontSize=8, alignment=TA_CENTER)),
        Paragraph("<b>Description</b>", ParagraphStyle("th", fontName=FONT_BOLD, fontSize=8)),
        Paragraph("<b>Unit</b>", ParagraphStyle("th", fontName=FONT_BOLD, fontSize=8, alignment=TA_CENTER)),
        Paragraph("<b>Qty</b>", ParagraphStyle("th", fontName=FONT_BOLD, fontSize=8, alignment=TA_CENTER)),
        Paragraph("<b>Rate (₹)</b>", ParagraphStyle("th", fontName=FONT_BOLD, fontSize=8, alignment=TA_RIGHT)),
        Paragraph("<b>Amount (₹)</b>", ParagraphStyle("th", fontName=FONT_BOLD, fontSize=8, alignment=TA_RIGHT)),
    ]]

    for i, item in enumerate(quote_items, 1):
        amount = item["quantity"] * item["final_price"]
        row_style = ParagraphStyle("td", fontName=FONT, fontSize=8, leading=11)
        row_style_r = ParagraphStyle("tdr", fontName=FONT, fontSize=8, leading=11, alignment=TA_RIGHT)
        row_style_c = ParagraphStyle("tdc", fontName=FONT, fontSize=8, leading=11, alignment=TA_CENTER)
        table_data.append([
            Paragraph(str(i), row_style_c),
            Paragraph(item.get("code") or "-", row_style_c),
            Paragraph(item["description"], row_style),
            Paragraph(item.get("unit", "Nos"), row_style_c),
            Paragraph(_fmt_num(item["quantity"]), row_style_c),
            Paragraph(_fmt_inr(item["final_price"]), row_style_r),
            Paragraph(_fmt_inr(amount), row_style_r),
        ])

    items_table = Table(table_data, colWidths=col_widths, repeatRows=1)
    ts = TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), ACCENT_COLOR),
        ("TEXTCOLOR", (0, 0), (-1, 0), BRAND_COLOR),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_GRAY]),
        ("GRID", (0, 0), (-1, -1), 0.5, MID_GRAY),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ])
    items_table.setStyle(ts)
    story.append(items_table)
    story.append(Spacer(1, 4 * mm))

    # Totals
    cash_discount = bool(quotation.get("cash_discount"))
    subtotal, discount, gst_amount, total = _compute_totals(
        quote_items, quotation.get("gst_rate", 18), cash_discount
    )
    gst_rate = quotation.get("gst_rate", 18)

    totals_data = [["", "Subtotal", f"₹ {_fmt_inr(subtotal)}"]]
    if cash_discount:
        totals_data.append(["", "Cash Discount (1%)", f"− ₹ {_fmt_inr(discount)}"])
    totals_data.append(["", f"GST ({gst_rate:.0f}%)", f"₹ {_fmt_inr(gst_amount)}"])
    totals_data.append(["", "TOTAL", f"₹ {_fmt_inr(total)}"])
    total_row = len(totals_data) - 1
    totals_table = Table(totals_data, colWidths=[75 * mm, 50 * mm, 52 * mm])
    totals_table.setStyle(TableStyle([
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("FONTNAME", (0, 0), (-1, -1), FONT),
        ("FONTNAME", (1, total_row), (-1, total_row), FONT_BOLD),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("FONTSIZE", (1, total_row), (-1, total_row), 10),
        ("LINEABOVE", (1, total_row), (-1, total_row), 1, BRAND_COLOR),
        ("TEXTCOLOR", (1, total_row), (-1, total_row), BRAND_COLOR),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    story.append(totals_table)

    # Notes
    if quotation.get("notes"):
        story.append(Spacer(1, 4 * mm))
        story.append(HRFlowable(width="100%", thickness=0.5, color=MID_GRAY, spaceAfter=4))
        story.extend(_notes_flowables(quotation["notes"]))

    # Footer
    story.append(Spacer(1, 6 * mm))
    story.append(HRFlowable(width="100%", thickness=0.5, color=MID_GRAY, spaceAfter=3))
    story.append(Paragraph(
        "Thank you for your business. This is a computer-generated quotation.",
        ParagraphStyle("footer", fontName=FONT, fontSize=7, textColor=colors.HexColor("#999999"), alignment=TA_CENTER)
    ))

    doc.build(story)
    return buffer.getvalue()


def generate_excel(quotation: dict, quote_items: list[dict]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Quotation"

    brand = "1a3c5e"
    accent = "e8f0fe"
    light = "f5f5f5"

    thin = Side(style="thin", color="cccccc")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    # Col widths
    ws.column_dimensions["A"].width = 5
    ws.column_dimensions["B"].width = 14
    ws.column_dimensions["C"].width = 40
    ws.column_dimensions["D"].width = 8
    ws.column_dimensions["E"].width = 8
    ws.column_dimensions["F"].width = 14
    ws.column_dimensions["G"].width = 16

    row = 1

    # Business name
    ws.merge_cells(f"A{row}:D{row}")
    c = ws[f"A{row}"]
    c.value = "BAGULA MUKHI"
    c.font = Font(name="Calibri", size=18, bold=True, color=brand)
    c.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[row].height = 28

    ws.merge_cells(f"E{row}:G{row}")
    c = ws[f"E{row}"]
    c.value = "QUOTATION"
    c.font = Font(name="Calibri", size=16, bold=True, color=brand)
    c.alignment = Alignment(horizontal="right", vertical="center")
    row += 1

    ws.merge_cells(f"A{row}:D{row}")
    ws[f"A{row}"].value = "Electrical Goods Supplier"
    ws[f"A{row}"].font = Font(name="Calibri", size=9, color="555555")

    ws.merge_cells(f"E{row}:G{row}")
    c = ws[f"E{row}"]
    c.value = f"No: {quotation['quote_number']}    Date: {quotation['date']}"
    c.font = Font(name="Calibri", size=9)
    c.alignment = Alignment(horizontal="right")
    row += 2

    # Client
    ws[f"A{row}"].value = "To:"
    ws[f"A{row}"].font = Font(bold=True, size=10)
    ws.merge_cells(f"B{row}:G{row}")
    ws[f"B{row}"].value = quotation["client_name"]
    ws[f"B{row}"].font = Font(size=10, bold=True)
    row += 1

    if quotation.get("client_address"):
        ws.merge_cells(f"B{row}:G{row}")
        ws[f"B{row}"].value = quotation["client_address"]
        ws[f"B{row}"].font = Font(size=9, color="444444")
        row += 1

    row += 1

    # Header row
    headers = ["#", "Code", "Description", "Unit", "Qty", "Rate (₹)", "Amount (₹)"]
    cols = ["A", "B", "C", "D", "E", "F", "G"]
    for col, h in zip(cols, headers):
        c = ws[f"{col}{row}"]
        c.value = h
        c.font = Font(name="Calibri", bold=True, color="FFFFFF", size=9)
        c.fill = PatternFill("solid", fgColor=brand)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = border
    ws.row_dimensions[row].height = 18
    row += 1

    # Items
    for i, item in enumerate(quote_items, 1):
        amount = item["quantity"] * item["final_price"]
        fill = PatternFill("solid", fgColor="FFFFFF") if i % 2 == 1 else PatternFill("solid", fgColor=light)
        values = [i, item.get("code") or "", item["description"], item.get("unit", "Nos"),
                  item["quantity"], item["final_price"], amount]
        aligns = ["center", "center", "left", "center", "center", "right", "right"]
        for col, val, align in zip(cols, values, aligns):
            c = ws[f"{col}{row}"]
            c.value = val
            c.font = Font(name="Calibri", size=9)
            c.fill = fill
            c.alignment = Alignment(horizontal=align, vertical="center")
            c.border = border
            if col in ("F", "G"):
                c.number_format = '#,##0.00'
        row += 1

    row += 1

    # Totals
    cash_discount = bool(quotation.get("cash_discount"))
    subtotal, discount, gst_amount, total = _compute_totals(
        quote_items, quotation.get("gst_rate", 18), cash_discount
    )
    gst_rate = quotation.get("gst_rate", 18)

    totals_lines = [("Subtotal", subtotal)]
    if cash_discount:
        totals_lines.append(("Cash Discount (1%)", -discount))
    totals_lines.append((f"GST ({gst_rate:.0f}%)", gst_amount))

    for label, value in totals_lines:
        ws.merge_cells(f"A{row}:F{row}")
        c = ws[f"A{row}"]
        c.value = label
        c.font = Font(name="Calibri", size=9)
        c.alignment = Alignment(horizontal="right")
        c = ws[f"G{row}"]
        c.value = value
        c.font = Font(name="Calibri", size=9)
        c.alignment = Alignment(horizontal="right")
        c.number_format = '#,##0.00'
        row += 1

    ws.merge_cells(f"A{row}:F{row}")
    c = ws[f"A{row}"]
    c.value = "TOTAL"
    c.font = Font(name="Calibri", size=11, bold=True, color=brand)
    c.alignment = Alignment(horizontal="right")
    c.fill = PatternFill("solid", fgColor=accent)
    c = ws[f"G{row}"]
    c.value = total
    c.font = Font(name="Calibri", size=11, bold=True, color=brand)
    c.alignment = Alignment(horizontal="right")
    c.fill = PatternFill("solid", fgColor=accent)
    c.number_format = '#,##0.00'
    row += 2

    # Notes
    if quotation.get("notes"):
        ws[f"A{row}"].value = "Notes:"
        ws[f"A{row}"].font = Font(bold=True, size=9)
        ws[f"A{row}"].alignment = Alignment(vertical="top")
        ws.merge_cells(f"B{row}:G{row}")
        note_lines = []
        for kind, bullet, text in _parse_notes(quotation["notes"]):
            note_lines.append("" if kind == "blank" else (f"{bullet} {text}" if kind == "item" else text))
        ws[f"B{row}"].value = "\n".join(note_lines)
        ws[f"B{row}"].font = Font(size=9, color="555555")
        ws[f"B{row}"].alignment = Alignment(wrap_text=True, vertical="top")
        # Merged cells don't auto-size: ~100 chars fit across B:G, 12pt per line.
        est_lines = sum(max(1, -(-len(l) // 100)) for l in note_lines) or 1
        ws.row_dimensions[row].height = max(15, est_lines * 12)

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _adj_label(adj_type: str, value: float) -> str:
    if adj_type in ("discount", "markup") and value:
        return f"{_fmt_num(round(value, 2))}% {'disc' if adj_type == 'discount' else 'markup'}"
    return "—"


def generate_project_excel(project: dict, items: list[dict]) -> bytes:
    """Purchase vs sale comparison: every make on every line, then a per-make
    summary. Each item's options carry precomputed purchase_rate / sale_rate."""
    brand = "1a3c5e"
    thin = Side(style="thin", color="cccccc")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    money, pct = '#,##0.00', '0.0%'
    chosen_fill = PatternFill("solid", fgColor="e7f6ec")

    def put(ws, row, values, formats=(), bold=False, fill=None):
        for col, value in enumerate(values, 1):
            c = ws.cell(row=row, column=col, value=value)
            # Item text starting with "=" must stay text, not become a formula
            if isinstance(value, str):
                c.data_type = "s"
            c.font = Font(name="Calibri", size=10, bold=bold)
            c.border = border
            c.alignment = Alignment(vertical="center", wrap_text=col == 2)
            if col <= len(formats) and formats[col - 1]:
                c.number_format = formats[col - 1]
            if fill:
                c.fill = fill

    def header(ws, row, titles, widths):
        for col, (title, width) in enumerate(zip(titles, widths), 1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width = width
            c = ws.cell(row=row, column=col, value=title)
            c.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor=brand)
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            c.border = border

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Comparison"
    ws["A1"] = project["name"]
    ws["A1"].data_type = "s"
    ws["A1"].font = Font(name="Calibri", size=14, bold=True, color=brand)
    ws["A2"] = f"Client: {project.get('client_name') or '—'}    Exported: {datetime.now().strftime('%d %b %Y')}"
    ws["A2"].font = Font(name="Calibri", size=9, color="555555")

    header(ws, 4, ["#", "Description", "Unit", "Qty", "Make", "Chosen", "List ₹", "Purchase Adj.",
                   "Purchase ₹", "Sale Adj.", "Sale ₹", "Purchase Total ₹", "Sale Total ₹",
                   "Margin ₹", "Margin %"],
           [5, 44, 7, 8, 18, 8, 12, 14, 12, 14, 12, 16, 14, 13, 10])
    ws.freeze_panes = "C5"
    formats = [None, None, None, None, None, None, money, None, money, None, money, money, money, money, pct]

    row = 5
    total_purchase = total_sale = 0.0
    unchosen = 0
    makes = {}
    for i, item in enumerate(items, 1):
        qty = item["quantity"]
        if not any(o["id"] == item["selected_option_id"] for o in item["options"]):
            unchosen += 1
        if not item["options"]:
            put(ws, row, [i, item["description"], item["unit"], qty, "(no make added)"] + [None] * 10)
            row += 1
        for o in item["options"]:
            chosen = o["id"] == item["selected_option_id"]
            purchase, sale = o["purchase_rate"] * qty, o["sale_rate"] * qty
            put(ws, row, [i, item["description"], item["unit"], qty, o["supplier_name"] or "—",
                          "✓" if chosen else "", o["list_price"],
                          _adj_label(o["purchase_adj_type"], o["purchase_adj_value"]), o["purchase_rate"],
                          _adj_label(o["sale_adj_type"], o["sale_adj_value"]), o["sale_rate"],
                          purchase, sale, sale - purchase, (sale - purchase) / sale if sale else 0],
                formats, fill=chosen_fill if chosen else None)
            row += 1
            if chosen:
                total_purchase += purchase
                total_sale += sale
        # Per-make rollup counts each make once per line, like the on-screen compare
        seen = set()
        for o in item["options"]:
            name = o["supplier_name"]
            if not name or name in seen:
                continue
            seen.add(name)
            m = makes.setdefault(name, [0, 0.0, 0.0])
            m[0] += 1
            m[1] += o["purchase_rate"] * qty
            m[2] += o["sale_rate"] * qty

    margin = total_sale - total_purchase
    put(ws, row, [None, "TOTAL (chosen makes)"] + [None] * 9
        + [total_purchase, total_sale, margin, margin / total_sale if total_sale else 0], formats, bold=True)
    if unchosen:
        ws.cell(row=row + 1, column=2,
                value=f"{unchosen} line(s) have no chosen make and are not in the total.").font = Font(size=9, color="b45309")

    if makes:
        ms = wb.create_sheet("Makes Summary")
        header(ms, 1, ["Make", "Lines Quoted", "Total Purchase ₹", "Total Sale ₹", "Margin ₹", "Margin %"],
               [24, 14, 18, 16, 14, 10])
        for r, (name, (lines, purchase, sale)) in enumerate(sorted(makes.items()), 2):
            put(ms, r, [name, f"{lines} / {len(items)}", purchase, sale, sale - purchase,
                        (sale - purchase) / sale if sale else 0],
                [None, None, money, money, money, pct])

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


_MONTH_NAMES = ["", "January", "February", "March", "April", "May", "June",
                "July", "August", "September", "October", "November", "December"]

_PAYROLL_STATUS_LABEL = {"draft": "Draft", "finalized": "Sent to Accountant", "paid": "Paid"}


def generate_payroll_pdf(year: int, month: int, rows: list[dict]) -> bytes:
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
    )

    styles = getSampleStyleSheet()
    story = []

    header_data = [[
        Paragraph(
            f'<font color="#2c5f8a" size="20"><b>BAGULA MUKHI</b></font><br/>'
            f'<font color="#777777" size="9">Electrical Goods Supplier</font>',
            ParagraphStyle("h", fontName=FONT, alignment=TA_LEFT)
        ),
        Paragraph(
            f'<font color="#2c5f8a" size="14"><b>PAYROLL SUMMARY</b></font><br/>'
            f'<font color="#555555" size="9">{_MONTH_NAMES[month]} {year}</font>',
            ParagraphStyle("h2", fontName=FONT, alignment=TA_RIGHT)
        ),
    ]]
    header_table = Table(header_data, colWidths=[95 * mm, 85 * mm])
    header_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(header_table)
    story.append(HRFlowable(width="100%", thickness=1, color=MID_GRAY, spaceAfter=6))
    story.append(Spacer(1, 4 * mm))

    col_widths = [42 * mm, 25 * mm, 18 * mm, 18 * mm, 18 * mm, 27 * mm, 27 * mm, 25 * mm]
    th = lambda t, align=TA_LEFT: Paragraph(f"<b>{t}</b>", ParagraphStyle("th", fontName=FONT_BOLD, fontSize=8, alignment=align))
    table_data = [[
        th("Employee"), th("Salary (₹)", TA_RIGHT), th("Present", TA_CENTER), th("Absent", TA_CENTER),
        th("Unmarked", TA_CENTER), th("Computed Pay (₹)", TA_RIGHT), th("Final Pay (₹)", TA_RIGHT), th("Status"),
    ]]

    total_computed = 0.0
    total_final = 0.0
    for r in rows:
        unmarked = r["calendar_days"] - r["present_days"] - r["absent_days"]
        total_computed += r["computed_pay"]
        total_final += r["final_pay"]
        row_style = ParagraphStyle("td", fontName=FONT, fontSize=8, leading=11)
        row_style_r = ParagraphStyle("tdr", fontName=FONT, fontSize=8, leading=11, alignment=TA_RIGHT)
        row_style_c = ParagraphStyle("tdc", fontName=FONT, fontSize=8, leading=11, alignment=TA_CENTER)
        table_data.append([
            Paragraph(r["employee_name"], row_style),
            Paragraph(_fmt_inr(r['monthly_salary']), row_style_r),
            Paragraph(str(r["present_days"]), row_style_c),
            Paragraph(str(r["absent_days"]), row_style_c),
            Paragraph(str(unmarked), row_style_c),
            Paragraph(_fmt_inr(r['computed_pay']), row_style_r),
            Paragraph(_fmt_inr(r['final_pay']), row_style_r),
            Paragraph(_PAYROLL_STATUS_LABEL.get(r["status"], r["status"]), row_style),
        ])

    table = Table(table_data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), ACCENT_COLOR),
        ("TEXTCOLOR", (0, 0), (-1, 0), BRAND_COLOR),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_GRAY]),
        ("GRID", (0, 0), (-1, -1), 0.5, MID_GRAY),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.append(table)
    story.append(Spacer(1, 4 * mm))

    totals_data = [
        ["", "Total Computed Pay", f"₹ {_fmt_inr(total_computed)}"],
        ["", "Total Final Pay", f"₹ {_fmt_inr(total_final)}"],
    ]
    totals_table = Table(totals_data, colWidths=[115 * mm, 40 * mm, 45 * mm])
    totals_table.setStyle(TableStyle([
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("FONTNAME", (0, 0), (-1, -1), FONT),
        ("FONTNAME", (1, -1), (-1, -1), FONT_BOLD),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("FONTSIZE", (1, -1), (-1, -1), 10),
        ("LINEABOVE", (1, -1), (-1, -1), 1, BRAND_COLOR),
        ("TEXTCOLOR", (1, -1), (-1, -1), BRAND_COLOR),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    story.append(totals_table)

    story.append(Spacer(1, 6 * mm))
    story.append(HRFlowable(width="100%", thickness=0.5, color=MID_GRAY, spaceAfter=3))
    story.append(Paragraph(
        f"Generated on {datetime.now().strftime('%d %b %Y')}. This is a computer-generated payroll summary.",
        ParagraphStyle("footer", fontName=FONT, fontSize=7, textColor=colors.HexColor("#999999"), alignment=TA_CENTER)
    ))

    doc.build(story)
    return buffer.getvalue()


def _fmt_num(n):
    if n == int(n):
        return str(int(n))
    return str(n)
