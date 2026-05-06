"""
excel_export.py
───────────────
Writes the final results to an Excel file with EXACT column schema:

  1. Unit Number
  2. Shares 1   (from document Page 3)
  3. Sale Price  (from Party2 row Document Amount)
  4. PPS         = Sale Price / Shares 1
  5. Shares 2    (user-supplied constant)
  6. Final Price = Sale Price × Shares 2

Rows with missing Shares 1 are written with #ERROR in calculated cells
so the failure is visible and auditable.
"""

from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter


@dataclass
class OutputRow:
    person_name: str
    unit_number: Optional[str]
    shares_1: Optional[float]      # from document Page 3
    sale_price: Optional[float]    # from Party2 row
    shares_2: float                # user-supplied constant
    errors: list[str]


COLUMNS = [
    "Unit Number",
    "Shares 1",
    "Sale Price",
    "PPS",
    "Shares 2",
    "Final Price",
]

ERROR_SENTINEL = "#ERROR"

# Styling constants
HEADER_FILL   = PatternFill("solid", fgColor="1F4E79")
HEADER_FONT   = Font(color="FFFFFF", bold=True, size=11)
ERROR_FILL    = PatternFill("solid", fgColor="FFCCCC")
ERROR_FONT    = Font(color="CC0000", bold=True)
NORMAL_FONT   = Font(size=11)
CENTER        = Alignment(horizontal="center", vertical="center")
LEFT          = Alignment(horizontal="left",   vertical="center")
THIN_SIDE     = Side(style="thin")
THIN_BORDER   = Border(left=THIN_SIDE, right=THIN_SIDE, top=THIN_SIDE, bottom=THIN_SIDE)


def export_to_excel(rows: list[OutputRow], output_path: str | Path) -> Path:
    """
    Create the Excel workbook at `output_path` and return the resolved Path.
    Raises ValueError if `rows` is empty (there is nothing to write).
    """
    if not rows:
        raise ValueError("[EXCEL] No rows to write — output file not created.")

    output_path = Path(output_path)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "ACRIS Results"

    # ── Header row ────────────────────────────────────────────
    ws.append(COLUMNS)
    for col_idx, _ in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font      = HEADER_FONT
        cell.fill      = HEADER_FILL
        cell.alignment = CENTER
        cell.border    = THIN_BORDER

    # ── Data rows ─────────────────────────────────────────────
    for data_row in rows:
        row_num = ws.max_row + 1
        _write_data_row(ws, row_num, data_row)

    # ── Column widths ─────────────────────────────────────────
    _auto_width(ws)

    # ── Freeze header ─────────────────────────────────────────
    ws.freeze_panes = "A2"

    wb.save(output_path)
    print(f"[EXCEL] Saved {len(rows)} row(s) → {output_path}")
    return output_path


def _write_data_row(ws, row_num: int, data: OutputRow) -> None:
    has_error = bool(data.errors) or data.shares_1 is None or data.sale_price is None

    unit       = data.unit_number  if data.unit_number  is not None else ERROR_SENTINEL
    shares_1   = data.shares_1     if data.shares_1     is not None else ERROR_SENTINEL
    sale_price = data.sale_price   if data.sale_price   is not None else ERROR_SENTINEL

    if isinstance(shares_1, float) and isinstance(sale_price, float) and shares_1 != 0:
        pps         = sale_price / shares_1
        final_price = sale_price * data.shares_2
    else:
        pps         = ERROR_SENTINEL
        final_price = ERROR_SENTINEL

    values = [unit, shares_1, sale_price, pps, data.shares_2, final_price]

    for col_idx, value in enumerate(values, start=1):
        cell = ws.cell(row=row_num, column=col_idx, value=value)
        cell.border = THIN_BORDER

        if value == ERROR_SENTINEL:
            cell.font  = ERROR_FONT
            cell.fill  = ERROR_FILL
            cell.alignment = CENTER
        elif isinstance(value, float):
            cell.number_format = _number_format(col_idx)
            cell.alignment     = CENTER
            cell.font          = NORMAL_FONT
        else:
            cell.alignment = LEFT
            cell.font      = NORMAL_FONT


def _number_format(col_idx: int) -> str:
    # Columns: 1=Unit, 2=Shares1, 3=SalePrice, 4=PPS, 5=Shares2, 6=FinalPrice
    if col_idx in (2, 5):     # shares — plain number
        return "#,##0.00"
    if col_idx in (3, 4, 6):  # money
        return "$#,##0.00"
    return "General"


def _auto_width(ws) -> None:
    for col in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
            try:
                max_len = max(max_len, len(str(cell.value or "")))
            except Exception:
                pass
        ws.column_dimensions[col_letter].width = min(max_len + 4, 40)
