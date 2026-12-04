"""
Read a requirement list / price list (PDF, Excel or CSV) into line items for a
quotation or project sheet: {code, description, unit, quantity, rate}.
quantity and rate are None when the file doesn't give them — never guessed.

Spreadsheets with a recognisable header row are read directly (exact and
instant). PDFs, and spreadsheets without such a header, are read by DeepSeek.
"""
import csv
import io
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

import openpyxl
from openai import OpenAI

from pdf_parser import DEEPSEEK_BASE_URL, DEEPSEEK_MODEL, _extract_pages, _recover_json

MAX_ITEMS = 1000
# Smaller than the catalog parser's chunks: every input line can become an item,
# so the JSON reply is much longer than the text it came from.
CHUNK_CHARS = 8000

# Header aliases, most specific first. Compared after lower-casing and
# stripping punctuation, so "Qty." and "Rate (Rs)" match "qty" / "rate".
_HEADERS = {
    "description": ["description", "item description", "description of goods", "description of material",
                    "particulars", "material description", "material", "product description",
                    "product name", "product", "item name", "name of item", "items", "item"],
    "quantity": ["quantity", "qty", "req qty", "reqd qty", "required qty", "required quantity", "order qty", "boq qty"],
    "unit": ["unit", "uom", "units", "u m"],
    "rate": ["rate", "unit rate", "unit price", "basic rate", "price", "list price", "lp", "mrp"],
    "code": ["code", "item code", "cat no", "catalogue no", "catalog no", "part no", "sku"],
}
_TOTAL_RE = re.compile(r"^\s*(grand\s+total|sub\s*-?\s*total|total|gst|cgst|sgst|igst|round(ed)?\s*off)\b", re.I)


def _norm_header(value) -> str:
    text = re.sub(r"\([^)]*\)", " ", str(value or "").lower())
    text = re.sub(r"[^a-z]+", " ", text).strip()
    return re.sub(r"\s+(rs|inr)$", "", text)


def _to_number(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    # "₹ 1,250.00", "100 mtr", "Rs.45/-" -> the first number in the cell
    m = re.search(r"\d[\d,]*(\.\d+)?", str(value))
    return float(m.group(0).replace(",", "")) if m else None


def _item(description, unit=None, quantity=None, rate=None, code=None):
    description = re.sub(r"\s+", " ", str(description or "")).strip()
    if not description or _TOTAL_RE.match(description):
        return None
    quantity = _to_number(quantity)
    rate = _to_number(rate)
    return {
        "code": str(code or "").strip(),
        "description": description,
        "unit": str(unit or "").strip() or "Nos",
        "quantity": quantity if quantity and quantity > 0 else None,
        "rate": rate if rate and rate > 0 else None,
    }


def _find_header(rows):
    """Return (row_index, {field: column}) for the first plausible header row."""
    for i, row in enumerate(rows[:30]):
        names = [_norm_header(c) for c in row]
        cols = {}
        for field, aliases in _HEADERS.items():
            for alias in aliases:
                if alias in names:
                    cols[field] = names.index(alias)
                    break
        # A lone word like "Item" in a title row isn't a header.
        if "description" in cols and len(cols) >= 2:
            return i, cols
    return None, None


def _read_table(rows):
    """Items from a spreadsheet grid, or None if it has no recognisable header."""
    start, cols = _find_header(rows)
    if cols is None:
        return None
    items = []
    header = str(rows[start][cols["description"]]).strip().lower()
    for row in rows[start + 1:]:
        cell = {f: (row[c] if c < len(row) else None) for f, c in cols.items()}
        item = _item(**cell)
        # A repeated header (multi-section sheets) is not an item
        if item and item["description"].lower() != header:
            items.append(item)
    return items


def _csv_rows(data: bytes):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return [row for row in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in row)]


def _xlsx_sheets(data: bytes):
    """[(sheet name, non-empty rows)] for every visible sheet with any content."""
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        sheets = [
            (ws.title, [list(r) for r in ws.iter_rows(values_only=True) if any(c not in (None, "") for c in r)])
            for ws in wb.worksheets if ws.sheet_state == "visible"
        ]
        return [(name, rows) for name, rows in sheets if rows]
    finally:
        wb.close()


def _rows_to_text(rows) -> str:
    return "\n".join(" | ".join("" if c is None else str(c) for c in row) for row in rows)


def _split_lines(text: str):
    chunks, current, size = [], [], 0
    for line in text.splitlines():
        if current and size + len(line) > CHUNK_CHARS:
            chunks.append("\n".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks


def _ai_chunk(client, text: str, depth: int = 0):
    prompt = f"""The text below is from a requirement list, bill of quantities, enquiry or supplier price list for electrical goods. Table rows may be pipe-delimited.

Return ONLY a valid JSON array with one element per line item, in the order they appear:
{{"code":"<item code or empty string>","description":"<full item description including size/rating/make>","unit":"<Nos/Mtr/Set/Box/Kg etc, or empty string>","quantity":<number or null>,"rate":<price per unit as a number, or null>}}

Rules:
- Copy values as printed. Use null when quantity or rate is not given. Never invent or calculate them.
- A line total / amount column is NOT the rate.
- A serial number (S.No / Sr) is NOT an item code.
- Skip headers, footers, addresses, terms, section titles, subtotals, taxes and totals.
- If a section title is needed to understand a row (e.g. the title says "FR PVC copper wire" and rows only list sizes), include it in each description.

Text:
{text}"""
    response = client.chat.completions.create(
        model=DEEPSEEK_MODEL,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=8000,
        temperature=0,
        timeout=120,
    )
    # Reply cut off: redo as two halves rather than silently lose the tail
    if response.choices[0].finish_reason == "length" and depth < 4:
        lines = text.splitlines()
        if len(lines) > 1:
            mid = len(lines) // 2
            return (_ai_chunk(client, "\n".join(lines[:mid]), depth + 1)
                    + _ai_chunk(client, "\n".join(lines[mid:]), depth + 1))

    raw = response.choices[0].message.content.strip()
    raw = re.sub(r"^```[a-z]*\n?", "", raw)
    raw = re.sub(r"\n?```$", "", raw)
    try:
        parsed = json.loads(_recover_json(raw))
    except json.JSONDecodeError:
        return []
    items = [
        _item(p.get("description"), p.get("unit"), p.get("quantity"), p.get("rate"), p.get("code"))
        for p in parsed if isinstance(p, dict)
    ]
    return [i for i in items if i]


def _ai_read(text: str):
    api_key = os.environ.get("DEEPSEEK_API_KEY")
    if not api_key:
        raise ValueError("DEEPSEEK_API_KEY environment variable is not set.")
    client = OpenAI(api_key=api_key, base_url=DEEPSEEK_BASE_URL)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = pool.map(lambda c: _ai_chunk(client, c), _split_lines(text))
        return [item for items in results for item in items]


def _read_workbook(data: bytes):
    """[(sheet name, items)]; items is None for a sheet that couldn't be read."""
    sheets = _xlsx_sheets(data)
    results = [(name, _read_table(rows)) for name, rows in sheets]
    # Only fall back to AI when no sheet had a header, so cover/terms sheets
    # next to a good item sheet aren't turned into junk items.
    if sheets and all(items is None for _, items in results):
        with ThreadPoolExecutor(max_workers=3) as pool:
            read = pool.map(lambda sheet: _ai_read(_rows_to_text(sheet[1])), sheets)
            results = [(name, items) for (name, _), items in zip(sheets, read)]
    return results


def read_items(filename: str, data: bytes):
    """
    {"items": [...], "sheets": [{name, count, readable, truncated}]}.
    Each item's "sheet" is an index into "sheets"; PDF and CSV count as one.
    MAX_ITEMS applies per sheet, so a big sheet can't push later ones out.
    """
    name = (filename or "").lower()
    if name.endswith(".csv"):
        rows = _csv_rows(data)
        items = _read_table(rows)
        if items is None:
            text = _rows_to_text(rows)
            items = _ai_read(text) if text.strip() else []
        results = [("", items)]
    elif name.endswith((".xlsx", ".xlsm")):
        results = _read_workbook(data)
    elif name.endswith(".pdf"):
        text = "\n".join(_extract_pages(data)).strip()
        if not text:
            raise ValueError("No text found in this PDF. Scanned or photographed pages can't be read yet.")
        results = [("", _ai_read(text))]
    elif name.endswith(".xls"):
        raise ValueError("Old .xls files aren't supported. Open it in Excel and save as .xlsx.")
    else:
        raise ValueError("Upload a PDF, Excel (.xlsx) or CSV file.")

    out = {"items": [], "sheets": []}
    for index, (sheet_name, items) in enumerate(results):
        found = items or []
        out["sheets"].append({
            "name": sheet_name,
            "count": min(len(found), MAX_ITEMS),
            "readable": items is not None,
            "truncated": len(found) > MAX_ITEMS,
        })
        out["items"].extend({**item, "sheet": index} for item in found[:MAX_ITEMS])
    return out
