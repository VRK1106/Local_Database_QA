"""CSV and Excel downloads for the placement office (student records, document list)."""

from __future__ import annotations

import csv
import io

STUDENT_COLUMNS = ["student_id", "name", "gender", "location", "specialization", "cgpa", "backlogs",
                   "internships", "tenth_percent", "twelfth_percent", "placement_status", "placed_company",
                   "updated_at"]
DOCUMENT_COLUMNS = ["name", "visibility", "chunks", "pages", "size_kb"]

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _safe(value):
    """Spreadsheet apps run cells that start with = + - @ as formulas: prefix those with '."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return "" if value is None else value


def to_csv(rows: list[dict], columns: list[str]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_safe(row.get(c)) for c in columns])
    return ("\ufeff" + out.getvalue()).encode("utf-8")  # BOM so Excel reads UTF-8


def to_xlsx(rows: list[dict], columns: list[str], sheet: str) -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = sheet[:31]
    ws.append(columns)
    for row in rows:
        ws.append([_safe(row.get(c)) for c in columns])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
